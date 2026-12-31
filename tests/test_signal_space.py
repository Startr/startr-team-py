"""Tests for the Signal-to-Space bridge. All offline: signal-cli and AI-UI are fakes."""

import json
import logging
import os
from datetime import datetime

import pytest

from startr_team.bridges import signal_space as ss
from startr_team.bridges.desk import Stopped
from startr_team.bridges.signal_space import (
    AGENT_USER_ID, Bridge, Gate, Inbound, Signal, Space, from_env, parse_event, read_events, split,
)

OPERATOR = "+15550001111"
OPERATOR_ACI = "aci-operator"
STRANGER = "+15550002222"
SECRET = "where do we stand with the Lakeshore listing"


def envelope(**over):
    env = {"source": OPERATOR, "sourceNumber": OPERATOR, "sourceUuid": OPERATOR_ACI,
           "timestamp": 1, "dataMessage": {"message": SECRET}}
    env.update(over)
    return {"jsonrpc": "2.0", "method": "receive", "params": {"envelope": env, "account": "+15559990000"}}


# --- parse_event --------------------------------------------------------------

def test_parse_event_takes_a_direct_text():
    msg = parse_event(envelope())
    assert msg == Inbound(OPERATOR, OPERATOR_ACI, SECRET, 1)


def test_parse_event_takes_the_bare_shape_too():
    msg = parse_event(envelope()["params"])
    assert msg and msg.text == SECRET


@pytest.mark.parametrize("over", [
    {"dataMessage": None, "syncMessage": {"sentMessage": {"message": "the phone itself sent this"}}},
    {"dataMessage": None, "receiptMessage": {"isDelivery": True}},
    {"dataMessage": None, "typingMessage": {"action": "STARTED"}},
    {"dataMessage": {"message": "  "}},
    {"dataMessage": {"reaction": {"emoji": "👍"}}},
    {"dataMessage": {"message": "hi all", "groupInfo": {"groupId": "g"}}},
])
def test_parse_event_ignores_everything_else(over):
    assert parse_event(envelope(**over)) is None


def test_parse_event_keeps_a_hidden_number_empty():
    msg = parse_event(envelope(source="aci-x", sourceNumber=None, sourceUuid="aci-x"))
    assert msg.number == "" and msg.aci == "aci-x"


# --- Gate -----------------------------------------------------------------------

def test_gate_refuses_a_placeholder(tmp_path):
    with pytest.raises(ValueError):
        Gate("ADD-NUMBER", tmp_path)


def test_gate_pins_the_operator_on_first_contact(tmp_path):
    gate = Gate(OPERATOR, tmp_path)
    assert gate.admit(Inbound(OPERATOR, OPERATOR_ACI, "x", 1))
    saved = json.loads((tmp_path / "operator.json").read_text())
    assert saved == {"number": OPERATOR, "aci": OPERATOR_ACI}
    assert oct(os.stat(tmp_path / "operator.json").st_mode & 0o777) == "0o600"
    # A later message from the pinned account passes even with the number hidden.
    assert Gate(OPERATOR, tmp_path).admit(Inbound("", OPERATOR_ACI, "x", 2))


def test_gate_refuses_another_account_on_the_operators_number(tmp_path):
    gate = Gate(OPERATOR, tmp_path)
    gate.admit(Inbound(OPERATOR, OPERATOR_ACI, "x", 1))
    assert not gate.admit(Inbound(OPERATOR, "aci-someone-who-got-the-number", "x", 2))


def test_gate_refuses_strangers_and_never_pins_them(tmp_path):
    gate = Gate(OPERATOR, tmp_path)
    assert not gate.admit(Inbound(STRANGER, "aci-stranger", "x", 1))
    assert not gate.admit(Inbound(OPERATOR, "", "x", 1))  # no account id: cannot pin
    assert not (tmp_path / "operator.json").exists()


def test_gate_drops_a_pin_made_for_another_operator(tmp_path):
    (tmp_path / "operator.json").write_text(json.dumps({"number": STRANGER, "aci": "aci-old"}))
    gate = Gate(OPERATOR, tmp_path)
    assert not gate.admit(Inbound("", "aci-old", "x", 1))
    assert gate.admit(Inbound(OPERATOR, OPERATOR_ACI, "x", 2))


# --- split ---------------------------------------------------------------------------

