"""Telegram side: commands, the owner-only gate, and the repeating sweep job."""

from __future__ import annotations

import html
import logging
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone

from telegram import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Update,
)
from telegram.constants import ParseMode
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    Defaults,
    MessageHandler,
    filters,
)

from .config import Config
from .domains import normalize, split_input
from .store import Store, Watch
from .watcher import Watcher, expected_free
from .whois import Result, Status, WhoisClient

log = logging.getLogger(__name__)

MAX_NAMES_PER_MESSAGE = 25
MAX_WATCHES_PER_CHAT = 200
TELEGRAM_TEXT_LIMIT = 4096
REGISTER_URL = "https://nic.md/ro/domain/"
BUTTON_DATA = r"^[wupa][a-z0-9-]{1,63}$"  # w=watch, u=unwatch, p=prepare, a=ack alarm

HELP = (
    "Just send me a name, e.g. <code>maximecommerce</code>, and I'll tell you if the .md is free.\n"
    "Several at once work too: <code>shop1, shop2 shop3</code>.\n\n"
    "Free → ⚡ Auto-reserve: I log into nic.md, fill the form, solve the captcha and reserve it "
    "for you — then you just 💳 pay.\n"
    "Taken → 👀 Watch, and I'll message you the moment it frees up (checked every {every}), "
    "then reserve it automatically.\n\n"
    "When a name frees up I keep an 🔔 alarm pinging until you tap «Am văzut».\n\n"
    "/reserve name - reserve it now\n"
    "/status - is nic.md logged in, is auto-reserve on\n"
    "/login - log in again (automatic)\n"
    "/debug - screenshot of the browser + why login failed\n"
    "/list - what I'm watching (with days left)\n"
    "/unwatch name - stop watching\n"
    "/watch name - same as the 👀 button"
)


def every(seconds: int) -> str:
    return f"{seconds // 60} min" if seconds % 60 == 0 else f"{seconds} s"


def _minutes_since(iso: str) -> float:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() / 60
    except ValueError:
        return 0.0


def _seconds_until_hour(hour: int) -> float:
    """Seconds from now until the next time it's `hour`:00 local time."""
    now = datetime.now().astimezone()
    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def grace_note(expires: str | None) -> str:
    """.md stays recoverable ~30 days after expiry before it can free up."""
    free_on = expected_free(expires)
    return f", could free up ~{free_on:%Y-%m-%d}" if free_on else ""


def days_phrase(target: date) -> str:
    """How far off a date is, in words: 'today', 'tomorrow', 'in 5 days', 'any day now'."""
    d = (target - date.today()).days
    if d < 0:
        return "any day now"
    if d == 0:
        return "today"
    if d == 1:
        return "tomorrow"
    return f"in {d} days"


def chunks(lines: list[str], limit: int = TELEGRAM_TEXT_LIMIT) -> list[str]:
    """Join lines into as few messages as fit under Telegram's length limit."""
    out: list[str] = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit and current:
            out.append(current)
            candidate = line
        current = candidate
    if current:
        out.append(current)
    return out


async def reply_lines(
    update: Update, lines: list[str], markup: InlineKeyboardMarkup | None = None
) -> None:
    parts = chunks(lines)
    for i, text in enumerate(parts):
        last = i == len(parts) - 1
        await update.effective_message.reply_text(text, reply_markup=markup if last else None)


def get_it_row(domain: str) -> list[InlineKeyboardButton]:
    return [
        InlineKeyboardButton(f"🛒 Get {domain}.md", url=REGISTER_URL),
        InlineKeyboardButton("📋 Copy name", copy_text=CopyTextButton(domain)),
    ]


def watch_button(domain: str, watching: bool) -> InlineKeyboardButton:
    if watching:
        return InlineKeyboardButton(f"✓ Watching {domain}.md · stop", callback_data=f"u{domain}")
    return InlineKeyboardButton(f"👀 Watch {domain}.md", callback_data=f"w{domain}")


