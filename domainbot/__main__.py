"""Run the bot: python -m domainbot"""

import logging
import os
import sys

from telegram.error import InvalidToken

from .bot import build_app
from .config import ConfigError, load
from .store import Store
from .whois import WhoisClient


LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class RedactingFormatter(logging.Formatter):
    """Blanks the bot token out of every log line, tracebacks included."""

    def __init__(self, secret: str) -> None:
        super().__init__(LOG_FORMAT)
        self.secret = secret

    def format(self, record: logging.LogRecord) -> str:
        return super().format(record).replace(self.secret, "<bot-token>")


def main() -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO").upper(), format=LOG_FORMAT)
    # httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    log = logging.getLogger("domainbot")

    try:
        cfg = load()
    except ConfigError as exc:
        log.error("config: %s", exc)
        sys.exit(2)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(RedactingFormatter(cfg.token))

    if not cfg.allowed_user_ids:
        log.warning("ALLOWED_USER_IDS is empty: the bot will only tell people their own user ID")
    store = Store(cfg.db_path)
    whois = WhoisClient(host=cfg.whois_host, timeout=cfg.whois_timeout)
    claim_worker = None
    if cfg.claim_enabled:
        from .captcha import CaptchaSolver
        from .claim import ClaimWorker  # lazy so watch-only installs need no Playwright

        solver = CaptchaSolver(
            provider=cfg.captcha_provider,
            api_key=cfg.captcha_api_key,
            timeout=cfg.captcha_timeout,
        )
        if not solver.enabled and cfg.captcha_provider not in ("none", "off", "disabled"):
            log.warning(
                "captcha: provider %r has no API key; reservations will stop at the captcha",
                cfg.captcha_provider,
            )
        if not (cfg.nic_email and cfg.nic_password):
            log.warning("claim: NIC_EMAIL / NIC_PASSWORD not set; auto-login is off")
        claim_worker = ClaimWorker(
            cfg.claim_profile_dir,
            headless=cfg.claim_headless,
            email=cfg.nic_email if cfg.login_auto else None,
            password=cfg.nic_password if cfg.login_auto else None,
            captcha=solver,
            proxy=cfg.proxy,
            auto_reserve=cfg.reserve_auto,
        )
    app = build_app(cfg, store, whois, claim_worker=claim_worker)
    log.info("starting: %d allowed user(s), sweep every %ds, claim=%s, db %s",
             len(cfg.allowed_user_ids), cfg.check_interval, cfg.claim_enabled, cfg.db_path)
    try:
        app.run_polling(allowed_updates=["message", "callback_query"])
    except InvalidToken:
        log.error("config: Telegram rejected TELEGRAM_BOT_TOKEN. Copy it again from @BotFather.")
        sys.exit(2)
    finally:
        store.close()


if __name__ == "__main__":
    main()
