# Agenda design decisions

The three proposals on this page are implemented in the current checkout.
The [manual](TASKS.md#5-commands) documents the commands. These notes explain
the decisions and their limits.

## Share numbers and claims across worktrees

Two processes using different home folders could each issue the same card
number. Even if Git caught the collision at merge time, commit messages and
mail could already refer to two different tasks by that number.

Linked worktrees now use the common Git directory. Each backlog gets its own
records, with separate locks for numbers and claims. Agenda reserves numbers
before writing cards. An interrupted write can leave a gap. A dry run makes
no reservation. Independent clones can still issue the same number.

The [upgrade procedure](TASKS.md#upgrade-a-git-backlog) explains how to combine
old records. [Recovery](TASKS.md#recovery) covers lost or damaged counters.
The regression tests in [test_ids.py](../tests/test_ids.py) exercise separate
homes, concurrent writers, incoming branches and interrupted writes.

## Leave a human check open

A merged change can still need someone to try it. Closing the card would hide
that work and release its dependents. Leaving it in the agent queue could send
another builder to implement it again.

A waiting card keeps its name and blocks dependent work. It has explicit steps
and an expected result. The person trying it can close it with evidence or
reopen it with a description of the failure. Each attempt stays in Notes.
The status travels with the card, so an older checkout can still have an older
view of the queue.

See [human checks](TASKS.md#human-checks) and
[test_human_check.py](../tests/test_human_check.py).

## Keep review evidence with the card

A local conversation can settle a question today. A later reader still needs
to know which revision the reviewer examined, which checks were skipped and
whether the final merge changed the code.

Each report, round, finding and follow-up has a separate Markdown file.
Independent reviewers can write without editing the same card. A fix awaits
recheck. Conflicting outcomes stay open. Corrections keep the original
evidence visible. The integration record belongs in a follow-up commit so
it can name the actual integrated revision.

Git supplies the content comparison. A squash can preserve a tree exactly,
and a merge can change a reviewed file. Missing Git objects leave coverage
unknown while the written history remains readable. The recorded roles and
results are supplied by the writers. Agenda does not authenticate reviewers
or infer approval from a matching tree.

See [review history](TASKS.md#59-review-history) and
[test_review.py](../tests/test_review.py), including recovery in a fresh clone.
