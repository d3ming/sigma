"""Transcription leaves no silent gaps: every episode without a transcript says why, and the default triage cap leaves a
run's episodes whole."""
import json


from sigma import fetch as fetch_mod, whisper
from sigma import cli
from sigma.cli import main
from sigma.triage import DEFAULT_TOP
from sigma.whisper import Budget

from tests.helpers import LONG, ep, make_run


# ---- transcription: no silent skips

def test_the_default_triage_cap_is_wide_and_every_gap_has_a_reason(monkeypatch, tmp_path):
    assert DEFAULT_TOP == 30
    got, real = {}, cli.transcribe_run
    monkeypatch.setattr(cli, "transcribe_run", lambda a: got.update(transcribe=a) or tmp_path / "x")
    main(["transcribe", "x"])
    assert (got["transcribe"].top, got["transcribe"].minutes) == (DEFAULT_TOP, 3600)
    monkeypatch.setattr(cli, "transcribe_run", real)
    eps = [ep(f"rss:e{i}", f"Founder {i} on chips", f"show{i}") for i in range(4)]
    run = make_run(tmp_path / "r", [*eps, ep("rss:n", "Halftime", "cnbc-halftime"), ep("rss:rr", "Replay of old", "show9")],
                   **{"rss:n": {"news": True}, "rss:rr": {"rerun": True}})
    monkeypatch.setattr(whisper, "available", lambda: True)
    calls = []
    monkeypatch.setattr(whisper, "transcribe", lambda url, b: calls.append(url) or (LONG, 60.0, 60.0))
    main(["transcribe", str(run), "--people", ""])  # the default top
    rows = {e["episode_id"]: e for e in json.loads((run / "manifest.json").read_text())["episodes"]}
    assert len(calls) == 4 and all(rows[f"rss:e{i}"]["has_transcript"] and "transcribe_skip" not in rows[f"rss:e{i}"] for i in range(4))
    assert "news or market-recap" in rows["rss:n"]["transcribe_skip"] and "rerun" in rows["rss:rr"]["transcribe_skip"]
    run2 = make_run(tmp_path / "r2", [ep(f"rss:f{i}", f"Operator {i} on grid power", f"other{i}") for i in range(4)])
    main(["transcribe", str(run2), "--people", "", "--top", "2", "--no-tier1-floor"])
    rows = list(json.loads((run2 / "manifest.json").read_text())["episodes"])
    why = [e["transcribe_skip"] for e in rows if not e["has_transcript"]]
    assert len(why) == 2 and all(w.startswith("triage cap: rank") and "below the top 2" in w for w in why)
    main(["transcribe", str(run2), "--people", "", "--top", "0", "--no-tier1-floor"])  # a wider rerun transcribes them and clears the reason
    assert all(e["has_transcript"] and "transcribe_skip" not in e for e in json.loads((run2 / "manifest.json").read_text())["episodes"])


def test_skip_reasons_cover_budget_failure_youtube_and_clips():
    b = Budget(10)
    base = {"episode_id": "x", "has_transcript": False, "audio_url": "https://cdn.example/x.mp3"}
    kw = dict(top=30, skip_news=True, reruns=False, retry=False, tried=set(), yt_left=set(), budget=b)
    assert fetch_mod.skip_reason({**base, "has_transcript": True}, **kw) is None
    assert "audio budget used up (0 of 10 min)" in fetch_mod.skip_reason(base, **kw)
    assert fetch_mod.skip_reason({**base, "whisper_error": "empty"}, **{**kw, "tried": {"x"}}) == "whisper failed: empty"
    assert "--retry-errors" in fetch_mod.skip_reason({**base, "whisper_error": "empty"}, **kw)
    assert "YouTube bot check" in fetch_mod.skip_reason(base, **{**kw, "yt_left": {"x"}})
    assert "clip of full" in fetch_mod.skip_reason({**base, "triage": {"reasons": ["clip of full"], "whisper": False}}, **kw)
    assert fetch_mod.skip_reason({"episode_id": "x", "has_transcript": False}, **kw) == "no audio or YouTube source to transcribe"
