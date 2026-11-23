"""Example custom adapter: a plain tool-use loop on the Claude Messages API (Anthropic Python SDK).

    fittingroom run --adapter custom --agent examples/anthropic_agent.py:run \
        --model claude-haiku-5-5 --allow-paid --max-spend-usd 2 ...

Billed per token on your API key: use --allow-paid and a cap. The catalog is exposed as tools
(load_skill + one tool per MCP definition) and the skill listing goes in the system prompt, as
Claude Code does. Every tool_use block is recorded with the loop iteration as its step; tool results
are stubs from AgentCatalog.call, so nothing real runs. Usage is reported, and fittingroom prices it.

No server-side `fallbacks`: a fallback would let a different model answer some requests, which
would mix two models in one measured configuration. A refusal is recorded as it happened.

Needs: pip install anthropic
"""
from __future__ import annotations


def run(request, catalog, ctx, client=None):
    if client is None:
        import anthropic
        client = anthropic.Anthropic()  # credentials from ANTHROPIC_API_KEY or an `ant auth login` profile
    model = ctx.model or "claude-opus-5-5"
    tools = catalog.anthropic_tools()
    system = "You are a helpful assistant working in the user's project folder.\n\n" + catalog.skill_listing()
    messages = [{"role": "user", "content": request}]
    for step in range(ctx.max_steps):
        kwargs = dict(model=model, max_tokens=16000, system=system, messages=messages)
        if tools:
            kwargs["tools"] = tools
        response = client.messages.create(**kwargs)
        u = response.usage
        ctx.add_usage({"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                       "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0,
                       "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0}, response.model)
        calls = [b for b in response.content if b.type == "tool_use"]
        for b in calls:
            ctx.record_call(b.name, dict(b.input or {}), step=step)
        if response.stop_reason != "tool_use" or not calls:
            return {"termination": "completed", "info": {"stop_reason": response.stop_reason}}
        # keep the assistant turn unchanged (thinking blocks included), then all results in ONE user message
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": b.id, "content": catalog.call(b.name, dict(b.input or {}))} for b in calls]})
    return {"termination": "turn_limit"}
