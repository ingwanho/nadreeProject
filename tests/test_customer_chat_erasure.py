"""An erasure snapshot survives parent deletion and supports retrying children."""
import pytest

from chat.functions.chat_core import digest
from test_chat_retention import PurgeStore


def test_customer_erasure_removes_messages_previews_and_uid_links_after_retry(monkeypatch):
    store = PurgeStore()
    store.ref('chatRoomAccess/private-room').set({'customerUid': 'customer', 'shopId': 'shop', 'bookingId': 'booking'})
    store.ref('chatRoomAccess/private-room/messages/message').set({'text': 'synthetic private text'})
    store.ref('chatRoomAccess/private-room/reads/customer').set({'lastSequence': 1})
    store.ref('chatPushEvents/event').set({'roomId': 'private-room', 'text': 'synthetic preview'})
    store.ref('chatRoomAccess/other-room').set({'customerUid': 'other', 'shopId': 'shop'})
    store.ref('bookingChatAccess/' + digest('booking')).set({'bookingId': 'booking', 'shopId': 'shop', 'customerUid': 'customer', 'roomId': 'private-room'})
    rooms = store.customer_rooms('customer')
    assert len(rooms) == 1
    real_delete = store._delete_documents
    monkeypatch.setattr(store, '_delete_documents', lambda query: (_ for _ in ()).throw(RuntimeError('synthetic failure')))
    with pytest.raises(RuntimeError):
        store.purge_customer('customer', rooms)
    assert 'chatRoomAccess/private-room' not in store.data
    monkeypatch.setattr(store, '_delete_documents', real_delete)
    store.purge_customer('customer', rooms)
    assert not any(key.startswith('chatRoomAccess/private-room/') for key in store.data)
    assert 'chatPushEvents/event' not in store.data and 'chatRoomAccess/other-room' in store.data
    link = store.data['bookingChatAccess/' + digest('booking')]
    assert 'customerUid' not in link and link['blocked'] and link['roomId'] is None