def test_split_keeps_a_short_answer_whole():
    assert split("  short answer  ") == ["short answer"]


def test_split_cuts_at_a_paragraph_and_stays_under_the_limit():
    text = ("a" * 60 + "\n\n") * 5
    parts = split(text, limit=150)
    assert all(len(p) <= 150 for p in parts) and len(parts) == 3
    assert "".join(parts).replace("\n", "") == "a" * 300


def test_split_hard_cuts_a_wall_of_text():
    parts = split("x" * 250, limit=100)
    assert [len(p) for p in parts] == [100, 100, 50]


# --- read_events -----------------------------------------------------------------------

def test_read_events_joins_data_lines_and_skips_junk():
    lines = [b"event: receive\n", b'data: {"a":\n', b"data: 1}\n", b"\n",
             b"data: not json\n", b"\n", b'data: {"b": 2}\n', b"\n"]
    assert list(read_events(lines)) == [{"a": 1}, {"b": 2}]


# --- Space ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(this, body):
        this.body = json.dumps(body).encode()

    def read(this):
        return this.body

    def __enter__(this):
        return this

    def __exit__(this, *exc):
        return False


def test_space_posts_a_mention_and_returns_the_first_agent_answer_after_it():
    seen = []

    def opener(request, timeout=None):
        seen.append((request.get_method(), request.full_url, request.data))
        if request.get_method() == "POST":
            return FakeResponse({"id": "m1", "created_at": 100})
        return FakeResponse([
            {"user_id": AGENT_USER_ID, "created_at": 300, "content": "second"},
            {"user_id": "u-lia", "created_at": 100, "content": "@crm q"},
            {"user_id": AGENT_USER_ID, "created_at": 50, "content": "an older answer"},
            {"user_id": AGENT_USER_ID, "created_at": 200, "content": "the answer"},
        ])

    space = Space("http://ui", "key", "sp1", "crm", opener=opener)
    posted = space.post("where do we stand")
    assert json.loads(seen[0][2]) == {"content": "@crm where do we stand"}
    assert space.reply_to(posted, timeout=5, sleep=lambda s: None) == "the answer"
    assert space.answer("where do we stand", timeout=5) == "the answer"


def test_space_says_who_calls():
    # A public AI-UI behind Cloudflare turns Python's own name away with a 403.
    names = []
    space = Space("https://ui", "key", "sp1", "crm", opener=lambda r, timeout=None: names.append(r.get_header("User-agent")) or FakeResponse({}))
    space.post("hello")
    assert names == [ss.USER_AGENT] and "Python" not in names[0]


def test_space_reply_times_out():
    clock = iter(range(0, 1000, 10))
    space = Space("http://ui", "key", "sp1", "crm", opener=lambda r, timeout=None: FakeResponse([]))
    assert space.reply_to({"created_at": 1}, timeout=30, clock=lambda: next(clock), sleep=lambda s: None) is None


# --- Bridge --------------------------------------------------------------------------

class FakeSignal:
    def __init__(this, trusted=True):
        this.sent, this.typing_calls, this._trusted, this.account = [], [], trusted, "+15559990000"

    def trusted(this, number):
        return this._trusted

    def typing(this, number, stop=False):
        this.typing_calls.append(stop)

    def send(this, number, text):
        this.sent.append((number, text))


class FakeSpace:
    agent = "crm"

    def __init__(this, answer="All quiet.", fail=False):
        this.asked, this.words, this.fail, this.warmed = [], answer, fail, 0

    def warm(this):
        this.warmed += 1

    def answer(this, text, timeout):
        if this.fail:
            raise ConnectionError("down")
        this.asked.append(text)
        return this.words


def test_bridge_answers_the_operator_and_logs_no_text(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="lia.bridge")
    signal, space = FakeSignal(), FakeSpace(answer="Three leads went quiet.")
    Bridge(signal, space, Gate(OPERATOR, tmp_path)).handle(Inbound(OPERATOR, OPERATOR_ACI, SECRET, 0))
    assert space.asked == [SECRET]
    assert signal.sent == [(OPERATOR, "Three leads went quiet.")]
    assert signal.typing_calls == [False, True]
    assert SECRET not in caplog.text and "Three leads" not in caplog.text
    assert OPERATOR not in caplog.text