def prepare_button(domain: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(f"⚡ Auto-reserve {domain}.md", callback_data=f"p{domain}")


def pay_row(outcome) -> list[InlineKeyboardButton] | None:
    """A 💳 Pay button when an outcome carries a payment URL."""
    url = outcome.detail if outcome.detail and outcome.detail.startswith("http") else None
    if outcome.status.value != "reserved" or not url:
        return None
    return [InlineKeyboardButton(f"💳 Pay {outcome.domain}.md", url=url)]


def prepare_markup(outcome):
    row = pay_row(outcome)
    return InlineKeyboardMarkup([row]) if row else None


def free_rows(domain: str, has_claim: bool) -> list[list[InlineKeyboardButton]]:
    rows = [get_it_row(domain)]
    if has_claim:
        rows.append([prepare_button(domain)])
    return rows


def ack_button(domain: str) -> InlineKeyboardButton:
    return InlineKeyboardButton("✅ Am văzut · oprește alarma", callback_data=f"a{domain}")



def _mac_ring(domain: str, front: bool = False) -> None:
    """Wake the person at the Mac: loud sound + spoken name, optionally bring the
    bot's Chrome window (with the filled form) to the front. Off with MAC_ALARM=false."""
    if sys.platform != "darwin" or os.environ.get("MAC_ALARM", "true").strip().lower() in ("0", "false", "no"):
        return
    try:
        subprocess.Popen(["afplay", "-v", "4", "/System/Library/Sounds/Sosumi.aiff"])
        subprocess.Popen(["say", f"Domeniul {domain} e liber"])
        if front:
            subprocess.Popen(["open", "-a", "Google Chrome for Testing"])
    except OSError as exc:
        log.info("mac alarm failed: %s", exc)

def alarm_rows(domain: str, has_claim: bool) -> list[list[InlineKeyboardButton]]:
    """A freed-up alert that keeps re-pinging: Get it (+ auto-fill) plus a stop button."""
    return free_rows(domain, has_claim) + [[ack_button(domain)]]


def result_buttons(
    results: list[Result], watching: set[str], has_claim: bool = False
) -> InlineKeyboardMarkup | None:
    rows: list[list[InlineKeyboardButton]] = []
    for r in results:
        if r.status is Status.FREE:
            rows.extend(free_rows(r.domain, has_claim))
        elif r.status is Status.TAKEN:
            rows.append([watch_button(r.domain, r.domain in watching)])
    return InlineKeyboardMarkup(rows) if rows else None


def flip_watch_button(
    markup: InlineKeyboardMarkup | None, domain: str, watching: bool
) -> InlineKeyboardMarkup | None:
    """The same keyboard with this name's watch button switched to its new state."""
    if markup is None:
        return None
    ids = {f"w{domain}", f"u{domain}"}
    return InlineKeyboardMarkup([
        [watch_button(domain, watching) if b.callback_data in ids else b for b in row]
        for row in markup.inline_keyboard
    ])


def result_line(r: Result) -> str:
    name = f"<b>{r.domain}.md</b>"
    if r.status is Status.FREE:
        return f"✅ {name} - available"
    if r.status is Status.TAKEN:
        expires = f", expires {html.escape(r.expires)}{grace_note(r.expires)}" if r.expires else ""
        return f"❌ {name} - taken (state {html.escape(r.state or '?')}{expires})"
    if r.status is Status.INVALID:
        return f"⚠️ {name} - nic.md says this isn't a valid name"
    return f"⏳ {name} - nic.md WHOIS didn't answer, try again in a minute"


def _ago(iso: str | None) -> str:
    if not iso:
        return "not checked yet"
    minutes = int((datetime.now(timezone.utc) - datetime.fromisoformat(iso)).total_seconds() // 60)
    if minutes < 1:
        return "checked just now"
    if minutes < 120:
        return f"checked {minutes} min ago"
    return f"checked {minutes // 60} h ago"


def watch_line(w: Watch) -> str:
    name = f"<b>{w.domain}.md</b>"
    if w.status == Status.FREE.value:
        return f"{name} - ✅ available · {_ago(w.checked_at)}"
    if w.status == Status.TAKEN.value:
        parts = [f"❌ taken ({html.escape(w.state or '?')})"]
        if w.expires:
            parts.append(f"expires {html.escape(w.expires)}")
        free_on = expected_free(w.expires)
        if free_on is not None:
            parts.append(f"could free ~{free_on:%Y-%m-%d} {days_phrase(free_on)}")
        parts.append(_ago(w.checked_at))
        return f"{name} - " + " · ".join(parts)
    return f"{name} - ⏳ unknown · {_ago(w.checked_at)}"


def parse_names(text: str) -> tuple[list[str], list[str]]:
    """Split a message into (valid labels, rejected raw tokens), de-duplicated, in order."""
    names: list[str] = []
    rejected: list[str] = []
    for token in split_input(text):
        label = normalize(token)
        if label is None:
            rejected.append(token)
        elif label not in names:
            names.append(label)
    return names, rejected


def rejected_line(tokens: list[str]) -> str:
    shown = ", ".join(f"<code>{html.escape(t[:40])}</code>" for t in tokens[:10])
    return f"⚠️ Not .md names (letters, digits and hyphens only): {shown}"


PREPARE_MESSAGES = {
    "reserved": "✅ <b>{d}.md</b> is reserved in your name and held for you. "
                "You only have to pay now:\n{detail}",
    "ready": "🧩 Filled the reservation form for <b>{d}.md</b>. "
             "The captcha wasn't solved automatically ({detail}) — open it and press «Rezervare Domeniu», then pay.",
    "partial": "🧩 Filled most of <b>{d}.md</b> but couldn't reach the last step. "
               "Finish on screen: check the fields, solve the captcha, press «Rezervare Domeniu».",
    "needs_login": "🔑 nic.md login failed for <b>{d}.md</b>. Check NIC_EMAIL / NIC_PASSWORD, "
                   "or send /login and log in on the machine.",
    "not_available": "<b>{d}.md</b> isn't available to register right now.",
    "invalid": "<b>{d}.md</b> isn't a valid .md name.",
    "error": "⚠️ Couldn't reserve <b>{d}.md</b> ({detail}). Try again, or use 🛒 Get it.",
}


def prepare_message(outcome) -> str:
    tmpl = PREPARE_MESSAGES.get(outcome.status.value, PREPARE_MESSAGES["error"])
    detail = outcome.detail or "unknown"
    if outcome.status.value == "reserved" and detail.startswith("http"):
        detail = html.escape(detail)
    return tmpl.format(d=outcome.domain, detail=detail)


class BotHandlers:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        whois: WhoisClient,
        watcher: Watcher,
        claim=None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.whois = whois
        self.watcher = watcher
        self.claim = claim
        self.claim_auto = cfg.claim_auto
        self.logged_out_warned = False

    async def _names_or_usage(self, update: Update, text: str, usage: str) -> list[str] | None:
        names, rejected = parse_names(text)
        if rejected:
            await update.effective_message.reply_text(rejected_line(rejected))
        if not names:
            if not rejected:
                await update.effective_message.reply_text(usage)
            return None
        if len(names) > MAX_NAMES_PER_MESSAGE:
            await update.effective_message.reply_text(
                f"That's {len(names)} names. Send at most {MAX_NAMES_PER_MESSAGE} at a time."
            )
            return None
        return names

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        user = update.effective_user
        if user is None:
            return
        if user.id not in self.cfg.allowed_user_ids:
            log.info("/start from user %s, who is not in ALLOWED_USER_IDS", user.id)
            await update.effective_message.reply_text(
                "This bot is private.\n"
                f"Your Telegram user ID is <code>{user.id}</code>. "
                "If this is your bot, put it in ALLOWED_USER_IDS and restart it."
            )
            return
        await self.help(update, context)

    async def login(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self.claim is None:
            await update.effective_message.reply_text(
                "Auto-login isn't enabled. Set CLAIM_ENABLED=true and restart me."
            )
            return
        ok = await self.claim.open_login()
        if ok:
            await update.effective_message.reply_text(
                "✅ Logged into nic.md automatically. I keep the session warm."
            )
        else:
            await update.effective_message.reply_text(
                "Opened the nic.md login window. Auto-login didn't go through (check "
                "NIC_EMAIL / NIC_PASSWORD, or the captcha) — log in there once and it stays."
            )

    async def status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self.claim is None:
            await update.effective_message.reply_text(
                "Claim is off (CLAIM_ENABLED=false). Watching and alerting still work."
            )
            return
        ok = await self.claim.is_logged_in()
        await update.effective_message.reply_text(
            "🔑 nic.md: " + ("logged in ✅" if ok else "logged out ❌ (send /login)")
            + "\n⚡ Auto-reserve: " + ("on" if self.claim_auto else "only on tap")
            + f" · captcha: {self.cfg.captcha_provider}"
        )

    async def debug(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Configuration summary + a screenshot of the browser, to fix setup remotely."""
        if self.claim is None:
            await update.effective_message.reply_text(
                "Claim is off (CLAIM_ENABLED=false). Set it to true and restart the bot."
            )
            return
        cfg = self.cfg
        lines = [
            "🩺 <b>Diagnostic</b>",
            f"NIC_EMAIL: {'set ✅' if cfg.nic_email else 'EMPTY ❌'}",
            f"NIC_PASSWORD: {'set ✅' if cfg.nic_password else 'EMPTY ❌'}",
            f"LOGIN_AUTO: {cfg.login_auto} · CLAIM_HEADLESS: {cfg.claim_headless}",
            f"captcha: {cfg.captcha_provider} · auto-reserve: {cfg.reserve_auto}",
            f"profile: <code>{html.escape(str(cfg.claim_profile_dir))}</code>",
        ]
        if getattr(self.claim, "last_error", None):
            lines.append(f"last error: <code>{html.escape(self.claim.last_error)}</code>")
        elif cfg.nic_email and cfg.nic_password:
            lines.append("no error recorded — send /login to retry")
        await update.effective_message.reply_text("\n".join(lines))
        url, png = await self.claim.snapshot()
        if png:
            try:
                await update.effective_message.reply_photo(
                    png, caption=f"browser now: {url[:200]}"
                )
            except TelegramError as exc:
                log.info("could not send debug screenshot: %s", exc)
        else:
            await update.effective_message.reply_text(f"browser: {html.escape(url)}")

    async def reserve(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self.claim is None:
            await update.effective_message.reply_text("Auto-reserve isn't enabled.")
            return
        names = await self._names_or_usage(update, " ".join(context.args), "Usage: /reserve name")
        if not names:
            return
        for name in names:
            outcome = await self.claim.prepare(name)
            await update.effective_message.reply_text(
                prepare_message(outcome), reply_markup=prepare_markup(outcome)
            )

    async def help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(
            HELP.format(every=every(self.cfg.check_interval))
        )

    async def check(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        text = " ".join(context.args) if context.args is not None else update.effective_message.text
        names = await self._names_or_usage(update, text or "", "Usage: /check name1 name2")
        if not names:
            return
        results = await self.whois.check_many(names)
        watching = {w.domain for w in self.store.for_chat(update.effective_chat.id)}
        await reply_lines(update, [result_line(r) for r in results], result_buttons(results, watching, self.claim is not None))

    async def watch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat_id = update.effective_chat.id
        names = await self._names_or_usage(update, " ".join(context.args), "Usage: /watch name1 name2")
        if not names:
            return
        existing = {w.domain for w in self.store.for_chat(chat_id)}
        room = MAX_WATCHES_PER_CHAT - len(existing)
        results = await self.whois.check_many(names)
        lines = []
        for r in results:
            if r.status is Status.INVALID:
                lines.append(f"{result_line(r)} - not watching it")
                continue
            if r.domain in existing:
                prefix = "already watching · "
            elif room <= 0:
                lines.append(f"🚫 <b>{r.domain}.md</b> - watchlist full ({MAX_WATCHES_PER_CHAT})")
                continue
            else:
                self.store.add(chat_id, r.domain)
                room -= 1
                prefix = "👀 watching · "
            if r.status in (Status.FREE, Status.TAKEN):
                self.store.record(chat_id, r)  # baseline, so the first sweep doesn't alert
            lines.append(prefix + result_line(r))
        await reply_lines(update, lines)

    async def unwatch(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat_id = update.effective_chat.id
        names = await self._names_or_usage(update, " ".join(context.args), "Usage: /unwatch name1")
        if not names:
            return
        lines = [
            f"🗑 stopped watching <b>{n}.md</b>" if self.store.remove(chat_id, n)
            else f"<b>{n}.md</b> wasn't on your list"
            for n in names
        ]
        await reply_lines(update, lines)

    async def show_list(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        watches = self.store.for_chat(update.effective_chat.id)
        if not watches:
            await update.effective_message.reply_text("You're not watching anything yet. Try /watch example")
            return
        header = f"Watching {len(watches)} name(s), re-checked every {every(self.cfg.check_interval)}:"
        await reply_lines(update, [header] + [watch_line(w) for w in watches])

    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query.from_user.id not in self.cfg.allowed_user_ids or query.message is None:
            await query.answer()
            return
        action, domain = query.data[0], query.data[1:]
        chat_id = query.message.chat.id

        if action == "a":
            self.store.disarm_alarm(chat_id, domain)
            await query.answer("🔕 Alarmă oprită.")
            try:
                await query.edit_message_reply_markup(
                    InlineKeyboardMarkup(free_rows(domain, self.claim is not None))
                )
            except TelegramError as exc:
                log.info("could not update buttons: %s", exc)
            return

        if action == "p":
            if self.claim is None:
                await query.answer("Auto-fill isn't enabled.", show_alert=True)
                return
            await query.answer("Filling the form on the Mac…")
            outcome = await self.claim.prepare(domain)
            await context.bot.send_message(
                chat_id, prepare_message(outcome), reply_markup=prepare_markup(outcome)
            )
            return

        if action == "w":
            watched = {w.domain for w in self.store.for_chat(chat_id)}
            if domain not in watched and len(watched) >= MAX_WATCHES_PER_CHAT:
                await query.answer(f"Watchlist full ({MAX_WATCHES_PER_CHAT}). /unwatch something first.",
                                   show_alert=True)
                return
            self.store.add(chat_id, domain)
            current = await self.whois.check(domain)
            if current.status in (Status.FREE, Status.TAKEN):
                self.store.record(chat_id, current)  # baseline, so the first sweep doesn't alert
            await query.answer(f"👀 Watching {domain}.md. I'll message you when it changes.")
            watching = True
        else:
            self.store.remove(chat_id, domain)
            await query.answer(f"Stopped watching {domain}.md")
            watching = False

        markup = flip_watch_button(getattr(query.message, "reply_markup", None), domain, watching)
        try:
            await query.edit_message_reply_markup(markup)
        except TelegramError as exc:  # e.g. "message is not modified" after a double tap
            log.info("could not update buttons: %s", exc)

    def _make_send(self, context: ContextTypes.DEFAULT_TYPE):
        """A Send that posts the alert, arms the repeating alarm on a freed name,
        and (when enabled) auto-fills the reservation form."""
        async def send(chat_id: int, text: str, available: str | None) -> bool:
            markup = (
                InlineKeyboardMarkup(alarm_rows(available, self.claim is not None))
                if available else None
            )
            try:
                await context.bot.send_message(chat_id, text, reply_markup=markup)
            except TelegramError as exc:
                log.warning("could not message chat %s: %s", chat_id, exc)
                return False
            if available:
                self.store.arm_alarm(chat_id, available)
                _mac_ring(available)
                if self.claim is not None and self.claim_auto:
                    outcome = await self.claim.prepare(available)
                    try:
                        await context.bot.send_message(
                            chat_id, prepare_message(outcome), reply_markup=prepare_markup(outcome)
                        )
                    except TelegramError:
                        pass
                    _mac_ring(available, front=True)
            return True

        return send

    async def _safe_send(self, context, chat_id, text, markup=None) -> None:
        try:
            await context.bot.send_message(chat_id, text, reply_markup=markup)
        except TelegramError as exc:
            log.warning("could not message chat %s: %s", chat_id, exc)

    async def sweep_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            await context.bot.get_me()
        except InvalidToken:
            # Polling has already died on its own; stop so systemd restarts us and the
            # startup check exits with "token rejected" instead of idling silently.
            log.error("config: Telegram now rejects TELEGRAM_BOT_TOKEN; stopping")
            context.application.stop_running()
            return
        except TelegramError as exc:
            log.warning("Telegram check before sweep failed: %s", exc)
        await self.watcher.sweep(self._make_send(context))

    async def hot_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Between full sweeps, re-check just the names about to free up, often."""
        hot = self.watcher.hot_domains(self.cfg.near_expiry_days)
        if not hot:
            return
        await self.watcher.sweep(
            self._make_send(context), only=hot, track_outage=False, verbose=False
        )

    async def alarm_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Keep reminding about freed names until the user taps stop (or one gets taken)."""
        for chat_id, domain, started_at in self.store.alarms():
            if self.cfg.alarm_max_minutes and _minutes_since(started_at) >= self.cfg.alarm_max_minutes:
                self.store.disarm_alarm(chat_id, domain)
                await self._safe_send(
                    context, chat_id,
                    f"🔕 <b>{domain}.md</b> e tot liber, dar opresc alarma (au trecut "
                    f"{self.cfg.alarm_max_minutes} min). Apasă 🛒 Get it când ești gata.",
                    InlineKeyboardMarkup(free_rows(domain, self.claim is not None)),
                )
                continue
            current = await self.whois.check(domain)
            if current.status is Status.FREE:
                _mac_ring(domain, front=True)
                await self._safe_send(
                    context, chat_id,
                    f"🔔 ALARMĂ: <b>{domain}.md</b> e ÎNCĂ LIBER — ia-l acum!",
                    InlineKeyboardMarkup(alarm_rows(domain, self.claim is not None)),
                )
            elif current.status is Status.TAKEN:
                self.store.disarm_alarm(chat_id, domain)
                self.store.record(chat_id, current)
                await self._safe_send(
                    context, chat_id,
                    f"😔 Prea târziu: <b>{domain}.md</b> a fost luat "
                    f"({html.escape(current.state or '?')}).",
                )
            # ERROR / INVALID: leave the alarm armed and try again next time.

    async def digest_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        """Once a day, send each chat its whole watchlist with days-to-free."""
        for chat_id in self.store.chats():
            watches = self.store.for_chat(chat_id)
            if not watches:
                continue
            lines = [f"📋 Rezumat zilnic — {len(watches)} nume urmărite:"]
            lines += [watch_line(w) for w in watches]
            for part in chunks(lines):
                await self._safe_send(context, chat_id, part)

    async def keepalive_job(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self.claim is None:
            return
        if await self.claim.keep_alive():
            self.logged_out_warned = False
            return
        if not self.logged_out_warned:
            self.logged_out_warned = True
            for chat_id in self.cfg.allowed_user_ids:
                try:
                    await context.bot.send_message(
                        chat_id,
                        "🔑 nic.md logged me out and auto-login didn't work. Check "
                        "NIC_EMAIL / NIC_PASSWORD, or send /login and log in on the machine.",
                    )
                except TelegramError:
                    pass

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("handler failed", exc_info=context.error)
        if isinstance(update, Update) and update.effective_message:
            try:
                await update.effective_message.reply_text("Something broke on my side. Try again in a minute.")
            except TelegramError:
                pass


def build_app(
    cfg: Config,
    store: Store,
    whois: WhoisClient,
    *,
    base_url: str | None = None,
    claim_worker=None,
) -> Application:
    watcher = Watcher(store, whois)
    h = BotHandlers(cfg, store, whois, watcher, claim_worker)

    builder = (
        ApplicationBuilder()
        .token(cfg.token)
        .defaults(
            Defaults(
                parse_mode=ParseMode.HTML,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        )
    )
    if base_url:
        builder = builder.base_url(base_url)
    if claim_worker is not None:
        async def _post_init(app: Application) -> None:
            try:
                await claim_worker.start()
            except Exception:  # noqa: BLE001 - keep the bot up even if the browser fails
                log.exception("claim: could not start the browser; auto-fill disabled this run")

        async def _post_shutdown(app: Application) -> None:
            try:
                await claim_worker.stop()
            except Exception:  # noqa: BLE001
                log.exception("claim: error stopping the browser")

        builder = builder.post_init(_post_init).post_shutdown(_post_shutdown)
    app = builder.build()

    owner = filters.User(user_id=cfg.allowed_user_ids, allow_empty=False)
    app.add_handler(CommandHandler("start", h.start))
    app.add_handler(CommandHandler("help", h.help, filters=owner))
    app.add_handler(CommandHandler("check", h.check, filters=owner))
    app.add_handler(CommandHandler("watch", h.watch, filters=owner))
    app.add_handler(CommandHandler("unwatch", h.unwatch, filters=owner))
    app.add_handler(CommandHandler("list", h.show_list, filters=owner))
    app.add_handler(CommandHandler("login", h.login, filters=owner))
    app.add_handler(CommandHandler("reserve", h.reserve, filters=owner))
    app.add_handler(CommandHandler("status", h.status, filters=owner))
    app.add_handler(CommandHandler("debug", h.debug, filters=owner))
    app.add_handler(MessageHandler(owner & filters.TEXT & ~filters.COMMAND, h.check))
    app.add_handler(CallbackQueryHandler(h.on_button, pattern=BUTTON_DATA))
    app.add_error_handler(h.on_error)

    app.job_queue.run_repeating(
        h.sweep_job, interval=cfg.check_interval, first=15, name="sweep"
    )
    app.job_queue.run_repeating(
        h.hot_job, interval=cfg.fast_check_interval, first=25, name="hot"
    )
    app.job_queue.run_repeating(
        h.alarm_job, interval=cfg.alarm_interval, first=cfg.alarm_interval, name="alarm"
    )
    if cfg.digest_enabled:
        app.job_queue.run_repeating(
            h.digest_job, interval=86_400, first=_seconds_until_hour(cfg.digest_hour), name="digest"
        )
    if claim_worker is not None:
        app.job_queue.run_repeating(h.keepalive_job, interval=240, first=30, name="keepalive")
    app.bot_data["handlers"] = h
    return app
