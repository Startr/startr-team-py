"""Tests for the Signal/WhatsApp/email channels, registry, and channel-aware
recipient resolution — ported from Lia Fáil (the framework's proving ground).

All offline: signal-cli is mocked at subprocess.run, wuzapi at requests.post.
"""

import subprocess
import types

import pytest
import requests

from startr_team.channels import get_channel, register_channel
from startr_team.channels.base import Channel, SendResult
from startr_team.channels.email_smtp import SmtpChannel
from startr_team.channels.signal_cli import SignalChannel
from startr_team.channels.whatsapp_wuzapi import WhatsAppChannel
from startr_team.roll import Participant, ParticipantStore, resolve_recipients


# --- Signal -----------------------------------------------------------------

def test_signal_validate_recipient():
    ch = SignalChannel(from_number="+15550000000")
    assert ch.validate_recipient("+15551234567")
    assert not ch.validate_recipient("nope")
    assert not ch.validate_recipient("")


def test_signal_send_success(monkeypatch):
    monkeypatch.delenv("SIGNAL_RPC_URL", raising=False)
    ch = SignalChannel(from_number="+15550000000")

    def fake_run(cmd, **kw):
        assert "--message-from-stdin" in cmd
        assert kw.get("input") == "hello"
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    r = ch.send("+15551234567", "subj", "hello")
    assert r.ok and r.detail == "sent"


