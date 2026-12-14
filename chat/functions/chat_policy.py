"""Server-only customer/shop block ownership and versioned room projections."""
import hashlib
import re
from datetime import datetime, timezone

from google.cloud.firestore_v1.base_query import FieldFilter

FIELDS = ("customerBlocked", "shopBlocked", "blocked", "status")
ROOM_ID = re.compile(r"(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|[0-9a-f]{64}|inquiry_(?:[A-Za-z0-9]{20}|[0-9a-f]{64}))\Z")


class ChatError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message
        super().__init__(message)


def pair_key(customer, shop):
    return hashlib.sha256((customer + "\n" + shop).encode()).hexdigest()


def paths(customer, shop):
    return (f"customerChatBlocks/{customer}/shops/{shop}",
            f"shopChatBlocks/{shop}/customers/{customer}",
            "chatBlockPairs/" + pair_key(customer, shop))


def invalid():
    raise ChatError("failed-precondition", "CHAT_DATA_INVALID")


def base_open(room):
    if room.get("status") not in ("open", "read_only"):
        invalid()
    metadata = ("customerBlocked", "shopBlocked", "accessRevision", "baseOpen", "otherBlocked")
    present = [field in room for field in metadata]
    if any(present) and not all(present):
        invalid()
    if all(present):
        if any(type(room.get(field)) is not bool for field in ("customerBlocked", "shopBlocked", "baseOpen", "otherBlocked", "blocked")):
            invalid()
        if type(room["accessRevision"]) is not int or room["accessRevision"] < 1:
            invalid()
        if room["blocked"] != any(room[field] for field in ("customerBlocked", "shopBlocked", "otherBlocked")):
            invalid()
        if room["status"] == "open" and (room["blocked"] or not room["baseOpen"]):
            invalid()
        return room["baseOpen"]
    if type(room.get("blocked")) is not bool or room.get("status") not in ("open", "read_only"):
        invalid()
    return room["status"] == "open"


def project(room, customer, shop, pair, *, link=None, fresh=False, base=None):
    original_base = base_open(room)
    if type(pair.get("otherBlocked", False)) is not bool:
        invalid()
    original_other = room.get("otherBlocked", room["blocked"]) or pair.get("otherBlocked", False)
    for source in (customer, shop):
        if source and type(source.get("blocked")) is not bool:
            invalid()
    current_base = original_base if base is None else base
    blocked = bool(customer.get("blocked") or shop.get("blocked") or original_other)
    closed = bool(room.get("bookingId") and (not link or link.get("closed") or link.get("blocked")))
    expired = room.get("kind") == "inquiry" and room["expiresAt"] <= datetime.now(timezone.utc)
    result = {"customerBlocked": customer.get("blocked", False), "shopBlocked": shop.get("blocked", False),
              "otherBlocked": original_other, "baseOpen": current_base, "blocked": blocked,
              "status": "open" if current_base and not blocked and not closed and not expired else "read_only"}
    revision = room.get("accessRevision", 0)
    changed = any(room.get(key) != result[key] for key in (*FIELDS, "baseOpen", "otherBlocked"))
    result["accessRevision"] = 1 if fresh else revision + int(changed) if revision else 1
    return result


