import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from sigma import custom, fetch as fetch_mod, people, status, whisper
from sigma.cli import main
from sigma.ingest import Episode
from tests.helpers import STATUS_SHAPE, make_run, targs

NOW = datetime.now(timezone.utc)
DAY = 86400


def when(days_ago, hour=8):
    return datetime.fromtimestamp(NOW.timestamp() - days_ago * DAY, timezone.utc).replace(hour=hour, minute=0, second=0, microsecond=0)


def itunes_ep(i="rss:friar", title="Sarah Friar on OpenAI's models", show="Show A", days_ago=5, **kw):
    return Episode(id=i, source_id="person:Sarah Friar", source_name=show, tier=2, title=title, url=f"https://apple/{i}",
                   published_at=when(days_ago), audio_url=f"https://cdn/{i}.mp3", feed_url="https://feed/a", duration=3600,
                   description="CFO of OpenAI", **kw)


def yt_ep(i="yt:abc", title="Sarah Friar on OpenAI's models", show="Show A TV", days_ago=5, **kw):
    return Episode(id=i, source_id="person:Sarah Friar", source_name=show, tier=2, title=title, url=f"https://youtube.com/watch?v={i[3:]}",
                   published_at=when(days_ago, 12), youtube_id=i[3:], duration=3500, description="video", **kw)


def fake_finders(monkeypatch, itunes=(), youtube=(), query_itunes=(), query_youtube=()):
    monkeypatch.setattr(people, "from_itunes", lambda p, now, days, **kw: list(itunes))
    monkeypatch.setattr(people, "from_youtube_search", lambda p, now, days, **kw: list(youtube))
    monkeypatch.setattr(people, "from_itunes_query", lambda q, now, days, **kw: list(query_itunes))
    monkeypatch.setattr(people, "from_youtube_query", lambda q, now, days, **kw: list(query_youtube))


def run_find(capsys, *argv, runs):
    capsys.readouterr()
    main(["find", "--people", "", "--runs", str(runs), "--json", *argv])
    return json.loads(capsys.readouterr().out)


def test_find_candidates_for_a_person(monkeypatch, capsys, tmp_path):
    """`sigma find`: one row per episode however many places carry it, newest first, with where it can be fetched from."""
    other = yt_ep("yt:other", "A different Friar talk", days_ago=3)
    fake_finders(monkeypatch, itunes=[itunes_ep()], youtube=[yt_ep(), other])
    cands = run_find(capsys, "--person", "Sarah Friar", "--role", "OpenAI CFO", runs=tmp_path)
    assert [c["episode_id"] for c in cands] == ["yt:other", "rss:friar"]  # newest first; the YouTube copy folded in
    friar = cands[1]
    assert friar["via"] == ["itunes", "youtube"] and friar["youtube_id"] == "abc" and friar["audio_url"] == "https://cdn/rss:friar.mp3"
    assert friar["people"] == ["Sarah Friar"] and friar["role"] == "OpenAI CFO" and friar["minutes"] == 60 and friar["transcribed"] is None
    # the same title on far-apart dates is two episodes
    fake_finders(monkeypatch, itunes=[itunes_ep(days_ago=20)], youtube=[yt_ep(days_ago=5)])
    assert len(run_find(capsys, "--person", "Sarah Friar", runs=tmp_path)) == 2
    # a person hit and a query hit on the same episode merge; --no-youtube never asks YouTube
    q = Episode(**{**itunes_ep().__dict__, "source_id": "query:openai"})
    fake_finders(monkeypatch, itunes=[itunes_ep()], query_itunes=[q], youtube=[yt_ep("yt:boom")], query_youtube=[yt_ep("yt:boom2")])
    cands = run_find(capsys, "--person", "Sarah Friar", "--query", "openai", "--no-youtube", runs=tmp_path)
    assert len(cands) == 1 and cands[0]["people"] == ["Sarah Friar"] and cands[0]["queries"] == ["openai"] and cands[0]["via"] == ["itunes"]
    # a blocked YouTube search costs only the YouTube hits
    fake_finders(monkeypatch, itunes=[itunes_ep()])

    def boom(*a, **k):
        raise TimeoutError("yt-dlp hung")

    monkeypatch.setattr(people, "from_youtube_search", boom)
    assert [c["episode_id"] for c in run_find(capsys, "--person", "Sarah Friar", runs=tmp_path)] == ["rss:friar"]
    # an episode already transcribed in a run says which
    runs = tmp_path / "runs"
    make_run(runs / "2026-10-17-weekly", [itunes_ep()], segs=[{"start": 0, "speaker": None, "text": "word " * 1000}])
    fake_finders(monkeypatch, itunes=[itunes_ep(), itunes_ep("rss:new", "Other talk with Friar", days_ago=2)])
    cands = {c["episode_id"]: c for c in run_find(capsys, "--person", "Sarah Friar", runs=runs)}
    assert cands["rss:friar"]["transcribed"]["run"] == "2026-10-17-weekly" and cands["rss:new"]["transcribed"] is None
    # names and roles come from people.yaml, aliases included
    seen = []
    monkeypatch.setattr(people, "from_itunes", lambda p, now, days, **kw: seen.append(p) or [])
    (tmp_path / "p.yaml").write_text("people:\n  - {name: C.C. Wei, role: TSMC CEO, priority: core, aliases: [CC Wei]}\n")
    main(["find", "--people", str(tmp_path / "p.yaml"), "--runs", str(tmp_path), "--person", "c.c. wei", "--context", "TSMC"])
    assert seen[0].aliases == ["CC Wei"] and seen[0].role == "TSMC CEO" and seen[0].context == ["TSMC"]


