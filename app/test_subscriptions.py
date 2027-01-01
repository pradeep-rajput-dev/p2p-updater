import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from subscriptions import MongoStore, format_status


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.store = MongoStore.__new__(MongoStore)
        self.store.users = MagicMock()
        self.store.deliveries = MagicMock()
        self.store.state = MagicMock()

    def test_status_expired_and_active(self):
        now = datetime.now(timezone.utc)
        user = {"plan_id": "premium", "enabled": True, "expires_at": now + timedelta(days=1)}
        self.assertIn("premium", format_status(user, now))
        user["expires_at"] = now
        self.assertIn("कोई सक्रिय", format_status(user, now))

    def test_grant_extends_same_plan(self):
        expiry = datetime.now(timezone.utc) + timedelta(days=10)
        self.store.users.find_one.return_value = {"plan_id": "basic", "expires_at": expiry}
        actual = self.store.grant(123, "basic", 5)
        self.assertEqual(actual, expiry + timedelta(days=5))

    def test_grant_rejects_invalid(self):
        with self.assertRaises(ValueError):
            self.store.grant(123, "unknown", 1)
        with self.assertRaises(ValueError):
            self.store.grant(123, "basic", 0)

    def test_active_filter_requires_enabled_and_future_expiry(self):
        now = datetime.now(timezone.utc)
        query = self.store.active_filter(now)
        self.assertTrue(query["enabled"])
        self.assertEqual(query["expires_at"], {"$gt": now})
        self.assertIn("trial", query["plan_id"]["$in"])

    def test_revoke_clears_pending(self):
        self.store.users.update_one.return_value.matched_count = 1
        self.assertTrue(self.store.revoke(123))
        self.store.deliveries.delete_many.assert_called_once_with({"chat_id": 123, "sent": False})


if __name__ == "__main__":
    unittest.main()
