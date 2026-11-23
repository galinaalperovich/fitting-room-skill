"""Example custom adapter: a plain function-calling loop on the OpenAI Chat Completions API.

    fittingroom run --adapter custom --agent examples/openai_agent.py:run \
        --model <model id> --prices prices.json --allow-paid --max-spend-usd 2 ...

Billed per token: use --allow-paid and a cap, and give fittingroom a price for the model (--prices).
Same pattern as anthropic_agent.py: load_skill + one function per MCP tool, the skill listing in the
system message, stub results only, every tool call recorded with the loop iteration as its step.

Needs: pip install openai
"""
from __future__ import annotations

import json


def run(request, catalog, ctx, client=None):
    if client is None:
        from openai import OpenAI
        client = OpenAI()  # reads OPENAI_API_KEY
    if not ctx.model:
        raise ValueError("pass --model for the OpenAI example")
    tools = catalog.openai_tools()
    messages = [{"role": "system", "content": "You are a helpful assistant working in the user's project folder.\n\n" + catalog.skill_listing()},
                {"role": "user", "content": request}]
    for step in range(ctx.max_steps):
        kwargs = dict(model=ctx.model, messages=messages)
        if tools:
            kwargs["tools"] = tools
        resp = client.chat.completions.create(**kwargs)
        u = resp.usage
        cached = getattr(getattr(u, "prompt_tokens_details", None), "cached_tokens", 0) or 0
        ctx.add_usage({"input_tokens": u.prompt_tokens, "cached_input_tokens": cached, "output_tokens": u.completion_tokens}, resp.model)
        msg = resp.choices[0].message
        calls = msg.tool_calls or []
        for tc in calls:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except ValueError:
                args = {"_unparsed": tc.function.arguments}
            ctx.record_call(tc.function.name, args, step=step)
        if not calls:
            return {"termination": "completed", "info": {"finish_reason": resp.choices[0].finish_reason}}
        messages.append({"role": "assistant", "content": msg.content, "tool_calls": [
            {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}} for tc in calls]})
        for tc in calls:
            messages.append({"role": "tool", "tool_call_id": tc.id, "content": catalog.call(tc.function.name, {})})
    return {"termination": "turn_limit"}
