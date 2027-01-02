import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from bot import (Bot, display_rate, display_time, offer_text, parse_ad_time,
                 parse_offer, parse_verified_detail, plan_keyboard)


def example():
    return {
        "advertiser": {"nickName": "Example"},
        "adv": {
            "advNo": "123", "asset": "USDT", "fiatUnit": "INR",
            "tradeType": "SELL", "isTradable": True,
            "takerAdditionalKycRequired": 0, "price": "100",
            "minSingleTransAmount": "5000", "maxSingleTransAmount": "20000",
            "surplusAmount": "100", "tradeMethods": [{"tradeMethodName": "UPI"}],
        },
    }


class PurchaseMenuTests(unittest.TestCase):
    def test_plan_buttons_send_buy_commands(self):
        keyboard = plan_keyboard({"basic": {}, "premium": {}})["keyboard"]
        self.assertEqual([row[0]["text"] for row in keyboard],
                         ["/buy basic", "/buy premium"])

    def test_selected_plan_creates_link(self):
        bot = Bot.__new__(Bot)
        bot.billing = MagicMock()
        bot.billing.plans = {"premium": {}}
        bot.billing.create_link.return_value = "https://example.test/pay"
        self.assertIn("https://example.test/pay", bot.handle_command(123, "/buy", ["premium"]))
        bot.billing.create_link.assert_called_once_with(123, "premium")

    def test_no_selection_does_not_create_link(self):
        bot = Bot.__new__(Bot)
        bot.billing = MagicMock()
        bot.billing.plans = {"premium": {}}
        bot.handle_command(123, "/buy")
        bot.billing.create_link.assert_not_called()


class FilterTests(unittest.TestCase):
    def test_range(self):
        offer = parse_offer(example())
        self.assertEqual((offer["low"], offer["high"]), ("5000", "10000.00"))

    def test_minimum_and_no_upper_cap(self):
        row = example()
        row["adv"].update(minSingleTransAmount="1000", maxSingleTransAmount="50000",
                          surplusAmount="600")
        offer = parse_offer(row)
        self.assertEqual((offer["low"], offer["high"]), ("1000", "50000.00"))
        self.assertIn("₹1,000–₹50,000", offer_text(offer))
        row["adv"].update(maxSingleTransAmount="999")
        self.assertIsNone(parse_offer(row))

    def test_ad_limit_and_available_limit_are_separate(self):
        row = example()
        row["adv"].update(minSingleTransAmount="900", maxSingleTransAmount="50000",
                          surplusAmount="50")
        offer = parse_offer(row)
        self.assertEqual((offer["low"], offer["high"]), ("900", "5000.00"))
        self.assertEqual((offer["ad_min"], offer["ad_max"]), ("900", "50000"))
        message = offer_text(offer)
        self.assertIn("उपलब्ध सीमा · ₹900–₹5,000", message)
        self.assertNotIn("विज्ञापन की सीमा", message)
        self.assertNotIn("₹50,000", message)

    def test_ad_minimum_boundaries(self):
        for minimum, accepted in (("500", False), ("800", False), ("899", False),
                                  ("900", True), ("1000", True), ("12000", True),
                                  ("18000", True), ("20000", True), ("20001", False)):
            with self.subTest(minimum=minimum):
                row = example()
                row["adv"].update(minSingleTransAmount=minimum,
                                  maxSingleTransAmount="50000", surplusAmount="600")
                offer = parse_offer(row)
                self.assertEqual(offer is not None, accepted)
                if accepted:
                    self.assertEqual(offer["low"], minimum)

    def test_simple_terms_are_shown_and_unknown_requirements_skipped(self):
        row = example()
        row["adv"]["remarks"] = "Pay via UPI only. Thank you."
        offer = parse_offer(row)
        self.assertIn("Pay via UPI only. Thank you.", offer_text(offer))
        for terms in ("PAN required", "Verification", "Send receipt", "Call before payment"):
            row["adv"]["remarks"] = terms
            self.assertIsNone(parse_offer(row), terms)

    def test_price_and_limits(self):
        for key, value in (("price", "102.50"), ("price", "NaN"),
                           ("minSingleTransAmount", "16000"), ("surplusAmount", "1")):
            row = example()
            row["adv"][key] = value
            self.assertIsNone(parse_offer(row))

    def test_extra_conditions(self):
        for key, value in (("takerAdditionalKycRequired", 1),
                           ("takerAdditionalKycRequired", None),
                           ("remarks", "PAN required"), ("autoReplyMsg", "Send ID"),
                           ("adAdditionalKycVerifyItems", ["PAN"]),
                           ("buyerRegDaysLimit", 30), ("userBuyTradeCountMin", 5)):
            row = example()
            row["adv"][key] = value
            self.assertIsNone(parse_offer(row), key)

    def test_payment_methods(self):
        row = example()
        row["adv"]["tradeMethods"].append({"tradeMethodName": "Lightning UPI"})
        self.assertIsNone(parse_offer(row))
        row["adv"]["tradeMethods"] = [{"tradeMethodName": "Google Pay (GPay)"},
                                       {"tradeMethodName": "IMPS"}]
        self.assertEqual(parse_offer(row)["methods"], ["Google Pay", "IMPS"])

    def test_wrong_side(self):
        row = example()
        row["adv"]["tradeType"] = "BUY"
        self.assertIsNone(parse_offer(row))


