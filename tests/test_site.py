"""`sigma site`: published/ in, the static website out. Rules come from AGENTS.md and the site notes, not from site.py."""
import html as _html
import json
import re
import shutil
import subprocess

import pytest

from tests.helpers import private_hits, run_manifest
from sigma import catalog, collection, markup, research, site
from sigma.cli import main

EP = "rss:aaa"
THEMES = {  # the resolved form themes.py exports
    "week_of": "2026-01-05", "run": "2026-01-05-weekly", "headline": "Chip supply stays tight <b>all year</b>",
    "themes": [{"title": "Capacity <i>sold out</i>", "summary": "Two executives said capacity is booked and agreed on timing.",
                "stance": "consensus", "tickers": ["NVDA", "private:Acme"], "episode_ids": [EP, "rss:bbb"],
                "came_up_in": {"episodes": 2, "of": 5},
                "evidence": [{"episode_id": EP, "claim_index": 0, "claim": "Chips <b>sold</b> out", "speaker": "Jane <i>Doe</i>",
                              "show": "Show A", "episode_title": "Boss", "timestamp": 3725, "link": "https://example.com/e?t=3725"},
                             {"episode_id": "rss:bbb", "claim_index": 0, "claim": "Orders are booked", "speaker": "Bo", "show": "Show B",
                              "episode_title": "U", "timestamp": 61, "link": None}]}]}


