"""The tool registry — consumers register their tools; the engine reads them here.

The framework ships with an EMPTY registry (plus one trivial demo tool you may
register). A consumer defines tools with LangChain's ``@tool`` decorator and a
Pydantic ``*Input`` schema, then registers them once at startup::

    from startr_team.tools import register_tools
    register_tools(my_tool, my_other_tool)

The engine converts registered tools to NLT ToolSpecs lazily (and re-converts
when the registry changes), so registration order and timing stay flexible.
"""

from collections.abc import Mapping
from typing import Any, List, Optional

from langchain_core.tools import BaseTool, tool

_TOOLS: dict[str, BaseTool] = {}
_SPECS_CACHE: Optional[list] = None  # invalidated on registry change


def register_tools(*tools_to_add: BaseTool) -> None:
    """Add tools to the registry (idempotent by tool name)."""
    global _SPECS_CACHE
    for t in tools_to_add:
        _TOOLS[t.name] = t
    _SPECS_CACHE = None


def set_tools(tools_to_set) -> None:
    """Replace the whole registry (useful in tests)."""
    global _SPECS_CACHE
    _TOOLS.clear()
    for t in tools_to_set:
        _TOOLS[t.name] = t
    _SPECS_CACHE = None


def all_tools() -> tuple[BaseTool, ...]:
    return tuple(_TOOLS.values())


def iter_tools() -> tuple[BaseTool, ...]:
    return all_tools()


def get_tool(name: str) -> BaseTool | None:
    return _TOOLS.get(name)


def tool_specs(names: Optional[List[str]] = None) -> list:
    """Registered tools as NLT ToolSpecs, optionally scoped to ``names``.

    A graph plan node's ``tools:`` frontmatter passes ``names`` so the NLT
    YES/NO grid at that node only offers the listed tools — shorter grids,
    better selection accuracy on small models.
    """
    global _SPECS_CACHE
    from nlt.integrations.langchain import from_langchain_tools

    if _SPECS_CACHE is None:
        _SPECS_CACHE = from_langchain_tools(list(_TOOLS.values()))
    if names is None:
        return list(_SPECS_CACHE)
    wanted = set(names)
    return [s for s in _SPECS_CACHE if s.name in wanted]


def invoke_tool(tool_obj: BaseTool, args: Mapping[str, Any]) -> Any:
    if hasattr(tool_obj, "invoke"):
        return tool_obj.invoke(args)
    if hasattr(tool_obj, "run"):
        return tool_obj.run(args)
    if callable(tool_obj):
        try:
            return tool_obj(**args)  # type: ignore[misc]
        except TypeError:
            return tool_obj(args)  # type: ignore[misc]
    raise TypeError(f"Tool {getattr(tool_obj, 'name', tool_obj)} is not callable.")


def call_tool(name: str, args: Mapping[str, Any]) -> Any:
    tool_obj = get_tool(name)
    if tool_obj is None:
        raise KeyError(f"Unknown tool: {name}")
    return invoke_tool(tool_obj, args)


# --- Demo tool ---------------------------------------------------------------
# The one tool the framework ships, so `hello_agent` runs out of the box.
# It is NOT auto-registered; examples call register_tools(todays_date).


@tool
def todays_date() -> str:
    """Return today's date, for when the request needs the current date."""
    from datetime import datetime

    return datetime.now().strftime("%A, %B %d, %Y")
