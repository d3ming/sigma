# Keep a subject's guide

A topic group with `"rated": false` can have a guide, `guides/<group id>.json` in the data root
([schema](../schema/guide.schema.json)). It is the subject's page: problems a tired reader would recognize, a few short
steps under each, and the full tips behind them. Tips live only here, so an episode's own page, the home feed, search and
claims stay as they were.

## The standard

- **A step is an action.** It says what to do now, in one short line a reader can follow without opening the tip. Add the
  guest's exact words when saying something is the step.
- **A tip can be carried out.** It has numbered actions under `do` and at least one concrete example. Every "don't" comes
  with what to do instead. A tip never ends by admitting it does not say what to do: find the action in the source or drop
  the tip.
- **The guest's example comes first.** Write `our_example` only when the guest gives none. Never write one about sleep,
  feeding, health or safety; put `guests_only` on those problems.
- **Quote marks mean exact words.** Everything else is a paraphrase in plain, short words.
- **Credit each part.** Name who says what when a tip has two sources. Say "both" only when each said it. When guests
  disagree, show who holds which view in `disagreements`: one side per school, each citing an episode second or a source
  link, shown under "Where schools disagree".
- **Keep the fallback with the step.** When the source says what to do if the first try fails, put it in the step's
  `if_not` (shown as "If that fails"; `if_that_fails` is the same field's other name), and on the tip when it belongs there.
- **Books are grounded too.** `references` (also read as `books`) is the shelf: title, authors, school, what it is for, an
  http(s) link, and the Sigma episodes that discuss it. `episode_ids` must be published episodes; `problem_ids` names the
  problems a book owns. The page groups the shelf by school under "References & Books".
- **The short page is the playbook; problem pages are deep.** `<subject>.md` holds `agent_guide` first (how to use the
  guide, then `when_to_call_doctor` red flags), then only the short steps per problem, disagreements and references. Full
  tips, exact words and timestamps live on each problem's own page; never repeat them on the short page.
- **Keep ages, cautions and hedges**, in the short step too when they change what a reader should do. Put "check with your
  pediatrician" before the action it guards.
- **Length follows the source.** A short tip is fine. Add a problem only when published episodes give real steps for it.
- **Never change a published problem `id`.** It is the link people have shared. Change its `name` instead.

`sigma entities check` refuses a guide that breaks the parts a machine can see, and publishing stops on the same faults:
a missing action or example, our example where it is not allowed, a changed quote, an unspoken number, a dead reference and
a tip no step points to. It cannot tell whether a paraphrase is fair. That is the reviewer's job.

## Add an episode

1. Take it through the normal path: `sigma custom-run <slug> --url <url> --topic <topic id>`, then write,
   review and export it. A tip can only cite an exported episode.
2. Read the whole transcript with the guide open. For each piece of advice, choose one: it sharpens a tip, it adds a
   tip, it disagrees with one, or it adds nothing. Most advice adds nothing.
3. Write or change the tip. Give each source its `spans` in transcript seconds, and a `start` at or just before the advice.
   Set `updated` to today on every tip you add or change; the newest one is the page's Updated date.
4. Point a step at it. Rewrite the step if the new advice is better, and keep each problem to the few steps that matter.
   Check guests' names and titles against the show's own page.
5. Run `sigma entities check`.
6. Have someone who did not write it compare every changed tip, step and quote with the transcript, at least a minute
   either side of each span. Fix what they find and have the fixes read again.
7. Build the site, open the page at phone width and follow one changed step into its tip. Then publish.