def test_itunes_query_needs_every_word_a_long_episode_and_the_window():
    def row(title, days_ago, ms=3_600_000, show="Show", genre="Business"):
        return {"trackName": title, "description": "", "collectionName": show, "releaseDate": when(days_ago).isoformat(),
                "trackTimeMillis": ms, "episodeGuid": title, "episodeUrl": f"https://cdn/{title}.mp3", "primaryGenreName": genre}

    rows = [row("OpenAI CFO talks compute", 3), row("OpenAI short", 3, ms=60_000), row("OpenAI old news", 90),
            row("Northwind only", 3), row("OpenAI football special", 3, genre="Sports"), row("The CFO of OpenAI", 4)]
    resp = SimpleNamespace(status_code=200, headers={}, raise_for_status=lambda: None, json=lambda: {"results": rows})
    got = people.from_itunes_query("OpenAI CFO", NOW, 30, get=lambda *a, **k: resp)
    assert sorted(e.title for e in got) == ["OpenAI CFO talks compute", "The CFO of OpenAI"]
    assert got[0].source_id == "query:OpenAI CFO" and got[0].audio_url.startswith("https://cdn/")


@pytest.fixture(autouse=True)
def queued(monkeypatch):
    runs = []
    monkeypatch.setattr(fetch_mod, "queue_transcribe", lambda run_dir, *a, **kw: runs.append(run_dir) or 0)
    return runs


def pick(**kw):
    c = custom.candidate(itunes_ep(), "itunes", people.Person("Sarah Friar", "OpenAI CFO", "watch"))
    return {**c, **kw}


def write_picks(tmp_path, picks, name="picks.json"):
    p = tmp_path / name
    p.write_text(json.dumps(picks))
    return str(p)


def custom_run(tmp_path, picks, name="2026-10-25-openai", *extra):
    main(["custom-run", name, "--picks", write_picks(tmp_path, picks), "--runs", str(tmp_path / "runs"), "--sources", "", *extra])
    return tmp_path / "runs" / name


def manifest(run):
    return json.loads((run / "manifest.json").read_text())