def make_published(root):
    """A weekly whose agent-written text is full of markup and a javascript: link."""
    d = root / "2026-01-05-weekly"
    d.mkdir(parents=True)
    run_manifest(d, "weekly")
    claim = {"ticker": ["NVDA", "private:Acme"], "claim": "Chips <b>sold</b> out", "speaker": "Jane <i>Doe</i>",
             "timestamp": 3725, "novelty": 2, "verifiable": 1}
    ranked = {"week_of": "2026-01-05", "notes": "2 fetched", "episodes": [
        {"episode_id": EP, "title": "<script>alert(1)</script> Boss", "url": "https://example.com/e", "source": "Show A",
         "tier": 1, "published": "2026-01-04", "score": 8, "reason": "Because <em>x</em>", "claims": [claim], "rank": 1}]}
    (d / "ranked.json").write_text(json.dumps(ranked))
    (d / "episodes.json").write_text(json.dumps([
        {"episode_id": EP, "title": "t", "source": "Show A", "has_transcript": True},
        {"episode_id": "rss:bbb", "title": "u", "source": "Show B", "has_transcript": False}]))
    rows = [{"episode_id": EP, "title": "<script>alert(1)</script> Boss", "show": "Show A", "published": "2026-01-04",
             "date": "2026-01-04", "tier": 1, "speaker": "Jane <i>Doe</i>", "timestamp": 3725, "text": "Chips <b>sold</b> out",
             "tickers": ["NVDA", "private:Acme"], "novelty": 2, "verifiable": 1, "source": "ranked", "run": d.name, "score": 8,
             "url": "https://example.com/e", "youtube_url": None, "transcript_url": "https://example.com/t",
             "link": "https://example.com/e?t=3725"},
            {"episode_id": EP, "title": "x", "show": "Show A", "speaker": "Bob", "timestamp": 5, "text": "No tickers",
             "tickers": ["AMD"], "run": d.name, "link": "javascript:alert(1)"}]
    (d / "claims.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (d / "themes.json").write_text(json.dumps(THEMES))


def make_daily(root):
    d = root / "2026-01-09-daily"
    d.mkdir(parents=True)
    run_manifest(d, "daily")
    (d / "selected.json").write_text(json.dumps({"episodes": [{"episode_id": "rss:ddd"}]}))
    (d / "report.json").write_text(json.dumps({"date": "2026-01-09", "title": "Daily agent run", "key_insights": ["x"],
                                               "episodes": [{"episode_id": "rss:ddd", "headline": "Chips are tight"}]}))
    row = {"episode_id": "rss:ddd", "title": "Daily Show Ep", "show": "Show D", "published": "2026-01-08", "speaker": "Sam",
           "timestamp": 61, "text": "Capacity is tight", "tickers": ["TSM"], "run": d.name, "url": "https://example.com/d",
           "link": "https://example.com/d?t=61"}
    inf_claim = {"episode_id": "rss:inf", "title": "Chart week", "show": "Show I", "published": "2026-01-08", "speaker": "host",
                 "timestamp": 95, "text": "Calls for a long above 180", "tickers": ["NVDA", "INFX"], "run": d.name, "url": "https://example.com/i",
                 "link": "https://example.com/i"}  # the library writes influencer claims to claims.jsonl too
    (d / "claims.jsonl").write_text(json.dumps(row) + "\n" + json.dumps(inf_claim) + "\n")
    (d / "scores-influencer.json").write_text(json.dumps({"week_of": "2026-01-09", "rubric": 1, "episodes": [  # a 10 would top any ranking
        {"episode_id": "rss:inf", "title": "Chart week", "url": "https://example.com/i", "source": "Show I", "tier": 2, "published": "2026-01-08",
         "score": 10, "reason": "Levels on two names", "rank": 1,
         "claims": [{"ticker": ["NVDA", "INFX"], "claim": "Calls for a long above 180", "speaker": "host", "timestamp": 95}]}]}))
    (d / "episodes.json").write_text(json.dumps([
        {"episode_id": "rss:inf", "title": "Chart week", "source": "Show I", "style": "influencer", "has_transcript": True},
        {"episode_id": "rss:inf2", "title": "Unscored chart week", "source": "Show I", "style": "influencer"}]))


def make_people(root):
    d = root / "2026-01-12-daily"
    d.mkdir(parents=True)
    run_manifest(d, "daily")
    (d / "report.json").write_text(json.dumps({"date": "2026-01-12", "episodes": [{"episode_id": "rss:eee", "headline": "AWS"}]}))
    base = {"episode_id": "rss:eee", "title": "Jassy on AWS", "show": "Show E", "published": "2026-01-11", "date": "2026-01-11",
            "run": d.name, "url": "https://example.com/e", "youtube_url": "https://www.youtube.com/watch?v=abcdefghijk",
            "transcript_url": "https://www.youtube.com/watch?v=abcdefghijk", "tier": 1, "novelty": 3, "verifiable": 2, "score": 9}
    (d / "episodes.json").write_text(json.dumps([{"episode_id": "rss:eee", "title": "Jassy on AWS", "source": "Show E", "has_transcript": True,
                                                  "youtube_id": "abcdefghijk", "transcript_source": "youtube-captions"}]))
    rows = [{**base, "speaker": "Andy Jassy (Amazon CEO)", "timestamp": 1506, "text": "Capacity is sold out", "tickers": ["AMZN", "NVDA"],
             "link": "https://www.youtube.com/watch?v=abcdefghijk&t=1506s"},
            {**base, "speaker": "host", "timestamp": 10, "text": "Welcome back", "tickers": [], "link": "https://example.com/e"}]
    (d / "claims.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def make_speakers(root):
    """One episode whose claims are attributed in every shape the agents write; only named people get a page."""
    d = root / "2026-01-13-daily"
    d.mkdir(parents=True)
    run_manifest(d, "daily")
    (d / "report.json").write_text(json.dumps({"date": "2026-01-13", "episodes": [{"episode_id": "rss:fff", "headline": "Panel"}]}))
    who = ["Sam Altman", "host (Andrew Ross Sorkin)", "guest (Intel CTO Pushkar Ranade)", "host", "unknown (panelist)", "CNBC anchor",
           "analyst (New Street Research)", "SemiAnalysis analyst (Howie or Sherry Zhang)", None]
    rows = [{"episode_id": "rss:fff", "title": "Panel", "show": "Show F", "published": "2026-01-12", "run": d.name,
             "url": "https://example.com/f", "speaker": sp, "timestamp": 10 + n, "text": f"Line {n}", "tickers": [],
             "link": "https://example.com/f"} for n, sp in enumerate(who)]
    (d / "claims.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def visible(h: str) -> str:
    h = re.sub(r"<(script|style)\b.*?</\1>", " ", h, flags=re.S)
    return _html.unescape(re.sub(r"<[^>]+>", " ", h))


def build(tmp_path, *extra):
    pub = tmp_path / "published"
    for make in (make_published, make_daily, make_people, make_speakers):
        make(pub)
    out = tmp_path / "dist"
    main(["site", "--out", str(out), "--published", str(pub), *extra])
    return out


@pytest.fixture(autouse=True)
def no_real_entities(tmp_path, monkeypatch):
    """`sigma site` reads entities.json from the data root; point it at an empty file so the fixture shows stay untagged."""
    (tmp_path / "entities.json").write_text("{}")
    (tmp_path / "site.json").write_text('{"base_url": "https://example.invalid"}\n')
    monkeypatch.setenv("SIGMA_DATA_ROOT", str(tmp_path))


def test_site_pages_are_safe_plain_and_linked(tmp_path, capsys):
    """What a reader, or an agent crawling llms.txt, finds: agent text is never trusted as HTML, no internal vocabulary
    reaches a page, every advertised file exists."""
    out = build(tmp_path)
    assert "[site] built 4 runs" in capsys.readouterr().out
    assert not (out / "tickers" / "Acme.html").exists() and not (out / "about.html").exists()  # private:Acme gets no page
    run = (out / "runs/2026-01-05-weekly/index.html").read_text()
    assert "<script>alert" not in run and "&lt;script&gt;alert(1)&lt;/script&gt;" in run
    assert "<b>sold</b>" not in run and "1:02:05" in run and "Week of Jan 5, 2026" in run and "Transcript" not in run
    assert "javascript:" not in (out / "tickers/AMD.html").read_text()  # a link the agent wrote with that scheme is dropped
    assert "Chips" in (out / "tickers/NVDA.html").read_text() and "No tickers" not in (out / "tickers/NVDA.html").read_text()
    assert "No tickers" in (out / "tickers/AMD.html").read_text()
    assert "<script>alert" not in (out / "episodes/rss_aaa.html").read_text()
    dmd = (out / "runs/2026-01-09-daily.md").read_text()
    assert "Friday, Jan 9, 2026" in dmd and "Capacity is tight" in dmd and "0:01:01" not in dmd and "1:01" in dmd
    home, md = (out / "index.html").read_text(), (out / "index.md").read_text()
    assert "<h1>Podcasts & YouTube</h1>" in home
    assert "## Podcasts & YouTube" in md and "/runs/2026-01-12-daily.md" in md
    assert (out / "runs/2026-01-12-daily.md").exists()
    assert "/runs/2026-01-12-daily/claims.jsonl" in (out / "runs.json").read_text()
    assert "Weekly issues" in home and "Daily issues" not in home and "Latest issue" not in home and "/runs/2026-01-09-daily/" not in home and 'href="/runs.json"' in home
    assert not private_hits(home) and '<a class="brand" href="/">Sigma</a>' in home
    banned = re.compile(r"\b(agents?|whisper|novelty|verifiable|tiers?|fetched|grounded|pipeline|transcripts?|2026-01-05-weekly|"
                        r"2026-01-09-daily|score|about)\b", re.I)
    for f in out.rglob("*.html"):
        text = visible(f.read_text()).replace("Public transcript", "")
        assert not banned.search(text), (f, banned.search(text).group(0))
    idx = json.loads((out / "runs.json").read_text())
    assert idx["runs"][-1] == {"run": "2026-01-05-weekly", "kind": "weekly", "date": "2026-01-05", "episodes": 1, "claims": 2,
                               "page": "/runs/2026-01-05-weekly/", "claims_path": "/runs/2026-01-05-weekly/claims.jsonl",
                               "themes_path": "/runs/2026-01-05-weekly/themes.json"}
    assert len((out / "claims.jsonl").read_text().splitlines()) == 2 + 1 + 2 + 9
    llms = (out / "llms.txt").read_text()
    assert llms.startswith("# Sigma\n\n> ") and "## Start here" in llms and "## Indexes" in llms
    links = re.findall(r"\]\((https://example\.invalid[^)]*)\)", llms)
    assert links
    for u in links:  # every link in llms.txt points at a file that was built
        assert (out / markup.file_of(u.replace("https://example.invalid", ""))).exists(), u
    assert "/claims.jsonl" in llms and "/llms-full.txt" in llms and "/tickers/NVDA.md" in llms
    full = (out / "llms-full.txt").read_text()
    assert full.index("Jan 13, 2026") < full.index("Jan 12, 2026") < full.index("Jan 9, 2026") < full.index("Week of Jan 5, 2026")
    assert "Capacity is sold out — **Andy Jassy (Amazon CEO)**, [25:06](https://youtu.be/abcdefghijk?t=1506)" in full
    for f in out.rglob("*.html"):  # every page has a Markdown twin, announced in its head
        if f.name.endswith(".claims.html"):  # bare fragments a home-page row loads, not pages
            continue
        rel = "/" + f.relative_to(out).as_posix()
        url = "/" if rel == "/index.html" else rel[:-len("index.html")] if rel.endswith("/index.html") else rel
        assert (out / markup.file_of(markup.md_of(url))).exists(), f
        assert f'<link rel="alternate" type="text/markdown" href="{markup.md_of(url)}">' in f.read_text(), f
    for f in list(out.rglob("*.md")) + [out / "llms.txt", out / "llms-full.txt"]:
        text = f.read_text()
        assert not re.search(r"\b(novelty|verifiable|score|tier)\b", text, re.I), f
        assert "javascript:" not in text and not re.search(r"(?<!\\)<script", text), f
    sm = (out / "sitemap.xml").read_text()
    locs = re.findall(r"<loc>([^<]+)</loc>", sm)
    assert "https://example.invalid/tickers/" not in locs and "https://example.invalid/board/" not in locs
    for old in ("tickers", "board"):
        assert 'content="0; url=/sentiment/"' in (out / old / "index.html").read_text() and "/sentiment.md" in (out / f"{old}.md").read_text()
    assert "Deprecated" in (out / "sentiment/index.html").read_text() and 'href="/sentiment/" aria-current="page">Sentiment</a>' not in (out / "sentiment/index.html").read_text()
    for path in ["/", "/index.md", "/sentiment/", "/sentiment.md", "/tickers/NVDA.html", "/people/andy-jassy.md", "/episodes/rss_eee.html",
                 "/runs/2026-01-12-daily.md", "/llms.txt"]:
        assert "https://example.invalid" + path in locs, path
    assert "<lastmod>2026-01-11</lastmod>" in sm and len(locs) == len(set(locs))
    robots = (out / "robots.txt").read_text()
    assert "Disallow" not in robots and "Sitemap: https://example.invalid/sitemap.xml" in robots


def test_historical_claim_keeps_its_seek_time_across_site_exports(tmp_path):
    """Failure-seen: a rebuild published the old YouTube watch links from claims.jsonl."""
    pub, out = tmp_path / "published", tmp_path / "dist"
    make_people(pub)
    source = pub / "2026-01-12-daily" / "claims.jsonl"
    original = source.read_bytes()
    main(["site", "--out", str(out), "--published", str(pub)])
    url = "https://youtu.be/abcdefghijk?t=1506"
    assert f'href="{url}"' in (out / "people/andy-jassy.html").read_text()
    assert f"[25:06]({url})" in (out / "people/andy-jassy.md").read_text()
    for path in ("claims.jsonl", "runs/2026-01-12-daily/claims.jsonl"):
        rows = [json.loads(line) for line in (out / path).read_text().splitlines()]
        assert next(c for c in rows if c["text"] == "Capacity is sold out")["link"] == url
    assert source.read_bytes() == original


def test_site_people_shows_and_claim_ids(tmp_path):
    """Only named people get a page, claim ids are stable, absolute URLs follow --base-url."""
    out = build(tmp_path, "--base-url", "https://example.test/")
    rows = [json.loads(line) for line in (out / "claims.jsonl").read_text().splitlines()]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)) == 14 and "2026-01-12-daily:rss:eee:1" in ids
    j = next(r for r in rows if r["id"] == "2026-01-12-daily:rss:eee:1")
    assert j["person"] == "Andy Jassy" and j["role"] == "Amazon CEO" and j["speaker"] == "Andy Jassy (Amazon CEO)"
    assert j["episode_page"] == "https://example.test/episodes/rss_eee.html" and j["person_page"] == "https://example.test/people/andy-jassy.html"
    assert j["ticker_pages"] == {"AMZN": "https://example.test/tickers/AMZN.html", "NVDA": "https://example.test/tickers/NVDA.html"}
    assert j["novelty"] == 3 and j["tier"] == 1  # the raw feed keeps the fields the pages hide
    assert next(r for r in rows if r["id"] == "2026-01-12-daily:rss:eee:2")["person"] is None  # "host" is a role, not a person
    assert not any(k.startswith("_") for r in rows for k in r)
    assert not private_hits((out / "llms.txt").read_text(), (out / "sitemap.xml").read_text())
    again = build(tmp_path / "again", "--base-url", "https://example.test/")
    assert ids == [json.loads(line)["id"] for line in (again / "claims.jsonl").read_text().splitlines()]
    ppl = json.loads((out / "people.json").read_text())["people"]
    assert sorted(p["name"] for p in ppl) == ["Andrew Ross Sorkin", "Andy Jassy", "Pushkar Ranade", "Sam Altman"]  # roles, firms, "Howie or Sherry" are not people
    jassy = next(p for p in ppl if p["slug"] == "andy-jassy")
    assert jassy["claims"] == 1 and jassy["roles"] == ["Amazon CEO"] and jassy["page"] == "https://example.test/people/andy-jassy.html"
    md = (out / "people/andy-jassy.md").read_text()
    assert md.startswith("# Andy Jassy\n") and "Role: Amazon CEO" in md and "Jassy on AWS" in md and "[25:06](" in md
    assert not list((out / "people").glob("host*")) and not (out / "people/unknown.html").exists()
    eps = json.loads((out / "episodes.json").read_text())["episodes"]
    e = next(x for x in eps if x["episode_id"] == "rss:eee")
    assert e["claims"] == 2 and e["issues"] == ["2026-01-12-daily"]
    assert next(x for x in eps if x["episode_id"] == "rss:bbb")["page"] is None  # listed, but it has no claims
    ep_md = (out / "episodes/rss_eee.md").read_text()
    assert "Welcome back" in ep_md and "Capacity is sold out" in ep_md and "[YouTube](https://www.youtube.com/watch?v=abcdefghijk)" in ep_md
    shows = {s["show"]: s for s in json.loads((out / "shows.json").read_text())["shows"]}
    assert shows["Show E"]["claims"] == 2 and shows["Show E"]["episodes"][0]["episode_id"] == "rss:eee"
    show_html = (out / "shows/show-e.html").read_text()
    assert "Jassy on AWS" in show_html and "Capacity is sold out" in show_html and "Show B" not in show_html
    jassy_html = (out / "people/andy-jassy.html").read_text()
    assert '<a href="/shows/show-e.html">Show E</a>' in jassy_html and 'href="/episodes/rss_eee.html"' in jassy_html


ENTITIES = {
    "topic_groups": [{"id": "g", "name": "G", "topics": ["ai", "chips"]}], "topic_names": {"ai": "AI", "chips": "Chips"},
    "show_topics": {"show-e": ["ai", "chips", "bogus"]},
    "companies": {"amazon": {"name": "Amazon", "kind": "public", "ticker": "AMZN", "aliases": ["AWS"]}},
    "people": {"andy-jassy": {"name": "Andy Jassy", "affiliations": [{"company": "amazon", "role": "CEO"}]}},
    "lenses": {"signals": {"name": "Signals", "mark": "S", "about": "Public market signals", "topics": ["ai", "chips"], "public_ticker": 1}}}


def test_entities_filter_shows_companies_and_lenses(tmp_path):
    """Stated rules: shows are found by topic, an episode is found through the company it is about
    (a speaker's employer counts), and each episode carries only the public Signals lens."""
    pub = tmp_path / "published"
    make_published(pub)
    make_people(pub)
    one = pub / "2026-01-20-collection"
    one.mkdir()
    run_manifest(one, "custom")
    ranked = json.loads((pub / "2026-01-05-weekly" / "ranked.json").read_text())
    (one / "ranked.json").write_text(json.dumps({**ranked, "week_of": "2026-01-20", "title": "A chosen set"}))
    out = tmp_path / "dist"
    main(["site", "--out", str(out), "--published", str(pub)])
    assert 'id="chips"' not in (out / "shows/index.html").read_text() and "lensbar" not in (out / "index.html").read_text()  # no entities, no filters
    (tmp_path / "entities.json").write_text(json.dumps(ENTITIES))
    main(["site", "--out", str(out), "--published", str(pub)])
    index = (out / "shows/index.html").read_text()
    ai, chips, other = index.index('id="ai"'), index.index('id="chips"'), index.index('id="other"')
    assert ai < index.index("Show E") < chips < other < index.index("Show A")  # Show E under both tags, untagged last
    assert '<a href="/shows/?topic=chips#chips">Chips</a>' in (out / "shows/show-e.html").read_text()
    show_e = next(s for s in json.loads((out / "shows.json").read_text())["shows"] if s["show"] == "Show E")
    assert show_e["tags"] == ["ai", "chips"] and show_e["lenses"] == ["signals"]
    co = (out / "companies/amazon.html").read_text()  # Jassy's employer: the episode is about Amazon though he is the only speaker
    assert 'href="/episodes/rss_eee.html"' in co and 'href="/people/andy-jassy.html">Andy Jassy</a> (CEO)' in co
    assert '<a href="/companies/amazon.html">Amazon</a> · CEO' in (out / "people/andy-jassy.html").read_text()
    assert next(c for c in json.loads((out / "companies.json").read_text())["companies"] if c["id"] == "amazon")["episodes"] == 1
    rows = {e["i"]: e for e in json.loads((out / "find-index.json").read_text())["eps"]}
    assert rows["/episodes/rss_eee.html"]["c"] == ["amazon"] and rows["/episodes/rss_eee.html"]["l"] == ["signals"]
    assert rows["/episodes/rss_aaa.html"]["l"] == ["signals"]  # a public ticker claim, no AI topic
    assert 'class="mark signals"' in (out / "index.html").read_text() and "lensbar" not in (out / "index.html").read_text() and 'data-lens="si"' not in (out / "index.html").read_text()
    home = (out / "index.html").read_text()
    assert "<h2>Special issues</h2>" in home and "A chosen set" in home and "Week of Jan 20" not in home
    tk = {t["symbol"]: t for t in json.loads((out / "tickers.json").read_text())["tickers"]}
    assert tk["NVDA"]["claims"] == 2 and tk["NVDA"]["latest_date"] == "2026-01-11" and tk["NVDA"]["md"] == "https://example.invalid/tickers/NVDA.md"


def test_podcasts_and_youtube_share_a_timestamp_sorted_feed_and_x_stays_separate(tmp_path, monkeypatch):
    """One podcast/video feed, written rating-first (newest inside each score: the home default, with Newest one click away). Failure-seen: an editor-only interview advertised a missing expansion fragment; live cards fetched megabyte show originals; metadata-only publisher transcript links disappeared."""
    (tmp_path / "entities.json").write_text(json.dumps(ENTITIES))
    pub = tmp_path / "published"
    for make in (make_published, make_daily, make_people, make_speakers):
        make(pub)
    import base64
    from sigma.show_art import cache_file

    cache = tmp_path / "show-art"
    cache.mkdir()
    monkeypatch.setenv("SIGMA_SHOW_ART_CACHE", str(cache))
    compact = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    art_urls = ["https://example.com/podcast-original.png", "https://example.com/creator-original.png"]
    for folder, url in zip(("2026-01-05-weekly", "2026-01-09-daily"), art_urls):
        metadata = pub / folder / "episodes.json"
        entries = json.loads(metadata.read_text())
        for entry in entries:
            entry.update(show_image_url=url, image_url="https://example.com/episode-large.jpg")
        metadata.write_text(json.dumps(entries))
        cache_file(url, cache).write_bytes(compact)
    weekly_path = pub / "2026-01-05-weekly" / "ranked.json"
    weekly = json.loads(weekly_path.read_text())
    weekly["episodes"][0]["published"] = "2026-01-09T20:30:00+00:00"
    weekly_path.write_text(json.dumps(weekly))
    claims_path = pub / "2026-01-05-weekly" / "claims.jsonl"
    claims = [json.loads(line) for line in claims_path.read_text().splitlines()]
    for claim in claims:
        if claim.get("episode_id") == EP:
            claim["published"] = "2026-01-09T20:30:00+00:00"
    claims_path.write_text("".join(json.dumps(claim) + "\n" for claim in claims))
    influencer_path = pub / "2026-01-09-daily" / "scores-influencer.json"
    influencer = json.loads(influencer_path.read_text())
    influencer["episodes"][0]["published"] = "2026-01-09T17:00:00+00:00"
    influencer["episodes"].extend([
        {"episode_id": "rss:inf4", "title": "Creator four", "source": "Show I", "published": "2026-01-09T18:00:00+00:00", "score": 4, "claims": []},
        {"episode_id": "rss:inf3", "title": "Creator three", "source": "Show I", "published": "2026-01-09T19:00:00+00:00", "score": 3, "claims": []},
    ])
    influencer_path.write_text(json.dumps(influencer))
    weekly_path = pub / "2026-01-05-weekly" / "ranked.json"
    weekly = json.loads(weekly_path.read_text())
    weekly["episodes"].extend([
        {"episode_id": "rss:pod4", "title": "Interview four", "source": "Show A", "published": "2026-01-09T18:30:00+00:00", "score": 4, "claims": []},
        {"episode_id": "rss:pod3", "title": "Interview three", "source": "Show A", "published": "2026-01-09T19:30:00+00:00", "score": 3, "claims": []},
    ])
    weekly_path.write_text(json.dumps(weekly))
    episodes_path = pub / "2026-01-09-daily" / "episodes.json"
    episodes = json.loads(episodes_path.read_text())
    creator_insights = [{"title": "Pricing limits", "text": "The creator distinguishes usage from revenue.",
                         "why_it_matters": "", "speaker": "Creator", "start": 1, "end": 3,
                         "companies": [], "inference": None}]
    creator_summary = [{"title": "Pricing", "text": "The discussion follows the limits on revenue conversion.",
                        "start": 0, "end": 5}]
    for episode in episodes:
        if episode.get("episode_id") == "rss:inf":
            episode["published"] = "2026-01-09T17:00:00+00:00"
            episode.update(key_insights=creator_insights, dense_summary=creator_summary)
    episodes.append({"episode_id": "rss:inf3", "title": "Creator three", "source": "Show I", "style": "influencer",
                     "published": "2026-01-09T19:00:00+00:00", "key_insights": creator_insights, "dense_summary": creator_summary})
    episodes.append({"episode_id": "rss:pod4", "title": "Interview four", "source": "Show A",
                     "published": "2026-01-09T18:30:00+00:00", "transcript_url": "https://example.com/public-podcast.vtt",
                     "key_insights": [{**creator_insights[0], "speaker": "Guest"}], "dense_summary": creator_summary})
    episodes_path.write_text(json.dumps(episodes))
    earnings = pub / "2026-01-09-earnings"
    earnings.mkdir()
    run_manifest(earnings, "custom")
    (earnings / "scores.json").write_text(json.dumps({"week_of": "2026-01-09", "rubric": 2, "episodes": []}))
    (earnings / "scores-influencer.json").write_text(json.dumps({"week_of": "2026-01-09", "rubric": 1, "episodes": [
        {"episode_id": "yt:amazon", "title": "Amazon earnings", "source": "Show I", "published": "2026-01-09T21:00:00+00:00",
         "url": "https://www.youtube.com/watch?v=amazon", "score": 8,
         "claims": [{"ticker": ["AMZN"], "claim": "Retail demand remains strong.", "speaker": "host", "timestamp": 20}]},
        {"episode_id": "yt:google", "title": "Google earnings", "source": "Show I", "published": "2026-01-10T01:02:32+00:00",
         "url": "https://www.youtube.com/watch?v=google", "score": 7,
         "claims": [{"ticker": ["GOOG"], "claim": "Cloud demand remains strong.", "speaker": "host", "timestamp": 30}]}]}))
    (earnings / "episodes.json").write_text(json.dumps([
        {"episode_id": "yt:amazon", "title": "Amazon earnings", "source": "Show I", "style": "influencer", "published": "2026-01-09T21:00:00+00:00"},
        {"episode_id": "yt:google", "title": "Google earnings", "source": "Show I", "style": "influencer", "published": "2026-01-10T01:02:32+00:00"}]))
    (earnings / "claims.jsonl").write_text("".join(json.dumps({"episode_id": eid, "title": title, "show": "Show I", "published": published,
        "run": earnings.name, "speaker": "host", "timestamp": 1, "text": title, "tickers": [], "link": ""}) + "\n"
        for eid, title, published in (("yt:amazon", "Amazon earnings", "2026-01-09T21:00:00+00:00"),
                                      ("yt:google", "Google earnings", "2026-01-10T01:02:32+00:00"))))
    editions = pub / "x" / "editions"
    editions.mkdir(parents=True)
    (editions / "2026-01-09.json").write_text(json.dumps({"date": "2026-01-09", "headline": "X edition", "signals": [], "posts": [
        {"id": "1", "handle": "someone", "cashtags": []}]}))
    out = tmp_path / "dist"
    main(["site", "--out", str(out), "--published", str(pub)])

    home = (out / "index.html").read_text()
    feed = home.split('<ol class="top" id="top">', 1)[1].split("</ol>", 1)[0]
    assert "Boss" in feed and "Chart week" in feed and "Amazon earnings" in feed and "Google earnings" in feed
    cards = re.findall(r'<li class="entry[^\"]*".*?</li>', feed, re.S)
    assert cards and all('class="epc-t"' in row and 'aria-expanded="false"' in row and 'class="epb"' in row and " hidden>" in row
                        for row in cards)
    google_row = next(row for row in cards if "Google earnings" in row)
    assert 'data-d="2026-01-09"' in google_row
    assert '<time class="entry-date" datetime="2026-01-09">Jan 9, 2026</time>' in google_row and "Show I" in google_row
    assert f'data-src="{site.claims_path("yt:google")}"' in google_row and 'class="claims influencer"' not in google_row
    creator_without_claims = next(row for row in cards if "Creator four" in row)
    assert "No transcript claims are available." in creator_without_claims and 'aria-expanded="false"' in creator_without_claims
    podcast_without_claims = next(row for row in cards if "Interview four" in row)
    assert f'data-src="{site.claims_path("rss:pod4")}"' in podcast_without_claims and 'aria-expanded="false"' in podcast_without_claims
    assert 'href="https://example.com/public-podcast.vtt"' in podcast_without_claims
    assert "Public transcript" in podcast_without_claims and "Public transcript" not in creator_without_claims
    public_episodes = {e["episode_id"]: e for e in json.loads((out / "episodes.json").read_text())["episodes"]}
    assert public_episodes["rss:pod4"]["transcript_url"] == "https://example.com/public-podcast.vtt"
    editor_fragment = (out / markup.file_of(site.claims_path("rss:pod4") + ".html")).read_text()
    assert "Pricing limits" in editor_fragment and "The creator distinguishes usage from revenue." in editor_fragment
    assert "The discussion follows the limits on revenue conversion." not in editor_fragment
    google_page = (out / markup.file_of(catalog.episode_path("yt:google"))).read_text()
    assert "Show I · Jan 9, 2026" in google_page
    find_rows = {e["i"]: e for e in json.loads((out / "find-index.json").read_text())["eps"]}
    assert catalog.episode_path("yt:amazon") in find_rows and catalog.episode_path("yt:google") in find_rows, sorted(find_rows)
    assert catalog.episode_path(EP) in find_rows
    assert "Interview four" in feed and "Creator four" in feed
    assert "Interview three" not in feed and "Creator three" not in feed
    assert feed.index("Chart week") < feed.index("Boss")  # rating first: Chart week is 10/10, Boss is 8/10
    assert 'data-s="8"' in feed and 'data-s="10"' in feed
    assert 'data-s="4"' in feed
    assert "Rated 4 out of 10." in home and "worth an hour" not in home
    creator = site.creators.Creator("show-i", "Ivy Creator", ["show-i"])
    creator_videos, _ = site.creator_items(creator, {
        "four": {"id": "four", "score": 4, "show": "Show I"},
        "three": {"id": "three", "score": 3, "show": "Show I"},
    }, {}, {"show i": "show-i"})
    assert [e["id"] for e in creator_videos] == ["four"]
    assert '<option value="4">Rated 4+</option>' in (out / "find/index.html").read_text()
    nav = home.split('<nav aria-label="Main">', 1)[1].split("</nav>", 1)[0]
    assert 'href="/"' in nav and 'href="/research/"' in nav and 'href="/find/"' in nav
    assert 'href="/x/">X</a>' not in nav and 'href="/sentiment/">Sentiment</a>' not in nav and 'aria-label="Menu"' not in home
    social_redirect = (out / "social" / "index.html").read_text()
    assert 'content="0; url=/"' in social_redirect
    assert "Moved to [the home page](/index.md)." in (out / "social.md").read_text()

    x_home = (out / "x" / "index.html").read_text()
    assert "X edition" in x_home and "Chart week" not in x_home and "Boss" not in x_home
    assert "Deprecated" in x_home and ">Today<" not in x_home
    assert '<a href="/x/" aria-current="page"><span class="mark x"' in x_home
    for path in ("x/week/index.html", "x/archive/index.html", "x/2026-01-09/index.html"):
        page = (out / path).read_text()
        assert 'href="/x/" aria-current="page"><span class="mark x"' in page
        assert "Chart week" not in page and "Boss" not in page
    assert "Chart week" not in (out / "claims.jsonl").read_text() and "Calls for a long" not in (out / "llms-full.txt").read_text()
    assert not any(x["episode_id"] in ("rss:inf", "rss:inf2") for x in json.loads((out / "episodes.json").read_text())["episodes"])
    social_json = {e["episode_id"]: e for e in json.loads((out / "social/episodes.json").read_text())["episodes"]}
    assert social_json["rss:inf"]["key_insights"] == creator_insights
    assert social_json["rss:inf"]["dense_summary"] == creator_summary
    assert social_json["rss:inf"]["style"] == "influencer" and social_json["rss:inf"]["score"] == 10
    assert "rss:inf3" not in social_json and EP not in social_json
    assert "Show I" not in (out / "shows.json").read_text() and "Show I" not in (out / "episodes.md").read_text()
    assert "Chart week" not in (out / "runs/2026-01-09-daily.md").read_text()
    tickers = {t["symbol"]: t for t in json.loads((out / "tickers.json").read_text())["tickers"]}
    assert tickers["NVDA"]["claims"] == 2 and "INFX" not in tickers
    nvda = (out / "tickers/NVDA.html").read_text()
    assert "Calls for a long above 180" in nvda and nvda.index("Chips") < nvda.index("<h2>Social</h2>") < nvda.index("Calls for a long")
    assert "Calls for a long above 180" in (out / "tickers/INFX.html").read_text()
    episode = (out / "episodes/rss_inf.html").read_text()
    assert "Rated as social commentary" in episode and "Rated 10 out of 10 as social commentary." in episode
    assert "Unscored chart week" not in home
    assert "Social" in (out / "tickers/NVDA.md").read_text() and "Calls for a long above 180" in (out / "tickers/NVDA.md").read_text()
    home_md = (out / "index.md").read_text()
    assert "Creator four" in home_md and "Creator three" not in home_md

    images = re.findall(r'<img class="episode-image" src="([^"]+)"', home)
    assert len(images) >= 2 and all(image.startswith("/show-art/") or image == "/podcast-placeholder.svg" for image in images)
    prepared = [image for image in images if image.startswith("/show-art/")]
    assert len(set(prepared)) == 1 and (out / prepared[0].lstrip("/")).read_bytes() == compact
    assert "/podcast-placeholder.svg" in images
    assert (out / "podcast-placeholder.svg").read_text().startswith("<svg")
    assert not any(url in home for url in art_urls)
    assert social_json["rss:inf"]["show_image_url"] == art_urls[1]
    public_episodes = {e["episode_id"]: e for e in json.loads((out / "episodes.json").read_text())["episodes"]}
    assert public_episodes[EP]["show_image_url"] == art_urls[0]
    assert 'src="https://example.com/episode-large.jpg"' in (out / "episodes/rss_aaa.html").read_text()
    monkeypatch.setenv("SIGMA_SHOW_ART_CACHE", str(tmp_path / "empty-art-cache"))
    main(["site", "--out", str(out), "--published", str(pub)])
    empty_home = (out / "index.html").read_text()
    assert "Boss" in empty_home and "Chart week" in empty_home
    assert set(re.findall(r'<img class="episode-image" src="([^"]+)"', empty_home)) == {"/podcast-placeholder.svg"}
    assert 'alt="Show artwork unavailable"' in empty_home
    assert empty_home.count('class="episode-head show-identity"') == empty_home.count('class="episode-image"')
    assert not any(url in empty_home for url in art_urls)


def test_updated_line_is_pacific_time(monkeypatch):
    """'Updated Oct 27, 9:12 PM PT'. Worked by hand: Pacific is UTC-7 in October (daylight time) and UTC-8 in January; a date alone stays a date."""
    monkeypatch.setattr(site, "SITE_YEAR", 2026)  # the build sets it to the newest data's year, which is then left off
    assert site.updated_text("2026-10-27T02:26:20Z") == "Updated Oct 26, 7:26 PM PT"
    assert site.updated_text("2026-01-13T03:30:00Z") == "Updated Jan 12, 7:30 PM PT"
    assert site.updated_text("2026-10-26") == "Updated Oct 26"


def test_creator_page_lists_videos_and_x_posts_with_a_view_and_is_linked_from_both(tmp_path, monkeypatch):
    """A creator page joins their YouTube videos and X posts; the home feed links to it and a post's handle links back."""
    (tmp_path / "sources.yaml").write_text("sources:\n  - {id: show-i, name: Show I, tier: 2, style: influencer, youtube: 'https://y.example/c'}\n")
    (tmp_path / "creators.json").write_text(json.dumps({"creators": [{"id": "show-i", "name": "Ivy Creator", "sources": ["show-i"], "x": ["Someone"]}]}))
    pub = tmp_path / "published"
    (pub / "x/stances").mkdir(parents=True)
    (pub / "x/editions").mkdir()
    rows = [{"key": f"p-{i}", "labels": [{"ticker": t, "stance": s, "reason": "r"}], "id": i, "handle": "someone", "date": "2026-01-10"}
            for i, t, s in (("11", "NVDA", 1), ("12", "AMD", 0))]
    (pub / "x/stances/2026-01-10.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    (pub / "x/editions/2026-01-10.json").write_text(json.dumps({"date": "2026-01-10", "headline": "A day", "signals": [], "posts": [
        {"id": "11", "handle": "someone", "cashtags": []}]}))
    out = build(tmp_path)
    h = (out / "creators/show-i.html").read_text()
    assert "<h1>Ivy Creator</h1>" in h and "Chart week" in h and 'href="https://x.com/someone/status/11"' in h and "/status/12" not in h
    assert h.index("/status/11") < h.index("Chart week") and 'href="/tickers/NVDA.html"' in h  # Jan 10 before Jan 8
    assert 'href="/creators/show-i.html">Show I</a>' in (out / "index.html").read_text()
    assert 'href="/creators/show-i.html">@someone</a>' in (out / "x/2026-01-10/index.html").read_text()
    assert "@someone on X" in (out / "creators/show-i.md").read_text() and "/creators/show-i.md" in (out / "sitemap.xml").read_text()


