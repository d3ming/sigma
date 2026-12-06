"""`sigma scan` as an agent runs it: a Pacific date range in, a run folder out, then `sigma status` names the next step.

Every step goes through sigma.cli.main on a sandboxed data root. Faked: the feed and iTunes finders, the transcript lookup
and the background transcribe process."""
import io
import json
import os
import time
from contextlib import redirect_stdout
from datetime import date, datetime, time as clock, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from sigma import fetch as fetch_mod, ingest, people
from sigma.cli import main
from sigma.ingest import Episode
from tests.helpers import STATUS_SHAPE, no_web, sandbox

PT = ZoneInfo("America/Los_Angeles")
TODAY = datetime.now(PT).date()
SINCE, UNTIL = TODAY - timedelta(days=10), TODAY - timedelta(days=8)
RUN = f"{SINCE}-to-{UNTIL}-scan"


def noon(day, source="widget", **kw):
    """An episode released at noon Pacific on `day`: inside or outside the window by whole days, whatever the clock."""
    return Episode(id=f"rss:{day}-{source}", source_id=source, source_name="Widget Show", tier=1, title=f"Episode of {day}",
                   url=f"https://show.example/{day}", published_at=datetime.combine(day, clock(12), PT),
                   audio_url=f"https://cdn.example/{day}.mp3", **kw)


@pytest.fixture
def scanned(tmp_path, monkeypatch):
    """`sigma scan --since SINCE --until UNTIL` has run. The feed has one episode a day from SINCE-1 to UNTIL+1; the people
    search found one more inside the window."""
    root = sandbox(tmp_path, monkeypatch)
    days = [SINCE - timedelta(days=1), SINCE, SINCE + timedelta(days=1), UNTIL, UNTIL + timedelta(days=1)]
    feed = [noon(d) for d in days]
    jane = noon(UNTIL, source="person:Jane Placeholder")
    jane.title = "Jane Placeholder on robots"
    monkeypatch.setattr(ingest, "find", lambda src, now, days: (feed if src.id == "widget" else [], "rss"))
    monkeypatch.setitem(people.FINDERS, "itunes", lambda p, now, days: [jane])
    monkeypatch.setattr(fetch_mod, "get_transcript", lambda ep, budget: (None, None))
    monkeypatch.setattr(fetch_mod, "whisper_python", lambda: "py")
    queued = []
    monkeypatch.setattr("subprocess.Popen", lambda cmd, **k: queued.append(cmd) or type("P", (), {"pid": os.getpid()})())
    no_web(monkeypatch)
    main(["scan", "--since", str(SINCE), "--until", str(UNTIL)])
    return root, root / "data" / "runs" / RUN, queued


def status(run):
    out = io.StringIO()
    with redirect_stdout(out):
        main(["status", str(run), "--json"])
    STATUS_SHAPE.validate(d := json.loads(out.getvalue()))  # schema/status.schema.json is what the agent reads
    return d


def test_a_scan_holds_exactly_its_pacific_days_and_queues_transcribe(scanned):
    """Owner, 2026-12-05: on-demand scans of podcasts and YouTube for a given timespan."""
    root, run, queued = scanned
    m = json.loads((run / "manifest.json").read_text())
    assert m["kind"] == "scan" and (m["window"]["since"], m["window"]["until"]) == (str(SINCE), str(UNTIL))
    published = sorted(e["published"][:10] for e in m["episodes"])
    assert published == [str(SINCE), str(SINCE + timedelta(days=1)), str(UNTIL), str(UNTIL)]
    assert sorted(x["published"][:10] for x in m["excluded"]) == [str(SINCE - timedelta(days=1)), str(UNTIL + timedelta(days=1))]
    assert {x["why"] for x in m["excluded"]} == {"outside window"}
    assert any(e["source_tag"] == "person:Jane Placeholder" for e in m["episodes"])
    (cmd,) = queued
    assert cmd[1:5] == ["-m", "sigma.cli", "transcribe", str(run)] and (run / "transcribe.queued").read_text() == str(os.getpid())
    d = status(run)
    assert d["kind"] == "scan" and d["stage"] == "transcribe" and d["next"]["type"] == "wait"
    with pytest.raises(SystemExit, match="covers"):  # the same name for another window would mix two windows in one run
        main(["scan", "--since", str(SINCE), "--run-name", RUN])