class ChatPolicy:
    def policy_inputs(self, tx, room):
        customer, shop = room.get("customerUid"), room.get("shopId")
        if any(not isinstance(value, str) or not 1 <= len(value) <= 128 or "/" in value for value in (customer, shop)):
            invalid()
        values = [self.read(tx, path) or {} for path in paths(customer, shop)]
        for value in values:
            if value and (value.get("customerUid") != customer or value.get("shopId") != shop):
                invalid()
        pair = values[2]
        if pair.get("deleting"):
            raise ChatError("not-found", "CHAT_NOT_FOUND")
        if any(type(pair.get(field, 0)) is not int or pair.get(field, 0) < 0 for field in ("revision", "blockEpoch")):
            invalid()
        link = None
        if room.get("bookingId"):
            key = hashlib.sha256(room["bookingId"].encode()).hexdigest()
            link = self.read(tx, "bookingChatAccess/" + key)
        return (*values, link)

    def room_policy(self, tx, room, *, fresh=False, base=None, inputs=None):
        customer, shop, pair, link = inputs or self.policy_inputs(tx, room)
        return project(room, customer, shop, pair, link=link, fresh=fresh, base=base), pair

    def set_block(self, uid, sid, room_id, blocked, *, side):
        if not isinstance(room_id, str) or not ROOM_ID.fullmatch(room_id) or type(blocked) is not bool:
            raise ChatError("invalid-argument", "INVALID_INPUT")
        def action(tx):
            user = self.user(tx, uid, sid)
            if user.get("kind") != ("customer" if side == "customer" else "admin"):
                raise ChatError("permission-denied", "CHAT_ACCESS_DENIED")
            room = self.read(tx, "chatRoomAccess/" + room_id)
            if not room:
                raise ChatError("not-found", "CHAT_NOT_FOUND")
            self.access(tx, uid, sid, room)
            if self.expired(room):
                raise ChatError("not-found", "CHAT_NOT_FOUND")
            shop_data = self.read(tx, "chatShops/" + room["shopId"])
            if not shop_data or not shop_data.get("active"):
                raise ChatError("not-found", "CHAT_NOT_FOUND")
            if side == "shop":
                member = self.member(tx, uid, room["shopId"])
                if not member or member.get("canReply") is not True:
                    raise ChatError("permission-denied", "CHAT_ACCESS_DENIED")
            customer, shop, pair, link = self.policy_inputs(tx, room)
            source = customer if side == "customer" else shop
            if source and type(source.get("blocked")) is not bool:
                invalid()
            changed = source.get("blocked", False) != blocked
            identity = {"customerUid": room["customerUid"], "shopId": room["shopId"]}
            source = {**identity, "blocked": blocked, "updatedAt": datetime.now(timezone.utc)}
            if side == "customer":
                customer = source
            else:
                shop = source
            if changed:
                pair = {**pair, **identity, "revision": pair.get("revision", 0) + 1,
                        "blockEpoch": pair.get("blockEpoch", 0) + int(blocked),
                        "pending": True, "cursor": None, "updatedAt": source["updatedAt"]}
            value = project(room, customer, shop, pair, link=link)
            if changed:
                locations = paths(room["customerUid"], room["shopId"])
                tx.set(self.ref(locations[0 if side == "customer" else 1]), source)
                tx.set(self.ref(locations[2]), pair)
                tx.create(self.ref(locations[2] + "/changes/" + str(pair["revision"])),
                          {"revision": pair["revision"], "createdAt": source["updatedAt"]})
            if any(room.get(key) != field for key, field in value.items()):
                tx.update(self.ref("chatRoomAccess/" + room_id), value)
            return {"roomId": room_id, "shopId": room["shopId"], **{field: value[field] for field in (*FIELDS, "accessRevision")}}
        return self.run(action)

    def reconcile_pair(self, key):
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
            raise ChatError("invalid-argument", "INVALID_INPUT")
        reference = self.ref("chatBlockPairs/" + key)
        pair = reference.get().to_dict()
        if not pair or pair.get("deleting") or not pair.get("pending"):
            return {"updated": 0, "failed": 0}
        revision, updated, failed = pair["revision"], 0, 0
        query = self.db.collection("chatRoomAccess").where(filter=FieldFilter("customerUid", "==", pair["customerUid"]))
        query = query.where(filter=FieldFilter("shopId", "==", pair["shopId"]))
        query = query.order_by("__name__").limit(100)
        if pair.get("cursor"):
            query = query.start_after({"__name__": self.ref("chatRoomAccess/" + pair["cursor"])})
        snapshots = list(query.stream())
        for snapshot in snapshots:
            def action(tx):
                room = self.read(tx, "chatRoomAccess/" + snapshot.id)
                if not room or room.get("retentionDeletingAt") or room.get("retentionDeletedAt"):
                    return False
                if room.get("customerUid") != pair["customerUid"] or room.get("shopId") != pair["shopId"]:
                    return False
                value, _ = self.room_policy(tx, room)
                if any(room.get(field) != state for field, state in value.items()):
                    tx.update(snapshot.reference, value)
                    return True
                return False
            try:
                updated += bool(self.run(action))
            except ChatError:
                failed += 1
        if not failed:
            def finish(tx):
                current = self.read(tx, "chatBlockPairs/" + key)
                if (current and not current.get("deleting") and current["revision"] == revision
                        and current.get("cursor") == pair.get("cursor")):
                    if len(snapshots) == 100:
                        tx.update(reference, {"cursor": snapshots[-1].id})
                    else:
                        tx.update(reference, {"pending": False, "appliedRevision": revision, "cursor": None})
            self.run(finish)
            self._delete_documents(reference.collection("changes").where(filter=FieldFilter("revision", "<=", revision)))
        return {"updated": updated, "failed": failed}

    def retry_blocks(self):
        result = {"updated": 0, "failed": 0}
        for pair in self.db.collection("chatBlockPairs").where(filter=FieldFilter("pending", "==", True)).limit(100).stream():
            try:
                values = self.reconcile_pair(pair.id)
            except Exception:
                values = {"updated": 0, "failed": 1}
            for key in result:
                result[key] += values[key]
        return result

    def migrate_room_policy(self, room_id, *, apply=False):
        def action(tx):
            room = self.read(tx, "chatRoomAccess/" + room_id)
            if not room or room.get("retentionDeletingAt") or room.get("retentionDeletedAt"):
                return "skipped"
            customer, shop, pair, link = self.policy_inputs(tx, room)
            base_open(room)
            unknown = (room.get("otherBlocked", room["blocked"] if "accessRevision" not in room else False)
                       and not pair.get("otherBlocked"))
            if unknown:
                pair = {**pair, "customerUid": room["customerUid"], "shopId": room["shopId"],
                        "otherBlocked": True, "pending": True, "cursor": None,
                        "revision": pair.get("revision", 0) + 1, "blockEpoch": pair.get("blockEpoch", 0) + 1}
            value = project(room, customer, shop, pair, link=link)
            changed = unknown or any(room.get(key) != state for key, state in value.items())
            if apply and changed:
                if unknown:
                    path = paths(room["customerUid"], room["shopId"])[2]
                    tx.set(self.ref(path), pair)
                    tx.create(self.ref(path + "/changes/" + str(pair["revision"])),
                              {"revision": pair["revision"], "createdAt": datetime.now(timezone.utc)})
                tx.update(self.ref("chatRoomAccess/" + room_id), value)
            return "unknownBlock" if unknown else "changed" if changed else "unchanged"
        return self.run(action)

    def message_delivery_allowed(self, event):
        def action(tx):
            room = self.read(tx, "chatRoomAccess/" + event["roomId"])
            if not room or room.get("retentionDeletingAt") or room.get("retentionDeletedAt"):
                return False
            if room.get("customerUid") != event.get("customerUid") or room.get("shopId") != event.get("shopId"):
                return False
            shop = self.read(tx, "chatShops/" + room["shopId"])
            if not shop or shop.get("active") is not True:
                return False
            try:
                value, pair = self.room_policy(tx, room)
            except ChatError:
                return False
            return (value["status"] == "open" and event.get("blockEpoch", 0) == pair.get("blockEpoch", 0))
        return self.run(action)

    def erase_pair(self, customer, shop):
        locations = paths(customer, shop)
        pair = self.ref(locations[2])
        if pair.get().to_dict() is not None:
            pair.set({"deleting": True, "pending": False}, merge=True)
        self._delete_documents(pair.collection("changes"))
        for path in locations:
            self.ref(path).delete()

    def erase_customer_blocks(self, uid):
        shops = {item.id for item in self.ref("customerChatBlocks/" + uid).collection("shops").stream()}
        shops.update(item.to_dict()["shopId"] for item in self.db.collection("chatBlockPairs")
                     .where(filter=FieldFilter("customerUid", "==", uid)).stream())
        for shop in shops:
            self.erase_pair(uid, shop)

    def cleanup_unused_pair(self, customer, shop):
        locations = paths(customer, shop)
        if not self.ref(locations[2]).get().to_dict():
            return
        def action(tx):
            sources = [self.read(tx, path) or {} for path in locations]
            if sources[0].get("blocked") or sources[1].get("blocked") or sources[2].get("otherBlocked"):
                return
            query = self.db.collection("chatRoomAccess").where(filter=FieldFilter("customerUid", "==", customer))
            query = query.where(filter=FieldFilter("shopId", "==", shop))
            if list(query.limit(1).get(transaction=tx)):
                return
            children = list(self.ref(locations[2]).collection("changes").limit(450).get(transaction=tx))
            if len(children) == 450:
                return
            for child in children:
                tx.delete(child.reference)
            for path in locations:
                tx.delete(self.ref(path))
        self.run(action)

    def erase_shop_blocks(self, shop):
        self.ref("chatShops/" + shop).set({"active": False}, merge=True)
        customers = {item.id for item in self.ref("shopChatBlocks/" + shop).collection("customers").stream()}
        customers.update(item.to_dict()["customerUid"] for item in self.db.collection("chatBlockPairs")
                         .where(filter=FieldFilter("shopId", "==", shop)).stream())
        for customer in customers:
            self.erase_pair(customer, shop)
