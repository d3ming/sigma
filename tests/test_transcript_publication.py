import json

from sigma import transcript_publication

AT = "@"


def test_a_transcript_the_release_scanner_refuses_is_not_hosted(tmp_path, capsys):
    """Failure seen on release 0.4.0: hosted transcripts held an ad read's email address and phone number, and the release
    scanner over the built site refused the whole release. Such a transcript is not hosted; the build names the episode
    and the kind, never the value."""
    run = tmp_path / "runs" / "2026-12-01"
    run.mkdir(parents=True)
    episodes = {"rss:clean": "[00:01] Rates fell this week.\n", "rss:ad": f"[00:01] Write to hosts{AT}corp.org today.\n",
                "rss:phone": "[00:01] Call (212) 867-" + "5309 now.\n"}
    rows = []
    for i, (eid, body) in enumerate(episodes.items()):
        (run / f"{i}.md").write_text(f"# Episode\n\n## Transcript\n{body}")
        rows.append({"episode_id": eid, "has_transcript": True, "url": "https://podcast.example/e", "file": f"{i}.md"})
    (run / "manifest.json").write_text(json.dumps({"episodes": rows}))

    clean = transcript_publication.read(tmp_path, "2026-12-01", "rss:clean")
    assert transcript_publication.read(tmp_path, "2026-12-01", "rss:ad") is None
    assert transcript_publication.read(tmp_path, "2026-12-01", "rss:phone") is None
    out = capsys.readouterr().out
    assert clean is not None and clean[1] == "[00:01] Rates fell this week.\n"
    assert "rss:ad in 2026-12-01 not hosted: it holds email address" in out
    assert "rss:phone in 2026-12-01 not hosted: it holds phone number" in out
    assert "corp.org" not in out and "867" not in out
