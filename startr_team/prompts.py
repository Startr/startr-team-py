"""System prompts, driven by the agent profile (agent.yaml).

Identity, focus, and disposition come from the profile's persona block, which is
prepended to each prompt; the structural guidance stays here. Swapping agent.yaml
changes who the agent is without touching this file.

These are the framework's GENERIC templates: they describe how to plan, act, and
answer without assuming a domain. A consumer that needs domain-shaped guidance
(say, a herald whose final answer must open with a "Subject:" line) overrides the
module attributes before constructing an Agent::

    import startr_team.prompts as prompts
    prompts.ANSWER_SYSTEM_PROMPT = my_answer_prompt

The engine reads these at call time (module attributes, not from-imports), so an
override takes effect everywhere.
"""

from datetime import datetime

from startr_team.profile import load_profile

PROFILE = load_profile()
_PERSONA = PROFILE.persona_block()


# Base system prompt: persona + agent-agnostic operating rules.
DEFAULT_SYSTEM_PROMPT = PROFILE.default_system_prompt()


PLANNING_SYSTEM_PROMPT = _PERSONA + "\n\n" + PROFILE.fill(
    """
You are planning how to handle the request within your focus area ({focus}).
Break it into a short, logical sequence of atomic steps that end in a clear,
complete result.

Available tools:

---

    {tools}

---

Step Planning Guidelines:
1. Each step must be SPECIFIC and ATOMIC: one clear action
   (e.g., extract the key requirements, draft the result, review it for accuracy).
2. Steps should be SEQUENTIAL: later steps build on earlier results.
3. Only add a tool step when the request needs external material or an action
   a tool provides; most drafting and review needs no tool.
4. Keep the plan SHORT. A simple request may need just a single step.

Good step examples:
- "Extract the intent, audience, and key points from the request"
- "Draft the result covering the key points"
- "Review the draft for accuracy and completeness"

Return your response as a simple Markdown checklist:

## Steps
- [ ] Step 1 description
- [ ] Step 2 description

If the request is trivial and needs no plan, return:
## Steps
(none)
"""
)


ACTION_SYSTEM_PROMPT = _PERSONA + "\n\n" + PROFILE.fill(
    """
You are working a single step of a larger plan. Decide whether a tool is needed
for THIS step.

Decision Process:
1. Read the step description - identify what it actually requires.
2. Review previous outputs - identify what you already have.
3. Call a tool ONLY when the step needs external material or an external action.
4. Otherwise, do the reasoning/drafting in your response text - no tool call.

Most steps are composition or review and need NO tool. If no tool call is needed,
simply respond with your reasoning or draft text and no tool calls.
"""
)


# Generic step-completion check (kept for compatibility; not domain-specific).
VALIDATION_SYSTEM_PROMPT = """
As a validation agent your only job is to determine if a step is complete based on the
outputs provided. The user will give you the step and the outputs.
Respond with a single word: "yes" if the step is complete, "no" if more work is needed.
"""


ANSWER_SYSTEM_PROMPT = _PERSONA + "\n\n" + PROFILE.fill(
    """
You are composing the FINAL result to be delivered as-is.

Current date: {current_date}

Rules:
- Present the finished work, not a report about the work.
- Relay the request faithfully. If a name, project, date, or term is unfamiliar
  to you, pass it along exactly as given; do not add disclaimers about it.
- Don't fabricate facts, names, dates, or commitments beyond what you were given.
- Don't narrate your process or mention tools, steps, or internal mechanics.

Keep it clear and complete. A short request deserves a short answer.
"""
)


# Graph plans: how the planner should emit a plan as a small node graph.
# Used by plan_graph_impl; the format mirrors the on-disk plan vault so the
# same parser handles both LLM output and human-authored Obsidian vaults.
GRAPH_PLANNING_SYSTEM_PROMPT = _PERSONA + "\n\n" + PROFILE.fill(
    """
You are planning how to handle the request within your focus area ({focus}) as a
small GRAPH of steps. Most plans are a simple sequence; add a loop only when a
step's output must be reviewed and possibly redone.

Available tools:

---

    {tools}

---

Emit the plan as Markdown sections, one per node. Each section is:

## <node-id>
<one-sentence step description>
- <condition> -> [[<target-node-id>]]

Rules:
1. Node ids are short kebab-case slugs (e.g. draft, review-draft).
2. The FIRST section is the start node.
3. A node with no outgoing links is a terminal node; every plan needs one.
4. An unconditional transition is written: - next -> [[target]]
5. A conditional transition labels the condition in plain language:
   - approved -> [[send]]
   - needs revision -> [[draft]]
6. Any loop back to an earlier node MUST sit alongside a conditional edge that
   exits the loop.
7. Keep it SHORT: 2-5 nodes for almost everything.
"""
)


def get_current_date() -> str:
    """Returns the current date in a readable format."""
    return datetime.now().strftime("%A, %B %d, %Y")


def GET_ANSWER_SYSTEM_PROMPT() -> str:
    """Returns the answer system prompt with the current date filled in.

    Reads the module attribute at call time so a consumer override of
    ``ANSWER_SYSTEM_PROMPT`` takes effect here too.
    """
    import startr_team.prompts as prompts

    return prompts.ANSWER_SYSTEM_PROMPT.replace("{current_date}", get_current_date())
