import hashlib
import json

import pytest

from sigma import catalog, cli, editor, episode_search, published, site


def test_stated_rule_editorial_fields_are_grounded_separate_and_frozen(tmp_path, monkeypatch, capsys):
    vocabulary = tmp_path / "entities.json"
    vocabulary.write_text(json.dumps({"topic_names": {"methods": "Methods"}, "show_topics": {"example-show": ["methods"]}}))
    (tmp_path / "site.json").write_text('{"base_url": "https://example.invalid"}\n')
    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path))
    run = tmp_path / "runs" / "2026-01-01"
    run.mkdir(parents=True)
    source = run / "episode.md"
    source.write_text("## Transcript\n[0:00:00] Guest: A good organization rewards people for finding mistakes and makes it safe to discuss uncertainty before decisions.\n"
                      "[0:05:00] Guest: Demand increased thirty percent because the new process saved time.\n"
                      "[0:10:00] Guest: That concludes the conversation.\n"
                      "\n## Notes\n[0:00:00] Unpublished operator note.\n")
    row = {"episode_id": "rss:edit", "file": source.name, "has_transcript": True, "title": "Company conversation",
           "source": "Example show", "tier": 2, "published": "2026-01-01", "url": "https://example.invalid/episode",
           "show_image_url": "https://example.invalid/show.jpg",
           "transcript_url": "https://example.invalid/publisher-transcript"}
    (run / "manifest.json").write_text(json.dumps({"kind": "custom", "episodes": [row]}))
    ranked = {"week_of": "2026-01-01", "run_dir": "runs/2026-01-01", "ranked_by": "Editor", "episodes": [
        {key: row[key] for key in ("episode_id", "title", "source", "tier", "published", "url")} | {
            "rank": 1, "score": 7, "reason": "Useful organizational detail.", "claims": []}]}
    ranked_bytes = json.dumps(ranked).encode()
    (run / "ranked.json").write_bytes(ranked_bytes)
    edit = {"episode_id": row["episode_id"], "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "key_insights": [{"title": "Reward correction", "text": "The guest favors incentives that expose errors.",
                              "why_it_matters": "This makes hidden problems easier to resolve.", "speaker": "Guest",
                              "start": 0, "end": 20, "companies": [], "inference": None}],
            "dense_summary": [{"title": "Process and demand", "text": "The guest links the process improvement to demand rising 30%.",
                               "start": 0, "end": 310}]}
    edit["topics"] = []
    edit["dense_summary"].append({"title": "Later discussion", "text": "A practical treatment of debugging workflows.", "start": 320, "end": 400})
    edit["references"] = [{
        "title": "Process survey", "url": "https://example.invalid/survey",
        "context": "A separate survey of 600 companies. The guest's position applies to a narrower setting.",
        "relationship": "related", "source": "Survey publisher", "start": 300,
        "supporting_urls": [{"title": "Survey methods", "url": "https://example.invalid/methods"}],
    }]
    path = run / "editor.json"
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    pub, _ = published.export(run, tmp_path / "published", resolver=lambda rows: {})
    exported = json.loads((pub / "episodes.json").read_text())[0]
    assert exported["key_insights"] == edit["key_insights"] and exported["dense_summary"] == edit["dense_summary"]
    assert exported["references"] == edit["references"]
    assert exported["show_image_url"] == row["show_image_url"]
    registry = catalog.build_episodes(catalog.load_runs(tmp_path / "published"))
    assert registry[row["episode_id"]]["show_image_url"] == row["show_image_url"]
    site_dir = tmp_path / "site"
    site.build(tmp_path / "published", site_dir, entities_file=vocabulary)
    detail = registry[row["episode_id"]]["page"].lstrip("/")
    html = (site_dir / detail).read_text()
    markdown = (site_dir / detail).with_suffix(".md").read_text()
    assert '<h2>References</h2>' in html and '## References' in markdown
    for file in (html, markdown):
        assert "survey of 600 companies" in file and "Survey publisher" in file
        assert "https://example.invalid/survey" in file and "https://example.invalid/methods" in file
    assert json.loads((site_dir / "episodes.json").read_text())["episodes"][0]["references"] == edit["references"]
    index = json.loads((site_dir / "find-index.json").read_text())["eps"][0]
    assert index["o"] == []
    assert all(word in index["x"] for word in ("correction", "hidden", "demand", "debugging", "workflows"))
    assert "survey publisher" in index["x"]
    monkeypatch.setattr(episode_search, "get_json",
                        lambda url: json.loads((site_dir / url.rsplit("/", 1)[-1]).read_text()))
    capsys.readouterr()
    cli.main(["search", "--site", "https://example.invalid", "--text", '"Process survey"', "--json"])
    (found,) = json.loads(capsys.readouterr().out)["episodes"]
    assert found["summary_url"] == "https://example.invalid/" + detail.replace(".html", ".md")
    assert found["local_transcript_path"] == str(source)
    assert found["match"]["timestamp"] == 300
    assert (pub / "ranked.json").read_bytes() == ranked_bytes and not (pub / "claims.jsonl").read_text()
    frozen = tmp_path / "frozen"
    published.freeze_publication_inputs(tmp_path, frozen)
    assert (frozen / "runs" / run.name / source.name).read_bytes() == source.read_bytes()
    site.build(frozen / "published", site_dir, "https://example.invalid", entities_file=vocabulary)
    transcript_path = f"transcripts/{edit['source_sha256']}.txt"
    transcript_url = f"https://example.invalid/{transcript_path}"
    assert (site_dir / transcript_path).read_text() == source.read_text().split("## Transcript\n", 1)[1].split("\n## Notes", 1)[0]
    assert f'data-transcript="{transcript_url}"' in (site_dir / detail).read_text()
    parts = (site_dir / detail).with_suffix("")
    mapped = (site_dir / detail).with_suffix(".md").read_text()
    assert {p.name for p in parts.glob("*.md")} == {"t0.md", "t300.md", "t600.md"}
    assert mapped.count("Not summarized") == 2 and "/t600.md" in mapped
    assert "Demand increased thirty percent" in (parts / "t300.md").read_text() and "operator note" not in (parts / "t600.md").read_text()
    (frozen / "transcript-withheld.json").write_text(json.dumps({row["episode_id"]: "Takedown"}))
    site.build(frozen / "published", site_dir, "https://example.invalid", entities_file=vocabulary)
    assert not (site_dir / transcript_path).exists()
    assert not parts.exists()
    assert 'data-transcript="https://example.invalid/publisher-transcript"' in (site_dir / detail).read_text()
    assert (frozen / "runs" / run.name / source.name).read_bytes() == source.read_bytes()
    assert (frozen / "runs" / run.name / "editor.json").read_bytes() == path.read_bytes()
    prior = (pub / "episodes.json").read_bytes()
    support = edit["references"][0]["supporting_urls"][0]
    support["url"] = "https://private:token@example.invalid/methods"
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    with pytest.raises(ValueError, match="references.*without credentials"):
        published.export(run, tmp_path / "published", resolver=lambda rows: {})
    assert (pub / "episodes.json").read_bytes() == prior
    support["url"] = "https://example.invalid/methods"
    original_context = edit["references"][0]["context"]
    edit["references"][0]["context"] = "A good organization rewards people for finding mistakes and makes it safe to discuss uncertainty before decisions."
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    with pytest.raises(ValueError, match="references.*copied"):
        published.export(run, tmp_path / "published", resolver=lambda rows: {})
    assert (pub / "episodes.json").read_bytes() == prior
    edit["references"][0]["context"] = original_context
    edit["topics"] = ["unknown-topic"]
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    with pytest.raises(ValueError, match="unknown topic"):
        published.export(run, tmp_path / "published", resolver=lambda rows: {})
    assert (pub / "episodes.json").read_bytes() == prior
    edit["topics"] = []
    edit["key_insights"][0]["title"] = "Demand rose by 90%"
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    with pytest.raises(ValueError, match="number 90"):
        published.export(run, tmp_path / "published", resolver=lambda rows: {})
    assert (pub / "episodes.json").read_bytes() == prior
    edit["key_insights"][0]["title"] = "Reward correction"
    edit["dense_summary"][0]["text"] = "The guest says demand increased 90%."
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    with pytest.raises(ValueError, match="number 90"):
        published.export(run, tmp_path / "published", resolver=lambda rows: {})
    assert (pub / "episodes.json").read_bytes() == prior
    edit["dense_summary"][0]["text"] = "The guest links the process improvement to demand rising 30%."
    edit["key_insights"][0]["inference"] = "A good organization rewards people for finding mistakes and makes it safe to discuss uncertainty before decisions."
    path.write_text(json.dumps({"version": 1, "episodes": [edit]}))
    with pytest.raises(ValueError, match="copied"):
        published.export(run, tmp_path / "published", resolver=lambda rows: {})
    assert (pub / "episodes.json").read_bytes() == prior
    source.write_text(source.read_text() + "\nAdditional source material.\n")
    with pytest.raises(ValueError, match="fingerprint"):
        editor.load(run)


