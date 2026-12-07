import unittest

from domainbot.store import Store


class AlarmStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def test_arm_is_idempotent_and_listed(self):
        self.assertTrue(self.store.arm_alarm(1, "shop"))
        self.assertFalse(self.store.arm_alarm(1, "shop"))  # already armed
        self.store.arm_alarm(2, "shop")
        listed = [(c, d) for c, d, _ in self.store.alarms()]
        self.assertEqual(sorted(listed), [(1, "shop"), (2, "shop")])

    def test_disarm_removes_only_that_one(self):
        self.store.arm_alarm(1, "a")
        self.store.arm_alarm(1, "b")
        self.assertTrue(self.store.disarm_alarm(1, "a"))
        self.assertFalse(self.store.disarm_alarm(1, "a"))  # gone already
        self.assertEqual([(c, d) for c, d, _ in self.store.alarms()], [(1, "b")])


if __name__ == "__main__":
    unittest.main()
