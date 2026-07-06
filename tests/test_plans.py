"""Graph plan tests: parsing, validation, transitions, traversal, and resume.

Everything offline. The executor tests drive a stub agent whose work_step just
records; predicates settle every conditional edge so no LLM is ever consulted.
"""

import pytest

from startr_team.plans.graph import Edge, PlanGraph, PlanNode, PlanValidationError
from startr_team.plans.markdown_io import (
    load_plan,
    parse_node,
    parse_plan_document,
    path_graph_from_steps,
    render_node,
    save_plan,
)
from startr_team.plans.transitions import (
    choose_edge,
    clear_predicates,
    register_predicate,
)
from startr_team.plans.executor import run_plan
from startr_team.steps import Step


@pytest.fixture(autouse=True)
def _clean_predicates():
    clear_predicates()
    yield
    clear_predicates()


# --- node markdown round-trip -------------------------------------------------

NODE_MD = """---
type: step
status: pending
tools: [fetch_url]
role: review
max_visits: 5
---
# Review the draft

Check the draft for accuracy and tone.

## Next
- approved -> [[send]]
- needs revision -> [[draft]]
"""


def test_parse_node_reads_frontmatter_and_edges():
    node = parse_node("review", NODE_MD)
    assert node.title == "Review the draft"
    assert node.tools == ["fetch_url"]
    assert node.role == "review"
    assert node.max_visits == 5
    assert [(e.label, e.target) for e in node.edges] == [
        ("approved", "send"),
        ("needs revision", "draft"),
    ]
    assert "[[" not in node.body  # edges live in Next, not the body


def test_render_node_roundtrips():
    node = parse_node("review", NODE_MD)
    again = parse_node("review", render_node(node))
    assert again.title == node.title
    assert again.tools == node.tools
    assert again.role == node.role
    assert again.max_visits == node.max_visits
    assert [(e.label, e.target) for e in again.edges] == [
        (e.label, e.target) for e in node.edges
    ]


def test_body_wikilinks_are_not_edges():
    node = parse_node("n", "See [[some-note]] for background.\n\n## Next\n- [[done]]\n")
    assert [(e.label, e.target) for e in node.edges] == [("", "done")]


# --- validation -----------------------------------------------------------------

def _graph(nodes):
    return PlanGraph({n.id: n for n in nodes})


def test_valid_linear_plan():
    g = _graph([
        PlanNode(id="a", edges=[Edge("next", "b")]),
        PlanNode(id="b"),
    ])
    g.validate()  # no raise
    assert g.start == "a"


def test_exitless_cycle_fails_validation():
    g = _graph([
        PlanNode(id="a", type="start", edges=[Edge("next", "b")]),
        PlanNode(id="b", edges=[Edge("next", "c")]),
        PlanNode(id="c", edges=[Edge("next", "b")]),  # b <-> c, no way out
    ])
    with pytest.raises(PlanValidationError) as exc:
        g.validate()
    assert "cycle with no exit" in str(exc.value)


def test_cycle_with_exit_passes():
    # The cycle points back at the entry node, so entry can't be inferred from
    # link structure — the author marks it `type: start` (what the validator asks for).
    g = _graph([
        PlanNode(id="draft", type="start", edges=[Edge("next", "review")]),
        PlanNode(id="review", edges=[
            Edge("approved", "send"),
            Edge("needs revision", "draft"),
        ]),
        PlanNode(id="send"),
    ])
    g.validate()
    assert g.start == "draft"


def test_unknown_edge_target_fails():
    g = _graph([PlanNode(id="a", edges=[Edge("next", "ghost")])])
    with pytest.raises(PlanValidationError) as exc:
        g.validate()
    assert "unknown node" in str(exc.value)


def test_no_reachable_terminal_fails():
    g = _graph([
        PlanNode(id="a", type="start", edges=[Edge("out", "b"), Edge("loop", "a")]),
        PlanNode(id="b", edges=[Edge("back", "a")]),
    ])
    with pytest.raises(PlanValidationError) as exc:
        g.validate()
    assert "no terminal" in str(exc.value)


# --- LLM plan document / linear degradation --------------------------------------

PLAN_DOC = """## draft
Write the first draft.
- next -> [[review]]

## review
Check the draft.
- approved -> [[finish]]
- needs revision -> [[draft]]

## finish
Assemble the final answer.
"""


def test_parse_plan_document():
    g = parse_plan_document(PLAN_DOC)
    g.validate()
    assert g.start == "draft"
    assert set(g.nodes) == {"draft", "review", "finish"}


def test_parse_plan_document_rejects_garbage():
    with pytest.raises(ValueError):
        parse_plan_document("no sections here at all")


def test_path_graph_from_steps_is_linear_and_valid():
    steps = [Step(1, "one"), Step(2, "two"), Step(3, "three")]
    g = path_graph_from_steps(steps)
    g.validate()
    assert g.start == "step-1"
    assert g.nodes["step-1"].edges[0].target == "step-2"
    assert g.nodes["step-3"].is_terminal()


# --- transitions ------------------------------------------------------------------

def test_choose_edge_terminal():
    edge, rationale = choose_edge(PlanNode(id="end"), "ctx", call_llm=None)
    assert edge is None and "terminal" in rationale


def test_choose_edge_unconditional():
    node = PlanNode(id="a", edges=[Edge("next", "b")])
    edge, rationale = choose_edge(node, "ctx", call_llm=None)
    assert edge.target == "b" and "unconditional" in rationale


