"""Customer/shop block ownership, stale work and privacy on disposable documents."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

import pytest

from chat.functions.chat_core import ChatError, digest, utcnow
from chat.functions.chat_policy import pair_key, paths
from test_chat_retention import PurgeStore


@pytest.fixture
def blocked_store():
    store = PurgeStore()
    for uid, kind in [("customer", "customer"), ("other", "customer"), ("primary", "admin"), ("staff", "admin")]:
        store.ref("chatUsers/" + uid).set(dict(active=True, kind=kind, sessionId="sid", expiresAt=utcnow()+timedelta(days=1)))
    for shop in ("shop", "other-shop"):
        store.ref("chatShops/" + shop).set({"active": True})
    for admin in ("primary", "staff"):
        store.ref("chatShops/shop/members/" + admin).set({"active": True, "canReply": admin == "primary"})
    return store


def block(store, room, value=True, side="customer", actor=None):
    return store.set_block(actor or ("customer" if side == "customer" else "primary"), "sid", room, value, side=side)


def test_cross_block_owners_and_same_state_are_idempotent(blocked_store):
    s = blocked_store
    room = s.sync_booking("booking", "customer", "shop", "APPROVED")["roomId"]
    customer = block(s, room)
    assert customer["customerBlocked"] and not customer["shopBlocked"]
    assert customer["blocked"] and customer["status"] == "read_only"
    assert block(s, room) == customer
    shop = block(s, room, side="shop")
    assert shop["accessRevision"] > customer["accessRevision"]
    assert shop["customerBlocked"] and shop["shopBlocked"]
    cleared = block(s, room, False)
    assert not cleared["customerBlocked"] and cleared["shopBlocked"] and cleared["blocked"]
    opened = block(s, room, False, "shop")
    assert not opened["blocked"] and opened["status"] == "open"
    assert block(s, room, False, "shop") == opened


@pytest.mark.parametrize("actor,side", [("staff", "shop"), ("other", "customer"), ("primary", "customer"), ("customer", "shop")])
def test_role_and_direct_membership_required(blocked_store, actor, side):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    with pytest.raises(ChatError) as error:
        block(s, room, actor=actor, side=side)
    assert error.value.code == "permission-denied"
    assert not any(path.startswith(("customerChatBlocks/", "shopChatBlocks/", "chatBlockPairs/")) for path in s.data)


@pytest.mark.parametrize("value", [None, "true", 1, 0, [], {}])
def test_boolean_is_strict(blocked_store, value):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    with pytest.raises(ChatError) as error:
        block(s, room, value)
    assert error.value.code == "invalid-argument"


@pytest.mark.parametrize("room", ["", "room", "../room", "a"*65, "inquiry_"+"a"*19])
def test_block_room_identifier_has_known_formats(blocked_store, room):
    with pytest.raises(ChatError) as error:
        block(blocked_store, room)
    assert error.value.code == "invalid-argument"


@pytest.mark.parametrize("legacy", ["a"*64, "inquiry_"+"A"*20, "inquiry_"+"a"*64])
def test_legacy_room_id_formats(blocked_store, legacy):
    s = blocked_store
    room = s.room("customer", "shop")
    s.ref("chatRoomAccess/"+legacy).set(room)
    assert block(s, legacy)["blocked"]


def test_source_blocks_other_existing_rooms_new_rooms_and_promotion_before_fanout(blocked_store):
    s = blocked_store
    inquiry = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    second = s.sync_booking("second", "customer", "shop", "APPROVED")["roomId"]
    third = s.sync_booking("third", "customer", "shop", "APPROVED")["roomId"]
    block(s, second)
    for room in (second, third):
        for sender in ("customer", "primary"):
            with pytest.raises(ChatError, match="CHAT_READ_ONLY"):
                s.send(sender, "sid", room, str(uuid4()), "must not persist")
    fresh = s.sync_booking("fresh", "customer", "shop", "REQUESTED")["roomId"]
    assert s.data["chatRoomAccess/"+fresh]["customerBlocked"]
    new_inquiry = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    assert s.data["chatRoomAccess/"+new_inquiry]["blocked"]
    assert s.ensure_inquiry("customer", "sid", "shop")["roomId"] == new_inquiry
    promoted = s.sync_booking("promoted", "customer", "shop", "REQUESTED")["roomId"]
    assert promoted == new_inquiry
    assert s.data["chatRoomAccess/"+promoted]["blocked"]
    s.sync_booking("fresh", "customer", "shop", "APPROVED")
    assert s.data["chatRoomAccess/"+fresh]["blocked"]
    other = s.ensure_inquiry("customer", "sid", "other-shop")["roomId"]
    assert s.send("customer", "sid", other, str(uuid4()), "unrelated shop")["sequence"] == 1


def test_block_preserves_old_reads_messages_and_expiry_and_duplicate_message_id(blocked_store):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    message = str(uuid4())
    s.send("customer", "sid", room, message, "existing")
    before = dict(s.data["chatRoomAccess/"+room])
    block(s, room)
    assert s.send("customer", "sid", room, message, "existing")["sequence"] == 1
    assert s.mark_read("staff", "sid", room, message) == {"position": 1}
    after = s.data["chatRoomAccess/"+room]
    for field in ("lastSequence", "lastMessageAt", "updatedAt", "expiresAt"):
        assert after[field] == before[field]
    assert s.data[f"chatRoomAccess/{room}/messages/{message}"]["text"] == "existing"
    assert s.ref(paths("customer", "shop")[2]).get().to_dict()["blockEpoch"] == 1


def test_unblock_cannot_reopen_returned_booking_or_unknown_legacy_block(blocked_store):
    s = blocked_store
    room = s.sync_booking("booking", "customer", "shop", "RETURNED")["roomId"]
    block(s, room)
    unblocked = block(s, room, False)
    assert not unblocked["blocked"] and unblocked["status"] == "read_only"
    s.sync_booking("booking", "customer", "shop", "APPROVED")
    assert s.data["chatRoomAccess/"+room]["status"] == "read_only"
    legacy = str(uuid4())
    original = s.room("customer", "shop")
    for field in ("customerBlocked", "shopBlocked", "accessRevision", "baseOpen", "otherBlocked"):
        original.pop(field)
    original["blocked"] = True
    s.ref("chatRoomAccess/"+legacy).set(original)
    value = block(s, legacy, False)
    assert not value["customerBlocked"] and value["blocked"] and value["status"] == "read_only"


@pytest.mark.parametrize("field", ["customerBlocked", "shopBlocked", "accessRevision", "baseOpen", "otherBlocked", "blocked"])
def test_partial_metadata_is_not_treated_as_unblocked(blocked_store, field):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    s.data["chatRoomAccess/"+room].pop(field)
    with pytest.raises(ChatError, match="CHAT_DATA_INVALID"):
        block(s, room, False)


@pytest.mark.parametrize("field,value", [("customerBlocked", True), ("shopBlocked", True),
                                        ("otherBlocked", True), ("blocked", True), ("baseOpen", False)])
def test_contradictory_metadata_is_not_silently_reopened(blocked_store, field, value):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    s.data["chatRoomAccess/"+room][field] = value
    with pytest.raises(ChatError, match="CHAT_DATA_INVALID"):
        block(s, room, False)


def test_queued_push_never_returns_after_unblock_and_new_message_can_push(blocked_store):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    old_id = str(uuid4())
    s.send("customer", "sid", room, old_id, "queued")
    old = s.data["chatPushEvents/"+digest(room+":"+old_id)]
    assert s.message_delivery_allowed(old)
    block(s, room)
    assert not s.message_delivery_allowed(old)
    block(s, room, False)
    assert not s.message_delivery_allowed(old)
    new_id = str(uuid4())
    s.send("customer", "sid", room, new_id, "new")
    assert s.message_delivery_allowed(s.data["chatPushEvents/"+digest(room+":"+new_id)])


def test_stale_worker_uses_latest_source_and_noops_after_completion(blocked_store):
    s = blocked_store
    first = s.sync_booking("first", "customer", "shop", "APPROVED")["roomId"]
    second = s.sync_booking("second", "customer", "shop", "APPROVED")["roomId"]
    block(s, first)
    block(s, first, False)
    latest = block(s, first)
    result = s.reconcile_pair(pair_key("customer", "shop"))
    assert result == {"updated": 1, "failed": 0}
    state = dict(s.data["chatRoomAccess/"+second])
    assert state["blocked"] and state["customerBlocked"]
    assert s.reconcile_pair(pair_key("customer", "shop")) == {"updated": 0, "failed": 0}
    assert s.data["chatRoomAccess/"+second] == state
    assert block(s, first) == latest


def test_customer_erasure_cleans_blocks_without_rooms_and_late_worker(blocked_store):
    s = blocked_store
    room = s.sync_booking("booking", "customer", "shop", "APPROVED")["roomId"]
    block(s, room)
    rooms = s.customer_rooms("customer")
    with pytest.raises(ChatError, match="CHAT_SESSION_REQUIRED"):
        block(s, room, False)
    s.purge_customer("customer", rooms)
    assert not any(path.startswith(("customerChatBlocks/", "shopChatBlocks/", "chatBlockPairs/")) for path in s.data)
    assert s.reconcile_pair(pair_key("customer", "shop")) == {"updated": 0, "failed": 0}


def test_shop_erasure_blocks_late_calls_and_does_not_remove_other_shop_blocks(blocked_store):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    other = s.ensure_inquiry("customer", "sid", "other-shop")["roomId"]
    block(s, room, side="shop")
    block(s, other)
    s.erase_shop_blocks("shop")
    assert not s.ref(paths("customer", "shop")[2]).get().to_dict()
    assert s.ref(paths("customer", "other-shop")[2]).get().to_dict()
    with pytest.raises(ChatError, match="CHAT_NOT_FOUND"):
        block(s, room)


def test_concurrent_owners_are_not_lost(blocked_store):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda side: block(s, room, side=side), ("customer", "shop")))
    state = s.data["chatRoomAccess/"+room]
    assert state["customerBlocked"] and state["shopBlocked"] and state["accessRevision"] == 3


def test_paged_fanout_resumes_and_a_new_change_restarts_the_cursor(blocked_store):
    s = blocked_store
    rooms = [s.sync_booking("booking-"+str(i), "customer", "shop", "APPROVED")["roomId"] for i in range(201)]
    block(s, rooms[0])
    key = pair_key("customer", "shop")
    s.reconcile_pair(key)
    assert s.data["chatBlockPairs/"+key]["pending"]
    assert s.data["chatBlockPairs/"+key]["cursor"]
    block(s, rooms[-1], False)
    assert s.data["chatBlockPairs/"+key]["cursor"] is None
    for _ in range(3):
        s.reconcile_pair(key)
    assert not s.data["chatBlockPairs/"+key]["pending"]
    assert all(not s.data["chatRoomAccess/"+room]["blocked"] for room in rooms)


def test_legacy_migration_is_read_only_until_apply_and_unknown_blocks_survive_new_rooms(blocked_store):
    from copy import deepcopy
    from app.chat_policy_migrate import run
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    for field in ("customerBlocked", "shopBlocked", "accessRevision", "baseOpen", "otherBlocked"):
        s.data["chatRoomAccess/"+room].pop(field)
    s.data["chatRoomAccess/"+room]["blocked"] = True
    before = deepcopy(s.data)
    assert run(s)["unknownBlock"] == 1
    assert s.data == before
    assert run(s, apply=True)["unknownBlock"] == 1
    assert block(s, room, False)["blocked"]
    fresh = s.sync_booking("new-booking", "customer", "shop", "APPROVED")["roomId"]
    assert s.data["chatRoomAccess/"+fresh]["blocked"]
    assert s.data["chatRoomAccess/"+fresh]["otherBlocked"]
    assert fresh == room  # A live inquiry is promoted without losing the restriction.
    assert run(s)["unchanged"] == 1


def test_retention_keeps_active_relationship_and_erases_inactive_orphan_policy(blocked_store):
    s = blocked_store
    room = s.sync_booking("booking", "customer", "shop", "APPROVED")["roomId"]
    block(s, room)
    s.sync_booking("booking", "customer", "shop", "RETURNED")
    s.purge_booking("booking", "customer", "shop")
    assert s.data[paths("customer", "shop")[0]]["blocked"]
    new = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    assert s.data["chatRoomAccess/"+new]["blocked"]
    block(s, new, False)
    s.ref("chatRoomAccess/"+new).delete()
    s.cleanup_unused_pair("customer", "shop")
    assert not any(path.startswith(("chatBlockPairs/", "customerChatBlocks/", "shopChatBlocks/")) for path in s.data)


def test_shop_owned_block_survives_representative_change(blocked_store):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    block(s, room, side="shop")
    s.ref("chatUsers/primary").set({"active": False}, merge=True)
    s.ref("chatUsers/new-primary").set(dict(active=True, kind="admin", sessionId="sid", expiresAt=utcnow()+timedelta(days=1)))
    s.ref("chatShops/shop/members/new-primary").set({"active": True, "canReply": True})
    assert s.data[paths("customer", "shop")[1]]["blocked"]
    result = block(s, room, False, side="shop", actor="new-primary")
    assert not result["shopBlocked"] and result["status"] == "open"


def test_shop_erasure_does_not_revive_queued_push_after_block_records_are_removed(blocked_store):
    s = blocked_store
    room = s.ensure_inquiry("customer", "sid", "shop")["roomId"]
    message = str(uuid4())
    s.send("customer", "sid", room, message, "queued before deletion")
    event = s.data["chatPushEvents/"+digest(room+":"+message)]
    assert s.message_delivery_allowed(event)
    block(s, room, side="shop")
    s.erase_shop_blocks("shop")
    assert not s.message_delivery_allowed(event)
