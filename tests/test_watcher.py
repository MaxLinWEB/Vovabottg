import unittest

from domainbot.store import Store
from domainbot.watcher import OUTAGE_AFTER_SWEEPS, Watcher
from domainbot.whois import Result, Status, WhoisClient


def taken(d, state="OK", expires="2027-01-01"):
    return Result(d, Status.TAKEN, state=state, expires=expires)


def free(d):
    return Result(d, Status.FREE)


def error(d):
    return Result(d, Status.ERROR, detail="timeout")


class FakeWhois(WhoisClient):
    """Answers from a dict; a list value is consumed one answer per lookup."""

    def __init__(self, answers):
        super().__init__()
        self.answers = answers
        self.calls = []

    async def check(self, domain):
        self.calls.append(domain)
        a = self.answers[domain]
        return a.pop(0) if isinstance(a, list) else a


class Outbox:
    def __init__(self, fail=False):
        self.sent = []
        self.available = []
        self.fail = fail

    async def __call__(self, chat_id, text, available):
        if self.fail:
            return False
        self.sent.append((chat_id, text))
        self.available.append(available)
        return True


class WatcherTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.out = Outbox()

    def watcher(self, answers):
        self.whois = FakeWhois(answers)
        return Watcher(self.store, self.whois)

    async def test_first_check_is_a_silent_baseline(self):
        self.store.add(1, "shop")
        await self.watcher({"shop": taken("shop")}).sweep(self.out)
        self.assertEqual(self.out.sent, [])
        self.assertEqual(self.store.for_chat(1)[0].status, "taken")

    async def test_taken_to_free_alerts_after_a_confirming_recheck(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        w = self.watcher({"shop": free("shop")})
        stats = await w.sweep(self.out)
        self.assertEqual(stats["alerts"], 1)
        self.assertEqual(self.whois.calls, ["shop", "shop"])
        self.assertIn("AVAILABLE", self.out.sent[0][1])
        self.assertEqual(self.out.available, ["shop"])  # -> Get it buttons
        # and only once
        await w.sweep(self.out)
        self.assertEqual(len(self.out.sent), 1)

    async def test_free_that_fails_the_recheck_is_not_alerted_or_stored(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        await self.watcher({"shop": [free("shop"), taken("shop")]}).sweep(self.out)
        self.assertEqual(self.out.sent, [])
        self.assertEqual(self.store.for_chat(1)[0].status, "taken")

    async def test_free_to_taken_alerts(self):
        self.store.add(1, "shop")
        self.store.record(1, free("shop"))
        await self.watcher({"shop": taken("shop")}).sweep(self.out)
        self.assertIn("just registered", self.out.sent[0][1])
        self.assertEqual(self.out.available, [None])

    async def test_state_change_alerts_but_renewal_is_quiet(self):
        self.store.add(1, "a")
        self.store.add(1, "b")
        self.store.record(1, taken("a", state="OK"))
        self.store.record(1, taken("b", expires="2027-01-01"))
        await self.watcher({"a": taken("a", state="Expired"), "b": taken("b", expires="2028-01-01")}).sweep(self.out)
        self.assertEqual(len(self.out.sent), 1)
        self.assertIn("OK → Expired", self.out.sent[0][1])
        self.assertEqual({w.domain: w.expires for w in self.store.for_chat(1)}["b"], "2028-01-01")

    async def test_error_changes_nothing(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        await self.watcher({"shop": error("shop")}).sweep(self.out)
        self.assertEqual(self.out.sent, [])
        self.assertEqual(self.store.for_chat(1)[0].status, "taken")

    async def test_failed_delivery_is_retried_next_sweep(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        w = self.watcher({"shop": free("shop")})
        await w.sweep(Outbox(fail=True))
        self.assertEqual(self.store.for_chat(1)[0].status, "taken")
        await w.sweep(self.out)
        self.assertEqual(len(self.out.sent), 1)

    async def test_one_lookup_per_domain_for_many_chats(self):
        for chat in (1, 2):
            self.store.add(chat, "shop")
            self.store.record(chat, taken("shop"))
        await self.watcher({"shop": free("shop")}).sweep(self.out)
        self.assertEqual(self.whois.calls, ["shop", "shop"])  # lookup + one confirmation
        self.assertEqual(sorted(c for c, _ in self.out.sent), [1, 2])

    async def test_outage_announced_once_then_recovery(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        w = self.watcher({"shop": error("shop")})
        for _ in range(OUTAGE_AFTER_SWEEPS + 2):
            await w.sweep(self.out)
        self.assertEqual(len(self.out.sent), 1)
        self.assertIn("can't get answers", self.out.sent[0][1])
        self.whois.answers["shop"] = taken("shop")
        await w.sweep(self.out)
        self.assertIn("answers again", self.out.sent[-1][1])

    async def test_unwatched_during_the_lookup_gets_no_alert(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        w = self.watcher({"shop": free("shop")})
        original = self.whois.check

        async def unwatch_midway(domain):
            self.store.remove(1, "shop")
            return await original(domain)

        self.whois.check = unwatch_midway
        await w.sweep(self.out)
        self.assertEqual(self.out.sent, [])

    async def test_undelivered_outage_notice_is_retried(self):
        self.store.add(1, "shop")
        self.store.record(1, taken("shop"))
        w = self.watcher({"shop": error("shop")})
        for _ in range(OUTAGE_AFTER_SWEEPS):
            await w.sweep(Outbox(fail=True))
        await w.sweep(self.out)
        self.assertEqual(len(self.out.sent), 1)

    async def test_empty_watchlist_does_no_lookups(self):
        stats = await self.watcher({}).sweep(self.out)
        self.assertEqual(stats["domains"], 0)

    async def test_hot_domains_picks_names_near_their_free_date(self):
        from datetime import date, timedelta
        soon = (date.today() - timedelta(days=28)).isoformat()   # could free ~2 days from now
        far = (date.today() + timedelta(days=200)).isoformat()
        for name, result in (("soon", taken("soon", expires=soon)),
                             ("far", taken("far", expires=far)),
                             ("freed", free("freed"))):
            self.store.add(1, name)
            self.store.record(1, result)
        self.assertEqual(self.watcher({}).hot_domains(2), {"soon"})

    async def test_sweep_only_limits_lookups_to_the_hot_set(self):
        for name in ("a", "b"):
            self.store.add(1, name)
            self.store.record(1, taken(name))
        w = self.watcher({"a": free("a"), "b": free("b")})
        await w.sweep(self.out, only={"a"})
        self.assertEqual(self.whois.calls, ["a", "a"])  # 'a' + its confirm; 'b' untouched
        self.assertEqual(self.out.available, ["a"])


if __name__ == "__main__":
    unittest.main()
