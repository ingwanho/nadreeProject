"""Callable input/error boundaries with the installed Firebase SDK, no live auth."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

from google.api_core.exceptions import Aborted
import pytest


@pytest.fixture(scope="module")
def functions():
    import firebase_admin
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GCLOUD_PROJECT", "demo-nadree-chat")
        patch.syspath_prepend(str(Path("chat/functions").resolve()))
        patch.setattr(firebase_admin, "initialize_app", lambda: None)
        spec = importlib.util.spec_from_file_location("chat_block_callable_test", "chat/functions/main.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module


def test_callable_rejects_missing_auth_and_injected_identity_fields(functions):
    f = functions
    with pytest.raises(f.https_fn.HttpsError) as error:
        f.invoke(SimpleNamespace(auth=None, data={}), lambda *a: None, ["roomId", "blocked"])
    assert error.value.code == f.https_fn.FunctionsErrorCode.UNAUTHENTICATED
    auth = SimpleNamespace(uid="customer", token={"chatSessionId": "sid"})
    for data in [None, [], {"roomId": "room", "blocked": True, "customerUid": "other"},
                 {"roomId": "room", "blocked": False, "shopId": "other"}]:
        with pytest.raises(f.https_fn.HttpsError) as error:
            f.invoke(SimpleNamespace(auth=auth, data=data), lambda *a: None, ["roomId", "blocked"])
        assert error.value.code == f.https_fn.FunctionsErrorCode.INVALID_ARGUMENT


@pytest.mark.parametrize("transient", [False, True])
def test_callable_preserves_policy_errors_and_maps_transaction_contention(functions, monkeypatch, transient):
    f = functions
    monkeypatch.setattr(f.firestore, "client", lambda: object())
    monkeypatch.setattr(f, "ChatStore", lambda db: object())
    auth = SimpleNamespace(uid="customer", token={"chatSessionId": "sid"})
    def operation(*args):
        if transient:
            raise Aborted("synthetic contention")
        raise f.ChatError("failed-precondition", "CHAT_DATA_INVALID")
    with pytest.raises(f.https_fn.HttpsError) as error:
        f.invoke(SimpleNamespace(auth=auth, data={"blocked": False}), operation, ["roomId", "blocked"])
    expected = f.https_fn.FunctionsErrorCode.UNAVAILABLE if transient else f.https_fn.FunctionsErrorCode.FAILED_PRECONDITION
    assert error.value.code == expected