def test_recurring_youtube_titles_keep_their_own_video_and_transcript(tmp_path):
    """Failure seen: custom-run reused another day's video transcript because the recurring title matched."""
    title = "Live Premarket Stock Market Update"
    old = yt_ep("yt:old-video", title, "Market Desk", days_ago=6)
    old_pick = custom.candidate(old, "youtube")
    old_run = make_run(tmp_path / "runs" / "earlier", [old], segs=[{"start": 0, "speaker": None, "text": "earlier evidence " * 500}])
    first = custom.candidate(yt_ep("yt:new-video", title, "Market Desk", days_ago=5), "youtube")
    second = custom.candidate(yt_ep("yt:next-video", title, "Market Desk", days_ago=4), "youtube")
    assert len(custom.merge_candidates([first, second])) == 2
    custom.mark_transcribed([old_pick, first], tmp_path / "runs")
    assert old_pick["transcribed"]["run"] == old_run.name and first["transcribed"] is None
    run = custom_run(tmp_path, [first, second], "requested")
    rows = manifest(run)["episodes"]
    assert {row["episode_id"] for row in rows} == {"yt:new-video", "yt:next-video"}
    assert all(not row["has_transcript"] and "reused_from" not in row for row in rows)
    assert all("earlier evidence" not in (run / row["file"]).read_text() for row in rows)
    same = custom_run(tmp_path, [old_pick], "same-original")
    row = manifest(same)["episodes"][0]
    assert row["has_transcript"] and row["reused_from"].startswith(old_run.name + "/")
    assert "earlier evidence" in (same / row["file"]).read_text()
    assert not fetch_mod.same_episode(old, yt_ep("yt:new-video", title, "Market Desk", days_ago=6))


def test_transcribe_a_custom_run_and_follow_it_with_status(monkeypatch, tmp_path, queued):
    """A custom run whispers every pick (no triage), YouTube-only picks from the video's audio; a failed download is recorded."""
    run = custom_run(tmp_path, [pick(episode_id="yt:xyz", audio_url=None, youtube_id="xyz", title="Altman, staying human"),
                                pick(title="Replay: Friar best of 2026")])
    assert queued == [run]
    d = status.inspect_run(run)
    STATUS_SHAPE.validate(d)
    assert d["kind"] == "custom" and d["stage"] == "transcribe" and d["next"]["type"] == "command"
    assert d["transcribe"]["whisper_pending"] == 2 and "transcribe" in d["next"]["command"] and list(d["stages"]) == ["fetch", "transcribe"]
    calls = []
    transcript = [{"start": 0, "speaker": None, "text": "word " * 1000}]
    monkeypatch.setattr(whisper, "available", lambda: True)
    monkeypatch.setattr(whisper, "transcribe_youtube", lambda vid, budget: calls.append(vid) or (budget.spend(180) or transcript, 180.0, 180.0))
    monkeypatch.setattr(whisper, "transcribe", lambda url, budget: calls.append(url) or (budget.spend(180) or transcript, 180.0, 180.0))
    fetch_mod.transcribe_run(targs(run, top=8, people=None))  # top=8 would triage a daily run; a custom run takes every pick
    rows = {e["episode_id"]: e for e in manifest(run)["episodes"]}
    assert sorted(calls) == ["https://cdn/rss:friar.mp3", "xyz"]
    yt = rows["yt:xyz"]
    assert yt["has_transcript"] and yt["transcript_source"] == "whisper base.en (3 min, youtube audio)" and "triage" not in manifest(run)
    assert "transcript_source: whisper base.en (3 min, youtube audio)" in (run / yt["file"]).read_text()
    assert rows["rss:friar"]["transcript_source"] == "whisper base.en (3 min)"
    d = status.inspect_run(run)
    STATUS_SHAPE.validate(d)
    assert d["stage"] == "analyse" and d["next"]["type"] == "agent"  # the agent picks the findings; no further command is chosen for it
    failing = custom_run(tmp_path, [pick(episode_id="yt:bad", audio_url=None, youtube_id="bad", title="Unavailable talk")], "failing")

    def blocked(vid, budget):
        raise OSError("blocked")

    monkeypatch.setattr(whisper, "transcribe_youtube", blocked)
    fetch_mod.transcribe_run(targs(failing, top=8, people=None))
    assert manifest(failing)["episodes"][0]["whisper_error"] == "OSError" and (failing / "transcribe.failed.log").exists()