class DetailVerificationTests(unittest.TestCase):
    def detail(self):
        row = example()
        row["adv"].update(advStatus=1, isTradable=None, buyerKycLimit=None,
                          adTradeInstructionTagInfoRets=[], adAdditionalKycVerifyItems=[],
                          remarks="Pay via UPI only")
        return row

    def test_detail_terms_are_displayed(self):
        offer = parse_verified_detail(self.detail(), "123", "100")
        self.assertIsNotNone(offer)
        self.assertIn("Pay via UPI only", offer_text(offer))

    def test_screenshot_tags_reject_even_when_kyc_flag_is_zero(self):
        row = self.detail()
        row["adv"].update(buyerKycLimit=1, remarks="\n",
                          adTradeInstructionTagInfoRets=[
                              {"tagName": "title_statementrequired_tag",
                               "tagNameContent": "Bank statement required"},
                              {"tagName": "title_additionalkyc_tag",
                               "tagNameContent": "Extra KYC required"}])
        self.assertIsNone(parse_verified_detail(row, "123", "100"))
        row["adv"]["buyerKycLimit"] = None
        self.assertIsNone(parse_verified_detail(row, "123", "100"))

    def test_delivery_reuses_recent_detail_for_multiple_users(self):
        bot = Bot.__new__(Bot)
        bot.detail_cache = {}
        with patch("bot.fetch_ad_detail", return_value=self.detail()) as fetch:
            self.assertIsNotNone(bot.verified_delivery_offer("123:100"))
            self.assertIsNotNone(bot.verified_delivery_offer("123:100"))
            fetch.assert_called_once_with("123")

    def test_missing_changed_or_inactive_details_are_skipped(self):
        row = self.detail()
        del row["adv"]["adTradeInstructionTagInfoRets"]
        self.assertIsNone(parse_verified_detail(row, "123", "100"))
        self.assertIsNone(parse_verified_detail(self.detail(), "123", "99"))
        self.assertIsNone(parse_verified_detail(self.detail(), "999", "100"))
        row = self.detail()
        row["adv"]["advStatus"] = 3
        self.assertIsNone(parse_verified_detail(row, "123", "100"))


class NotificationDetailsTests(unittest.TestCase):
    def test_ad_and_seller_details(self):
        row = example()
        row["adv"].update(createTime=1704067200000, payTimeLimit=15)
        row["advertiser"].update(orderCount=200, monthOrderCount=30,
                                  completedOrderNumOfLatest30day=28,
                                  monthFinishRate="0.95", positiveRate="0.98",
                                  advConfirmTime=45)
        offer = parse_offer(row)
        self.assertEqual(offer["completion"], "95.00%")
        self.assertEqual(offer["feedback"], "98.00%")
        self.assertEqual(offer["completed_month"], "28")
        self.assertEqual(display_time(offer["created_at"]), "01-01-2024 05:30:00 IST")
        self.assertIn("विक्रेता · Example", offer_text(offer, datetime.now(timezone.utc)))
        self.assertIn("पेमेंट समय सीमा · 15 मिनट", offer_text(offer))

    def test_missing_details_are_not_invented(self):
        offer = parse_offer(example())
        self.assertIsNone(offer["created_at"])
        self.assertEqual(offer["feedback"], "उपलब्ध नहीं")
        self.assertEqual(offer["completion"], "उपलब्ध नहीं")
        self.assertIsNone(parse_ad_time("invalid"))
        self.assertEqual(display_rate("NaN"), "उपलब्ध नहीं")

    def test_monitor_checks_and_enqueues_details(self):
        import threading

        class OneCycle:
            done = False
            delay = None

            def is_set(self):
                return self.done

            def wait(self, delay):
                self.delay = delay
                self.done = True

        bot = Bot.__new__(Bot)
        bot.stop = OneCycle()
        bot.live_lock = threading.Lock()
        bot.live_offers = {}
        bot.store = MagicMock()
        bot.store.active_chat_ids.return_value = [42]
        with patch.dict("os.environ", {"P2P_PAGES": "1"}), patch(
                "bot.request_json", return_value={"success": True, "data": [example()]}):
            bot.monitor()
        self.assertGreater(bot.stop.delay, 0)
        self.assertLessEqual(bot.stop.delay, 2)
        self.assertIn("123:100", bot.live_offers)
        args = bot.store.enqueue.call_args.args
        self.assertEqual(args[:2], ([42], "123:100"))
        self.assertIn("बॉट ने देखा ·", args[2])

    def test_delivery_requires_recent_live_observation(self):
        bot = Bot.__new__(Bot)
        import threading
        bot.live_lock = threading.Lock()
        now = datetime.now(timezone.utc)
        item = {"_id": "123:456:100"}
        bot.live_offers = {"456:100": now}
        self.assertTrue(bot.delivery_is_fresh(item, now + timedelta(seconds=2)))
        self.assertTrue(bot.delivery_is_fresh(item, now + timedelta(seconds=19)))
        self.assertFalse(bot.delivery_is_fresh(item, now + timedelta(seconds=21)))
        bot.live_offers = {}
        self.assertFalse(bot.delivery_is_fresh(item, now))


if __name__ == "__main__":
    unittest.main()
