"""Channel registry — select an outbound Channel by name.

The names align with the participant channel kinds (email/signal/whatsapp), so a
`--channel` choice maps straight to both the adapter and
`Participant.address_for(kind)`. Consumers register their own adapters with
:func:`register_channel`.
"""

from __future__ import annotations

from startr_team.channels.base import Channel
from startr_team.channels.email_smtp import SmtpChannel
from startr_team.channels.signal_cli import SignalChannel
from startr_team.channels.whatsapp_wuzapi import WhatsAppChannel

CHANNELS: dict[str, type[Channel]] = {
    "email": SmtpChannel,
    "signal": SignalChannel,
    "whatsapp": WhatsAppChannel,
}


def register_channel(name: str, channel_class: type[Channel]) -> None:
    """Add (or replace) a channel adapter under `name`."""
    CHANNELS[name] = channel_class


def get_channel(name: str) -> Channel:
    """Instantiate the channel adapter for `name` (raises KeyError on an unknown name)."""
    try:
        return CHANNELS[name]()
    except KeyError:
        raise KeyError(f"unknown channel: {name} (valid: {', '.join(CHANNELS)})")
