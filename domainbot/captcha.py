"""reCAPTCHA v2 handling for nic.md's login and reservation forms.

Two strategies, chosen by CAPTCHA_PROVIDER:

- ``auto``   (default): a real, persistent Chromium in a wide window usually
  gets the "I'm not a robot" checkbox to tick itself. We click it (when there
  is one) and wait for Google to fill the hidden ``g-recaptcha-response`` box.
  Free, but on a headless server Google may throw an image challenge; that is
  what the API provider is for.

- ``2captcha`` / ``capsolver``: send the sitekey + page URL to a solving
  service, get a token back, and inject it. Works headless, costs a few cents
  per solve. This is the reliable "everything scripted, runs on a server,
  manage from the phone" path.

- ``none``: don't touch the captcha at all (leave it for a human).

The solver never depends on Playwright types so it can be unit-tested with a
fake page.
"""

from __future__ import annotations

import asyncio
import logging
import re

import httpx

log = logging.getLogger(__name__)

# The hidden textarea Google's widget fills in. nic.md's PHP reads this on POST.
RESPONSE_SELECTOR = 'textarea[name="g-recaptcha-response"], textarea#g-recaptcha-response'

# JS that writes a solved token into every response field and fires the widget's
# data-callback, so form validation (which runs on callback) also passes.
_INJECT_JS = """
(token) => {
  const boxes = document.querySelectorAll(
    'textarea[name="g-recaptcha-response"], textarea#g-recaptcha-response'
  );
  boxes.forEach((t) => {
    t.style.display = 'block';
    t.value = token;
    t.innerHTML = token;
  });
  // Some nic.md pages keep the token in a hidden input instead.
  document
    .querySelectorAll('input[name="g-recaptcha-response"]')
    .forEach((i) => { i.value = token; });
  try {
    if (window.___grecaptcha_cfg && window.___grecaptcha_cfg.clients) {
      const clients = window.___grecaptcha_cfg.clients;
      for (const key in clients) {
        const client = clients[key];
        const walk = (obj) => {
          if (!obj || typeof obj !== 'object') return;
          for (const k in obj) {
            const v = obj[k];
            if (v && typeof v === 'object' && typeof v.callback === 'function') {
              v.callback(token);
              return true;
            }
          }
          return false;
        };
        for (const k in client) { if (walk(client[k])) return; }
      }
    }
  } catch (e) { /* callback is optional */ }
  return boxes.length > 0;
}
"""


def _first_match(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1) if m else None