def test_a_failed_download_is_not_ready_until_a_rerun_transcribes_it_and_search_finds_it(monkeypatch, tmp_path, capsys):
    """Failures seen: status said transcribe=done with 0 of 1 transcripts and a rerun skipped the episode; and an episode
    that was only transcribed was missing from `sigma search`."""
    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path))
    monkeypatch.delenv("SIGMA_NO_LIBRARY")
    run = custom_run(tmp_path, [pick()])
    monkeypatch.setattr(whisper, "available", lambda: True)

    def refused(url, budget):
        raise whisper.DownloadError("ConnectionError", 4, ["ConnectionError"] * 4, True)

    monkeypatch.setattr(whisper, "transcribe", refused)
    main(["transcribe", str(run)])
    d = status.inspect_run(run)
    STATUS_SHAPE.validate(d)
    assert d["stage"] == "transcribe" and d["stages"]["transcribe"] == "failed" and d["next"]["type"] == "command"
    segments = [{"start": 0, "speaker": None, "text": "widget margins " * 500}]
    monkeypatch.setattr(whisper, "transcribe", lambda url, budget: (budget.spend(180) or segments, 180.0, 180.0))
    main(["transcribe", str(run)])
    assert status.inspect_run(run)["stages"]["transcribe"] == "done"
    capsys.readouterr()
    main(["search", "--text", "widget margins", "--json"])
    assert [e["episode_id"] for e in json.loads(capsys.readouterr().out)["episodes"]] == ["rss:friar"]


def test_a_blocked_youtube_download_takes_captions_and_never_waits(monkeypatch, tmp_path):
    """failure-seen: a bot check idled a run for 20 minutes and eight videos with 403s ended with no transcript. stated-rule:
    captions come first, then the failure is recorded; after two bot checks yt-dlp is not asked again."""
    run = custom_run(tmp_path, [pick(episode_id=f"yt:{v}", audio_url=None, youtube_id=v, title=f"Talk {v}") for v in "abcd"])
    calls, waits = [], []
    captions = [{"start": 0, "speaker": None, "text": "word " * 1500}]
    monkeypatch.setattr(whisper, "available", lambda: True)
    monkeypatch.setattr(fetch_mod.time, "sleep", waits.append)

    def blocked(vid, budget):
        calls.append(vid)
        raise whisper.YouTubeBlocked("bot check")

    monkeypatch.setattr(whisper, "transcribe_youtube", blocked)
    monkeypatch.setattr(fetch_mod, "from_youtube", lambda vid: captions if vid in "ad" else None)
    fetch_mod.transcribe_run(targs(run, people=None))
    rows = {e["youtube_id"]: e for e in manifest(run)["episodes"]}
    assert calls == ["a", "b"] and not waits
    assert rows["a"]["transcript_source"] == rows["d"]["transcript_source"] == "youtube-captions"
    assert rows["b"]["whisper_error"] == "YouTubeBlocked"
    assert not rows["c"]["has_transcript"] and "whisper_error" not in rows["c"] and "bot check" in rows["c"]["transcribe_skip"]


