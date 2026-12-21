# Isolated development

An editable installation follows its checkout. While other sessions use it, keep that checkout
on its existing commit. Use a separate linked worktree and a private virtual environment.

```sh
git worktree add -b features-0.9 ../agenda-0.9 HEAD
cd ../agenda-0.9
python -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python tools/test-isolated.py -q
.venv/bin/python -m ruff check .
```

On Windows replace `.venv/bin/python` with `.venv\Scripts\python.exe`. Use the explicit interpreter
for development commands. Check `agenda --version` from outside the checkout to verify the
ordinary installation still points to the original package. Leave the global installation
and any running listeners alone. Use the stable CLI for the development backlog. Linked
worktrees share number reservations and claim state, so a worktree alone cannot isolate mail.

## Tests

Use the runner above and append test paths or pytest selectors for focused checks. It requires
an editable installation from this checkout and Git on PATH. Use a short temporary directory
outside repositories and backlogs. The runner creates disposable homes, restricts Git transport
to local files and drops inherited backlog, Python path and credential settings. Run trusted
tests only. These environment settings do not provide an operating system sandbox.

The organization fixture creates three fictional projects with overlapping card numbers and
a bare remote. The interoperability test extracts the package from the pinned 0.8.0 commit
using Git and runs each implementation as both sender and recipient. Use a full clone with
that commit available. All mail, assignments and notifications in this exercise are temporary.
Keep any additional listeners simulated. Never import an operational mailbox into a test.

## Before integration

Run the isolated suite and lint, check the backlog and staged publication rules, and review the
outgoing diff for private context. The sample hook in `hooks/pre-commit` sets the working tree
explicitly for linked worktrees. If using a previously copied hook, refresh its publication
check while keeping any other local checks.

Treat installation and migration as separate operations. Schedule a deliberate switch with the
owners of active listeners before changing their installed checkout. Standalone commands continue
using their own mailbox. Follow the [mail migration procedure](TASKS.md#510-post-office) only for
projects that have chosen to move. Keep the original mail and a backup until verification is complete.