class CaptchaSolver:
    def __init__(
        self,
        provider: str = "auto",
        api_key: str = "",
        timeout: int = 120,
    ) -> None:
        self.provider = (provider or "auto").strip().lower()
        self.api_key = (api_key or "").strip()
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        if self.provider in ("none", "off", "disabled"):
            return False
        if self.provider in ("2captcha", "capsolver"):
            return bool(self.api_key)
        return True

    async def solve(self, page, sitekey: str | None = None, pageurl: str | None = None) -> bool:
        """Try to fill a reCAPTCHA v2 on `page`. True if a token is in place."""
        if not self.enabled:
            return False
        sitekey = sitekey or await self._sitekey(page)
        pageurl = pageurl or (page.url if page is not None else None)

        if self.provider in ("2captcha", "capsolver"):
            token = await self._solve_api(sitekey, pageurl)
            if not token:
                log.warning("captcha: %s returned no token", self.provider)
                return False
            try:
                await page.evaluate(_INJECT_JS, token)
            except Exception as exc:  # noqa: BLE001 - page may have navigated
                log.info("captcha: could not inject token (%s)", exc)
                return False
            return True

        # auto: click the checkbox if it exists, then wait for Google to answer.
        return await self._solve_auto(page, sitekey)

    # -- helpers ----------------------------------------------------------

    async def _sitekey(self, page) -> str:
        """Read the widget's data-sitekey, falling back to nic.md's known key."""
        try:
            key = await page.evaluate(
                """() => {
                    const el = document.querySelector('.g-recaptcha');
                    return el ? el.getAttribute('data-sitekey') : null;
                }"""
            )
            if key:
                return key
        except Exception:  # noqa: BLE001
            pass
        # nic.md uses one login/registration key across the site.
        return "6Lfh3DUUAAAAANBRCCDsqYwcXGRxzqfHbFJTpjN5"

    async def _solve_auto(self, page, sitekey: str) -> bool:
        # Click the "I'm not a robot" checkbox inside the anchor iframe, if any.
        # nic.md uses reCAPTCHA *Enterprise*, whose iframe is
        # recaptcha/enterprise/anchor (not recaptcha/api2/anchor); match both.
        try:
            anchor = page.frame_locator('iframe[src*="recaptcha"][src*="anchor"]')
            box = anchor.locator("#recaptcha-anchor")
            try:
                await box.wait_for(state="visible", timeout=10_000)
            except Exception:  # noqa: BLE001 - widget may need a moment or not exist
                pass
            if await box.count():
                await box.scroll_into_view_if_needed(timeout=3_000)
                await box.click(timeout=5_000)
                log.info("captcha: clicked the reCAPTCHA checkbox")
                await page.wait_for_timeout(2_000)
                checked = await box.get_attribute("aria-checked")
                log.info("captcha: checkbox aria-checked=%s", checked)
                if checked != "true":
                    # A second click often clears a transient "try again" state.
                    try:
                        await box.click(timeout=3_000)
                    except Exception:  # noqa: BLE001
                        pass
            else:
                log.info("captcha: no checkbox found in the anchor iframe")
        except Exception as exc:  # noqa: BLE001
            log.info("captcha: no checkbox to click (%s)", exc)

        # Wait for a token (Google fills it either instantly or after the challenge).
        try:
            await page.wait_for_function(
                f"""() => {{
                    const b = document.querySelector({RESPONSE_SELECTOR!r});
                    return b && b.value && b.value.length > 20;
                }}""",
                timeout=self.timeout * 1000,
            )
            log.info("captcha: auto-solved")
            return True
        except Exception:  # noqa: BLE001
            log.warning("captcha: auto-solve timed out after %ss", self.timeout)
            return False

    async def _solve_api(self, sitekey: str, pageurl: str) -> str | None:
        if not sitekey or not pageurl:
            return None
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                if self.provider == "capsolver":
                    return await self._capsolver(client, sitekey, pageurl)
                return await self._twocaptcha(client, sitekey, pageurl)
        except httpx.HTTPError as exc:
            log.warning("captcha: %s request failed: %s", self.provider, exc)
            return None

    async def _twocaptcha(self, client: httpx.AsyncClient, sitekey: str, pageurl: str) -> str | None:
        resp = await client.post(
            "https://2captcha.com/in.php",
            data={
                "key": self.api_key,
                "method": "userrecaptcha",
                "googlekey": sitekey,
                "pageurl": pageurl,
                "json": 1,
            },
        )
        data = resp.json()
        if data.get("status") != 1:
            log.warning("captcha: 2captcha create failed: %s", data.get("request"))
            return None
        task_id = data["request"]
        log.info("captcha: 2captcha task %s queued", task_id)

        deadline = asyncio.get_event_loop().time() + self.timeout
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(5)
            poll = await client.get(
                "https://2captcha.com/res.php",
                params={"key": self.api_key, "action": "get", "id": task_id, "json": 1},
            )
            payload = poll.json()
            if payload.get("status") == 1:
                return payload["request"]
            if payload.get("request") not in ("CAPCHA_NOT_READY", "CAPTCHA_NOT_READY"):
                log.warning("captcha: 2captcha solve failed: %s", payload.get("request"))
                return None
        log.warning("captcha: 2captcha timed out")
        return None

    async def _capsolver(self, client: httpx.AsyncClient, sitekey: str, pageurl: str) -> str | None:
        create = await client.post(
            "https://api.capsolver.com/createTask",
            json={
                "clientKey": self.api_key,
                "task": {
                    "type": "ReCaptchaV2TaskProxyLess",
                    "websiteURL": pageurl,
                    "websiteKey": sitekey,
                },
            },
        )
        data = create.json()
        if data.get("errorId"):
            log.warning("captcha: capsolver create failed: %s", data.get("errorDescription"))
            return None
        task_id = data.get("taskId")
        if not task_id:
            return None
        log.info("captcha: capsolver task %s queued", task_id)

        deadline = asyncio.get_event_loop().time() + self.timeout
        while asyncio.get_event_loop().time() < deadline:
            await asyncio.sleep(3)
            poll = await client.post(
                "https://api.capsolver.com/getTaskResult",
                json={"clientKey": self.api_key, "taskId": task_id},
            )
            payload = poll.json()
            if payload.get("status") == "ready":
                return payload.get("solution", {}).get("gRecaptchaResponse")
            if payload.get("status") == "failed" or payload.get("errorId"):
                log.warning("captcha: capsolver solve failed: %s", payload)
                return None
        log.warning("captcha: capsolver timed out")
        return None
