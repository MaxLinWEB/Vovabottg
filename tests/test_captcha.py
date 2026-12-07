"""Unit tests for the captcha solver (no network, no real browser)."""

import unittest
from unittest.mock import AsyncMock, patch

from domainbot.captcha import CaptchaSolver


class FakeLocator:
    async def count(self):
        return 0


class FakeFrameLocator:
    def locator(self, _sel):
        return FakeLocator()


class FakePage:
    url = "https://nic.md/ro/login2/"
    injected = None

    def __init__(self, token: bool = True):
        self.token = token

    async def evaluate(self, js, *args):
        if args:
            FakePage.injected = args[0]
            return True
        if "data-sitekey" in js:
            return "SITEKEY"
        if "g-recaptcha" in js:
            return True
        return None

    def frame_locator(self, _sel):
        return FakeFrameLocator()

    async def wait_for_function(self, _js, timeout=0):
        if not self.token:
            raise RuntimeError("timeout")
        return True


class CaptchaSolverTest(unittest.IsolatedAsyncioTestCase):
    def test_none_disables(self):
        solver = CaptchaSolver("none")
        self.assertFalse(solver.enabled)

    def test_api_requires_key(self):
        self.assertFalse(CaptchaSolver("2captcha").enabled)
        self.assertTrue(CaptchaSolver("2captcha", "k").enabled)

    def test_auto_enabled(self):
        self.assertTrue(CaptchaSolver("auto").enabled)

    async def test_none_solve_is_false(self):
        self.assertFalse(await CaptchaSolver("none").solve(FakePage()))

    async def test_auto_solves_when_token_appears(self):
        self.assertTrue(await CaptchaSolver("auto").solve(FakePage(token=True)))

    async def test_auto_fails_when_no_token(self):
        solver = CaptchaSolver("auto", timeout=1)
        self.assertFalse(await solver.solve(FakePage(token=False)))

    async def test_api_injects_token(self):
        solver = CaptchaSolver("2captcha", "key", timeout=5)
        page = FakePage()
        with patch.object(solver, "_solve_api", AsyncMock(return_value="TOKEN123")):
            self.assertTrue(await solver.solve(page))
        self.assertEqual(FakePage.injected, "TOKEN123")

    async def test_api_no_token_leaves_empty(self):
        solver = CaptchaSolver("2captcha", "key", timeout=5)
        FakePage.injected = None
        with patch.object(solver, "_solve_api", AsyncMock(return_value=None)):
            self.assertFalse(await solver.solve(FakePage()))
        self.assertIsNone(FakePage.injected)


if __name__ == "__main__":
    unittest.main()