def test_stated_rule_home_insights_and_detail_summary_are_separate():
    insight = {"title": "Useful mechanism", "text": "Homepage insight text", "why_it_matters": "Practical implication",
               "speaker": "Guest", "start": 12, "end": 30, "companies": [], "inference": None}
    section = {"title": "Chronological section", "text": "Dense detail appears only on the episode page.", "start": 0, "end": 60}
    episode = {"id": "rss:edit", "title": "Example episode", "show": "Example show", "date": "2026-01-01",
               "published": "2026-01-01", "url": "https://example.invalid/episode", "page": "/episodes/rss_edit.html",
               "score": 7, "reason": "A useful conversation", "claims": [], "runs": [], "youtube_url": "https://www.youtube.com/watch?v=abcdefghijk",
               "apple_url": None, "spotify_url": None, "spotify_kind": None, "transcript_url": None,
               "key_insights": [insight], "dense_summary": [section], "editor_source": "whisper (youtube audio)", "_editor_clock": {"video": "abcdefghijk", "offset": 0},
               "show_image_url": "https://example.invalid/show.jpg"}
    fragment, detail = site.claims_fragment(episode), site.episode_page(episode)
    assert "Homepage insight text" in fragment and section["text"] not in fragment
    assert insight["text"] in detail and section["text"] in detail
    home = site.top_entry(episode, expand=True)
    assert "i.ytimg.com" not in home and episode["show_image_url"] not in home
    unbranded = {**episode, "show_image_url": None, "image_url": "https://example.invalid/episode.jpg"}
    assert 'src="/podcast-placeholder.svg"' in site.top_entry(unbranded, expand=True)
    assert 'src="https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg"' in detail and 'src="https://example.invalid/show.jpg"' not in detail
    assert "https://youtu.be/abcdefghijk?t=12" in fragment and "https://youtu.be/abcdefghijk?t=0" in detail
    encoded = site.episode_json(episode)
    assert encoded["key_insights"] == [insight] and encoded["dense_summary"] == [section]
    assert encoded["show_image_url"] == episode["show_image_url"]
    assert "## Key insights" in site.episode_md(episode) and section["text"] in site.episode_md(episode)
    podcast = {**episode, "editor_source": "whisper podcast audio", "_editor_clock": None}
    assert "https://youtu.be/abcdefghijk?t=12" not in site.claims_fragment(podcast) and "https://youtu.be/abcdefghijk?t=0" not in site.episode_page(podcast)
    assert "https://youtu.be/abcdefghijk?t=12" not in site.episode_md(podcast)