def test_status_follows_a_stuck_transcribe(scanned, monkeypatch):
    """The agent must restart a transcribe that died, wait for one that is alive, and never start a second."""
    root, run, _ = scanned
    monkeypatch.setattr(fetch_mod, "whisper_python", lambda: "/Users/me/My Venv/bin/python")  # a path with a space must be quoted
    m = json.loads((run / "manifest.json").read_text())
    (run / "transcribe.queued").write_text("999999999")  # the queued process died before starting
    d = status(run)
    assert d["stage"] == "transcribe" and d["next"]["type"] == "command" and d["next"]["command"].startswith("nohup '/Users/me/My Venv/bin/python' -m sigma.cli transcribe ")
    assert " >> " in d["next"]["command"]  # appends: the first attempt's log survives
    held = fetch_mod.take_run(run)
    assert status(run)["next"]["type"] == "wait" and status(run)["stages"]["transcribe"] == "running"
    os.close(held)
    m["timing"] = {"transcribe": {"start": "2026-10-23T10:00:00+00:00"}}
    (run / "manifest.json").write_text(json.dumps(m))
    assert status(run)["stages"]["transcribe"] == "failed"  # started, no end, nobody running
    # a log written seconds ago with no lock yet is a transcribe still starting; an hour-old one is a dead run
    (run / "transcribe.lock").unlink()
    (run / "transcribe.queued").unlink()
    m["timing"] = {}
    (run / "manifest.json").write_text(json.dumps(m))
    (run / "transcribe.log").write_text("x")
    assert status(run)["next"]["type"] == "wait"
    os.utime(run / "transcribe.log", (time.time() - 3600,) * 2)
    assert status(run)["next"]["type"] == "command"
    # a run that does not exist: status says how to start it and creates nothing
    d = status(root / "data" / "runs" / "nothing-yet")
    assert d["exists"] is False and d["stage"] == "fetch" and d["next"]["command"].startswith("sigma scan --since ")
    assert not (root / "data" / "runs" / "nothing-yet").exists()
    # once transcribed, the scan goes to scoring like a weekly
    m["episodes"] = [{**e, "has_transcript": True} for e in m["episodes"]]
    m["timing"] = {"transcribe": {"start": "2026-10-23T10:00:00+00:00", "end": "2026-10-23T11:00:00+00:00"}}
    (run / "manifest.json").write_text(json.dumps(m))
    d = status(run)
    assert d["stages"]["transcribe"] == "done" and d["stage"] == "rank_prep" and d["next"]["command"] == f"sigma rank-prep {run}"


