import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sigma import timing
from sigma.cli import main


def test_a_restarted_transcribe_keeps_the_minutes_of_its_first_attempt():
    """Failures seen: the 2026-10-30 run lost its first 37 minutes when transcribe restarted, and review found a third pass
    counting the first twice. 10 + 5 + 5 minutes by hand."""
    m = {}
    timing.apply(m, "transcribe", "start", "2026-10-23T04:05:00+00:00")
    timing.apply(m, "transcribe", "end", "2026-10-23T04:15:00+00:00")
    timing.apply(m, "transcribe", "start", "2026-10-23T10:00:00+00:00")
    timing.apply(m, "transcribe", "end", "2026-10-23T10:05:00+00:00")
    assert m["timing"]["transcribe"]["seconds"] == 15 * 60
    timing.apply(m, "transcribe", "start", "2026-10-23T11:00:00+00:00")
    timing.apply(m, "transcribe", "end", "2026-10-23T11:05:00+00:00")
    assert m["timing"]["transcribe"]["seconds"] == 20 * 60


def test_event_log_leaves_a_failing_command_unchanged_and_two_writers_never_interleave(tmp_path, monkeypatch):
    """Stated rules: logging never changes a command's result; concurrent appends leave whole lines only."""
    argv = ["links", str(tmp_path / "no-such-run")]
    with pytest.raises(SystemExit) as plain:
        main(argv)  # SIGMA_NO_EVENTS is on here (conftest): the result without the log
    monkeypatch.delenv("SIGMA_NO_EVENTS")
    monkeypatch.setenv("SIGMA_EVENTS_DIR", str(tmp_path))
    with pytest.raises(SystemExit) as logged:
        main(argv)
    assert logged.value.code == plain.value.code and plain.value.code.startswith("[links] need ")
    (day,) = tmp_path.glob("*.jsonl")
    (line,) = [json.loads(x) for x in day.read_text().splitlines()]
    assert (line["step"], line["status"], line["err"]) == ("links", "fail", plain.value.code)

    code = "import sys; from sigma import events\nfor i in range(200): events.emit('t', n={'w': sys.argv[1], 'i': i}, warn='x' * 3000)"
    env = {**os.environ, "SIGMA_EVENTS_DIR": str(tmp_path / "two"), "PYTHONPATH": str(Path(__file__).parent.parent)}
    procs = [subprocess.Popen([sys.executable, "-c", code, w], env=env) for w in "ab"]
    assert [p.wait() for p in procs] == [0, 0]
    (two,) = (tmp_path / "two").glob("*.jsonl")
    rows = [json.loads(x) for x in two.read_text().splitlines()]  # a torn line would not parse
    assert sorted((r["n"]["w"], r["n"]["i"]) for r in rows) == sorted((w, i) for w in "ab" for i in range(200))
