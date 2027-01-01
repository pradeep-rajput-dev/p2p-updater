"""Razorpay Payment Links for one-time subscription purchases."""
import json
import logging
import os
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from subscriptions import PLANS, utcnow

LOG = logging.getLogger("p2p.billing")


def parse_plans(raw):
    if not raw:
        return {}
    data = json.loads(raw, parse_float=Decimal)
    if not isinstance(data, dict):
        raise ValueError("RAZORPAY_PLANS_JSON must be an object")
    plans = {}
    for name, config in data.items():
        if name not in PLANS or not isinstance(config, dict):
            raise ValueError("Unknown plan")
        try:
            rupees = Decimal(str(config["amount_inr"]))
            paise = rupees * 100
            days = config["days"]
            if (not paise.is_finite() or paise < 100 or paise != paise.to_integral_value()
                    or type(days) is not int or days < 1 or days > 3650):
                raise ValueError("Invalid price or duration")
            plans[name] = {"amount": int(paise), "days": days}
        except (KeyError, InvalidOperation, TypeError) as exc:
            raise ValueError("Invalid plan configuration") from exc
    return plans


def matches_paid_link(link, order):
    return (link.get("id") == order["link_id"]
            and link.get("reference_id") == order["_id"]
            and link.get("currency") == "INR"
            and link.get("amount") == order["amount"]
            and link.get("amount_paid") == order["amount"]
            and link.get("status") == "paid")


class RazorpayBilling:
    def __init__(self, store, client, plans):
        self.store = store
        self.client = client
        self.plans = plans

    @classmethod
    def from_env(cls, store):
        key = os.environ.get("RAZORPAY_KEY_ID", "").strip()
        secret = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()
        plans = parse_plans(os.environ.get("RAZORPAY_PLANS_JSON", ""))
        if not key and not secret and not plans:
            return None
        if not key or not secret or not plans:
            raise ValueError("Set both Razorpay keys and RAZORPAY_PLANS_JSON")
        import razorpay
        return cls(store, razorpay.Client(auth=(key, secret)), plans)

    def plan_text(self):
        return "\n".join(
            f"{name} · ₹{cfg['amount'] / 100:.2f} · {cfg['days']} दिन · /buy {name}"
            for name, cfg in self.plans.items())

    def create_link(self, chat_id, plan):
        cfg = self.plans.get(plan)
        if not cfg:
            raise ValueError("Unknown plan")
        now = utcnow()
        existing = self.store.payments.find_one({
            "chat_id": chat_id, "plan_id": plan, "status": "issued",
            "expires_at": {"$gt": now}
        })
        if existing:
            return existing["url"]
        reference = uuid.uuid4().hex[:24]
        expiry = now + timedelta(hours=1)
        order = {"_id": reference, "chat_id": chat_id, "plan_id": plan,
                 "amount": cfg["amount"], "days": cfg["days"], "status": "creating",
                 "created_at": now, "expires_at": expiry}
        self.store.save_payment(order)
        link = self.client.payment_link.create({
            "amount": cfg["amount"], "currency": "INR", "accept_partial": False,
            "reference_id": reference, "description": f"P2P Updater {plan}",
            "expire_by": int(expiry.timestamp()),
            "notify": {"sms": False, "email": False}, "reminder_enable": False
        })
        if not link.get("id") or not link.get("short_url"):
            raise RuntimeError("Incomplete payment link response")
        self.store.update_payment(reference, {"link_id": link["id"], "url": link["short_url"],
                                               "status": "issued"})
        return link["short_url"]

    def reconcile(self, send_message):
        for order in self.store.pending_payments():
            try:
                reference = order["_id"]
                if order["status"] == "issued":
                    link = self.client.payment_link.fetch(order["link_id"])
                    if matches_paid_link(link, order):
                        self.store.apply_payment(order["chat_id"], order["plan_id"],
                                                 order["days"], order["link_id"])
                        self.store.update_payment(reference, {"status": "applied"})
                    elif link.get("status") in ("cancelled", "expired"):
                        self.store.update_payment(reference, {"status": link["status"]})
                        continue
                    else:
                        continue
                send_message(order["chat_id"],
                             f"✅ {order['plan_id']} की सदस्यता चालू हो गई। /status से अवधि देखें। "
                             "अलर्ट के लिए /start भेजें।")
                self.store.update_payment(reference, {"status": "notified"})
            except Exception as exc:
                LOG.warning("Payment processing delayed (%s)", type(exc).__name__)
