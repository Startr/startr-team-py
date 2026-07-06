from __future__ import annotations

import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from typing import Optional

from startr_team.channels.base import Channel, SendResult

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class SmtpChannel(Channel):
    """Email outbound via SMTP (stdlib). Config from args or environment:

    SMTP_HOST, SMTP_PORT (default 587), SMTP_USERNAME, SMTP_PASSWORD,
    DISPATCH_FROM_EMAIL (falls back to SMTP_USERNAME).
    """

    name = "email"

    def __init__(
        this,
        host: Optional[str] = None,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        from_addr: Optional[str] = None,
        use_tls: bool = True,
    ):
        this.host = host or os.getenv("SMTP_HOST")
        this.port = int(port or os.getenv("SMTP_PORT", "587"))
        this.username = username or os.getenv("SMTP_USERNAME")
        this.password = password or os.getenv("SMTP_PASSWORD")
        this.from_addr = from_addr or os.getenv("DISPATCH_FROM_EMAIL") or this.username
        this.use_tls = use_tls

    def validate_recipient(this, address: str) -> bool:
        return bool(EMAIL_RE.match((address or "").strip()))

    def is_configured(this) -> bool:
        return bool(this.host and this.from_addr)

    def send(
        this,
        to: str,
        subject: str,
        body: str,
        fmt: str = "markdown",
        metadata: Optional[dict] = None,
    ) -> SendResult:
        if not this.validate_recipient(to):
            return SendResult(to=to, ok=False, detail="invalid recipient address")
        if not this.is_configured():
            return SendResult(
                to=to,
                ok=False,
                detail="SMTP not configured (set SMTP_HOST and DISPATCH_FROM_EMAIL)",
            )

        msg = EmailMessage()
        msg["From"] = this.from_addr
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)  # markdown sent as text/plain; readable as-is

        try:
            with smtplib.SMTP(this.host, this.port, timeout=30) as server:
                if this.use_tls:
                    server.starttls(context=ssl.create_default_context())
                if this.username and this.password:
                    server.login(this.username, this.password)
                server.send_message(msg)
            return SendResult(to=to, ok=True, detail="sent")
        except Exception as exc:  # never raise into the dispatch loop
            return SendResult(to=to, ok=False, detail=f"smtp error: {exc}")