def test_signal_send_failure(monkeypatch):
    monkeypatch.delenv("SIGNAL_RPC_URL", raising=False)
    ch = SignalChannel(from_number="+15550000000")
    monkeypatch.setattr(
        subprocess, "run",
        lambda cmd, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    r = ch.send("+15551234567", "s", "b")
    assert not r.ok and "boom" in r.detail


class _Daemon:
    """A stand-in for signal-cli daemon --http: records each JSON-RPC body, answers one reply."""

    def __init__(self, reply):
        self.bodies, self.reply = [], reply

    def __call__(self, request, timeout=None):
        import io, json
        self.bodies.append(json.loads(request.data))
        return io.BytesIO(json.dumps(self.reply).encode())  # a context manager with read()


def _no_cli(cmd, **kw):
    raise AssertionError("the CLI would wait forever on the daemon's lock")


@pytest.mark.parametrize("to,where", [
    ("+15551234567", {"recipient": ["+15551234567"]}),
    ("A" * 43 + "=", {"groupId": "A" * 43 + "="}),
])
def test_signal_send_goes_through_the_daemon_when_one_runs(monkeypatch, to, where):
    from startr_team.channels import signal_rpc
    daemon = _Daemon({"jsonrpc": "2.0", "id": 1, "result": {"timestamp": 1}})
    monkeypatch.setenv("SIGNAL_RPC_URL", "http://127.0.0.1:7583")
    monkeypatch.setattr(signal_rpc, "urlopen", daemon)
    monkeypatch.setattr(subprocess, "run", _no_cli)
    r = SignalChannel(from_number="+15550000000").send(to, "subj", "hello")
    assert r.ok and r.detail == "sent"
    assert daemon.bodies[0]["method"] == "send"
    assert daemon.bodies[0]["params"] == {"account": "+15550000000", **where, "message": "hello"}


def test_signal_daemon_failure_comes_back_without_the_number(monkeypatch):
    from startr_team.channels import signal_rpc
    daemon = _Daemon({"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "bad +15551234567"}})
    monkeypatch.setenv("SIGNAL_RPC_URL", "http://127.0.0.1:7583")
    monkeypatch.setattr(signal_rpc, "urlopen", daemon)
    monkeypatch.setattr(subprocess, "run", _no_cli)
    r = SignalChannel(from_number="+15550000000").send("+15551234567", "s", "b")
    assert not r.ok and "code -1" in r.detail and "+15551234567" not in r.detail


def test_signal_missing_binary(monkeypatch):
    ch = SignalChannel(from_number="+15550000000")

    def boom(cmd, **kw):
        raise FileNotFoundError()

    monkeypatch.setattr(subprocess, "run", boom)
    r = ch.send("+15551234567", "s", "b")
    assert not r.ok and "not found" in r.detail


def test_signal_not_configured(monkeypatch):
    monkeypatch.delenv("SIGNAL_FROM_NUMBER", raising=False)
    r = SignalChannel(from_number=None).send("+15551234567", "s", "b")
    assert not r.ok and "not configured" in r.detail


# --- WhatsApp ---------------------------------------------------------------

def test_whatsapp_send_success(monkeypatch):
    ch = WhatsAppChannel(url="https://wuzapi.example", token="t")

    def fake_post(url, **kw):
        assert url.endswith("/chat/send/text")
        assert kw["headers"]["token"] == "t"
        assert kw["json"] == {"Phone": "+15551234567", "Body": "hi"}
        return types.SimpleNamespace(ok=True, status_code=200, text="ok")

    monkeypatch.setattr(requests, "post", fake_post)
    assert ch.send("+15551234567", "s", "hi").ok


def test_whatsapp_send_failure(monkeypatch):
    ch = WhatsAppChannel(url="https://wuzapi.example", token="t")
    monkeypatch.setattr(
        requests, "post",
        lambda url, **kw: types.SimpleNamespace(ok=False, status_code=500, text="err"),
    )
    r = ch.send("+15551234567", "s", "hi")
    assert not r.ok and "500" in r.detail


def test_whatsapp_request_exception(monkeypatch):
    ch = WhatsAppChannel(url="https://wuzapi.example", token="t")

    def boom(url, **kw):
        raise requests.exceptions.RequestException("down")

    monkeypatch.setattr(requests, "post", boom)
    r = ch.send("+15551234567", "s", "hi")
    assert not r.ok and "request error" in r.detail


def test_whatsapp_not_configured():
    r = WhatsAppChannel(url="", token=None).send("+15551234567", "s", "hi")
    assert not r.ok and "not configured" in r.detail


# --- email never-raise --------------------------------------------------------

def test_smtp_invalid_recipient_never_raises():
    r = SmtpChannel(host=None).send("not-an-email", "s", "b")
    assert isinstance(r, SendResult) and not r.ok


def test_smtp_not_configured():
    r = SmtpChannel(host=None, from_addr=None, username=None).send("a@b.co", "s", "b")
    assert not r.ok and "not configured" in r.detail


# --- registry ---------------------------------------------------------------

def test_registry():
    assert isinstance(get_channel("signal"), SignalChannel)
    assert isinstance(get_channel("whatsapp"), WhatsAppChannel)
    assert isinstance(get_channel("email"), SmtpChannel)
    with pytest.raises(KeyError):
        get_channel("smoke-signals")


def test_register_channel_extends_registry():
    class CarrierPigeon(Channel):
        name = "pigeon"

        def validate_recipient(this, address):
            return bool(address)

        def send(this, to, subject, body, fmt="markdown", metadata=None):
            return SendResult(to=to, ok=True, detail="coo")

    register_channel("pigeon", CarrierPigeon)
    assert isinstance(get_channel("pigeon"), CarrierPigeon)


# --- channel-aware resolution -----------------------------------------------

def _store(tmp_path):
    s = ParticipantStore(path=tmp_path / "participants.csv")
    s.add(Participant.new("Izzy", email="izzy@x.com", signal="+15550001111", aliases=["iz"]))
    s.add(Participant.new("Alex", email="alex@x.com", signal="+15550002222", whatsapp="+15550002222"))
    return s


def test_resolve_signal_addresses(tmp_path):
    s = _store(tmp_path)
    assert resolve_recipients(["Izzy"], "signal", s) == ["+15550001111"]
    # a literal phone passes through unchanged
    assert resolve_recipients(["+15551112222"], "signal", s) == ["+15551112222"]


def test_resolve_missing_channel_errors(tmp_path):
    s = _store(tmp_path)
    with pytest.raises(ValueError) as exc:
        resolve_recipients(["Izzy"], "whatsapp", s)  # Izzy has no whatsapp number
    assert "no deliverable whatsapp" in str(exc.value)


def test_resolve_unknown_errors(tmp_path):
    s = _store(tmp_path)
    with pytest.raises(ValueError):
        resolve_recipients(["ghost"], "signal", s)


# --- roll round-trip ------------------------------------------------------------

def test_roll_links_roundtrip(tmp_path):
    s = _store(tmp_path)
    s.add_link("izzy", "https://sign.example/contract/1")
    s2 = ParticipantStore(path=tmp_path / "participants.csv")
    assert s2.get("izzy").links == ["https://sign.example/contract/1"]


def test_record_outcome_updates_standing(tmp_path):
    s = _store(tmp_path)
    s.record_outcome("alex", fulfilled=True, responded_in_hours=2.0)
    s.record_outcome("alex", fulfilled=False)
    p = s.get("alex")
    assert p.asked == 2 and p.fulfilled == 1 and p.standing == 50
    assert p.avg_response_hours == 2.0
