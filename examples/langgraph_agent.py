"""Example custom adapter: a LangGraph tool-calling agent.

    fittingroom run --adapter custom --agent examples/langgraph_agent.py:run \
        --agent-python /path/to/env-with-langgraph/bin/python \
        --model claude-haiku-5-5 --agent-option provider=anthropic ...

How tool calls are captured: the graph is run with `graph.stream(..., stream_mode="updates")`.
Every update from the "agent" node carries the AIMessage the model produced; its `tool_calls` are
recorded with `ctx.record_call(name, args, step)`, where step = the model turn (0 = first turn,
before any tool result came back). The "tools" node executes stub tools only (AgentCatalog.call),
so nothing real ever runs. Hitting the recursion limit is reported as "turn_limit".

(An alternative is a LangChain callback handler with `on_tool_start`; the stream is used here because
it also gives the turn index and the calls the model made in parallel.)

Needs: pip install langgraph langchain-core  (+ langchain-anthropic or langchain-openai for real models)
"""
from __future__ import annotations


def build_tools(catalog):
    """LangChain tools for the catalog: one `load_skill` tool plus one tool per MCP tool definition."""
    from langchain_core.tools import StructuredTool

    tools = []
    if catalog.skills:
        spec = catalog.skill_tool()

        def load_skill(name: str) -> str:
            return catalog.call("load_skill", {"name": name})

        tools.append(StructuredTool.from_function(load_skill, name=spec["name"],
                                                  description=spec["description"] + "\n\n" + catalog.skill_listing()))
    for t in catalog.tools:
        def make(fn_name):
            def stub(**kwargs) -> str:
                return catalog.call(fn_name, kwargs)
            return stub
        schema = dict(t.input_schema)
        schema.setdefault("type", "object")
        schema.setdefault("properties", {})
        tools.append(StructuredTool.from_function(make(t.function_name), name=t.function_name,
                                                  description=t.description or t.name, args_schema=schema))
    return tools


def build_graph(model, tools):
    """A minimal ReAct-style graph: agent -> (tools -> agent)* -> END."""
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.prebuilt import ToolNode, tools_condition

    bound = model.bind_tools(tools) if tools else model

    def agent(state: MessagesState):
        return {"messages": [bound.invoke(state["messages"])]}

    g = StateGraph(MessagesState)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(tools))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", tools_condition)
    g.add_edge("tools", "agent")
    return g.compile()


def capture(graph, request, ctx, max_steps):
    """Stream the graph and record every tool call the model makes. Returns the termination."""
    from langgraph.errors import GraphRecursionError

    turn = 0
    try:
        for update in graph.stream({"messages": [("user", request)]}, stream_mode="updates",
                                   config={"recursion_limit": 2 * max_steps + 1}):
            for node, payload in update.items():
                if node != "agent" or not payload:
                    continue
                for msg in payload.get("messages", []):
                    for tc in getattr(msg, "tool_calls", None) or []:
                        ctx.record_call(tc["name"], tc.get("args") or {}, step=turn)
                    usage = getattr(msg, "usage_metadata", None)
                    if usage:
                        ctx.add_usage(dict(usage), (getattr(msg, "response_metadata", None) or {}).get("model_name"))
                turn += 1
    except GraphRecursionError:
        return "turn_limit"
    return "completed"


def make_model(ctx):
    provider = ctx.options.get("provider", "anthropic")
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=ctx.model or "claude-haiku-5-5", max_tokens=1024)
    if provider == "openai":
        from langchain_openai import ChatOpenAI
        return ChatOpenAI(model=ctx.model)
    raise ValueError("unknown provider %r (use --agent-option provider=anthropic|openai)" % provider)


def run(request, catalog, ctx, model=None):
    """fittingroom entry point. `model` can be injected (tests use a scripted fake model)."""
    tools = build_tools(catalog)
    graph = build_graph(model or make_model(ctx), tools)
    term = capture(graph, request, ctx, ctx.max_steps)
    return {"termination": term}
