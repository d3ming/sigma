import json

from sigma import library_map, published, site


def test_stated_rule_the_folder_covers_private_recordings_marks_them_and_points_at_exact_lines(tmp_path, monkeypatch):
    """Owner's rules: an agent pointed at the folder finds exact passages in published and unpublished recordings; unpublished ones
    are marked and never reach the site; the map hides no stretch; staleness is detectable."""
    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path))
    (tmp_path / "site.json").write_text(json.dumps({"base_url": "https://example.invalid"}))
    said = "".join(f"[0:{m:02d}:00] Speaker 1: Minute {m} of the talk.\n" for m in range(0, 30))
    for name, title in (("public", "Open talk"), ("private", "Closed talk")):
        run = tmp_path / "runs" / f"2026-01-0{len(name) - 5}-{name}"
        run.mkdir(parents=True)
        (run / "talk.md").write_text(f"# {title}\n\n## Transcript\n{said}")
        row = {"episode_id": f"rss:{name}", "file": "talk.md", "title": title, "source": "Example show", "published": "2026-01-02",
               "url": "https://example.invalid/e", "has_transcript": True}
        (run / "manifest.json").write_text(json.dumps({"kind": "custom", "episodes": [row]}))
        if name == "public":
            claim = {"claim": "Minute 9 mattered.", "speaker": "Jane Placeholder", "timestamp": 540, "ticker": [], "novelty": 1, "verifiable": 1}
            ranked = {"week_of": "2026-01-02", "run_dir": run.name, "ranked_by": "Editor", "episodes": [
                {**{k: row[k] for k in ("episode_id", "title", "source", "published", "url")}, "tier": 1, "rank": 1, "score": 7, "reason": "Useful.", "claims": [claim]}]}
            (run / "ranked.json").write_text(json.dumps(ranked))
            published.export(run, tmp_path / "published", resolver=lambda rows: {})

    assert library_map.refresh(tmp_path) and library_map.refresh(tmp_path) is None
    closed, opened = ((tmp_path / "library" / "episodes" / f"rss_{name}.md").read_text() for name in ("private", "public"))
    assert "UNPUBLISHED" in closed and "Public page" not in closed
    assert "UNPUBLISHED" not in opened and "https://example.invalid/episodes/rss_public.md" in opened
    assert "talk.md:13" in opened
    for first, last, start in ((4, 11, "0:00"), (12, 19, "8:00"), (20, 27, "16:00"), (28, 33, "24:00")):
        assert f"lines {first}–{last}" in closed and f"### {start}–" in closed
    site.build(tmp_path / "published", tmp_path / "out", "https://example.invalid")
    assert not [p for p in (tmp_path / "out").rglob("*") if p.is_file() and b"Closed talk" in p.read_bytes()]

    assert library_map.stale(tmp_path) == []
    (tmp_path / "runs" / "2026-01-02-private" / "talk.md").write_text("# Closed talk\n\n## Transcript\n[0:00:00] Shorter now.\n")
    assert library_map.stale(tmp_path) == ["changed: runs/2026-01-02-private/talk.md"]
