"""Startr.Team agent framework.

A small, auditable agent engine extracted from working agents (Downes, Lia Fáil):

- ``Agent`` — the plan → act → answer loop with safety guards
- ``AgentProfile`` / ``load_profile`` — YAML persona injected into every prompt
- ``Vault`` — timestamped, markdown-first run artifacts and LLM transcripts
- ``startr_team.tools`` — the registry; NLT-first tool selection (nlt-py)
- ``startr_team.plans`` — graph plans as wikilinked markdown vaults
- ``startr_team.channels`` / ``roll`` / ``dispatch`` — the [messaging] layer:
  transport adapters, the participant roll, and gated (dry-run-first) delivery

Spec and examples: https://startr.team/spec/
"""

from startr_team.agent import Agent, RunState
from startr_team.profile import AgentProfile, load_profile
from startr_team.steps import Step
from startr_team.tools import register_tools
from startr_team.vault import Vault

__version__ = "0.1.0"

__all__ = [
    "Agent",
    "RunState",
    "AgentProfile",
    "load_profile",
    "Step",
    "Vault",
    "register_tools",
]
