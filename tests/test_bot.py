"""The real handlers inside python-telegram-bot, against a fake Telegram Bot API on localhost."""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs

from telegram import Update
from telegram.ext import CallbackContext

from domainbot.bot import build_app
from domainbot.config import Config
from domainbot.store import Store

from tests.test_watcher import FakeWhois, free, taken

OWNER = 111
STRANGER = 222


class FakeTelegram(BaseHTTPRequestHandler):
    calls: list = []

    def do_POST(self):
        method = self.path.rsplit("/", 1)[-1]
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        if self.headers.get("Content-Type", "").startswith("application/json"):
            params = json.loads(body or "{}")
        else:
            params = {k: v[0] for k, v in parse_qs(body).items()}
        self.calls.append((method, params))
        if method == "getMe":
            result = {"id": 999, "is_bot": True, "first_name": "Test", "username": "test_bot"}
        elif method == "sendMessage":
            result = {"message_id": len(self.calls), "date": 1700000000,
                      "chat": {"id": int(params["chat_id"]), "type": "private"},
                      "text": params.get("text", "")}
        else:
            result = True
        payload = json.dumps({"ok": True, "result": result}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


def tap(user_id, data, keyboard, update_id=[10_000]):
    update_id[0] += 1
    return {
        "update_id": update_id[0],
        "callback_query": {
            "id": str(update_id[0]), "chat_instance": "ci", "data": data,
            "from": {"id": user_id, "is_bot": False, "first_name": "U"},
            "message": {
                "message_id": 5, "date": 1700000000, "text": "results",
                "chat": {"id": user_id, "type": "private"},
                "reply_markup": {"inline_keyboard": keyboard},
            },
        },
    }


def message(user_id, text, update_id=[0]):
    update_id[0] += 1
    entities = []
    if text.startswith("/"):
        entities = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    return {
        "update_id": update_id[0],
        "message": {
            "message_id": update_id[0], "date": 1700000000, "text": text, "entities": entities,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "U"},
        },
    }


class BotTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeTelegram)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    async def asyncSetUp(self):
        self.tmp = TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.sqlite3")
        self.whois = FakeWhois({
            "google": taken("google", expires="2027-05-02"),
            "freeone": free("freeone"),
            "later": taken("later"),
        })
        cfg = Config(token="123:TEST", allowed_user_ids=frozenset({OWNER}), db_path=Path("unused"),
                     check_interval=300, whois_host="unused", whois_timeout=1)
        port = self.server.server_address[1]
        self.app = build_app(cfg, self.store, self.whois, base_url=f"http://127.0.0.1:{port}/bot")
        await self.app.initialize()
        FakeTelegram.calls.clear()

    async def asyncTearDown(self):
        await self.app.shutdown()
        self.store.close()
        self.tmp.cleanup()

    async def send(self, user_id, text):
        FakeTelegram.calls.clear()
        await self.app.process_update(Update.de_json(message(user_id, text), self.app.bot))
        return [(p["chat_id"], p["text"]) for m, p in FakeTelegram.calls if m == "sendMessage"]

    def last_keyboard(self, method="sendMessage"):
        params = [p for m, p in FakeTelegram.calls if m == method][-1]
        return json.loads(params["reply_markup"])["inline_keyboard"]

    async def press(self, user_id, data, keyboard):
        FakeTelegram.calls.clear()
        await self.app.process_update(Update.de_json(tap(user_id, data, keyboard), self.app.bot))
        return FakeTelegram.calls

    async def test_plain_name_gets_get_it_and_copy_buttons(self):
        replies = await self.send(OWNER, "freeone")
        self.assertIn("✅ <b>freeone.md</b> - available", replies[0][1])
        [[get_it, copy]] = self.last_keyboard()
        self.assertEqual(get_it["url"], "https://nic.md/ro/domain/")
        self.assertIn("freeone.md", get_it["text"])
        self.assertEqual(copy["copy_text"], {"text": "freeone"})

    async def test_taken_name_gets_a_watch_button_that_toggles(self):
        await self.send(OWNER, "google")
        keyboard = self.last_keyboard()
        self.assertEqual(keyboard, [[{"text": "👀 Watch google.md", "callback_data": "wgoogle"}]])

        calls = await self.press(OWNER, "wgoogle", keyboard)
        self.assertEqual([w.domain for w in self.store.for_chat(OWNER)], ["google"])
        self.assertEqual(self.store.for_chat(OWNER)[0].status, "taken")  # baseline stored
        answer = [p for m, p in calls if m == "answerCallbackQuery"][0]
        self.assertIn("Watching google.md", answer["text"])
        flipped = self.last_keyboard("editMessageReplyMarkup")
        self.assertEqual(flipped[0][0]["callback_data"], "ugoogle")

        await self.press(OWNER, "ugoogle", flipped)
        self.assertEqual(self.store.for_chat(OWNER), [])
        self.assertEqual(self.last_keyboard("editMessageReplyMarkup")[0][0]["callback_data"], "wgoogle")

    async def test_already_watched_name_shows_stop_button(self):
        self.store.add(OWNER, "google")
        await self.send(OWNER, "google")
        self.assertEqual(self.last_keyboard()[0][0]["callback_data"], "ugoogle")

    async def test_mixed_results_keep_one_row_per_name(self):
        await self.send(OWNER, "google freeone")
        keyboard = self.last_keyboard()
        self.assertEqual(len(keyboard), 2)
        self.assertEqual(keyboard[0][0]["callback_data"], "wgoogle")
        self.assertIn("url", keyboard[1][0])

    async def test_stranger_button_press_does_nothing(self):
        calls = await self.press(STRANGER, "wgoogle", [[{"text": "x", "callback_data": "wgoogle"}]])
        self.assertEqual(self.store.for_chat(STRANGER), [])
        self.assertEqual([m for m, _ in calls], ["answerCallbackQuery"])

    async def test_freed_up_alert_has_get_it_button(self):
        self.store.add(OWNER, "later")
        self.store.record(OWNER, taken("later"))
        self.whois.answers["later"] = free("later")
        FakeTelegram.calls.clear()
        await self.app.bot_data["handlers"].sweep_job(CallbackContext(self.app))
        [[get_it, copy], [ack]] = self.last_keyboard()
        self.assertEqual(get_it["url"], "https://nic.md/ro/domain/")
        self.assertEqual(copy["copy_text"], {"text": "later"})
        self.assertEqual(ack["callback_data"], "alater")
        self.assertEqual([(c, d) for c, d, _ in self.store.alarms()], [(OWNER, "later")])

    async def test_check_command(self):
        replies = await self.send(OWNER, "/check google freeone.md")
        self.assertEqual(len(replies), 1)
        text = replies[0][1]
        self.assertIn("❌ <b>google.md</b> - taken (state OK, expires 2027-05-02, could free up ~2027-06-01)", text)
        self.assertIn("✅ <b>freeone.md</b> - available", text)

    async def test_plain_text_is_a_check(self):
        replies = await self.send(OWNER, "https://www.google.md, freeone")
        self.assertIn("google.md", replies[0][1])
        self.assertIn("freeone.md", replies[0][1])

    async def test_bad_names_are_escaped_and_rejected(self):
        replies = await self.send(OWNER, "/check <b>x</b>")
        self.assertEqual(len(replies), 1)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", replies[0][1])
        self.assertEqual(self.whois.calls, [])

    async def test_stranger_gets_their_id_and_nothing_else(self):
        replies = await self.send(STRANGER, "/start")
        self.assertIn(str(STRANGER), replies[0][1])
        self.assertIn("private", replies[0][1])
        for text in ["/check google", "google", "/watch google", "/list"]:
            self.assertEqual(await self.send(STRANGER, text), [], text)
        self.assertEqual(self.whois.calls, [])

    async def test_watch_list_unwatch_and_alert(self):
        replies = await self.send(OWNER, "/watch later google")
        self.assertIn("👀 watching", replies[0][1])
        replies = await self.send(OWNER, "/watch later")
        self.assertIn("already watching", replies[0][1])

        listing = (await self.send(OWNER, "/list"))[0][1]
        self.assertIn("Watching 2 name(s)", listing)
        self.assertIn("<b>later.md</b> - ❌ taken", listing)

        # later.md drops: the sweep job should message the owner.
        self.whois.answers["later"] = free("later")
        FakeTelegram.calls.clear()
        await self.app.bot_data["handlers"].sweep_job(CallbackContext(self.app))
        alerts = [p for m, p in FakeTelegram.calls if m == "sendMessage"]
        self.assertEqual(len(alerts), 1)
        self.assertEqual(int(alerts[0]["chat_id"]), OWNER)
        self.assertIn("<b>later.md</b> is AVAILABLE", alerts[0]["text"])

        replies = await self.send(OWNER, "/unwatch later nothere")
        self.assertIn("stopped watching <b>later.md</b>", replies[0][1])
        self.assertIn("<b>nothere.md</b> wasn't on your list", replies[0][1])
        self.assertEqual([w.domain for w in self.store.for_chat(OWNER)], ["google"])

    async def test_usage_when_no_names(self):
        replies = await self.send(OWNER, "/watch")
        self.assertIn("Usage: /watch", replies[0][1])

    async def test_too_many_names(self):
        names = " ".join(f"n{i}" for i in range(30))
        replies = await self.send(OWNER, f"/check {names}")
        self.assertIn("at most 25", replies[0][1])
        self.assertEqual(self.whois.calls, [])

    async def test_long_list_is_split_under_telegram_limit(self):
        for i in range(200):
            self.store.add(OWNER, f"a-fairly-long-domain-name-number-{i:03d}")
            self.store.record(OWNER, taken(f"a-fairly-long-domain-name-number-{i:03d}"))
        replies = await self.send(OWNER, "/list")
        self.assertGreater(len(replies), 1)
        self.assertTrue(all(len(t) <= 4096 for _, t in replies))
        self.assertEqual(sum(t.count(".md</b>") for _, t in replies), 200)

    async def test_revoked_token_stops_the_app(self):
        from unittest import mock
        from telegram.error import InvalidToken
        context = CallbackContext(self.app)
        with mock.patch.object(type(self.app.bot), "get_me", side_effect=InvalidToken()), \
                mock.patch.object(type(self.app), "stop_running") as stop:
            await self.app.bot_data["handlers"].sweep_job(context)
        stop.assert_called_once()
        self.assertEqual(self.whois.calls, [])

    async def test_interval_text(self):
        from domainbot.bot import every
        self.assertEqual((every(300), every(90)), ("5 min", "90 s"))

    async def test_replies_are_html(self):
        await self.send(OWNER, "/check google")
        params = [p for m, p in FakeTelegram.calls if m == "sendMessage"][0]
        self.assertEqual(params.get("parse_mode"), "HTML")


