# Cards

For an assigned card, start with its full description, criteria, decisions
and related work. When resuming a session, read the handoff. If no marked
cards appear, `next` suggests the same card as a plain `pick` when one is
available. A marked card may already have an owner. Check before claiming.

```sh
agenda next
agenda pick
agenda show T-1
agenda query "linked:T-1" --show status,linked
```

The query follows direct dependencies, discoveries and related cards in
both directions. To file new work, check the backlog's kinds and publication
rules. Give the card testable criteria. This example creates T-2 in a
backlog containing just T-1. Use the ID Agenda actually returns.

```sh
agenda new T "Preview margins" --priority 1 --needs routine --accept "Both margins fit" --accept "The preview prints"
```

## Choose one way to claim

When authorized to take the next eligible task, choose and claim in one
operation. Read the returned card because another worker may have claimed
the earlier recommendation. An empty result means you took nothing.

```sh
agenda pick --claim --who builder --format json
```

For a specific assignment, check existing claims and dependencies first.
A coordinator can record a named write set and later release just that
assignment. A repeated name can replace a claim. Coordinate overlaps before
editing. Linked worktrees share claims locally. Separate clones do not.

```sh
agenda brief T-1 --writes src/parser.py --as parser --who builder
```

When that assignment ends, release its claim. The card stays active.

```sh
agenda brief T-1 --finish parser
```

## Record the outcome

Inspect the review history before closure. If a person needs to try the
implementation, describe what to do and what success looks like. Waiting
releases all claims on the card and leaves it open.

```sh
agenda review T-2
agenda wait-for-check T-2 --steps "Open landscape preview and check both margins."
```

Wait for the actual result. If the check fails, reopen the card with the
observed problem and request another check after the fix.

```sh
agenda reopen T-2 --note "The right margin clips on page two."
```

Close only when authorized. Give every criterion a verdict by number.
Use `--unmet` for a failed criterion and `--unchecked` for a missing check,
each with its reason. This example assumes the reviewer confirmed the
margins and the project permits closure with printing unverified.

```sh
agenda done T-2 --met 1 --unchecked "2: No printer available" --note "Reviewer confirmed both margins on both pages."
agenda check
```
