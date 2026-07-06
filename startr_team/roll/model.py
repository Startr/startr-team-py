"""The Participant model — one member of the agent's roll.

Stored as a row in a CSV register (see ParticipantStore). Scalar fields map to
fixed columns; ``groups``/``aliases`` are ``;``-joined; ``links`` (pointers to
records living on other services — contracts, profiles, tickets) map to trailing
``link_1..N`` columns.

``role`` is free-form: the framework enforces no vocabulary. A consumer may
layer its own (Lia Fáil's Crown/Court/Realm is one such specialization).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import List, Optional

from pydantic import BaseModel, Field

# Channels the agent can carry word over (one address each, for now).
# Kept in sync with the channel registry names.
CHANNEL_KINDS = ("email", "signal", "whatsapp")

# Fixed scalar columns, in CSV order. Trailing link_N columns follow these.
FIXED_COLUMNS: tuple[str, ...] = (
    "id",
    "name",
    "pronouns",
    "email",
    "signal",
    "whatsapp",
    "groups",
    "aliases",
    "role",
    "standing",
    "avg_response_hours",
    "asked",
    "fulfilled",
    "last_contacted",
    "last_responded",
    "notes",
    "created",
    "updated",
)

_LIST_SEP = ";"
_LINK_PREFIX = "link_"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return slug or "participant"


def _split(value: str) -> List[str]:
    return [v.strip() for v in (value or "").split(_LIST_SEP) if v.strip()]


def _int_or(value: str, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float_or_none(value: str) -> Optional[float]:
    try:
        s = str(value).strip()
        return float(s) if s else None
    except (TypeError, ValueError):
        return None


class Participant(BaseModel):
    id: str = ""
    name: str = ""
    pronouns: str = "they/them"
    email: Optional[str] = None
    signal: Optional[str] = None
    whatsapp: Optional[str] = None
    groups: List[str] = Field(default_factory=list)
    aliases: List[str] = Field(default_factory=list)
    role: str = ""  # free-form; consumers may define a vocabulary
    # Standing: how swiftly and surely they answer when called.
    standing: Optional[int] = None  # 0-100 overall reliability/relationship score
    avg_response_hours: Optional[float] = None
    asked: int = 0
    fulfilled: int = 0
    last_contacted: Optional[str] = None
    last_responded: Optional[str] = None
    # Links: pointers to records that live on other services.
    links: List[str] = Field(default_factory=list)
    notes: str = ""
    created: str = Field(default_factory=_now)
    updated: str = Field(default_factory=_now)

    @classmethod
    def new(cls, name: str, **kwargs) -> "Participant":
        p = cls(name=name, **kwargs)
        if not p.id:
            p.id = slugify(name)
        return p

    def address_for(this, kind: str) -> Optional[str]:
        if kind not in CHANNEL_KINDS:
            return None
        return getattr(this, kind, None) or None

    def reliability(this) -> Optional[float]:
        """Fraction of asked duties that were fulfilled, or None if never asked."""
        return (this.fulfilled / this.asked) if this.asked else None

    def matches(this, token: str) -> bool:
        """Case-insensitive match against id, name, or any alias."""
        t = (token or "").strip().lower()
        if not t:
            return False
        candidates = [this.id.lower(), this.name.lower()] + [a.lower() for a in this.aliases]
        return t in candidates

    # --- CSV (de)serialization -------------------------------------------------

    def to_row(this, num_link_cols: int) -> dict[str, str]:
        """Render to a CSV row dict with `num_link_cols` trailing link columns."""
        row: dict[str, str] = {
            "id": this.id,
            "name": this.name,
            "pronouns": this.pronouns,
            "email": this.email or "",
            "signal": this.signal or "",
            "whatsapp": this.whatsapp or "",
            "groups": _LIST_SEP.join(this.groups),
            "aliases": _LIST_SEP.join(this.aliases),
            "role": this.role,
            "standing": "" if this.standing is None else str(this.standing),
            "avg_response_hours": "" if this.avg_response_hours is None else f"{this.avg_response_hours:g}",
            "asked": str(this.asked),
            "fulfilled": str(this.fulfilled),
            "last_contacted": this.last_contacted or "",
            "last_responded": this.last_responded or "",
            "notes": this.notes or "",
            "created": this.created,
            "updated": this.updated,
        }
        for i in range(num_link_cols):
            col = f"{_LINK_PREFIX}{i + 1}"
            row[col] = this.links[i] if i < len(this.links) else ""
        return row

    @classmethod
    def from_row(cls, row: dict[str, str]) -> "Participant":
        links = []
        # Collect link_1, link_2, ... in numeric order, dropping blanks.
        link_cols = sorted(
            (k for k in row if k.startswith(_LINK_PREFIX)),
            key=lambda k: _int_or(k[len(_LINK_PREFIX):], 0),
        )
        for col in link_cols:
            val = (row.get(col) or "").strip()
            if val:
                links.append(val)

        name = (row.get("name") or "").strip()
        return cls(
            id=(row.get("id") or "").strip() or slugify(name),
            name=name,
            pronouns=(row.get("pronouns") or "they/them").strip() or "they/them",
            email=(row.get("email") or "").strip() or None,
            signal=(row.get("signal") or "").strip() or None,
            whatsapp=(row.get("whatsapp") or "").strip() or None,
            groups=_split(row.get("groups", "")),
            aliases=_split(row.get("aliases", "")),
            role=(row.get("role") or "").strip(),
            standing=(_int_or(row["standing"]) if (row.get("standing") or "").strip() else None),
            avg_response_hours=_float_or_none(row.get("avg_response_hours", "")),
            asked=_int_or(row.get("asked", "0")),
            fulfilled=_int_or(row.get("fulfilled", "0")),
            last_contacted=(row.get("last_contacted") or "").strip() or None,
            last_responded=(row.get("last_responded") or "").strip() or None,
            links=links,
            notes=(row.get("notes") or "").strip(),
            created=(row.get("created") or "").strip() or _now(),
            updated=(row.get("updated") or "").strip() or _now(),
        )
