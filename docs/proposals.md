# Agenda ideas for later

These are proposals. No implementation or interface has been agreed.

## Keep cards awaiting a person's check out of the work queue

A change can be merged while its card waits for someone to try it. Keep the card open and easy to find for that person, and make the outstanding check explicit. An agent looking for work should not be offered it again.

Decide what happens to dependent cards while verification is pending, and how a failed check returns the work to the queue.

## Retrieve the review behind a card

Starting from a card, recover each review, who did it, the precise base and revision reviewed, the findings with locations and supporting evidence, and what happened to each finding. Keep dismissed findings and reasons, fixes and rechecks, what was tested or left unverified, and which revision ultimately merged. Preserve earlier rounds when a branch changes.

A new session should be able to distinguish the author's report from the reviewer's checks and tell whether the merged code was reviewed without access to the chat or a pull request.

## Keep the record of numbers given in the repository's shared Git folder

Agenda records the highest number given for each kind in `ids.json` under its state folder, keyed by repository, so that two worktrees of one repository never give out the same number. That holds only while every process resolves the same state folder. Where two environments on one machine resolve it differently (a sandbox with its own home or application-data folder, a container with the repository mounted, another user, `AGENDA_HOME` set in one shell), each keeps its own record. Two branches can then each add a card with the same number, and nothing reports it until the branches meet. By then the number may be named in commit messages, in mail sent on the card and in other cards' fields.

Mail does not have this problem, because its folder is under the repository's common Git directory, which every linked worktree and every environment that can run Git in the repository resolves alike. Keep the record of numbers there too, read and written under an exclusive lock, with the state folder kept for a backlog outside Git. On first use take the highest of the old record, the new one and the cards in every worktree and on every branch, so that moving the record never gives a number twice. When the common directory cannot be found or written, say so and stop, as mail does. Never fall back silently to a private record.

Decide whether claims move with it: that two agents never take the same card depends on the same shared folder. Decide whether `check` should report a number carried by different cards on different local branches. Say plainly what is promised across separate clones, where no folder is shared.

Test two processes with different state folders in one repository, serially and at once, a linked worktree, a branch ahead of the others, a damaged or missing record, and a common directory that cannot be written.
