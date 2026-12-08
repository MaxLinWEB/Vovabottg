"""Drive a nic.md browser end to end: auto-login, then auto-reserve.

The bot can now do the whole thing on its own:

- Log in with the email + password from the environment (``NIC_EMAIL`` /
  ``NIC_PASSWORD``), reusing a persistent browser profile so it normally stays
  logged in.
- Handle the reCAPTCHA on login and on the reservation step (see captcha.py:
  a real wide browser in "auto" mode, or a solving service in headless mode).
- Fill the registration wizard, tick the terms, solve the last captcha and press
  "Rezervare Domeniu" itself, so the domain is held (~6 days) waiting for you to
  pay. It messages you the payment link when it's done.

What it still does not do: pay. The last step is yours.
"""

from __future__ import annotations

import asyncio
import os
import enum
import logging
import socket
from dataclasses import dataclass
from pathlib import Path

from playwright.async_api import (
    BrowserContext,
    Page,
    TimeoutError as PWTimeout,
    Error as PWError,
    async_playwright,
)

from .captcha import CaptchaSolver

log = logging.getLogger(__name__)

BASE = "https://nic.md"
MY_DOMAINS = f"{BASE}/ro/my-domains/"
LOGIN = f"{BASE}/ro/login2/"
DOMAIN_CHECK = f"{BASE}/ro/domain/"
SETTINGS = f"{BASE}/ro/settings/"

RESERVE_TEXT = "Rezervare Domeniu"
ACCEPT_IDS = ("accept_terms", "accept_terms2", "accept_protect_data")
NAV_TIMEOUT = 30_000

# What a .md registered by this bot points at unless NIC_NAMESERVERS overrides it.
DEFAULT_NAMESERVERS = ("ns.ihostmd.net", "ns.ihostmd.com")

# The reservation wizard is a single page of tabbed steps, switched by the
# stepper links at the top. Their running order is registrant, billing,
# technical, nameservers -- note the DOM ids are NOT in that visual order.
STEP_REGISTRANT = "#w3-1"
STEP_BILLING = "#w3-3"
STEP_TECHNICAL = "#w3-2"
STEP_NAMESERVERS = "#w3-4"  # this step also holds the captcha + "Rezervare Domeniu"
# Each step has its own import button: step 1 copies the account's profile
# contacts; billing and technical copy the registrant contacts we just filled.
IMPORT_PROFILE = "#copy_data_form_profile"
IMPORT_ADMIN_BILLING = "#copy_form_values"
IMPORT_ADMIN_TECHNICAL = "#copy_form_values_teh"

