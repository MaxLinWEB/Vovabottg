import asyncio
import unittest

from domainbot.whois import Status, WhoisClient, parse

# Real replies from whois.nic.md, captured 2026-12-04.
TAKEN = """% © NIC.MD
% Whois Server  v3.0.1
% Website       https://nic.md/en/whois/
% Terms of use  https://nic.md/img/legal/Rules_registration_subdomain_md.pdf
% Last  update  2026-12-04T10:05:51+02:00

Domain  name:   google.md
Domain state:   OK

Registered on:  2006-05-02
Expires on:     2027-05-02

NameServer:     ns1.google.com
NameServer:     ns2.google.com
"""
EXPIRED = """% © NIC.MD
% Whois Server  v3.0.1
% Website       https://nic.md/en/whois/

Domain  name:   usefs.md
Domain state:   RedemptionPeriod
Registrant:     Universitatea de Stat din Moldova

Registered on:  2006-11-08
Expired on:     2026-11-08

NameServer:     ns1.host.md
NameServer:     ns2.host.md
"""
FREE = """% © NIC.MD
% Whois Server  v3.0.1
% Website       https://nic.md/en/whois/
% Terms of use  https://nic.md/img/legal/Rules_registration_subdomain_md.pdf
% Last  update  2026-12-04T10:17:33+02:00

No entries found [ No match for ]
"""
INVALID = "% © NIC.MD\n% Whois Server  v3.0.1\n\nNot valid domain name\n"


class ParseTest(unittest.TestCase):
    def test_taken(self):
        r = parse("google", TAKEN)
        self.assertEqual((r.status, r.state, r.expires), (Status.TAKEN, "OK", "2027-05-02"))

    def test_expired_uses_expired_on_date(self):
        r = parse("usefs", EXPIRED)
        self.assertEqual(
            (r.status, r.state, r.expires),
            (Status.TAKEN, "RedemptionPeriod", "2026-11-08"),
        )

    def test_free(self):
        self.assertIs(parse("xq7z", FREE).status, Status.FREE)

    def test_invalid(self):
        self.assertIs(parse("bad_name", INVALID).status, Status.INVALID)

    def test_unknown_reply_is_error_not_free(self):
        r = parse("x", "% rate limit exceeded\n")
        self.assertIs(r.status, Status.ERROR)


class FakeWhoisServer:
    """A local port-43 stand-in: answers by name, or hangs, or drops the first N connections."""

    def __init__(self, replies, hang=False, drop_first=0):
        self.replies = replies
        self.hang = hang
        self.drop_first = drop_first
        self.queries = []

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, reader, writer):
        line = (await reader.readline()).decode().strip()
        self.queries.append(line)
        if self.drop_first > 0:
            self.drop_first -= 1
            writer.close()
            return
        if self.hang:
            await asyncio.sleep(5)
        writer.write(self.replies.get(line, FREE).encode())
        await writer.drain()
        writer.close()


class ClientTest(unittest.IsolatedAsyncioTestCase):
    async def test_queries_name_with_md_and_parses(self):
        async with FakeWhoisServer({"google.md": TAKEN}) as srv:
            c = WhoisClient(host="127.0.0.1", port=srv.port, timeout=2)
            results = await c.check_many(["google", "freeone"])
        self.assertEqual(srv.queries, ["google.md", "freeone.md"])
        self.assertEqual([r.status for r in results], [Status.TAKEN, Status.FREE])

    async def test_timeout_becomes_error(self):
        async with FakeWhoisServer({}, hang=True) as srv:
            c = WhoisClient(host="127.0.0.1", port=srv.port, timeout=0.2, retries=1, backoff=0.01)
            r = await c.check("slow")
        self.assertIs(r.status, Status.ERROR)
        self.assertEqual(len(srv.queries), 2)  # first try + one retry

    async def test_retries_after_dropped_connection(self):
        async with FakeWhoisServer({"google.md": TAKEN}, drop_first=1) as srv:
            c = WhoisClient(host="127.0.0.1", port=srv.port, timeout=2, retries=2, backoff=0.01)
            r = await c.check("google")
        self.assertIs(r.status, Status.TAKEN)

    async def test_nothing_listening_is_error(self):
        c = WhoisClient(host="127.0.0.1", port=1, timeout=1, retries=0)
        r = await c.check("x")
        self.assertIs(r.status, Status.ERROR)


if __name__ == "__main__":
    unittest.main()