def test_status_keeps_deliberately_skipped_news_out_of_pending_work(tmp_path, monkeypatch):
    """Failure seen: completed ingestion counted skipped news with triage.whisper true as unfinished work."""
    root = sandbox(tmp_path, monkeypatch)
    run = root / "data" / "runs" / RUN
    run.mkdir(parents=True)
    base = {"has_transcript": False, "audio_url": "https://cdn.example/audio.mp3", "triage": {"whisper": True}}
    rows = [{"episode_id": "rss:done", "has_transcript": True},
            {**base, "episode_id": "rss:news", "news": True, "duration": 3600,
             "transcribe_skip": "news or market-recap show; not whispered (--news)"},
            {**base, "episode_id": "rss:budget", "duration": 600,
             "transcribe_skip": "audio budget used up (60 of 60 min); left for the next transcribe run"},
            {**base, "episode_id": "rss:triage", "triage": {"whisper": False}, "duration": 1200,
             "transcribe_skip": "triage cap: rank 31 (score 5) is below the top 30; rerun with a larger --top"},
            {**base, "episode_id": "rss:failed", "whisper_error": "download failed",
             "transcribe_skip": "whisper failed: download failed"}]
    m = {"kind": "scan", "episodes": rows, "timing": {"transcribe": {"end": "2026-10-30T12:00:00+00:00"}}}
    (run / "manifest.json").write_text(json.dumps(m))
    d = status(run)
    assert d["transcribe"]["state"] == "finished"
    assert d["transcribe"]["whisper_pending"] == 1 and d["transcribe"]["audio_minutes_pending"] == 10
    assert d["transcribe"]["skipped_fixable"] == 3 and d["transcribe"]["errors"] == 1
    assert d["transcribe"]["skipped_deliberate"] == 1
    m["episodes"] = rows[:2]
    (run / "manifest.json").write_text(json.dumps(m))
    d = status(run)
    assert d["transcribe"]["whisper_pending"] == 0 and d["transcribe"]["audio_minutes_pending"] == 0
    assert d["transcribe"]["skipped_fixable"] == 0 and d["transcribe"]["skipped_deliberate"] == 1
    assert d["stages"]["transcribe"] == "done" and d["stage"] == "rank_prep"


def test_status_is_not_done_while_a_transcribed_episode_has_no_score(tmp_path, monkeypatch):
    """Failure seen: status said done for a scan with 34 transcribed episodes in no rank batch and no stored score."""
    from tests.helpers import LONG, ep, make_run

    sandbox(tmp_path, monkeypatch)
    monkeypatch.setattr(fetch_mod, "is_news", lambda e: e.get("news", False))
    run = make_run(tmp_path / "runs" / RUN, [ep("rss:a", "Founder chat", "a16z"), ep("rss:b", "Deep dive", "no-priors")], LONG)
    news = {"episode_id": "rss:n", "has_transcript": False, "news": True, "audio_url": "https://cdn.example/n.mp3",
            "transcribe_skip": "news or market-recap show; not whispered (--news)"}
    m = json.loads((run / "manifest.json").read_text())
    (run / "manifest.json").write_text(json.dumps({**m, "kind": "scan", "episodes": [*m["episodes"], news],
                                                   "timing": {"transcribe": {"end": "2026-10-23T11:00:00+00:00"}}}))
    (run / "rank").mkdir()
    score = lambda i: {"episode_id": i, "title": i, "url": "u", "source": "s", "tier": 1, "published": "2026-10-22", "score": 5,
                       "reason": "r", "claims": [], "scored_in": "earlier"}
    (run / "rank" / "stored.json").write_text(json.dumps([score("rss:a")]))
    d = status(run)
    assert d["stage"] == "rank_prep" and d["next"]["command"] == f"sigma rank-prep {run}" and "rss:b" in d["blockers"][0]
    assert "rss:n" not in d["blockers"][0]
    (run / "rank" / "stored.json").write_text(json.dumps([score("rss:a"), score("rss:b")]))
    assert status(run)["stage"] == "rank_merge"


def test_a_window_spans_whole_pacific_days_across_the_daylight_saving_change():
    """outside-value: 2026-11-01 00:00 PDT is 07:00 UTC; daylight saving ends that day, so 2026-11-03 00:00 PST is 08:00 UTC."""
    now = datetime(2026, 12, 5, 20, tzinfo=timezone.utc)
    assert fetch_mod.window(date(2026, 11, 1), date(2026, 11, 2), now) == (
        datetime(2026, 11, 1, 7, tzinfo=timezone.utc), datetime(2026, 11, 3, 8, tzinfo=timezone.utc))
    assert fetch_mod.window(date(2026, 12, 5), None, now)[1] == now  # a window that includes today ends now
