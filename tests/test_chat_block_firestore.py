"""Real Firestore conflicts and queries on the explicit demo emulator only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from uuid import uuid4

import pytest

from chat.functions.chat_core import ChatError, utcnow
from chat.functions.chat_policy import pair_key, paths
from test_chat_firestore import chat

pytestmark = pytest.mark.skipif(
    not os.environ.get("FIRESTORE_EMULATOR_HOST") or os.environ.get("GCLOUD_PROJECT") != "demo-nadree-chat",
    reason="requires explicit demo-nadree-chat Firestore emulator")


def test_duplicate_and_cross_owner_transactions(chat):
    s, uid, shop = chat
    admin = str(uuid4())
    s.ref("chatUsers/"+admin).set(dict(active=True, kind="admin", sessionId="sid", expiresAt=utcnow()+timedelta(hours=1)))
    s.ref(f"chatShops/{shop}/members/{admin}").set({"active":True,"canReply":True})
    room = s.ensure_inquiry(uid,"sid",shop)["roomId"]
    def operation(side):
        return s.set_block(uid if side=="customer" else admin,"sid",room,True,side=side)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(operation,["customer","shop","customer"]))
    row = s.ref("chatRoomAccess/"+room).get().to_dict()
    assert row["customerBlocked"] and row["shopBlocked"] and row["accessRevision"] == 3
    state = s.ref(paths(uid,shop)[2]).get().to_dict()
    assert state["revision"] == state["blockEpoch"] == 2
    assert s.set_block(uid,"sid",room,False,side="customer")["blocked"]


def test_committed_block_stops_new_sends_and_old_pushes_after_unblock(chat):
    s,uid,shop=chat
    room=s.ensure_inquiry(uid,"sid",shop)["roomId"]
    message=str(uuid4())
    s.send(uid,"sid",room,message,"queued")
    from chat.functions.chat_core import digest
    event=s.ref("chatPushEvents/"+digest(room+":"+message)).get().to_dict()
    s.set_block(uid,"sid",room,True,side="customer")
    with ThreadPoolExecutor(max_workers=3) as pool:
        def rejected(_):
            with pytest.raises(ChatError,match="CHAT_READ_ONLY"):
                s.send(uid,"sid",room,str(uuid4()),"must not save")
        list(pool.map(rejected,range(3)))
    assert s.ref("chatRoomAccess/"+room).get().to_dict()["lastSequence"] == 1
    assert not s.message_delivery_allowed(event)
    s.set_block(uid,"sid",room,False,side="customer")
    assert not s.message_delivery_allowed(event)


def test_actual_query_cursor_and_retry_are_safe(chat):
    s,uid,shop=chat
    batch=s.db.batch()
    ids=[str(uuid4()) for _ in range(105)]
    for ident in ids:
        batch.set(s.ref("chatRoomAccess/"+ident),s.room(uid,shop))
    batch.commit()
    s.set_block(uid,"sid",ids[0],True,side="customer")
    key=pair_key(uid,shop)
    assert s.reconcile_pair(key)["failed"] == 0
    assert s.ref("chatBlockPairs/"+key).get().to_dict()["pending"]
    assert s.reconcile_pair(key)["failed"] == 0
    assert not s.ref("chatBlockPairs/"+key).get().to_dict()["pending"]
    assert all(s.ref("chatRoomAccess/"+ident).get().to_dict()["customerBlocked"] for ident in ids)


def test_inactive_policy_cleanup_is_atomic_with_query_reads(chat):
    s,uid,shop=chat
    room=s.ensure_inquiry(uid,"sid",shop)["roomId"]
    s.set_block(uid,"sid",room,True,side="customer")
    s.set_block(uid,"sid",room,False,side="customer")
    s.ref("chatRoomAccess/"+room).delete()
    s.cleanup_unused_pair(uid,shop)
    assert all(s.ref(path).get().to_dict() is None for path in paths(uid,shop))
    assert not list(s.ref(paths(uid,shop)[2]).collection("changes").stream())
