"""Signal to an agent and back, for one operator.

A text from the operator's Signal account goes to the agent, and the agent's
answer goes back over Signal. Everything else (other senders, group messages,
sync copies of what the phone itself sent, receipts, typing, reactions) is
dropped unread. No message text is logged: the log keeps counts.

Who answers is one of two, by the settings:

- the desk (``startr_team.bridges.desk``), when ``LIA_MODEL`` is set: one model
  through AI-UI, and one Trellis that it may only read. No talk is kept.
- a Space in AI-UI, when ``LIA_SPACE_ID`` is set: the text is posted there as
  ``@<agent> <text>``, and the Space keeps the conversation.

The operator is matched by number once, then pinned to that Signal account id
(ACI) in ``LIA_STATE_DIR/operator.json``, so a recycled number cannot take
over. If the operator's safety number changes, commands wait until the new
identity is trusted on this machine (``signal-cli trust``).

Transport: ``signal-cli daemon --http`` (JSON-RPC at /api/v1/rpc, received
messages as server-sent events at /api/v1/events). AI-UI: as the bridge's own
user, with that user's key.

Config (environment; secrets as bw: references through ``sage-secret run``):
  SIGNAL_RPC_URL     default http://127.0.0.1:7583
  SIGNAL_ACCOUNT     the agent's own number (bw:your-agent-number)
  LIA_OPERATOR       the one number obeyed, +E.164 (bw:your-operator-number)
  AI_UI_URL          default http://127.0.0.1:8080
  AI_UI_API_KEY      the bridge user's key (such as bw:your-ai-ui-key)
  LIA_MODEL          the desk's model: an agent in AI-UI that this user may use
  LIA_BASE_MODEL     the one model that agent may stand on; on another, the desk refuses
  TRELLIS_URL        the desk's Trellis, such as https://trellis.example.com/api/v1
  TRELLIS_API_KEY    the desk's own key there, for reading only
  LIA_SPACE_ID       or, in place of those four: the Space's id
  LIA_AGENT          and the agent's name in that Space (default crm)
  LIA_STATE_DIR      default ~/.sage-is/lia
  LIA_REPLY_TIMEOUT  seconds to wait for the agent (default 90)

Run: ``python -m startr_team.bridges.signal_space`` (``--check`` tests every link
and sends nothing). The guide: docs/signal-bridge.md.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import queue
import threading
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, Optional

from startr_team.bridges.desk import USER_AGENT, Desk, Stopped, Trellis
from startr_team.channels.base import PHONE_RE
from startr_team.channels.signal_rpc import SignalRPC

log = logging.getLogger("lia.bridge")

AGENT_USER_ID = "__agent__"  # AI-UI posts every agent's messages in a Space as this user
SIGNAL_LIMIT = 1800  # characters per Signal message; longer answers are split
LATE = 5 * 60  # seconds a text may wait before its answer says that it is late


@dataclass
class Inbound:
    """One text someone sent to the agent's number."""

    number: str  # empty when the sender hides it
    aci: str
    text: str
    timestamp: int  # when it was sent, in milliseconds; 0 when nobody knows


def parse_event(event: dict) -> Optional[Inbound]:
    """A direct text from someone else, or None for anything the bridge ignores."""
    params = event.get("params", event) or {}  # a JSON-RPC notification or the bare result
    envelope = params.get("envelope") or {}
    data = envelope.get("dataMessage") or {}
    text = data.get("message")
    if not isinstance(text, str) or not text.strip():
        return None  # sync copies, receipts, typing, reactions, stories
    if data.get("groupInfo") or data.get("groupV2"):
        return None  # the agent answers direct messages only
    number = envelope.get("sourceNumber") or ""
    if not number and PHONE_RE.match(str(envelope.get("source") or "")):
        number = envelope["source"]
    return Inbound(number, envelope.get("sourceUuid") or "", text.strip(), int(envelope.get("timestamp") or 0))


