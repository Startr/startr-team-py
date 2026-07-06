"""Graph plans: plans as wikilinked markdown vaults the agent traverses.

A plan is a folder of markdown notes — one node per file, edges as labeled
``[[wikilinks]]``, knobs in YAML frontmatter. Obsidian and SilverBullet open it
natively; humans author and edit plans there, agents execute them here, and a
linear plan is just the degenerate path graph.
"""

from startr_team.plans.executor import run_plan
from startr_team.plans.graph import (
    Edge,
    PlanGraph,
    PlanNode,
    PlanValidationError,
)
from startr_team.plans.markdown_io import (
    load_plan,
    parse_plan_document,
    path_graph_from_steps,
    save_plan,
)
from startr_team.plans.transitions import clear_predicates, register_predicate

__all__ = [
    "Edge",
    "PlanGraph",
    "PlanNode",
    "PlanValidationError",
    "load_plan",
    "save_plan",
    "parse_plan_document",
    "path_graph_from_steps",
    "register_predicate",
    "clear_predicates",
    "run_plan",
]
