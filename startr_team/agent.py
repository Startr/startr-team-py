"""The agent loop: plan the steps, work each step, compose the answer.

House style note: methods take ``this`` (not ``self``) and helpers narrate
(``save_the_artifact``, ``record_the_outcome``) — the code reads as natural
language. See the spec's "Readable code" page.
"""

import re
from typing import Callable, Optional

from startr_team.tools import get_tool
from startr_team.utils.logger import Logger
from startr_team.vault import Vault
from startr_team.utils.agent_helpers import (
    normalize_arg_value,
    format_output,
    bind_llm_call,
    guard_step_limit,
    finalize_run,
    extract_content,
)
from startr_team.utils import no
from startr_team.llm_interaction import (
    plan_steps_impl,
    plan_next_actions_impl,
    generate_answer_impl,
    plan_graph_impl,
)
from startr_team.utils.execution_helpers import (
    mark_step_done,
    detect_loop,
    execute_tool,
    confirm_action,
)


class RunState:
    """Mutable per-run state shared by the linear loop and the graph executor."""

    def __init__(this):
        this.total_steps = 0
        this.last_actions = []
        this.run_history = []  # outputs from all steps
        this.safety_stop = False
        this.safety_stop_reason = None
        this.artifact_counter = 1  # Counter for numbering artifacts


