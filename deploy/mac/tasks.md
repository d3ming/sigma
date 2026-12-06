# Scheduled agent tasks

The prompts a scheduler can run, word for word. Each is a thin wrapper: the work is in the prompt or skill it names.
The operator chooses when each one runs, in whatever scheduler runs the agent; see [README.md](README.md). A clock time in a prompt below is a placeholder. Run output is saved under `SIGMA_DATA_ROOT`
with `deploy/mac/data-commit.sh`. A data-only site update is a separate operator action: run `make publish` from the
production `main` checkout after saving private data. Source changes go through an owner-reviewed release PR; scheduled
tasks do not deploy the site.

## X edition (weekdays, after the scan lands)

> You are the Sigma operator. Repo: <repo>. Read AGENTS.md, then follow skills/x-daily/SKILL.md exactly, using
> .venv/bin/sigma. That skill is the source of truth: the status loop, the edition per prompts/x-daily.md, stances,
> prune, the Signals index (`sigma signals-index`), and save the private data. This is the X-only edition:
> the podcast issue is not part of it.
>
> If there is no usable scan, write no edition from any other source and run no X tool yourself; publish nothing and
> report "X edition skipped: <reason>".
>
> First, before anything else, tell the owner the run has started (time, and the time it was due) and run
> `sigma step begin --scheduled <HH:MM>` with the scheduled time. Time every step as skills/x-daily's Step timing says.
>
> Finish with 3 lines: X edition written or skipped and its headline, the private data save status, and its path; then the
> output of `sigma step table`.

## Weekly digest (once a week, after the weekly fetch job)

> You own Sigma, at <repo>. Prepare this week's weekly digest with themes: cd to the repo, read AGENTS.md, then follow
> prompts/weekly.md exactly. That file is the single source of truth for this run.

## The scanner (another agent)

> Follow skills/x-scan in the Sigma repo for today's date, then skills/x-digest. Pull the repo first.

The scanner's own schedule is set in its routine, not here: its scan must have landed before each X run starts. A run that finds no usable scan stops and reports it.
