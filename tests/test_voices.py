import hashlib
import json
from types import SimpleNamespace

import pytest

from sigma import cohere, entities, episode_search, library, library_map, published, site, transcripts, voices


def _make_run(tmp_path, md_text: str, *, show: str = "Example Show", title: str = "Guest Talk",
              description: str = "Interview with Jane Doe.", hosts: list[str] | None = None):
    run = tmp_path / "runs" / "2026-01-05-sample"
    run.mkdir(parents=True)
    md = run / "ep.md"
    md.write_text(md_text, encoding="utf-8")
    row = {
        "episode_id": "rss:ep1", "file": "ep.md", "title": title, "source": show,
        "description": description, "published": "2026-01-05",
        "url": "https://example.invalid/ep1", "has_transcript": True,
    }
    (run / "manifest.json").write_text(json.dumps({"kind": "custom", "episodes": [row]}), encoding="utf-8")
    if hosts is not None:
        (tmp_path / "sources.yaml").write_text(
            f"sources:\n  - id: example-show\n    name: {show}\n    tier: 1\n    rss: https://example.invalid/feed.xml\n    hosts:\n"
            + "".join(f"      - {h}\n" for h in hosts),
            encoding="utf-8",
        )
    return run, md, hashlib.sha256(md.read_bytes()).hexdigest()


def test_failure_seen_solo_cohere_keeps_speaker_1_label():
    """Failure seen across 26 solo recordings: cohere.segments dropped `Speaker 1` whenever only one voice spoke."""
    words = [
        {"start": 0.0, "end": 0.4, "text": "Hello "},
        {"start": 0.5, "end": 0.9, "text": "everyone. "},
        {"start": 1.0, "end": 1.5, "text": "Welcome."},
    ]
    turns = [SimpleNamespace(start=0.0, end=2.0, speaker="SPEAKER_00")]
    segs = cohere.segments(words, turns)
    assert segs and all(s.speaker == "Speaker 1" for s in segs)


def test_stated_rule_voice_map_grounding_and_mixed_segments(tmp_path):
    """Owner's rules: every numbered label is covered, every named voice has a verbatim proving quote near `at` and a full name
    grounded in episode text or configured show hosts, mixed labels stay unnamed top-level with non-overlapping segments, and a
    changed transcript SHA-256 invalidates the map."""
    md_text = (
        "# Guest Talk\n\n## Transcript\n"
        "[0:00:05] Speaker 1: Welcome to the show, I am Alex.\n"
        "[0:00:12] Speaker 2: Thanks for having me, I'm Jane Doe.\n"
        "[0:05:00] Speaker 3: Sponsored by Acme Corp.\n"
        "[0:10:00] Speaker 3: Hi, I'm Sam Roe joining for the second segment.\n"
    )
    run, md, sha = _make_run(tmp_path, md_text, hosts=["Alex Rivera"])

    good = {
        "version": 1,
        "episodes": [{
            "episode_id": "rss:ep1",
            "source_sha256": sha,
            "voices": {
                "Speaker 1": {"name": "Alex Rivera", "evidence": {"at": 5, "quote": "Welcome to the show, I am Alex"}},
                "Speaker 2": {"name": "Jane Doe", "evidence": {"at": 12, "quote": "Thanks for having me, I'm Jane Doe"}},
                "Speaker 3": {
                    "name": None,
                    "reason": "sponsor ad read and second guest share this label",
                    "segments": [{
                        "start": 595, "end": 620, "name": "Sam Roe",
                        "evidence": {"at": 600, "quote": "I'm Sam Roe joining for the second segment"},
                    }],
                },
            },
        }],
    }
    validated = voices.validate(run, good)
    entry = validated["rss:ep1"]
    assert voices.resolve("Speaker 1", 5, entry) == ("Alex Rivera", None)
    assert voices.resolve("Speaker 3", 300, entry) == (None, "sponsor ad read and second guest share this label")
    assert voices.resolve("Speaker 3", 600, entry) == ("Sam Roe", None)

    bad_ungrounded = json.loads(json.dumps(good))
    bad_ungrounded["episodes"][0]["voices"]["Speaker 1"]["name"] = "Invented Person"
    with pytest.raises(ValueError):
        voices.validate(run, bad_ungrounded)

    bad_quote = json.loads(json.dumps(good))
    bad_quote["episodes"][0]["voices"]["Speaker 2"]["evidence"]["quote"] = "words never spoken here"
    with pytest.raises(ValueError):
        voices.validate(run, bad_quote)

    bad_missing = json.loads(json.dumps(good))
    del bad_missing["episodes"][0]["voices"]["Speaker 3"]
    with pytest.raises(ValueError):
        voices.validate(run, bad_missing)

    bad_overlap = json.loads(json.dumps(good))
    bad_overlap["episodes"][0]["voices"]["Speaker 3"]["segments"].append({
        "start": 620, "end": 625, "name": "Jane Doe",
        "evidence": {"at": 600, "quote": "I'm Sam Roe joining for the second segment"},
    })
    with pytest.raises(ValueError):
        voices.validate(run, bad_overlap)

    bad_both = json.loads(json.dumps(good))
    bad_both["episodes"][0]["voices"]["Speaker 3"]["name"] = "Sam Roe"
    bad_both["episodes"][0]["voices"]["Speaker 3"]["evidence"] = {"at": 600, "quote": "I'm Sam Roe joining for the second segment"}
    with pytest.raises(ValueError):
        voices.validate(run, bad_both)

    bad_short_quote = json.loads(json.dumps(good))
    bad_short_quote["episodes"][0]["voices"]["Speaker 1"]["evidence"]["quote"] = "am Alex"
    with pytest.raises(ValueError):
        voices.validate(run, bad_short_quote)

    bad_wrong_speaker_time = json.loads(json.dumps(good))
    bad_wrong_speaker_time["episodes"][0]["voices"]["Speaker 1"]["evidence"] = {
        "at": 600, "quote": "I'm Sam Roe joining for the second segment",
    }
    with pytest.raises(ValueError):
        voices.validate(run, bad_wrong_speaker_time)

    md.write_text(md_text + "[0:11:00] Speaker 2: Extra line.\n", encoding="utf-8")
    with pytest.raises(ValueError):
        voices.validate(run, good)