def test_bridge_drops_a_stranger_without_a_word(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="lia.bridge")
    signal, space = FakeSignal(), FakeSpace()
    bridge = Bridge(signal, space, Gate(OPERATOR, tmp_path))
    bridge.handle(Inbound(STRANGER, "aci-stranger", SECRET, 0))
    assert space.asked == [] and signal.sent == [] and bridge.dropped == 1
    assert SECRET not in caplog.text and STRANGER not in caplog.text


def test_bridge_waits_when_the_safety_number_changed(tmp_path):
    signal, space = FakeSignal(trusted=False), FakeSpace()
    Bridge(signal, space, Gate(OPERATOR, tmp_path)).handle(Inbound(OPERATOR, OPERATOR_ACI, SECRET, 0))
    assert space.asked == [] and signal.sent == []


def test_bridge_says_so_when_no_answer_comes(tmp_path):
    for space in (FakeSpace(answer=None), FakeSpace(fail=True)):
        signal = FakeSignal()
        Bridge(signal, space, Gate(OPERATOR, tmp_path), timeout=60).handle(
            Inbound(OPERATOR, OPERATOR_ACI, SECRET, 0))
        assert signal.sent == [(OPERATOR, "Something went wrong on the way, so there is no answer. Try again in a moment." if space.fail
                                else "No answer within 60 s. Try again in a moment.")]
        assert space.warmed == 1  # the next question finds the agent's model loaded


def test_bridge_passes_on_why_the_desk_stopped(tmp_path):
    signal, space = FakeSignal(), FakeSpace()

    def stop(text, timeout):
        raise Stopped("I'm stopped: AI-UI refuses my key.")

    space.answer = stop
    Bridge(signal, space, Gate(OPERATOR, tmp_path)).handle(Inbound(OPERATOR, OPERATOR_ACI, SECRET, 0))
    assert signal.sent == [(OPERATOR, "I'm stopped: AI-UI refuses my key.")] and signal.typing_calls == [False, True]


@pytest.mark.parametrize("waited, late", [(20, False), (ss.LATE - 1, False), (ss.LATE + 1, True), (86_400, True)])
def test_bridge_says_that_an_answer_is_late(tmp_path, waited, late):
    signal, sent = FakeSignal(), datetime(2026, 1, 5, 9, 30).timestamp()
    bridge = Bridge(signal, FakeSpace(), Gate(OPERATOR, tmp_path))
    bridge.now = lambda: sent + waited
    bridge.handle(Inbound(OPERATOR, OPERATOR_ACI, SECRET, int(sent * 1000)))
    assert len(signal.sent) == 1
    assert signal.sent == [(OPERATOR, ("(You asked this on 5 January at 09:30. This answer is late.)\n\n" if late else "") + "All quiet.")]


def test_bridge_says_so_before_it_waits_for_the_models(tmp_path):
    signal, space = FakeSignal(), FakeSpace(answer=None)
    space.warm = lambda: signal.sent.append("warmed")
    Bridge(signal, space, Gate(OPERATOR, tmp_path)).handle(Inbound(OPERATOR, OPERATOR_ACI, SECRET, 0))
    assert len(signal.sent) == 2 and signal.sent[-1] == "warmed"


def test_bridge_splits_a_long_answer(tmp_path):
    signal = FakeSignal()
    Bridge(signal, FakeSpace(answer="word " * 1000), Gate(OPERATOR, tmp_path)).handle(
        Inbound(OPERATOR, OPERATOR_ACI, SECRET, 0))
    assert len(signal.sent) > 1 and all(len(t) <= ss.SIGNAL_LIMIT for _, t in signal.sent)


# --- Signal RPC ----------------------------------------------------------------------

def test_signal_call_names_the_account_and_hides_error_text():
    seen = []

    def opener(request, timeout=None):
        seen.append(json.loads(request.data))
        return FakeResponse({"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": f"bad {STRANGER}"}})

    signal = Signal("http://127.0.0.1:7583", "+15559990000", opener=opener)
    with pytest.raises(RuntimeError) as err:
        signal.send(STRANGER, "hello")
    assert seen[0]["params"] == {"account": "+15559990000", "recipient": [STRANGER], "message": "hello"}
    assert STRANGER not in str(err.value)


def test_signal_trusted_reads_identities():
    rows = [{"trustLevel": "TRUSTED_UNVERIFIED"}, {"trustLevel": "UNTRUSTED"}]
    signal = Signal("http://x", "+15559990000",
                    opener=lambda r, timeout=None: FakeResponse({"jsonrpc": "2.0", "id": 1, "result": rows}))
    assert signal.trusted(OPERATOR) is False


