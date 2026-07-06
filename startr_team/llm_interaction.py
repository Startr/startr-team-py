"""The engine's three LLM phases: plan steps, plan next actions, generate answer.

Tool selection is NLT-first: plan_next_actions asks nlt-py's YES/NO grid which
registered tools (if any) a step needs, instead of binding JSON schemas. The
LangChain bind_tools path remains available through model.call_llm(tools=...)
for consumers who prefer structured calling.

Prompts are read as module attributes (``prompts.ACTION_SYSTEM_PROMPT``) at call
time so consumer overrides take effect without re-imports.
"""

from typing import List, Optional
from langchain_core.messages import AIMessage

from startr_team.model import call_llm
from startr_team.utils import no, indent_multiline, format_for_template
from startr_team.utils.ui import show_progress, Colors
from startr_team import prompts
from startr_team import tools as tool_registry
from startr_team.steps import Step
from nlt import NLTConfig, select_tools
from startr_team.utils.logger import Logger
from startr_team.vault import Vault
from startr_team.utils.agent_helpers import (
    extract_content,
    parse_markdown_checklist,
)
import tempfile
import subprocess
import os


def _edit_text_in_editor(text: str, title: str = "Edit") -> str:
    """Open text in system editor for editing."""
    editor = os.environ.get("EDITOR", os.environ.get("VISUAL", "nano"))

    with tempfile.NamedTemporaryFile(mode="w+", suffix=".txt", delete=False) as tf:
        tf.write(f"# {title}\n# Save and close this file when done editing\n\n")
        tf.write(text)
        tf.flush()
        temp_path = tf.name

    try:
        subprocess.run([editor, temp_path], check=True)

        with open(temp_path, "r") as f:
            lines = f.readlines()
            # Remove comment lines at the top
            content_lines = [line for line in lines if not line.strip().startswith("#")]
            return "".join(content_lines).strip()
    finally:
        os.unlink(temp_path)


def _review_and_edit_prompt(
    prompt: str,
    system_prompt: str,
    operation_name: str,
    logger: Logger,
) -> tuple[str, str]:
    """Allow user to review and optionally edit prompts before submission."""

    logger.ui.print_prompt_preview(system_prompt, prompt, operation_name)

    while True:
        print(f"{Colors.BOLD}Options:{Colors.ENDC}")
        print(f"  {Colors.GREEN}[s]{Colors.ENDC} Submit as-is")
        print(f"  {Colors.YELLOW}[e]{Colors.ENDC} Edit user prompt")
        print(f"  {Colors.YELLOW}[E]{Colors.ENDC} Edit system prompt")
        print(f"  {Colors.CYAN}[v]{Colors.ENDC} View full prompts")
        print(f"  {Colors.RED}[c]{Colors.ENDC} Cancel (skip this LLM call)\n")

        choice = logger.ui.prompt_for_input("Your choice", "s").lower()

        if choice == "s" or choice == "":
            print(f"{Colors.GREEN}✓ Submitting prompt...{Colors.ENDC}\n")
            return prompt, system_prompt

        elif choice == "e":
            print(f"{Colors.YELLOW}Opening editor for user prompt...{Colors.ENDC}")
            try:
                edited_prompt = _edit_text_in_editor(prompt, "Edit User Prompt")
                if edited_prompt:
                    prompt = edited_prompt
                    print(f"{Colors.GREEN}✓ User prompt updated{Colors.ENDC}\n")
                    logger.ui.print_prompt_preview(
                        system_prompt, prompt, operation_name
                    )
                else:
                    print(f"{Colors.YELLOW}⚠ No changes made{Colors.ENDC}\n")
            except Exception as e:
                print(f"{Colors.RED}✗ Error editing: {e}{Colors.ENDC}\n")

        elif choice == "E":
            print(f"{Colors.YELLOW}Opening editor for system prompt...{Colors.ENDC}")
            try:
                edited_system = _edit_text_in_editor(
                    system_prompt, "Edit System Prompt"
                )
                if edited_system:
                    system_prompt = edited_system
                    print(f"{Colors.GREEN}✓ System prompt updated{Colors.ENDC}\n")
                    logger.ui.print_prompt_preview(
                        system_prompt, prompt, operation_name
                    )
                else:
                    print(f"{Colors.YELLOW}⚠ No changes made{Colors.ENDC}\n")
            except Exception as e:
                print(f"{Colors.RED}✗ Error editing: {e}{Colors.ENDC}\n")

        elif choice == "v":
            print(f"\n{Colors.BOLD}{Colors.CYAN}{'='*80}{Colors.ENDC}")
            print(f"{Colors.BOLD}FULL SYSTEM PROMPT:{Colors.ENDC}\n")
            print(f"{system_prompt}\n")
            print(f"{Colors.BOLD}{Colors.CYAN}{'='*80}{Colors.ENDC}")
            print(f"{Colors.BOLD}FULL USER PROMPT:{Colors.ENDC}\n")
            print(f"{prompt}\n")
            print(f"{Colors.BOLD}{Colors.CYAN}{'='*80}{Colors.ENDC}\n")

        elif choice == "c":
            if logger.ui.confirm(
                "Are you sure you want to cancel this LLM call?", default=False
            ):
                print(f"{Colors.RED}✗ LLM call cancelled{Colors.ENDC}\n")
                return None, None
            else:
                print()

        else:
            print(f"{Colors.RED}Invalid choice. Please try again.{Colors.ENDC}\n")