class Agent:
    def __init__(
        this,
        max_steps: int = 20,
        max_steps_per_step: int = 5,
        verbose: bool = False,
        debug: bool = False,
        logger: Logger = None,
        interactive: bool = False,
        fallback_tool_call: Optional[Callable[[str], Optional[dict]]] = None,
    ):
        """
        Args:
            fallback_tool_call: optional consumer hook. When the model claims it
                cannot use tools, the hook receives the step description and may
                return ``{"name": ..., "args": {...}}`` to run a tool anyway.
                The framework ships no default — domain repos know their tools.
        """
        this.logger = logger if logger else Logger(verbose=verbose)
        this.interactive = interactive
        this.max_steps = max_steps
        this.max_steps_per_step = max_steps_per_step
        this.vault = Vault()
        this.verbose = verbose
        this.debug = debug
        this.fallback_tool_call = fallback_tool_call

        class LLM:
            pass

        this.llm = LLM()
        this.llm.plan_steps = bind_llm_call(plan_steps_impl, this)
        this.llm.plan_next_actions = bind_llm_call(plan_next_actions_impl, this)
        this.llm.generate_answer = bind_llm_call(generate_answer_impl, this)
        this.llm.plan_graph = bind_llm_call(plan_graph_impl, this)

    def run(this, query: str):
        """
        Executes the main agent loop to process a user query.

        This method orchestrates the entire process of understanding a query,
        planning steps, executing tools to gather information, and synthesizing
        a final answer.

        Args:
            query (str): The user's natural language query.

        Returns:
            str: A comprehensive answer to the user's query.
        """
        # Display the user's query
        this.logger.log_user_query(query)

        # Create a directory for this run
        this.vault.create_run_dir(query)

        state = RunState()

        # 1. Decompose the user query into a list of steps.
        steps = this.llm.plan_steps(query)

        # If no steps were created, the query is likely simple enough to answer directly.
        if no(steps):
            return finalize_run(this, query, state.run_history)  # Early exit for simple queries

        # Save the initial task list to the vault
        this.vault.save_artifact(
            step_name="00_planning",
            artifact_name="task_list",
            content=f"# Task List\n\n{render_the_task_list(steps)}",
        )

        # 2. Planning refinement loop (skip if only one step)
        if this.interactive and len(steps) > 1:
            steps = this.refine_the_plan(query, steps)

        # 3. Loop through steps sequentially.
        for i, current_step in enumerate(steps):
            step_num = i + 1
            this.logger.log_step_start(current_step.description)
            this.work_step(current_step, step_num, state)
            if state.safety_stop:
                break

        reason = state.safety_stop_reason if state.safety_stop else None
        return finalize_run(this, query, state.run_history, reason=reason)

    def run_plan(this, plan, query: str = ""):
        """Execute a graph plan (a PlanGraph or a plan-vault directory path).

        See startr_team.plans.executor for the traversal semantics.
        """
        from startr_team.plans.executor import run_plan as run_the_plan

        return run_the_plan(this, plan, query)

    def refine_the_plan(this, query: str, steps):
        """Show the plan; let the operator approve it or describe changes."""
        revision_counter = 1
        while True:
            task_list_content = render_the_task_list(steps)
            this.logger.ui.print_info("\nPlanned steps:")
            for i, step in enumerate(steps):
                print(f"{i+1}. {step.description}")

            user_input = this.logger.ui.prompt_for_input(
                "\nDo you want to modify this plan? (y/n or describe changes)"
            )

            if user_input.lower() in ["n", "no", ""]:
                return steps

            if user_input.lower() in ["y", "yes"]:
                changes = this.logger.ui.prompt_for_input(
                    "Describe the changes you want to make to the plan"
                )
                if not changes.strip():
                    return steps
            else:
                # User provided direct changes
                changes = user_input

            refinement_prompt = f"""
            Original query: {query}
            Current plan:
            {task_list_content}

            User feedback: {changes}

            Please revise the plan based on the user's feedback.
            """
            revised_steps = this.llm.plan_steps(refinement_prompt)
            if not revised_steps:
                this.logger.ui.print_warning("Failed to revise plan, keeping current plan")
                return steps

            steps = revised_steps
            this.vault.save_artifact(
                step_name="00_planning",
                artifact_name=f"task_list_revision_{revision_counter}",
                content=(
                    f"# Revised Task List (Revision {revision_counter})\n\n"
                    f"{render_the_task_list(steps)}"
                ),
            )
            revision_counter += 1

    def work_step(
        this,
        current_step,
        step_num: int,
        state: RunState,
        tools_scope=None,
        role: str = "action",
    ):
        """Work a single step until it completes or budgets run out.

        This is the act phase both entry points share: ``run()`` walks a linear
        step list through it; the graph executor walks plan nodes through it,
        passing the node's ``tools:`` scope and ``role:`` override.
        """
        action_count = 0
        while action_count < this.max_steps_per_step:
            limit_hit, state.safety_stop_reason = guard_step_limit(
                this, state.total_steps, state.safety_stop_reason
            )
            if limit_hit:
                state.safety_stop = True
                return

            # Ask the LLM for the next action to take for the current step.
            # Pass ALL prior outputs (run_history), not just this step's slice,
            # so a later step (e.g. "review the draft") can actually see what
            # earlier steps produced.
            ai_message = this.llm.plan_next_actions(
                current_step.description,
                last_outputs="\n".join(state.run_history),
                tool_names=tools_scope,
                role=role,
            )

            # If no tool is called, the step is considered complete.
            if not ai_message.tool_calls:
                llm_step_output = extract_content(ai_message).strip()

                # The model sometimes claims it lacks tool permission instead of
                # working. A consumer-provided hook may map the step to a tool
                # call anyway (the framework ships no default).
                if (
                    llm_step_output
                    and indicates_tool_permission_issue(llm_step_output)
                    and this.fallback_tool_call
                ):
                    fallback_call = this.fallback_tool_call(current_step.description)
                    if fallback_call and this.run_the_tool_call(
                        fallback_call, current_step, step_num, state
                    ):
                        action_count += 1
                        continue

                cleaned_output = cleanup_llm_artifact_content(llm_step_output)
                if cleaned_output and is_meaningful_step_output(cleaned_output):
                    save_the_artifact(
                        this,
                        current_step,
                        step_num,
                        "llm_response",
                        cleaned_output,
                        state.artifact_counter,
                    )
                    state.artifact_counter += 1

                    output = format_output(
                        "llm_response",
                        {"step": current_step.description},
                        cleaned_output,
                    )
                    record_the_outcome(state.run_history, output)

                mark_step_done(current_step, this.logger)
                return

            # Process each tool call returned by the LLM.
            for tool_call in ai_message.tool_calls:
                limit_hit, state.safety_stop_reason = guard_step_limit(
                    this, state.total_steps, state.safety_stop_reason
                )
                if limit_hit:
                    state.safety_stop = True
                    return

                this.run_the_tool_call(tool_call, current_step, step_num, state)
                action_count += 1

    def run_the_tool_call(this, tool_call, current_step, step_num, state: RunState) -> bool:
        """Normalize, loop-guard, execute, and record one tool call.

        Returns True when the tool actually ran (successfully or not); False
        when the call was skipped as a detected repeat.
        """
        tool_name = tool_call["name"]
        initial_args = tool_call["args"]

        # Basic arg normalization: convert stringified lists to real lists
        optimized_args = {k: normalize_arg_value(v) for k, v in initial_args.items()}

        # Detect and prevent repetitive action loops.
        action_sig = f"{tool_name}:{optimized_args}"
        if detect_loop(state.last_actions, action_sig, this.logger):
            # Instead of stopping, warn the LLM and encourage replanning/adjusting
            warning = f"""
                SYSTEM WARNING: You are repeating the action {tool_name} with args {optimized_args}.
                This is a loop. You MUST change your approach or arguments."""
            record_the_outcome(state.run_history, warning)
            state.total_steps += 1
            return False

        # Execute the tool.
        tool_to_run = get_tool(tool_name)
        if tool_is_ready(tool_to_run) and user_confirms(tool_name, optimized_args):
            try:
                result = run_the_tool(tool_to_run, tool_name, optimized_args, this)
                log_the_result(this, optimized_args, result)
                save_the_artifact(
                    this, current_step, step_num, tool_name, result, state.artifact_counter
                )
                state.artifact_counter += 1

                output = format_output(tool_name, optimized_args, result)
                record_the_outcome(state.run_history, output)
            except Exception as error:
                handle_tool_error(this, tool_name, optimized_args, error, state.run_history)
        else:
            log_invalid_tool(this, tool_name)

        state.total_steps += 1
        return True


