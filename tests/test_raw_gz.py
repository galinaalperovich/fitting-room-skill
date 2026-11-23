"""Raw logs stored gzip-compressed (imported study runs) read the same as plain ones."""
import gzip

from conftest import FIX

from fittingroom.adapters.base import read_raw
from fittingroom.adapters.claude_code import parse_stream


def test_gz_raw_log_parses_like_plain(tmp_path):
    plain = FIX + "/claude_skill_turn_limit.jsonl"
    text = open(plain, encoding="utf-8").read()
    gz = tmp_path / "run.jsonl.gz"
    with gzip.open(gz, "wt", encoding="utf-8") as fh:
        fh.write(text)
    assert read_raw(str(gz)) == read_raw(plain)
    a, b = parse_stream(read_raw(plain)), parse_stream(read_raw(str(gz)))
    assert [(c.kind, c.name, c.line) for c in a.calls] == [(c.kind, c.name, c.line) for c in b.calls]


def test_identity_is_scrubbed_from_raw_logs(tmp_path, monkeypatch):
    import fittingroom.runner as runner
    monkeypatch.setattr(runner, "_IDENTITY", ["jane.doe@example.com", "Jane Doe", "jane.doe"])
    raw = tmp_path / "r.jsonl"
    raw.write_text('{"type":"assistant","text":"Reported by: jane.doe (Jane Doe, jane.doe@example.com)"}\n', encoding="utf-8")
    runner._scrub_raw(str(raw))
    text = raw.read_text(encoding="utf-8")
    assert "jane" not in text.lower() and text.count("<user>") == 3
