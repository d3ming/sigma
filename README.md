# Sigma

Sigma is open-source tooling for ingesting sources and making sense of them. Its checked podcast and X pipeline publishes cited claims; source-reading skills extend reading to issuer disclosures, filings, articles and public communities. Its site shows the tooling at work, with posts curated by the maintainer. Code handles collection, validation and publishing; an agent follows the prompts to score and summarize.

## Run your own

Run `make setup` to install an editable Python environment, transcription tools and Git hooks. On macOS,
install [Homebrew](https://brew.sh) first; elsewhere, install [uv](https://docs.astral.sh/uv/getting-started/installation/)
and `ffmpeg` with your package manager. Setup chooses Python 3.12 and MLX on Apple silicon, or CPU Whisper elsewhere.

For an existing private data directory:

```bash
export SIGMA_DATA_ROOT=/absolute/path/to/private/data
make setup
.venv/bin/python -m sigma.cli doctor
```

Setup updates only the private `operator.json` runtime paths, preserving scanner and video settings. Keep `SIGMA_DATA_ROOT`
exported when running Sigma. `sh scripts/bootstrap.sh --help` describes installation and configuration behavior.

For a separate empty demo, copy the examples explicitly before setup:

```bash
export SIGMA_DATA_ROOT="$(mktemp -d /tmp/sigma-demo.XXXXXX)"
cp -R examples/data/. "$SIGMA_DATA_ROOT/"
make setup
.venv/bin/python -m sigma.cli site --out /tmp/sigma-site
```

The demo contains no follow list, claims or research posts. Open `/tmp/sigma-site/index.html`; add your own sources
and people before ingesting. Neither setup nor a local build publishes a site or enables scheduled jobs.

`SIGMA_DATA_ROOT` is the only home for operator inputs and output. Keep it outside the checkout, or use the ignored `data/` link. Public code never carries your follows, transcripts, drafts, scores or published content. Site identity belongs in `site.json` there; the checked-in example is generic.

## Operate the desk

For a request to ingest named sources and report on a topic, follow [ingest-request](skills/ingest-request/SKILL.md). Use [signal-discovery](skills/signal-discovery/SKILL.md) for a bounded US-market sweep and [source-reading](skills/source-reading/SKILL.md) to read the underlying evidence across source types. [The source comparison](docs/source-research.md) explains the design choices.

Start with `sigma --help` and `sigma doctor`. Agents sharing one instance follow [docs/operators.md](docs/operators.md): one publisher, any number of contributors. Every claim needs a source, speaker and timestamp. Fix a failed grounding check before publishing.

Use `sigma transcribe <run> --language zh` for newly decoded Mandarin audio. Existing transcripts are reused.
Use `sigma translate-audio <audio-file> --language zh --out <translation.json>` for a separate,
timestamped machine translation into English. Verify publication quotes against the source transcript and audio.

To look up recorded episodes, publication links and transcripts, use [the agent guide](docs/agent-guide.md).

For an explicitly requested public Pick, run `sigma custom-run <name> --url <episode-url>`, then follow the printed transcription
and status commands. This records a user pick without adding a source or scheduling future episodes. Picks retain their
independent rating, unless the main subject (`--topic`, or the first topic of the write-up) belongs to a topic group marked
`"rated": false` in `entities.json`. Those episodes are never scored, stay off the home feed and get their own page at
`/<group id>/`, organized by the group's [guide](prompts/guide.md). Find's picks filter includes episodes below the homepage rating floor. Set `picks_label` in private
`site.json` to name that filter and its episode badges. `--picks` still accepts a candidate JSON list.

Research lists special reports and articles. Set `"kind": "special-report"` in `research/posts/<slug>.json` to put a post in the report library. Add the slug to `research/index.json` only after the maintainer approves that draft. An invalid listed post stops the build.

The site is built locally from private data and uploaded prebuilt by `make publish` from a `develop` head whose CI passed
(a post still needs the maintainer's yes). `scripts/release.sh --help` owns what it checks and its dry run.

## Contribute

Read [AGENTS.md](AGENTS.md), [CONTRIBUTING.md](CONTRIBUTING.md) and [REVIEW.md](REVIEW.md). [Architecture](ARCHITECTURE.html) explains the ownership boundaries; [the agent guide](docs/agent-guide.md) explains how to use the evidence.

## License

[MIT](LICENSE). Source material belongs to its creators. Transcripts stay outside this repository. A site can serve eligible copies through its publication checks.
