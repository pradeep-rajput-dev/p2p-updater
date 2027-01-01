"""Manage subscriptions from the hosting console."""
import argparse

from subscriptions import MongoStore, PLANS, format_status


def main():
    parser = argparse.ArgumentParser(description="Manage P2P bot subscriptions")
    sub = parser.add_subparsers(dest="action", required=True)
    grant = sub.add_parser("grant")
    grant.add_argument("chat_id", type=int)
    grant.add_argument("plan", choices=PLANS)
    grant.add_argument("days", type=int)
    for action in ("status", "revoke"):
        sub.add_parser(action).add_argument("chat_id", type=int)
    args = parser.parse_args()
    if args.chat_id <= 0:
        parser.error("Use the positive private Telegram chat ID from /id.")
    if args.action == "grant" and args.days < 1:
        parser.error("Days must be at least 1.")
    store = MongoStore.from_env()
    try:
        if args.action == "grant":
            expiry = store.grant(args.chat_id, args.plan, args.days)
            print(f"Granted {args.plan} until {expiry.isoformat()}")
        elif args.action == "revoke":
            print("Revoked." if store.revoke(args.chat_id) else "User not found.")
        else:
            print(format_status(store.get_user(args.chat_id)))
    finally:
        store.close()


if __name__ == "__main__":
    main()
