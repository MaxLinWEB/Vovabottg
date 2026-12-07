"""Turning what someone types into a bare .md label."""

from __future__ import annotations

import re

_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://")
_SEPARATORS = re.compile(r"[\s,;]+")


def normalize(raw: str) -> str | None:
    """Return the bare label ("example") or None if it can't be a .md name.

    Accepts "Example", "example.md", "www.example.md", "https://example.md/page".
    Names with other dots in them ("a.b", "x.com") are rejected: .md names
    are registered at the second level only.
    """
    s = raw.strip().lower()
    s = _SCHEME.sub("", s)
    s = re.split(r"[/?#]", s, maxsplit=1)[0].rstrip(".")
    if s.endswith(".md"):
        s = s[:-3]
    if s.startswith("www."):
        s = s[4:]
    if not s or "." in s:
        return None
    try:
        s = s.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return s if _LABEL.match(s) else None


def split_input(text: str) -> list[str]:
    """Split a message into candidate names: spaces, commas, semicolons, new lines."""
    return [t for t in _SEPARATORS.split(text) if t]
