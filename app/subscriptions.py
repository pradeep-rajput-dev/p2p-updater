"""MongoDB-backed subscription records and alert delivery state."""
import os
from datetime import datetime, timedelta, timezone

PLANS = ("starter", "basic", "standard", "premium", "ultimate")


def utcnow():
    return datetime.now(timezone.utc)


def format_status(user, now=None):
    now = now or utcnow()
    if not user:
        return "कोई सक्रिय सदस्यता नहीं है। /start से बॉट शुरू करें।"
    expiry = user.get("expires_at")
    active = expiry is not None and expiry > now and user.get("plan_id") in (*PLANS, "trial")
    if not active:
        return "कोई सक्रिय सदस्यता नहीं है। /plans से प्लान देखें।"
    return (f"प्लान: {user['plan_id']}\n"
            f"समाप्ति: {expiry.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC\n"
            f"अलर्ट: {'चालू' if user.get('enabled') else 'बंद (/start से चालू करें)'}")


class MongoStore:
    def __init__(self, client, name):
        self.client = client
        db = client[name]
        self.users = db.users
        self.deliveries = db.deliveries
        self.state = db.state
        self.payments = db.payments
        self.users.create_index([("enabled", 1), ("expires_at", 1)])
        self.deliveries.create_index([("sent", 1), ("expires_at", 1)])
        self.payments.create_index([("status", 1), ("created_at", 1)])

    @classmethod
    def from_env(cls):
        from pymongo import MongoClient
        uri = os.environ.get("MONGODB_URI", "").strip()
        if not uri:
            raise SystemExit("Set MONGODB_URI first.")
        client = MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=15000)
        client.admin.command("ping")
        return cls(client, os.environ.get("MONGODB_DB", "p2p_updater"))

    def close(self):
        self.client.close()

    def ensure_user(self, chat_id):
        self.users.update_one({"_id": chat_id}, {"$setOnInsert": {
            "plan_id": "free", "expires_at": None, "enabled": False,
            "trial_used": False, "created_at": utcnow(), "history": []
        }}, upsert=True)

    def get_user(self, chat_id):
        return self.users.find_one({"_id": chat_id})

    def set_enabled(self, chat_id, enabled):
        self.ensure_user(chat_id)
        self.users.update_one({"_id": chat_id}, {"$set": {"enabled": enabled}})

    def is_active(self, chat_id, now):
        return self.users.find_one({"_id": chat_id, **self.active_filter(now)}, {"_id": 1}) is not None

    @staticmethod
    def active_filter(now):
        return {"enabled": True, "plan_id": {"$in": [*PLANS, "trial"]},
                "expires_at": {"$gt": now}}

    def active_chat_ids(self, now):
        return [u["_id"] for u in self.users.find(self.active_filter(now), {"_id": 1})]

    def activate_trial(self, chat_id):
        days = int(os.environ.get("TRIAL_DAYS", "1"))
        if days <= 0:
            return False
        self.ensure_user(chat_id)
        now = utcnow()
        expiry = now + timedelta(days=days)
        result = self.users.update_one({
            "_id": chat_id, "trial_used": {"$ne": True},
            "$or": [{"expires_at": None}, {"expires_at": {"$lte": now}}]
        }, {"$set": {"plan_id": "trial", "expires_at": expiry, "trial_used": True},
            "$push": {"history": {"action": "trial", "plan_id": "trial",
                                   "at": now, "expires_at": expiry}}})
        return result.modified_count == 1

    def grant(self, chat_id, plan, days):
        if plan not in PLANS or days < 1:
            raise ValueError("Choose a paid plan and at least one day.")
        self.ensure_user(chat_id)
        user = self.get_user(chat_id)
        now = utcnow()
        old_expiry = user.get("expires_at")
        base = old_expiry if user.get("plan_id") == plan and old_expiry and old_expiry > now else now
        expiry = base + timedelta(days=days)
        self.users.update_one({"_id": chat_id}, {
            "$set": {"plan_id": plan, "expires_at": expiry},
            "$push": {"history": {"action": "grant", "plan_id": plan,
                                   "at": now, "expires_at": expiry}}
        })
        return expiry

    def revoke(self, chat_id):
        now = utcnow()
        result = self.users.update_one({"_id": chat_id}, {
            "$set": {"plan_id": "free", "expires_at": None},
            "$push": {"history": {"action": "revoke", "at": now}}
        })
        self.clear_pending(chat_id)
        return result.matched_count == 1

    def get_offset(self):
        doc = self.state.find_one({"_id": "telegram_offset"})
        return int(doc["value"]) if doc else 0

    def set_offset(self, offset):
        self.state.update_one({"_id": "telegram_offset"}, {"$set": {"value": offset}}, upsert=True)

    def enqueue(self, chat_ids, fingerprint, body, now):
        from pymongo import UpdateOne
        if not chat_ids:
            return
        expiry = now + timedelta(seconds=20)
        ops = [UpdateOne({"_id": f"{chat_id}:{fingerprint}"}, {
            "$setOnInsert": {"chat_id": chat_id, "sent": False},
            "$set": {"body": body, "expires_at": expiry}
        }, upsert=True) for chat_id in chat_ids]
        self.deliveries.bulk_write(ops, ordered=False)

    def expire_pending(self, now):
        self.deliveries.delete_many({"sent": False, "expires_at": {"$lte": now}})

    def clear_pending(self, chat_id):
        self.deliveries.delete_many({"chat_id": chat_id, "sent": False})

    def next_delivery(self):
        return self.deliveries.find_one({"sent": False}, sort=[("expires_at", 1)])

    def delete_delivery(self, ident):
        self.deliveries.delete_one({"_id": ident, "sent": False})

    def mark_sent(self, ident, now):
        self.deliveries.update_one({"_id": ident}, {"$set": {"sent": True, "sent_at": now}})


    def save_payment(self, order):
        self.payments.insert_one(order)

    def update_payment(self, reference, fields):
        self.payments.update_one({"_id": reference}, {"$set": fields})

    def pending_payments(self):
        return self.payments.find({"status": {"$in": ["issued", "applied"]}}).sort("created_at", 1)

    def apply_payment(self, chat_id, plan, days, link_id):
        """Extend once per payment link, including after a worker restart."""
        if plan not in PLANS or days < 1:
            raise ValueError("Invalid plan")
        self.ensure_user(chat_id)
        for _ in range(8):
            user = self.get_user(chat_id)
            if any(item.get("payment_link_id") == link_id for item in user.get("history", [])):
                return
            now = utcnow()
            old_expiry = user.get("expires_at")
            base = old_expiry if user.get("plan_id") == plan and old_expiry and old_expiry > now else now
            expiry = base + timedelta(days=days)
            result = self.users.update_one({
                "_id": chat_id, "plan_id": user.get("plan_id"),
                "expires_at": old_expiry, "history.payment_link_id": {"$ne": link_id}
            }, {"$set": {"plan_id": plan, "expires_at": expiry},
                "$push": {"history": {"action": "payment", "plan_id": plan,
                    "at": now, "expires_at": expiry, "payment_link_id": link_id}}})
            if result.matched_count:
                return
        raise RuntimeError("Subscription changed; retry later")