def test_a_claim_with_a_raw_u2028_in_its_text_is_still_read(tmp_path):
    """failure-seen (the scanner's first X scan; reproduced on the site's read_jsonl, now catalog.read_jsonl): json.dumps(ensure_ascii=False) writes U+2028
    raw, str.splitlines() breaks the line there, and the half-line fails to parse and is skipped: the claim vanished from the site."""
    p = tmp_path / "claims.jsonl"
    p.write_text("\n".join(json.dumps(c, ensure_ascii=False) for c in ({"id": 1, "text": "a\u2028b"}, {"id": 2, "text": "ok"})) + "\n", encoding="utf-8")
    assert [c["id"] for c in catalog.read_jsonl(p)] == [1, 2]


def test_a_home_row_opens_to_its_timestamped_summaries_loaded_from_a_small_fragment(tmp_path):
    """Failure-seen (live home feed): every podcast and creator card has a closed detail control; claims load from small fragments."""
    out = build(tmp_path)
    home = (out / "index.html").read_text()
    rows = re.findall(r'<li class="entry[^"]*".*?</li>', home, re.S)
    assert rows and all(r.startswith('<li class="entry fold"') and 'class="epc-t"' in r and 'aria-expanded="false"' in r
                        and 'class="epb"' in r and " hidden>" in r for r in rows)
    assert all(re.search(r'<h3><a href="[^"]+">', r) for r in rows)
    creator_claims = next(r for r in rows if "Chart week" in r)
    assert 'class="claims influencer"' not in creator_claims and f'data-src="{site.claims_path("rss:inf")}"' in creator_claims
    srcs = re.findall(r'<div class="epb"[^>]*data-src="([^"]+)"[^>]*data-page="([^"]+)"', home)
    assert srcs and len({s for s, _ in srcs}) == len(srcs)
    for src, page in srcs:
        frag = (out / markup.file_of(src + ".html")).read_text()
        assert frag.startswith('<ul class="claims') and 'class="ts"' in frag
        if src == site.claims_path("rss:inf"):
            assert frag.startswith('<ul class="claims influencer">')
        assert f'<a href="{page}">Open the episode page</a>' in frag
        claim = re.search(r"<li><p>(.*?)</p>", frag).group(1)
        assert claim not in home  # the summaries are not inlined
        assert claim in (out / markup.file_of(page)).read_text()  # and they are the episode's own page's
    assert 'role="status"' in home and "li.fold" in home and "aria-expanded" in home  # the script and its status line ride with the rows
    assert 'content="0; url=/"' in (out / "social/index.html").read_text()
    assert ".claims" not in (out / "sitemap.xml").read_text() and ".claims" not in (out / "llms.txt").read_text()  # the fragments are not pages
    no_claims = site.top_entry({"id": "rss:z", "title": "No summaries", "page": "/episodes/rss_z.html", "claims": [], "date": "2026-01-01",
                                "published": "2026-01-01", "score": 8, "show": "S"}, expand=True)
    influencer = site.top_entry({"id": "rss:y", "title": "Creator video", "page": "/episodes/rss_y.html", "claims": [{"person": "P"}], "date": "2026-01-01",
                                 "published": "2026-01-01", "score": 8, "show": "S", "influencer": True}, expand=True)
    assert 'class="entry fold"' in no_claims and 'aria-expanded="false"' in no_claims and "No transcript claims are available." in no_claims
    assert '<a href="/episodes/rss_z.html">No summaries</a>' in no_claims
    assert 'class="entry fold"' in influencer and 'aria-expanded="false"' in influencer and 'data-src="/episodes/rss_y.claims"' in influencer
    assert '<ul class="claims influencer">' not in influencer and '<a href="/episodes/rss_y.html">Creator video</a>' in influencer


