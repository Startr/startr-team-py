"""signal-cli's daemon as a client: JSON-RPC over HTTP (``signal-cli daemon --http``).

One process owns a Signal account. While the daemon runs, the plain
``signal-cli -a <account> ...`` command waits forever on the account's lock
("Config file is in use by another instance, waiting…"), so every sender goes
through the daemon instead: the SignalChannel when SIGNAL_RPC_URL is set, and
the bridges always.

Config: SIGNAL_RPC_URL (e.g. http://127.0.0.1:7583), SIGNAL_FROM_NUMBER (the account).
"""

from __future__ import annotations

import json
import os
from typing import Optional
from urllib.request import Request, urlopen


def rpc_url() -> Optional[str]:
    return os.getenv("SIGNAL_RPC_URL") or None


class SignalRPC:
    """JSON-RPC calls to one account on a running daemon."""

    def __init__(this, url: str, account: str, opener=None):
        this.url = url.rstrip("/")
        this.account = account
        this.opener = opener or urlopen
        this._id = 0

    def call(this, method: str, params: Optional[dict] = None, timeout: float = 30):
        this._id += 1
        body = {"jsonrpc": "2.0", "id": this._id, "method": method,
                "params": {"account": this.account, **(params or {})}}
        request = Request(this.url + "/api/v1/rpc", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        with this.opener(request, timeout=timeout) as response:
            out = json.loads(response.read() or b"{}")
        if out.get("error"):
            # The error's own text can carry a number; its code is enough for a log.
            raise RuntimeError(f"signal-cli {method} failed (code {out['error'].get('code')})")
        return out.get("result")

    def send_message(this, target: str, text: str, *, group: bool = False) -> None:
        """A direct message to a number, or to a group by its id."""
        where = {"groupId": target} if group else {"recipient": [target]}
        this.call("send", {**where, "message": text})
