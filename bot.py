import contextlib
import json
import logging
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation

LOG = logging.getLogger("p2p")
BINANCE_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
MAX_PRICE = Decimal(os.getenv("MAX_PRICE_INR", "102"))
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


class Database:
    def __init__(self, connection, postgres):
        self.connection = connection
        self.postgres = postgres

    def execute(self, sql, args=()):
        if self.postgres:
            sql = sql.replace("?", "%s")
        return self.connection.execute(sql, args)

    def executescript(self, script):
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)


@contextlib.contextmanager
def database(path):
    postgres = path.startswith(("postgres://", "postgresql://"))
    if postgres:
        import psycopg
        conn = psycopg.connect(path, connect_timeout=15)
    else:
        conn = sqlite3.connect(path, timeout=15)
        conn.execute("PRAGMA journal_mode=WAL")
    try:
        with conn:
            yield Database(conn, postgres)
    finally:
        conn.close()


class Bot:
    def __init__(self, token, db_path):
        self.token = token
        self.db = db_path
        self.stop = threading.Event()
        with database(self.db) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS subscribers (chat_id BIGINT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS outbox (
                  chat_id BIGINT NOT NULL, fingerprint TEXT NOT NULL,
                  body TEXT NOT NULL, expires DOUBLE PRECISION NOT NULL, sent INTEGER NOT NULL DEFAULT 0,
                  PRIMARY KEY(chat_id, fingerprint));
                CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
            """)

    def telegram(self, method, payload, timeout=30):
        result = request_json(f"https://api.telegram.org/bot{self.token}/{method}", payload, timeout)
        if not result.get("ok"):
            raise RuntimeError("Telegram request failed")
        return result["result"]

    def command_loop(self):
        with database(self.db) as db:
            row = db.execute("SELECT value FROM state WHERE key='offset'").fetchone()
        offset = int(row[0]) if row else 0
        while not self.stop.is_set():
            try:
                updates = self.telegram("getUpdates", {"offset": offset, "timeout": 20,
                                                       "allowed_updates": ["message"]}, 30)
                for update in updates:
                    msg = update.get("message") or {}
                    chat = msg.get("chat") or {}
                    if chat.get("type") == "private" and isinstance(chat.get("id"), int):
                        chat_id = chat["id"]
                        cmd = (msg.get("text") or "").split()
                        cmd = cmd[0].split("@")[0].lower() if cmd else ""
                        reply = None
                        if cmd == "/start":
                            with database(self.db) as db:
                                db.execute("INSERT INTO subscribers VALUES (?) ON CONFLICT(chat_id) DO NOTHING", (chat_id,))
                            reply = "✅ अलर्ट चालू हैं। /stop से बंद करें, /status से स्थिति देखें।"
                        elif cmd == "/stop":
                            with database(self.db) as db:
                                db.execute("DELETE FROM subscribers WHERE chat_id=?", (chat_id,))
                                db.execute("DELETE FROM outbox WHERE chat_id=?", (chat_id,))
                            reply = "अलर्ट बंद कर दिए गए हैं।"
                        elif cmd == "/status":
                            with database(self.db) as db:
                                active = db.execute("SELECT 1 FROM subscribers WHERE chat_id=?", (chat_id,)).fetchone()
                            reply = "अलर्ट चालू हैं।" if active else "अलर्ट बंद हैं। /start से चालू करें।"
                        elif cmd == "/test":
                            reply = ("🔔 डेमो, असली डील नहीं।\n₹99.80 / USDT\n"
                                     "₹5,000–₹12,000 · UPI\nअतिरिक्त शर्त नहीं (उदाहरण)")
                        elif cmd == "/help":
                            reply = "/start · /stop · /status · /test"
                        if reply:
                            self.telegram("sendMessage", {"chat_id": chat_id, "text": reply})
                    offset = update["update_id"] + 1
                    with database(self.db) as db:
                        db.execute("INSERT INTO state VALUES ('offset', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(offset),))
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
                now = time.time()
                with database(self.db) as db:
                    for offer in offers:
                        fingerprint = offer["id"] + ":" + offer["price"]
                        db.execute("""
                          INSERT INTO outbox(chat_id,fingerprint,body,expires)
                          SELECT chat_id,?,?,? FROM subscribers WHERE TRUE
                          ON CONFLICT(chat_id,fingerprint) DO UPDATE SET
                            body=excluded.body, expires=excluded.expires
                            WHERE outbox.sent=0
                        """, (fingerprint, offer_text(offer), now + 30))
                    db.execute("DELETE FROM outbox WHERE sent=0 AND expires<?", (now,))
                delay = 5
            except Exception as exc:
                LOG.warning("P2P check failed (%s); retrying", type(exc).__name__)
                delay = min(300, max(10, delay * 2))
            self.stop.wait(max(0.1, delay - (time.monotonic() - started)))

    def deliver(self):
        while not self.stop.is_set():
            try:
                with database(self.db) as db:
                    item = db.execute("""
                      SELECT o.chat_id,o.fingerprint,o.body FROM outbox o
                      JOIN subscribers s ON s.chat_id=o.chat_id
                      WHERE o.sent=0 AND o.expires>? ORDER BY o.expires LIMIT 1
                    """, (time.time(),)).fetchone()
                if not item:
                    self.stop.wait(0.5)
                    continue
                chat_id, fingerprint, body = item
                try:
                    self.telegram("sendMessage", {"chat_id": chat_id, "text": body})
                except urllib.error.HTTPError as exc:
                    if exc.code in (400, 403):
                        with database(self.db) as db:
                            db.execute("DELETE FROM subscribers WHERE chat_id=?", (chat_id,))
                            db.execute("DELETE FROM outbox WHERE chat_id=?", (chat_id,))
                        continue
                    if exc.code == 429:
                        try:
                            wait = int(json.load(exc).get("parameters", {}).get("retry_after", 5))
                        except Exception:
                            wait = 5
                        self.stop.wait(max(1, wait))
                        continue
                    raise
                with database(self.db) as db:
                    db.execute("UPDATE outbox SET sent=1 WHERE chat_id=? AND fingerprint=?",
                               (chat_id, fingerprint))
                self.stop.wait(0.06)
            except Exception as exc:
                LOG.warning("Delivery failed (%s)", type(exc).__name__)
                self.stop.wait(5)

    def run(self):
        threads = [threading.Thread(target=fn, daemon=True) for fn in
                   (self.command_loop, self.monitor, self.deliver)]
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
    path = os.getenv("DATABASE_URL") or os.getenv("DB_PATH", "data/bot.sqlite3")
    if not path.startswith(("postgres://", "postgresql://")):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    try:
        Bot(token, path).run()
    except KeyboardInterrupt:
        pass