class Gate:
    """Who may talk to the agent: one operator, by number once, then by account id."""

    def __init__(this, operator: str, state_dir: Path):
        if not PHONE_RE.match(operator or ""):
            raise ValueError("LIA_OPERATOR must be one number in +E.164 form")
        this.operator = operator
        this.pin_file = Path(state_dir) / "operator.json"
        this.pinned = ""
        try:
            saved = json.loads(this.pin_file.read_text())
        except (OSError, ValueError):
            saved = {}
        # A pin made for another number is stale: the operator changed.
        if saved.get("number") == operator:
            this.pinned = saved.get("aci") or ""

    def admit(this, msg: Inbound) -> bool:
        if this.pinned:
            return bool(msg.aci) and msg.aci == this.pinned
        if msg.number == this.operator and msg.aci:
            this.pin(msg.aci)
            return True
        return False

    def pin(this, aci: str) -> None:
        this.pin_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = this.pin_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"number": this.operator, "aci": aci}) + "\n")
        os.chmod(tmp, 0o600)
        tmp.replace(this.pin_file)
        this.pinned = aci
        log.info("operator pinned to their Signal account id")


def split(text: str, limit: int = SIGNAL_LIMIT) -> list[str]:
    """Signal-sized parts, cut at a blank line, a line end or a space when one is near."""
    text = text.strip()
    parts = []
    while len(text) > limit:
        for sep in ("\n\n", "\n", " "):
            cut = text.rfind(sep, 0, limit)
            if cut >= limit // 2:
                break
        else:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


def read_events(lines) -> Iterator[dict]:
    """Server-sent events: ``data:`` lines up to a blank line make one JSON event."""
    data = []
    for raw in lines:
        line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        line = line.rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line and data:
            try:
                yield json.loads("\n".join(data))
            except ValueError:
                log.warning("skipped an event that was not JSON")
            data = []


class Signal(SignalRPC):
    """signal-cli ``daemon --http``: the calls the bridge makes, and the received-message stream."""

    def send(this, number: str, text: str) -> None:
        this.send_message(number, text)

    def typing(this, number: str, stop: bool = False) -> None:
        try:
            this.call("sendTyping", {"recipient": [number], **({"stop": True} if stop else {})}, timeout=10)
        except Exception:  # a typing dot is a courtesy, never a failure
            pass

    def trusted(this, number: str) -> bool:
        """False when an identity key on file for the number is untrusted: its safety number changed."""
        rows = this.call("listIdentities", {"number": number}) or []
        rows = rows if isinstance(rows, list) else [rows]
        return all((row or {}).get("trustLevel") != "UNTRUSTED" for row in rows)

    def events(this) -> Iterator[dict]:
        """Received messages as they arrive; returns when the stream ends."""
        request = urllib.request.Request(this.url + "/api/v1/events", headers={"Accept": "text/event-stream"})
        with this.opener(request, timeout=None) as response:
            yield from read_events(response)


