# Agenda ideas for later

Three decisions are settled. Claims move with number allocation, cards waiting for
a human check still block dependents, and review records belong in version control.
The interfaces and implementation details below are proposals.

## Keep cards awaiting a person's check out of the work queue

A change can be merged while its card waits for someone to try it. Keep the card open and easy to find for that person, and make the outstanding check explicit. An agent looking for work should not be offered it again.

Decide what happens to dependent cards while verification is pending, and how a failed check returns the work to the queue.

## Retrieve the review behind a card

Starting from a card, recover each review, who did it, the precise base and revision reviewed, the findings with locations and supporting evidence, and what happened to each finding. Keep dismissed findings and reasons, fixes and rechecks, what was tested or left unverified, and which revision ultimately merged. Preserve earlier rounds when a branch changes.

A new session should be able to distinguish the author's report from the reviewer's checks and tell whether the merged code was reviewed without access to the chat or a pull request.

## Keep the record of numbers given in the repository's shared Git folder

Agenda records the highest number given for each kind in `ids.json` under its state folder, keyed by repository, so that two worktrees of one repository never give out the same number. That holds only while every process resolves the same state folder. Where two environments on one machine resolve it differently (a sandbox with its own home or application-data folder, a container with the repository mounted, another user, `AGENDA_HOME` set in one shell), each keeps its own record. Two branches can then each add a card with the same number, and nothing reports it until the branches meet. By then the number may be named in commit messages, in mail sent on the card and in other cards' fields.

Mail does not have this problem, because its folder is under the repository's common Git directory, which every linked worktree and every environment that can run Git in the repository resolves alike. Keep the record of numbers there too, read and written under an exclusive lock, with the state folder kept for a backlog outside Git. On first use take the highest of the old record, the new one and the cards in every worktree and on every branch, so that moving the record never gives a number twice. When the common directory cannot be found or written, say so and stop, as mail does. Never fall back silently to a private record.

Move claims with it because that two agents never take the same card depends on the same shared folder. Decide whether `check` should report a number carried by different cards on different local branches. Say plainly what is promised across separate clones, where no folder is shared.

Test two processes with different state folders in one repository, serially and at once, a linked worktree, a branch ahead of the others, a damaged or missing record, and a common directory that cannot be written.

## Proposed delivery order

Do the numbering fix first. A reused number can attach mail and review history to the
wrong card. Move claims in a separate change using the same directory lookup. The
human check can ship independently. Build review history last, starting with a
handwritten example that a fresh session can read. All command spellings below are
proposals. Use disposable backlogs for these examples.

### 1. Give a number once

**Reproduce it.** In a disposable repository give two linked worktrees different
`AGENDA_HOME` folders. Warm both counters before either writes the next card.
Have each request the next number, first in sequence and then in competing processes.
Keep this as a regression in `tests/test_ids.py`. A test that starts the second
counter after the first card appears can pass today because of the initial scan.

**Choose the directory once.** Extract the lookup in `_mailbox` in `agenda/cli.py`.
Keep the existing mail path and backlog key byte for byte. Give each backlog its own
directory under the common Git directory's `agenda/state/`, using the same digest
of the relative backlog path. Keep the existing state files outside Git. Distinguish
a failed Git lookup in a checkout from a folder outside Git. Report the path and
stop on a failed lookup, lock, scan or write. Today some failed scans look empty.

**Upgrade with writers stopped.** Upgrade every writer together. Under the shared
ID lock, take the maximum per kind, including annotations, from the shared record,
the old record for this backlog, current files, other worktrees (including untracked
cards), local branches and remote-tracking refs. Reuse `seen_elsewhere`. Allow
additional old state folders to be supplied explicitly. Show the sources and totals
in a dry run. Leave the old files intact. A private reservation with no surviving
file cannot be inferred from Git. Import those homes or supply a known minimum
counter before resuming. An old client can still issue duplicates.

**Reserve before publishing.** Keep allocation in `IdBook` for single and batch
creation, annotations, handoffs and moves. Validate the plan, then atomically
replace the counter under lock before publishing the first file. A crash may leave
a gap. Check incoming branch tips for higher IDs even after initialization, starting
with a scan on each write and measuring its cost on a large backlog. Keep dry runs
read-only. Preserve the existing move checks for IDs already used elsewhere.
Distinguish first use from loss after initialization with a format marker. On a
damaged or lost counter, report the recoverable maximum and require explicit repair
from a backup or confirmed floor. This tightens today's automatic recovery. If the
whole directory is lost, the same limit as a fresh clone applies.

**Move claims next.** Use a separate lock in that directory for every claim reader
and writer. Import live claims during the same coordinated upgrade, preserving
timestamps, owners, work packages and write sets. Report conflicting owners of the
same package for resolution. Keep the 24-hour expiry and the card's independent
`active` status. Race two `pick --claim` calls and exercise `brief --finish`,
overlap warnings and `done` from opposite worktrees. Test separate backlogs in one
repository, non-Git use, read-only storage and interrupted writes. Preserve existing
mail without reinitialization.

