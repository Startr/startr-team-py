from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

# Shared E.164 phone matcher for the phone-based channels (Signal, WhatsApp) and
# for channel-aware recipient resolution. Defined once so adapters don't each
# carry their own copy.
PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")


@dataclass
class SendResult:
    """Outcome of a single delivery attempt to one recipient."""

    to: str
    ok: bool
    detail: str = ""


class Channel(ABC):
    """Abstract outbound channel.

    Implementations stay thin: validate a recipient address and send one message.
    The agent composes; a deterministic dispatch step calls `send`.
    """

    name: str = "channel"

    @abstractmethod
    def validate_recipient(this, address: str) -> bool:
        """Return True if `address` is a well-formed recipient for this channel."""
        raise NotImplementedError

    @abstractmethod
    def send(
        this,
        to: str,
        subject: str,
        body: str,
        fmt: str = "markdown",
        metadata: Optional[dict] = None,
    ) -> SendResult:
        """Deliver `body` to `to`. Never raises for delivery failure — returns a
        `SendResult` with `ok=False` and a `detail` instead."""
        raise NotImplementedError
