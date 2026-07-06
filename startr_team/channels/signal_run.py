"""Shared signal-cli invocation — one place that shells out to the binary.

Both the SignalChannel (sending) and any group helper run signal-cli, so the
subprocess plumbing lives here once (DRY). Nothing in here raises for an
operational failure: callers get a SignalRun and decide.

Config: SIGNAL_CLI_PATH (default `signal-cli`), SIGNAL_FROM_NUMBER (the account).
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import List, Optional


@dataclass
class SignalRun:
    """Outcome of one signal-cli invocation."""

    ok: bool
    code: int
    stdout: str = ""
    stderr: str = ""
    detail: str = ""


def signal_cli_path() -> str:
    return os.getenv("SIGNAL_CLI_PATH", "signal-cli")


def signal_account(account: Optional[str] = None) -> Optional[str]:
    return account or os.getenv("SIGNAL_FROM_NUMBER")


def run_signal_cli(
    args: List[str],
    *,
    account: Optional[str] = None,
    input: Optional[str] = None,
    timeout: int = 60,
) -> SignalRun:
    """Run `signal-cli -a <account> <args...>`, body (if any) piped via stdin.

    Returns a SignalRun; never raises — a missing binary, timeout, or non-zero
    exit all come back as ``ok=False`` with a human ``detail``.
    """
    acct = signal_account(account)
    if not acct:
        return SignalRun(False, -1, detail="Signal not configured (set SIGNAL_FROM_NUMBER)")

    cmd = [signal_cli_path(), "-a", acct, *args]
    try:
        proc = subprocess.run(
            cmd, input=input, capture_output=True, text=True, timeout=timeout
        )
    except FileNotFoundError:
        return SignalRun(False, -1, detail=f"signal-cli not found at '{signal_cli_path()}'")
    except subprocess.TimeoutExpired:
        return SignalRun(False, -1, detail="signal-cli timed out")
    except Exception as exc:  # never raise into callers
        return SignalRun(False, -1, detail=f"signal-cli error: {exc}")

    if proc.returncode == 0:
        return SignalRun(True, 0, proc.stdout or "", proc.stderr or "", "ok")
    detail = (proc.stderr or proc.stdout or "signal-cli failed").strip()[:300]
    return SignalRun(False, proc.returncode, proc.stdout or "", proc.stderr or "", detail)
