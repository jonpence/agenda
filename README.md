# Agenda

Agenda keeps a team's work in Markdown cards under `todo/`. It runs on Python
3.11 or later with the standard library.

Returning to a project? Run `agenda next` to read the handoff. Looking for
free work? Run `agenda pick` to see which card has priority. Someone may have
marked a different card for you, so use `agenda show ID` for a specific assignment.
[Choose a starting command](docs/TASKS.md#choosing-a-starting-command) for one
backlog or a whole office.

| What do you need? | Start here | Where the information lives |
|---|---|---|
| Coordinate agents in linked worktrees | [Shared numbers and claims](#several-agents-at-once) | Local files under the common Git directory |
| Discuss work across repositories on one machine | [Post Office](#cross-project-correspondence) | A separate local Git repository |
| Find changes ready to try | [Human checks](#waiting-for-a-person-to-try-a-change) | The card's status, instructions and Notes |
| Search work and visible correspondence | [Query from the terminal](#query-from-the-terminal) | The current backlog or connected office, with local saved searches |
| See what was reviewed and what changed | [Review history](#review-history-that-travels-with-a-card) | Markdown events in `todo/reviews/ID/` |

Commit cards and review files so other checkouts can read them. Linked worktrees
share reservations, claims and mail immediately. Independent clones have separate
local state.

## Contents

1. [Install and upgrade](#1-install)
2. [Quick start](#2-quick-start)
3. [Commands](#3-commands)
4. [Scenarios](#4-scenarios)
5. [Configuration](#5-configuration)
6. [Documentation](#6-documentation)
7. [Working on Agenda](#7-working-on-agenda)
8. [License](#8-license)

## 1. Install

From the root of this checkout, install Agenda and verify that the commands
described here are available. The package named `agenda` on PyPI is unrelated.

```bash
python -m pip install -e .
agenda --version
agenda state --help
agenda wait-for-check --help
agenda review --help
agenda office next --help
```

`python -m agenda` also works in the Python environment where you installed it.
This checkout reports `0.11.0`. It includes the optional [Post Office](#cross-project-correspondence).
Upgrading from 0.8.0 keeps existing standalone mail, counters and claims in place.
No state migration is needed for that upgrade. Joining an office is a separate step.

### Optional agent skill

Run `agenda skill path` to locate the [bundled skill](agenda/skills/agenda/SKILL.md).
The skill links to short guides for cards, reviews and Post Office notices.
You can point an agent at that directory or install a separate copy.
For example, preview the files before installing for Codex.

```bash
agenda skill install --agent codex --dry-run
agenda skill install --agent codex
agenda skill status --agent codex
agenda skill update --agent codex
```

Use `--agent claude` for Claude Code or `--dest DIR` for the exact folder
that should contain `SKILL.md`. Upgrading Agenda leaves these copies alone.
Run `update` when ready. If you edited a guide, Agenda lists the affected
files and leaves the entire copy alone. See [skill updates and recovery](docs/TASKS.md#installing-the-agent-skill).

### Upgrade an existing Git backlog

The following steps apply to backlogs still using the older per-user counters and claims.
Pause writers and back up the old `ids.json` and `claims.json` files if present.
Upgrade every writer, reader and CI job. From the environment that held the old
state, run these commands once per backlog.

```bash
agenda state --dry-run
agenda state
agenda check
agenda check --branches
```

If different environments kept separate state, add `--from-home DIR` for each
additional folder to **both** state commands. Compare the preview with the highest
numbers issued and the live claims before writing. Resolve discrepancies first.
Keep the originals until you have verified the result in each worktree.
See [migration and recovery](docs/TASKS.md#upgrade-a-git-backlog).

A new Git backlog initializes shared records on first use. Existing cards require
no conversion. Mark a card as waiting only when its remaining work is a human check.

### In CI

Run `agenda check` on the backlog checkout. It checks cards, annotations, human
check instructions and review links without needing the original review commits.
Use `check --branches` locally when you want to inspect other worktrees and refs.

This GitHub Actions job assumes two repository variables. Set `AGENDA_REPOSITORY`
to the Agenda repository in `owner/repo` form and `AGENDA_REVISION` to a full
commit ID available to the runner that includes the commands above.

```yaml
jobs:
  backlog:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/checkout@v4
        with:
          repository: ${{ vars.AGENDA_REPOSITORY }}
          ref: ${{ vars.AGENDA_REVISION }}
          path: .tools/agenda
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install ./.tools/agenda
      - run: agenda check
```

## 2. Quick start

```bash
# Make a backlog. T cards are engineering work; D cards are for a person and are never offered to an agent.
agenda init --name "Shop" --kind T="engineering" --user-kind D

# Write a card, with the criteria that say when it is finished.
agenda new T "Parse the config" --name config-parser --priority 2 \
    --description "What, why, where to start." \
    --accept "it parses every file in tests/data" --accept "errors name the line"

agenda pick      # the most urgent open card an agent may do, printed in full
agenda list      # one line per open card

# Close it with a verdict on each criterion.
agenda done T-1 --met 1 --unchecked "2: no malformed file to try yet" --note "pytest: 12 passed"

agenda check     # every card well formed (exit 1 if not)
```

The backlog is found by walking up from the current folder to the first `todo/todo.toml`, so the commands work
from anywhere in the repository.

A card is Markdown with TOML front matter, written by `agenda new` and readable by hand:

```markdown
+++
id = "T-1"
name = "config-parser"
title = "Parse the config"
kind = "T"
priority = 2
status = "open"
created = "2026-12-19"
next = false
depends = []
relates = []
files = []
+++

## Description

What, why, where to start.

## Acceptance criteria

- it parses every file in tests/data
- errors name the line

## Notes
```

## 3. Commands

`agenda -h` lists them, and `agenda <command> -h` has every option.

| Command | What it does |
|---|---|
| `next` | Resume from the handoff and cards marked next. If none appear, see what `pick` suggests. |
| `pick` | Find a free card by priority, oldest first among equals. `--claim` takes the selected card. `--routine` limits the choice to routine work. |
| `show ID...` | A card in full, with related cards, decisions, annotations and a review summary when available. |
| `list` | One line per card, with filters (`--kind`, `--status`, `--file`, `--grep`, `--found`, `--decision`, and more). |
| `batch EXPR` | Propose ready cards that can be worked on together based on known paths. No claims are taken. |
| `query EXPR` | Search cards, decisions, annotations, reviews and visible mail. Discover fields, names and ID lists with `--fields`, `--saved` and `--collections`. |
| `new` | Write a card, or many linked cards from one TOML file (`--from-file`). |
| `wait-for-check` | Record what a person should try and release the card's claims. |
| `reopen` | Return a waiting card to the work queue with a note about the failure. |
| `done` | Close a card with a verdict on each acceptance criterion (`--drop` abandons it instead). |
| `edit` | Change fields, replace a section, append a note, or open the file in your editor. |
| `annotate`, `notes` | Write and list notes that span several cards: how they interact, where to start. |
| `review` | Read review rounds, compare revisions or append evidence. |
| `mail` | Send requests between worktrees, wait for answers and recover a card's correspondence. |
| `office` | Connect Git projects, exchange mail with `--office NAME`, back up and restore private correspondence. |
| `office next NAME` | See whose turn it is across projects, including mail and human checks. `--all` shows the queue and blocked cards. |
| `office overview NAME` | See mail counts by project and inbox, plus human checks by project. |
| `handoff` | End a session with a pinned note that the next `next` prints first. |
| `brief` | Print a card as the prompt for an agent you start, with its write set. |
| `move` | Carry cards to another backlog, leaving stubs behind. |
| `decisions` | List the decision records cards may name, and what each left open. |
| `stale` | List open cards whose files changed since the card was last edited. |
| `state` | Inspect or migrate shared Git counters and claims. Use `--dry-run` to preview. |
| `check` | Validate cards, annotations, decisions and review history. Add `--branches` for local ID conflicts. |
| `init`, `import` | Make a backlog, or convert a Markdown one. |

The reading commands (`pick`, `next`, `show`, `list`, `query`, `notes`, `decisions`, `stale`, `review`) and mail subcommands take
`--format table|wide|markdown|json` and `--color auto|always|never`. For mail and reviews, use `--body` for literal text, `--body -` for stdin
and `--body-file` for a file. Card descriptions, notes and human check steps also accept stdin or an existing file path.

Exit codes: 0 done; 1 `check` found problems or a mail wait timed out; 2 a usage error, or no backlog.

## 4. Scenarios

### Query from the terminal

Find five ready cards by how much work they would free, or start with a saved search.
The base installation includes the query engine and a set of built-in searches.

```sh
agenda query 'ready:yes needs:routine sort:-unblocks,priority' --limit 5
agenda query 'type:card path:src/layout/ -status:done'
agenda query 'file:src/**/*.toml'
agenda query 'shares-files:T-15'
agenda query 'status:open' --groups
agenda batch 'status:open' --limit 4 --strategy throughput
agenda query 'ready:yes conflicts:0 unscoped:0 sort:priority,-unblocks'
agenda query '@revisit'
agenda query '@reconsider' --show stale,changed-decision
agenda query 'type:card live-backlinks:>0 sort:-live-backlinks' --show live-backlinks,linking-card
agenda query 'linked:T-1' --show status,linked
agenda query 'type:decision links-to:press:T-1'
agenda query 'type:card word:"red ink" -word:sample'
agenda query '(@checks OR @findings) age:>1w sort:created'
agenda query '@unblock needs:routine sort:priority' --show size,needs,blocker
agenda batch '@unblock needs:routine sort:-unblocks,priority' --limit 4
agenda query --fields
agenda query --saved --office studio
agenda query '@morning' --office studio --format json
```

Moving a filter from [list to query](docs/TASKS.md#from-list-to-query)?
A plain `agenda list` includes active work and cards waiting for a human
check. Its equivalent is `agenda query 'status:open OR status:active OR status:waiting'`.
Use `status:open` alone to match `agenda list --status open`.

To share an audit with everyone who clones the backlog, put the following
in `todo/todo.toml`, using card IDs that exist in your project.

```toml
[collections.proofs]
type = "card"
ids = ["T-1", "T-2"]

[searches]
proofing = "depends:$proofs OR mentions:$proofs"
```

Run `agenda query '@project.proofing status:open'` to find open cards
that depend on or mention either proof. Use `agenda query --saved` for
searches and `agenda query --collections` to see the IDs. The
[query guide](docs/TASKS.md#project-searches-and-collections) covers
decision citations, private combinations and office scope.

To watch a project's terminology, put a named list in `todo/todo.toml`.

```toml
[vocabulary.retired]
terms = ["red ink", { text = "PDF", case_sensitive = true }]
```

`agenda query 'kind:T vocab.criteria:retired'` checks acceptance criteria
on T cards and shows which terms matched. Use `vocab:retired` for a broader
search. Each project supplies its own list. The [query guide](docs/TASKS.md)
covers phrases, fields and missing lists.

Use `linked:T-1` to find direct connections through `depends`, `found` or
`relates` in either direction. In a single backlog this finds the same cards
as `agenda list --all --relates T-1`. Use `relates:T-1` for cards that name
T-1 in their own `relates` field. In an office, qualify the target to include
cross-project connections, for example `linked:press:T-1`.

To find warnings, try `agenda query 'callout:warning OR callout:caution'`.
Callout searches use the optional [Markdown parser](docs/TASKS.md#search-fields-and-saved-queries).

For a briefing, ask several questions in one command. Agenda loads the
workspace once and returns each answer under the name you chose. Here
`ready.results` and `mail.results` each contain up to five matches.

```sh
agenda query --ask ready '@unblock' --ask mail '@unanswered' --limit 5 --format json
```

Add `--office studio` to search across connected projects. Omit
`--format json` for a separate table under each name.

`query` and `batch` expand saved names inside a query. A name on its own
keeps its ordering. When combining searches, set the order with one outer
`sort:`. Existing saved searches keep their meaning. If a script searches
for text containing a whole `@name`, use `agenda query 'literal: Check @checks'`
or quote that word in a structured query such as `type:card "@checks"`.

Use `query --groups` to inspect shared paths in the results. `batch` checks
for conflicts with ongoing work across the project and explains every
skipped card. Use `--include T-3` to keep a particular card in the batch.
Neither command changes cards or claims.

Before assigning work, check for shared files across cards and live claims.
`conflicts:0` rules out known collisions with ongoing work. Add `unscoped:0`
to exclude projects with other active or claimed cards missing usable paths.
Use `overlaps:0` to avoid shared files with any other unfinished card.
By default they see declared paths. [Branch tracking](docs/TASKS.md#tracking-a-branch)
adds changes Git sees in a worker's checkout, including untracked files.

File comparison queries also report **coverage** for every project, even
when no cards match. For example, if only two of three ongoing cards have
complete paths, the third could still collide with your next assignment.
Work outside Agenda can go undetected. The summary goes to standard error
or the `coverage` array in JSON.

Scripts get an ordered `results` array, a `total` before limiting and an
`unavailable` list. Check that list before treating an empty result as definitive.
See [query output, scope and fields](docs/TASKS.md#search-fields-and-saved-queries).

### Cross-project correspondence

The optional Post Office lets two projects discuss a request while keeping separate backlogs.
From the parent directory of two Git repositories with Agenda backlogs, try the following.
Both backlogs should already have a card named `T-1`.

```sh
agenda office init studio
agenda office join studio --as compiler --dir compiler/todo
agenda office join studio --as library --dir library/todo
agenda mail send T-1 --office studio --dir compiler/todo --to library:main --body "Check the new input."
agenda mail inbox main --office studio --dir library/todo
```

Use the printed request ID for `REQUEST`. A question keeps the request open. Only a final reply resolves it.

```sh
agenda mail associate REQUEST T-1 --office studio --dir library/todo
agenda mail say REQUEST --office studio --dir library/todo --body "Which input?"
agenda office overview studio
agenda office next studio
agenda mail wait REQUEST --office studio --dir compiler/todo --activity
agenda mail say REQUEST --office studio --dir compiler/todo --body "The empty string."
agenda mail reply REQUEST --office studio --dir library/todo --body "Checked. It returns an empty list."
agenda mail wait REQUEST --office studio --dir compiler/todo
```

The request stays on `compiler:T-1`. The library team can find it from its own `T-1`,
even after answering. The office overview counts conversations and unanswered requests
separately. It also reports clarifications, human checks and the last known backup status.

Try `agenda office next studio` after each message. When the library asks which input
to test, the compiler team has the next turn. Once it supplies the example, the turn
returns to the library team, which has owed the final answer throughout.
Use `--project library` to focus on one team or `--all` to
see the queue and what's blocked. Reading the queue never claims a card or acknowledges mail.
See [how Agenda orders turns](docs/TASKS.md#whose-turn-is-it).

### Waiting for office mail

From a connected project, a subscriber with an assigned inbox or open request can
wait for new requests, follow-ups and final answers with one command.

```sh
agenda office pending studio --subscriber reviewer --wait --format json
```

Already unread notices return immediately. Add `--timeout 60` to wait up to a minute.
After handling each notice, acknowledge its ID with `office seen` before waiting again.
See [waiting for a notice](docs/TASKS.md#waiting-for-a-notice) for setup and exit codes.

### Private links and dependencies

From the compiler checkout, inspect both cards and record an informational link.

```sh
agenda show T-1 library:T-1 --office studio
agenda list --project library --office studio
agenda office link studio T-1 library:T-1
```

If compiler work actually requires the library card to be done, add a dependency.
The link and the dependency live in the office. Neither changes the tracked cards.

```sh
agenda office link studio T-1 library:T-1 --depends
agenda check --office studio
agenda pick --office studio
agenda brief T-1 --office studio
```

Only commands with `--office` consult private dependencies. They use the connected
worktree's current files, including uncommitted changes. An unavailable prerequisite
prevents a claim. See [checkout selection and dependency states](docs/TASKS.md#private-dependencies).

### Private office backup and recovery

Office records are automatically committed **locally**. A remote backup is opt-in.
To create a private GitHub backup with an authenticated GitHub CLI and Git transport, or restore it
on a replacement machine, see [backup and recovery](docs/TASKS.md#511-backup-and-recovery).

```sh
# On the original machine, after reviewing the office contents
agenda office init studio --github OWNER/REPOSITORY --backup
agenda office doctor studio

# On a replacement machine, using a fresh Agenda home
agenda office restore studio --github OWNER/REPOSITORY --projects DIRECTORY
```

Restoring alone leaves publication disabled. Include `--backup` on restore to resume it.
The office holds correspondence. Back up participating projects separately.
Omitting `--office` keeps using standalone mail, including after joining an office.
See the [manual](docs/TASKS.md#510-post-office) for notification routing, migration and recovery.

### A review across worktrees

Once per backlog, run `agenda mail init`. The lead waits for requests with `agenda mail inbox main --wait`.
A builder sends a request and waits for its answer using the ID printed by `send`.

```bash
agenda mail send T-1 --to main --base main --head HEAD --body "Please review the parser."
agenda mail wait REQUEST_ID
```

In the lead's checkout, `agenda mail reply REQUEST_ID --body-file review.md` gives the final answer.
To preserve evidence for future clones, record a [review event](#review-history-that-travels-with-a-card).
An early reply is still there when the builder starts waiting. Recover the IDs with `agenda mail threads T-1`.
The [manual](docs/TASKS.md#58-correspondence-between-worktrees) covers further rounds and timeouts.

Mail lives in the shared Git directory, outside the worktrees. Outside Git it uses Agenda's state directory.
Both participants need access to the same local mailbox.

### Review history that travels with a card

`agenda review T-7` shows the evidence, findings, decisions and checks on the
integrated revision. `agenda show T-7` gives a short summary. To compare a new
candidate against every round, use `agenda review T-7 --candidate HEAD --base main`.

Write each event with an explicit public role. Keep the records on a separate
branch or in a follow-up commit to keep them out of the diff being reviewed.

```bash
agenda review T-7 round --event t7-r1 --who reviewer --base main --head topic --scope "Parser" --checks "Unit tests passed" --omitted "Load test" --body "Checked three input sizes."
agenda review T-7 finding --event t7-limit --round t7-r1 --who reviewer --severity high --file parser.py --line 12 --expected "Accept 32 bytes" --body "A 21-byte input fails."
```

A fix stays open until a recheck passes or the reviewer dismisses the finding.
The comparison uses the recorded integration commit when available and otherwise
uses `HEAD`. It reports an exact commit, an identical tree, changed paths or unknown
coverage. A tree comparison alone cannot establish approval.

Commit the Markdown files in `todo/reviews/T-7/` with Git. Agenda never copies local
mail automatically. See [the complete workflow](docs/TASKS.md#59-review-history).

### A session, start to finish

An agent begins every session the same way and leaves a handoff when asked to.

```bash
agenda next                      # the last session's handoff, then the cards it marked next
agenda show T-5                  # one card in full
# ... do the work ...
agenda done T-5 --met all --note "pytest: 14 passed"

agenda handoff --template > handoff.md     # the sections to fill: Done this session, State, Next, Watch out
agenda handoff --note handoff.md --next T-6 T-7 --author "your name"
```

The handoff is pinned, so the next `agenda next` prints it first, followed by T-6 and T-7. The previous handoff
is unpinned and kept as history.

### Closing a card honestly

`done` refuses a card with acceptance criteria until each one has a verdict, and lists what is missing:

```console
$ agenda done T-1 --note "tests pass"
agenda: T-1 has 2 acceptance criteria; say of each whether it was met (criteria 1, 2 not yet):
  1. it parses every file in tests/data
  2. errors name the line
```

Give a verdict by number. The verdicts are written into the card as task boxes, with the reason under any
criterion that was not met or not checked:

```bash
agenda done T-1 --met all --note "pytest: 12 passed"
agenda done T-1 --met 1 --unmet "2: the line number is off by one" --note "see the failing test"
agenda done T-1 --met 1 --unchecked "2: no malformed file to try yet"
agenda done T-1 --drop --note "superseded by T-9"          # abandoned: needs no verdicts
```

### Waiting for a person to try a change

When the implementation is ready, write down what to try and what should happen.

```bash
agenda wait-for-check T-7 --steps "Preview two pages in landscape. Both margins should fit."
agenda list --status waiting
agenda show T-7
```

The card stays open, marked `w`. Agenda releases all claims and clears the next marker. It leaves the agent queue and blocks dependent work by default.
If the check fails, use `agenda reopen T-7 --note "Page two clips the right margin"`.
After a fix, request another check. When it passes, close the card with the usual
criterion verdicts and a note saying who tried what. Each attempt stays in Notes.

If export can use the implementation before the preview passes, grant that
exception on export alone. Other consumers of T-7 still wait.

```bash
agenda new T "Export preview" --depends T-7 --accept-waiting T-7
agenda query 'accept-waiting:T-7'
agenda query 'has:at-risk'
```

A failed or withdrawn check blocks new claims on that consumer. Agenda flags work
already underway or completed and preserves existing claims.

Upgrade readers, hooks and CI **before** using either `waiting` or
`accept_waiting`. Older checkers reject the new field. Existing cards need no
migration. See [human checks](docs/TASKS.md#human-checks).

### A build plan: many linked cards at once

A card's id is given only when it is written, so cards written together cannot name each other by id. Put them
in one TOML file, give each a local `key`, and link them by key:

```toml
# plan.toml
[defaults]
kind = "T"
priority = 2

[[card]]
key = "schema"
title = "Design the orders table"
name = "orders-schema"
needs = "design"
accept = ["the migration applies to an empty database"]

[[card]]
key = "api"
title = "Add the orders endpoint"
name = "orders-api"
needs = "routine"
depends = ["schema"]                 # the card above, by its key
files = ["src/orders.py"]
accept = ["GET /orders returns the seeded rows", "an unknown id is a 404"]

[[card]]
key = "docs"
title = "Document the orders endpoint"
depends = ["api"]
priority = 4
```

```console
$ agenda new --from-file plan.toml --dry-run      # checks the whole file and writes nothing
$ agenda new --from-file plan.toml
schema -> T-2     Design the orders table
api    -> T-3     Add the orders endpoint  depends T-2
docs   -> T-4     Document the orders endpoint  depends T-3
```

`pick` leaves a card out while anything it depends on is open, so T-3 is offered only once T-2 is done.
`pick --routine` would skip T-2 altogether, because it is marked as needing a design choice.

### Several agents at once

Use `pick --claim` for automatic assignment. The command records the claim and
marks the card `active` in that checkout. Linked worktrees see it immediately, even with different
settings for `AGENDA_HOME`. Independent clones do not share claims or counters.

For example, two linked worktrees that both see T-10 as the last card can
create T-11 and T-12 concurrently. A preview with `new --dry-run` reserves
nothing. [Upgrade existing backlogs](#upgrade-an-existing-git-backlog) before
resuming concurrent writes.

```bash
agenda pick --claim --who "agent a"     # takes the most urgent free card; of two agents picking at once, one gets it
agenda pick                             # the next agent is offered a different card, and told what was left out
agenda done T-3 --met all               # closes the card and ends the claim
```

A coordinator that starts agents itself hands each one a card, a write set and the rules with `brief`:

```bash
agenda brief T-5 --writes src/refunds.py tests/test_refunds.py --as api --who "agent b" > api-prompt.md
agenda brief T-5 --writes "tests/test_*.py" --as tests --who "agent c" > tests-prompt.md
```

The prompt goes to stdout and warnings go to stderr. The second command warns, because its glob overlaps a file
already in agent b's write set. When an agent finishes, end its claim so it stops warning:

```bash
agenda brief T-5 --finish api
```

If a worker has a dedicated branch, include its local name and the local base
when handing out the brief. Run this from the coordinator's checkout.

```sh
agenda brief T-5 --writes src/refunds.py --branch work/refunds --base main
agenda show T-5
agenda query 'ready:yes conflicts:0 unscoped:0'
```

If the worker also edits a shared test fixture, later briefs and conflict queries
take it into account. The brief still authorizes only `src/refunds.py`. Agenda
checks local Git data on demand and warns when it cannot verify the checkout.
Use a dedicated worktree since every visible change there counts.

A claim expires after 24 hours without a refresh. The `active` status in the card
remains until changed. After confirming work has stopped, use `agenda edit T-5 --status open`
to return the card to the queue.

### Decisions that stay decided

If the repository keeps decision records as Markdown files, a card can name the ones it rests on. Whoever opens
the card then sees what was settled and what was left open. Point the backlog at the records in `todo/todo.toml`:

```toml
[decisions]
path = "../docs/decisions"       # relative to the backlog folder
```

A record is a file such as `docs/decisions/0007-orders-are-immutable.md`, with a `Not settled` section saying
what it left open.

```console
$ agenda edit T-5 --add decisions=0007
$ agenda show T-5
...
decision records:
  0007  Orders are immutable
        docs/decisions/0007-orders-are-immutable.md
        not settled:
          - Whether refunds are orders of their own.
          - How long cancelled orders are kept. Settled by record 0009.

$ agenda decisions --open            # what is still to be decided, across every record
$ agenda list --decision 0007        # the open cards that rest on a record
```

`check` fails when an open card's text mentions a record that its `decisions` field does not name.

### Splitting a project in two

`move` carries cards to another backlog. A card keeps its id where that id is free, links between moved cards
follow them, and a stub stays behind so old references still lead somewhere.

```bash
agenda move T-4 --to ../billing/todo --dry-run     # prints the plan and writes nothing
agenda move T-4 --to ../billing/todo
```

A link that would cross the two backlogs is cut and written as a note on the card, since links resolve within one
backlog only.

### Cards that have gone stale

A card describes the code as it was when the card was written. `stale` lists the open cards whose files have
changed since the card was last edited, so a fresh session does not trust an outdated description:

```console
$ agenda stale
T-3 orders-api ~  P2  2026-12-19        Add the orders endpoint
                  since 2026-12-19 (19b3056): 80 lines in 1 file(s); 1 commit(s)
```

Git starts the count again when you commit a card edit. Reviews and annotations
can keep a discussion active even when the instructions have stayed the same.

```sh
agenda query 'status:open edited:>30d idle:<3d sort:edited' --show edited,edit-state
agenda query 'decision-drift:yes' --show changed-decision
agenda stale --decisions
agenda stale --diff T-3
```

The first search finds open cards with an old committed edit and recent
activity. The second finds cards whose cited decisions changed, even by
one line. Use the last command to see exactly what changed for a card.
Both checks are advisory. Agenda leaves the cards untouched.

## 5. Configuration

`todo/todo.toml` holds the backlog's name, its priorities and its kinds (the id prefixes), plus optional
tables for the agent brief, decision records and publication checks. `agenda init` writes the file.

This project's [backlog](todo/) enables **publication checks**. Agenda checks cards, annotations and
review events for email addresses, absolute paths and any terms you keep in a private list.
Run `agenda check` after editing by hand. To check the Git index before committing, see
[publication rules and the optional hook](docs/TASKS.md#publication-checks).

| Environment variable | What it sets |
|---|---|
| `AGENDA_BACKLOG` | The backlog folder, instead of walking up to `todo/todo.toml`. `--dir PATH` on any command wins. |
| `AGENDA_FORMAT`, `AGENDA_COLOR` | The default `--format` and `--color`. |
| `AGENDA_WHO` | The default name on a claim or mail message (`--who`). |
| `AGENDA_HOME` | State folder outside Git and default source of legacy counters and claims during upgrade. Defaults to `%LOCALAPPDATA%\agenda`, or `~/.local/share/agenda`. |
| `NO_COLOR` | Turns colour off when set. |

## 6. Documentation

[docs/TASKS.md](docs/TASKS.md) is the manual: the card format, annotations, every command and option, claims,
how ids are given, moving cards, briefs, decision records, importing a Markdown backlog, and embedding agenda in
another program through a `Host`. The [design decisions](docs/proposals.md) explain why
shared state, human checks and tracked reviews work this way.

## 7. Working on agenda

If other sessions are using an editable install, follow the [isolated development guide](docs/DEVELOPMENT.md).

```bash
python -m pip install -e .[dev]
python -m pytest          # must pass
python -m ruff check .    # must say "All checks passed!"
```

The command line and card transitions live in `agenda/cli.py`. `agenda/state.py`
provides file locks and safe writes. `agenda/mail.py` handles local correspondence
and `agenda/reviews.py` reads, validates and compares review records.

`tests/test_golden.py` and `tests/test_mail.py` compare plain output with the files in `tests/golden/`. After a deliberate
change to the output, look at the difference, regenerate with
`AGENDA_UPDATE_GOLDEN=1 python -m pytest tests/test_golden.py tests/test_mail.py`, and say why in the commit.

## 8. License

BSD 3-Clause. See [LICENSE](LICENSE).
