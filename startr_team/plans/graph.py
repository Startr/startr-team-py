"""PlanGraph — a plan as a graph of markdown nodes, not just a list.

A node is one markdown file (or one ``## section`` of an LLM-emitted plan);
edges are labeled ``[[wikilinks]]``. A linear plan is just the degenerate case:
a path graph. Cycles are allowed — that is the point — but every cycle must
have an exit, and every node carries a visit budget, so a plan cannot spin.

Validation runs BEFORE execution: an exit-less cycle is a plan-authoring error,
not a runtime surprise.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

# Edge labels that mean "just go" — no condition to evaluate.
UNCONDITIONAL_LABELS = ("", "next", "then")

DEFAULT_MAX_VISITS = 3


class PlanValidationError(Exception):
    """The plan graph is not executable; message lists every problem found."""


@dataclass
class Edge:
    """One transition. ``label`` is a natural-language condition
    ("approved", "needs revision") or an unconditional marker ("next")."""

    label: str
    target: str

    def is_conditional(this) -> bool:
        return this.label.strip().lower() not in UNCONDITIONAL_LABELS


@dataclass
class PlanNode:
    """One plan node = one markdown file. The body is the step description the
    act loop works on; frontmatter carries the execution knobs."""

    id: str
    title: str = ""
    body: str = ""
    type: str = "step"  # step | start | terminal (state machines: roadmap)
    status: str = "pending"  # pending | active | done
    tools: Optional[List[str]] = None  # scope the NLT grid at this node
    role: Optional[str] = None  # LLM_{ROLE}_* override for this node
    max_visits: int = DEFAULT_MAX_VISITS
    edges: List[Edge] = field(default_factory=list)

    def description(this) -> str:
        """The step description handed to the act loop."""
        parts = [p for p in (this.title.strip(), this.body.strip()) if p]
        return "\n\n".join(parts) or this.id

    def is_terminal(this) -> bool:
        return not this.edges


class PlanGraph:
    def __init__(this, nodes: dict[str, PlanNode], start: Optional[str] = None):
        this.nodes = nodes
        this.start = start or this.find_the_start()

    def find_the_start(this) -> Optional[str]:
        """The start node: explicit ``type: start``, a node named ``start``,
        or the single node nothing points at."""
        for nid, node in this.nodes.items():
            if node.type == "start":
                return nid
        if "start" in this.nodes:
            return "start"
        targets = {e.target for n in this.nodes.values() for e in n.edges}
        entry_nodes = [nid for nid in this.nodes if nid not in targets]
        if len(entry_nodes) == 1:
            return entry_nodes[0]
        return None

    def terminals(this) -> List[str]:
        return [nid for nid, n in this.nodes.items() if n.is_terminal()]

    # --- validation ----------------------------------------------------------

    def validate(this) -> None:
        """Raise PlanValidationError listing every problem, or return quietly."""
        problems: List[str] = []

        if not this.nodes:
            raise PlanValidationError("plan has no nodes")

        if not this.start:
            problems.append(
                "no start node (mark one with `type: start`, name it `start`, "
                "or leave exactly one node with no incoming links)"
            )
        elif this.start not in this.nodes:
            problems.append(f"start node '{this.start}' does not exist")

        for nid, node in this.nodes.items():
            for edge in node.edges:
                if edge.target not in this.nodes:
                    problems.append(f"node '{nid}' links to unknown node '[[{edge.target}]]'")

        # Every cycle needs an exit: any strongly-connected component that
        # contains a cycle must have at least one edge leaving the component.
        for component in this.cyclic_components():
            escapes = any(
                edge.target not in component
                for nid in component
                for edge in this.nodes[nid].edges
                if edge.target in this.nodes
            )
            if not escapes:
                names = ", ".join(sorted(component))
                problems.append(
                    f"cycle with no exit: [{names}] — add a conditional edge "
                    "leading out of the loop"
                )

        if this.start in this.nodes:
            reachable = this.reachable_from(this.start)
            if not any(this.nodes[nid].is_terminal() for nid in reachable):
                problems.append("no terminal node is reachable from the start")

        if problems:
            raise PlanValidationError("; ".join(problems))

    def reachable_from(this, start: str) -> set[str]:
        seen: set[str] = set()
        stack = [start]
        while stack:
            nid = stack.pop()
            if nid in seen or nid not in this.nodes:
                continue
            seen.add(nid)
            stack.extend(e.target for e in this.nodes[nid].edges)
        return seen

    def cyclic_components(this) -> List[set[str]]:
        """Strongly-connected components that actually contain a cycle
        (more than one node, or a self-loop). Tarjan's algorithm."""
        index_counter = [0]
        stack: List[str] = []
        lowlink: dict[str, int] = {}
        index: dict[str, int] = {}
        on_stack: dict[str, bool] = {}
        components: List[set[str]] = []

        def strongconnect(nid: str):
            index[nid] = index_counter[0]
            lowlink[nid] = index_counter[0]
            index_counter[0] += 1
            stack.append(nid)
            on_stack[nid] = True

            for edge in this.nodes[nid].edges:
                tgt = edge.target
                if tgt not in this.nodes:
                    continue
                if tgt not in index:
                    strongconnect(tgt)
                    lowlink[nid] = min(lowlink[nid], lowlink[tgt])
                elif on_stack.get(tgt):
                    lowlink[nid] = min(lowlink[nid], index[tgt])

            if lowlink[nid] == index[nid]:
                component: set[str] = set()
                while True:
                    member = stack.pop()
                    on_stack[member] = False
                    component.add(member)
                    if member == nid:
                        break
                has_self_loop = any(
                    e.target == member for member in component for e in this.nodes[member].edges
                ) if len(component) == 1 else False
                if len(component) > 1 or has_self_loop:
                    components.append(component)

        for nid in this.nodes:
            if nid not in index:
                strongconnect(nid)

        return components
