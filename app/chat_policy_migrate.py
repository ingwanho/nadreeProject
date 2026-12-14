"""Read-only plan by default; initialize legacy chat policy without reopening it."""
import argparse
from collections import Counter

from app.chat import FirebaseChat
from app.config import Settings
from chat.functions.chat_core import ChatError


def run(store, *, apply=False):
    counters = Counter()
    query = store.db.collection("chatRoomAccess").order_by("__name__")
    cursor = None
    while True:
        page = list((query.start_after(cursor) if cursor else query).limit(100).stream())
        if not page:
            break
        for room in page:
            try:
                counters[store.migrate_room_policy(room.id, apply=apply)] += 1
            except ChatError:
                counters["invalid"] += 1
        cursor = {"__name__": page[-1].reference}
    if apply:
        from google.cloud.firestore_v1.base_query import FieldFilter
        pending = store.db.collection("chatBlockPairs").where(filter=FieldFilter("pending", "==", True))
        while list(pending.limit(1).stream()):
            result = store.retry_blocks()
            counters["reconciledRooms"] += result["updated"]
            if result["failed"]:
                counters["invalid"] += result["failed"]
                break
    return {"mode": "apply" if apply else "plan", **counters}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Persist conservative legacy policy and repair jobs")
    args = parser.parse_args()
    result = run(FirebaseChat(Settings()).store(), apply=args.apply)
    print(result)
    if result.get("invalid"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
