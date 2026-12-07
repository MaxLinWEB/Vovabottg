"""The periodic sweep: re-check every watched name and say what changed."""

from __future__ import annotations

import asyncio
import html
import logging
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta, timezone

from .store import Store, Watch
from .whois import Result, Status, WhoisClient

log = logging.getLogger(__name__)

# (chat_id, html_text, available_domain) -> delivered?
# available_domain is set when the message announces a name that just freed up,
# so the Telegram side can attach its "Get it" buttons.
Send = Callable[[int, str, "str | None"], Awaitable[bool]]

OUTAGE_AFTER_SWEEPS = 3  # all lookups failing this many sweeps in a row -> tell the user
GRACE_DAYS = 30  # a .md name stays recoverable ~30 days past expiry before it can free up


def expected_free(expires: str | None) -> date | None:
    """When a taken name could first become free: expiry + the grace period."""
    try:
        return datetime.strptime(expires or "", "%Y-%m-%d").date() + timedelta(days=GRACE_DAYS)
    except ValueError:
        return None


def _expiry(result: Result) -> str:
    return f", expires {html.escape(result.expires)}" if result.expires else ""


def alert_text(old: Watch, new: Result) -> str | None:
    """The message for a change, or None when nothing worth saying changed.

    A renewal (same state, new expiry date) is stored quietly.
    """
    name = f"<b>{new.domain}.md</b>"
    if new.status is Status.FREE and old.status != Status.FREE.value:
        return f"🚨🟢 {name} is AVAILABLE NOW — grab it before someone else does!"
    if new.status is Status.TAKEN and old.status == Status.FREE.value:
        return f"🔴 {name} was just registered by someone (state {html.escape(new.state or '?')}{_expiry(new)})."
    if new.status is Status.TAKEN and old.state != new.state:
        return (
            f"🟡 {name} changed state: {html.escape(old.state or '?')} → "
            f"{html.escape(new.state or '?')}{_expiry(new)}. It may be on its way to being released."
        )
    return None


class Watcher:
    def __init__(self, store: Store, whois: WhoisClient) -> None:
        self.store = store
        self.whois = whois
        self.failed_sweeps = 0
        self.outage_announced = False
        self._lock = asyncio.Lock()

    def hot_domains(self, within_days: int) -> set[str]:
        """Taken names whose expected free date is within `within_days` (or already
        past while still taken) — the ones worth checking more often."""
        today = datetime.now(timezone.utc).date()
        hot: set[str] = set()
        for w in self.store.all():
            if w.status != Status.TAKEN.value:
                continue
            free_on = expected_free(w.expires)
            if free_on is not None and (free_on - today).days <= within_days:
                hot.add(w.domain)
        return hot

    async def sweep(
        self,
        send: Send,
        only: set[str] | None = None,
        *,
        track_outage: bool = True,
        verbose: bool = True,
    ) -> dict[str, int]:
        async with self._lock:
            return await self._sweep(send, only, track_outage=track_outage, verbose=verbose)

    async def _sweep(
        self, send: Send, only: set[str] | None, *, track_outage: bool, verbose: bool
    ) -> dict[str, int]:
        watches = self.store.all()
        by_domain: dict[str, list[Watch]] = defaultdict(list)
        for w in watches:
            if only is not None and w.domain not in only:
                continue
            by_domain[w.domain].append(w)
        if not by_domain:
            return {"domains": 0, "alerts": 0, "errors": 0}

        started = time.monotonic()
        results = await self.whois.check_many(list(by_domain))
        alerts = errors = 0

        for result in results:
            if result.status is Status.ERROR:
                errors += 1
                log.warning("sweep: %s.md -> error (%s)", result.domain, result.detail)
                continue
            if result.status is Status.INVALID:
                log.warning("sweep: nic.md calls watched name %s.md invalid", result.domain)
                continue

            watchers = by_domain[result.domain]
            if result.status is Status.FREE and any(
                w.status is not None and w.status != Status.FREE.value for w in watchers
            ):
                # A false "available" is the worst mistake this bot can make: ask twice.
                confirm = await self.whois.check(result.domain)
                if confirm.status is not Status.FREE:
                    log.warning("sweep: %s.md looked free but the re-check said %s; skipping",
                                result.domain, confirm.status.value)
                    continue

            for snapshot in watchers:
                # Re-read: the chat may have run /unwatch or /watch while lookups were in flight.
                w = self.store.get(snapshot.chat_id, snapshot.domain)
                if w is None:
                    continue
                text = alert_text(w, result) if w.status is not None else None
                if text is not None:
                    available = result.domain if result.status is Status.FREE else None
                    if not await send(w.chat_id, text, available):
                        continue  # keep the old status so the next sweep tries again
                    alerts += 1
                    log.info("alert: %s.md %s -> %s/%s for chat %s",
                             result.domain, w.status, result.status.value, result.state, w.chat_id)
                self.store.record(w.chat_id, result)

        if track_outage:
            await self._track_outage(send, total=len(results), errors=errors)
        if verbose or alerts or errors:
            log.info("sweep%s: %d domains, %d alerts, %d errors, %.1fs",
                     "" if only is None else " (hot)", len(results), alerts, errors,
                     time.monotonic() - started)
        return {"domains": len(results), "alerts": alerts, "errors": errors}

    async def _track_outage(self, send: Send, total: int, errors: int) -> None:
        if errors == total:
            self.failed_sweeps += 1
            if self.failed_sweeps >= OUTAGE_AFTER_SWEEPS and not self.outage_announced:
                log.error("WHOIS unreachable for %d sweeps in a row", self.failed_sweeps)
                self.outage_announced = await self._broadcast(
                    send,
                    "⚠️ I can't get answers from nic.md WHOIS right now, so watching is paused. "
                    "I'll tell you when it's back.",
                )
            return
        if self.outage_announced:
            await self._broadcast(send, "✅ nic.md WHOIS answers again. Watching resumed.")
        self.failed_sweeps = 0
        self.outage_announced = False

    async def _broadcast(self, send: Send, text: str) -> bool:
        """Send to every chat with a watchlist. True if at least one got it."""
        delivered = False
        for chat_id in self.store.chats():
            delivered = await send(chat_id, text, None) or delivered
        return delivered