# Run before every page: make the automated Chromium look like a normal browser
# (helps the reCAPTCHA "auto" mode, and the site's bot checks, pass).
_STEALTH_JS = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['ro-RO', 'ro', 'en-US', 'en'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
window.chrome = window.chrome || { runtime: {} };
"""


def _resolve(host: str) -> str | None:
    """IPv4 of a nameserver host, or None if it doesn't resolve."""
    try:
        return socket.gethostbyname(host)
    except OSError:
        return None


class PrepareStatus(str, enum.Enum):
    RESERVED = "reserved"      # clicked "Rezervare Domeniu"; domain held, waiting to pay
    READY = "ready"            # filled and advanced to the captcha/Rezervare step (not clicked)
    PARTIAL = "partial"        # filled something but couldn't reach the last step
    NEEDS_LOGIN = "needs_login"
    NOT_AVAILABLE = "not_available"
    INVALID = "invalid"
    ERROR = "error"


@dataclass(frozen=True)
class PrepareOutcome:
    domain: str
    status: PrepareStatus
    detail: str | None = None  # payment URL when RESERVED, else an explanation


class ClaimWorker:
    """One persistent browser. Not thread-safe; every public call is serialised
    by an internal lock."""

    def __init__(
        self,
        profile_dir: Path | str,
        headless: bool = False,
        *,
        email: str | None = None,
        password: str | None = None,
        captcha: CaptchaSolver | None = None,
        proxy: str | None = None,
        auto_reserve: bool = True,
    ) -> None:
        self.profile_dir = str(profile_dir)
        self.headless = headless
        self.email = (email or "").strip()
        self.password = password or ""
        self.captcha = captcha or CaptchaSolver("none")
        self.proxy = (proxy or "").strip() or None
        self.auto_reserve = auto_reserve
        self._lock = asyncio.Lock()
        self._pw = None
        self._ctx: BrowserContext | None = None
        self._page: Page | None = None
        self.last_error: str | None = None
        # The account's IDNP/IDNO, read once from Setări Cont. nic.md's own
        # "Import din cont" does not copy it into the registration wizard.
        self._fiscal_code: str | None = None

    # -- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        Path(self.profile_dir).mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()
        await self._launch_context()

    async def _launch_context(self) -> None:
        assert self._pw is not None
        # A full-width desktop window matters: at narrow widths nic.md switches to
        # a responsive layout that misplaces the reCAPTCHA overlay, so the login
        # challenge can't be clicked. Headful -> maximised, no fixed viewport.
        args = ["--disable-blink-features=AutomationControlled"]
        kwargs: dict = {"headless": self.headless}
        if self.headless:
            kwargs["viewport"] = {"width": 1440, "height": 1000}
        else:
            kwargs["no_viewport"] = True
            # --start-maximized is the goal; --window-size is a wide fallback in case
            # Chromium ignores maximise, so the window is never left narrow.
            args += ["--start-maximized", "--window-size=1600,1000"]
        if self.proxy:
            kwargs["proxy"] = {"server": self.proxy}
        self._ctx = await self._pw.chromium.launch_persistent_context(
            self.profile_dir, args=args, **kwargs
        )
        await self._ctx.add_init_script(_STEALTH_JS)
        self._page = self._ctx.pages[0] if self._ctx.pages else await self._ctx.new_page()
        log.info(
            "claim: browser ready (profile %s, headless=%s, captcha=%s, proxy=%s)",
            self.profile_dir, self.headless, self.captcha.provider, bool(self.proxy),
        )

    async def stop(self) -> None:
        try:
            if self._ctx is not None:
                await self._ctx.close()
        except PWError:
            pass
        finally:
            if self._pw is not None:
                await self._pw.stop()
        log.info("claim: browser stopped")

    # -- browser liveness -------------------------------------------------

    async def _open_pages(self) -> list[Page]:
        if self._ctx is None:
            return []
        try:
            return [p for p in self._ctx.pages if not p.is_closed()]
        except PWError:
            return []

    async def _live_page(self) -> Page:
        """A usable page, reusing an open tab or reopening the browser if it was closed."""
        pages = await self._open_pages()
        if pages:
            self._page = pages[0]
            return self._page
        if self._ctx is not None:
            try:
                self._page = await self._ctx.new_page()
                return self._page
            except PWError:
                pass
        await self._relaunch()
        return self._page  # type: ignore[return-value]

    async def _relaunch(self) -> None:
        try:
            if self._ctx is not None:
                await self._ctx.close()
        except PWError:
            pass
        if self._pw is None:
            self._pw = await async_playwright().start()
        await self._launch_context()
        log.info("claim: browser had been closed; reopened it (still logged in from the profile)")

    async def _goto(self, url: str) -> Page:
        try:
            page = await self._live_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        except PWError as exc:
            if "closed" not in str(exc).lower():
                raise
            await self._relaunch()
            page = await self._live_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        return page

    async def _logged_in_on(self, page: Page) -> bool:
        if "login" in page.url:
            return False
        try:
            body = (await page.inner_text("body")).lower()
        except PWError:
            return False
        # "Contul Meu" is in nic.md's header on every page (also logged out), so it
        # proves nothing. Logged in = the account list ("Ai în cont N domenii") or the
        # "Domeniile mele" link without the "Intră în cont" login link.
        if "ai în cont" in body or "ai in cont" in body:
            return True
        return "domeniile mele" in body and "intră în cont" not in body and "intra in cont" not in body

    # -- login ------------------------------------------------------------

    async def is_logged_in(self) -> bool:
        async with self._lock:
            try:
                page = await self._goto(MY_DOMAINS)
                return await self._logged_in_on(page)
            except (PWTimeout, PWError):
                log.warning("claim: couldn't check login state")
                return False

    async def login(self) -> bool:
        """Log in with the stored credentials (solving the captcha). True on success."""
        async with self._lock:
            return await self._login()

    async def open_login(self) -> bool:
        """Log in automatically; if that isn't possible, show the login page so a
        human can finish it. Returns True if we're logged in afterwards."""
        async with self._lock:
            try:
                if await self._login():
                    self.last_error = None
                    return True
            except (PWTimeout, PWError) as exc:
                self.last_error = f"{type(exc).__name__}: {exc}".splitlines()[0]
                log.warning("claim: auto-login failed: %s", exc)
            except Exception as exc:  # noqa: BLE001 - report it instead of hiding
                self.last_error = f"{type(exc).__name__}: {exc}".splitlines()[0]
                log.exception("claim: auto-login crashed")
            page = await self._goto(LOGIN)
            await self._bring_front(page)
            return False

    async def snapshot(self) -> tuple[str, bytes | None]:
        """Current page URL plus a PNG screenshot, for /debug. Never raises."""
        async with self._lock:
            pages = await self._open_pages()
            if not pages:
                return "no browser window is open", None
            page = pages[0]
            self._page = page
            try:
                png = await page.screenshot(type="png")
            except PWError:
                png = None
            return page.url or "", png

    async def _login(self) -> bool:
        page = await self._goto(MY_DOMAINS)
        if await self._logged_in_on(page):
            return True
        if not (self.email and self.password):
            self.last_error = "NIC_EMAIL / NIC_PASSWORD is empty in .env"
            log.info("claim: no credentials set; login needs a human")
            return False

        page = await self._goto(LOGIN)
        await page.fill('input[name="login_email"]', self.email)
        await page.fill('input[name="login_password"]', self.password)

        if not await self._solve_captcha(page):
            self.last_error = "login captcha wasn't solved automatically"
            log.warning("claim: login captcha not solved; asking for a human")
            await self._bring_front(page)
            return False

        try:
            await page.click(
                'input[type="submit"][value*="Intr"], button[type="submit"], '
                'form[name="login_form"] input[type="submit"]'
            )
        except PWError:
            await page.press('input[name="login_password"]', "Enter")
        await page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT)
        await page.wait_for_timeout(1_200)

        page = await self._goto(MY_DOMAINS)
        ok = await self._logged_in_on(page)
        log.info("claim: auto-login %s", "ok" if ok else "failed")
        if not ok:
            await self._bring_front(page)
        return ok

    async def keep_alive(self) -> bool:
        """Reload the account page to keep the session warm. Tries an auto-login
        when logged out. Never reopens a closed window. Returns logged-in state."""
        async with self._lock:
            pages = await self._open_pages()
            if not pages:
                return False
            page = pages[0]
            self._page = page
            try:
                if "login" in (page.url or ""):
                    return await self._login()
                await page.goto(MY_DOMAINS, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
                if await self._logged_in_on(page):
                    return True
                return await self._login()
            except (PWTimeout, PWError):
                return False

    # -- reserve ----------------------------------------------------------

    async def prepare(self, domain: str) -> PrepareOutcome:
        """Search, fill the wizard, solve the final captcha and (if auto_reserve)
        press Rezervare. Falls back to READY if the captcha couldn't be solved."""
        async with self._lock:
            try:
                outcome = await self._prepare(domain)
                log.info("claim: prepare %s.md -> %s", domain, outcome.status.value)
                return outcome
            except PWTimeout:
                log.warning("claim: timeout preparing %s.md", domain)
                return PrepareOutcome(domain, PrepareStatus.ERROR, "nic.md was too slow")
            except Exception as exc:  # noqa: BLE001 - never crash the bot loop
                log.exception("claim: failed preparing %s.md", domain)
                return PrepareOutcome(domain, PrepareStatus.ERROR, type(exc).__name__)

    async def _load_fiscal_code(self) -> str | None:
        """Read the account's Cod fiscal (IDNP/IDNO) from Setări Cont."""
        if self._fiscal_code:
            return self._fiscal_code
        try:
            page = await self._goto(SETTINGS)
            value = (await page.input_value('input[name="fiscal_code"]')).strip()
            if value:
                self._fiscal_code = value
                log.info("claim: fiscal code loaded from the account profile")
        except (PWTimeout, PWError):
            log.info("claim: couldn't read the fiscal code from Setări Cont")
        return self._fiscal_code

    async def _fill_fiscal(self, page: Page, fiscal: str | None) -> None:
        """Fill the company IDNO / fiscal code that Import din cont leaves empty."""
        if not fiscal:
            return
        for field in ("org_idno", "bill_idno"):
            loc = page.locator(f'input[name="{field}"]').first
            try:
                if (
                    await loc.count()
                    and await loc.is_visible()
                    and not (await loc.input_value()).strip()
                ):
                    await loc.fill(fiscal, timeout=3_000)
                    await loc.dispatch_event("input")
                    await loc.dispatch_event("change")
                    log.info("claim: filled %s", field)
            except PWError:
                log.info("claim: couldn't fill %s", field)

    async def _prepare(self, domain: str) -> PrepareOutcome:
        page = await self._goto(MY_DOMAINS)
        if not await self._logged_in_on(page):
            if not await self._login():
                return PrepareOutcome(domain, PrepareStatus.NEEDS_LOGIN)

        fiscal = await self._load_fiscal_code()

        page = await self._goto(DOMAIN_CHECK)
        await page.fill("input[name=domain_name]", domain)
        await page.click("form button[type=submit], form input[type=submit]")
        await page.wait_for_load_state("domcontentloaded")

        if "register-domain" not in page.url:
            body = (await page.inner_text("body")).lower()
            if "not valid" in body or "nu este valid" in body:
                return PrepareOutcome(domain, PrepareStatus.INVALID)
            return PrepareOutcome(domain, PrepareStatus.NOT_AVAILABLE)

        # Step 1 (registrant): copy the account's profile contacts, accept terms.
        await self._import(page, IMPORT_PROFILE)
        await self._fill_fiscal(page, fiscal)
        for cid in ACCEPT_IDS:
            await self._tick(page, cid)

        # Steps 2 and 3 (billing, technical): copy the registrant contacts so
        # their required fields aren't left empty and blocking the wizard.
        # Advance with the wizard's own "Următorul pas" button: it validates the
        # current step, which plain tab links (#w3-3 / #w3-2 / #w3-4) don't.
        if not await self._next_step(page):
            await self._open_step(page, STEP_BILLING)
        await self._import(page, IMPORT_ADMIN_BILLING)
        await self._fill_fiscal(page, fiscal)
        if not await self._next_step(page):
            await self._open_step(page, STEP_TECHNICAL)
        await self._import(page, IMPORT_ADMIN_TECHNICAL)
        if not await self._next_step(page):
            await self._open_step(page, STEP_NAMESERVERS)
        await self._fill_nameservers(page)
        await self._bring_front(page)

        if not await self._reserve_visible(page):
            return PrepareOutcome(
                domain,
                PrepareStatus.PARTIAL,
                "filled the form but couldn't reach the reservation step automatically",
            )

        if not self.auto_reserve:
            return PrepareOutcome(domain, PrepareStatus.READY)

        if not await self._solve_captcha(page):
            return PrepareOutcome(
                domain,
                PrepareStatus.READY,
                "captcha not solved automatically",
            )

        if await self._click_reserve(page):
            return await self._reserved_outcome(domain, page)
        return PrepareOutcome(
            domain,
            PrepareStatus.READY,
            "pressed Rezervare but couldn't confirm the result",
        )

    async def _reserved_outcome(self, domain: str, page: Page) -> PrepareOutcome:
        await page.wait_for_timeout(1_500)
        if await self._reserve_visible(page):
            # Still on the wizard: the captcha/validation probably failed. Retry once.
            if not await self._solve_captcha(page) or not await self._click_reserve(page):
                return PrepareOutcome(
                    domain, PrepareStatus.READY, "Rezervare didn't go through automatically"
                )
            await page.wait_for_timeout(1_500)
            if await self._reserve_visible(page):
                return PrepareOutcome(
                    domain, PrepareStatus.READY, "Rezervare didn't go through automatically"
                )

        # Reserved. The invoice/pay link lives on the account page.
        try:
            page = await self._goto(MY_DOMAINS)
            pay = await self._payment_url(page)
        except (PWTimeout, PWError):
            pay = None
        log.info("claim: reserved %s.md, pay at %s", domain, pay or MY_DOMAINS)
        return PrepareOutcome(domain, PrepareStatus.RESERVED, pay or MY_DOMAINS)

    async def _click_reserve(self, page: Page) -> bool:
        # The button is a text link/button; fall back to a submit input.
        try:
            btn = page.get_by_text(RESERVE_TEXT, exact=False).first
            if await btn.count():
                await btn.click(timeout=8_000)
            else:
                await page.locator('input[type="submit"], button[type="submit"]').last.click(
                    timeout=8_000
                )
        except PWError as exc:
            log.info("claim: couldn't click Rezervare (%s)", exc)
            return False
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=NAV_TIMEOUT)
        except PWTimeout:
            pass
        return True

    async def _payment_url(self, page: Page) -> str | None:
        """Find the pay/invoice link on the page we land on after reserving."""
        try:
            links = await page.eval_on_selector_all(
                "a[href]",
                "els => els.map(e => e.getAttribute('href'))",
            )
        except PWError:
            return None
        for href in links or []:
            low = (href or "").lower()
            if any(k in low for k in ("plat", "pay", "factur", "invoice", "checkout")):
                return href if href.startswith("http") else f"{BASE}{href}"
        return None

    # -- captcha ----------------------------------------------------------

    async def _solve_captcha(self, page: Page) -> bool:
        """Solve the reCAPTCHA present on this page (if any)."""
        try:
            has_widget = await page.evaluate(
                "() => !!(document.querySelector('.g-recaptcha') || "
                "document.querySelector('textarea[name=\"g-recaptcha-response\"]') || "
                "document.querySelector('textarea#g-recaptcha-response'))"
            )
        except PWError:
            has_widget = False
        if not has_widget:
            return True  # nothing to solve here
        return await self.captcha.solve(page)

    # -- wizard helpers ---------------------------------------------------

    async def _next_step(self, page: Page) -> bool:
        """Press the wizard's "Următorul pas" (it validates the step first)."""
        btn = page.locator(
            'a:has-text("Următorul pas"), button:has-text("Următorul pas")'
        ).first
        try:
            if await btn.count() and await btn.is_visible():
                await btn.click(timeout=6_000)
                await page.wait_for_timeout(1_000)
                return True
        except PWError as exc:
            log.info("claim: couldn't press Următorul pas (%s)", exc)
        return False

    async def _open_step(self, page: Page, anchor: str) -> None:
        try:
            await page.locator(f'a[href="{anchor}"]').first.click(timeout=5_000)
            await page.wait_for_timeout(700)
        except PWError:
            log.info("claim: couldn't open wizard step %s", anchor)

    async def _fill_nameservers(self, page: Page) -> None:
        """Step 4: put our nameservers (NIC_NAMESERVERS, comma-separated) into ns1..ns4.

        Falls back to DEFAULT_NAMESERVERS (ns.ihostmd.net / ns.ihostmd.com) so the
        bot still registers a working domain when the .env leaves it empty.
        """
        raw = os.environ.get("NIC_NAMESERVERS", "")
        hosts = [h.strip() for h in raw.replace(" ", ",").split(",") if h.strip()][:4]
        if not hosts:
            hosts = list(DEFAULT_NAMESERVERS)
        for i, host in enumerate(hosts, start=1):
            field = page.locator(
                f'[name="ns{i}_host"], [name="ns{i}"], '
                f'[name="nameserver{i}"], input[id="ns{i}_host"]'
            ).first
            try:
                if await field.count():
                    await field.fill(host, timeout=3_000)
                    await field.dispatch_event("input")
                    await field.dispatch_event("change")
                else:
                    log.info("claim: no nameserver field ns%d on the page", i)
            except PWError:
                log.info("claim: couldn't fill ns%d_host", i)
            # nic.md also has a required nsX_ip field; resolve the hostname.
            ip = _resolve(host)
            if ip:
                ip_field = page.locator(f'[name="ns{i}_ip"]').first
                try:
                    if await ip_field.count() and not (await ip_field.input_value()).strip():
                        await ip_field.fill(ip, timeout=3_000)
                        await ip_field.dispatch_event("input")
                        await ip_field.dispatch_event("change")
                except PWError:
                    log.info("claim: couldn't fill ns%d_ip", i)
        log.info("claim: nameservers set: %s", ", ".join(hosts))
        await page.wait_for_timeout(300)

    async def _import(self, page: Page, selector: str) -> None:
        btn = page.locator(selector).first
        try:
            if await btn.count() and await btn.is_visible():
                await btn.click(timeout=6_000)
                await page.wait_for_timeout(1_000)
        except PWError:
            log.info("claim: import button %s wasn't clickable", selector)

    async def _tick(self, page: Page, cid: str) -> None:
        box = page.locator(f"#{cid}")
        try:
            if await box.count():
                await box.check(timeout=3_000, force=True)
        except PWError:
            try:
                await page.click(f"label[for={cid}]", timeout=2_000)
            except PWError:
                log.info("claim: could not tick %s", cid)

    async def _reserve_visible(self, page: Page) -> bool:
        btn = page.get_by_text(RESERVE_TEXT, exact=False).first
        try:
            return bool(await btn.count()) and await btn.is_visible()
        except PWError:
            return False

    async def _bring_front(self, page: Page) -> None:
        try:
            await page.bring_to_front()
        except PWError:
            pass
