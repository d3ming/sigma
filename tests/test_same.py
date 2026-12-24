"""`sigma same-episodes`: two saved copies of one episode, recognised by what was said and treated as one from then on."""
import json
from datetime import timedelta

import pytest

from sigma import custom
from sigma.cli import main
from tests.helpers import ep, make_run

VIDEO = "yt:Abcdefgh123"


def said(*spans):
    """A transcript of distinct words: each span is (what it belongs to, first word, last word)."""
    words = [f"{name}{n}" for name, first, last in spans for n in range(first, last)]
    return [{"start": n, "speaker": None, "text": " ".join(words[n:n + 20])} for n in range(0, len(words), 20)]


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path))

    def save(eid, title, *spans):
        episode = ep(eid, title)
        episode.youtube_id = eid[3:] if eid.startswith("yt:") else None
        return make_run(tmp_path / "runs" / eid.replace(":", "-"), [episode], said(*spans))
    return save


def compare(capsys, *argv):
    capsys.readouterr()
    main(["same-episodes", "--json", *argv])
    out = json.loads(capsys.readouterr().out)
    return {(r["keep"]["id"], r["copy"]["id"]) for r in out["same"]}


def test_a_copy_is_recognised_and_found_again_until_a_person_says_otherwise(saved, tmp_path, capsys):
    """failure-seen (2026-12-24): one interview was saved from the feed and from YouTube under two titles, listed twice and
    transcribed twice. stated-rule: a merge a person undoes stays undone."""
    feed = saved("rss:feed", "Martin Casado on Frontier Model Economics", ("ad", 0, 300), ("talk", 0, 4000))
    saved(VIDEO, "What Happens When the AI Boom Slows Down", ("talk", 0, 4000))
    saved("rss:next", "The next week's episode", ("ad", 0, 300), ("other", 0, 4000))
    assert compare(capsys, "--dry-run") == {("rss:feed", VIDEO)} and not (tmp_path / "same-episodes.json").exists()
    assert compare(capsys) == {("rss:feed", VIDEO)}
    pick = custom.from_url("https://www.youtube.com/watch?v=Abcdefgh123", tmp_path / "runs")
    custom.build_run(tmp_path / "runs" / "asked", [pick])
    row, = json.loads((tmp_path / "runs" / "asked" / "manifest.json").read_text())["episodes"]
    assert row["episode_id"] == "rss:feed" and row["reused_from"].startswith(feed.name)

    main(["same-episodes", "--not-same", VIDEO, "rss:feed"])
    assert compare(capsys) == set()
    assert custom.from_url("https://www.youtube.com/watch?v=Abcdefgh123", tmp_path / "runs")["episode_id"] == VIDEO


def test_a_shared_ad_or_a_clip_is_not_the_same_episode(saved, capsys):
    """failure-seen (2026-12-24): a 1,173-word briefing shares 51 to 59% of its words' runs with five unrelated shows, through the
    ads they all carry; a compilation holds 55% of an episode it quotes at length."""
    saved("rss:briefing", "Morning briefing", ("ad", 0, 700), ("news", 0, 500))
    saved("rss:unrelated", "Evening briefing", ("ad", 0, 700), ("markets", 0, 500))
    saved("rss:whole", "The whole interview", ("talk", 0, 6000))
    saved("yt:clip1111111", "The best part of the interview", ("talk", 0, 3000))
    assert compare(capsys) == set()


def test_a_shared_link_reuses_the_saved_episode_its_listing_matches(tmp_path, capsys):
    """failure-seen (2026-12-24): a YouTube link to an episode saved from its feed was transcribed again, because the video had
    another title. stated-rule: Sigma says which episode it reused, and --new keeps them apart."""
    def listing(eid, title, minutes=60, about="A talk with Martin Casado."):
        e = ep(eid, title)
        e.duration, e.description, e.source_name = minutes * 60, about, "Invest Like the Best"
        e.youtube_id = eid[3:] if eid.startswith("yt:") else None
        return e

    def pick(e):
        return {"episode_id": e.id, "title": e.title, "show": e.source_name, "published": e.published_at.isoformat(), "duration": e.duration,
                "description": e.description, "youtube_id": e.youtube_id}

    runs = tmp_path / "runs"
    feed = make_run(runs / "week", [listing("rss:feed", "Martin Casado on Frontier Model Economics")], said(("talk", 0, 4000)))

    def ask(name, e, **kw):
        custom.build_run(runs / name, [pick(e)], **kw)
        row, = json.loads((runs / name / "manifest.json").read_text())["episodes"]
        return row["episode_id"], (row.get("reused_from") or "").split("/")[0]

    video = listing(VIDEO, "What Happens When the AI Boom Slows Down", 57)
    assert ask("asked", video) == ("rss:feed", feed.name) and "already saved as" in capsys.readouterr().out
    early = listing("yt:early111111", "Martin Casado on the Frontier Model Economics")
    early.published_at -= timedelta(hours=49)  # failure-seen: a video went up two days before the podcast
    assert ask("early", early)[0] == "rss:feed"
    assert ask("clip", listing("yt:clip1111111", "Martin Casado on Frontier Model Economics", 12)) == ("yt:clip1111111", "")
    assert ask("other-guest", listing("yt:other111111", "Why Chips Matter", 58, "A talk with Lisa Su.")) == ("yt:other111111", "")
    assert ask("kept-apart", video, new=True) == (VIDEO, "")
