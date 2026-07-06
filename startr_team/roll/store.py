"""ParticipantStore — the agent's roll, backed by a flat CSV register.

Callers never touch CSV directly; this class is the single seam, so the backing
store can later swap to SQLite without changing any caller. Links are stored
as trailing ``link_1..N`` columns that grow rightward as members accrue more.

The register holds private contact data: it lives in a dedicated ``data/`` dir
(never the wipeable run-log vault), should be gitignored, and must be backed up.
"""

from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import List, Optional

from startr_team.roll.model import (
    FIXED_COLUMNS,
    Participant,
    _LINK_PREFIX,
    _now,
)

_FILENAME = "participants.csv"


def _data_dir() -> Path:
    return Path(os.getenv("STARTR_TEAM_DATA_DIR", "data"))


class ParticipantStore:
    def __init__(this, path: Optional[str | Path] = None):
        this.path = Path(path) if path else (_data_dir() / _FILENAME)
        this._by_id: dict[str, Participant] = {}
        this.load()

    # --- persistence -----------------------------------------------------------

    def load(this) -> None:
        this._by_id = {}
        if not this.path.is_file():
            return
        with this.path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                p = Participant.from_row(row)
                if p.id:
                    this._by_id[p.id] = p

    def _max_link_cols(this) -> int:
        return max((len(p.links) for p in this._by_id.values()), default=0)

    def save(this) -> None:
        this.path.parent.mkdir(parents=True, exist_ok=True)
        num = this._max_link_cols()
        fieldnames = list(FIXED_COLUMNS) + [f"{_LINK_PREFIX}{i + 1}" for i in range(num)]
        with this.path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for p in this._by_id.values():
                writer.writerow(p.to_row(num))

    # --- reads -----------------------------------------------------------------

    def list(this) -> List[Participant]:
        return list(this._by_id.values())

    def get(this, id: str) -> Optional[Participant]:
        return this._by_id.get(id)

    def find(this, name_or_alias: str) -> List[Participant]:
        return [p for p in this._by_id.values() if p.matches(name_or_alias)]

    def members_of(this, group: str) -> List[Participant]:
        g = (group or "").strip().lower()
        return [p for p in this._by_id.values() if g in (x.lower() for x in p.groups)]

    def groups(this) -> List[str]:
        seen: dict[str, None] = {}
        for p in this._by_id.values():
            for g in p.groups:
                seen.setdefault(g, None)
        return list(seen)

    # --- writes ----------------------------------------------------------------

    def add(this, p: Participant) -> Participant:
        if not p.id:
            p.id = p.id or Participant.new(p.name).id
        if p.id in this._by_id:
            raise ValueError(f"participant already exists: {p.id}")
        this._by_id[p.id] = p
        this.save()
        return p

    def update(this, p: Participant) -> Participant:
        p.updated = _now()
        this._by_id[p.id] = p
        this.save()
        return p

    def remove(this, id: str) -> bool:
        existed = this._by_id.pop(id, None) is not None
        if existed:
            this.save()
        return existed

    def add_link(this, id: str, url: str) -> Participant:
        p = this._by_id.get(id)
        if p is None:
            raise KeyError(f"unknown participant: {id}")
        p.links.append(url)
        p.updated = _now()
        this.save()
        return p

    def remove_link(this, id: str, index: int) -> Participant:
        """Remove the 1-based link at `index` from a participant."""
        p = this._by_id.get(id)
        if p is None:
            raise KeyError(f"unknown participant: {id}")
        if not (1 <= index <= len(p.links)):
            raise IndexError(f"{id} has no link #{index} (has {len(p.links)})")
        p.links.pop(index - 1)
        p.updated = _now()
        this.save()
        return p

    def record_outcome(
        this,
        id: str,
        *,
        fulfilled: bool,
        responded_in_hours: Optional[float] = None,
    ) -> Participant:
        """Record the outcome of a duty asked of a participant, updating standing.

        Bumps ``asked`` (and ``fulfilled`` when met), rolls ``avg_response_hours``
        (a smoothed average), stamps the contact timestamps, and recomputes
        ``standing`` as the fulfilment percentage.
        """
        p = this._by_id.get(id)
        if p is None:
            raise KeyError(f"unknown participant: {id}")
        now = _now()
        p.asked += 1
        p.last_contacted = now
        if fulfilled:
            p.fulfilled += 1
            p.last_responded = now
            if responded_in_hours is not None:
                p.avg_response_hours = (
                    responded_in_hours
                    if p.avg_response_hours is None
                    else (p.avg_response_hours + responded_in_hours) / 2
                )
        p.standing = round(100 * p.fulfilled / p.asked) if p.asked else p.standing
        p.updated = now
        this.save()
        return p