def test_every_run_the_site_builds_passes_verify_and_no_issue_address_dangles(tmp_path, monkeypatch):
    """failure-seen: release reviews found `sigma verify --run` failing on healthy sites (a weekly; a `-daily` name), and the site
    sending a daily issue's address to a home-page day with no row (2026-01-09-daily and 2026-01-12-daily here: their episodes
    came out the day before). Stated rule (owner, 2026-10-28): a daily issue's address lands on its day on the home page.
    failure-seen (audit 2026-12-05): ticker, person and company pages gave 857 claims an "Issue" link to such a redirect."""
    from sigma import verify

    pub = tmp_path / "published"
    special, day = pub / "2026-01-07-latent-space", pub / "2026-01-14"
    special.mkdir(parents=True)
    day.mkdir()
    run_manifest(special, "custom")
    run_manifest(day, "daily")
    (special / "ranked.json").write_text(json.dumps({"title": "Latent Space picks", "week_of": "2026-01-07", "episodes": [
        {"episode_id": "rss:sss", "title": "Agents", "source": "Show S", "published": "2026-01-03", "score": 7}]}))
    (day / "report.json").write_text(json.dumps({"date": "2026-01-14", "episodes": [{"episode_id": "rss:ggg", "headline": "Orders"}]}))
    (day / "scores.json").write_text(json.dumps({"episodes": [  # a 6+ that came out the day of the issue: home has that day
        {"episode_id": "rss:ggg", "title": "Same day", "source": "Show G", "published": "2026-01-14", "score": 7}]}))
    (day / "claims.jsonl").write_text(json.dumps({
        "episode_id": "rss:ggg", "title": "Same day", "show": "Show G", "published": "2026-01-14", "run": day.name,
        "speaker": "Kim", "timestamp": 5, "text": "Orders doubled", "tickers": ["TSM"], "url": "https://example.com/g"}) + "\n")
    creator = pub / "2026-01-14-extra"
    creator.mkdir()
    run_manifest(creator, "custom")
    (creator / "ranked.json").write_text(json.dumps({"week_of": "2026-01-12", "episodes": []}))
    (creator / "scores-influencer.json").write_text(json.dumps({"episodes": [
        {"episode_id": "yt:creator", "title": "Creator picks", "source": "Creator", "published": "2026-01-14", "score": 7}]}))
    out = build(tmp_path)

    def get(url):
        f = out / markup.file_of(url.removeprefix("https://w.test"))
        return (200, f.read_text(), 1, "") if f.is_file() else (404, "", 1, "")

    monkeypatch.setattr(verify, "get", get)
    runs = [r["run"] for r in json.loads((out / "runs.json").read_text())["runs"]]
    assert {"2026-01-05-weekly", "2026-01-07-latent-space", "2026-01-14", "2026-01-09-daily", "2026-01-12-daily"} <= set(runs)
    creator_run = next(r for r in json.loads((out / "runs.json").read_text())["runs"] if r["run"] == creator.name)
    assert (creator_run["kind"], creator_run["date"]) == ("custom", "2026-01-14")
    for run in runs:
        main(["verify", "https://w.test/", "--run", run])  # exits on any problem
    assert 'url=/#d-2026-01-14"' in (out / "runs/2026-01-14/index.html").read_text()
    issue_links = {m for p in out.rglob("*.html") for m in re.findall(r'<a href="/runs/([^/"]+)/">Issue</a>', p.read_text())}
    assert "2026-01-14" not in issue_links and all("http-equiv" not in (out / "runs" / r / "index.html").read_text() for r in issue_links)
    with pytest.raises(SystemExit):
        main(["verify", "https://w.test/", "--run", "2026-01-13-weekly"])