def call_llm_safe(
    prompt: str,
    system_prompt: str,
    logger: Logger,
    debug: bool,
    verbose: bool,
    tools=None,
    error_msg: str = "LLM call failed",
    operation_name: str = "LLM call",
    vault: Optional[Vault] = None,
    role: Optional[str] = None,
):
    """Call LLM with error handling and logging."""

    # Interactive prompt review in debug mode
    if debug:
        prompt, system_prompt = _review_and_edit_prompt(
            prompt, system_prompt, operation_name, logger
        )

        # User cancelled
        if prompt is None or system_prompt is None:
            logger._log(f"[DEBUG] {operation_name} - CANCELLED BY USER")
            return None

        logger._log(f"\n{'='*60}\n[DEBUG] {operation_name} - SUBMITTING")

    should_record = vault is not None and (debug or verbose)
    metadata = {
        "operation": operation_name,
        "tools_bound": [getattr(t, "name", "unknown") for t in (tools or [])],
        "verbose": verbose,
        "debug": debug,
        "role": role,
    }

    try:
        response = call_llm(
            prompt,
            system_prompt=system_prompt,
            tools=tools,
            verbose=verbose or debug,
            role=role,
        )

        if debug and response:
            content = extract_content(response)
            logger._log(f"[RESPONSE]\n{content}...")
            if hasattr(response, "tool_calls") and response.tool_calls:
                logger._log(f"[TOOL CALLS] {len(response.tool_calls)} call(s)")
            logger._log(f"{'='*60}\n")

        if response and hasattr(response, "response_metadata"):
            metadata["response_metadata"] = response.response_metadata

        if should_record:
            vault.save_llm_transcript(
                operation_name=operation_name,
                prompt=prompt,
                system_prompt=system_prompt,
                response=response,
                metadata=metadata,
            )

        return response
    except Exception as e:
        logger._log(f"{error_msg}: {e}")
        if should_record:
            error_metadata = {**metadata, "error": str(e)}
            vault.save_llm_transcript(
                operation_name=f"{operation_name} (error)",
                prompt=prompt,
                system_prompt=system_prompt,
                response=str(e),
                metadata=error_metadata,
            )
        return None


def _tool_descriptions() -> str:
    return "\n\n".join(
        [
            f"- {t.name}:\n  {indent_multiline(t.description, 2)}"
            for t in tool_registry.all_tools()
        ]
    ) or "(no tools registered)"


