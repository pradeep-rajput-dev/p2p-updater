import copy
import unittest
from unittest.mock import MagicMock

from bot import Bot, parse_offer, plan_keyboard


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


if __name__ == "__main__":
    unittest.main()