def test_the_analytics_script_is_requested_only_when_site_config_turns_it_on(tmp_path, monkeypatch):
    """theta#43: the live site requested /_vercel/insights/script.js and got a 404 because Web Analytics was never enabled."""
    pub = tmp_path / "published"
    make_published(pub)
    cfg = tmp_path / "site.json"
    monkeypatch.setenv("SIGMA_SITE_CONFIG", str(cfg))
    for body, wanted in (("{}", False), ('{"analytics": true}', True)):
        cfg.write_text(body)
        site.build(pub, tmp_path / f"dist{wanted}", "https://example.invalid")
        assert ("/_vercel/insights/script.js" in (tmp_path / f"dist{wanted}" / "index.html").read_text()) is wanted


def test_signals_sits_beside_the_podcast_home_with_at_least_three_picks_and_agent_files(tmp_path):
    """The home page carries a collapsible Signals panel beside the combined podcast and YouTube feed; /signals/
    shows at least three picks (the weak ones labelled lower confidence), and agents get stable JSON, a schema, llms.txt and a
    Markdown twin. With no Signals data the home has no panel."""
    pub, out = tmp_path / "published", tmp_path / "dist"
    make_published(pub)
    site.build(pub, out)
    assert "<h1>Podcasts & YouTube</h1>" in (out / "index.html").read_text() and (out / "signals/index.html").exists() and "No signals are published yet" in (out / "signals/index.html").read_text() and "signals-panel" not in (out / "index.html").read_text()
    visible_routes = [path for path, _, _ in site.NAV_PRIMARY]
    visible_routes.extend(("/signals/",))
    assert all((out / markup.file_of(path)).exists() for path in visible_routes)
    social = (out / "social/index.html").read_text()
    assert 'content="0; url=/"' in social
    assert "What the sources say, not advice." not in (out / "index.html").read_text()
    assert "Public market signals, each linked to its source." not in (out / "signals/index.html").read_text()
    sig = lambda t, who, st, o="primary": {"id": f"a-{t}{who}", "date": "2026-01-09", "ticker": t, "target": t, "direction": "bullish" if st > 0 else "bearish",
                                          "stance": st, "speaker": who, "role": "X account", "link": f"https://x.com/{who}/status/1", "source_kind": "x",
                                          "source_id": "1", "source_name": who, "origin": o, "horizon_days": 21, "reason": f"Likes {t}"}
    sigs = [sig("AAA", "@a", 2), sig("AAA", "@b", 1), sig("BBB", "@a", 1, "recap"), sig("CCC", "@c", -1), sig("DDD", "@d", 1), sig("@MARKET", "@e", 1),
            {**sig("ZZZ", "Host", 2), "source_kind": "podcast", "link": "https://www.youtube.com/watch?v=abcdefghijk&t=1506s", "source_name": "Some Show"}]
    (pub / "signals").mkdir()
    day = {"schema_version": 1, "date": "2026-01-09", "generated_at": "2026-01-09T09:00-08:00", "complete": False,
           "missing": [{"source": "x", "reason": "2 posts unlabelled"}], "counts": {"signals": 7, "primary": 6, "recap": 1}, "signals": sigs}
    (pub / "signals" / "2026-01-09.json").write_text(json.dumps(day))
    (pub / "x/editions").mkdir(parents=True)
    (pub / "x/editions/2026-01-09.json").write_text(json.dumps({"date": "2026-01-09", "headline": "A day", "signals": [], "posts": []}))
    site.build(pub, out)
    for xp in ("x/index.html", "x/2026-01-09/index.html"):  # the old X pages open with the Signals view and keep the edition under it
        xh = (out / xp).read_text()
        assert xh.count('class="card') >= 3 and xh.index('class="card') < xh.index("<h2>A day</h2>")
    assert "Daily picks" in (out / "x.md").read_text() and "\n## A day" in (out / "x.md").read_text()
    assert "https://youtu.be/abcdefghijk?t=1506" in (out / "x/2026-01-09.md").read_text()
    home = (out / "index.html").read_text()
    assert "<h1>Podcasts & YouTube</h1>" in home and '<details class="signals-panel" id="signals-panel" open>' in home and "All of today" in home
    # the panel and its tape hold X signals only, say so with the X mark, and link each ticker to its signal on the day page
    assert 'aria-label="X signals"' in home and 'class="tape"' in home and 'href="/signals/2026-01-09/#s-AAA"' in home
    assert "ZZZ" not in home[home.index('<details class="signals-panel"'):] .split("</details>")[0] and "ZZZ" in (out / "signals" / "index.html").read_text()
    tape = home[home.index('<span class="tape"'):].split('<div class="ap-body">')[0]
    tape = re.sub(r"<[^>]+>", " ", tape)  # the visible words only. The tape scrolls per-ticker items only: no date, count or market line
    assert "X signal" not in tape and "Jan" not in tape and "US stocks" not in tape and "@MARKET" not in tape and "▲" in tape
    assert "AAA" in tape and "Bullish" in tape and "ZZZ" not in tape
    assert "tabindex=\"-1\"" in home and "prefers-reduced-motion" in (out / "style.css").read_text()
    assert 'id="s-AAA"' in (out / "signals" / "2026-01-09" / "index.html").read_text() and 'id="s-MARKET"' in (out / "signals" / "2026-01-09" / "index.html").read_text()
    signals = (out / "signals" / "index.html").read_text()
    picks_html = signals.split("<h2>Daily picks")[1].split("<h2>Markets")[0]
    assert picks_html.count('<details class="card') >= 3 and 'class="lc"' in picks_html and 'class="card lo"' not in signals and "Incomplete day" in signals and "Lower confidence" not in signals and "recap" not in re.sub(r"<script.*?</script>|<style.*?</style>", "", signals).lower()  # the weak picks carry a dim dot, not a fade; the origin label is JSON only
    assert "primary" not in picks_html and "<h2>More from today</h2>" in signals
    assert 'data-rest="/signals/2026-01-09/rest.html"' in signals and 'href="/signals/2026-01-09/more/"' in signals  # a link without a script, a toggle with one
    frag = (out / "signals" / "2026-01-09" / "rest.html").read_text()
    rest_ids = re.findall(r'id="(s-\w+)"', frag)  # the rest is in the fragment and the no-script page, and not in the day page itself
    assert rest_ids and "<html" not in frag and all(f'id="{i}"' not in signals for i in rest_ids)
    more = (out / "signals" / "2026-01-09" / "more" / "index.html").read_text()
    assert all(f'id="{i}"' in more for i in rest_ids) and "/more/" not in (out / "sitemap.xml").read_text() and 'class="card lo"' not in frag
    assert 'url=/' in (out / "podcasts" / "index.html").read_text() and (out / "podcasts.md").exists()
    assert json.loads((out / "signals" / "index.json").read_text())["days"][0]["path"] == "/signals/2026-01-09.json"
    published_day = json.loads((out / "signals" / "2026-01-09.json").read_text())
    assert next(s for s in published_day["signals"] if s["ticker"] == "ZZZ")["link"] == "https://youtu.be/abcdefghijk?t=1506"
    assert (out / "signals" / "schema.json").exists() and (out / "research" / "index.html").exists()
    assert "/signals/index.json" in (out / "llms.txt").read_text() and "Daily picks" in (out / "signals.md").read_text() and "signals.md" in (out / "index.md").read_text()
    assert "/signals/2026-01-09.json" in (out / "sitemap.xml").read_text()