def plan_steps_impl(
    query: str,
    logger: Logger,
    debug: bool,
    verbose: bool,
    vault: Optional[Vault] = None,
) -> List[Step]:
    @show_progress("Planning steps...", "Steps planned", enabled=not debug)
    def _impl():
        prompt = f"""
        Request: "{query}",

        **Note:** Only return the atomic steps as a markdown checklist.
        Each step should be a clear, actionable step that can be
        completed using the available tools or direct drafting.
        """
        # Use format_for_template to auto-detect indentation
        system_prompt = format_for_template(
            prompts.PLANNING_SYSTEM_PROMPT, tools=_tool_descriptions()
        )

        response = call_llm_safe(
            prompt,
            system_prompt,
            logger,
            debug,
            verbose,
            error_msg="Planning failed",
            operation_name="Step Planning",
            vault=vault,
            role="planning",
        )
        steps = []
        if response:
            steps = parse_markdown_checklist(extract_content(response))

        if no(response) or no(steps):
            # Retry once with a clarified prompt
            retry_prompt = f"""
            The request may contain typos or be ambiguous.
            Restate it as a clear task: what to produce, for whom, and in what shape.

            Then produce a Markdown checklist with 2-5 atomic steps that end in a
            clear, complete result.

            ```
                - [ ] step 1
                - [ ] step 2
                - [ ] step 3
            ```

            Original request: "{query}"
            """
            response = call_llm_safe(
                retry_prompt,
                system_prompt,
                logger,
                debug,
                verbose,
                error_msg="Planning retry failed",
                operation_name="Step Planning (Retry)",
                vault=vault,
                role="planning",
            )
            steps = (
                parse_markdown_checklist(extract_content(response)) if response else []
            )

            if not steps:
                steps = [Step(id=1, description=query, done=False)]

        step_dicts = [step.dict() for step in steps]
        logger.log_step_list(step_dicts)
        return steps

    return _impl()


def _make_nlt_callable(logger: Logger, debug: bool, verbose: bool, vault: Optional[Vault], role: str):
    """Adapt our call_llm into an nlt LLMCallable: (user, system) -> str.

    NLT selects tools from a plain-text YES/NO grid, so no tools are bound here
    (that is the whole point — we stop serializing JSON schemas every step).
    """

    def _call(user_prompt: str, system_prompt: str) -> str:
        response = call_llm_safe(
            user_prompt,
            system_prompt,
            logger,
            debug,
            verbose,
            tools=None,
            error_msg="NLT tool selection failed",
            operation_name="Action Tool Selection (NLT)",
            vault=vault,
            role=role,
        )
        return extract_content(response) if response else ""

    return _call


def plan_next_actions_impl(
    step_desc: str,
    logger: Logger,
    debug: bool,
    verbose: bool,
    last_outputs: str = "",
    vault: Optional[Vault] = None,
    tool_names: Optional[List[str]] = None,
    role: str = "action",
) -> AIMessage:
    """Step execution: NLT picks a tool OR the step's output is drafted directly.

    ``tool_names`` scopes the NLT grid (a graph plan node's ``tools:``
    frontmatter); ``role`` routes the LLM calls through per-role config
    (a node's ``role:`` frontmatter).
    """

    @show_progress("Thinking...", "", enabled=not debug)
    def _impl():
        # 1. Natural Language Tools: decide which tool(s), if any, this step needs.
        #    (Replaces LangChain structured/JSON function-calling — see nlt-py.)
        selected = []
        specs = tool_registry.tool_specs(tool_names)
        if specs:
            nlt_call = _make_nlt_callable(logger, debug, verbose, vault, role)
            selected = select_tools(
                user_message=step_desc,
                tools=specs,
                call_llm=nlt_call,
                config=NLTConfig(max_tools_per_turn=2),
                context=(f"Prior step outputs:\n{last_outputs}" if last_outputs else ""),
            )

        if selected:
            tool_calls = [
                {
                    "name": s.name,
                    "args": s.args or {},
                    "id": f"nlt-{i}",
                    "type": "tool_call",
                }
                for i, s in enumerate(selected)
            ]
            return AIMessage(content="", tool_calls=tool_calls)

        # 2. No tool needed → produce the step's work product directly.
        #    plan_next_actions does double duty: select a tool OR draft the step
        #    output. NLT only handles selection, so the drafting path stays here.
        prompt = f"""
        We are working on: "{step_desc}".

        Last tool outputs:
        ```
        {indent_multiline(last_outputs, 8)}
        ```

        No external tool is needed for this step. Do the work directly and return the result.
        """
        response = call_llm_safe(
            prompt,
            prompts.ACTION_SYSTEM_PROMPT,
            logger,
            debug,
            verbose,
            tools=None,
            error_msg="plan_next_actions failed",
            operation_name="Action Content",
            vault=vault,
            role=role,
        )
        return response if response else AIMessage(content="Failed to get actions.")

    return _impl()