def test_transcribe_youtube_names_a_bot_check(monkeypatch):
    import subprocess

    import pytest

    monkeypatch.setattr(whisper, "available", lambda: True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 1, "", "ERROR: [youtube] xyz: Sign in to confirm you’re not a bot. Use --cookies"))
    with pytest.raises(whisper.YouTubeBlocked):
        whisper.transcribe_youtube("xyz", whisper.Budget(600))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", "ERROR: Video unavailable"))
    with pytest.raises(subprocess.CalledProcessError):
        whisper.transcribe_youtube("xyz", whisper.Budget(600))
    # failure-seen: one 403 on the media download lost the episode; it is asked three times, then given up
    tries, waits = [], []
    monkeypatch.setattr(whisper.time, "sleep", waits.append)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: tries.append(1) or subprocess.CompletedProcess(
        a[0], 1, "", "ERROR: unable to download video data: HTTP Error 403: Forbidden"))
    with pytest.raises(subprocess.CalledProcessError):
        whisper.transcribe_youtube("xyz", whisper.Budget(600))
    assert len(tries) == 3 and waits == [3, 8]


@pytest.mark.parametrize("style", ["interview", "influencer"])
def test_url_pick_reuses_canonical_identity_and_routes_to_fresh_scoring(tmp_path, style):
    """A URL pick reuses its transcript, gets its own score, and a repeat adds no duplicate."""
    from sigma import editor, library, published, rank, ranked

    runs = tmp_path / "runs"
    video = "Abcdefgh123"
    ep = itunes_ep(i="rss:canonical", youtube_id=video, style=style)
    ep.tier = 3
    old = make_run(runs / "2026-10-01-daily", [ep], segs=[{"start": 0, "speaker": None, "text": "word " * 1500}])
    score = {"episode_id": ep.id, "title": ep.title, "source": ep.source_name, "tier": ep.tier,
             "published": ep.published_at.isoformat(), "url": ep.url, "score": 3, "reason": "Limited new evidence", "claims": []}
    prior_file = rank.INFLUENCER_FILE if style == "influencer" else "scores.json"
    rubric = rank.INFLUENCER_RUBRIC if style == "influencer" else rank.RUBRIC
    (old / prior_file).write_text(json.dumps({"rubric": rank.rubric_version(rubric), "episodes": [score]}))
    db = tmp_path / "library.sqlite"
    library.ingest_run(old, db=db)
    url = f"https://youtu.be/{video}?t=15"
    main(["custom-run", "picked", "--url", url, "--runs", str(runs), "--sources", ""])
    run = runs / "picked"
    row = manifest(run)["episodes"][0]
    assert row["episode_id"] == "rss:canonical" and row["user_pick"] is True
    assert row["has_transcript"] and row["source"] == ep.source_name
    picked_status = status.inspect_run(run)
    assert picked_status["stage"] == "rank_prep"
    assert picked_status["next"]["command"] == f"sigma rank-prep {run} --rescore"
    main(["custom-run", "notes", "--notes-only", url, "--runs", str(runs), "--sources", ""])
    assert status.inspect_run(runs / "notes")["stage"] == "analyse"
    assert not manifest(runs / "notes")["episodes"][0].get("user_pick")
    stats = rank.prep(run, db=db)
    prefix = "influencer" if style == "influencer" else "batch"
    assert stats["stored"] == stats["influencer_stored"] == 0
    assert stats["to_score"] + stats["influencer_to_score"] == 1
    out = run / "rank" / f"{prefix}-1-out.json"
    source = json.loads((run / "rank" / f"{prefix}-1-in.json").read_text())[0]
    out.write_text(json.dumps([{**score, "source_sha256": source["source_sha256"]}]))
    main(["rank-merge", str(run)])
    assert status.inspect_run(run)["stage"] == "edit"
    assert [e["episode_id"] for e in editor.unedited(run, ranked.load(run / "ranked.json"), min_score=1)] == [ep.id]
    before = (run / row["file"]).read_bytes()
    main(["custom-run", "picked", "--url", url, "--runs", str(runs), "--sources", ""])
    assert len(manifest(run)["episodes"]) == 1 and (run / row["file"]).read_bytes() == before
    picks = tmp_path / "ordinary.json"
    picks.write_text(json.dumps([{**custom.candidate(ep, "itunes"), "episode_id": ep.id}]))
    main(["custom-run", "picked", "--picks", str(picks), "--runs", str(runs), "--sources", ""])
    assert published.episodes(manifest(run))[0]["user_pick"] is True