# --- HyperTalk-style Helper Functions ---


def tool_is_ready(tool):
    return tool is not None


def user_confirms(tool_name, args):
    return confirm_action(tool_name, str(args))


def run_the_tool(tool, name, args, agent):
    return execute_tool(
        tool,
        name,
        args,
        agent.logger,
        agent.debug,
    )


def log_the_result(agent, args, result):
    agent.logger.log_tool_run(args, result)


def save_the_artifact(agent, step, step_num, name, result, counter):
    agent.vault.save_artifact(
        step_name=f"{step_num:02d}_{step.description}",
        artifact_name=f"{counter:02d}_{name}",
        content=result,
    )


def record_the_outcome(run_history, output):
    run_history.append(output)


def render_the_task_list(steps) -> str:
    return "\n".join(f"{i+1}. {step.description}" for i, step in enumerate(steps))


def handle_tool_error(agent, tool_name, args, error, run_history):
    agent.logger._log(f"Tool execution failed: {error}")
    error_output = format_output(tool_name, args, error, is_error=True)
    run_history.append(error_output)


def log_invalid_tool(agent, tool_name):
    agent.logger._log(f"Invalid tool: {tool_name}")


def is_meaningful_step_output(text: str) -> bool:
    normalized = " ".join(text.lower().split())
    trivial_responses = {
        "done",
        "complete",
        "step complete",
        "no tool call needed",
        "no tool needed",
    }
    return normalized not in trivial_responses


def indicates_tool_permission_issue(text: str) -> bool:
    normalized = " ".join(text.lower().split())
    permission_markers = [
        "don't have permission",
        "do not have permission",
        "no permission",
        "can't access web search",
        "cannot access web search",
        "can't use tools in this session",
        "cannot use tools in this session",
    ]
    return any(marker in normalized for marker in permission_markers)


def cleanup_llm_artifact_content(text: str) -> str:
    if not text:
        return ""

    fenced_blocks = re.findall(r"```(?:[a-zA-Z0-9_+-]+)?\n(.*?)```", text, re.DOTALL)
    if fenced_blocks:
        largest_block = max(fenced_blocks, key=lambda block: len(block.strip()))
        return largest_block.strip()

    sections = [section.strip() for section in re.split(r"\n\s*---+\s*\n", text) if section.strip()]
    if sections:
        best_section = max(sections, key=len)
        return best_section.strip()

    return text.strip()