class FakeClaim:
    """Stand-in for the Playwright worker: records calls, returns a set outcome."""

    def __init__(self):
        from domainbot.claim import PrepareStatus
        self.prepared = []
        self.opened_login = 0
        self.logged_in = True
        self.next_status = PrepareStatus.READY

    async def start(self): pass
    async def stop(self): pass
    async def is_logged_in(self): return self.logged_in
    async def keep_alive(self): return self.logged_in
    async def open_login(self): self.opened_login += 1

    async def prepare(self, domain):
        from domainbot.claim import PrepareOutcome
        self.prepared.append(domain)
        return PrepareOutcome(domain, self.next_status)


class ClaimBotTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeTelegram)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    async def asyncSetUp(self):
        self.tmp = TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.sqlite3")
        self.whois = FakeWhois({"freeone": free("freeone"), "later": taken("later")})
        self.claim = FakeClaim()
        cfg = Config(token="123:TEST", allowed_user_ids=frozenset({OWNER}), db_path=Path("unused"),
                     check_interval=300, whois_host="unused", whois_timeout=1, claim_auto=True)
        port = self.server.server_address[1]
        self.app = build_app(cfg, self.store, self.whois,
                             base_url=f"http://127.0.0.1:{port}/bot", claim_worker=self.claim)
        await self.app.initialize()
        FakeTelegram.calls.clear()

    async def asyncTearDown(self):
        await self.app.shutdown()
        self.store.close()
        self.tmp.cleanup()

    async def send(self, user_id, text):
        FakeTelegram.calls.clear()
        await self.app.process_update(Update.de_json(message(user_id, text), self.app.bot))
        return [(p["chat_id"], p["text"]) for m, p in FakeTelegram.calls if m == "sendMessage"]

    def last_keyboard(self, method="sendMessage"):
        params = [p for m, p in FakeTelegram.calls if m == method][-1]
        return json.loads(params["reply_markup"])["inline_keyboard"]

    async def press(self, user_id, data, keyboard):
        FakeTelegram.calls.clear()
        await self.app.process_update(Update.de_json(tap(user_id, data, keyboard), self.app.bot))
        return FakeTelegram.calls

    async def test_free_result_adds_autofill_button(self):
        await self.send(OWNER, "freeone")
        kb = self.last_keyboard()
        self.assertEqual(len(kb), 2)  # get-it row + auto-fill row
        self.assertIn("url", kb[0][0])
        self.assertEqual(kb[1][0]["callback_data"], "pfreeone")

    async def test_autofill_button_calls_prepare(self):
        calls = await self.press(OWNER, "pfreeone", [[{"text": "x", "callback_data": "pfreeone"}]])
        self.assertEqual(self.claim.prepared, ["freeone"])
        msgs = [p["text"] for m, p in calls if m == "sendMessage"]
        self.assertTrue(any("Filled the reservation form" in t for t in msgs), msgs)

    async def test_needs_login_message(self):
        from domainbot.claim import PrepareStatus
        self.claim.next_status = PrepareStatus.NEEDS_LOGIN
        calls = await self.press(OWNER, "pfreeone", [[{"text": "x", "callback_data": "pfreeone"}]])
        msgs = [p["text"] for m, p in calls if m == "sendMessage"]
        self.assertTrue(any("/login" in t for t in msgs), msgs)

    async def test_login_command_opens_window(self):
        await self.send(OWNER, "/login")
        self.assertEqual(self.claim.opened_login, 1)

    async def test_auto_prepare_and_alarm_on_free(self):
        self.store.add(OWNER, "later")
        self.store.record(OWNER, taken("later"))
        self.whois.answers["later"] = free("later")
        FakeTelegram.calls.clear()
        await self.app.bot_data["handlers"].sweep_job(CallbackContext(self.app))
        self.assertEqual(self.claim.prepared, ["later"])
        msgs = [p["text"] for m, p in FakeTelegram.calls if m == "sendMessage"]
        self.assertTrue(any("AVAILABLE NOW" in t for t in msgs), msgs)
        self.assertTrue(any("Filled the reservation form" in t for t in msgs), msgs)

    async def test_ack_button_stops_the_alarm(self):
        self.store.arm_alarm(OWNER, "later")
        calls = await self.press(OWNER, "alater", [[{"text": "x", "callback_data": "alater"}]])
        self.assertEqual(self.store.alarms(), [])
        self.assertTrue(any(m == "answerCallbackQuery" for m, _ in calls))
        # the stop button is gone, Get it stays
        kb = json.loads(
            [p for m, p in calls if m == "editMessageReplyMarkup"][-1]["reply_markup"]
        )["inline_keyboard"]
        self.assertTrue(all(b.get("callback_data") != "alater" for row in kb for b in row))

    async def test_alarm_job_repings_while_free_then_stops_when_taken(self):
        h = self.app.bot_data["handlers"]
        self.store.add(OWNER, "later")
        self.store.arm_alarm(OWNER, "later")
        self.whois.answers["later"] = free("later")
        FakeTelegram.calls.clear()
        await h.alarm_job(CallbackContext(self.app))
        msgs = [p["text"] for m, p in FakeTelegram.calls if m == "sendMessage"]
        self.assertTrue(any("ÎNCĂ LIBER" in t for t in msgs), msgs)
        self.assertEqual(len(self.store.alarms()), 1)
        # it gets taken -> stop the alarm and say so
        self.whois.answers["later"] = taken("later")
        FakeTelegram.calls.clear()
        await h.alarm_job(CallbackContext(self.app))
        self.assertEqual(self.store.alarms(), [])
        msgs = [p["text"] for m, p in FakeTelegram.calls if m == "sendMessage"]
        self.assertTrue(any("Prea târziu" in t for t in msgs), msgs)

    async def test_digest_sends_the_watchlist(self):
        self.store.add(OWNER, "later")
        self.store.record(OWNER, taken("later"))
        FakeTelegram.calls.clear()
        await self.app.bot_data["handlers"].digest_job(CallbackContext(self.app))
        msgs = [p["text"] for m, p in FakeTelegram.calls if m == "sendMessage"]
        self.assertTrue(any("Rezumat zilnic" in t and "later.md" in t for t in msgs), msgs)


if __name__ == "__main__":
    unittest.main()