def test_apple_url_lookup_matches_exact_track_with_show_fallback(monkeypatch, tmp_path):
    """Failure seen: direct iTunes track lookup returned empty while the show listing carried the exact track."""
    import requests
    from sigma import xlinks

    show_id, track_id, other_id = "200001", "1000999000111", "1000999000222"
    url = f"https://podcasts.apple.com/us/podcast/market-brief/id{show_id}?i={track_id}"
    show_row = {"wrapperType": "track", "kind": "podcast", "trackId": int(show_id), "collectionName": "Market Brief"}
    distractor = {"wrapperType": "podcastEpisode", "trackId": int(other_id), "trackName": "Other Episode",
                  "collectionName": "Market Brief", "releaseDate": "2026-10-19T09:00:00Z",
                  "episodeUrl": "https://cdn.example/other.mp3", "feedUrl": "https://cdn.example/feed.xml",
                  "trackTimeMillis": 1800000}
    target = {"wrapperType": "podcastEpisode", "trackId": int(track_id), "trackName": "Target Episode",
              "collectionName": "Market Brief", "releaseDate": "2026-10-20T09:00:00Z",
              "episodeUrl": "https://cdn.example/target.mp3", "feedUrl": "https://cdn.example/feed.xml",
              "trackTimeMillis": 3600000}

    def resp(results, *, ok=True, status_code=200):
        return SimpleNamespace(ok=ok, status_code=status_code, json=lambda: {"resultCount": len(results), "results": results})

    def fake_get(direct_resp, show_resp):
        def _get(endpoint, params=None, timeout=30):
            if params == {"id": show_id, "entity": "podcastEpisode", "limit": 200}:
                return show_resp
            assert params == {"id": track_id, "entity": "podcastEpisode"}
            return direct_resp
        return _get

    monkeypatch.setattr(requests, "get", fake_get(resp([]), resp([show_row, distractor, target])))
    fresh = custom.from_url(url)
    assert fresh["episode_id"] == f"apple:{track_id}" and fresh["user_pick"] is True
    assert fresh["title"] == "Target Episode" and fresh["audio_url"] == "https://cdn.example/target.mp3"

    hit = xlinks.apple_meta(track_id, get=fake_get(resp([distractor, target]), resp([], ok=False)), collection_id=show_id)
    assert hit["trackId"] == int(track_id)

    runs = tmp_path / "runs"
    existing = Episode(id="rss:established", source_id="market-brief", source_name="Market Brief", tier=2,
                       title="Target Episode", url=url, published_at=when(3), audio_url="https://cdn.example/target.mp3",
                       feed_url="https://cdn.example/feed.xml", duration=3600)
    old = make_run(runs / "2026-10-20-daily", [existing], segs=[{"start": 0, "speaker": None, "text": "word " * 1500}])
    monkeypatch.setattr(requests, "get", fake_get(resp([]), resp([show_row, distractor, target])))
    main(["custom-run", "picked", "--url", url, "--runs", str(runs), "--sources", ""])
    row = manifest(runs / "picked")["episodes"][0]
    assert row["episode_id"] == "rss:established" and row["user_pick"] is True
    assert row["has_transcript"] and row["reused_from"].startswith(old.name + "/")

    monkeypatch.setattr(requests, "get", fake_get(resp([distractor]), resp([show_row, distractor])))
    assert xlinks.apple_meta(track_id, collection_id=show_id) is None

    monkeypatch.setattr(requests, "get", fake_get(resp([]), resp([], ok=False, status_code=503)))
    with pytest.raises(xlinks.AppleLookupError):
        xlinks.apple_meta(track_id, collection_id=show_id)