class Space:
    """One AI-UI Space, as the bridge's own user."""

    def __init__(this, url: str, key: str, space_id: str, agent: str, opener=urllib.request.urlopen):
        this.url = url.rstrip("/")
        this.key = key
        this.space_id = space_id
        this.agent = agent
        this.opener = opener

    def _call(this, method: str, path: str, body: Optional[dict] = None, timeout: float = 30):
        request = urllib.request.Request(
            this.url + path, data=json.dumps(body).encode() if body is not None else None, method=method,
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, "Authorization": f"Bearer {this.key}"})
        with this.opener(request, timeout=timeout) as response:
            return json.loads(response.read() or b"null")

    def warm(this) -> None:
        """Load AI-UI's model list: a Space agent whose model is not in it stays silent."""
        try:
            this._call("GET", "/api/models", timeout=60)
        except Exception as exc:
            log.warning("could not load AI-UI's models: %s", type(exc).__name__)

    def post(this, text: str) -> dict:
        return this._call("POST", f"/api/v1/spaces/{this.space_id}/messages/post",
                          {"content": f"@{this.agent} {text}"}) or {}

    def reply_to(this, posted: dict, timeout: float, clock=time.monotonic, sleep=time.sleep) -> Optional[str]:
        """The agent's first message after ours, or None when none comes in time."""
        after = int(posted.get("created_at") or 0)
        deadline = clock() + timeout
        while clock() < deadline:
            rows = this._call("GET", f"/api/v1/spaces/{this.space_id}/messages?skip=0&limit=20") or []
            for row in sorted(rows, key=lambda r: int(r.get("created_at") or 0)):
                if row.get("user_id") == AGENT_USER_ID and int(row.get("created_at") or 0) > after:
                    return row.get("content") or ""
            sleep(1.5)
        return None

    def answer(this, text: str, timeout: float) -> Optional[str]:
        return this.reply_to(this.post(text), timeout)

    def check(this, line) -> None:
        try:
            room = this._call("GET", f"/api/v1/spaces/{this.space_id}") or {}
            agents = {a.get("name"): a.get("model_id") for a in (room.get("data") or {}).get("agents") or ()}
            model = agents.get(this.agent)
            line(model is not None, "space", f"{room.get('name', '?')!r} has @{this.agent}" if model
                 else f"{room.get('name', '?')!r} has no agent named {this.agent!r}")
            if model:
                ids = {m.get("id") for m in (this._call("GET", "/api/models", timeout=60) or {}).get("data") or ()}
                line(model in ids, "model", f"{model} is loaded" if model in ids
                     else f"{model} is not among the models this key may use")
        except Exception as exc:
            line(False, "space", f"AI-UI refused or did not answer at {this.url}: {type(exc).__name__}")


class Bridge:
    """Carries the operator's texts to the agent and the agent's answers back."""

    now = staticmethod(time.time)

    def __init__(this, signal: Signal, agent: "Desk | Space", gate: Gate, timeout: float = 90):
        this.signal = signal
        this.agent = agent
        this.gate = gate
        this.timeout = timeout
        this.dropped = 0

    def handle(this, msg: Inbound) -> None:
        if not this.gate.admit(msg):
            this.dropped += 1
            log.info("dropped a message from outside the allowlist (%d so far)", this.dropped)
            return
        operator = this.gate.operator
        if not this.signal.trusted(operator):
            log.warning("the operator's safety number changed: commands wait until it is trusted here")
            return
        log.info("asking the agent (%d characters)", len(msg.text))
        this.signal.typing(operator)
        silent = False
        try:
            answer = this.agent.answer(msg.text, this.timeout)
            if answer is None:
                silent, answer = True, f"No answer within {int(this.timeout)} s. Try again in a moment."
        except Stopped as why:
            log.warning("no answer: %s", why)
            answer = str(why)
        except Exception as exc:
            log.warning("the agent did not answer: %s", type(exc).__name__)
            silent, answer = True, "Something went wrong on the way, so there is no answer. Try again in a moment."
        finally:
            this.signal.typing(operator, stop=True)
        if msg.timestamp and this.now() - msg.timestamp / 1000 > LATE:  # this machine slept, or the line was down
            sent = datetime.fromtimestamp(msg.timestamp / 1000)
            answer = f"(You asked this on {sent.day} {sent:%B at %H:%M}. This answer is late.)\n\n{answer}"
        parts = split(answer) or ["(The agent answered with nothing.)"]
        for part in parts:
            this.signal.send(operator, part)
        log.info("answered in %d part(s), %d characters", len(parts), sum(map(len, parts)))
        if silent:
            this.agent.warm()  # the usual cause: AI-UI restarted and has not loaded its models


def run(bridge: Bridge, signal: Signal) -> None:
    """Read events forever; one worker answers them in order, so the stream never waits on the agent."""
    work: "queue.Queue[Inbound]" = queue.Queue()

    def worker() -> None:
        while True:
            msg = work.get()
            try:
                bridge.handle(msg)
            except Exception as exc:  # keep serving; the type is enough to look into it
                log.warning("a message failed: %s", type(exc).__name__)

    threading.Thread(target=worker, name="lia-worker", daemon=True).start()
    backoff = 1
    while True:
        try:
            for event in signal.events():
                backoff = 1
                params = event.get("params", event) or {}
                if params.get("account") not in (None, signal.account):
                    continue  # another account on the same daemon
                msg = parse_event(event)
                if msg:
                    work.put(msg)
        except Exception as exc:
            log.warning("event stream ended: %s; reconnecting in %d s", type(exc).__name__, backoff)
        time.sleep(backoff)
        backoff = min(backoff * 2, 60)


