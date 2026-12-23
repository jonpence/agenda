"""Read local Git evidence for an opt-in claim. Only the two branch names persist."""
import os
from pathlib import Path

from .reviews import OID, git_bytes


GROUPS = ("committed", "staged", "unstaged", "untracked")


def valid(root, name):
    # Do not let Git expand a revision expression, previous checkout or remote-tracking ref.
    return (isinstance(name, str) and bool(name) and name != "HEAD" and name.isprintable()
            and not name.startswith(("-", "refs/"))
            and git_bytes(root, "check-ref-format", "refs/heads/" + name) is not None)


def _tip(root, name):
    raw = git_bytes(root, "show-ref", "--verify", "--hash", "refs/heads/" + name)
    oid = (raw or b"").decode("ascii", "replace").strip()
    return oid if OID.fullmatch(oid) else None


def _checkout(root, branch):
    # Never take a checkout path from claims.json. A worktree can move or switch branches.
    raw = git_bytes(root, "worktree", "list", "--porcelain", "-z")
    if not raw:
        return None
    marker = b"branch refs/heads/" + branch.encode()
    matches = [row.split(b"\0")[0][len(b"worktree "):] for row in raw.split(b"\0\0")
               if row.startswith(b"worktree ") and marker in row.split(b"\0")]
    if len(matches) != 1:
        return None
    folder = Path(matches[0].decode())
    if not folder.is_absolute() or not (folder / ".git").exists():
        return None
    args = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    common = git_bytes(root, *args)
    if common and common == git_bytes(folder, *args):
        return folder


def _dirty(folder, branch, tip, add):
    # v2 identifies the branch and revision used by status itself. Disabling rename
    # detection gives both the deleted and added names, including staged renames.
    raw = git_bytes(folder, "-c", "core.fsmonitor=false", "status", "--porcelain=v2", "--branch",
                    "--no-ahead-behind", "--no-renames", "--untracked-files=all", "--ignore-submodules=none", "-z")
    if not raw:
        return False
    rows = raw.split(b"\0")
    if b"# branch.head " + branch.encode() not in rows or b"# branch.oid " + tip.encode() not in rows:
        return False
    for row in rows:
        if not row or row.startswith(b"# "):
            continue
        if row.startswith(b"? "):
            add("untracked", row[2:])
        elif row.startswith(b"u "):
            add("unstaged", row.split(b" ", 10)[10])
        elif row.startswith(b"1 "):
            xy, name = row[2:4], row.split(b" ", 8)[8]
            if xy[:1] != b".":
                add("staged", name)
            if xy[1:] != b".":
                add("unstaged", name)
        else:
            return False
    return True


def observe(root, owner, branch, base):
    """Compare immutable tips from their merge base. Retain partial evidence on failure."""
    result = dict(branch=branch, base=base, head=None, base_head=None, merge_base=None,
                  **{group: [] for group in GROUPS})
    issues = result["issues"] = []

    def add(group, raw):
        try:
            path = raw.decode()
            if not path.isprintable() or "\\" in path:
                raise ValueError
            name = os.path.relpath(os.path.join(root, path), owner).replace(os.sep, "/")
        except (ValueError, OSError):
            if "unrepresentable path" not in issues:
                issues.append("unrepresentable path")
            return
        result[group].append(name)

    if not root or not valid(root, branch) or not valid(root, base) or branch == base:
        issues.append("invalid local branch or base")
        return result
    head = result["head"] = _tip(root, branch)
    parent = result["base_head"] = _tip(root, base)
    if not head:
        issues.append("local branch unavailable")
        return result
    if not parent:
        issues.append("local base unavailable")
    else:
        common = git_bytes(root, "merge-base", "--all", parent, head)
        fork = (common or b"").decode("ascii", "replace").strip()
        if not OID.fullmatch(fork):
            issues.append("no unique merge base")
        else:
            result["merge_base"] = fork
            diff = git_bytes(root, "diff", "--name-only", "--no-renames", "--no-ext-diff", "--no-textconv",
                             "--ignore-submodules=none", "-z", fork, head, "--")
            if diff is None:
                issues.append("committed changes unavailable")
            else:
                for name in diff.split(b"\0"):
                    if name:
                        add("committed", name)
    try:
        folder = _checkout(root, branch)
        if not folder or not _dirty(folder, branch, head, add):
            issues.append("no single verified branch checkout")
    except (ValueError, OSError, IndexError):
        issues.append("checkout status unavailable")
    if _tip(root, branch) != head or _tip(root, base) != parent:
        issues.append("refs changed during inspection")
    return result


def paths(claim):
    yield from claim.get("writes", ())
    if observed := claim.get("observed"):
        for group in GROUPS:
            yield from observed[group]
        if observed["issues"]:
            yield None  # Keep known collisions but never infer independence.


def summary(obs):
    def short(key):
        return (obs[key] or "?")[:12]

    return (f"{obs['branch']} at {short('head')} against {obs['base']} at {short('base_head')}"
            f" (merge base {short('merge_base')})"
            + (" - incomplete: " + ", ".join(obs["issues"]) if obs["issues"] else ""))
