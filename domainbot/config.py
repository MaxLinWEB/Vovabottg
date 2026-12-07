"""Settings, read once from environment variables (the .env file on the server)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    token: str
    allowed_user_ids: frozenset[int]
    db_path: Path
    check_interval: int  # seconds between watchlist sweeps
    whois_host: str
    whois_timeout: float
    claim_enabled: bool = False
    claim_profile_dir: Path = Path("data/nic-profile")
    claim_headless: bool = False
    claim_auto: bool = True
    # nic.md account, so the bot logs itself in (no manual login on the Mac).
    nic_email: str = ""
    nic_password: str = ""
    login_auto: bool = True
    # Solve the reCAPTCHA automatically: auto (real browser), 2captcha/capsolver
    # (API, works headless), or none (leave it for a human).
    captcha_provider: str = "auto"
    captcha_api_key: str = ""
    captcha_timeout: int = 120
    # Press "Rezervare Domeniu" itself once the captcha is solved.
    reserve_auto: bool = True
    # Optional proxy for the browser, e.g. http://user:pass@host:port.
    proxy: str = ""
    # Repeating "alarm" when a watched name frees up, until you acknowledge it.
    alarm_interval: int = 120       # seconds between reminders
    alarm_max_minutes: int = 120    # stop reminding after this long (0 = never stop)
    # Faster re-checks for names about to free up.
    fast_check_interval: int = 45   # seconds between hot-window checks
    near_expiry_days: int = 2       # how many days before the expected free date to speed up
    # Once-a-day summary of the whole watchlist.
    digest_enabled: bool = True
    digest_hour: int = 9            # local hour (0-23)


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true/false, got {raw!r}")


def _int(name: str, default: int, minimum: int) -> int:
    raw = os.environ.get(name, "").strip() or str(default)
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from None
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}, got {value}")
    return value


def load() -> Config:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise ConfigError("TELEGRAM_BOT_TOKEN is not set (get one from @BotFather)")

    raw_ids = os.environ.get("ALLOWED_USER_IDS", "")
    try:
        ids = frozenset(int(x) for x in raw_ids.replace(" ", "").split(",") if x)
    except ValueError:
        raise ConfigError(
            "ALLOWED_USER_IDS must be comma-separated numeric Telegram user IDs"
        ) from None

    return Config(
        token=token,
        allowed_user_ids=ids,
        db_path=Path(os.environ.get("DB_PATH", "").strip() or "data/domainbot.sqlite3"),
        check_interval=_int("CHECK_INTERVAL_SECONDS", 300, minimum=60),
        whois_host=os.environ.get("WHOIS_HOST", "").strip() or "whois.nic.md",
        whois_timeout=float(_int("WHOIS_TIMEOUT_SECONDS", 10, minimum=1)),
        claim_enabled=_bool("CLAIM_ENABLED", False),
        claim_profile_dir=Path(
            os.environ.get("CLAIM_PROFILE_DIR", "").strip() or "data/nic-profile"
        ),
        claim_headless=_bool("CLAIM_HEADLESS", False),
        claim_auto=_bool("CLAIM_AUTO", True),
        nic_email=os.environ.get("NIC_EMAIL", "").strip(),
        nic_password=os.environ.get("NIC_PASSWORD", ""),
        login_auto=_bool("LOGIN_AUTO", True),
        captcha_provider=os.environ.get("CAPTCHA_PROVIDER", "").strip() or "auto",
        captcha_api_key=os.environ.get("CAPTCHA_API_KEY", "").strip(),
        captcha_timeout=_int("CAPTCHA_TIMEOUT_SECONDS", 120, minimum=20),
        reserve_auto=_bool("RESERVE_AUTO", True),
        proxy=os.environ.get("PROXY_URL", "").strip(),
        alarm_interval=_int("ALARM_INTERVAL_SECONDS", 120, minimum=30),
        alarm_max_minutes=_int("ALARM_MAX_MINUTES", 120, minimum=0),
        fast_check_interval=_int("FAST_CHECK_SECONDS", 45, minimum=20),
        near_expiry_days=_int("NEAR_EXPIRY_DAYS", 2, minimum=1),
        digest_enabled=_bool("DIGEST_ENABLED", True),
        digest_hour=min(23, _int("DIGEST_HOUR", 9, minimum=0)),
    )
