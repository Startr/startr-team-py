"""Deterministic, gated dispatch send + vault delivery record.

The agent loop *composes* a dispatch. This module *sends* it — but only when
`dry_run=False`. Dry-run (the default) validates recipients and writes a delivery
record without contacting the channel. The LLM never sends on its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from startr_team.channels.base import Channel, SendResult
from startr_team.vault import Vault


@dataclass
class Dispatch:
    body: str
    recipients: List[str]
    subject: str
    channel: str = "email"


def first_line_subject(body: str, fallback: str = "Dispatch") -> str:
    """Derive a subject line from the first non-empty line of the composed body."""
    for line in (body or "").splitlines():
        line = line.lstrip("# ").strip()
        if line:
            return line[:120]
    return fallback


def _render_record(dispatch: Dispatch, results: List[SendResult], dry_run: bool) -> str:
    header = "DRY RUN — not sent" if dry_run else "SENT"
    lines = [
        f"# Dispatch delivery record — {header}",
        "",
        f"- channel: {dispatch.channel}",
        f"- subject: {dispatch.subject}",
        f"- recipients: {', '.join(dispatch.recipients) or '(none)'}",
        "",
        "## Recipients",
    ]
    for r in results:
        status = "ok" if r.ok else "FAILED"
        lines.append(f"- {r.to}: {status} — {r.detail}")
    lines += ["", "## Dispatch body", "", dispatch.body or "(empty)"]
    return "\n".join(lines)


def deliver(
    dispatch: Dispatch,
    channel: Channel,
    *,
    dry_run: bool = True,
    vault: Optional[Vault] = None,
) -> dict:
    """Send (or dry-run) the dispatch to every recipient and log a delivery record.

    Returns ``{"dry_run", "results": List[SendResult], "record": str}``.
    """
    results: List[SendResult] = []
    for to in dispatch.recipients:
        if dry_run:
            ok = channel.validate_recipient(to)
            results.append(
                SendResult(
                    to=to,
                    ok=ok,
                    detail="dry-run (not sent)" if ok else "dry-run (invalid recipient)",
                )
            )
        else:
            results.append(
                channel.send(
                    to,
                    dispatch.subject,
                    dispatch.body,
                    metadata={"channel": dispatch.channel},
                )
            )

    record = _render_record(dispatch, results, dry_run)
    if vault is not None:
        vault.save_artifact(
            step_name="98_dispatch",
            artifact_name="delivery_record" if not dry_run else "delivery_record_dryrun",
            content=record,
        )

    return {"dry_run": dry_run, "results": results, "record": record}
