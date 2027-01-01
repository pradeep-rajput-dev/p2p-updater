import json
import logging
import os
import threading
from datetime import datetime, timezone
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

LOG = logging.getLogger("p2p")
BINANCE_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
MAX_PRICE = Decimal(os.getenv("MAX_PRICE_INR", "102.50"))
MARKET_URL = "https://p2p.binance.com/en/trade/all-payments/USDT?fiat=INR"
ALLOWED = {
    "upi": "UPI", "digital erupee": "Digital eRupee",
    "digital e-rupee": "Digital eRupee", "imps": "IMPS",
    "google pay (gpay)": "Google Pay", "google pay": "Google Pay",
    "gpay": "Google Pay", "paytm": "Paytm", "phonepe": "PhonePe",
    "bank transfer (india)": "Bank Transfer (India)",
}


def request_json(url, payload, timeout=15):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "P2P-Alert-Bot/1.0",
    })
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def plan_keyboard(plans):
    return {
        "keyboard": [[{"text": f"/buy {name}"}] for name in plans],
        "resize_keyboard": True,
        "one_time_keyboard": True,
    }


def absent(value):
    return value is None or value == "" or value == [] or value == {} or value == 0 or value == "0"


def parse_offer(row):
    """Fail closed on missing verification flags or unknown payment methods."""
    try:
        adv = row["adv"]
        if adv.get("asset") != "USDT" or adv.get("fiatUnit") != "INR":
            return None
        if adv.get("tradeType") != "SELL" or adv.get("isTradable") is not True:
            return None
        if adv.get("takerAdditionalKycRequired") != 0:
            return None
        for key in ("minFiatAmountForAdditionalKyc", "adAdditionalKycVerifyItems",
                    "adTradeInstructionTagInfoRets", "buyerKycLimit",
                    "buyerRegDaysLimit", "buyerBtcPositionLimit", "remarks",
                    "autoReplyMsg", "isStarTraderAdditionalKycExclusion",
                    "isStarTraderCounterpartyConditionsExclusion"):
            if not absent(adv.get(key)):
                return None
        for key, value in adv.items():
            if key.startswith(("userTradeCount", "userBuyTradeCount", "userSellTradeCount",
                               "userAllTradeCount", "userTradeComplete", "userTradeVolume")):
                if not absent(value):
                    return None
        methods = adv.get("tradeMethods")
        if not isinstance(methods, list) or not methods:
            return None
        names = []
        for method in methods:
            name = str(method.get("tradeMethodName", "")).strip().lower()
            if name not in ALLOWED:
                return None
            names.append(ALLOWED[name])
        price = Decimal(str(adv["price"]))
        low = max(Decimal("2000"), Decimal(str(adv["minSingleTransAmount"])))
        high = min(Decimal("15000"), Decimal(str(adv["maxSingleTransAmount"])),
                   Decimal(str(adv["surplusAmount"])) * price)
        if not all(n.is_finite() for n in (price, low, high)):
            return None
        if price <= 0 or price >= MAX_PRICE or low > high:
            return None
        ident = str(adv["advNo"])
        if not ident:
            return None
        advertiser = str((row.get("advertiser") or {}).get("nickName") or "Seller")
        return {"id": ident, "price": str(price), "low": str(low),
                "high": str(high.quantize(Decimal("0.01"), rounding="ROUND_DOWN")),
                "methods": list(dict.fromkeys(names)), "seller": advertiser}
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return None


def offer_text(offer):
    return (f"🔔 Binance P2P · USDT\n"
            f"कीमत: ₹{offer['price']} / USDT\n"
            f"उपलब्ध बजट: ₹{offer['low']}–₹{offer['high']}\n"
            f"पेमेंट: {', '.join(offer['methods'])}\n"
            f"विक्रेता: {offer['seller']}\n"
            "लिस्टिंग में अतिरिक्त KYC या शर्त का संकेत नहीं मिला। "
            "ऑर्डर से पहले Binance पर शर्तें दोबारा देखें।\n"
            f"{MARKET_URL}")



from subscriptions import MongoStore, PLANS, format_status
from razorpay_billing import RazorpayBilling