# --- from_env ------------------------------------------------------------------------

def test_from_env_refuses_unresolved_references_and_placeholders(tmp_path):
    base = {"SIGNAL_ACCOUNT": "+15559990000", "LIA_OPERATOR": OPERATOR, "AI_UI_API_KEY": "k",
            "LIA_SPACE_ID": "sp", "LIA_STATE_DIR": str(tmp_path)}
    with pytest.raises(SystemExit, match="unresolved"):
        from_env({**base, "AI_UI_API_KEY": "bw:your-ai-ui-key"})
    with pytest.raises(SystemExit, match="E.164"):
        from_env({**base, "LIA_OPERATOR": "ADD-NUMBER"})
    bridge, signal = from_env(base)
    assert bridge.agent.agent == "crm" and signal.account == "+15559990000"


def test_from_env_takes_the_desk_or_a_space_and_never_both(tmp_path):
    base = {"SIGNAL_ACCOUNT": "+15559990000", "LIA_OPERATOR": OPERATOR, "AI_UI_API_KEY": "k", "LIA_STATE_DIR": str(tmp_path),
            "LIA_MODEL": "lia", "LIA_BASE_MODEL": "a-company.a-model", "TRELLIS_URL": "https://trellis.invalid/api/v1", "TRELLIS_API_KEY": "t"}
    bridge, _ = from_env(base)
    assert (bridge.agent.model, bridge.agent.base, bridge.agent.trellis.key) == ("lia", "a-company.a-model", "t")
    with pytest.raises(SystemExit, match="LIA_BASE_MODEL"):  # without it, any model could read the record
        from_env({**base, "LIA_BASE_MODEL": ""})
    with pytest.raises(SystemExit, match="not both"):
        from_env({**base, "LIA_SPACE_ID": "sp"})
    with pytest.raises(SystemExit, match="TRELLIS_API_KEY"):
        from_env({**base, "TRELLIS_API_KEY": "bw:your-trellis-key"})


# --- check ---------------------------------------------------------------------------

class CheckSignal:
    url, account = "http://127.0.0.1:7583", "+15559990000"

    def __init__(this, up=True, trusted=True):
        this.up, this._trusted = up, trusted

    def call(this, method, params=None, timeout=30):
        if not this.up:
            raise ConnectionError("refused")
        return [{"id": 1}, {"id": 2}]

    def trusted(this, number):
        return this._trusted


class CheckSpace(Space):
    def __init__(this, agents=({"name": "crm", "model_id": "lia-crm"},), models=("lia-crm",)):
        super().__init__("http://127.0.0.1:8080", "key", "sp1", "crm")
        this.agents, this.models = list(agents), list(models)

    def _call(this, method, path, body=None, timeout=30):
        if path == "/api/models":
            return {"data": [{"id": m} for m in this.models]}
        return {"name": "Lia", "data": {"agents": this.agents}}


def run_check(tmp_path, signal, space):
    lines = []
    code = ss.check(Bridge(signal, space, Gate(OPERATOR, tmp_path)), signal, out=lines.append)
    return code, lines


def test_check_passes_when_every_link_answers(tmp_path):
    code, lines = run_check(tmp_path, CheckSignal(), CheckSpace())
    assert code == 0 and all(line.startswith("ok") for line in lines)
    assert any("not pinned yet" in line for line in lines)  # a fact, not a failure


@pytest.mark.parametrize("signal,space,what", [
    (CheckSignal(up=False), CheckSpace(), "signal"),
    (CheckSignal(trusted=False), CheckSpace(), "identity"),
    (CheckSignal(), CheckSpace(agents=()), "space"),
    (CheckSignal(), CheckSpace(models=()), "model"),
])
def test_check_names_the_link_that_fails(tmp_path, signal, space, what):
    code, lines = run_check(tmp_path, signal, space)
    assert code == 1
    assert [line.split()[1] for line in lines if line.startswith("FAIL")] == [what]
    assert OPERATOR not in "\n".join(lines)


def test_help_prints_the_settings(capsys):
    with pytest.raises(SystemExit) as done:
        ss.main(["--help"])
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert "--check" in out and "LIA_OPERATOR" in out and "SIGNAL_RPC_URL" in out
