"""WhatsApp outbound via a wuzapi REST gateway (whatsmeow under the hood).

This is just the HTTP-client adapter to a self-hosted wuzapi instance. Mirrors
the SmtpChannel shape: env-config, `is_configured()`, and a `send` that never
raises.

Config: WUZAPI_URL, WUZAPI_TOKEN. The send endpoint/shape (POST /chat/send/text,
header `token`, JSON `{Phone, Body}`) follows wuzapi's API.md — confirm the exact
field casing against the deployed instance. Chat has no subject; only body is sent.

`requests` is imported lazily so the core install works without the
``[messaging]`` extra.
"""

from __future__ import annotations

import os
from typing import Optional

from startr_team.channels.base import PHONE_RE, Channel, SendResult


class WhatsAppChannel(Channel):
    name = "whatsapp"

    def __init__(
        this,
        url: Optional[str] = None,
        token: Optional[str] = None,
        timeout: int = 30,
    ):
        this.url = (url or os.getenv("WUZAPI_URL") or "").rstrip("/")
        this.token = token or os.getenv("WUZAPI_TOKEN")
        this.timeout = timeout

    def validate_recipient(this, address: str) -> bool:
        return bool(PHONE_RE.match((address or "").strip()))

    def is_configured(this) -> bool:
        return bool(this.url and this.token)

    def send(
        this,
        to: str,
        subject: str,
        body: str,
        fmt: str = "markdown",
        metadata: Optional[dict] = None,
    ) -> SendResult:
        if not this.validate_recipient(to):
            return SendResult(to=to, ok=False, detail="invalid recipient (need E.164 phone)")
        if not this.is_configured():
            return SendResult(
                to=to,
                ok=False,
                detail="WhatsApp not configured (set WUZAPI_URL and WUZAPI_TOKEN)",
            )

        import requests  # lazy: [messaging] extra

        try:
            resp = requests.post(
                f"{this.url}/chat/send/text",
                headers={"token": this.token},
                json={"Phone": to, "Body": body or ""},
                timeout=this.timeout,
            )
        except requests.RequestException as exc:  # never raise into the dispatch loop
            return SendResult(to=to, ok=False, detail=f"wuzapi request error: {exc}")

        if resp.ok:
            return SendResult(to=to, ok=True, detail="sent")
        return SendResult(to=to, ok=False, detail=f"wuzapi {resp.status_code}: {resp.text[:200]}")
