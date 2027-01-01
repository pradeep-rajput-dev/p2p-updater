import copy
import unittest

from bot import parse_offer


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
