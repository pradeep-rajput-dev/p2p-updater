"""Razorpay Payment Links for one-time subscription purchases."""
import logging
import os
import uuid
from datetime import timedelta

from subscriptions import utcnow

LOG = logging.getLogger("p2p.billing")


# Monthly prices in INR, following the hi2 plan prices.
MONTHLY_PRICES_INR = {"starter": 1, "basic": 100, "standard": 180, "premium": 280, "ultimate": 450}
DEFAULT_PLANS = {
    name: {"amount": rupees * 100, "days": 30}
    for name, rupees in MONTHLY_PRICES_INR.items()
}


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
        if not key and not secret:
            return None
        if not key or not secret:
            raise ValueError("Set both Razorpay keys")
        import razorpay
        return cls(store, razorpay.Client(auth=(key, secret)),
                   {name: cfg.copy() for name, cfg in DEFAULT_PLANS.items()})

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
