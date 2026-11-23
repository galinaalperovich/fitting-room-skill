"""Adapters turn one (request, installed catalog) into a raw event log and a normalised Trace."""
from .base import Adapter, Call, Trace  # noqa: F401
from .claude_code import ClaudeCodeAdapter
from .codex import CodexAdapter
from .custom import CustomAdapter, MockAdapter

ADAPTERS = {"claude-code": ClaudeCodeAdapter, "codex": CodexAdapter, "custom": CustomAdapter, "mock": MockAdapter}


def build_index(catalog) -> dict:
    """Name-resolution tables built from the FULL catalog, so calls to components that were not
    installed in a condition still resolve to their ids."""
    from ..agent_api import AgentCatalog
    from .claude_code import build_index as claude_index
    idx = claude_index(catalog)
    idx["resolver"] = AgentCatalog(catalog.to_job_dict())
    idx["skills"] = {s.name for s in catalog.skills}
    return idx