def generate_answer_impl(
    query: str,
    step_outputs: list,
    logger: Logger,
    debug: bool,
    verbose: bool,
    vault: Optional[Vault] = None,
) -> str:
    """Generate the final answer based on collected data."""

    @show_progress("Generating answer...", "Answer ready", enabled=not debug)
    def _impl():
        all_results = (
            "\n\n".join(step_outputs) if step_outputs else "No data was collected."
        )
        answer_prompt = f"""
        Original user query: "{query}"

        Data and results collected from tools:
        {indent_multiline(all_results, 8)}

        Based on the request and any collected material above, compose the final result.
        Output only the finished work — no process narration, no internal mechanics.
        """
        response = call_llm_safe(
            answer_prompt,
            prompts.GET_ANSWER_SYSTEM_PROMPT(),
            logger,
            debug,
            verbose,
            error_msg="Answer generation failed, using fallback",
            operation_name="Answer Generation",
            vault=vault,
            role="answer",
        )
        if response:
            content = extract_content(response)
            if content:
                return content

        fallback = [
            "# Summary",
            "",
            f"**Query:** {query}",
            f"**Outputs Collected:** {len(step_outputs)}",
            "",
            "## Key Outputs",
            "",
        ]
        fallback.extend([f"- {o[:200]}..." for o in step_outputs[-5:]])
        return "\n".join(fallback)

    return _impl()


def plan_graph_impl(
    query: str,
    logger: Logger,
    debug: bool,
    verbose: bool,
    vault: Optional[Vault] = None,
):
    """Ask the LLM for a graph plan; degrade to a linear path graph on failure.

    Returns a PlanGraph. The LLM emits the same Markdown node format the plan
    vault parser reads (## node-id sections with [[wikilink]] edges); if parsing
    or validation fails, plan_steps_impl's linear checklist becomes a path
    graph — today's behavior, never worse.
    """
    from startr_team.plans.graph import PlanGraph, PlanValidationError
    from startr_team.plans.markdown_io import parse_plan_document, path_graph_from_steps

    @show_progress("Planning (graph)...", "Plan ready", enabled=not debug)
    def _impl():
        system_prompt = format_for_template(
            prompts.GRAPH_PLANNING_SYSTEM_PROMPT, tools=_tool_descriptions()
        )
        prompt = f"""
        Request: "{query}"

        Emit the plan graph now, following the node format exactly.
        """
        response = call_llm_safe(
            prompt,
            system_prompt,
            logger,
            debug,
            verbose,
            error_msg="Graph planning failed",
            operation_name="Graph Planning",
            vault=vault,
            role="planning",
        )

        if response:
            try:
                graph = parse_plan_document(extract_content(response))
                graph.validate()
                return graph
            except (PlanValidationError, ValueError) as e:
                logger._log(f"Graph plan invalid ({e}); falling back to a linear plan.")

        # Fallback: linear checklist → path graph (today's behavior).
        steps = plan_steps_impl(query, logger, debug, verbose, vault=vault)
        return path_graph_from_steps(steps)

    result = _impl()
    if not isinstance(result, PlanGraph):  # pragma: no cover — defensive
        result = path_graph_from_steps(
            plan_steps_impl(query, logger, debug, verbose, vault=vault)
        )
    return result