**Expose conflicts.** Add an opt-in `check --branches` using the existing creation
history check. Show both locations for independent additions, distinguish a retitle
from a second creation, and label ambiguous uncommitted cases. Never renumber
history. Keep ordinary CI checks independent of locally available refs. Separate
clones can detect conflicts once refs arrive. They cannot reserve against each other.

### 2. Give a person a queue

For a print preview, ask someone to open a two-page document, change the paper
size and check the page count and margins. A merge hash alone leaves the person
guessing.

**Represent the wait.** Add `status = "waiting"` and a required nonempty Markdown
section headed `## Human check` with steps and expected results. Keep the card
open for counts, links and dependencies. Separate eligibility for work from
`Card.open`. Existing cards need no rewrite. Upgrade readers and CI before writing
the first waiting card because old versions reject unknown statuses.

**Enter and leave through one transition.** Propose `agenda wait-for-check ID --steps -`
from open or active. Clear the next marker, end claims as on closure and record the
handoff. On success use the usual `done` with verdicts and a note identifying who
tried what. On failure use `agenda reopen ID --note TEXT` to record what happened,
restore open status and leave the card unclaimed. Preserve the steps and outcome
of every attempt in Notes before replacing them. Apply the same rules to `edit`
and validate hand edits in `check`. Keep partially built work open or active.

| Case | Person looking at the backlog | Agent choosing work | Dependent card |
|---|---|---|---|
| Waiting | Default list marks it, `list --status waiting` isolates it, `show` prints steps | Skip in pick, next and claimable briefs | Blocked, with the reason shown |
| Failed check | Show the failure and steps | Eligible under normal rules | Still blocked |
| Passed and closed | History in `show` and `list --all` | Skip | Free if no other blocker remains |

Keep a read-only brief available. Test stale handoff pins and explicit pick flags
including `--active` and `--blocked`. Neither should assign a waiting card.
Use a print preview, a keyboard shortcut and an export dialog alongside
a partly implemented control and a dependent. Exercise fail, retry and pass,
invalid empty steps, claim release, JSON and plain output. Do not infer state from
prose. If another task only needs the merged code, give it a separate completed
prerequisite instead of weakening every dependency.

### 3. Recover a review from the card

**Prove the format first.** Reconstruct a parser performance review in a disposable backlog.
Include the author's measurements, the independent checks, a test left on another
branch and the later correction. Mark missing evidence unknown. Give the checkout
alone to another reader. They should be able to identify which numbers were
corrected, which test ran on which revision and what still needs checking.

**Keep the evidence with the project.** Use tracked Markdown with TOML front matter
in `todo/reviews/<card-id>/`. Keep one file per event with a unique ID and explicit
links to the round and earlier finding or event. Order by those links, with a stable
tie break for siblings. Append corrections and rechecks. Preserve the original
report. Mail IDs are optional references. Copy the evidence needed to understand
the result into the record explicitly, without importing private correspondence.

1. Record the author's report separately. Open each independent round with reviewer,
   resolved base and head commit IDs, scope, checks run, results and omissions.
2. Give each finding a stable ID, severity, file and line at that revision, evidence
   and expected behaviour. Link a dismissal to its reason, a fix to its commit and
   a recheck to the reviewer, revision and result. A fix alone awaits recheck.
3. Record the actual integrated commit and target parent in a follow-up commit so
   the record need not name its own commit. Record integration checks separately.
   Start another round for a changed head. Carry unresolved findings forward.
4. Add `agenda review ID` for the timeline and `show ID` for a short summary with
   open findings and the latest reviewed revision. Offer JSON from the same model.
   Start with reading and validation, then add writers after the example works.

**Be precise about coverage.** Compare the recorded head with an explicit candidate
or the integration result. Report exact commit, identical tree under a different
commit, changed tree with a diff command, or unknown when objects are missing.
Show base changes too. A reviewed ancestor alone cannot certify a merge resolution.
Keep review records outside the revision being reviewed where possible. If only
documentation changed, show those paths too. Never infer approval from ancestry.

**Verify recovery.** Test two reviewers, multiple rounds, dismissal, failed recheck,
superseded evidence, a changed branch, squash, conflict resolution and a fresh
clone without mail. Validate duplicate IDs, broken links, cycles and missing reasons
in `check`. Missing local Git objects must leave the written review readable.
Exercise moves and renumbering with history attached, retaining original identifiers
and a route from the stub. A card with no reviews should render as before.

### Before each release

Run `python -m pytest` and `python -m ruff check .` on the implementation. Review
plain-output golden diffs individually and test JSON with existing cards. Update
the README and relevant sections of `docs/TASKS.md` with commands, migration,
failure recovery and the limits of what is shared. Try the upgrade in disposable
worktrees on Windows and Linux before using it on a live backlog.
