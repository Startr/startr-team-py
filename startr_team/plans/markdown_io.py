"""Plan vaults on disk: one node per ``.md`` file, edges as ``[[wikilinks]]``.

The format is deliberately boring — YAML frontmatter plus plain wikilinks, no
custom DSL — so a plan vault opens natively in Obsidian or SilverBullet, graph
view included. A human edits the plan there; the agent traverses it here.

Canonical node file::

    ---
    type: step
    status: pending
    tools: [fetch_url]
    role: action
    max_visits: 3
    ---
    # Draft the update

    Write a first draft covering the key points.

    ## Next
    - approved -> [[send]]
    - needs revision -> [[revise]]

Only links inside the ``## Next`` section count as edges, so prose in the body
may link freely without creating transitions.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple

import yaml

from startr_team.plans.graph import DEFAULT_MAX_VISITS, Edge, PlanGraph, PlanNode

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_NEXT_HEADING_RE = re.compile(r"^##\s*(next|then|transitions)\s*$", re.IGNORECASE)
_HEADING_RE = re.compile(r"^#{1,6}\s")
# `- approved -> [[send]]`  |  `- [[send]]`  (also tolerates `→` and `*` bullets)
_EDGE_RE = re.compile(r"^\s*[-*]\s*(?:(.*?)\s*(?:->|→)\s*)?\[\[([^\]#|]+)(?:[#|][^\]]*)?\]\]\s*$")
_TITLE_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)


def _split_frontmatter(text: str) -> Tuple[dict, str]:
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return {}, text
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    return data, text[m.end():]


def _parse_edges_and_body(markdown: str) -> Tuple[str, List[Edge]]:
    """Split a node's markdown into (body, edges). Edges live under ``## Next``."""
    body_lines: List[str] = []
    edges: List[Edge] = []
    in_next = False

    for line in markdown.split("\n"):
        if _NEXT_HEADING_RE.match(line.strip()):
            in_next = True
            continue
        if in_next and _HEADING_RE.match(line):
            in_next = False  # a new section ends the Next block
        if in_next:
            m = _EDGE_RE.match(line)
            if m:
                label = (m.group(1) or "").strip()
                target = m.group(2).strip()
                edges.append(Edge(label=label, target=target))
                continue
            if line.strip():  # prose inside Next that isn't an edge — keep it visible
                body_lines.append(line)
            continue
        body_lines.append(line)

    return "\n".join(body_lines).strip(), edges


def parse_node(node_id: str, text: str) -> PlanNode:
    """One markdown document → one PlanNode."""
    meta, markdown = _split_frontmatter(text)
    body, edges = _parse_edges_and_body(markdown)

    title = ""
    m = _TITLE_RE.search(body)
    if m:
        title = m.group(1)
        body = _TITLE_RE.sub("", body, count=1).strip()

    tools = meta.get("tools")
    if isinstance(tools, str):
        tools = [t.strip() for t in tools.split(",") if t.strip()]

    return PlanNode(
        id=node_id,
        title=title,
        body=body,
        type=str(meta.get("type", "step")),
        status=str(meta.get("status", "pending")),
        tools=list(tools) if tools else None,
        role=(str(meta["role"]) if meta.get("role") else None),
        max_visits=int(meta.get("max_visits", DEFAULT_MAX_VISITS)),
        edges=edges,
    )


def render_node(node: PlanNode) -> str:
    """PlanNode → the canonical markdown document (round-trips through parse_node)."""
    meta: dict = {"type": node.type, "status": node.status}
    if node.tools:
        meta["tools"] = list(node.tools)
    if node.role:
        meta["role"] = node.role
    if node.max_visits != DEFAULT_MAX_VISITS:
        meta["max_visits"] = node.max_visits

    # Block-style frontmatter (one key per line) — Obsidian's properties panel
    # reads it natively; flow style ({k: v, ...}) would not render there.
    lines = ["---", yaml.safe_dump(meta, default_flow_style=False, sort_keys=False).strip(), "---"]
    if node.title:
        lines += [f"# {node.title}", ""]
    if node.body:
        lines += [node.body, ""]
    if node.edges:
        lines += ["## Next"]
        for e in node.edges:
            if e.is_conditional():
                lines.append(f"- {e.label} -> [[{e.target}]]")
            else:
                lines.append(f"- next -> [[{e.target}]]")
    return "\n".join(lines).rstrip() + "\n"