def test_failure_seen_name_grounded_rejects_fabricated_names_in_ordinary_prose():
    """Failure seen in diff review: loose fuzzy matching grounded invented names like 'John Chen' against 'join us when'."""
    cases = [
        ("John Chen", "Please join us when we talk about markets."),
        ("Sam Ford", "The same thing for every investor."),
        ("Ben Hill", "It has been a long time will see."),
        ("Mark Wood", "The market is good and would grow."),
        ("Jane Doe", "Wait does this pass? Jane does not have a surname."),
    ]
    for name, prose in cases:
        toks = voices.words(prose)
        assert not voices.name_grounded(name, toks, f" {' '.join(toks)} "), f"falsely grounded {name!r}"
    good_toks = voices.words("Your thoughts, David Freeberg, on the three clips.")
    assert voices.name_grounded("David Friedberg", good_toks, f" {' '.join(good_toks)} ")


def test_failure_seen_pending_diarization_stays_missing_and_blocked_from_export(tmp_path):
    """Failure seen in diff review: diarization-only entries must stay in voices.missing() and fail allow_pending=False."""
    md_text = (
        "# Unlabelled Talk\n\n## Transcript\n"
        "[0:00:02] Welcome everyone, I am Jane Doe.\n"
        "[0:00:15] Great to join you, Jane, I am Sam Roe.\n"
    )
    run, _, sha = _make_run(tmp_path, md_text, description="Jane Doe and Sam Roe talk.")
    pending = {
        "episode_id": "rss:ep1",
        "source_sha256": sha,
        "diarization": {"model": "test-diarizer", "audio_seconds": 25.0,
                        "turns": [[0.0, 12.0, "Speaker 1"], [12.5, 25.0, "Speaker 2"]]},
        "voices": {},
    }
    voices.save_episode(run, pending)
    assert [r["episode_id"] for r in voices.missing(run)] == ["rss:ep1"]
    with pytest.raises(ValueError):
        voices.load(run, allow_pending=False)


def test_stated_rule_diarization_attaches_labels_without_modifying_transcript(tmp_path):
    """Owner's rule: unlabelled transcripts receive voice labels by timestamp alignment without modifying the `.md` file or its
    SHA-256 checksum."""
    md_text = (
        "# Unlabelled Talk\n\n## Transcript\n"
        "[0:00:02] Welcome everyone, I am Jane Doe.\n"
        "[0:00:15] Great to join you, Jane, I am Sam Roe.\n"
    )
    run, md, sha = _make_run(tmp_path, md_text, description="Jane Doe and Sam Roe talk.")
    diar = {"model": "test-diarizer", "audio_seconds": 25.0,
            "turns": [[0.0, 12.0, "Speaker 1"], [12.5, 25.0, "Speaker 2"]]}
    entry = {
        "episode_id": "rss:ep1",
        "source_sha256": sha,
        "diarization": diar,
        "voices": {
            "Speaker 1": {"name": "Jane Doe", "evidence": {"at": 2, "quote": "Welcome everyone, I am Jane Doe"}},
            "Speaker 2": {"name": "Sam Roe", "evidence": {"at": 15, "quote": "Great to join you, Jane, I am Sam Roe"}},
        },
    }
    voices.save_episode(run, entry)
    assert hashlib.sha256(md.read_bytes()).hexdigest() == sha
    lines = voices.attach_labels(voices.parse_lines(md.read_text(encoding="utf-8")), diar)
    assert lines[0][2].startswith("Speaker 1: ") and lines[1][2].startswith("Speaker 2: ")