def test_research_posts_are_allowlisted_safe_and_fail_before_replacing_site(tmp_path, monkeypatch):
    data = tmp_path / "data"
    posts_dir = data / "research" / "posts"
    posts_dir.mkdir(parents=True)
    (data / "research" / "index.json").write_text(json.dumps({"posts": ["agent-workflows"]}))
    post = {"title": "Public agent workflows", "date": "2026-10-01", "summary": "A synthetic methods note.",
            "body": "Public agent workflows and model prompts use explicit, inspectable steps.\n\n<script>alert(1)</script> They can be compared without disclosing private inputs."}
    (posts_dir / "agent-workflows.json").write_text(json.dumps(post))
    allowed = research.load(data)
    assert [item["slug"] for item in allowed] == ["agent-workflows"]
    pages = {}
    sitemap = []
    out = tmp_path / "dist"
    site.research_post_pages(allowed, lambda path, page, md, updated="": pages.update({path: (page, md)}), out, sitemap)
    html_page, markdown = pages["/research/agent-workflows/"]
    assert "Public agent workflows" in html_page and "inspectable steps" in html_page
    assert "<script>alert(1)</script>" not in html_page and "&lt;script&gt;alert(1)&lt;/script&gt;" in html_page and "# Public agent workflows" in markdown
    assert json.loads((out / "research/agent-workflows.json").read_text()) == {"slug": "agent-workflows", **post}
    assert sitemap == [("/research/agent-workflows.json", "2026-10-01")]

    special = {**post, "kind": "special-report", "title": "A survey of error correction"}
    (posts_dir / "error-correction.json").write_text(json.dumps(special))
    allowlist = data / "research" / "index.json"
    allowlist.write_text(json.dumps({"posts": ["agent-workflows", "error-correction"]}))
    published = research.load(data)
    index, markdown = site.research_index_page(published)
    reports, articles = index.split('<h2 id="articles">', 1)
    assert 'id="special-reports"' in reports and '/research/error-correction/' in reports
    assert '/research/agent-workflows/' not in reports and '/research/agent-workflows/' in articles
    assert '## Special reports' in markdown and '## Articles' in markdown
    site.research_post_pages(published, lambda path, page, md, updated="": pages.update({path: (page, md)}), out, [])
    assert 'href="/research/#special-reports"' in pages["/research/error-correction/"][0]
    assert json.loads((out / "research/error-correction.json").read_text()) == {"slug": "error-correction", **special}
    allowlist.write_text(json.dumps({"posts": ["agent-workflows"]}))

    monkeypatch.setenv("SIGMA_DATA_ROOT", str(data))
    (out / "index.html").write_text("previous valid site")
    key_markers = ("PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY", "OPENSSH PRIVATE KEY", "ENCRYPTED PRIVATE KEY", "DSA PRIVATE KEY")
    blocked = ["Fair value estimate.", "Internal system prompt.", "BLOB_READ_WRITE_TOKEN in private notes.",
               "VERCEL_BLOB_RW_store123_secret123", "sk_test_0123456789abcdef", "I own 1200 shares of NVDA."]
    blocked.extend(("our\nportfolio: NVDA 25%", "our\tportfolio: NVDA 25%",
                    '{"DATABASE_PASSWORD": "synthetic-example-123"}'))
    blocked.extend(f"-----BEGIN {marker}-----\nsynthetic placeholder\n-----END {marker}-----" for marker in key_markers)
    for text in blocked:
        post["body"] = text
        (posts_dir / "agent-workflows.json").write_text(json.dumps(post))
        with pytest.raises(ValueError, match="not publishable") as exc:
            site.build(tmp_path / "published", out, "https://example.invalid")
        assert "DATABASE_PASSWORD" not in str(exc.value) and "synthetic-example-123" not in str(exc.value)
        assert (out / "index.html").read_text() == "previous valid site"


def test_research_only_publishes_explicit_slugs(tmp_path):
    research_dir = tmp_path / "research"
    (research_dir / "posts").mkdir(parents=True)
    (research_dir / "index.json").write_text(json.dumps({"posts": []}))
    (research_dir / "posts" / "unlisted.json").write_text(json.dumps({"body": "not included"}))
    assert research.load(tmp_path) == []
    (research_dir / "index.json").write_text(json.dumps({"posts": ["../unlisted"]}))
    with pytest.raises(ValueError, match="invalid or duplicate"):
        research.load(tmp_path)


def test_user_pick_survives_newer_issue_without_changing_rating_floor():
    """Stated owner rule: provenance survives other issues; low ratings stay real and picks remain discoverable."""
    from sigma import entities

    eid = "rss:owner-pick"
    meta = {"episode_id": eid, "title": "A chosen conversation", "source": "Example Show", "published": "2026-10-30", "user_pick": True, "topics": ["methods"]}
    score = {"episode_id": eid, "score": 3, "reason": "Limited new evidence"}
    old = {"name": "older", "meta": {eid: meta}, "claims": [], "scored": [score], "rubric": 1}
    new = {"name": "newer", "meta": {eid: {**meta, "user_pick": False, "topics": []}}, "claims": [], "scored": [score], "rubric": 1}
    reg = catalog.build_episodes([new, old])
    ent = entities.Entities(topic_names={"methods": "Methods"}, show_topics={"example-show": ["methods"]})
    collection.annotate(reg, ent)
    e = reg[eid]
    assert e["user_pick"] is True and e["score"] == 3 and e["page"]
    assert site.episode_json(e)["topics"] == []
    assert site.feed_rows(reg) == []
    assert '/find/?picks=1' in site.top_html(reg)
    assert site.episode_json(e)["user_pick"] is True
    assert site.find_index(reg, ent, {})["eps"][0]["user_pick"] is True
    assert '/find/?picks=1' in site.episode_page(e)
    assert site.find_index(reg, ent, {})["eps"][0]["picked_at"] == "2026-10-30"  # no run time known: the episode's own day
    runs = [{**old, "run_at": "2026-11-05T10:00:00+00:00"}, {**old, "name": "again", "run_at": "2026-11-02T10:00:00+00:00"}]
    assert catalog.build_episodes(runs)[eid]["picked_at"] == "2026-11-05T10:00:00+00:00"


def test_an_episode_on_an_unrated_subject_shows_no_rating_and_leaves_the_investing_feed():
    """Stated owner rule: an episode whose main subject is not investing has no rating at all; an investing one that only touches it keeps its own."""
    from sigma import entities

    ent = entities.Entities(topic_names={"parenting": "Parenting", "ai": "AI"}, groups=[
        {"id": "parenting", "name": "Parenting", "topics": ["parenting"], "rated": False, "about": "", "note": ""},
        {"id": "tech", "name": "Tech", "topics": ["ai"], "rated": True, "about": "", "note": ""}])
    rows = {"rss:home": ["parenting", "ai"], "rss:chips": ["ai", "parenting"]}
    run = {"name": "r", "kind": "custom", "date": "2026-10-30", "episodes": [], "claims": [], "rubric": 1,
           "meta": {i: {"episode_id": i, "title": i, "source": "Show", "published": "2026-10-30", "user_pick": True, "topics": t} for i, t in rows.items()},
           "scored": [{"episode_id": i, "score": 8, "reason": "Moves a stock"} for i in rows]}
    reg = catalog.build_episodes([run])
    collection.annotate(reg, ent)
    collection.apply_subjects(reg, [run], ent)
    shown = {i: site.episode_json(e) for i, e in reg.items()}
    assert (shown["rss:home"]["score"], shown["rss:home"]["reason"], shown["rss:chips"]["score"]) == (None, None, 8)
    assert "/10" not in site.episode_page(reg["rss:home"]) and "/10" in site.episode_page(reg["rss:chips"])
    assert [e["id"] for e in site.feed_rows(reg)] == ["rss:chips"]


def test_creator_pick_retains_its_editorial_when_an_interview_copy_exists(tmp_path):
    pub = tmp_path / "published"
    make_published(pub)
    make_daily(pub)
    creator = pub / "2026-01-09-daily"
    old = pub / "2026-01-05-weekly"
    old_rank = json.loads((old / "ranked.json").read_text())
    older_episode = dict(old_rank["episodes"][0], episode_id="rss:inf", title="Chart week", source="Show I")
    old_rank["episodes"].append(older_episode)
    (old / "ranked.json").write_text(json.dumps(old_rank))
    rows = json.loads((creator / "episodes.json").read_text())
    video = "https://www.youtube.com/watch?v=Abcdefgh123"
    rows[0].update(user_pick=True, youtube_url=video, youtube_id="Abcdefgh123", transcript_source="YouTube audio", editor_source="YouTube audio",
                   key_insights=[{"title": "Check the timing", "text": "Wait for the setup.",
                                  "speaker": "host", "start": 95, "end": 105}])
    (creator / "episodes.json").write_text(json.dumps(rows))
    out = tmp_path / "dist"
    main(["site", "--out", str(out), "--published", str(pub)])
    picks = [e for e in json.loads((out / "find-index.json").read_text())["eps"] if "rss_inf.html" in e["i"]]
    assert len(picks) == 1 and picks[0]["user_pick"]
    page = (out / "episodes/rss_inf.html").read_text()
    assert "Check the timing" in page and "https://youtu.be/Abcdefgh123?t=95" in page