def load_plan(plan_dir: str | Path) -> PlanGraph:
    """Read every ``*.md`` in a plan vault directory into a PlanGraph.

    Files whose names start with ``_`` or named README are documentation, not
    nodes. Node ids are file stems.
    """
    plan_path = Path(plan_dir)
    if not plan_path.is_dir():
        raise FileNotFoundError(f"plan vault not found: {plan_path}")

    nodes: dict[str, PlanNode] = {}
    for md_file in sorted(plan_path.glob("*.md")):
        if md_file.name.startswith("_") or md_file.stem.lower() == "readme":
            continue
        nodes[md_file.stem] = parse_node(md_file.stem, md_file.read_text(encoding="utf-8"))

    return PlanGraph(nodes)


def save_plan(graph: PlanGraph, plan_dir: str | Path) -> Path:
    """Write a PlanGraph out as a plan vault (one file per node).

    The start node is marked ``type: start`` on disk — in a plan with a cycle
    back to the first node, entry cannot be inferred from link structure alone.
    """
    plan_path = Path(plan_dir)
    plan_path.mkdir(parents=True, exist_ok=True)
    for node in graph.nodes.values():
        if node.id == graph.start and node.type == "step":
            node.type = "start"
        (plan_path / f"{node.id}.md").write_text(render_node(node), encoding="utf-8")
    return plan_path


def update_status(plan_dir: str | Path, node_id: str, status: str) -> None:
    """Rewrite one node file's ``status:`` frontmatter — the resume marker."""
    node_file = Path(plan_dir) / f"{node_id}.md"
    if not node_file.is_file():
        return
    node = parse_node(node_id, node_file.read_text(encoding="utf-8"))
    node.status = status
    node_file.write_text(render_node(node), encoding="utf-8")


# --- LLM-emitted plans ---------------------------------------------------------

_SECTION_RE = re.compile(r"^##\s+([a-zA-Z0-9][a-zA-Z0-9 _-]*?)\s*$", re.MULTILINE)


def parse_plan_document(text: str) -> PlanGraph:
    """One LLM-emitted document (``## node-id`` sections) → a PlanGraph.

    The first section is the start node. Section bodies use the same edge
    format as node files, with or without an explicit ``## Next`` heading —
    for a single flat document, any edge-shaped list line counts.
    """
    if not text or not text.strip():
        raise ValueError("empty plan document")

    matches = list(_SECTION_RE.finditer(text))
    if not matches:
        raise ValueError("no plan sections found (expected `## node-id` headings)")

    nodes: dict[str, PlanNode] = {}
    start: Optional[str] = None

    for i, m in enumerate(matches):
        node_id = re.sub(r"[^a-z0-9-]+", "-", m.group(1).strip().lower()).strip("-")
        if not node_id:
            continue
        section_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        section = text[m.end():section_end]

        body_lines: List[str] = []
        edges: List[Edge] = []
        for line in section.split("\n"):
            if _NEXT_HEADING_RE.match(line.strip()):
                continue
            edge_match = _EDGE_RE.match(line)
            if edge_match:
                label = (edge_match.group(1) or "").strip()
                target = re.sub(
                    r"[^a-z0-9-]+", "-", edge_match.group(2).strip().lower()
                ).strip("-")
                edges.append(Edge(label=label, target=target))
            else:
                body_lines.append(line)

        nodes[node_id] = PlanNode(
            id=node_id, body="\n".join(body_lines).strip(), edges=edges
        )
        if start is None:
            start = node_id

    if not nodes:
        raise ValueError("plan document produced no nodes")

    return PlanGraph(nodes, start=start)


def path_graph_from_steps(steps) -> PlanGraph:
    """Linear Step list → path graph (the degradation target for invalid LLM plans)."""
    nodes: dict[str, PlanNode] = {}
    ids = [f"step-{s.id}" for s in steps]
    for i, step in enumerate(steps):
        edges = [Edge(label="next", target=ids[i + 1])] if i + 1 < len(ids) else []
        nodes[ids[i]] = PlanNode(id=ids[i], body=step.description, edges=edges)
    return PlanGraph(nodes, start=ids[0] if ids else None)