def test_stated_rule_one_edit_in_voices_updates_passages_site_library_search_and_transcript(tmp_path, monkeypatch):
    """Owner's rule: voice names appear on public passage HTML & Markdown, episode maps, local library, search results and
    `sigma transcript`, keeping the raw label so fixing one entry in `voices.json` updates every surface."""
    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path))
    (tmp_path / "site.json").write_text(json.dumps({"base_url": "https://example.invalid"}), encoding="utf-8")
    md_text = (
        "# Guest Talk\n\n## Transcript\n"
        "[0:00:05] Speaker 1: Welcome to our conversation on silicon photonics.\n"
        "[0:00:20] Speaker 2: Thanks, I'm Jane Doe and optical interconnects cut power.\n"
        "[0:00:40] Speaker 3: Sponsored by Acme Batteries.\n"
    )
    run, md, sha = _make_run(tmp_path, md_text, description="Host Pat Lee interviews Jane Doe.")
    entry = {
        "episode_id": "rss:ep1",
        "source_sha256": sha,
        "voices": {
            "Speaker 1": {"name": "Pat Lee", "evidence": {"at": 5, "quote": "Welcome to our conversation on silicon photonics"}},
            "Speaker 2": {"name": "Jane Doe", "evidence": {"at": 20, "quote": "I'm Jane Doe and optical interconnects cut power"}},
            "Speaker 3": {"name": None, "reason": "sponsor ad read"},
        },
    }
    voices.save_episode(run, entry)
    claim = {"claim": "Optical interconnects cut power.", "speaker": "Jane Doe", "timestamp": 20,
             "ticker": [], "novelty": 1, "verifiable": 1}
    ranked = {
        "week_of": "2026-01-05", "run_dir": run.name, "ranked_by": "Editor",
        "episodes": [{
            "episode_id": "rss:ep1", "title": "Guest Talk", "source": "Example Show",
            "published": "2026-01-05", "url": "https://example.invalid/ep1",
            "tier": 1, "rank": 1, "score": 8, "reason": "Useful.", "claims": [claim],
        }],
    }
    (run / "ranked.json").write_text(json.dumps(ranked), encoding="utf-8")
    published.export(run, tmp_path / "published", resolver=lambda rows: {})
    site.build(tmp_path / "published", tmp_path / "out", "https://example.invalid")
    library_map.refresh(tmp_path)
    library.ingest_run(run, db=tmp_path / "library.sqlite")

    passage_md = next((tmp_path / "out" / "episodes" / "rss_ep1").rglob("*.md")).read_text(encoding="utf-8")
    found = site.collect(tmp_path / "published", entities.load(None), "https://example.invalid")
    site.add_passages(tmp_path, found, {"rss:ep1": md_text})
    passage_html = site.passage_page(found.allreg["rss:ep1"], 0)
    ep_map = (tmp_path / "library" / "episodes" / "rss_ep1.md").read_text(encoding="utf-8")
    search_args = SimpleNamespace(subject=None, show=None, person=None, episode=None, text="optical interconnects",
                                  since=None, until=None, limit=10, site="", offline=True, json=True)
    res = episode_search.search(search_args, tmp_path)
    located = transcripts.locate(tmp_path, "rss:ep1")

    assert "Jane Doe (Speaker 2):" in passage_md and "Speaker 3:" in passage_md
    assert "Jane Doe" in passage_html and "(Speaker 2)" in passage_html
    assert "Jane Doe" in ep_map and "Pat Lee" in ep_map
    assert res["episodes"] and "Jane Doe (Speaker 2):" in res["episodes"][0]["match"]["snippet"]
    assert located["chosen"]["voices"]["Speaker 2"]["name"] == "Jane Doe"

    entry["voices"]["Speaker 1"] = {"name": None, "reason": "host name unconfirmed"}
    voices.save_episode(run, entry)
    published.export(run, tmp_path / "published", resolver=lambda rows: {})
    site.build(tmp_path / "published", tmp_path / "out2", "https://example.invalid")
    library_map.refresh(tmp_path)

    passage_md2 = next((tmp_path / "out2" / "episodes" / "rss_ep1").glob("*.md")).read_text(encoding="utf-8")
    ep_map2 = (tmp_path / "library" / "episodes" / "rss_ep1.md").read_text(encoding="utf-8")
    assert "Pat Lee" not in passage_md2 and "Speaker 1:" in passage_md2
    assert "Pat Lee" not in ep_map2