FIND_DOM = """
const fs=require('fs'),[html,index]=process.argv.slice(1),nodes={};
function node(){return{children:[],value:'',dataset:{},append(...x){this.children.push(...x)},setAttribute(){},addEventListener(){},
set textContent(v){this.children=v===''?[]:[String(v)]},get textContent(){return this.children.map(c=>typeof c==='string'?c:c.textContent).join('')}}}
global.document={getElementById:id=>nodes[id]||=node(),createElement:node};
global.location=Object.assign(new URL('https://example.invalid/find/'+process.argv[3]),{});
location.search=process.argv[3];
global.history={state:null,replaceState(){}};global.window={scrollY:0,scrollTo(){}};
global.matchMedia=()=>({matches:false,addEventListener(){}});global.addEventListener=()=>{};global.requestAnimationFrame=()=>{};
global.fetch=async()=>({json:async()=>JSON.parse(fs.readFileSync(index,'utf8'))});
eval(fs.readFileSync(html,'utf8').split('<script>').find(s=>s.includes('find-index.json')).split('</script>')[0])
.then(()=>console.log(JSON.stringify(nodes['f-out'].children.map(li=>li.textContent))));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's script")
def test_picks_list_puts_the_latest_pick_first_and_says_when_it_was_picked(tmp_path):
    """failure-seen: an older video picked later sat below newer uploads on /find/?picks=1."""
    pub = tmp_path / "published"
    for name, uploaded, picked in (("older-upload", "2026-12-07", "2026-12-30T00:40:05+00:00"),
                                   ("newer-upload", "2026-12-26", "2026-12-26T20:32:13+00:00")):
        d = pub / name
        d.mkdir(parents=True)
        run_manifest(d, "custom", run_at=picked)
        (d / "episodes.json").write_text(json.dumps([{"episode_id": f"rss:{name}", "title": name, "source": "Show",
                                                      "published": uploaded, "user_pick": True}]))
        (d / "claims.jsonl").write_text(json.dumps({"episode_id": f"rss:{name}", "title": name, "show": "Show", "published": uploaded,
                                                    "speaker": "Sam", "timestamp": 5, "text": "A claim", "run": name}) + "\n")
    out = tmp_path / "dist"
    main(["site", "--out", str(out), "--published", str(pub)])

    def rows(query):
        args = ["node", "-e", FIND_DOM, str(out / "find/index.html"), str(out / "find-index.json"), query]
        return json.loads(subprocess.run(args, capture_output=True, text=True, check=True, timeout=30).stdout)

    picks = rows("?picks=1")
    assert "older-upload" in picks[0] and "Picked Dec 29, 2026" in picks[0] and "newer-upload" in picks[1]
    everything = rows("")
    assert "newer-upload" in everything[0] and "Picked" not in "".join(everything)
    listed = {e["episode_id"]: e.get("picked_at") for e in json.loads((out / "episodes.json").read_text())["episodes"]}
    assert listed["rss:older-upload"] == "2026-12-30T00:40:05+00:00"


def test_every_claim_opens_its_own_episode():
    """failure-seen (sigma.dming.si 2026-12-24): 99 claims linked to a homepage such as https://www.cnbc.com, 38 to a show page
    every episode of the show gave as its own, and 28 nowhere, while the data held each episode's Apple or YouTube link."""
    apple = "https://podcasts.apple.com/us/podcast/x/id1?i="
    show, video = "https://www.wsj.com/podcasts/tech-news-briefing", "https://www.youtube.com/watch?v=P735f1xlpL0"
    urls = {"rss:home": "https://www.cnbc.com", "rss:none": "", "rss:show1": show, "rss:show2": show + "/", "rss:later": "http://semidoped.fm",
            "rss:page": "https://a.example/ep1", "rss:lost": "https://www.cnbc.com/"}
    def run(name, meta):
        return {"name": name, "meta": meta, "themes": None, "claims": [
            {"episode_id": e, "speaker": "host", "timestamp": 90, "text": e, "url": urls[e], "link": urls[e] or None} for e in meta]}
    runs = [run("weekly", {"rss:later": {"youtube_url": video}}),
            run("scan", {"rss:home": {"apple_url": apple + "1"}, "rss:none": {"apple_url": apple + "2"}, "rss:show1": {"apple_url": apple + "3"},
                         "rss:show2": {"apple_url": apple + "4"}, "rss:page": {"apple_url": apple + "5"}, "rss:later": {},
                         "rss:lost": {"spotify_url": "https://open.spotify.com/show/abc", "spotify_kind": "show"}})]
    catalog.enrich(runs, "")
    assert {c["episode_id"]: c["link"] for c in runs[1]["claims"]} == {
        "rss:home": apple + "1", "rss:none": apple + "2", "rss:show1": apple + "3", "rss:show2": apple + "4",
        "rss:page": "https://a.example/ep1", "rss:later": video, "rss:lost": None}


def test_one_episode_that_arrived_by_feed_and_by_youtube_is_one_card():
    """failure-seen (sigma.dming.si 2026-11-07, Rating sort, Week filter): the feed copy's youtube_url names the video that the
    yt: copy is, and both were listed. The kept copy takes the other's links and lists only its own claims; the other's still
    count on company pages (a page made of a copy's claims alone vanished in a trial build on 2026-12-24)."""
    def claim(eid, n, **kw):
        return {"episode_id": eid, "title": "Deep Dive", "show": "Latent Space", "published": "2026-11-06", "speaker": "Jamin Ball",
                "timestamp": n, "text": f"{eid} claim {n}", "tickers": [], **kw}

    video = "https://www.youtube.com/watch?v=P735f1xlpL0"
    feed = {"name": "2026-11-07-weekly", "claims": [claim("rss:f66c", n, youtube_url=video, tickers=["DELL"]) for n in (1, 2)],
            "meta": {"rss:f66c": {"episode_id": "rss:f66c", "youtube_url": video, "apple_url": "https://podcasts.apple.com/x"}},
            "scored": [{"episode_id": "rss:f66c", "score": 8}], "episodes": [], "themes": None, "rubric": 1}
    mirror = {"name": "2026-11-07-P735f1xlpL0", "claims": [claim("yt:P735f1xlpL0", n) for n in (1, 2, 3)] + [claim("yt:other", 9)],
              "meta": {"yt:P735f1xlpL0": {"episode_id": "yt:P735f1xlpL0", "key_insights": [{"title": "t"}]}},
              "scored": [{"episode_id": "yt:P735f1xlpL0", "score": 7}], "episodes": [], "themes": None, "rubric": 1}
    runs = [feed, mirror]
    same = {"rss:f66c": "yt:P735f1xlpL0"}
    assert catalog.merge_same_episodes(runs, {**same, "rss:unpublished": "yt:other"}) == same
    reg = catalog.build_episodes(runs)
    assert sorted(reg) == ["yt:P735f1xlpL0", "yt:other"]
    e = reg["yt:P735f1xlpL0"]
    assert len(e["claims"]) == 3 and e["score"] == 7 and e["apple_url"] == "https://podcasts.apple.com/x" and e["youtube_url"] == video
    assert e["runs"] == ["2026-11-07-weekly", "2026-11-07-P735f1xlpL0"]
    catalog.enrich(runs, "")
    ent = site.ents.Entities()
    company, = collection.build_companies(reg, collection.annotate(reg, ent)).values()
    assert company["name"] == "DELL" and len(company["claims"]) == 2


def test_a_social_video_that_arrived_by_feed_and_by_youtube_is_listed_once(tmp_path):
    """failure-seen (sigma.dming.si/social/episodes.json 2026-11-07): Chip Stock Investor's PTC video was listed as yt:oDMzv7MN-Ks
    and rss:f59b78c6004968f6; the merge ran on the Deep issues only, so the Social list kept both."""
    d = tmp_path / "published" / "2026-10-30"
    d.mkdir(parents=True)
    run_manifest(d, "daily")
    video = "https://www.youtube.com/watch?v=oDMzv7MN-Ks"
    when = "2026-10-30T15:02:13+00:00"
    def scored(eid, score, n):
        return {"episode_id": eid, "title": "PTC and Schneider", "url": "https://example.com/p", "source": "Show I", "tier": 2,
                "published": when, "score": score, "reason": "r", "rank": 1,
                "claims": [{"ticker": ["PTC"], "claim": f"{eid} claim {i}", "speaker": "host", "timestamp": i} for i in range(n)]}
    (d / "scores-influencer.json").write_text(json.dumps({"week_of": "2026-10-30", "rubric": 1, "episodes": [
        scored("yt:oDMzv7MN-Ks", 6, 4), scored("rss:f59b", 5, 3)]}))
    (d / "episodes.json").write_text(json.dumps([
        {"episode_id": "yt:oDMzv7MN-Ks", "title": "PTC and Schneider", "source": "Show I", "style": "influencer", "published": when,
         "youtube_url": video},
        {"episode_id": "rss:f59b", "title": "PTC and Schneider", "source": "Show I", "style": "influencer", "published": when,
         "youtube_url": video, "apple_url": "https://podcasts.apple.com/p"}]))
    (d / "claims.jsonl").write_text("".join(json.dumps({
        "episode_id": e, "title": "PTC and Schneider", "show": "Show I", "published": when, "speaker": "host", "timestamp": i,
        "text": f"{e} claim {i}", "tickers": ["PTC"], "run": d.name, "url": "https://example.com/p", "youtube_url": video, "link": video})
        + "\n" for e, n in (("yt:oDMzv7MN-Ks", 4), ("rss:f59b", 3)) for i in range(n)))
    (tmp_path / "same-episodes.json").write_text(json.dumps({"pairs": [
        {"same": True, "keep": {"id": "yt:oDMzv7MN-Ks"}, "copy": {"id": "rss:f59b"}}]}))
    out = tmp_path / "dist"
    main(["site", "--out", str(out), "--published", str(tmp_path / "published")])
    doc = json.loads((out / "social/episodes.json").read_text())
    assert [(e["episode_id"], e["score"], e["claims"], bool(e["apple_url"])) for e in doc["episodes"]] == [("yt:oDMzv7MN-Ks", 6, 4, True)]
    assert doc["merged"] == {"rss:f59b": "yt:oDMzv7MN-Ks"}
    assert "yt_oDMzv7MN-Ks" in (out / "episodes/rss_f59b.html").read_text()


@pytest.mark.parametrize("other,same", [("rss:chosen", {}), ("yt:Abcdefgh123", {"rss:chosen": "yt:Abcdefgh123"}),
                                        ("yt:Abcdefgh123", {"yt:Abcdefgh123": "rss:chosen"})])
def test_duplicate_pick_keeps_the_chosen_writeup_and_its_clock(other, same):
    """Failure seen: the Pick badge survived but the ordinary copy supplied the text and timestamp."""
    def issue(name, eid, picked, start):
        meta = {"source": "Example", "published": "2026-12-05", "youtube_url": "https://youtu.be/Abcdefgh123",
                "user_pick": picked, "_transcript_id": eid, "key_insights": [{"title": name, "start": start}]}
        claims = [] if picked else [{"episode_id": eid, "text": "Ordinary claim", "timestamp": 2}]
        return {"name": name, "meta": {eid: meta}, "claims": claims, "scored": [], "rubric": 1}

    runs = [issue("ordinary", other, False, 15), issue("chosen", "rss:chosen", True, 95)]
    catalog.merge_same_episodes(runs, same)
    episode, = catalog.build_episodes(runs).values()
    assert episode["user_pick"] and episode["key_insights"] == [{"title": "chosen", "start": 95}]
    assert episode["_hosted_source"] == ("chosen", "rss:chosen")