def from_env(environ=os.environ) -> tuple[Bridge, Signal]:
    desk = bool(environ.get("LIA_MODEL"))
    if desk and environ.get("LIA_SPACE_ID"):
        raise SystemExit("set LIA_MODEL for the desk or LIA_SPACE_ID for a Space, not both")
    need = ("SIGNAL_ACCOUNT", "LIA_OPERATOR", "AI_UI_API_KEY", *(("LIA_BASE_MODEL", "TRELLIS_URL", "TRELLIS_API_KEY") if desk else ("LIA_SPACE_ID",)))
    missing = [name for name in need if not environ.get(name)]
    unresolved = [name for name in need if environ.get(name, "").startswith("bw:")]
    if missing or unresolved:
        raise SystemExit(f"missing: {', '.join(missing) or '-'}; unresolved bw: refs: "
                         f"{', '.join(unresolved) or '-'} (run under sage-secret run)")
    if not PHONE_RE.match(environ["SIGNAL_ACCOUNT"]):
        raise SystemExit("SIGNAL_ACCOUNT must be the agent's number in +E.164 form")
    try:
        gate = Gate(environ["LIA_OPERATOR"], Path(environ.get("LIA_STATE_DIR") or "~/.sage-is/lia").expanduser())
    except ValueError as exc:
        raise SystemExit(str(exc))
    signal = Signal(environ.get("SIGNAL_RPC_URL") or "http://127.0.0.1:7583", environ["SIGNAL_ACCOUNT"])
    ai_ui = environ.get("AI_UI_URL") or "http://127.0.0.1:8080", environ["AI_UI_API_KEY"]
    agent = (Desk(*ai_ui, environ["LIA_MODEL"], environ["LIA_BASE_MODEL"], Trellis(environ["TRELLIS_URL"], environ["TRELLIS_API_KEY"])) if desk
             else Space(*ai_ui, environ["LIA_SPACE_ID"], environ.get("LIA_AGENT") or "crm"))
    return Bridge(signal, agent, gate, float(environ.get("LIA_REPLY_TIMEOUT") or 90)), signal


def check(bridge: Bridge, signal: Signal, out=print) -> int:
    """Every link in the chain, one line each, nothing sent over Signal: 0 when all pass."""
    failed = 0

    def line(ok: bool, what: str, detail: str) -> None:
        nonlocal failed
        failed += not ok
        out(f"{'ok  ' if ok else 'FAIL'} {what:<9} {detail}")

    try:
        devices = signal.call("listDevices") or []
        line(True, "signal", f"the daemon answers; the account has {len(devices)} device(s)")
        trusted = signal.trusted(bridge.gate.operator)
        line(trusted, "identity", "the operator's safety number is trusted" if trusted
             else "the operator's safety number changed: verify it, then `signal-cli trust`")
    except Exception as exc:
        line(False, "signal", f"no answer from the daemon at {signal.url}: {type(exc).__name__}")
    line(True, "operator", "pinned to their Signal account id" if bridge.gate.pinned
         else "not pinned yet: the operator's first message pins them")
    bridge.agent.check(line)
    return 1 if failed else 0


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m startr_team.bridges.signal_space", epilog=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter,
                                     description="Signal to an agent and back, for one operator.")
    parser.add_argument("--check", action="store_true",
                        help="check the settings, the daemon, the operator and the agent, then exit; sends no message")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    bridge, signal = from_env()
    if args.check:
        raise SystemExit(check(bridge, signal))
    bridge.agent.warm()
    log.info("bridge up: one operator, answers from %s", type(bridge.agent).__name__.lower())
    run(bridge, signal)


if __name__ == "__main__":
    main()
