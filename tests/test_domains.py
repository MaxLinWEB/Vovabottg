import unittest

from domainbot.domains import normalize, split_input


class NormalizeTest(unittest.TestCase):
    def test_accepted_forms(self):
        for raw in ["example", "Example", "example.md", "EXAMPLE.MD", "www.example.md",
                    "https://example.md", "http://www.example.md/path?q=1", " example.md. "]:
            with self.subTest(raw=raw):
                self.assertEqual(normalize(raw), "example")

    def test_www_itself_is_a_name(self):
        self.assertEqual(normalize("www.md"), "www")

    def test_hyphens_and_digits(self):
        self.assertEqual(normalize("my-shop-24"), "my-shop-24")

    def test_rejected(self):
        for raw in ["", "-shop", "shop-", "bad_name", "a.b", "example.com", "x.com.md",
                    "a" * 64, "<b>hi</b>", "ex ample"]:
            with self.subTest(raw=raw):
                self.assertIsNone(normalize(raw))

    def test_unicode_becomes_punycode(self):
        label = normalize("ștefan")
        self.assertTrue(label.startswith("xn--"))
        self.assertEqual(label.encode("ascii").decode("idna"), "ștefan")


class SplitTest(unittest.TestCase):
    def test_separators(self):
        self.assertEqual(split_input("a, b;c\n d  e"), ["a", "b", "c", "d", "e"])


if __name__ == "__main__":
    unittest.main()
