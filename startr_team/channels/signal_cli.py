"""Signal outbound via the `signal-cli` binary.

Thin (KISS): one invocation per send, body piped over stdin so multi-line
dispatches need no escaping. A target is either a phone number (sent to the
recipient) or a Signal group ID (sent with `-g`). Mirrors the SmtpChannel shape:
env-config, `is_configured()`, and a `send` that never raises.

Subprocess plumbing lives in signal_run. Config: SIGNAL_CLI_PATH (default
`signal-cli`), SIGNAL_FROM_NUMBER (the registered account). With SIGNAL_RPC_URL
set, sends go through the running daemon instead (signal_rpc): it owns the
account while it runs.
"""

from __future__ import annotations

import re
from typing import Optional

from startr_team.channels.base import PHONE_RE, Channel, SendResult
from startr_team.channels.signal_rpc import SignalRPC, rpc_url
from startr_team.channels.signal_run import run_signal_cli, signal_account

# Signal group IDs are base64 of 32 bytes — 44 chars ending in `=`, and may contain
# `+`/`/`. Length floor keeps a phone number (short, leading `+`) from matching.
_GROUP_ID_RE = re.compile(r"^[A-Za-z0-9+/]{40,}={0,2}$")


def is_group_id(target: str) -> bool:
    return bool(_GROUP_ID_RE.match((target or "").strip()))


class SignalChannel(Channel):
    name = "signal"

    def __init__(this, from_number: Optional[str] = None, timeout: int = 60):
        # cli path is resolved inside signal_run from SIGNAL_CLI_PATH
        this.from_number = from_number or signal_account()
        this.timeout = timeout

    def validate_recipient(this, address: str) -> bool:
        a = (address or "").strip()
        return bool(PHONE_RE.match(a)) or is_group_id(a)

    def is_configured(this) -> bool:
        return bool(this.from_number)

    def send(
        this,
        to: str,
        subject: str,
        body: str,
        fmt: str = "markdown",
        metadata: Optional[dict] = None,
    ) -> SendResult:
        if not this.validate_recipient(to):
            return SendResult(to=to, ok=False, detail="invalid recipient (need E.164 phone or group id)")
        if not this.is_configured():
            return SendResult(
                to=to, ok=False, detail="Signal not configured (set SIGNAL_FROM_NUMBER)"
            )

        # A running daemon owns the account, and the CLI would wait on its lock
        # until the timeout: send through the daemon whenever one is named.
        if (url := rpc_url()) is not None:
            try:
                SignalRPC(url, this.from_number).send_message(to, body or "", group=is_group_id(to))
            except Exception as exc:  # never raise into callers
                return SendResult(to=to, ok=False, detail=f"signal-cli daemon: {exc}"[:300])
            return SendResult(to=to, ok=True, detail="sent")

        # Group vs direct: `-g <id>` for a group, bare recipient otherwise. Chat has
        # no subject, so only the body is sent.
        if is_group_id(to):
            args = ["send", "-g", to, "--message-from-stdin"]
        else:
            args = ["send", "--message-from-stdin", to]

        run = run_signal_cli(args, account=this.from_number, input=body or "", timeout=this.timeout)
        return SendResult(to=to, ok=run.ok, detail="sent" if run.ok else run.detail)