def test_choose_edge_predicate_wins_over_llm():
    node = PlanNode(id="review", edges=[
        Edge("approved", "send"),
        Edge("needs revision", "draft"),
    ])
    register_predicate("approved", lambda ctx: "LGTM" in ctx)
    register_predicate("needs revision", lambda ctx: "LGTM" not in ctx)

    edge, rationale = choose_edge(node, "LGTM ship it", call_llm=None)
    assert edge.target == "send" and "predicate" in rationale

    edge, _ = choose_edge(node, "typos everywhere", call_llm=None)
    assert edge.target == "draft"


def test_choose_edge_nlt_judgment():
    node = PlanNode(id="review", edges=[
        Edge("approved", "send"),
        Edge("needs revision", "draft"),
    ])

    def call_llm(user_prompt, system_prompt):
        # An NLT YES/NO grid answer: first edge yes, second no.
        return "edge_0: YES\nedge_1: NO"

    edge, rationale = choose_edge(node, "the work", call_llm=call_llm)
    assert edge.target == "send"
    assert rationale  # raw judgment recorded


# --- executor ---------------------------------------------------------------------


class StubUI:
    def print_info(this, *a, **k):
        pass

    print_warning = print_error = print_info


class StubLogger:
    def __init__(this):
        this.ui = StubUI()

    def _log(this, msg):
        pass

    def log_user_query(this, q):
        pass

    def log_step_start(this, s):
        pass

    def log_summary(this, s):
        pass


class StubVault:
    def __init__(this, base):
        this.base = base
        this.run_dir = None
        this.artifacts = []

    def create_run_dir(this, prompt):
        this.run_dir = str(this.base / "run")
        import os

        os.makedirs(this.run_dir, exist_ok=True)
        return this.run_dir

    def save_artifact(this, step_name, artifact_name, content):
        this.artifacts.append((step_name, artifact_name, content))
        return f"{step_name}/{artifact_name}"

    def save_llm_transcript(this, *a, **k):
        return ""


class StubAgent:
    """Just enough agent for the executor: work_step records, answer echoes."""

    def __init__(this, tmp_path):
        this.logger = StubLogger()
        this.vault = StubVault(tmp_path)
        this.verbose = False
        this.debug = False
        this.max_steps = 50
        this.worked = []  # (description, tools_scope, role)

        class LLM:
            pass

        this.llm = LLM()
        this.llm.generate_answer = lambda query, outputs: "FINAL: " + " | ".join(outputs)

    def work_step(this, step, step_num, state, tools_scope=None, role="action"):
        this.worked.append((step.description, tools_scope, role))
        state.run_history.append(f"did {step.description}")


def _review_loop_graph():
    return PlanGraph({
        "draft": PlanNode(id="draft", body="Draft it", edges=[Edge("next", "review")]),
        "review": PlanNode(
            id="review",
            body="Review it",
            tools=["fetch_url"],
            role="review",
            edges=[Edge("approved", "finish"), Edge("needs revision", "draft")],
        ),
        "finish": PlanNode(id="finish", body="Finish up"),
    }, start="draft")


def test_executor_traverses_cycle_and_exits(tmp_path):
    agent = StubAgent(tmp_path)
    # First review says revise, second approves → draft, review, draft, review, finish
    verdicts = iter([False, True])
    register_predicate("approved", lambda ctx: next(verdicts))
    register_predicate("needs revision", lambda ctx: True)  # only consulted when not approved

    answer = run_plan(agent, _review_loop_graph(), query="review loop test")

    descriptions = [w[0] for w in agent.worked]
    assert descriptions == ["Draft it", "Review it", "Draft it", "Review it", "Finish up"]
    assert answer.startswith("FINAL:")

    # per-node knobs reached work_step
    review_calls = [w for w in agent.worked if w[0] == "Review it"]
    assert all(w[1] == ["fetch_url"] and w[2] == "review" for w in review_calls)

    # the trace was written with rationales
    trace = next(c for (s, n, c) in agent.vault.artifacts if s == "00_plan-trace")
    assert "--approved-->" in trace and "predicate" in trace


def test_executor_visit_budget_stops_runaway(tmp_path):
    agent = StubAgent(tmp_path)
    graph = _review_loop_graph()
    graph.nodes["draft"].max_visits = 2
    register_predicate("approved", lambda ctx: False)
    register_predicate("needs revision", lambda ctx: True)  # loop forever

    answer = run_plan(agent, graph, query="runaway test")
    assert "visit budget" in answer or any(
        "visit budget" in (c if isinstance(c, str) else "")
        for (_, _, c) in agent.vault.artifacts
    )


def test_executor_resumes_from_status(tmp_path):
    # Author a plan vault on disk with draft already done.
    plan_dir = tmp_path / "plan"
    graph = _review_loop_graph()
    graph.nodes["draft"].status = "done"
    save_plan(graph, plan_dir)

    agent = StubAgent(tmp_path)
    register_predicate("approved", lambda ctx: True)
    register_predicate("needs revision", lambda ctx: False)

    run_plan(agent, plan_dir, query="resume test")

    descriptions = [w[0] for w in agent.worked]
    # draft was done in a previous run: not re-worked, traversal continued
    assert "Draft it" not in descriptions
    assert descriptions == ["Review it", "Finish up"]

    # statuses persisted back to the plan vault
    resumed = load_plan(plan_dir)
    assert resumed.nodes["review"].status == "done"
    assert resumed.nodes["finish"].status == "done"


def test_executor_rejects_invalid_plan(tmp_path):
    agent = StubAgent(tmp_path)
    bad = PlanGraph({
        "a": PlanNode(id="a", type="start", edges=[Edge("next", "b")]),
        "b": PlanNode(id="b", edges=[Edge("next", "a")]),
    })
    with pytest.raises(PlanValidationError):
        run_plan(agent, bad, query="bad plan")
