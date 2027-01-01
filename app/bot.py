import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

LOG = logging.getLogger("p2p")
IST = timezone(timedelta(hours=5, minutes=30))
POLL_SECONDS = 2
MAX_OBSERVATION_AGE = timedelta(seconds=4)
BINANCE_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
AD_DETAIL_URL = "https://p2p.binance.com/bapi/c2c/v2/public/c2c/adv/selected-adv/"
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


def display_time(value):
    if value is None:
        return "उपलब्ध नहीं"
    return value.astimezone(IST).strftime("%d-%m-%Y %H:%M:%S IST")


def parse_ad_time(value):
    """Accept Binance epoch seconds, milliseconds or timezone-aware ISO dates."""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            stamp = float(value)
            if stamp >= 100_000_000_000:
                stamp /= 1000
            if stamp < 1_000_000_000:
                return None
            return datetime.fromtimestamp(stamp, timezone.utc)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def display_count(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and n >= 0 and n == n.to_integral_value():
            return str(int(n))
    except (InvalidOperation, ValueError, OverflowError):
        pass
    return "उपलब्ध नहीं"


def display_rate(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and 0 <= n <= 100:
            if n <= 1:
                n *= 100
            return f"{n:.2f}%"
    except (InvalidOperation, ValueError):
        pass
    return "उपलब्ध नहीं"


def simple_terms(value):
    """Only accept clearly non-restrictive payment notes; skip unknown conditions."""
    if absent(value):
        return ""
    if not isinstance(value, str) or len(value) > 1200:
        return None
    if not value.strip():
        return ""
    methods = "|".join(re.escape(name) for name in sorted(ALLOWED, key=len, reverse=True))
    payment = re.compile(
        rf"(?:(?:please )?(?:pay|payment) (?:via|by|through) )?(?:{methods})"
        r"(?: payment)?(?: only)?", re.IGNORECASE)
    clauses = [part.strip() for part in re.split(r"[\n\r,;.!|]+", value) if part.strip()]
    if not clauses or any(not payment.fullmatch(part) and
                          part.casefold() not in ("thanks", "thank you") for part in clauses):
        return None
    return value.strip()


def inr_text(value):
    amount = format(Decimal(value), ",f")
    return amount.rstrip("0").rstrip(".") if "." in amount else amount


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
                    "buyerRegDaysLimit", "buyerBtcPositionLimit",
                    "autoReplyMsg", "isStarTraderAdditionalKycExclusion",
                    "isStarTraderCounterpartyConditionsExclusion"):
            if not absent(adv.get(key)):
                return None
        terms = simple_terms(adv.get("remarks"))
        if terms is None:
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
        ad_min = Decimal(str(adv["minSingleTransAmount"]))
        ad_max = Decimal(str(adv["maxSingleTransAmount"]))
        surplus = Decimal(str(adv["surplusAmount"]))
        if not all(n.is_finite() for n in (price, ad_min, ad_max, surplus)):
            return None
        if (price <= 0 or price >= MAX_PRICE or not Decimal("900") <= ad_min <= Decimal("20000")
                or ad_max < ad_min or surplus <= 0):
            return None
        low = ad_min
        high = min(ad_max, surplus * price).quantize(Decimal("0.01"), rounding="ROUND_DOWN")
        if low > high:
            return None
        ident = str(adv["advNo"])
        if not ident:
            return None
        profile = row.get("advertiser") or {}
        advertiser = " ".join(str(profile.get("nickName") or "उपलब्ध नहीं").split())
        return {"id": ident, "price": str(price), "low": str(low),
                "high": str(high), "ad_min": str(ad_min), "ad_max": str(ad_max),
                "terms": terms, "methods": list(dict.fromkeys(names)), "seller": advertiser,
                "created_at": parse_ad_time(adv.get("createTime")),
                "payment_minutes": display_count(adv.get("payTimeLimit")),
                "orders": display_count(profile.get("orderCount")),
                "month_orders": display_count(profile.get("monthOrderCount")),
                "completed_month": display_count(profile.get("completedOrderNumOfLatest30day")),
                "completion": display_rate(profile.get("monthFinishRate")),
                "feedback": display_rate(profile.get("positiveRate",
                    profile.get("positiveFeedbackRate"))),
                "release_seconds": display_count(profile.get("advConfirmTime"))}
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return None


def parse_verified_detail(detail, expected_id, expected_price):
    """Require the detail response, whose tags can differ from search results."""
    try:
        adv = detail["adv"]
        required = ("advStatus", "takerAdditionalKycRequired", "buyerKycLimit",
                    "adTradeInstructionTagInfoRets", "adAdditionalKycVerifyItems", "remarks")
        if any(key not in adv for key in required) or str(adv["advStatus"]) != "1":
            return None
        if adv.get("isTradable") is False:
            return None
        # The detail endpoint may return null for isTradable. The current search
        # result must independently have marked this ad tradable.
        detail = {**detail, "adv": {**adv, "isTradable": True}}
        offer = parse_offer(detail)
        if not offer or offer["id"] != expected_id:
            return None
        if Decimal(offer["price"]) != Decimal(expected_price):
            return None
        return offer
    except (KeyError, TypeError, ValueError, InvalidOperation, AttributeError):
        return None


def fetch_ad_detail(adv_no):
    if not isinstance(adv_no, str) or not adv_no.isdigit() or len(adv_no) > 32:
        raise ValueError("Invalid advertisement ID")
    req = urllib.request.Request(AD_DETAIL_URL + adv_no, headers={
        "Accept": "application/json", "User-Agent": "P2P-Alert-Bot/1.0",
    })
    with urllib.request.urlopen(req, timeout=5) as response:
        result = json.load(response)
    if not result.get("success") or not isinstance(result.get("data"), dict):
        raise RuntimeError("Unexpected Binance detail response")
    return result["data"]


def offer_text(offer, observed_at=None):
    lines = [
        "🔔 Binance P2P · USDT",
        f"विक्रेता · {offer['seller']}",
        f"कीमत · ₹{offer['price']} / USDT",
        f"विज्ञापन की सीमा · ₹{inr_text(offer['ad_min'])}–₹{inr_text(offer['ad_max'])}",
        f"उपलब्ध सीमा · ₹{inr_text(offer['low'])}–₹{inr_text(offer['high'])}",
        f"पेमेंट · {', '.join(offer['methods'])}",
        "",
        "📋 विक्रेता की दर्ज शर्तें",
        offer['terms'] or "Binance के विवरण में लिखित शर्त नहीं मिली।",
        "",
    ]
    stats = []
    for key, label in (("orders", "कुल ऑर्डर"), ("month_orders", "30 दिन के ऑर्डर"),
                       ("completed_month", "30 दिन में पूरे"), ("completion", "कंप्लीशन"),
                       ("feedback", "फीडबैक")):
        if offer.get(key) and offer[key] != "उपलब्ध नहीं":
            stats.append(f"{label} · {offer[key]}")
    if stats:
        lines.extend(["", *stats])
    if offer.get("payment_minutes") != "उपलब्ध नहीं":
        lines.append(f"पेमेंट समय सीमा · {offer['payment_minutes']} मिनट")
    if offer.get("release_seconds") != "उपलब्ध नहीं":
        lines.append(f"औसत रिलीज़ · {offer['release_seconds']} सेकंड")
    lines.append(f"बॉट ने देखा · {display_time(observed_at)}")
    if offer.get("created_at"):
        lines.append(f"विज्ञापन बना · {display_time(offer['created_at'])}")
    lines.extend([f"ID · {offer['id']}", MARKET_URL])
    return "\n".join(lines)



from subscriptions import MongoStore, PLANS, format_status
from razorpay_billing import RazorpayBilling


class Bot:
    def __init__(self, token, store):
        self.token = token
        self.store = store
        self.billing = RazorpayBilling.from_env(store)
        self.stop = threading.Event()
        self.live_lock = threading.Lock()
        self.live_offers = {}
        self.detail_cache = {}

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
        backoff = POLL_SECONDS

        def fetch_page(page):
            response = request_json(BINANCE_URL, {
                "page": page, "rows": 20, "payTypes": [],
                "asset": "USDT", "tradeType": "BUY", "fiat": "INR",
            }, timeout=5)
            seen = datetime.now(timezone.utc)
            if not response.get("success") or not isinstance(response.get("data"), list):
                raise RuntimeError("Unexpected Binance response")
            return response["data"], seen

        with ThreadPoolExecutor(max_workers=min(3, pages)) as pool:
            while not self.stop.is_set():
                started = time.monotonic()
                try:
                    offers = {}
                    futures = [pool.submit(fetch_page, page) for page in range(1, pages + 1)]
                    for future in as_completed(futures):
                        rows, seen = future.result()
                        for row in rows:
                            offer = parse_offer(row)
                            if offer:
                                fingerprint = offer["id"] + ":" + offer["price"]
                                offers[fingerprint] = (offer, seen)
                    now = datetime.now(timezone.utc)
                    offers = {key: value for key, value in offers.items()
                              if now - value[1] <= MAX_OBSERVATION_AGE}
                    with self.live_lock:
                        self.live_offers = {key: seen for key, (_, seen) in offers.items()}
                    users = self.store.active_chat_ids(now)
                    for fingerprint, (offer, seen) in offers.items():
                        self.store.enqueue(users, fingerprint, offer_text(offer, seen), seen)
                    self.store.expire_pending(now)
                    backoff = POLL_SECONDS
                except Exception as exc:
                    with self.live_lock:
                        self.live_offers = {}
                    LOG.warning("P2P check failed (%s); retrying", type(exc).__name__)
                    backoff = min(300, max(10, backoff * 2))
                self.stop.wait(max(0.1, backoff - (time.monotonic() - started)))

    def delivery_is_fresh(self, item, now):
        # Delivery IDs are stored as chat_id:advertisement_id:price.
        fingerprint = item["_id"].split(":", 1)[1]
        with self.live_lock:
            seen = self.live_offers.get(fingerprint)
        return seen is not None and timedelta(0) <= now - seen <= MAX_OBSERVATION_AGE

    def verified_delivery_offer(self, fingerprint):
        # Cache briefly across subscribers so one ad is not fetched per user.
        now = time.monotonic()
        cached = self.detail_cache.get(fingerprint)
        if cached and now - cached[0] < (2 if cached[1] else 10):
            return cached[1]
        adv_no, price = fingerprint.rsplit(":", 1)
        detail = fetch_ad_detail(adv_no)
        offer = parse_verified_detail(detail, adv_no, price)
        if len(self.detail_cache) >= 1000:
            self.detail_cache.clear()
        self.detail_cache[fingerprint] = (time.monotonic(), offer)
        return offer

    def deliver(self):
        while not self.stop.is_set():
            try:
                item = self.store.next_delivery()
                if not item:
                    self.stop.wait(0.5)
                    continue
                now = datetime.now(timezone.utc)
                if (item["expires_at"] <= now or not self.delivery_is_fresh(item, now)
                        or not self.store.is_active(item["chat_id"], now)):
                    self.store.delete_delivery(item["_id"])
                    continue
                fingerprint = item["_id"].split(":", 1)[1]
                offer = self.verified_delivery_offer(fingerprint)
                if not offer:
                    self.store.delete_delivery(item["_id"])
                    continue
                now = datetime.now(timezone.utc)
                if item["expires_at"] <= now or not self.delivery_is_fresh(item, now):
                    self.store.delete_delivery(item["_id"])
                    continue
                with self.live_lock:
                    seen = self.live_offers.get(fingerprint)
                try:
                    body = offer_text(offer, seen) + f"\nभेजने का समय · {display_time(now)}"
                    self.telegram("sendMessage", {"chat_id": item["chat_id"], "text": body,
                                                  "disable_web_page_preview": True})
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
