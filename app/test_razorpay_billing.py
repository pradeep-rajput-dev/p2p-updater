import unittest
from datetime import timedelta
from unittest.mock import MagicMock

from razorpay_billing import RazorpayBilling, matches_paid_link, parse_plans
from subscriptions import MongoStore, utcnow


class BillingTests(unittest.TestCase):
    def test_plan_configuration(self):
        self.assertEqual(parse_plans('{"premium":{"amount_inr":199.50,"days":30}}'),
                         {"premium": {"amount": 19950, "days": 30}})
        for raw in ('{"unknown":{"amount_inr":10,"days":1}}',
                    '{"basic":{"amount_inr":0,"days":1}}',
                    '{"basic":{"amount_inr":1.001,"days":1}}',
                    '{"basic":{"amount_inr":10,"days":0}}'):
            with self.assertRaises(ValueError):
                parse_plans(raw)

    def test_paid_link_matches_order(self):
        order = {"_id": "ref", "link_id": "plink", "amount": 19900}
        link = {"id": "plink", "reference_id": "ref", "currency": "INR",
                "amount": 19900, "amount_paid": 19900, "status": "paid"}
        self.assertTrue(matches_paid_link(link, order))
        for key, value in (("id", "other"), ("reference_id", "other"),
                           ("currency", "USD"), ("amount_paid", 100),
                           ("status", "partially_paid")):
            self.assertFalse(matches_paid_link({**link, key: value}, order))

    def test_create_link_records_order(self):
        store, client = MagicMock(), MagicMock()
        store.payments.find_one.return_value = None
        client.payment_link.create.return_value = {"id": "plink", "short_url": "https://example.test"}
        billing = RazorpayBilling(store, client, {"premium": {"amount": 19900, "days": 30}})
        self.assertEqual(billing.create_link(123, "premium"), "https://example.test")
        order = store.save_payment.call_args.args[0]
        self.assertEqual((order["chat_id"], order["amount"], order["days"]), (123, 19900, 30))
        self.assertEqual(client.payment_link.create.call_args.args[0]["reference_id"], order["_id"])

    def test_reconcile_applies_paid_order(self):
        store, client, send = MagicMock(), MagicMock(), MagicMock()
        order = {"_id": "ref", "link_id": "plink", "amount": 19900,
                 "chat_id": 123, "plan_id": "premium", "days": 30, "status": "issued"}
        store.pending_payments.return_value = [order]
        client.payment_link.fetch.return_value = {
            "id": "plink", "reference_id": "ref", "currency": "INR",
            "amount": 19900, "amount_paid": 19900, "status": "paid"}
        RazorpayBilling(store, client, {}).reconcile(send)
        store.apply_payment.assert_called_once_with(123, "premium", 30, "plink")
        send.assert_called_once()
        self.assertEqual(store.update_payment.call_args.args, ("ref", {"status": "notified"}))

    def test_payment_already_applied(self):
        store = MongoStore.__new__(MongoStore)
        store.users = MagicMock()
        store.users.find_one.return_value = {
            "plan_id": "premium", "expires_at": utcnow() + timedelta(days=30),
            "history": [{"payment_link_id": "plink"}]}
        store.apply_payment(123, "premium", 30, "plink")
        self.assertEqual(store.users.update_one.call_count, 1)  # ensure_user only


if __name__ == "__main__":
    unittest.main()
