"""Channel-aware recipient resolution against the roll.

Turns human tokens ("Izzy", "design team", a literal address) into deliverable
addresses for a chosen channel, failing loudly with names when something can't
be resolved — a herald should never guess who to write to.
"""

from __future__ import annotations

from typing import List, Optional

from startr_team.channels.base import PHONE_RE
from startr_team.channels.email_smtp import EMAIL_RE
from startr_team.roll.store import ParticipantStore


def resolve_recipients(
    tokens: List[str],
    channel: str = "email",
    store: Optional[ParticipantStore] = None,
) -> List[str]:
    """Resolve recipient tokens to addresses for the chosen channel via the roll.

    A token that is already a literal address for the channel passes through (email
    pattern for email; E.164 phone for signal/whatsapp); otherwise it is looked up
    by name/alias, then by group, and expanded to those members' address for that
    channel. Raises ValueError naming unresolved tokens, or members with no address
    on that channel, so callers can fail clearly.
    """
    store = store or ParticipantStore()
    is_literal = EMAIL_RE.match if channel == "email" else PHONE_RE.match
    addresses: list[str] = []
    seen: set[str] = set()
    unknown: list[str] = []
    no_addr: list[str] = []
    for token in tokens:
        if is_literal(token):
            if token not in seen:
                seen.add(token)
                addresses.append(token)
            continue
        people = store.find(token) or store.members_of(token)
        if not people:
            unknown.append(token)
            continue
        for p in people:
            addr = p.address_for(channel)
            if not addr:
                no_addr.append(p.name)
            elif addr not in seen:
                seen.add(addr)
                addresses.append(addr)
    if unknown:
        names = sorted({p.name for p in store.list()})
        groups = sorted(store.groups())
        raise ValueError(
            "could not resolve from the roll: "
            + ", ".join(unknown)
            + (f" | known names: {', '.join(names)}" if names else "")
            + (f" | known groups: {', '.join(groups)}" if groups else "")
        )
    if not addresses:
        detail = f" (matched but no {channel} on file: {', '.join(no_addr)})" if no_addr else ""
        raise ValueError(f"no deliverable {channel} recipients resolved" + detail)
    return addresses
