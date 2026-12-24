import json

from sigma import transcript_publication

AT = "@"


def test_a_transcript_the_release_scanner_refuses_is_not_hosted(tmp_path, capsys):
    """Failure seen on release 0.4.0: hosted transcripts held an ad read's email address and phone number, and the release
    scanner over the built site refused the whole release. Such a transcript is not hosted; the build names the episode
    and the kind, never the value."""
    run = tmp_path / "runs" / "2026-12-01"
    run.mkdir(parents=True)
    episodes = {"rss:clean": "[00:01] Rates fell this week.\n",
                "rss:guest": "[00:01] We bought a lab, and it is a third of our portfolio.\n",
                "rss:path": "[00:01] Open /Users" + "/someone/notes now.\n", "rss:ad": f"[00:01] Write to hosts{AT}corp.org today.\n",
                "rss:phone": "[00:01] Call (212) 867-" + "5309 now.\n"}
    rows = []
    for i, (eid, body) in enumerate(episodes.items()):
        (run / f"{i}.md").write_text(f"# Episode\n\n## Transcript\n{body}")
        rows.append({"episode_id": eid, "has_transcript": True, "url": "https://podcast.example/e", "file": f"{i}.md"})
    (run / "manifest.json").write_text(json.dumps({"episodes": rows}))

    clean = transcript_publication.read(tmp_path, "2026-12-01", "rss:clean")
    assert transcript_publication.read(tmp_path, "2026-12-01", "rss:ad") is None
    assert transcript_publication.read(tmp_path, "2026-12-01", "rss:phone") is None
    assert transcript_publication.read(tmp_path, "2026-12-01", "rss:path") is None
    # Failure seen 2026-12-24: 85 transcripts were withheld because a guest spoke of their own portfolio.
    assert transcript_publication.read(tmp_path, "2026-12-01", "rss:guest") is not None
    out = capsys.readouterr().out
    assert clean is not None and clean[1] == "[00:01] Rates fell this week.\n"
    assert "corp.org" not in out and "867" not in out
