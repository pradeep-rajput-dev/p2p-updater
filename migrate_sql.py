"""Import existing SQL subscribers and sent alert fingerprints into MongoDB."""
import argparse
import os
import sqlite3
from datetime import datetime, timezone

from subscriptions import MongoStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--sqlite", help="Path to the old SQLite database")
    source.add_argument("--postgres", action="store_true", help="Read DATABASE_URL using psycopg")
    args = parser.parse_args()
    if args.postgres:
        import psycopg
        conn = psycopg.connect(os.environ["DATABASE_URL"])
    else:
        conn = sqlite3.connect(args.sqlite)
    store = MongoStore.from_env()
    count = 0
    try:
        for (chat_id,) in conn.execute("SELECT chat_id FROM subscribers"):
            # Existing alert subscriptions become enabled free accounts.
            store.set_enabled(int(chat_id), True)
            count += 1
        sent = 0
        for chat_id, fingerprint, body in conn.execute(
                "SELECT chat_id, fingerprint, body FROM outbox WHERE sent=1"):
            store.deliveries.update_one({"_id": f"{chat_id}:{fingerprint}"}, {
                "$setOnInsert": {"chat_id": chat_id, "body": body, "sent": True,
                                 "expires_at": datetime.now(timezone.utc)}
            }, upsert=True)
            sent += 1
        print(f"Imported {count} subscribers and {sent} sent alerts.")
    finally:
        conn.close()
        store.close()


if __name__ == "__main__":
    main()
