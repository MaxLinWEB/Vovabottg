"""Availability lookups against nic.md's public WHOIS server (TCP port 43).

No account and no login: the registry answers anyone, so nothing here can be
signed out. Replies seen from whois.nic.md:

    taken    'Domain state:   OK' ... 'Expires on:     2027-05-02'
    expired  'Domain state:   RedemptionPeriod' ... 'Expired on:  2026-11-08'
    free     'No entries found [ No match for ]'
    invalid  'Not valid domain name'
"""

from __future__ import annotations

import asyncio
import enum
import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)

MAX_REPLY_BYTES = 64 * 1024

_STATE = re.compile(r"^Domain state:\s*(.+?)\s*$", re.MULTILINE)
# "Expires on:" for active names, "Expired on:" once the registry marks them expired.
_EXPIRES = re.compile(r"^Expire[sd] on:\s*(\S+)", re.MULTILINE)


class Status(str, enum.Enum):
    FREE = "free"
    TAKEN = "taken"
    INVALID = "invalid"
    ERROR = "error"  # no usable answer; never treated as a change


@dataclass(frozen=True)
class Result:
    domain: str  # bare label, without ".md"
    status: Status
    state: str | None = None  # registry state of a taken name, e.g. "OK"
    expires: str | None = None  # "YYYY-MM-DD" for a taken name
    detail: str | None = None  # what went wrong, for ERROR


def parse(domain: str, text: str) -> Result:
    if "No entries found" in text:
        return Result(domain, Status.FREE)
    if "Not valid domain name" in text:
        return Result(domain, Status.INVALID)
    state = _STATE.search(text)
    if state:
        expires = _EXPIRES.search(text)
        return Result(
            domain,
            Status.TAKEN,
            state=state.group(1),
            expires=expires.group(1) if expires else None,
        )
    return Result(domain, Status.ERROR, detail="unrecognised WHOIS reply")


class WhoisClient:
    def __init__(
        self,
        host: str = "whois.nic.md",
        port: int = 43,
        timeout: float = 10.0,
        retries: int = 2,
        concurrency: int = 3,
        backoff: float = 1.5,
    ) -> None:
        self.host = host
        self.port = port
        self.timeout = timeout
        self.retries = retries
        self.backoff = backoff
        self._slots = asyncio.Semaphore(concurrency)

    async def _query(self, name: str) -> str:
        """One lookup: connect, send, read to EOF, all within self.timeout."""
        return await asyncio.wait_for(self._exchange(name), self.timeout)

    async def _exchange(self, name: str) -> str:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(f"{name}\r\n".encode("ascii"))
            await writer.drain()
            chunks: list[bytes] = []
            size = 0
            while size < MAX_REPLY_BYTES:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            return b"".join(chunks).decode("utf-8", errors="replace")
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def check(self, domain: str) -> Result:
        """Look up one bare label. Never raises: failures come back as ERROR."""
        last_error = "no attempt made"
        async with self._slots:
            for attempt in range(self.retries + 1):
                if attempt:
                    await asyncio.sleep(self.backoff * 2 ** (attempt - 1))
                try:
                    text = await self._query(f"{domain}.md")
                except (OSError, asyncio.TimeoutError) as exc:
                    last_error = f"{type(exc).__name__}: {exc}".strip(": ")
                    log.info("WHOIS attempt %d for %s.md failed: %s", attempt + 1, domain, last_error)
                    continue
                result = parse(domain, text)
                if result.status is not Status.ERROR:
                    return result
                last_error = result.detail or "unrecognised WHOIS reply"
                log.warning("unrecognised WHOIS reply for %s.md: %r", domain, text[:300])
        return Result(domain, Status.ERROR, detail=last_error)

    async def check_many(self, domains: list[str]) -> list[Result]:
        return list(await asyncio.gather(*(self.check(d) for d in domains)))
