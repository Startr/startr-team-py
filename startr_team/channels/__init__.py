"""Channel adapters — the transport seam.

Every channel implements the same `Channel` ABC (`send` + `validate_recipient`),
so the agent loop stays channel-agnostic. The framework ships email (SMTP),
Signal (signal-cli), and WhatsApp (wuzapi) as reference adapters; new transports
implement the ABC and register with `register_channel`.
"""

from startr_team.channels.base import PHONE_RE, Channel, SendResult
from startr_team.channels.email_smtp import EMAIL_RE, SmtpChannel
from startr_team.channels.signal_cli import SignalChannel
from startr_team.channels.whatsapp_wuzapi import WhatsAppChannel
from startr_team.channels.registry import CHANNELS, get_channel, register_channel

__all__ = [
    "Channel",
    "SendResult",
    "PHONE_RE",
    "EMAIL_RE",
    "SmtpChannel",
    "SignalChannel",
    "WhatsAppChannel",
    "CHANNELS",
    "get_channel",
    "register_channel",
]