class Bot:
    def __init__(self, token, store):
        self.token = token
        self.store = store
        self.billing = RazorpayBilling.from_env(store)
        self.stop = threading.Event()

    def telegram(self, method, payload, timeout=30):
        result = request_json(f"https://api.telegram.org/bot{self.token}/{method}", payload, timeout)
        if not result.get("ok"):
            raise RuntimeError("Telegram request failed")
        return result["result"]

    def handle_command(self, chat_id, cmd, args=()):
        if cmd == "/start":
            self.store.set_enabled(chat_id, True)
            return "नमस्ते! अलर्ट पाने के लिए सक्रिय सदस्यता चाहिए। /status से स्थिति देखें। /plans में प्लान देखें।"
        if cmd == "/stop":
            self.store.set_enabled(chat_id, False)
            self.store.clear_pending(chat_id)
            return "अलर्ट बंद हैं। आपकी सदस्यता की अवधि बनी रहेगी।"
        if cmd == "/status":
            return format_status(self.store.get_user(chat_id))
        if cmd == "/id":
            return f"आपका Telegram ID: {chat_id}"
        if cmd == "/plans":
            if self.billing:
                return "उपलब्ध प्लान\n" + self.billing.plan_text()
            return ("प्लान: " + ", ".join(PLANS) +
                    "। सदस्यता के लिए बॉट के संचालक से संपर्क करें। /trial से उपलब्ध ट्रायल लें।")
        if cmd == "/buy":
            if not self.billing:
                return "ऑनलाइन भुगतान अभी चालू नहीं है। संचालक से संपर्क करें।"
            plan = args[0].lower() if args else ""
            if plan not in self.billing.plans:
                return "कृपया प्लान चुनें:\n" + self.billing.plan_text()
            try:
                url = self.billing.create_link(chat_id, plan)
                return f"{plan} के भुगतान के लिए लिंक\n{url}\nभुगतान के बाद सदस्यता अपने-आप चालू होगी।"
            except Exception as exc:
                LOG.warning("Payment link creation failed (%s)", type(exc).__name__)
                return "भुगतान लिंक अभी नहीं बन सका। कुछ देर बाद फिर प्रयास करें।"
        if cmd == "/trial":
            if self.store.activate_trial(chat_id):
                return "🎁 ट्रायल चालू है। /status से अवधि देखें। /start से अलर्ट चालू करें।"
            return "ट्रायल उपलब्ध नहीं है। पहले इस्तेमाल हो चुका है या सदस्यता पहले से सक्रिय है।"
        if cmd == "/test":
            return ("🔔 डेमो, असली डील नहीं।\n₹99.80 / USDT\n"
                    "₹5,000–₹12,000 · UPI\nअतिरिक्त शर्त नहीं (उदाहरण)")
        if cmd == "/help":
            return "/start · /stop · /status · /id · /plans · /buy · /trial · /test"
        return None

    def command_loop(self):
        offset = self.store.get_offset()
        while not self.stop.is_set():
            try:
                updates = self.telegram("getUpdates", {"offset": offset, "timeout": 20,
                                                        "allowed_updates": ["message"]}, 30)
                for update in updates:
                    msg = update.get("message") or {}
                    chat = msg.get("chat") or {}
                    if chat.get("type") == "private" and isinstance(chat.get("id"), int):
                        words = (msg.get("text") or "").split()
                        cmd = words[0].split("@")[0].lower() if words else ""
                        reply = self.handle_command(chat["id"], cmd, words[1:])
                        if reply:
                            payload = {"chat_id": chat["id"], "text": reply}
                            if self.billing and (cmd == "/plans" or (
                                    cmd == "/buy" and (len(words) < 2 or
                                    words[1].lower() not in self.billing.plans))):
                                payload["reply_markup"] = plan_keyboard(self.billing.plans)
                            elif self.billing and cmd == "/buy":
                                payload["reply_markup"] = {"remove_keyboard": True}
                            self.telegram("sendMessage", payload)
                    offset = update["update_id"] + 1
                    self.store.set_offset(offset)
            except Exception as exc:
                LOG.warning("Telegram polling failed (%s)", type(exc).__name__)
                self.stop.wait(5)

    def monitor(self):
        pages = max(1, min(10, int(os.getenv("P2P_PAGES", "3"))))
        delay = 5
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                offers = []
                for page in range(1, pages + 1):
                    response = request_json(BINANCE_URL, {
                        "page": page, "rows": 20, "payTypes": [],
                        "asset": "USDT", "tradeType": "BUY", "fiat": "INR",
                    })
                    if not response.get("success") or not isinstance(response.get("data"), list):
                        raise RuntimeError("Unexpected Binance response")
                    rows = response["data"]
                    offers.extend(o for row in rows if (o := parse_offer(row)))
                    if len(rows) < 20:
                        break
                now = datetime.now(timezone.utc)
                users = self.store.active_chat_ids(now)
                for offer in offers:
                    self.store.enqueue(users, offer["id"] + ":" + offer["price"],
                                       offer_text(offer), now)
                self.store.expire_pending(now)
                delay = 5
            except Exception as exc:
                LOG.warning("P2P check failed (%s); retrying", type(exc).__name__)
                delay = min(300, max(10, delay * 2))
            self.stop.wait(max(0.1, delay - (time.monotonic() - started)))

    def deliver(self):
        while not self.stop.is_set():
            try:
                item = self.store.next_delivery()
                if not item:
                    self.stop.wait(0.5)
                    continue
                now = datetime.now(timezone.utc)
                if item["expires_at"] <= now or not self.store.is_active(item["chat_id"], now):
                    self.store.delete_delivery(item["_id"])
                    continue
                try:
                    self.telegram("sendMessage", {"chat_id": item["chat_id"], "text": item["body"]})
                except urllib.error.HTTPError as exc:
                    if exc.code in (400, 403):
                        self.store.set_enabled(item["chat_id"], False)
                        self.store.clear_pending(item["chat_id"])
                        continue
                    if exc.code == 429:
                        try:
                            wait = int(json.load(exc).get("parameters", {}).get("retry_after", 5))
                        except Exception:
                            wait = 5
                        self.stop.wait(max(1, wait))
                        continue
                    raise
                self.store.mark_sent(item["_id"], now)
                self.stop.wait(0.06)
            except Exception as exc:
                LOG.warning("Delivery failed (%s)", type(exc).__name__)
                self.stop.wait(5)

    def payment_loop(self):
        while not self.stop.is_set():
            if self.billing:
                try:
                    self.billing.reconcile(lambda chat_id, text: self.telegram(
                        "sendMessage", {"chat_id": chat_id, "text": text}))
                except Exception as exc:
                    LOG.warning("Payment polling failed (%s)", type(exc).__name__)
            self.stop.wait(20)

    def run(self):
        threads = [threading.Thread(target=fn, daemon=True) for fn in
                   (self.command_loop, self.monitor, self.deliver, self.payment_loop)]
        for thread in threads:
            thread.start()
        try:
            while not self.stop.wait(1):
                if not all(t.is_alive() for t in threads):
                    raise RuntimeError("Worker stopped")
        finally:
            self.stop.set()
            for thread in threads:
                thread.join(timeout=2)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN first.")
    store = MongoStore.from_env()
    try:
        Bot(token, store).run()
    except KeyboardInterrupt:
        pass
    finally:
        store.close()
