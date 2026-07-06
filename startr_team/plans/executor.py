"""The traversal engine: walk a PlanGraph, working each node through the act loop.

Node execution IS the existing per-step machinery (``Agent.work_step``) — the
graph only changes what happens BETWEEN steps. Per-node frontmatter scopes the
NLT tool grid (``tools:``) and routes LLM calls through role config (``role:``).

Safety: the graph validates before the first node runs; every node carries a
visit budget; the agent's global ``max_steps`` still applies underneath.

Resume: node ``status:`` frontmatter is persisted after every hop. A run that
stops mid-plan leaves one node ``active``; running the same plan vault again
picks up there. Humans can watch (and edit) the same files in Obsidian while
the agent works.

Audit: every hop is recorded — node, visit count, edge taken, and the raw
rationale for the judgment — and written to the run vault as the traversal
trace.
"""

from __future__ import annotations

from pathlib import Path

from startr_team.steps import Step
from startr_team.utils.agent_helpers import finalize_run
from startr_team.llm_interaction import _make_nlt_callable
from startr_team.plans.graph import PlanGraph
from startr_team.plans.markdown_io import load_plan, save_plan, update_status
from startr_team.plans.transitions import choose_edge


def run_plan(agent, plan, query: str = "") -> str:
    """Execute ``plan`` (a PlanGraph, or a plan-vault directory path) with ``agent``.

    Returns the final answer, exactly like ``Agent.run``.
    """
    from startr_team.agent import RunState  # local import avoids a cycle

    if isinstance(plan, (str, Path)):
        plan_dir = Path(plan)
        graph = load_plan(plan_dir)
    elif isinstance(plan, PlanGraph):
        graph = plan
        plan_dir = None
    else:
        raise TypeError(f"plan must be a PlanGraph or a directory path, not {type(plan)}")

    graph.validate()

    label = query or f"plan run from {graph.start}"
    agent.logger.log_user_query(label)
    agent.vault.create_run_dir(label)

    # An in-memory graph (e.g. LLM-emitted) is persisted into the run vault so
    # the plan is inspectable in Obsidian and the run is resumable like any other.
    if plan_dir is None:
        plan_dir = Path(agent.vault.run_dir) / "00_planning" / "plan"
        save_plan(graph, plan_dir)

    state = RunState()
    trace: list[str] = []
    visits: dict[str, int] = {}

    # Resume: an interrupted run leaves one node `active`; pick up there.
    current = next(
        (nid for nid, n in graph.nodes.items() if n.status == "active"), None
    ) or graph.start

    step_index = 0
    while current:
        node = graph.nodes[current]
        visits[current] = visits.get(current, 0) + 1

        if visits[current] > node.max_visits:
            state.safety_stop = True
            state.safety_stop_reason = (
                f"node '{current}' exceeded its visit budget "
                f"({node.max_visits}) — pausing for human review"
            )
            trace.append(f"- `{current}` visit {visits[current]}: STOPPED — visit budget")
            break

        # A node already `done` on its first visit was finished by a previous
        # run — skip straight to its transition instead of redoing the work.
        finished_previously = node.status == "done" and visits[current] == 1

        if not finished_previously:
            node.status = "active"
            update_status(plan_dir, current, "active")

            agent.logger.log_step_start(node.description())
            step_index += 1
            step = Step(id=step_index, description=node.description())
            agent.work_step(
                step,
                step_index,
                state,
                tools_scope=node.tools,
                role=node.role or "action",
            )
            if state.safety_stop:
                trace.append(f"- `{current}` visit {visits[current]}: STOPPED — step budget")
                break

            node.status = "done"
            update_status(plan_dir, current, "done")

        # Judge the transition on the freshest work, not the whole history.
        context = "\n\n".join(state.run_history[-3:]) or node.description()
        judge = _make_nlt_callable(
            agent.logger, agent.debug, agent.verbose, agent.vault, role="transition"
        )
        edge, rationale = choose_edge(node, context, judge)

        if edge is None and node.is_terminal():
            trace.append(f"- `{current}` visit {visits[current]}: terminal — {rationale}")
            current = None
        elif edge is None:
            trace.append(
                f"- `{current}` visit {visits[current]}: no condition held — re-working. "
                f"Rationale: {rationale}"
            )
            # stay on the node; the visit budget guards this self-loop
        else:
            arrow = f"--{edge.label or 'next'}--> `{edge.target}`"
            trace.append(f"- `{current}` visit {visits[current]}: {arrow}. Rationale: {rationale}")
            current = edge.target

    agent.vault.save_artifact(
        step_name="00_plan-trace",
        artifact_name="trace",
        content="# Traversal trace\n\n" + "\n".join(trace),
    )

    reason = state.safety_stop_reason if state.safety_stop else None
    return finalize_run(agent, query or label, state.run_history, reason=reason)