def test_subject_playbook_is_short_the_deep_page_keeps_full_tips_and_html_carries_each_new_section(monkeypatch):
    """Stated shape for a subject guide: the short page is the agent's playbook (how to use it and when to call a
    doctor first, short steps with their fallback, where schools disagree, the book shelf), each problem's deep page
    keeps the full tips and timestamps, and the HTML page links out to that deep page from each problem."""
    monkeypatch.setattr(site, "BASE_URL", "https://example.invalid")
    group = {"id": "parenting", "name": "Parenting", "topics": ["parenting"], "rated": False,
             "about": "What to do, kindly.", "note": ""}
    ep = {"id": "rss:talk", "page": "/episodes/rss_talk.html", "title": "Talk <b>One</b>", "show": "Example show",
          "published": "2026-01-01", "date": "2026-01-01"}
    reg = {"rss:talk": ep}
    advice = {
        "version": 1, "guests": {"Ann Example": "a coach", "Bo Example": "a clinician"},
        "agent_guide": {"how_to_use": ["Start with the short steps, then open the problem page for the exact words.",
                                       "Always name the child's age when you ask."],
                        "when_to_call_doctor": ["Call a pediatrician for breathing trouble."],
                        "red_flags": ["A fever in a baby under three months."]},
        "when_to_call_doctor": ["Call promptly for dehydration."],
        "tips": [
            {"id": "cup-first", "updated": "2026-01-02", "title": "Offer the cup first",
             "do": ["Offer a cup.", "Say the game is done."], "say": ["The game is done."],
             "if_not": "Set the cup down and wait a minute.", "example": "We used the red cup at home every night.",
             "sources": [{"speaker": "Ann Example", "episode_id": "rss:talk", "spans": [[0, 50]], "start": 0}]},
            {"id": "stay-near", "updated": "2026-01-03", "title": "Stay near during storms", "do": ["Stay in the room."],
             "sources": [{"speaker": "Bo Example", "episode_id": "rss:talk", "spans": [[60, 120]], "start": 60}],
             "example": "I sat on the floor until breathing slowed."}],
        "problems": [
            {"id": "meltdowns", "name": "Meltdowns", "groups": [{"when": "In the moment", "steps": [
                {"do": "Offer a cup.", "more": "One cup, held out calmly.", "say": ["The game is done."],
                 "if_not": "Put the cup down and wait, then try once more.", "tips": ["cup-first"]},
                {"do": "Stay near.", "if_that_fails": "Lower your voice and crouch to their level.", "tips": ["stay-near"]}]}]},
            {"id": "bedtime", "name": "Bedtime", "guests_only": True, "groups": [{"when": "Lights out", "steps": [
                {"do": "Stay near till sleepy.", "tips": ["stay-near"]}]}]}],
        "disagreements": [{"topic": "Time outs", "summary": "Schools differ on leaving a child alone.", "sides": [
            {"school": "Gentle", "authors": ["Ann Example"], "position": "Stay close until calm <b>returns</b>.",
             "evidence_episode_id": "rss:talk", "evidence_timestamp": 10},
            {"school": "Firm", "authors": "Bo Example", "position": "Step out briefly and return.",
             "source_url": "https://example.com/firm", "source_label": "Publisher page"}]}],
        "references": [
            {"title": "Calm Homes", "authors": "Ann Example", "school": "Gentle", "use_for": "Meltdowns and bedtime",
             "url": "https://example.com/calm", "age_range": "1 to 4", "episode_ids": ["rss:talk"],
             "problem_ids": ["meltdowns"], "tier": "core"},
            {"title": "Firm Boundaries", "authors": ["Bo Example"], "school": "Firm", "use_for": "Boundaries",
             "url": "https://example.com/firm-book", "tier": "second_shelf"}],
        "books": [{"title": "In Sigma Book", "authors": "Bo Example", "school": "Firm",
                   "use_for": "Boundaries in episodes", "url": "https://example.com/in-sigma",
                   "episode_ids": ["rss:talk"], "tier": "in_sigma"}]}
    short = site.subject_md(group, [ep], advice, reg)
    deep = "\n".join(site.problem_md(group, advice["problems"][0], advice, reg, 1))
    html = site.subject_page(group, [ep], advice, reg)

    assert "## How to use this guide" in short
    assert short.index("## How to use this guide") < short.index("## Playbook") < short.index("## Where schools disagree") < short.index("## References & Books")
    for line in ("Call a pediatrician for breathing trouble.", "A fever in a baby under three months.",
                 "Call promptly for dehydration."):
        assert line in short and line in html
    assert "[full page](https://example.invalid/parenting/meltdowns.md)" in short
    assert "Books for this problem: [Calm Homes](https://example.com/calm)" in short
    for fallback in ("If that fails: Put the cup down and wait, then try once more.",
                     "If that fails: Lower your voice and crouch to their level."):
        assert fallback in short and fallback in deep and fallback in html
    assert "We used the red cup at home every night." not in short and "Set the cup down and wait a minute." not in short
    assert "Full tips" not in short and "Exact words" not in short
    assert "We used the red cup at home every night." in deep and "Set the cup down and wait a minute." in deep
    assert "0:00 in the audio" in deep
    assert "0:10" in short and "[Publisher page](https://example.com/firm)" in short
    refs_md = short.split("## References & Books", 1)[1]
    assert "https://example.invalid/episodes/rss_talk.md" in refs_md
    assert refs_md.index("### Gentle") < refs_md.index("Calm Homes") < refs_md.index("### Firm") < refs_md.index("Firm Boundaries") < refs_md.index("In Sigma Book")
    assert "<b>returns</b>" not in short and "<b>returns</b>" not in html and "<b>One</b>" not in html

    assert 'class="agent-guide"' in html and "When to call a doctor" in html
    assert 'href="/parenting/meltdowns.md"' in html and "Read more: Meltdowns" in html and "Read more: Bedtime" in html
    assert 'class="step-ifnot"' in html
    assert 'id="disagreements"' in html and "0:10" in html and 'href="https://example.com/firm"' in html
    refs = html.split('id="references"', 1)[1]
    assert "Calm Homes" in refs and 'href="https://example.com/calm"' in refs and 'href="/episodes/rss_talk.html"' in refs
    assert refs.index("Calm Homes") < refs.index("Firm Boundaries") < refs.index("In Sigma Book")

    plain = json.loads(json.dumps(advice))
    for field in ("agent_guide", "when_to_call_doctor", "disagreements", "references", "books"):
        plain.pop(field)
    plain["problems"][0]["groups"][0]["steps"][0].pop("if_not")
    plain["problems"][0]["groups"][0]["steps"][1].pop("if_that_fails")
    plain["tips"][0].pop("if_not")
    plain_short = site.subject_md(group, [ep], plain, reg)
    plain_html = site.subject_page(group, [ep], plain, reg)
    assert "## How to use this guide" in plain_short and "## Playbook" in plain_short
    assert "## Where schools disagree" not in plain_short and "## References & Books" not in plain_short
    assert "agent-guide" not in plain_html and "Read more: Meltdowns" in plain_html
    bare = site.subject_md(group, [ep], None, reg)
    assert "## Episodes" in bare and "## Playbook" not in bare
    assert "parenting.json" not in bare and "parenting.json" not in site.subject_page(group, [ep], None, reg)

    head = html.split("</head>")[0]
    assert '<link rel="alternate" type="text/markdown" href="/parenting.md">' in head
    assert '<link rel="alternate" type="application/json" href="/parenting.json">' in head
    top = short.split("## How to use this guide")[0]
    assert "structured JSON at [/parenting.json](https://example.invalid/parenting.json)" in top
    assert "## Data window & citing" in top and "Data through 2026-01-01, 1 published episode; quotes are machine-transcribed" in top
    assert "Cite as: `<Episode title>, <Speaker> (<MM:SS>), <episode url>`" in top

    hidden = json.loads(json.dumps(advice))
    hidden["references"][0]["episode_ids"].append("rss:unpublished")
    hidden["disagreements"][0]["sides"][0]["evidence_episode_id"] = "rss:unpublished"
    text = site.subject_json(group, [ep], hidden, reg)
    data = json.loads(text)
    assert set(data) == {"subject", "title", "data_through", "episode_count", "urls", "agent_guide", "problems",
                         "disagreements", "references", "episodes"}
    assert set(data["urls"]) == {"html", "markdown", "json", "llms_txt"}
    assert data["data_through"] == "2026-01-01" and data["episode_count"] == 1
    assert data["problems"][0]["deep_md_url"] == "https://example.invalid/parenting/meltdowns.md"
    assert data["problems"][0]["groups"][0]["steps"][0]["if_not"] == ["Put the cup down and wait, then try once more."]
    assert [e["id"] for e in data["episodes"]] == ["rss:talk"] and "unpublished" not in text


def test_vercel_serves_markdown_to_agents_that_ask_and_keeps_it_out_of_search():
    """Vercel applies `rewrites` only after looking for a file, so negotiation has to sit in `routes` to beat the HTML page,
    and a matched route never reaches `headers`, so it carries its own Vary."""
    config = json.loads((site.ROOT / "vercel.json").read_text())

    def markdown_for(path: str) -> str | None:
        for r in config["routes"]:
            assert r["has"] == [{"type": "header", "key": "accept", "value": ".*text/markdown.*"}]
            assert r["headers"]["Vary"] == "Accept"
            if m := re.search(r["src"], path):
                return r["dest"].replace("$1", m[1] if m.groups() else "")
        return None

    for path, twin in (("/", "/index.md"), ("/parenting", "/parenting.md"), ("/parenting/", "/parenting.md"),
                       ("/parenting/meltdowns", "/parenting/meltdowns.md"), ("/episodes/rss_a", "/episodes/rss_a.md"),
                       ("/episodes/rss_a/", "/episodes/rss_a.md"), ("/episodes/rss_a/t12", "/episodes/rss_a/t12.md"),
                       ("/tickers/BRK.B", "/tickers/BRK.B.md")):
        assert markdown_for(path) == twin, path
    for path in ("/style.css", "/llms.txt", "/parenting.md", "/parenting.json", "/sitemap.xml", "/show-art/a.jpg"):
        assert markdown_for(path) is None, path
    headers = {r["source"]: {h["key"]: h["value"] for h in r["headers"]} for r in config["headers"]}
    assert headers["/(.*)\\.md"] == {"X-Robots-Tag": "noindex"}
    assert 'rel="llms-txt"' in headers["/(.*)"]["Link"]
