# AGENTS.md

Sigma is open-source tooling for ingesting sources and making sense of them. Its site shows the tooling at work and the
owner's view of how to use it. A stranger can clone it, supply their own follow lists, and run
the pipeline and the site. The owner's instance has a [Mac publisher and cloud contributors](docs/operators.md).

| Rule | Enforcement |
| --- | --- |
| An episode link alone from the owner requests a live Picks entry. Honor an explicit private scope. | [Ingest request](skills/ingest-request/SKILL.md) routes intake. `sigma status` drives Picks through checked export and live verification. |
| A duplicate episode keeps its Pick flag and the Pick editorial’s source timestamps. | The site merges the editorial and its source before building the Picks index and episode page. |

The publisher pushes to `develop`; contributors open PRs. Source reaches `main` through a reviewed `develop`→`main` PR. A passing release
PR authorizes publication, including new public pages, without another owner approval, except a post. Use `make publish`. Merging alone does not deploy. Keep automatic Git deployments
disabled. Private migration notes never enter this repository or its history.

## Where things are

- [SECURITY.md](SECURITY.md): what counts as private, and how to report a problem.
- [CONTRIBUTING.md](CONTRIBUTING.md): how to propose a change and what stays out of the repo.
- [REVIEW.md](REVIEW.md): how to review a change and the `develop`→`main` release PR.
- [docs/architecture.md](docs/architecture.md): how the pipeline, data root and site fit together.
- [deploy/mac/README.md](deploy/mac/README.md): the publisher's macOS setup.
- [skills/test-audit](skills/test-audit/SKILL.md): whether a test earns its place; apply it to every added or changed test.
- [prompts/](prompts/): the prompts the scheduled agents follow word for word.

## Tenets

- **An ungrounded claim stops the work.** Every published signal carries a speaker, a timestamp and a link, and code
  checks it against the source. Never publish around a failed check, and never fill in a missing value.
- **One owner per fact and per decision.** Change the owner and update its callers; never add a second path, alias or
  fallback beside it. Redirects exist only where outsiders hold old links.
- **Nothing private in the repo, ever.** Follow lists, published output, post drafts, scores, notes and the call ledger
  live in a separate private data repo and reach the code through `data/` or a setting. The owner's holdings and sizes never enter any repo; what a poster publicly shares about their own portfolio is ordinary attributed evidence.
  Anything committed may be read by anyone.
- **Sigma does not duplicate the owner's private research.** The site may publish opinions and articles, but only ones
  curated with the owner, never a copy of his private research or his own calls.
- **Evidence is not permission.** Prepare the full proposal yourself; the owner authorizes what is his (below).

## What needs the owner's go

Bring a reviewed dry run, and wait for an explicit yes, for:

- changing the repo's visibility;
- deleting data that has no saved copy;
- a force-push or history rewrite outside `develop`;
- a credential, permission, domain or hosting-account change;
- anything sent or posted as the owner;
- publishing a post (an opinion or article): the owner curates each one.

Everything else is yours to decide. Be bold with reversible work.

## Working here

- Work in a worktree, never in the primary checkout.
- Commit subjects are [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/), 72 characters at most.
- Err toward a body. The subject says what changed; the body says why, what you chose over what, and how you proved it.
- Never name the owner or anyone behind the project in files or commit messages: write "the owner" or "the maintainer".
  Private holdings, contact details and personal identity stay out. Keep public site identity in operator configuration; a handle explicitly designated public is not a private word. Add
  a private word with `scripts/private_words.py --add` (stdin), never in a file. Run `git config core.hooksPath .githooks` once per clone.
- Early history, before this guard, names the owner's domains and handle. The owner accepted it as it stands: no history
  rewrite, no force-push. Keep current files clean; do not copy old strings forward from history.
- Commits use the GitHub no-reply address, which is set in this repo's config. Check it with `git config user.email`
  before your first commit. Create commits locally when an API cannot set that identity explicitly.
- Use `--force-with-lease` for rewrites on `develop`; preserve other contributors' work.
- **Prove a change by using it.** Run the command a person or a routine would run, on real inputs, and put the command
  and what it printed in the commit message. A passing test suite is not proof that a tool works.
- Use at most one helper agent, unless the owner has asked you to coordinate others.
- Use the project `podcast_editor` agent for episode editing; its model and effort live in `.codex/agents/podcast-editor.toml`.
- Use the `prompt-engineer` skill for repository instruction-text changes.
- Keep the active task list in the configured private data root. Add steers to it, preserve earlier work unless canceled, and summarize the changed and remaining tasks after a steer.

## Commands

- `make check`: private words, agent docs, imports, rubric version, full suite; the pre-push hook runs it. `make test-fast` for quick feedback.

## Verification

Choose proof with [verify](skills/verify/SKILL.md) and its feature map.

- UI: drive affected journeys and entry points; retain actions, results and browser evidence. HTTP/HTML checks do not prove interaction.
- CLI/data: run the actual command in isolated data and inspect outputs and side effects. Keep automatic proof of grounding, calculations, privacy and stored-data integrity.
- Instructions: run document guards; exercise changed instructions in a fresh context when practical.
- Publication: use reviewed main, `make publish` and live checks. Never release fictional fixtures.

## Tests

- **No test-driven development.** Do not write a test before the code it tests, and do not write tests to steer a
  design.
- A change needs no new test. A test is admitted only when its expected value comes from outside the code: a failure
  seen in real use, a value worked out by hand, a rule the owner stated, or what an installed command does. The full
  rules are in [CONTRIBUTING.md](CONTRIBUTING.md) and the banned list is there too.
- Tests stay offline and build throwaway roots; they never read `data/` or real published output.

## Leaving a trail

- **Write no comments.** Explain why in the commit message; the one exception is a single line an agent would otherwise "fix" wrongly (no measurements).
- Updating a document cuts what code, config or `--help` already says, never adding current state.
- Deleted features live in Git history (state what went and why in the commit body); accepted limits get a `Known limit:` paragraph in the commit body.
