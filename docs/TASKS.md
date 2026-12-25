# tasks: the backlog and agenda

Agenda keeps task cards, annotations and review evidence in a repository.
Use the [command reference](#5-commands) for syntax and the
[design decisions](proposals.md) for the reasons behind the workflows.

| If you need to… | Read |
|---|---|
| Set up a backlog | [Layout](#2-the-backlog), [cards](#3-a-card), [annotations](#4-annotations) |
| Coordinate work | [Claims](#54-who-is-working-on-what-claims), [human checks](#human-checks), [mail](#58-correspondence-between-worktrees) |
| Upgrade or repair counters | [Migration](#upgrade-a-git-backlog), [recovery](#recovery) |
| Verify what was reviewed | [Review history](#59-review-history), [revision comparisons](#comparing-revisions) |
| Bring existing work into Agenda | [Import](#6-importing-a-markdown-backlog), [finding a backlog](#7-finding-the-backlog), [embedding](#8-inside-another-program) |

## 1. Starting work and handing it off

### Choosing a starting command

If you have an assignment, read it with `agenda show ID`. Otherwise choose
one of these commands. All four are read-only as shown.

| Who is asking? | Example | What Agenda reads and returns with `--format json` |
|---|---|---|
| A returning contributor wants to resume a session. | `agenda next` | An object with the latest pinned `handoff`, cards marked `next`, relevant `annotations` and a fallback `suggested` card or null. |
| A worker wants an available task. | `agenda pick` | An array with the highest-priority eligible card in this backlog, or an empty array. Agenda checks dependencies and claims and breaks priority ties by age. |
| A coordinator wants to know who can act. | `agenda office next studio` | An object with ranked `actions` from mail and connected backlogs, a `total`, `blocked` cards and `issues`. Use `--all` to see every action and blocked card. |
| A dashboard needs outstanding work counts. | `agenda office overview studio` | An array with office totals followed by project and inbox rows. Agenda counts open requests, clarifications and known human checks and reports local backup status. |

**In one backlog**, run `next` or `pick` from the checkout or pass `--dir`.
Both work without an office. Suppose the handoff marks T-1 and someone then
files a more urgent T-2. The returning contributor sees T-1 in `next`, even
if work has started. A free worker sees T-2 in `pick`. With no marked cards
to show, `next` suggests the same card as plain `pick` if one is available.
Use `pick --claim` for automatic assignment. Agenda rechecks claims before
it takes a card, so the selection can change. Add `--office studio` to `pick`
to check private dependencies while choosing from this backlog.

**Across projects**, supply the name of an initialized office from any
directory. Suppose the compiler project asks the library project to check
an input and the library asks “Which file?” The [next turn](#whose-turn-is-it)
belongs to the compiler. The [overview](#outstanding-work-across-projects)
counts one request, with one clarification for the compiler and one incoming
request for the library because the library still owes the final answer.
For unseen notices tied to a subscriber, use `office pending`.

Scripts can keep using each command with `--format json`. Each answers a
different question and retains its own result format.

### Working on a card

Before closing a card, check `agenda review ID` for unresolved findings. If a
person still needs to try the change, use `agenda wait-for-check ID --steps TEXT`.
The implementation queue skips that card while the human queue lists it.

**While working:** `agenda done ID --met all --note "how it was verified"` closes a card, with a verdict on each of
its acceptance criteria (3); new work the user asks for goes on a
card (`agenda new`), never only in the conversation. Many cards at once (a build plan, cards depending on each other):
write them in one TOML file with a local key each and `agenda new --from-file FILE` (5.1), never a throwaway script.

**Handing off** (only when the user asks for it; an agent never prompts for a handoff, offers one or treats the
end of a task as a reason to raise it): write the handoff the next agent will read first.

```bash
agenda handoff --template > handoff.md       # the sections to fill (in a scratch folder)
agenda handoff --note - --next H-14 H-20 --author "<model>" < handoff.md
```

The handoff is an annotation (`notes/N-<n>.md`, `handoff = true`) pinned so `agenda next` prints it first; the previous
handoff is unpinned and kept as history. Its sections:

| Section | What goes in it |
|---|---|
| `## Done this session` | what changed and why, with the commits' subjects (or: uncommitted, and why) |
| `## State` | verified: the commands run and their results, what the user checked in their words; not verified: what was not tested, known risks |
| `## Next` | where to start (the cards marked next) and why that order; what the user asked for that is not done |
| `## Watch out` | traps met, the user's rulings and where they are recorded, open questions for the user |

`agenda handoff` refuses a text without Done, State and Next (`--force` writes it anyway). `--next ID...` sets the
do-this-next markers to exactly those cards. `agenda handoff --last` prints the newest handoff alone. Commit the
backlog with the work. For what spans cards but is not news (how they interact, a better order), add an annotation
(4). Say the same in the repository's own instructions for agents (its `CLAUDE.md` or the like).

## 2. The backlog

A folder (`todo/` at the repository's top; 7):

```
todo/
  todo.toml        name, default_priority, [priorities], [kinds]
  T-1.md ...       one card per file, named by its id
  notes/N-1.md     annotations
  reviews/T-1/     one Markdown file per review event
```

Commit this folder with the project. In Git, counters, claims and mail live
under the common Git directory's `agenda/` folder. They stay local. See
[shared state](#56-ids-one-number-once-in-a-repository) before upgrading.


```toml
name = "My Project"
default_priority = 3

[priorities]               # 1 is the most urgent; `agenda pick` takes the lowest number first
1 = "now"
2 = "soon"
3 = "normal"
4 = "later"
5 = "someday"

[kinds]                    # the id prefixes; agent = false: `agenda pick` never offers them
T = { name = "engineering" }
U = { name = "needs the user", agent = false }

[brief]                    # optional: `agenda brief` (5.3)
file = "docs/AGENT_BRIEF.md"   # the agent brief, relative to the folder above the backlog (default tools/AGENT_BRIEF.md)

[decisions]                # optional: where the decision records cards name are (3.1)
path = "../docs/decisions"     # relative to the backlog folder
unsettled = "Not settled"      # the heading of a record's section saying what it left open (this is the default)
settled = "Settled by"         # the words that begin the last sentence of a line since settled (this is the default)
```

`agenda init --kind T="engineering" --user-kind U` writes it. Kinds belong to the backlog, not the tool: a repository uses
its own scheme. Files are plain text, so they read in an editor and diff in git; nothing else holds state.

### Publication checks

To opt in, add a table to the backlog's `todo.toml`. Leave it out to keep the default behaviour.

```toml
[publication]
scope = "agenda"
```

Pick a public scope of 1 to 64 lowercase letters, digits, hyphens or underscores, starting with a
letter or digit. Backlogs with the same scope use the same local terms, including across worktrees
and clones on this machine. Give unrelated backlogs distinct scopes.

The shared rules flag email addresses with a dotted domain and absolute paths such as Unix paths,
drive paths and network shares. Relative filenames and ordinary web URLs are fine. For private names,
create `~/.config/agenda/publication/agenda.toml` and replace the final `agenda` with the scope.
If `AGENDA_HOME` is set, use `AGENDA_HOME/publication/agenda.toml` instead. The default uses
your home directory so a sandbox that redirects local application data still sees your rules.
Keep it outside the checkout. The file has one key, `terms`, an array of nonempty strings.
Start with `terms = []` and add quoted names locally. Each term matches a literal substring on one
line, ignoring case. A missing file leaves just the shared rules active. A malformed file stops the
check. Each contributor needs their own list.

Agenda checks the complete proposed Markdown, including front matter, notes, verdicts, annotations
and review events. Creation previews use the same checks. A rejected batch writes no records and
reserves no numbers. With the policy enabled, `edit --editor` opens a temporary draft and discards it
on rejection. For direct edits, run `agenda check`. Fix reported publication problems first and run
it again for structural validation. A diagnostic like `T-3.md:18: local term` points to the line
without printing its contents.

#### Before committing

Run `agenda check --staged --dir todo` from the repository root. It checks publication only, using
all indexed cards, annotations and review events and the indexed settings, even if the working files
differ. It fails if the staged policy is missing. For another backlog, change the directory.

The [sample pre-commit hook](../hooks/pre-commit) runs that command. To opt in locally, copy it to
the hooks directory reported by `git rev-parse --git-path hooks` as `pre-commit` and make it executable
on Unix. If you already use a hook, add the command to it and propagate failure. Ensure `agenda` is
on Git's PATH. To stop checking, remove just the hook or command you added.

These checks catch common mistakes. They cannot identify unknown project names or every spelling of
a path or address. Review the staged diff before publishing. The hook can be skipped, and the checks
do not inspect other files, Git history, commit messages, local mail or shell history.

## 3. A card

Markdown with TOML front matter between `+++` lines:

```
+++
id = "T-3"
name = "config-parser"     # optional: a short name shown beside the id (below)
title = "One line"
kind = "T"
priority = 2
status = "open"            # open | active (someone is on it, 5.4) | waiting (human check) | done | dropped | moved (a stub, 5.2)
created = "2026-10-20"
started = ""               # the date it became active
done = ""                  # the date, once done or dropped
next = true                # the do-this-next marker for an agent
size = "M"                 # S, M, L, S-M, ...: how much work
needs = "routine"          # routine | design: what it asks of whoever does it (below); unset says nothing
depends = ["T-1"]          # all prerequisites, strict unless listed in accept_waiting
relates = ["T-5"]          # related; `show` lists links both ways
found = ["T-2"]            # optional: the card whose work turned this one up (below); written only when not empty
decisions = ["0039"]       # optional: the decision records it rests on (3.1); written only when not empty
files = ["common/x.txt"]   # relevant files
+++

## Description

What, why, where to start.

## Acceptance criteria

- [x] a criterion met
- [ ] one not met
  - not met: why (`done` writes these; until then a criterion is a plain list item)

## Notes

Anything else; `done` and `edit --append-note` add here.
```

Front matter fields are exactly these (`agenda check` flags others). The body is free Markdown; the three sections are
the convention `new`, `done`, `edit --section` and `show --brief` work with.
A waiting card also requires one nonempty `## Human check` section. Use
[the human check commands](#human-checks) to change that status.

`needs` says what a card asks of whoever does it, which `size` does not: a small card can turn on a choice and
a large one can be plain work. `routine` is work that follows what is there and whose criteria can be checked.
`design` has a choice in it that is not settled. Say which when the card is written, by whoever knows it best.
`pick --routine` offers only cards marked `routine`, and leaves out those that need design and those that do
not say: it is for an agent that should not be making the choices.

`name` is a short handle for a card, since a bare id says nothing of what the card is and a title is a whole
sentence: two to four words of lower-case letters and digits joined by single hyphens (`export-csv`, `pass-2`).
It is optional; a card without one is shown as it always was. `list`, `pick`, `next` and `show` print it beside the
id (`T-3 config-parser`), widening the id column to fit, and `--format json` has it as the field `name` (`""` when
unset). It is only for reading: `depends`, `relates`, commits and every command still name a card by its id, the
file is still named by the id, and a card is not looked up by its name. Give it with `new --name` (or `name` in a
`--from-file` card), and set, change or clear it with `edit ID --set name=export-csv` (`--set name=` clears it).
`new` refuses a name of the wrong form or one an open card has; `check` reports both, whatever wrote the card. A
closed card's name may be given again.

`found` names the card whose work turned this one up: a fault seen while doing T-2, a follow-up it left. `show`
prints it as `found while working on: T-2`, and on T-2 the other way, `found during it`; `list --found T-2` lists
what T-2's work found, which is what to read when its work is reviewed. `new` fills it in when the card worked on
here is plain, and says so: the one card active in this checkout (its file says so, or a claim made here, 5.4),
else the card the branch is named for (`feature/t-12-export-csv`: T-12). `--found ID` gives it, `--found none`
leaves it out; in a `--from-file` card, `found` takes keys or ids, and `found = []` in `[defaults]` leaves every card
out of the guess. `edit`, `check` and `move` treat it as `relates`.

**Acceptance criteria and their verdicts.** The criteria are the list items at the top level of the section (`-`,
`*`, `+` or `1.`), each with the lines under it; a section with text and no list item is one criterion, and `new`'s
placeholder `(to write: ...)` is none. `show` numbers them (`1. ...`), the markdown format leaves them as written.
`done` closes a card with criteria only when each has a verdict: `--met 1 2 4` (or `--met all`), `--unmet "3: why"`,
`--unchecked "3: why"`; a refusal lists them, numbered, with the command to give. The verdicts are written into the
card as task boxes: `- [x]` for one met, `- [ ]` with a sub-item `  - not met: why` or `  - not checked: why`
under it; the text of a criterion is never changed. A box written by hand counts as a verdict, and closing a card
again replaces the old ones. The line `done` adds to Notes counts them: `Done 2026-12-17 (criteria: 3 met, 1 not
checked): ...`. `--drop` needs none; a card with no criteria closes as it always did. In JSON a card has `criteria`:
each `n`, `text`, `verdict` (`met`, `not met`, `not checked` or `null`) and `reason`.

### 3.1 Decision records

A repository may keep architecture decision records beside its backlog, one Markdown file each. A card that rests
on some names them in its `decisions` field, so whoever opens the card sees what was settled, and what was left
open, without having to remember that a record exists: a settled thing is not decided again because everyone forgot.

The feature is on when `todo.toml` has a `[decisions]` table (2); without one nothing about it shows, and a card that
names records fails `check`. Its `path` is the records' folder, relative to the backlog folder. A record is a file
there whose name is an id of digits followed by a hyphen (`0039-csv-files-use-utf-8.md`, id `0039`); other
files (a `README.md`) are not records. Its title is its first `# ` heading, less a leading `0039: `. What it left
open is the text of its section headed `Not settled` (or the heading `unsettled` names), at any level: the lines
from that heading to the next heading of the same or a higher level, trimmed. That section says one of three
things, and `show` and `decisions` tell them apart:

| The record | What is printed |
|---|---|
| has the section, with text | the text |
| has the section, empty or saying only "Nothing." or "None." | `(nothing was left open)` |
| has no such section | `(not written: the record has no "Not settled" section)`: nobody wrote it down |

When a decision settles an open item, keep the item in the record and end it with a sentence
beginning with `Settled by` (or the words configured in `settled`). For example, "Compressed exports
have their own card. Settled by record 0036." An item is a list entry with its continuation lines
or a standalone paragraph. `show` prints the entire item so readers can see how it was resolved.
`decisions --open` leaves resolved items out (5.5).

The position matters. "File limits. Rows per file: settled by card T-9." stays open because the
phrase is inside a sentence. "Column order. Settled by record 0040. But not for custom columns."
also stays open because another sentence follows.

Give the field with `new --decisions 0039,0043` (or `0039 0043`, or `decisions` in a `--from-file` card), and change
it as `relates` is changed: `edit ID --add decisions=0039`, `--remove decisions=0039`, `--set 'decisions=["0039"]'`
(`--set decisions=` clears it). Each refuses an id that is not a record, and a backlog with no `[decisions]` table.
The field is written only when it is not empty, so cards from before it are unchanged on disk; `--format json` has
it as `decisions` (`[]` when unset).

A record named only in a card's text is out of sight of `show` and `decisions`, so `check` fails on an open card
whose title or text (Notes included: they say what it rests on) names a record id its `decisions` field does not,
and gives the `edit ... --add decisions=...` that puts it right. A number inside a date is not read as a record,
nor is the line `move` writes naming the records of the backlog a card came from; a closed card is history and is
left alone.

## 4. Annotations

`notes/N-<n>.md`: front matter `id`, `title`, `created`, `author`, `cards` (the ids it is about, possibly none),
`pinned`, `handoff` (written by `agenda handoff`, 1), then free text. An annotation is a note left for whoever comes next over a set of cards: how they interact,
which to start with, what to watch for, what a session found. `show ID` prints every annotation naming the card;
`next` prints those naming the marked cards and every pinned one. Pin the current status or focus; unpin it when it
is replaced (`agenda edit N-4 --no-pin`). Annotations are never deleted: they are the history.

## 5. Commands

`agenda <command> -h` has every option.

| Command | What |
|---|---|
| `pick [--kind K...] [-n N] [--brief] [--blocked] [--any-kind] [--active] [--routine] [--claim [--who NAME]]` | The most urgent eligible card (priority 1 first), excluding waiting cards, oldest first among equals, leaving out cards blocked by an open dependency and kinds with `agent = false`; printed in full with what follows it. `-n` lists the top N instead. Cards someone is working on are left out too, and named in a last line (`--active` includes them). `--claim [--who NAME]` takes the card picked (5.4). |
| `next [--show] [--brief]` | Start a session: the last handoff, then the cards marked next, most urgent first (the card itself when there is one; with none marked, the card `pick` would give), then the pinned annotations and those naming the cards. With more than five marked, it says so: the mark means "start here", so keep it on a few and unmark the rest (`edit ID... --no-next`; `pick` still finds them by priority). |
| `show ID... [--brief]` | A card (or an annotation) in full, its related cards (depends, found and relates in both directions), the decision records it names (each with its title, path and what it left open; 3.1) and the annotations naming it; a handoff naming it is one line, its id, date and title, since it names every card of its session and would repeat under each (`show N-<n>` prints it). `--brief` includes the first paragraph, criteria and pending human check. Reviewed cards include a review summary (5.9). |
| `list [--all \| --status S] [--kind K...] [--max-priority N] [--next] [--file GLOB...] [--relates ID] [--found ID] [--decision ID] [--grep REGEX] [--sort priority\|date\|id]` | One line per card: id (and name, 3), marks (`*` next, `~` active, `w` waiting for a human check, `b` blocked, `x` done, `-` dropped, `>` moved), priority, created, size, title. Default: the cards not closed (open, active and waiting) by priority, then oldest. |
| `query EXPR [--office NAME] [--limit N] [--groups] [--show FIELDS]` | [Search records and visible correspondence](#search-fields-and-saved-queries). Use `--fields` or `--saved` for discovery. |
| `batch EXPR [--office NAME] [--limit N] [--strategy priority\|throughput] [--include ID]... [--exclude ID]...` | [Propose file-compatible cards](#search-fields-and-saved-queries) without changing cards or claims. |
| `new KIND TITLE [--name NAME] [--priority N] [--size S] [--needs routine\|design] [--description TEXT] [--accept TEXT]... [--depends ID...] [--accept-waiting ID...] [--relates ID...] [--found ID...\|none] [--decisions ID,...] [--files PATH...] [--note TEXT] [--next] [--date D] [--dry-run]` | A card with the next free id of the kind in the repository (5.6), and the card whose work found it (3). |
| `new --from-file FILE [--dry-run]` | Many cards from a TOML file, linked by keys local to the file (5.1); `-` reads stdin. Checks the whole file first and writes nothing on any problem; prints each key with its new id. |
| `wait-for-check ID --steps TEXT` | Record the steps and expected result, clear the next marker and release all claims (5.4). |
| `reopen ID --note TEXT` | Record a failed check and return a waiting card to open, unclaimed (5.4). |
| `review ID [EVENT]` | Read a timeline or add evidence (5.9). |
| `done ID [--met N...\|all] [--unmet "N: WHY"]... [--unchecked "N: WHY"]... [--note TEXT] [--drop] [--date D]` | A verdict on each acceptance criterion, written into the card (3; refused while one has none, unless dropped); status done (or dropped), the date, the marker cleared, a line in Notes; says which cards that unblocked, and, when it closed the last card marked next, says which card `next` starts from now. Ends every claim on the card (5.4). A waiting card requires `--note` even with `--drop`. |
| `edit ID... [--title T] [--priority N] [--status S] [--next \| --no-next] [--pin \| --no-pin] [--set KEY=VALUE]... [--add KEY=VALUE]... [--remove KEY=VALUE]... [--section NAME TEXT] [--append-note TEXT] [--editor]` | Change a card or an annotation. Several IDs get the same change (`edit H-3 H-7 --no-next`), checked for every ID before anything is written; each card changed prints one line. `--set` takes a TOML literal (else text); `--add`/`--remove` edit list fields; `--note` is another name for `--append-note`; TEXT may be `-` or a file (below; stdin is read once, for every ID); `--title` and `--editor` take one ID. `--status active` takes a card and `--status open` gives it back (5.4). |
| `annotate [ID...] --title T [--note TEXT] [--author WHO] [--pin] [--date D]` | Write an annotation over these cards (4). |
| `handoff --note TEXT [ID...] [--next ID...] [--author WHO] [--title T] [--date D] [--force]` / `handoff --template` / `handoff --last` | End a session: a pinned handoff the next `agenda next` prints first (1); unpins the previous one; `--next` sets the markers. |
| `move ID... --to KEY\|PATH [--dry-run] [--renumber] [--date D]` | Carry cards to another backlog: their ids kept where free (else new ones), links and annotations carried, a stub left behind (5.2). |
| `brief ID [--writes PATH...] [--branch NAME --base NAME \| --no-branch] [--read REF...] [--as NAME] [--who NAME] [--no-record]` / `brief ID --finish [NAME...]` | The card as the prompt for an agent you start: its write set, what to read, the card, the agent brief (5.3). With `--writes` it records a claim and the card becomes active; it warns when write sets overlap, and `--finish` ends claims (5.4). |
| `notes [ID] [--full]` | The annotations, pinned first, or those naming a card. |
| `decisions [--open]` | Every decision record: id, how many open cards name it, title, path, what it left open; `--open` only what is still open, less the lines since settled (5.5). |
| `skill path` | Print the directory of the [bundled agent skill](../agenda/skills/agenda/SKILL.md) for this CLI installation. The command needs no backlog and changes no settings. |
| `skill status` / `skill install` / `skill update` | [Inspect or refresh a skill copy](#installing-the-agent-skill). Choose `--agent codex`, `--agent claude` or `--dest DIR`. Preview writes with `--dry-run`. |
| `office` | Connect projects to an optional local Post Office (5.10). |
| `office next NAME [--project ALIAS] [--all]` | [Find the next turn across projects](#whose-turn-is-it). |
| `office overview NAME` | [Count outstanding work across projects](#outstanding-work-across-projects). |
| `mail` | Send and answer requests in a local mailbox shared across worktrees (5.8). |
| `stale --decisions [--all]`, `stale --diff ID` | Check cited records or inspect one card's decision diff (5.7). |
| `stale [--all] [--min-lines N]` | Open cards whose files changed since the card was last edited (5.7). |
| `state [--dry-run] [--from-home DIR]... [--floor ID]... [--repair]` | Preview or write counters and live claims for a Git backlog (5.6). |
| `check [--branches]` | Validate human checks and review events (5.9). Add `--branches` to detect conflicting IDs across worktrees and refs (5.6). Every card and annotation must be well formed. Front matter parses, the id matches the file, kind and priority are known, dates are `YYYY-MM-DD`, closed cards have a done date, links name real cards, a name has its form and no two open cards share one (3), `decisions` names records that are there in a backlog with a `[decisions]` table whose folder exists and has no id twice, and an open card's text names no record its `decisions` does not (3.1); a record no card names is fine. Exit 1 on a problem. |
| `init [--name N] [--kind K=NAME]... [--user-kind K]...` | Make a backlog, or add kinds to one. |
| `import FILE [--date D] [--replace] [--dry-run]` | Convert a Markdown backlog (6). |

Every command takes `--dir PATH`. Exit codes: 0 done; 1 `check` found problems or a mail wait timed out; 2 a usage error, or no backlog.

For mail and reviews, `--body TEXT` takes literal text. Use `--body -` for stdin
and `--body-file PATH` to read a file. Review metadata such as `--scope` is literal.

**Writing card text.** For the following options (`new --description` and `--note`, `done --note`,
`edit --section NAME TEXT` and `--append-note`, `annotate --note`, `handoff --note`, `wait-for-check --steps` and `reopen --note`), three things work:
- the text itself;
- `-`: the text is read from stdin (`agenda edit T-3 --section Plan - < plan.md`, or a pipe). Its bytes are decoded as
  UTF-8 whatever the console's code page, byte-order marks at its start are dropped (Windows PowerShell 5.1 puts
  one before everything it pipes), CRLF becomes LF, and blank lines at either end are trimmed. Several `-` in one
  command get the same text;
- the path of an existing file: that file's text, read the same way, with one line on stderr saying so (`agenda new T
  "title" --description plan.md`). A text that is not a file's path is never mistaken for one; a text that is more
  than one line is never looked up.

Bytes that are not UTF-8 are an error (exit 2), and nothing is written. From Windows PowerShell 5.1 prefer the file's
path to a pipe: the pipe encodes with `$OutputEncoding`, and where that is ASCII (5.1's own default) every
non-ASCII character is already a `?` when it arrives.

**Reading it: `--color` and `--format`** (on `pick`, `next`, `show`, `list`, `query`, `notes`, `decisions`, `stale`, `review` and mail subcommands):
- `--color auto|always|never`. `auto`, the default, colours only when the output is a terminal and `NO_COLOR` is not
  set, so an agent's captured output and a pipe get plain text. Ids bold; priority 1 red, 2 yellow, 4 and 5 dim; the
  next mark `*` cyan, blocked `b` magenta, done and dropped cards dim, done green; sizes and labels dim. In titles and
  text: `inline code` orange, fenced code blocks white (nothing inside them picked out), dates (`YYYY-MM-DD`)
  underlined, `**bold**` bold, and ids of this backlog's cards and annotations cyan (only real ids: `UTF-8` is not
  one). A heading is drawn as `## ═══ Acceptance criteria ════...` across the text width (the terminal's, at
  most 118 columns; `###` and deeper with `─`), its title bold cyan, so each section's start stands out; the `----`
  and `====` separators become solid lines of that width. With colour off the output is byte for byte what it always
  was: `tests/test_golden.py` and `tests/test_mail.py` hold the views to the files in `tests/golden/` (after a
  deliberate change, look at the difference, then `AGENDA_UPDATE_GOLDEN=1 python -m pytest tests/test_golden.py`).
- `--format table|wide|markdown|json`. `table` is the default above. `wide` never clips a title. `markdown` prints
  lists as a table and cards and annotations as sections (their own headings nested under them), to paste into a
  document or an issue. `json` is for scripts: a card's front-matter fields as in its file (defaults filled), its
  `body`, `path`, `blocked_by`, `claims` (the live ones, 5.4) and `criteria` (3), and in `show`, `pick` and `next` its `records` (each
  `id`, `found`, `title`, `path`, `unsettled` (`null` when the record has no such section, `""` when it is empty) and `open` (that text less the lines since settled); 3.1); an annotation's fields, `body` and `path`; `next` gives `{"handoff", "next", "suggested", "annotations"}`, `pick` a list of the cards it would pick (`-n`). Neither markdown nor json is ever coloured.
- Waiting cards add `human_check`. Strict dependents add `waiting_on`. For a card with
  recorded events, `show --format json` adds `review` with the round count, latest
  head, finding states and unresolved IDs. `review ID --format json` includes the
  underlying `events` and per-round `coverage` as well.
- Machine defaults without typing them (environment variables): `AGENDA_COLOR` and `AGENDA_FORMAT` (an option given wins).

### Installing the agent skill

`agenda skill path` prints the original directory in this installation.
Use `agenda skill status`, `install` or `update` with exactly one destination.
These commands work outside a backlog. They never change an agent's settings.

| Option | Directory containing `SKILL.md` |
|---|---|
| `--agent codex` | `~/.agents/skills/agenda` in the [Codex user skills directory](https://learn.chatgpt.com/docs/build-skills) |
| `--agent claude` | `~/.claude/skills/agenda` in the [Claude Code personal skills directory](https://code.claude.com/docs/en/skills) |
| `--dest DIR` | Exactly `DIR`. Use this for a custom location or a project copy. |

```bash
agenda skill install --dest ./tools/skills/agenda --dry-run
agenda skill install --dest ./tools/skills/agenda
agenda skill status --dest ./tools/skills/agenda --format json
agenda skill update --dest ./tools/skills/agenda --dry-run
```

`status` and both `--dry-run` previews write nothing. The report shows
the destination, the bundled revision and the last recorded installation.
The revision identifies the contents, so a change to a guide is visible even
when the Agenda version stays the same. A real install or update reports
what it wrote and the resulting status.

| Status | What to do |
|---|---|
| `missing` | Use `install` to create the copy or resume a partial first install. |
| `current` | The guides match the bundle. For a matching manual copy, run `install` once to record its revision. |
| `outdated` | Run `update` to match this CLI's bundle. Check which CLI you are using first if you have several versions. |
| `edited` | Compare the listed files with the originals under `agenda skill path`. Keep local changes in a separate copy or reconcile them before retrying. |

`install` also refreshes existing copies. `update` refuses a missing copy.
Agenda checks the entire copy first. A deleted managed file, a local edit or
a conflicting file in an unrecorded copy blocks all changes. Unrelated files
stay in place. Choose a regular directory and regular files for the copy.
Agenda refuses links at the target, its references directory or managed files.

Agenda keeps file hashes in `.agenda-skill.json` and uses a persistent
`.agenda-skill.json.lock` file to serialize writers. It replaces each changed
file individually, publishing the entry after the guides and the receipt last.
If interrupted, repeat the command with the same CLI. Agenda accepts files
matching either the previous receipt or this bundle and leaves other edits
alone. A reader during an update can see a mix of revisions until it finishes.

Use `--format json` for scripts. The report lists proposed files in `changes`,
written files in `applied` and conflicts in `edited`. `status` exits 0 for all
four states. A blocked install, update or preview exits 1 and explains why in
`blocked`. Invalid arguments, an unreadable receipt and I/O errors exit 2.

### From list to query

Use `list` for a quick view of one backlog. Use `query` to combine conditions,
save a search or include other projects. For example, these select the same
cards in a single backlog.

```sh
agenda list --status open --kind T --max-priority 2 --next
agenda query 'status:open kind:T priority:<=2 next:yes'
```

**Match the scope first.** By default `list` includes unfinished work.
A query can also return closed cards and other kinds of records. Start
with one of these expressions and add the filters below.

| List scope | Query expression |
| --- | --- |
| `list` | `(status:open OR status:active OR status:waiting)` |
| `list --status open` | `status:open` |
| `list --all` or `list --status any` | `type:card` |

| List filter | Query term | Meaning |
| --- | --- | --- |
| `--kind T D` | `(kind:T OR kind:D)` | Either kind. Use the configured spelling in `list`. Search ignores case. |
| `--max-priority 2` | `priority:<=2` | Priority 2 or more urgent. Use a positive limit. For compatibility, zero disables the list limit. |
| `--next` | `next:yes` | The stored marker, even if the card is blocked. |
| `--decision 0001` | `decision:0001` | Cards that cite this decision. Keep the leading zeros. |
| `--found T-1` | `found:T-1` | Cards discovered while working on T-1. |
| `--relates T-1` | `linked:T-1` | Direct neighbours in either direction through dependencies, discoveries or related cards. |

The last three list filters check that the target exists locally. A query
can search for an ID without resolving it first. With `--office`, `list`
shows one project and `query` searches connected projects. Add `project:press`
to restrict results and qualify references such as `linked:press:T-1` to
specify the target project.

**Files and text need a choice.** `list --file layout` matches a substring.
List also accepts system globs, so `--file 'src/*.py'` includes
`src/layout/print.py`. In a query, use `file:src/*.py` for one level,
`file:src/**/*.py` for all levels or `path:src/layout` for a subtree.
Search checks relative declarations, ignores case and treats both slash
styles alike. `list --grep` uses a case-insensitive Python regular expression
on titles and card bodies. Search terms such as `title:proof` match literal text.

Keep using `list` when scripts expect its order or JSON array. It sorts by
priority, then oldest first, then ID. Queries rank matches unless you specify
a sort and return an object with a `results` array.

### Search fields and saved queries

Run `agenda query` with a quoted expression, saved name or several named queries. Use `--dir` to
choose a backlog and `--office NAME` to include connected projects. Mail
visibility and saved names follow the launching participant. A search never
sends mail, marks a message seen, takes a claim or saves a definition.

```sh
agenda query 'ready:yes sort:-unblocks,priority' --limit 5
agenda query '@morning' --office studio --format json
agenda query '(@checks OR @findings) age:>1w sort:created'
agenda query '@unblock needs:routine sort:priority' --show size,needs,blocker
agenda batch '@unblock needs:routine sort:-unblocks,priority' --limit 4
agenda query '-has:size' --limit 5
agenda query --format wide -- '-status:done'
agenda query --saved --office studio
agenda query --fields --format json
```

Negative fields work first. `agenda query '-has:size'`, `agenda query -- '-has:size'`
and `agenda query 'query: -has:size'` are equivalent. Put options before `--`
when searching for plain text that starts with a minus.

**Combining saved searches.** Both commands expand whole, unquoted `@names`
in the current scope. Each name acts as a group. In the example above the
age filter applies to both checks and findings, and each match appears once.
A name on its own keeps its sort. In a larger query, use one outer `sort:`
to set the order. A saved search that contains only a sort or a direct link
can only run on its own. Missing names, cycles and excessive expansion
produce an error. Use at most 12 nested names, 256 tokens and 32,000
characters after expansion.

**Upgrading scripts.** Earlier saved searches keep their literal words.
In a command, `Check @checks` now combines text with a saved search.
Use `literal: Check @checks` for that exact phrase or `type:card "@checks"`
for a literal word in a structured query. Addresses and field values like
`title:@checks` stay text. Older clients can list saved combinations but
may report an unknown `compose` field when running one. The reader's
temporary selection is unavailable in the CLI. With no tab arrivals,
all results tie on `sort:unseen`.

Use `--fields` anywhere to list
field descriptions, formats, applicable result types and sorting support.
Its JSON maps field names to metadata including allowed choices.
`--saved` maps names without the leading `@` to their expressions in JSON.

**Ask several questions.** Repeat `--ask NAME QUERY` to share one search
index across the answers. For example, this command shows work that is
ready, requests that need a reply and review findings.

```sh
agenda query --office studio --ask ready '@unblock' --ask inbox '@reply' --ask review '@findings' --limit 5
```

The names label the answers for this invocation only. Use an ASCII letter
first, then letters, digits, dashes or underscores, up to 48 characters
total. Names must be unique even when case differs. Quote each expression
as a single argument. Use `literal:` for text that resembles an option.
Choose either `--ask` or a single positional expression. Use `--fields`,
`--saved` and `--groups` separately.

All answers use the same participant, loaded records, saved definitions
and reference time for age filters. Each query keeps its own sorting,
match count and coverage. Agenda applies `--limit` to each answer and
`--show` to every returned row. The next invocation reads fresh data.

Table, wide and Markdown output label the sections in request order.
Diagnostics on standard error include the corresponding name. With
`--format json`, the result is an object keyed by the exact names you
supplied, even for a single `--ask`. Each value has the usual single-query
shape. For example, `inbox.total` gives the count before limiting and
`inbox.unavailable` lists missing sources. If any query fails, Agenda
exits with code 2 and prints no partial report.

**Choose columns.** `--show` replaces the sort caption with the fields listed
in order, leaving the ordering and limit alone. See the show column in
`--fields` (JSON `selectable` and `multiple`). Full text and comparison
operators are excluded. JSON adds a `fields` object per result only on request,
separate from `sort_values`. Flags are booleans, dates are ISO timestamps
and durations are seconds. Lists stay arrays, even when empty, with linked
cards qualified by project. Missing scalars, unavailable and inapplicable
fields are null. As with search, file columns show relative paths only.

**Results.** The default table clips long titles. Use `--format wide` for
full titles or `--format markdown` for a table to paste. With `--format json`,
`total` counts matches before a positive `--limit` and `results` contains the
ordered rows. Each row gives `type`, `id`, the qualified `label`,
`title`, matching `field` and `snippet`, optional `section`, and `sort_label`
for display. `sort_values` maps explicit sort fields to their values, for
example `{"unblocks": 4, "priority": 2}`. Missing values are null, durations
are seconds and timestamps use ISO 8601. A review or mail label identifies the associated card.
`source_id` locates the matching record. For a thread, `id` is its first
visible request and `source_id` is the matching visible letter. For an
annotation, these are the annotation and its source card respectively.

An empty search result succeeds. Invalid queries and inaccessible scopes
exit with code 2. A partially readable scope lists missing sources under
`unavailable` in JSON or on standard error in text modes. This includes
standalone mail when no mailbox has been initialized. Decision headings
and callouts use the optional Markdown parser. Install it in the same
environment as Agenda with `python -m pip install "markdown-it-py>=4.4,<5"`.
Without it, Agenda reports unavailable headings and rejects callout queries
so a missing parser cannot silently hide a warning.

#### Project searches and collections

Share recurring questions in `todo/todo.toml`. Everyone with access to
the repository can read the names, queries and IDs. Keep private details
in local searches. The following example assumes two cards and a decision
record called `0001` exist.

```toml
[collections.proofs]
type = "card"
ids = ["T-1", "T-2"]

[collections.rules]
type = "decision"
ids = ["0001"]

[searches]
proofing = "depends:$proofs OR mentions:$proofs"
audit = "(@project.proofing OR decision:$rules) status:open sort:priority"
```

```sh
agenda check
agenda query --collections
agenda query --saved
agenda query '@project.audit'
agenda query '@project.audit priority:1 sort:created'
agenda query '(@project.audit OR @checks) type:card'
```

Use lowercase names of up to 48 letters, digits, underscores and dashes,
starting with a letter. JSON from `--collections` maps names without the
dollar sign to `type` and `ids`. Each list needs at least one unique string
ID. Keep the leading zeros on decision numbers.

A filter matches **any** member. `id:` selects the records themselves,
`mentions:` follows references Agenda recognizes in visible text and
`links-to:` follows outgoing links. All three accept either type.
Use `word:T-1` for the written word, including text that Agenda cannot
resolve as a link. Card lists also work with `depends`, `accept-waiting`,
`at-risk`, `blocker`, `relates`, `linked`, `found`, `linking-card`,
`cited-by`, `card`, `origin` and `associated`. Decision lists work with
`decision`, `changed-decision` and `linking-decision`.

The invoking backlog supplies all shared names. With `--office`, the
search still spans visible projects. A bare ID in a collection always
names a target in the invoking backlog. Use `press:T-1` or `press:0001`
to identify another project's target. Qualified members require an
office. An office alias in a tracked list is visible to every reader of
the repository. Use `project:press` to restrict which rows can match.

`agenda check` validates local targets and shared definitions offline.
Use `agenda check --office studio` to verify qualified targets as well.
Agenda checks every target against the visible records when you use a
collection. A missing or unavailable member stops the query, even under
negation. As with single IDs, `-depends:$proofs` requires a known,
nonempty dependency list with no member of `$proofs`. Include cards with
no dependencies using `(-has:depends OR -depends:$proofs)`.

Private searches can use shared names. Tracked searches can refer only
to other `@project.` names and project data. Agenda rejects private and
temporary names, direct links, sort-only definitions, cycles and expansion
beyond 12 nested names, 256 tokens or 32,000 characters. A name used
alone keeps its ordering. A combined search sets its own order.

Earlier private saves retain literal words. In scripts use
`literal: @project.audit` for literal text, or quote a literal field value
like `id:"$proofs"`. Upgrade clients before relying on these expressions.
Earlier clients may interpret the new syntax as text and may drop new
settings when rewriting `todo.toml`. Reading a search requires no migration.

#### Project vocabulary

A project can share lists of terms through its tracked `todo.toml`.
Everyone who reads the backlog can see the terms. Keep private information
out of these lists. Matches are advisory. Publication checks run separately.

```toml
[vocabulary.retired]
description = "Names to check before the next edition"
match = "word"
case_sensitive = false
whitespace = "flexible"
terms = [
    "red ink",
    { text = "PDF", case_sensitive = true },
    { text = "misprint", match = "prefix" },
]
```

```sh
agenda query 'kind:T status:open vocab:retired'
agenda query 'kind:T (vocab.title:retired OR vocab.criteria:retired)' --format json
agenda query 'type:decision vocab.body:retired'
agenda query 'type:annotation vocab:retired'
agenda query 'type:card -vocab:retired'
```

Use a lowercase letter followed by up to 47 lowercase letters, digits,
underscores or hyphens for the list name. Give each list at least one
single-line literal without surrounding spaces. Agenda checks settings and
duplicates when it reads the backlog, including during `agenda check`.
The example shows the defaults. An entry can override any of the three
matching settings.

- `word` checks both ends of the whole phrase using the same boundaries as
  `word:`. `prefix` checks the beginning only. `substring` allows a match
  anywhere. `exact` requires the entire passage, such as a single criterion.
- `flexible` accepts runs of spaces, tabs and soft line wraps between words.
  Blank lines, hard breaks and new list items break a phrase. Use `exact`
  for literal whitespace. Agenda searches the source, including Markdown
  markup and code.

`vocab:` checks authored titles and text. Use `vocab.title:` for card,
annotation or decision titles and request subjects. `vocab.body:` checks
record text, including the original heading of a decision. Card sections
have their own filters, `vocab.description:`, `vocab.criteria:`,
`vocab.notes:` and `vocab.check:` (human verification steps). Search
annotations and reviews separately from the card. As with other filters,
negation only applies to records of a compatible type.

JSON results with evidence include `matches` grouped by vocabulary, term
and field with a count. When several OR branches succeed, Agenda shows
evidence from the first successful branch. Each project uses its own
definition, including the originating project for correspondence.
A missing list is unknown even under negation. Agenda reports incomplete
coverage in `unavailable` and refuses to plan a batch from incomplete
vocabulary results. If no project supplies the list, the query fails.

Use `word:ink` to match a whole word in an ID, title or body. For example,
`type:card (word:"red ink" OR word:foil) -word:sample` finds cards about
either finish and excludes samples marked with the word “sample”.
Agenda ignores case and preserves the exact spacing inside a phrase.
Unicode letters, numbers, combining marks and underscores belong to a word.
A hyphen between two such characters joins them. Other punctuation separates
words, so `word:T-12` matches `press:T-12` and skips `T-123` and `T-12-a`.
Ordinary searches still match substrings. Use `literal:word:ink` to find
the query itself.

Use `callout:note`, `callout:tip`, `callout:important`, `callout:warning` or
`callout:caution` for a Markdown quote that opens with a marker like this one.

> [!CAUTION]
> Check the trim before folding.

Try `agenda query '(callout:warning OR callout:caution) sort:-activity' --show callout`.
Agenda lists each matching record once and shows its callouts in source
order. A thread result points to the matching visible letter. `has:callout`
finds any kind. Agenda treats fenced examples, escaped markers and ordinary
quotes as text. A passage too large for Markdown layout is also plain text.

| Find | Query |
| --- | --- |
| Checks, decisions and requests our project owes, oldest first | `desk:yes OR (type:request waiting:us) sort:created` |
| Unanswered questions about proofs sent to an inbox | `type:request to:press:main answered:no proof sort:created` |
| Letters from layout mentioning a phrase | `type:message from:layout:main "the fold" sort:-created` |
| Work ready to pick, ordered by how much it would free | `ready:yes unblocks:>0 sort:-unblocks,priority` |
| High or critical findings that still need attention | `unresolved:yes (severity:high OR severity:critical)` |
| Cards without a size in the first two priority levels | `priority:1..2 -has:size sort:priority,-activity` |
| Open questions about paper in decision records | `unsettled:paper` |
| Requests awaiting our answer with no activity for a week | `type:request waiting:us idle:>=1w` |

**Terms.** Plain words and spaces search for one phrase. Whole IDs
and portable links still work. A field or the prefix `query:` switches
to structured search. Use `literal:` to search for text such as
`type:card`. Adjacent terms must all match. Use `OR` between alternatives,
parentheses to group them, quotes around phrases and a leading minus
to exclude a term. For example, `query: "red ink" -draft` excludes drafts.
An error stops the search until you correct it.

A single qualified ID such as `press:T-7` or `press:0001` recognizes the
selected office's project aliases or the standalone backlog's display name.
A known project wins a tie with a field. Use `query: blocker:T-7` to force
a field, or `literal: press:T-7` to find mentions outside that scope.
In a larger expression use `id:press:T-7 status:open`.

**Values.** Text fields match part of the text. Other fields match a
whole value, ignoring case. File filters also support patterns and path prefixes.
A revision accepts a commit prefix. Use
`yes` or `no` for flags. For dates, counts and durations use `<`, `<=`,
`>`, `>=`, equality or an inclusive range such as
`created:2026-05-01..2026-05-31`. Dates use UTC. Durations take a whole
number of seconds, minutes, hours, days or weeks (`30s`, `15m`, `6h`, `3d`,
`2w`). Ages are calculated when you run or refresh the search.

**Files and directories.** Search repository-relative paths recorded on cards
and review events, even when the files no longer exist. The match ignores
case and accepts either slash direction. Quote spaces as in `path:"src/new page/"`.
Use a forward slash or a doubled backslash before a closing quote.

| Filter | What matches |
| --- | --- |
| `file:ink.toml` | Exactly that path at the root. |
| `path:src/layout/` | A declaration of `src/layout` itself or anything below it, excluding `src/layouts`. The last slash is optional. |
| `file:"*.toml"` | A filename ending in `.toml` at any depth. |
| `file:src/ink?.toml` | A file directly under `src` with one character between `ink` and `.toml`. |
| `file:src/**/*.toml` | A TOML file directly under `src` or in any subdirectory. |

In a glob, `*` and `?` stay within one component. A whole `**` component
matches zero or more components. A slash anchors the pattern at the root.
Brackets are literal. To match a recorded wildcard literally use `file:=src/*.py`.
Separate terms can match different files on one card. Use one glob when
the directory and filename must match the same declaration. Add `project:press`
to restrict an office search. Negative filters like `-path:src/` require
at least one declared path and exclude the record if any path matches.
Use `-has:file` for missing declarations. Sorting by `path` uses the first
declared path, just like `file`.

**Comparing work.** Try these before splitting a backlog between sessions.

| Question | Query |
| --- | --- |
| Which other cards touch the same files as T-15? | `shares-files:T-15` |
| What else is nearby, including files in the same directory? | `shares-path:press:T-15` |
| What is ready outside those files? | `ready:yes -shares-files:T-15` |
| What has no known collision with ongoing work? | `ready:yes conflicts:0 unscoped:0 sort:priority,-unblocks` |
| Which ready cards share nothing declared by other unfinished cards? | `ready:yes overlaps:0 unscoped:0` |
| Which busy cards need better file lists? | `(status:active OR claimed:yes) -has:overlaps` |

Agenda combines each card's `files` with its live claims' write sets and any
[observed branch changes](#tracking-a-branch) for these comparisons.
It ignores case, slash direction and duplicate paths.
Equal paths and containment in either direction count as collisions.
For example, `src/layout` covers `src/layout/page.py` even without a trailing
slash, but leaves `src/layouts` alone. Only `shares-path` also matches files
with the same immediate parent directory. Two files at the repository
root or in different subfolders of `src` are not neighbors on that basis.

A bare ID uses the launching project. Qualify another project's card
with its alias. Both signs exclude the reference itself and all other
projects. Closed cards can be compared explicitly. An unavailable target
or one without a usable, complete list gives an error. Offline projects
stay in `unavailable` and do not affect another project's counts.

Each count excludes the card itself and counts distinct cards in its
project **before filtering or limiting**. `overlaps` counts open, active
and waiting cards. `conflicts` counts the active or live-claimed subset.
`unscoped` counts other active or claimed cards with missing or incomplete
lists, even if no collision is visible. Use `sort:-conflicts,-overlaps`
to display both counts and bring the busiest cards to the top.

**Conflict coverage.** Queries using `conflicts`, `overlaps`,
`unscoped`, `shares-files` or `shares-path` also report ongoing work across
the whole search scope. This includes sorts and checks such as `-has:conflicts`.
Coverage uses the same snapshot as the results, before any filter or limit.
It appears even with no matches. Table and Markdown modes write the summary
to standard error, leaving standard output unchanged.

In JSON these queries add a `coverage` array, one entry per project in name
order. Read `available` first. An unreadable backlog or claim store gives
`false` and `null` counts. Missing mail alone does not hide file coverage.

| Field | Meaning |
|---|---|
| `project` | Display name or office alias |
| `ongoing` | Distinct active or live-claimed cards, including the result itself if applicable |
| `active` | Cards marked active in this checkout |
| `claimed` | Cards with at least one live claim, including claims from linked worktrees |
| `active_unclaimed` | Active cards without a live claim, for example after a claim expires |
| `scoped` | Ongoing cards with complete, usable paths |
| `unscoped` | Remaining ongoing cards, including incomplete branch observations |

For example, a card with two claims still counts once. An active card with
an expired claim still contributes its declared paths. An empty set of live
claims does not mean the project is idle. Work outside Agenda can go undetected.

An empty list, a path outside the repository, a root-only entry or a
wildcard (`*`, `?`) makes a list incomplete. Known paths still flag
collisions for other cards. The incomplete card itself cannot match a
negative comparison or any numeric `overlaps` or `conflicts` test, even
zero. Use `-has:overlaps` to find these cards. Presence on either
`shares-` field also tests for a complete list. These checks cannot
detect work outside the declarations and tracked
branches or guarantee that two changes will work together. The `file` and
`path` fields still search the card's own list.

**Shared files.** Run `agenda query 'type:card status:open' --groups`. Add `--format json` for
`groups`, `isolated`, `incomplete` and `unavailable`. Only matching cards
participate, after any query limit. Each group connects cards within
one project. If A shares a folder with B and B shares a file with C,
all three appear together. Only the listed pairs have known collisions.
The path pairs use normalized, case-folded names. An incomplete card can
still have known links, but never counts as isolated. Isolation here
says nothing about work outside the results.

**Parallel batches.** `agenda batch 'status:open' --limit 4` proposes
up to four cards without taking claims. Use `--office studio` to include
connected projects, `--format json` for a script, or an alias such as
`@morning` for the expression. Only matching cards compete for places.
Readiness, complete paths and the absence of known conflicts are required.
An ongoing card with incomplete paths rules out its whole project. Both
checks include active and claimed work **outside** the search. Unavailable
projects are reported separately. Declared paths cannot guarantee
independence, and work outside Agenda is invisible.

- By default take cards greedily in priority order (lowest number first,
  then qualified label). An explicit `sort:` replaces that ranking. Omit
  `--limit` for no cap. The cap applies to selections, not candidates.
- `--strategy throughput` prefers more cards, using that same ranking
  to break ties. It starts with the greedy batch, then explores up to
  10,000 include/exclude states. A maximum applies to known, eligible
  candidates under the limit and fixed choices. JSON `optimal` is true
  if proven and null for greedy selection or an unproven result.
- Repeat `--include T-3` to fix local choices or `--exclude press:T-7`
  to skip a card. No fixed choice can bypass eligibility. Incompatible
  requirements produce an empty batch with reasons and exit code 2.
  Each omitted candidate has an explanation in `excluded`.

**Fields by result type.** Use `type:card`, `type:decision`, `type:annotation`,
`type:review`, `type:request`, `type:message` or `type:thread`. Ask for
annotations and requests explicitly to see those separate rows. A plain
phrase still finds annotations on their cards. In structured queries a
card's body and an annotation's body are searched separately.

| Applies to | Fields |
| --- | --- |
| All, where recorded | `type`, `project`, `id`, `title`, `body`, `created`, `activity`, `age`, `idle`, `mentions`, `backlinks` |
| Cards and decisions | `live-backlinks`, `decision-backlinks`, `linking-card`, `linking-decision`, `links-to` |
| Card details | `name`, `kind`, `status`, `priority`, `size`, `needs`, `started`, `done`, `claimant`, `file`, `path`, `verdict`, `description`, `criteria`, `notes`, `check` |
| Card history | `edited`, `since-edit`, `edit-state`, `decision-drift`, `changed-decision` |
| Card links and workload | `depends`, `accept-waiting`, `at-risk`, `blocker`, `relates`, `linked`, `found`, `decision`, `mail`, `review`, `desk`, `next`, `ready`, `claimed`, `blocked`, `unblocks`, `stale` |
| File comparisons | `shares-files`, `shares-path`, `overlaps`, `conflicts`, `unscoped` |
| Decision record | `heading`, `unsettled`, `cited-by` |
| Annotation | `card`, `author`, `pinned`, `handoff` |
| Review event | `card`, `author`, `event`, `round`, `finding`, `severity`, `file`, `path`, `line`, `revision`, `result`, `unresolved`, `disposition`, `scope`, `checks`, `omitted`, `expected` |
| Request, message or thread | `card`, `author`, `from`, `to`, `inbox`, `direction`, `subject`, `origin`, `associated`, `answered`, `waiting`, `response-time` |
| Message or thread | `role` |
| Thread or request | `messages` |
| Thread | `rounds` |

**Which cards are directly connected?** Suppose T-2 lists T-1 in
`relates` and T-3 lists T-2. Then `relates:T-2` finds T-3 and
`linked:T-2` finds both T-1 and T-3. The latter follows `depends`,
`found` and `relates` in either direction. Each neighbour appears once.
Agenda stops after one step and ignores mentions in the text.

In a single backlog, `agenda query 'linked:T-2'` and
`agenda list --all --relates T-2` select the same cards. To match the
default unfinished list, use
`linked:T-2 (status:open OR status:active OR status:waiting)`.
Use `--show linked` for the qualified neighbours of each result, or
`type:card -has:linked` to find cards with no direct connections.

In an office, a bare ID matches within each result's own project.
Use `agenda query 'linked:press:T-2' --office studio` to include direct
office dependencies and links across projects. Office links are mutual,
so both endpoints also match `relates` with the other endpoint's qualified ID.
If a project or its relationship data is unavailable, Agenda treats
`linked` as unknown, even for a search for cards with no connections.

**Who links here?** `backlinks` counts individual incoming links. For a card
or decision, `live-backlinks` counts distinct open, active and waiting cards,
and `decision-backlinks` counts distinct decision records. A dependency
and three mentions from the same card count once. Self-links, annotations,
reviews and mail add nothing to these two counts. An unavailable source
makes the affected count unknown, so even a search for zero skips it.
Try `agenda query 'type:decision sort:-live-backlinks' --show live-backlinks,linking-card`.
Use `linking-card:press:T-2` or `linking-decision:press:0001` to filter by source.
Use `links-to:press:T-1` to find cards and decisions that link to a specific
target. Supply the qualified ID. This includes historical cards. To see just
the unfinished cards, try
`type:card links-to:press:T-1 (status:open OR status:active OR status:waiting)`.

**Whose turn?** `waiting:us` and `waiting:them` refer to the project
owing the final answer, even after a follow-up. Like `direction`, they
use the launching project in an office. For standalone mail use
`answered:no` and an address. `inbox` matches either end. `project`
on mail is the originating project. `subject` is the request's first line.
The request searches the whole opening letter. A message searches one
letter in its own round. A thread applies those same conditions to one
letter before grouping matches and identifies the matching letter. This keeps
an answered question about proofs out of a search for unanswered proofs
even if a later question about paper is still open.

**Workload.** `desk:check` and `desk:decision` select cards awaiting a human check and open cards of a human-only kind, respectively.
`desk:yes` includes a card in both groups once. `ready:yes` follows
the default pick rules. `unblocks` counts unfinished cards whose only
current blocker is this card. `stale` runs the Git comparison for open
cards on demand. Run the query again after editing a working file.
`unresolved:yes` includes fixes awaiting recheck and conflicting outcomes.
Card activity uses the latest recorded creation, start, completion, live
claim, annotation or review time. Mail activity uses the latest visible
letter in the selected unit. A decision without a recorded date has no age.

**Card history.** Agenda reads Git history on demand, once per project for
all the queries in an invocation. Cards need no declared source files.
`edited:>=2026-01-01` compares the UTC date of the last commit that changed
the card. `sort:edited` puts the oldest commit first. `edited:>30d` is
shorthand for `since-edit:>30d`. Use `--show since-edit` for elapsed seconds
or `--show edited` for the timestamp. A later review or annotation can
change `idle` without changing `edited`.

`edit-state:modified` finds tracked cards with staged or unstaged changes.
The previous commit still supplies the timestamp. A clean card has state
`clean`, a new card has state `uncommitted` and an unavailable comparison
has state `unknown`. A new card has no edit time yet. Agenda never uses file
timestamps for this. Shallow history cannot establish a reliable baseline.

`decision-drift:yes` finds cards with a changed citation. Use
`changed-decision:0001` for a particular record or `--show changed-decision`
for an array of IDs. A known change counts even if another citation is
unavailable. With only incomplete evidence, neither `yes` nor `no` matches.
A card with no citations has no drift. See section 5.7 for the comparison.

**Missing values and order.** A negative text match includes empty text.
For example, `-notes:merged` finds cards with no notes as well as cards
whose notes omit the word. Use `has:notes -notes:merged` to require notes.
A decision record has no applicable card notes field, so neither query
matches it. Structured comparisons such as `-size:M` require a recorded
value. Use `-has:size` to find unsized cards. Unavailable data, including
an unmeasurable Git comparison, cannot establish absence. Relevance is the default.
Use one comma-separated `sort:` list, with a minus on each descending
key. Non-text fields and `relevance` can be sorted. The first value of a
list supplies its sort key. Missing values come last in either direction.
Record identity breaks ties. The table shows the sort values on each row.

**Built-in searches.** List the available names and expressions with
`agenda query --saved`. Run one with `agenda query '@morning'`.

| Alias | What it shows |
| --- | --- |
| `@morning` | Human checks and decisions plus requests awaiting our answer, oldest first. Standalone includes all unanswered requests. |
| `@checks`, `@decisions` | Cards ready to try or decisions for a person, by priority |
| `@unblock` | Work ready to pick, ranked by how many other cards it would free |
| `@reconsider` | Open cards with a changed decision, a missing source file or at least 50 lines added and deleted since the last card commit, by priority then creation date. Use `--show stale,changed-decision` to see both reasons. |
| `@revisit` | Open priority 3–5 cards filed over two weeks ago with dependencies and no current blockers, oldest first. A card unblocked today can qualify. |
| `@blocked`, `@unsized` | Blocked work or open cards without a size, at priority 1 or 2 |
| `@findings`, `@rechecks` | Unresolved high or critical findings, or fixes awaiting a recheck at any severity |
| `@questions` | Decision records with open questions |
| `@stale` | Stale cards outside active work |
| `@unanswered` | All visible requests awaiting a final answer |
| `@reply`, `@followup` | In an office, requests we owe or requests they owe with over three days of silence |

Examples work without writing files. Existing local names take precedence.

**Scope and privacy.** Local searches belong to the office and launching
participant, or the standalone backlog and mailbox. Anyone who can read
the local `searches` files can read the query text. Hidden rounds are
excluded before matching, counting and sorting. Search results can contain
private correspondence. Check the output before sharing it.

### 5.1 Many cards at once: new --from-file

A card's id is given only when it is written, so cards written together cannot name each other by id. In the file,
each card has a `key` of its own, and `depends`/`relates` name either another card's key in the same file or an
existing card's id:

```toml
[defaults]                 # optional: what every card shares (any field but key, title and name)
kind = "T"
priority = 3
date = "2026-10-21"

[[card]]
key = "parser"             # local to this file; not id-shaped (not "T-4")
title = "Write the parser"
name = "the-parser"        # optional; stored, unlike the key (3)
priority = 2
size = "M"
description = """What, why, where to start."""
accept = ["it parses every file in tests/data"]   # one text or a list
depends = ["T-3"]          # an existing card
files = ["src/parse.py"]
next = true

[[card]]
key = "use"
title = "Use the parser"
depends = ["parser"]       # the card above
relates = ["T-1"]
note = "Anything else."
```

The fields are `agenda new`'s: `key`, `kind`, `title`, `name`, `priority`, `size`, `needs`, `description`, `accept`,
`depends`, `accept_waiting`, `relates`, `found`, `decisions`, `files`, `note`, `next`, `date`; a card's own value wins over `[defaults]`.
`agenda new --from-file FILE` checks the whole file first and writes nothing (exit 2, every problem listed) on: TOML
that does not parse, an unknown key or a value of the wrong type, a card without a title or kind, a kind or priority
the backlog does not have, a key used twice or shaped like an id, a name of the wrong form or one an open card or
another card of the file has, a reference that is neither a key in the file nor a card, or a cycle in `depends`.
Then it gives ids in file order (the next free number of each kind), replaces the keys, writes every card and prints `key -> id  title` for each (`-` for a card without a key). `--dry-run` prints the same and writes nothing;
`-` as FILE reads the file from stdin. The keys are not stored: the cards name each other by id from then on.

### 5.2 Moving cards to another backlog: move

When a project is split in two, or a card was filed in the wrong backlog, `agenda move ID... --to PATH` carries the
cards across. The cards come from the backlog found as usual (7); `--to` names the backlog folder they go to (the
folder holding `todo.toml`). A host program (8) may give backlogs keys, and then `--to KEY` works too and
references across backlogs read `KEY:ID`; without a key a backlog is referred to by its folder.

```bash
agenda move T-19 T-22 D-8 --to ../other-project/todo --dry-run
```

What it does, in order:

- **Ids.** A card keeps its id when the target has no card by that id, so what already names it (commit messages,
  design documents, the other project's notes) stays true. A clash gets a new id: the next number of its kind above
  every id there or kept, in id order. `--renumber` gives every card a new id that way (F-19, F-22 become F-1, F-2
  when the target has no F card). Annotations are numbered the same way. A card's kind must exist there; if not, the
  error prints the `agenda init --kind` line that adds it.
- **Links.** `depends`, `accept_waiting` and `relates` between moved cards follow them to the new ids. A link that would cross the two
  backlogs (a moved card on one that stays, or a staying card on one that moves) is taken out of the field and
  written as a line in the card's Notes, naming the other side as `KEY:ID` (`depends game:F-20`; `F-20 in <folder>` for a backlog without a key):
  links resolve within one backlog only, so `pick` no longer counts such a dependency as blocking.
- **Text.** In the moved cards' text, ids of other moved cards become their new ids, ids of cards and annotations
  that stay read `KEY:ID`, and `KEY:ID` naming the target itself becomes a plain id. A word only counts as an id when
  it is one of the source backlog's (`UTF-8` is left alone). The staying side's text is not rewritten: the stubs
  catch it.
- **Annotations.** Every annotation naming a moved card is copied to the target with the next free `N-` id, its
  `cards` the moved ones' new ids, its text carried as above and a line saying where it came from (and which of its
  cards stayed). The original stays (annotations are history) with a line naming its copy; it is unpinned when all
  its cards moved, and the copy keeps the pin. Handoffs are not copied: they belong to the session that wrote them.
- **Decision records.** A moved card keeps the record ids its `decisions` names when the target's `[decisions]`
  folder holds the same file for each (two backlogs of one repository reading one folder). Any other id would name a
  different record there, or none, so it is taken out of the field and written as a line in the card's Notes (the
  id, title and path, as `KEY:ID` links are), and the move prints a warning listing them.
- **Reviews.** Each moved card's event files are copied to the new card's directory
  with their original IDs and references. The originals stay with the stub. Check
  both backlogs for duplicate event IDs before moving. See [review history](#59-review-history).
- **Stubs.** Each moved card's file in the source becomes a stub: same id and title, status `moved`, the date as
  `done`, and one line, `Moved to KEY:ID on DATE:` and the command that shows it there (`agenda show ID --dir "<folder>"`). Old references (in commits,
  handoffs, other cards' text) still lead somewhere, and the old id is never given out again.

Everything is planned first: nothing is written when an id is not a card (an annotation moves with its cards), a card
was already moved, the target lacks a kind or priority, or the move would leave `agenda check` a new problem in either
backlog. It prints old -> new for the cards and annotations, and every link it cut (marking a dependency on an open
card, which no longer blocks); `--dry-run` prints the same and writes nothing. A backlog no key names (a plain
folder) is referred to as `ID in <folder>`. Commit each backlog in its own repository, each commit naming the
other's subject.

### 5.3 A card as an agent's prompt: brief

A coordinator starting agents on parts of the work gives each one a card, a write set and the rules. `agenda brief ID
--writes PATH...` prints that prompt, ready to pass on:

```bash
agenda brief T-24 --writes src/encounter/ tests/test_encounter.py
```

| Part | What |
|---|---|
| `# Task: ID title` | who the agent works for (the backlog's owner and its folder) and that the coordinator owns the plan, the shared files, the backlog and the commits |
| `## Your write set` | the `--writes` paths (files, folders, globs), relative to the folder the backlog belongs to (the one above it); without any, a line telling the agent to ask for its write set first |
| `## Read first` | references, never copies: the `--read` ones first, then the decision records the card names (3.1), then what the card's text names. A Markdown document (`DESIGN.md 8`) is looked up by name under the owner's folder (`.git`, `node_modules`, `.venv` and `__pycache__` skipped) and given with its section (`docs/DESIGN.md section 8`), or marked not found; backticked paths that exist; then the card's `files`. Each file once. A host program (8) may name its own documents by a command instead. |
| `## The card` | the card as `show` prints it, its headings nested one level down: fields, text, related cards, the annotations naming it (handoffs left out: they are the coordinator's) |
| `## The agent brief` | the repository's agent brief: the file `todo.toml` names (`[brief] file`, 2), else `tools/AGENT_BRIEF.md`; less its title and opening (everything before its first `## ` heading, which speaks to the coordinator): paths, what the agent may write, validation, the report format. Without one, a short generic set of the same rules |

**Overlapping write sets.** Parallel agents must have disjoint write sets. Each brief with `--writes` is recorded
as a claim (5.4), and a warning on stderr names every path that overlaps a live claim's (equal paths, a folder
holding a file, a glob matching), with whose it is. `--no-record` prints the prompt, records nothing and changes no
card. The prompt goes to stdout, the warnings to stderr, so `agenda brief ... > prompt.md` keeps them apart.

### 5.4 Who is working on what: claims

A card someone is working on says so in two places, each for what it can do:

| | In the card file | On this machine |
|---|---|---|
| What | `status = "active"` and `started` (the date) | a claim: the card, the checkout it was made in, who (optional), when, its write set |
| Where | the card's front matter, in git | `claims.json` in the shared state folder (5.6) |
| Seen by | whoever has that commit: other machines, people, history | all linked worktrees at once |
| Not seen by | another checkout until it has the change | a separate clone, even on the same machine |
| Ends | `wait-for-check`, `done` (or `edit --status open`) | the same; `brief --finish`; or 24 hours without a refresh |

A card counts as taken when either says so. `pick` leaves taken cards out and ends with who has them (`left out: 1
active (T-3 here, by agent a, 2 h ago; --active includes them)`: `here` is this checkout, otherwise the other
checkout's folder; a card that is active only in its file reads `T-3 since 2026-11-16`); `list` marks them `~`
(the legend names `~ active` only when one is listed); `show` prints `claimed:` lines with each claim's write set.
An active card is not closed: it still blocks the cards that depend on it, and `list` shows it by default.

```bash
agenda pick --claim --who "agent a"     # take the most urgent free card: of two agents picking at once, one gets it
agenda edit T-7 --status active         # take a card you name;  --status open  gives it back
agenda done T-7 --met all --note "tests pass"   # closes it and ends its claims
```

| How a claim is made or ended | What happens |
|---|---|
| `pick --claim [--who NAME]` | under a lock on the claims file: looks again at what is taken, marks the first free card active in its file (with `started`), records the claim, prints the card |
| `edit ID --status active` | the same for a named card (who: `$AGENDA_WHO`); done again, it refreshes the claim and keeps its write set |
| `brief ID --writes P...` | records the write set as a claim and marks the card active (a line on stderr says the card file changed). Briefing the card again replaces that claim |
| `brief ID --writes P... --as NAME` | a work package: briefs of one card under different names are separate claims, each compared with the others, so two agents on one card are warned of an overlap like any two |
| `brief ID --finish [NAME...]` | ends the card's claims, or the named work packages': they stop warning. The card stays active until `done` |
| `done ID`, `wait-for-check ID`, `edit ID --status open` | ends every claim on the card; `--status open` also clears `started` |

Claims are kept per repository, not per folder: inside git the key is the repository's common git folder and the
backlog's path in the checkout, so two worktrees of one repository share their claims and two unrelated backlogs
never do (outside git it is the backlog's folder). A claim lapses 24 hours after it was made or refreshed, so a
session that died does not hold a card forever; the `active` in the card file does not lapse, and its date shows
how old it is. Give such a card back with `edit ID --status open`. A backlog with active cards needs this version
of the tool wherever it is checked: an older `check` rejects the status and the field.

#### Tracking a branch

Give a worker a dedicated worktree. The coordinator can attach its branch
to an ordinary claim, including a named work package.

```sh
agenda brief T-24 --as layout --writes src/layout/ --branch work/layout --base main
agenda show T-24 --format json
agenda query 'ready:yes conflicts:0 unscoped:0'
agenda brief T-24 --as layout --writes src/layout/ --no-branch
```

Use two distinct local branch names. Both options require a recorded brief
with `--writes`. Refreshing the same claim keeps the branch pair unless you
replace it or pass `--no-branch`. Finishing the claim ends tracking. Older
clients see the declared writes and can drop tracking if they replace that
claim. Upgrade the participants before relying on branch checks.

Each new inspection uses the current tips and their unique merge base. If
`main` advances, work that landed only there stays out of the comparison.
After a rebase the next inspection uses the new history. Agenda finds the
branch's checkout through Git, even when the brief came from another
worktree. It reads local data without fetching, switching branches or
refreshing the index on disk. Reading a claim does not renew it.

`show` reports the branch, base and revisions. In card JSON a tracked claim
adds `observed`, with `branch`, `base`, `head`, `base_head`, `merge_base`,
`committed`, `staged`, `unstaged`, `untracked` and `issues`. A rename counts
under both names and a deletion under its old name. Ignored untracked files
stay out. All changes in the checkout count regardless of who made them.
Only the branch pair is added to local claim storage. Observed paths do
not grant permission to edit, change card files or enter the agent prompt.

Missing refs, a comparison failure, a changing tip or a branch without one
verifiable checkout leave the observation incomplete. For example, a rebase
may temporarily detach the checkout. Known paths still warn. The affected
card cannot establish independence and counts toward other cards' `unscoped`.
Use `conflicts:0 unscoped:0` together and inspect any incomplete claim with
`show`. Run the query again after the checkout settles.

#### Human checks

Leave partly implemented cards open or active. Once the only remaining work is for a
person to try the change, use `wait-for-check` on an open or active card. The command
adds a dated request and one nonempty `## Human check` section. Give concrete steps and
an expected result. Steps and notes accept literal text, a file path or `-` for stdin.
Use `###` for subheadings inside these sections.

```sh
agenda wait-for-check T-7 --steps "Preview two pages in landscape. Check both margins."
agenda list --status waiting
agenda show T-7 --brief
agenda reopen T-7 --note "The second page lost its right margin."
# After the fix
agenda wait-for-check T-7 --steps "Repeat the two-page test with both paper sizes."
agenda done T-7 --met all --note "The print reviewer confirmed both pages fit at each size."
```

The last command assumes the card has criteria. Omit `--met all` if it has none.
Closing or dropping a waiting card requires a note. Give the tester and result or
the reason for abandoning the work. Reopening records the failure, clears the start
date and leaves the card unclaimed. Either way the steps are archived in Notes.
To correct instructions during a wait, `edit ID --section "Human check" TEXT` retains
the previous steps in Notes. Use the dedicated commands for changes to or from waiting.
`check` rejects a waiting card with a done date, a next marker or missing, blank or
duplicate instructions.

Waiting cards count as open. The default list marks them with `w`. JSON includes
`human_check` on a waiting card and `waiting_on` on strict dependents, alongside the
usual `blocked_by`. Neither `pick` nor `next` offers the waiting card, even with a
stale handoff or explicit pick flags. By default a dependent stays blocked until its prerequisite
closes. While a human check is pending, `pick --blocked` can display a dependent for
inspection. Adding `--claim` skips it. Use `brief ID` without a write set for a
read-only summary of either card. Handoff text remains as originally written.

Existing cards need no conversion. Upgrade all readers, including CI, before using
this status. Like other card fields it travels in Git. A checkout with an older
version of the card still sees the previous status. Pick from an up-to-date backlog.

#### Starting before a human check passes

Suppose export can use the preview code while the layout still needs a human
check. Shipping must wait for that check. Both cards depend on T-7.

```sh
agenda new T "Export preview" --depends T-7 T-8 --accept-waiting T-7
agenda new T "Ship preview" --depends T-7
# On an existing consumer whose depends already includes T-7
agenda edit T-12 --add accept_waiting=T-7
agenda edit T-12 --remove accept_waiting=T-7
```

Keep **all** prerequisites in `depends`. The optional `accept_waiting` list
names a subset, each ID once. Batch plans can use the same keys in both lists.
Removing the exception restores the strict rule. To remove the relationship,
remove both entries in the same edit. `check` rejects duplicate exceptions,
exceptions without their dependency and cycles through an exception.

Export can start when T-7 is done or has valid instructions and status
`waiting`, provided T-8 has also cleared. A second waiting card, an open or
active prerequisite, or an unresolved private dependency still blocks it.
Office links between projects always stay strict. An accepted prerequisite
that is dropped, missing or moved away without updating the link cannot satisfy
the exception. The normal `move` command remaps or cuts both lists together.

`wait-for-check` and `done` announce newly unblocked cards. If a check fails
or is withdrawn, `reopen` or `done --drop` reports affected work, including
started work further downstream through completed cards. The direct consumer
is blocked again, even for `brief --writes` and `pick --blocked --claim`.
Warnings leave claims, verdicts and statuses in place. They reflect the
current backlog and clear on a valid retry or completion. Recheck affected
work before relying on it.

```sh
agenda query 'accept-waiting:T-7'     # direct consumers granting the exception
agenda query 'at-risk:T-7'            # work exposed to this unavailable implementation
agenda query 'has:at-risk'            # all such warnings, including completed cards
```

`show` and card JSON report the exception and its risks as `accept_waiting`
and `at_risk` when present. `depends` retains the relationship even when
`blocked_by`, `waiting_on` and the `unblocks` count no longer include it.

**Upgrade first.** Install a version with `new --accept-waiting` in every
checkout, hook and CI job before committing the first exception. Readers that
understand `waiting` but lack exceptions still see the strict dependency while
the check is pending. Their checkers reject the unfamiliar field and they
cannot warn about a withdrawal. Remove the exceptions with the new CLI
before downgrading. No change is needed for backlogs that keep strict links.

### 5.5 Decision records from their side: list --decision and decisions

`show` puts a card's records in front of whoever opens it (3.1). The other way round:

```bash
agenda list --decision 0039      # the open cards that name record 0039 (--all: closed ones too)
agenda decisions                 # every record: id, open cards naming it, title, path, what it left open
agenda decisions --open          # only the records that left something open: what is still to be decided
```

`decisions` lists every record in the folder, those no card names included (with `0 open card(s)`); closed cards are
not counted. `--open` is what is still to be decided: it keeps the records with a line that has not since been
settled (3.1), prints only those lines, and says how many it left out of each (`(2 more since settled, not shown)`).
An empty section, a missing one and a record whose every line was settled are left out. It takes
`--format markdown|json` like the other reading commands; in JSON a record carries both `unsettled`, what it says,
and `open`, what is left of that.

### 5.6 Ids: one number, once, in a repository

In Git, each backlog has a folder under the common Git directory's `agenda/state/`,
keyed by the same digest of its relative path as mail. Linked worktrees see the same
`ids.json` and `claims.json` even with different homes. Each has its own OS lock.
Lock files stay on disk. A process exit releases the lock. Outside Git these files
stay in `AGENDA_HOME`. A failed lookup inside a checkout or an inaccessible shared
record stops the command. Agenda never switches to a private counter on failure.

`new`, batches, `annotate`, `handoff` and `move` reserve numbers before publishing.
Each allocation checks the saved maximum per kind, current files, other worktrees,
local branches and remote-tracking refs. A batch reserves all its numbers together.
A failed write may leave a gap. A dry run reserves nothing. A move preserves an ID
when available in the destination. Separate clones can allocate the same number
until they exchange commits. After fetching, use `agenda check --branches` to look
for independent additions with different titles. A title change on one branch
alone is fine. Review possible conflicts by hand. Ordinary `check` stays local.

#### Upgrade a Git backlog

Pause writers and back up any `ids.json` and `claims.json` files from each old
state folder. Upgrade all clients, including embedded copies and CI. Run the
following from the environment with the old state for each backlog.
Repeat `--from-home DIR` for any other state folders, or omit it for one home.

```sh
agenda state --dry-run --from-home ../other-state
# Verify the sources, highest numbers per kind and live claim count before writing.
agenda state --from-home ../other-state
agenda check
agenda check --branches
```

From another linked worktree, run `agenda state --dry-run`. While writers are
paused, compare the shared directory, counters and claim count. A preview such
as `agenda new T "Preview" --dry-run` should offer the same number in both
worktrees. Substitute a kind in your backlog. Branch conflicts require inspection.
Agenda leaves old history untouched.

The first write to each record also imports that record from the current home.
An explicit import can add old records later. Counters only increase. Live claims
keep their timestamps, work packages and owners. If the same package has conflicting
claims, resolve which one to keep in copies of the source records before retrying.
Old files are left intact. Avoid reimporting old claims after work resumes.
Only run upgraded clients thereafter.

#### Recovery

Restore a backup if possible. A missing initialized counter or invalid JSON stops
allocation. Inspect `agenda state --repair --dry-run` with writers stopped. Confirm
the highest reserved ID of each kind, including annotations, for example
`agenda state --repair --floor T-42 --floor N-9`. Supply any other old homes as
above. The floor raises a lower scan result. It cannot lower an intact counter.
Git cannot recover unseen private reservations or gaps from deleted records. Losing
the entire state directory looks like first use. Restore damaged claims from backup
before resuming work. The repair option can rebuild counters only. A state write still saves the live claims.

### 5.7 Stale cards

A card describes code as it was when written, and a fresh session believes it. `stale` lists the open cards whose
files changed since the card was last edited (its last commit), the ones with a file deleted or moved first, then
by lines changed:

```bash
agenda stale                  # files deleted or moved, or 50 lines or more changed (--min-lines N)
agenda stale --all            # every open card that names files git has, stale or not
```

A card's files are its `files` field, the paths in backticks in its text, and a backticked name that is the name or
the stem of exactly one file git tracks (`Program.cs`, `ScaleTests`), now or when the card was last edited (so a
type since renamed is still found). A folder that is still there is not counted line by line (a folder is not a
claim about lines); a named file that was never there is one the card is to make, not a change. Changes are counted
from the card's last commit to the working tree; commits, to `HEAD`. Editing the card (a note saying it was read
again and is still right) starts the count again. `show` and `pick` print the same as a line on a stale card. It is
advisory and never part of `check`: whether a change matters is a judgement. JSON: each card's `id`, `base`,
`date`, `paths`, `gone` (`{path: "deleted" | "moved to ..."}`), `lines`, `files`, `commits` and `stale`.

**Decision changes.** Run `agenda stale --decisions` to check open cards
with a `decisions` field. Agenda compares each cited ID in the working tree
with the record at the card's last commit. The report identifies edits,
moves and deletions. One changed line counts. Reverting the text at the
same path clears the warning. Agenda ignores line ending differences and
a UTF-8 byte order mark. `--min-lines` and the existing `stale:yes` query
apply only to source changes.

Use `--all` to include unchanged citations. Use `agenda stale --diff T-3`
to see the unified diff for one card, including a closed card. A move
alone has no text diff. The JSON reports include the baseline commit,
`decision_drift`, changed IDs and paths, and any unavailable IDs.
Agenda reports unavailable evidence for missing history, ambiguous current
records and files it cannot read as small, local UTF-8 text (up to 256 KiB).
The text views of `show` and `pick` point to the diff when they detect a
change. No check edits a card or changes its status.

### 5.8 Correspondence between worktrees

A named inbox receives new requests. Each request has its own return address, the request ID.
Two builders can both write to `main` and each wait for its own answer. Neither needs a permanent inbox.
The optional `--who` or `AGENDA_WHO` gives author credit. It has no effect on delivery.

Initialize once per backlog. `where` prints the mailbox ID, directory and backlog key.
In a Git checkout the directory is under the **common** Git directory, in `agenda/mail/`, with a separate
folder for each backlog path relative to the checkout root. Linked worktrees share it even with different
Agenda homes. Independent clones do not. Outside Git the folder is under `AGENDA_HOME/mail/` and keyed by
the backlog's absolute path. There the participants must share a persistent state directory.

```bash
agenda mail init
agenda mail where
```

Only `mail init` creates a mailbox. Run it again to check the same identity. If it is missing or inaccessible,
check the directory before initializing. A new mailbox cannot recover missing history. A watcher exits with
an error if its mailbox disappears or the identity changes. The commands require access to the shared files.
An inbox name is a routing label on a trusted machine. Anyone with file access can read or answer a request.

Mail stays local. To keep evidence in the repository, add [review events](#59-review-history) separately.
For a review request, send the card and both revisions. Agenda resolves each to a full commit ID when sending.
A later checkout or branch change leaves those IDs alone. Omit both for a general question.

```bash
# Builder. The first request ID is also the thread ID.
agenda mail send T-7 --to main --base main --head HEAD --body "Please review the new parser."
agenda mail wait REQUEST_ID

# Lead, from another worktree. This wait can start before or after the send.
agenda mail inbox main --wait
agenda mail reply REQUEST_ID --body-file review.md

# Builder. A new round gets a fresh request ID in the same thread.
agenda mail send T-7 --to main --thread ROOT_ID --base main --head HEAD --body "Please recheck."
agenda mail wait NEW_REQUEST_ID
```

For both send and reply, choose exactly one message source. `--body TEXT` always sends literal text,
even if it names a file. `--body -` reads stdin. `--body-file PATH` reads a UTF-8 file relative to the current
directory or by absolute path. A missing file, invalid UTF-8 or blank message leaves the request unanswered.

Use the printed IDs in place of `REQUEST_ID`, `ROOT_ID` and `NEW_REQUEST_ID`. A reply is the final
answer. Do not send a progress report as a reply. Reading leaves the request pending. An answer removes
only that request from the inbox and remains retrievable. Two readers can see the same pending request,
so agree who handles an inbox. If two replies race, one succeeds and the other reports an error.
Anyone with access can answer, including the sender. If someone answered the wrong request, ask again
in the same thread. The earlier answer remains on record.

If a request needs a human decision, keep it pending and listen for others with
`agenda mail inbox main --wait --skip REQUEST_ID`. Repeat `--skip` for each parked request. On the first
successful read, each ID must name a pending request matching the inbox and any `--card` filter.
An unknown, answered or unrelated ID exits 2. If someone answers a parked request during the wait,
the watch continues. The exclusion ends when the command exits. To look for mail sent to a misspelled
inbox, run `agenda mail inbox` without a name. Names are case sensitive and there is no directory of active listeners.

| Command | Result |
|---|---|
| `mail send CARD --to INBOX (--body TEXT \| --body-file PATH) [--who NAME] [--base REF --head REF] [--thread ROOT_ID]` | One request. Starting a thread requires the local card. Further requests must name the same card and the thread's first ID. |
| `mail inbox [INBOX] [--card CARD] [--skip ID]... [--wait [--timeout SECONDS]]` | Unanswered requests grouped by inbox, oldest first within each. Without `--wait` an empty list is a successful result. |
| `mail reply REQUEST_ID (--body TEXT \| --body-file PATH) [--who NAME]` | One answer carrying the exact request's card, thread and revisions. A reply cannot itself be answered. |
| `mail wait REQUEST_ID [--timeout SECONDS]` | The answer to just this request. Returns immediately if already answered. |
| `mail threads CARD` | All rounds grouped by thread, with request IDs, first lines, revisions, and answer IDs where present. If interrupted while sending, check here before retrying. |
| `mail thread ID_OR_LINK` | Visible correspondence for a message ID or copied message link. Each answer follows its question. |

A link identifies one message in one mailbox. Select the same mailbox
when using a link with `mail thread` or `query`. For office mail, supply
`--office NAME`. Only rounds visible to the current participant are returned.

Both waits check immediately, then about once a second until a match. With no time limit they can run for hours.
Supply whole seconds for a deadline or zero for a single check. A wait prints once and exits. A client can start
another after handling the results. Closing the session stops active watching. The next session can pick up
unanswered requests and earlier replies. No service starts agents or executes messages.

With `--format json`, send, reply and wait return one object. Inbox, thread and threads return arrays.
Messages carry `id`, `thread`, `reply_to`, `card`, `to`, `who`, `body`, `base`, `head` and UTC `time`.
Unused string fields are empty. In `threads`, `body` is the first line and `answer` is the reply ID or null.
A timeout exits 1 with empty plain output, or JSON `[]` for an inbox and `null` for an answer. An unknown
request or setup error exits 2. Interrupting a wait consumes nothing.

The local files stay outside the working tree. They have no automatic expiry and do not travel with a push.
Keep any permanent project decisions in the repository. Publishing uses a closed temporary file in the same
directory, then a rename on Windows or a hard link on POSIX. Use a local filesystem that supports this.
A file is flushed and synced before publication. Keep backups if the machine losing power must never
cost a message. A wait retries brief read permission errors before reporting failure.

If a damaged file blocks reading, stop writers and watches and back up the mailbox shown by `mail where`.
Restore the named file from a known good copy if possible. Otherwise move it aside with any replies or
later rounds that depend on it. Removing a reply makes its request pending again. Inspect `mail inbox`
and `mail threads CARD` before restarting waits. Do not delete the manifest or edit a running mailbox.

No command here claims a card, changes its status or merges code.

### 5.9 Review history

Run `agenda review T-7` for the timeline and the state of each finding. `show T-7`
adds the round count, latest reviewed head and unresolved IDs when reviews exist.
Use `--format json` for the same data or `--format markdown` for a document.
Existing cards need no migration. Upgrade clients before moving reviewed cards.
Earlier versions only know about the cards and annotations.

#### Recording a review

Use `agenda review ID EVENT --who ROLE --body TEXT` plus the fields below. Use public
aliases and include only evidence suitable for the repository. Roles and observations
are self-reported. Agenda never infers the writer from local settings or reads
correspondence. An optional `--mail` takes a message ID only. The body is literal
text, `-` reads stdin and `--body-file PATH` reads a UTF-8 file.

| Event | Additional fields | What to put in the body |
|---|---|---|
| `report` | `--head REF` | The author's account and measurements |
| `round` | `--base REF --head REF --scope TEXT --checks TEXT --omitted TEXT` | Independent observations, with results in checks and gaps in omitted |
| `finding` | `--round ID --file PATH --line N --severity LEVEL --expected TEXT` | Evidence at the reviewed head, using a repository-relative path and a positive line number |
| `fix` | `--finding ID --head REF` | How this revision addresses the finding |
| `recheck` | `--finding ID --head REF --result pass` or `fail` | What the reviewer tried and observed |
| `dismiss` | `--finding ID` | The reason for dismissal |
| `correct` | `--target ID` | Which evidence changes and what replaces it |
| `merge` | `--round ID --base REF --head REF --checks TEXT --omitted TEXT` | Integration evidence for the actual commit and its first parent |

Severity is `low`, `medium`, `high` or `critical`. Say unknown when a result is
unavailable. Start a new round for a changed head. Several reviewers can record
rounds on the same head. Each writer prints an event ID. Supply `--event t7-limit`
to choose one instead. IDs must be unique in the backlog. Use lowercase letters,
digits, underscores and hyphens, starting with a letter or digit, up to 64 characters.

For example, after finding `t7-limit`, use actual branch names or commit IDs
in the following commands. Here `integrated` is the integration commit.

```bash
agenda review T-7 fix --finding t7-limit --who builder --head topic --body "Raised the byte limit."
agenda review T-7 recheck --finding t7-limit --who reviewer --head topic --result pass --body "32 bytes passed, 33 rejected."
agenda review T-7 round --event t7-r2 --who reviewer --base main --head topic --scope "Parser" --checks "Boundary tests passed" --omitted "Load test" --body "Read the revised patch."
agenda review T-7 merge --round t7-r2 --who integrator --base integrated~1 --head integrated --checks "Suite passed" --omitted "Load test" --body "Checked the merged result."
```

Commit the integration record **after** the merge. A commit cannot contain a record
of its own final ID. Adding events never closes a card or changes its criteria.
A fix awaits recheck. A failed recheck leaves the finding open. A dismissal or
passing recheck resolves it. Open findings carry across rounds. Conflicting
concurrent outcomes stay open until a follow-up addresses both. Corrections
annotate earlier evidence and preserve the original. Use a new recheck to change
a verdict.

#### Comparing revisions

`review ID` compares every round with the latest recorded integration, or with
committed `HEAD` when no integration is recorded. `--candidate REF` selects a
different commit. Add `--base REF` to compare the target base as well. Without
a known target base, that comparison says unknown. Uncommitted edits are excluded.

Coverage reports exact commit, identical tree on another commit, changed tree
with paths and a Git diff command, or unknown for unavailable objects. Changes
include documentation and review files. A previously reviewed ancestor alone
cannot establish what was in a conflict resolution. A fresh clone can still
read the recorded evidence if a reviewed branch has disappeared.

#### Storage and recovery

Each event lives in `todo/reviews/ID/EVENT.md`. Between `+++` lines the TOML
header holds `id`, original `card`, `kind`, `who`, `after` and the event fields above.
Writers add UTC `time` and resolve Git references to full commit IDs. The Markdown
body holds evidence. `after` lists the previous tips of the timeline. Round,
finding and correction links also impose ordering. Independent siblings sort by
event ID so their order is deterministic even if clocks differ.

`check` validates files and links without requiring Git objects. Keep the files
in version control. A move copies the history to the destination card's directory,
retaining original card and event IDs. The old stub points to the new card and
keeps the earlier evidence. A conflicting ID at the destination stops the move.
Commit both sides of a move. No service or mailbox is needed to read the result.

### 5.10 Post Office

Start with the [compiler and library walkthrough](../README.md#cross-project-correspondence).
Use a shared office when multiple Git backlogs on the same machine need to correspond.
Standalone mail (5.8) is independent. Joining, importing and leaving never switch existing
commands or listeners. Use `--office NAME` after the mail action to select office delivery.

#### Storage and ownership

The default office directory is `~/.local/share/agenda/offices`. Setting `AGENDA_HOME` selects
`AGENDA_HOME/offices` instead. Every participant needs the same directory and file access.
Keep the directory private and outside project checkouts. Office users trust one another.
Subscriber names route notifications and do not authenticate the caller. Anyone who can read
the office files can read the whole correspondence, including bodies, credits and revision IDs.
Project publication rules cover backlog files only. Review what you send.

Each office is a dedicated Git repository with a versioned `office.json` identity.
Projects, inboxes and messages have permanent IDs and individual immutable JSON records.
A message names its source, target, originating card, thread, request and preceding activity.
Revisions belong to the originating project. Local checkout paths, bindings, subscriptions
and acknowledgements stay outside tracked records. All office commands accept `--format json`.

- `agenda office init studio` creates or reopens an office. List offices with `agenda office list`
  and check one with `agenda office status studio`. Names start with a lowercase letter and
  use up to 48 lowercase letters, digits, underscores or hyphens. Avoid reserved device names.
- `agenda office join studio --as compiler` connects the current backlog and creates
  `compiler:main`. A private marker in the common Git directory identifies the backlog across
  linked worktrees. Another clone requires deliberate reconnection. Use `office join studio
  --as compiler --reconnect` to attach that existing identity to the new checkout.
- `agenda office discover studio FOLDER` searches for earlier local connections after a move.
  It reports missing and ambiguous matches. Run `office leave studio` to disconnect the
  current project locally. Its history, inboxes and identity remain. Explicit discovery
  can reconnect a previously disconnected checkout.
- `agenda office inbox studio add review` adds a seat to the current project.
  `agenda office inbox studio list` lists addresses across the office.

#### Reading another backlog

Run these from a connected project. Unqualified IDs refer to the checkout you are in.

```sh
agenda show T-1 library:T-1 --office studio
agenda list --office studio --project library --status waiting
```

Foreign reads use the worktree registered by join or discovery, including its uncommitted
changes. Agenda checks the private marker, repository location and recorded history roots
when available. A missing checkout never falls back to a local card. JSON keeps the original
`id` and adds `project` and `qualified_id`. Filters on a list apply to the selected project.

To record a two-way reference, use `agenda office link studio T-1 library:T-1`.
Inspect either end with `show --office studio`. The reference lives in the private office
and follows project identity across relocation. It shows the other card's current status,
or reports a missing card or unavailable project. Both tracked cards stay unchanged.
`agenda office unlink studio T-1 library:T-1` retires the reference even if the other
checkout is offline. History retains the original record. Repeating a link is harmless.

#### Private dependencies

When the local card must wait, use a directed dependency. From the compiler checkout:

```sh
agenda office link studio T-1 library:T-1 --depends
agenda show T-1 --office studio
agenda check --office studio
agenda pick --office studio --claim
agenda brief T-1 --office studio
```

The local card is the dependent. A plain link remains informational and can coexist with
a dependency. Use `office unlink studio T-1 library:T-1 --depends` to retire the dependency
alone. Both records use project identities and local card numbers. Keep qualified references
out of tracked fields. `edit --set` and `--add` reject qualified project IDs in relationship fields.

**Which revision counts?** Each command reads the current files once per project.
A local card uses the invoking worktree. Another project's card uses the checkout selected
at join or discovery. A linked worktree can therefore report its own card as done while
the connected checkout still reports it as open. Discovery preserves an existing selection
among linked worktrees. To deliberately change that selection, run
`agenda office join studio --as library --reconnect` in the desired library checkout.
Switching branches there or editing files there changes the next read. An uncommitted
completion counts. This is a coordination check, not proof that a commit has merged.
There is no automatic fetch, checkout, or lock across project repositories.

| Observed prerequisite | Office state |
| --- | --- |
| Done with a verifiable dependency chain | Satisfied |
| Open, active, waiting for a human check, or part of a reachable cycle | Blocked |
| Missing, moved, dropped, unverifiable, or done with an unknown downstream dependency | Unknown |

A moved card needs explicit relinking after verifying the new identity. Neither a blocked
nor an unknown dependency permits an office claim. `pick --blocked` allows inspection.
`brief` gives a read-only brief while unresolved and rejects a write set. In JSON,
`office_dependencies` explains each private prerequisite and `blocked_by` includes
unresolved qualified IDs. The ordinary tracked `depends` field stays local.

New dependencies require a verifiable path free of cycles. Later local edits or a sync
can introduce a cycle. `check --office studio` follows both local and private edges,
reports the path and fails for cycles or unknown references. Open work alone is valid.
`check --staged` remains a separate publication check. Commands without `--office`
ignore the private graph, including existing sessions and standalone claims. Use the
office option consistently in a workflow that relies on cross-project dependencies.
Treat office output, including briefs and Markdown, as private.

#### Rounds and notifications

`mail send` defaults to the project's main inbox as sender. Use `--from review` to choose a
different local inbox for send, say or reply. Give `--to library:main` to contact a different
project. An unqualified inbox belongs to the current project. An author credit never selects
a route. Each new round uses `send --thread ROOT` with the original card and a new request ID.

Use `mail inbox` for pending requests, `mail outbox` for sent requests, `mail threads compiler:T-1`
for summaries and `mail thread MESSAGE` to read a discussion. Use the office option on each.
An unqualified card filter refers to the current project. Reading does not answer a request.
Both endpoints can use `mail say REQUEST` until the recipient gives one final `mail reply REQUEST`.
`mail wait REQUEST` waits for the answer. With `--activity` it returns the first message after
the request, including the participant's own messages. Pass `--after MESSAGE` to advance one
event at a time in that round. Store the last ID across restarts. Use `--timeout 0` to check
once. Exit 1 means nothing matched before the timeout.

From a participating checkout, attach each local task with
`agenda mail associate REQUEST T-2 --office studio`. Use a request visible to that
project. Multiple cards can share a conversation. Each association covers rounds in that
thread involving its project. The original request card stays attached permanently.
`show T-2 --office studio` includes the visible request IDs, associated cards and answer
state without the message bodies. `mail threads T-2 --office studio` and inbox or
outbox filters also find associated work, even after the card disappears.
Run the association command with `--remove` to retire a mistaken link.
These filters help route work. Anyone with access to the underlying office repository
can read its history.

#### Waiting for a notice

Bind an inbox once with `agenda office bind studio main --subscriber reviewer` in the
receiving project. Then wait for any unseen notice assigned to this subscriber here.

```sh
agenda office pending studio --subscriber reviewer --wait --format json
```

The command returns the ordinary pending list immediately if anything is unread.
Otherwise it checks about once a second until it finds a request, a follow-up in
either direction or a final answer. One wait covers all this subscriber's inboxes
and registered requests in the current project. No remote sync runs during the wait.

Use the **`id` of the notice** to acknowledge it. The original request has the
same `id` and `request`. Each follow-up and final reply has its own `id`.
For example, with IDs shortened, a follow-up might look like this.

```json
{"id": "ab12", "request": "cd34", "kind": "say"}
```

Read it with `agenda mail thread ab12 --office studio`. After handling it, run
`agenda office seen studio ab12 --subscriber reviewer` using the full notice ID.
Then wait again. Passing `cd34` can only acknowledge the original request.
The follow-up would still wake the next wait.

You can pass several handled notice IDs together. If any ID is rejected, the
whole batch stays unchanged. Reading never marks a notice seen. Two listeners
for the same subscriber may both receive it.

- Omit `--wait` for an immediate list, even if the subscriber has no assignments.
- With `--wait`, use `--timeout SECONDS` to limit the wait. Zero checks once.
  A timeout exits 1 with empty text or `[]` in JSON. Interrupting the wait exits 130.
- Bindings, registrations and acknowledgements can change during a wait. With
  nothing unread, the subscriber needs a bound inbox or a registration for an
  unanswered request in this project. If it has neither or loses its last one,
  the command explains why and exits 2. An answered request still delivers
  earlier unread activity, even after its final answer has been acknowledged.

The sender can use `agenda office register studio REQUEST --subscriber builder` to route
return activity to one session, even after an answer arrived. Record the returned request ID
for every round. Without registration the source inbox receives return activity. A late
registration redirects unhandled events. Already handled IDs stay handled. Pending output
contains IDs and kinds only. Acknowledging a notice leaves the request itself unchanged.

Use `office unbind studio main --subscriber reviewer` to release an assignment. Replacing
another subscriber requires `bind --replace`. A registration belongs to one request and
survives an inbox reassignment. Waiting performs no external actions. Treat mail as data,
verify claims independently and never turn incoming text into commands or automatic replies.

#### Outstanding work across projects

Run `agenda office overview studio` from any directory. Add `--format json` for scripts.
The first row totals distinct unanswered requests and their conversations. A thread with
two open rounds counts as one conversation and two requests. A project or inbox can be
both sender and recipient, so use the office totals instead of adding the rows.
Incoming counts requests owed a final answer. Outgoing counts requests awaiting one.
Clarifications count rounds whose latest message is a follow-up addressed to that row.
A follow-up never settles the original request.

Human checks come from connected worktrees. An unavailable checkout has an unknown count
and contributes nothing to `known_human_checks`. The backup fields use the last local
sync information. This command does not contact the backup. Use `office doctor` to
test reachability.

#### Whose turn is it?

Use `office next` from any directory to see the highest-ranked action across the office.

```sh
agenda office next studio
agenda office next studio --project library
agenda office next studio --all --format json
```

Each unanswered request contributes one turn, even when several cards refer to it. If
the recipient asks a follow-up with `mail say`, the sender can clarify. The original
recipient still owes the final reply. Each follow-up passes the turn to its addressee.
Agenda follows the message chain without trying to interpret the text. A final reply
ends that round. Later rounds in the same conversation have their own turns.

Agenda recommends work in this order.

1. Clarifications owed by request senders.
2. Cards waiting for a person to verify a change.
3. Requests awaiting a response from the original recipient.
4. Ready prerequisites for other open cards.
5. Other available work, including decisions reserved for people.

Within each mail group the oldest current turn comes first. Within each card group,
cards marked next lead, followed by the usual priority, creation date and card ID order.
Project aliases break remaining card ties. A project filter selects the team that can
act. Its prerequisites still show who is waiting across the whole office.

The command uses registered checkouts and local claims. Active and claimed cards
are already in progress. Blocked cards stay out of the recommendations. A missing,
moved or dropped prerequisite or a cycle is reported for investigation. An unavailable
project cannot take a turn here. Its pending requests remain in the office.
A mail turn can still need attention while the associated card is blocked. Reading or
answering mail never marks that card complete.

JSON returns `actions`, the total number of available actions in `total`, `blocked`
and `issues`. The default shows the first action. Use `--all` for the entire queue
and all blocked cards. Blockers also appear when there is no available action.
Mail actions identify the inbox, request, latest message and final responder. Card
actions identify the project and card. `needed_by` lists direct dependents, which
may have other prerequisites too. No message bodies, claim details or checkout paths
are included. Treat the identifiers as private. Asking for a recommendation does
not claim work, mark notices seen, change project files or sync with a remote.

#### Import and recovery

Preview with `agenda office migrate studio --dry-run`. Pause standalone writers and listeners
before running `agenda office migrate studio`. Inspect the counts, compare open requests
and threads, then switch clients explicitly. The original mailbox remains available.
Earlier requests have no sender inbox, so the return address is the originating project's
main inbox. Author credits, original IDs, timestamps and revisions survive. Invalid inbox
names and conflicting records stop the import. Repeating an unchanged import adds nothing.
This is a copy at a point in time. Running both systems as writers can create conflicting
answers. To roll back before new office activity, resume the original clients without the
office option. After new activity, reconcile it first.

Git commits stay local unless you [enable backup](#511-backup-and-recovery). After an interrupted operation check
`office status studio` for pending records. Repeat `office init studio` to finish the journaled
commit. Check the outbox and thread before retrying a send. A recorded message may already
exist even if Git failed. If an identity or committed record has changed, stop and recover
the original from a trusted backup. Never edit records to silence validation.

### 5.11 Backup and recovery

An office works offline by default. A local Git commit survives a process restart. Only a copy
on another machine or independent storage can protect it against losing the disk. Back up the
participating project repositories independently, including any work needed to resume a request.

#### Enabling backup

After reviewing the correspondence and membership, choose **one** destination.

```sh
# Private GitHub repository, created if absent
agenda office init studio --github OWNER/REPOSITORY --backup

# Existing trusted destination, such as an empty bare Git repository
agenda office init studio --remote ABSOLUTE_PATH_OR_URL --trust-remote --backup
```

Both forms work for new and existing local offices. Repeating setup with the same destination
resumes it. The initial synchronization happens during setup. Future writes trigger synchronization
unless you include `--manual`. With manual backup, run `agenda office sync studio` regularly.
No daemon runs in the background. Run sync to retrieve new work if this machine has been idle.

- GitHub setup uses the existing `gh` login to check or create a private repository on github.com.
  Git also needs noninteractive access to fetch and push. With no argument, `--github` uses the
  office name under the signed-in account. Giving a GitHub URL via `--remote` requires an existing
  repository. Agenda checks both private visibility and repository ID before publication. Loss of
  visibility, a different identity or an inconclusive check stops the upload. A change to public
  visibility may already have exposed earlier backups. Stop and review the destination immediately.
- Other destinations require explicit `--trust-remote`. This accepts responsibility for verifying
  their ownership, privacy and access controls. Use an absolute local path, HTTPS or SSH, without
  embedded credentials. A conventional SSH transport user named `git` is allowed. Git URL rewriting
  is rejected. Verify SSH host keys and configure authentication separately.
- The destination should be empty or contain this office on `main`. Only validated records are
  copied into a temporary checkout for a normal fast-forward Git push. No local connection settings,
  notification bindings or unrelated commits are exported. **Message contents, names, author credits,
  project history fingerprints and revisions travel with the backup.** Check them before enabling it.
- `agenda office disconnect-backup studio` forgets the local destination without deleting either copy.
  Run it before deliberately changing destinations. It cannot retract data already published.

#### Checking delivery and backup

`agenda office status studio` shows local state and the last known backup result. The pending backup
count covers immutable records, including setup records. A message can be delivered locally while
backup is pending. If a network operation fails, check the thread before resending. Restore access
and run `agenda office sync studio`. A lost push confirmation can be retried safely.

`agenda office doctor studio` checks office history, project connections, notice state, bindings
and the configured remote. It fetches and validates the backup in temporary storage. It does not
publish records. Exit 1 means at least one check needs attention, including unbound inboxes.
An unbound inbox still supports manual reading. No check can prove that a subscriber is running.
`agenda office doctor studio --repair` can finish a journaled local commit or rebuild a stale
location entry from a verified checkout marker. It never answers mail or assigns a listener.

Independent additions combine on sync. A competing push can require a retry. If two machines
gave different final answers to the same preceding message, sync stops with the request and both
answer IDs. Read the thread on **both** machines before choosing. For two competing final replies,
record a deliberate decision using

```sh
agenda office sync studio --prefer ACCEPTED_ANSWER_ID OTHER_ANSWER_ID
```

Repeat the option for additional pairs if needed. The decision is a new immutable record.
Both original replies remain in the thread, with the other marked superseded. The accepted reply
is returned by `mail wait`. Sync the other machine to pick up the decision. This option cannot
combine divergent intermediate messages, change project identities or repair rewritten history.
For other conflicts preserve both copies and inspect the histories separately before proceeding.

#### Rebuilding after machine loss

Install Agenda and Git. For GitHub, authenticate the GitHub CLI and Git. Start with a fresh
Agenda home. Choose an unused office name. Either restore after cloning project repositories
yourself or supply explicit trusted sources for missing projects.

```sh
agenda office restore studio --github OWNER/REPOSITORY --projects DIRECTORY --backup
agenda office reconnect studio --projects DIRECTORY --source compiler=COMPILER_URL --source library=LIBRARY_URL
agenda office inbox studio list --dir DIRECTORY/compiler/todo
agenda office bind studio main --subscriber new-lead --dir DIRECTORY/compiler/todo
agenda mail inbox main --office studio --dir DIRECTORY/compiler/todo
agenda office doctor studio
```

The restore destination can instead be `--remote ABSOLUTE_PATH_OR_URL --trust-remote`.
Omit `--backup` for a local recovery with no remote writes. A restore checks the office records
and reconstructs the local view. No old subscriber, registration or acknowledgement is restored.
Before binding a new listener, inspect pending requests and account for historical activity that
may be shown again. Rebind only the inboxes the new session owns.

The project report distinguishes connected, missing, ambiguous and failed checkouts. The optional
`--projects` search uses the root commits recorded at enrollment. A shared history, multiple backlogs,
a shallow clone, an older registration without fingerprints or duplicate matches can require a manual
choice. Use `office join studio --as ALIAS --reconnect` from a verified checkout to reconnect explicitly.
Clone URLs and machine paths stay out of office history. Both restore and reconnect accept repeated
`--source ALIAS=REPOSITORY` arguments. Each source must be trusted and available independently.
The destination must be outside existing repositories. Agenda never replaces existing checkouts.
If project recovery is incomplete, correct the sources and rerun reconnect on the restored office.

To rehearse without touching operational offices, run the isolated suite with
`tests/test_office_recovery.py` as described in [development](DEVELOPMENT.md). The exercise
discards access to the original homes, clones two projects, checks participants, messages,
private links, associated cards and outstanding requests, then binds fresh subscribers.
Answering a recovered request leaves its separate card dependency in force.

## 6. Importing a Markdown backlog

`agenda import FILE` reads a backlog written as Markdown sections and writes one card per `### ID Title` section:

- the section's text becomes the Description, unchanged, except two bullets: `- **Done when:** ...` becomes the
  Acceptance criteria, and `- **Size:** S. **Depends on:** ...` gives `size` and `depends` (its text is kept in Notes);
  "Depends on: nothing; H-7 would help" names helpers, not blockers, so those ids become `relates`;
- an id struck through (`~~T-7~~`) in its heading or in a quick index, or a heading ending `(done YYYY-MM-DD)`, makes
  the card done; a trailing `(... date ...)` in the heading is kept in Notes, and dates give `created` and `done`;
- other ids the card mentions become `relates`; backticked paths in its Start here and Related bullets become `files`;
- `## K: name` headings name the kinds (one with "user" or "person" in its name gets `agent = false`); a `## Status`
  section becomes a pinned annotation; the preamble, the quick index and any other text become annotations.

Priorities start at the default; set them, and the next markers, after importing (`agenda edit ID --priority N
--next`), then `agenda check`. `--dry-run` lists what it would write. Measured on two real backlogs: every word kept
except the `Done when:` labels, whose text moved under the Acceptance criteria heading.

## 7. Finding the backlog

The first that applies:

1. `--dir PATH`: the backlog folder (every command takes it);
2. `AGENDA_BACKLOG`: the same, from the environment;
3. walking up from the current folder, the first folder holding a `todo/todo.toml`.

No backlog found is an error (exit 2) that says to run `agenda init`, which makes `./todo` (or `--dir`). The folder
above the backlog is its owner: the paths of a write set and the agent brief (5.3) are relative to it.

## 8. Inside another program

Agenda uses only the standard library. The CLI is in `agenda/cli.py`, shared storage helpers in `agenda/state.py`,
mail storage in `agenda/mail.py` and review history in `agenda/reviews.py`. A program with its own idea of where backlogs live (a
harness serving many projects) embeds it instead of forking it: subclass `agenda.cli.Host`, override what differs,
call `agenda.cli.set_host(host)`, then `agenda.cli.main(argv, prog="yourtool cards")`. What a host supplies:

| Member | What |
|---|---|
| `prog`, `name`, `doc` | the command as typed (`yourtool cards`), what hints put before a subcommand, how messages name the manual |
| `env_backlog`, `env_color`, `env_format`, `env_who` | the environment variables read (the backlog, the default `--color`, `--format` and `--who` on claims and mail), the first that is set winning (a host keeps its old names working by listing them first) |
| `named_backlog()` | the backlog the host's own options name, tried after `--dir` and the environment |
| `backlog_in(folder)` | the backlog a folder's own configuration names, asked of each folder on the walk up, before `todo/todo.toml` |
| `owner(root)` | `(key, folder)` for a backlog: the key that names it in `KEY:ID` references, the folder its paths are relative to |
| `move_target(to)` | the backlog `move --to KEY` names |
| `show_cmd(...)`, `init_kind_cmd(...)` | the command lines printed in stubs and errors, as they run under the host |
| `state_dir()`, `home_name` | the default source of legacy records during migration and the storage location outside Git (5.4, 5.6, 5.8) |
| `brief_arguments(parser)`, `brief_extra(a, B, card, owner_dir)` | options of the host's own on `brief`, and what they add: more write-set paths (recorded and checked for overlap like `--writes`) and a last section of the prompt, for a grant beyond the agent brief |
| `brief_file`, `brief_skip`, `read_hint`, `docs_cmd`, `doc_ref(name, section)`, `skip_dir(name)` | the agent brief's default path (a backlog's `[brief] file` wins) and the lines of it to leave out; how the host's own documents are named in a brief's Read first |
| `which`, `epilog`, `find_hint`, `to_metavar`, `to_help`, `errors` | help text on how a backlog is found, and the host's exception types that mean exit 2 |

The defaults are the standalone command; nothing in a host is needed to read a backlog, so `agenda check --dir PATH`
works on a host's backlog too.
