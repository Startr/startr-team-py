"""Edge evaluation: which transition leaves a completed node.

Conditions are natural language ("approved", "needs revision"), judged by an
NLT YES/NO grid over the node's recent output — one small, local decision, the
shape where NLT beats structured calling on small models. A registry seam lets
deterministic Python predicates override any label the consumer can check in
code; predicates always win over the LLM.

The judgment's raw output is returned as the rationale and recorded in the
traversal trace, so an audit shows WHY each edge was taken.
"""

from __future__ import annotations

from typing import Callable, Optional, Tuple

from nlt import NLTConfig, ToolSpec, select

from startr_team.plans.graph import Edge, PlanNode

# label -> fn(context: str) -> bool. Deterministic overrides for edge conditions.
PREDICATES: dict[str, Callable[[str], bool]] = {}


def register_predicate(label: str, fn: Callable[[str], bool]) -> None:
    """Make ``label`` machine-checked: the executor calls ``fn(context)``
    instead of asking the LLM whenever an edge carries this label."""
    PREDICATES[label.strip().lower()] = fn


def clear_predicates() -> None:
    PREDICATES.clear()


def choose_edge(
    node: PlanNode,
    context: str,
    call_llm: Callable[[str, str], str],
) -> Tuple[Optional[Edge], str]:
    """Pick the transition out of ``node`` given the work ``context``.

    Returns ``(edge, rationale)``. ``edge`` is None at a terminal node — or
    when no condition held and there is no unconditional edge, in which case
    the executor re-works the node (budget-guarded self-loop).

    Order of authority:
    1. Registered predicates, in author order — first True wins.
    2. NLT YES/NO judgment over the remaining conditional labels.
    3. The first unconditional edge, as the fallthrough.
    """
    if not node.edges:
        return None, "terminal node — no outgoing edges"

    conditional = [e for e in node.edges if e.is_conditional()]
    unconditional = [e for e in node.edges if not e.is_conditional()]

    if not conditional:
        return unconditional[0], "unconditional transition"

    # 1. Deterministic predicates first — author order.
    judged_by_predicate: set[int] = set()
    for i, edge in enumerate(conditional):
        fn = PREDICATES.get(edge.label.strip().lower())
        if fn is None:
            continue
        judged_by_predicate.add(i)
        try:
            if fn(context):
                return edge, f"predicate '{edge.label}' returned True"
        except Exception as exc:  # a broken predicate must not kill the run
            judged_by_predicate.discard(i)
            _ = exc

    # 2. NLT judgment over the labels no predicate settled.
    remaining = [e for i, e in enumerate(conditional) if i not in judged_by_predicate]
    if remaining:
        specs = [
            ToolSpec(
                name=f"edge_{i}",
                description=(
                    f'The condition "{edge.label}" now holds, based on the work shown.'
                ),
                parameters={},
            )
            for i, edge in enumerate(remaining)
        ]
        result = select(
            user_message=(
                "A plan step just finished. Judge which of the listed conditions "
                "hold for its output. Answer strictly from the work shown."
            ),
            tools=specs,
            call_llm=call_llm,
            config=NLTConfig(max_tools_per_turn=len(specs)),
            context=context,
        )
        for i, edge in enumerate(remaining):  # author order breaks ties
            if f"edge_{i}" in result.selected_tools:
                rationale = (result.raw_output or "").strip() or f"judged '{edge.label}' true"
                return edge, rationale

    # 3. Nothing held — fall through, or tell the executor to re-work the node.
    if unconditional:
        return unconditional[0], "no condition held; taking the unconditional edge"
    return None, "no condition held and no unconditional edge — node will be re-worked"
