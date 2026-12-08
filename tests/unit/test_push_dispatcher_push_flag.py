"""PushDispatcher(push=False): the bell entry is written, no push is sent (S3-BE-2, rows 2..N)."""

from __future__ import annotations

from uuid import uuid4

from app.application.push.dispatcher import PushDispatcher


class _Devices:
    def __init__(self, tokens):
        self._tokens = tokens

    def tokens_for_users(self, users):
        return {u: self._tokens.get(u, []) for u in users}


class _Sender:
    def __init__(self):
        self.sent = []

    def send(self, messages, on_invalid_token=None):
        self.sent.extend(messages)


class _Events:
    def __init__(self):
        self.recorded = []

    def record(self, targets, **kwargs):
        self.recorded.append((set(targets), kwargs))


def _dispatcher():
    user = uuid4()
    sender, events = _Sender(), _Events()
    d = PushDispatcher(devices=_Devices({user: ["tok-1"]}), sender=sender, locale="vi", run_async=False, events=events)
    return d, user, sender, events


def test_push_false_records_the_bell_entry_and_sends_nothing():
    d, user, sender, events = _dispatcher()
    d.dispatch(
        category="expenses", recipients=[user], title="t", body="b", data={"kind": "invoice_created"}, push=False
    )
    assert len(events.recorded) == 1
    assert sender.sent == []


def test_push_defaults_to_true():
    d, user, sender, events = _dispatcher()
    d.dispatch(category="expenses", recipients=[user], title="t", body="b", data={"kind": "invoice_created"})
    assert len(events.recorded) == 1
    assert [m.token for m in sender.sent] == ["tok-1"]
