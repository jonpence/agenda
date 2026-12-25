"""agenda: task cards for a repository, one Markdown file per card, sorted, picked, linked and annotated.

The backlog is a folder (todo/): todo.toml (its name, kinds, priorities), one `<ID>.md` per card, and notes/ with the
annotations (`N-<n>.md`). `agenda -h` lists the commands (DESCRIPTION below); docs/TASKS.md is the manual.

Standard library only. A program that embeds this one (a harness with its own way of naming backlogs) subclasses Host
and calls set_host(); everything that is the host's (how a backlog is found beyond the folder walk, the keys `move
--to` takes, the names of environment variables, the agent brief) goes through HOST.
"""
import argparse
import copy
import datetime
import fnmatch
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from functools import cached_property

from . import branch_claims, card_filters, overlap, publication, reviews, state
from .card_filters import STATUSES, related_cards
from .office_store import OfficeError

FENCE = "+++"
SETTINGS = "todo.toml"
CARD_FIELDS = ["id", "name", "title", "kind", "priority", "status", "created", "started", "done", "next", "size",
               "needs", "depends", "accept_waiting", "relates", "found", "decisions", "files"]
OMIT_EMPTY = ("decisions", "found", "accept_waiting")   # written only when not empty, so cards from before them do not change on disk
# found: the cards whose work turned this one up (`new` fills it in when the card worked on here is plain: the one
# active in this checkout, or the one the branch is named for). Read both ways, as relates is.
# A card's short name, shown beside its id: two to four words of lower-case letters and digits joined by hyphens
# (export-csv). Optional, and never what anything refers to a card by: ids are, and the file is named by the id.
NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+){1,3}")
NAME_FORM = "two to four words of a-z and 0-9 joined by hyphens, as in export-csv"
# What a card needs of whoever does it. routine: it follows what is there and its criteria can be checked.
# design: it has a choice in it that is not settled. Unset says nothing, and `pick --routine` leaves it out.
NEEDS = ("routine", "design")
# Decision records (todo.toml [decisions]): Markdown files in a folder, each named by an id of digits and a hyphen
# (0039-csv-files-use-utf-8.md). Its title is its first `# ` heading less a leading `0039: `; the section
# headed `unsettled` (default "Not settled") says what it left open. A card names records in its field `decisions`.
# A line of that section whose last sentence begins with `settled` (default "Settled by") has since been settled.
RECORD_RE = re.compile(r"^(\d+)-.*\.md$")
_RECORD_NUM = re.compile(r"(?<![\w.])(\d+)(?![\w])")     # a number in a card's text that may be a record's id
# How `move` begins the line naming records of the backlog a card came from: not this backlog's, so not read as its.
FOREIGN_RECORDS = "The decision records it named are "
UNSETTLED = "Not settled"
SETTLED = "Settled by"
NOTE_FIELDS = ["id", "title", "created", "author", "cards", "pinned", "handoff"]
HUMAN_CHECK = "Human check"
SECTIONS = ("Description", "Acceptance criteria", "Notes")
DEFAULT_PRIORITIES = {1: "now", 2: "soon", 3: "normal", 4: "later", 5: "someday"}
ID_RE = re.compile(r"^([A-Z][A-Za-z]*)-(\d+)$")
NOTE_RE = re.compile(r"^N-(\d+)$")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
WIDTH = 118
MANY_NEXT = 5      # more cards marked next than this, and `todo next` says to unmark some


class TodoError(Exception):
    """A usage or setup problem: exit 2 with the message."""


DESCRIPTION = """\
Task cards for a repository: one Markdown file per card, sorted, picked, linked and annotated.

    {n} next                 resume this backlog from the last handoff and cards marked next
    {n} pick                 find the highest-priority free card here, regardless of next markers
    {n} office next NAME     see who can act next across projects, including mail and human checks
    {n} office overview NAME count outstanding requests and human checks across projects
    {n} show ID              a card (or annotation), its related cards and the annotations that name it
    {n} review ID            review rounds, findings, rechecks and revision coverage
    {n} list [filters]       one line per card (default: the open ones), by priority, then oldest first
    {n} query EXPR           search visible records with fields or a saved @name, optionally across an office
    {n} batch EXPR           propose a file-compatible set of ready cards without claiming them
    {n} new KIND TITLE       a new card with the next free id of that kind (--from-file: many, linked by keys)
    {n} wait-for-check ID --steps TEXT  release claims and record what a person should try
    {n} reopen ID --note TEXT  return a failed human check to the work queue
    {n} done ID [--note]     close a card, saying how it was verified
    {n} edit ID [...]        change fields, append a note, replace a section, or open the file in $EDITOR
    {n} annotate ID... --title T [--note TEXT]   a note over several cards (how they interact, where to start)
    {n} handoff --note TEXT  end a session: a pinned, annotated handoff for the next agent (replaces the last one)
    {n} move ID... --to {to}  carry cards to another backlog: new ids there, links rewritten, stubs left behind
    {n} brief ID --writes P  a card as an agent's prompt: write set, what to read, the agent brief (overlaps warned)
    {n} mail ...             send a request, watch an inbox, answer a request or read its thread
    {n} notes [ID]           the annotations, pinned first
    {n} decisions [--open]   the decision records cards name: how many open cards name each, what each left open
    {n} stale                open cards whose files changed since the card was last edited
    {n} state [--dry-run]    inspect or migrate shared Git counters and claims
    {n} office -h             manage optional shared correspondence between projects
    {n} check [--branches]   validate cards, annotations and reviews, optionally check other refs for ID conflicts
    {n} init                 make a backlog: a folder with todo.toml
    {n} import FILE          convert a Markdown backlog (`### ID Title` cards) into cards

The backlog contains todo.toml, one `<ID>.md` per card, annotations under notes/ and review events under
reviews/<ID>/. A card is Markdown with TOML front matter between `+++` lines (id, title, kind, priority,
status, created, done, next, size, needs, depends, relates, files; and name, found, accept_waiting and decisions, optional) and the sections
Description, Acceptance criteria and Notes. Waiting cards also have a Human check section. No database. Priority 1 is
the most urgent. decisions names decision records (todo.toml [decisions] says where they are), which show prints with
what each left open.

Reading it: pick, next, show, list, query, notes, decisions, stale, review and mail subcommands take --color auto|always|never (auto: colour only on a
terminal, NO_COLOR unset) and --format table|wide|markdown|json; ${color} and ${format} set the defaults.

For card text, notes and handoffs, `-` reads stdin and an existing path reads that file. For mail and reviews use --body TEXT,
--body - for stdin or --body-file PATH. Files and stdin use UTF-8, whatever the console's code page.

Linked worktrees share numbers and claims immediately. Independent clones have separate records.
`{n} pick --claim` takes a free card. `{n} list --status waiting` shows the human queue.
Commit cards and reviews to share them with other checkouts.

{which}
Details: {doc}.
"""


class Host:
    """What the program this module runs inside supplies: its names, and how it finds a backlog beyond --dir, the
    environment and the walk up to todo/todo.toml. These defaults are the standalone `agenda` command; a host
    subclasses it, overrides what differs, and calls set_host(). Nothing here is needed to read a backlog."""
    prog = "agenda"                       # the command as typed, for hints that must run as printed (`agenda init`)
    name = "agenda"                       # what a hint puts before a subcommand (`agenda show ID`)
    doc = "TASKS.md"                      # how messages name the manual (agenda's README says where it is)
    env_backlog = ("AGENDA_BACKLOG",)     # environment variables, the first that is set wins: the backlog folder,
    env_color = ("AGENDA_COLOR",)         # the default --color,
    env_format = ("AGENDA_FORMAT",)       # the default --format,
    env_who = ("AGENDA_WHO",)             # the default --who: the name a claim carries
    home_name = "AGENDA_HOME"             # how help names state_dir()
    errors = ()                           # the host's exception types that are usage or setup errors (exit 2)
    which = ("Which backlog: --dir PATH; else $AGENDA_BACKLOG; else, walking up from the current folder, the first "
             "folder\nholding a todo/todo.toml.")
    epilog = ("which backlog: --dir PATH, else $AGENDA_BACKLOG, else walking up from the current folder: the first "
              "todo/todo.toml.\nexit codes: 0 done; 1 `check` found problems or a mail wait timed out; 2 a usage error, or no backlog.")
    find_hint = ""                        # in "no backlog found: give --dir, <here>or make one": other ways to name one
    to_metavar = "PATH"                   # move --to
    to_help = "where: a backlog folder (the one holding todo.toml)"
    brief_file = "tools/AGENT_BRIEF.md"   # the agent brief `brief` appends, relative to the backlog's owner folder,
                                          # when the backlog's todo.toml names none ([brief] file)
    brief_skip = ()                       # lines of the agent brief starting with one of these are left out
    read_hint = "Read the sections named, not whole files."
    docs_cmd = None                       # a compiled regex: a command in a card's text that prints a document
    skip_dirs = frozenset({".git", "__pycache__", "node_modules", ".venv"})

    def named_backlog(self):
        """The backlog the host's own options name (tried after --dir and the environment), or None."""
        return None

    def backlog_in(self, folder):
        """The backlog a folder's own configuration names, asked of each folder on the walk up, or None."""
        return None

    def owner(self, root):
        """(key, folder) of what the backlog at `root` belongs to, or None: no key, the folder above it."""
        return None

    def move_target(self, to):
        """The backlog folder `move --to TO` names when TO is not itself a backlog folder, or None (the host may
        raise TodoError with a better message)."""
        return None

    def show_cmd(self, key, root, ident):
        """The command that shows card `ident` of the backlog `key` (or, without a key, the one at `root`)."""
        return f'{self.prog} show {ident} --dir "{root}"'

    def init_kind_cmd(self, key, root, kind, name):
        """The command that adds a kind to that backlog."""
        return f'{self.prog} init --dir "{root}" --kind {kind}="{name}"'

    def state_dir(self):
        """State outside Git and the default location of pre-upgrade records."""
        env = os.environ.get("AGENDA_HOME")
        if env:
            return os.path.abspath(env)
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
        return os.path.join(base, "agenda")

    def publication_home(self):
        """A stable default even when a sandbox redirects the local state directory."""
        if os.environ.get("AGENDA_HOME"):
            return self.state_dir()
        return os.path.join(os.path.expanduser("~"), ".config", "agenda")

    def doc_ref(self, name, section):
        """How to read the document `name` (as a card's text names it, `GUIDE.md`) when it is one of the host's own:
        a command or a path, or None to look for the file under the owner's folder."""
        return None

    def skip_dir(self, name):
        """Whether a folder is left out when a document is looked up by name."""
        return name in self.skip_dirs

    def brief_arguments(self, parser):
        """Add the host's own options to `brief` (an argparse parser); brief_extra() reads them."""

    def brief_extra(self, a, B, card, owner_dir):
        """What the host adds to the brief of `card`, from its options in `a`: {"writes": [more write-set paths,
        recorded and checked for overlap like --writes], "text": Markdown appended as the prompt's last section,
        with its own `## ` heading (what this agent may do beyond the agent brief)}. Either may be missing."""
        return {}


HOST = Host()


def set_host(host):
    """Run as part of `host` (a Host) from now on."""
    global HOST
    HOST = host


def _env(names):
    """(name, value) of the first of these environment variables that is set and not empty, else ("", "")."""
    for n in names:
        if os.environ.get(n):
            return n, os.environ[n]
    return "", ""


def today():
    return datetime.date.today().isoformat()


# --- files ----------------------------------------------------------------------------------------------------------

def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    return json.dumps(str(v).replace("\n", " "), ensure_ascii=False)


def split_sections(body):
    """[(heading or "", text)] in order; "" is any text before the first `## ` heading."""
    out, name, buf, fence = [], "", [], False
    for ln in body.split("\n"):
        if ln.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"^## (.+?)\s*$", ln)
        if m:
            out.append((name, "\n".join(buf).strip("\n")))
            name, buf = m.group(1), []
        else:
            buf.append(ln)
    out.append((name, "\n".join(buf).strip("\n")))
    return [(n, t) for n, t in out if n or t]


def join_sections(pairs):
    return "\n\n".join((f"## {n}\n\n{t}" if t else f"## {n}") if n else t for n, t in pairs).strip("\n")


# --- acceptance criteria and what was found of each ------------------------------------------------------------------
# The criteria are the top-level list items of the section (- * + or 1.), or its whole text when it has none. `done`
# asks a verdict of each and writes it as a task box: `- [x] text` met; `- [ ] text` with a sub-item `  - not met:
# why` or `  - not checked: why`. The text of a criterion is never changed.

CRITERIA = "Acceptance criteria"
PLACEHOLDER_CRITERIA = "(to write"          # what `new` writes when no criterion is given: there are none yet
VERDICTS = ("met", "not met", "not checked")
_ITEM_RE = re.compile(r"^([-*+]|\d+[.)])[ \t]+(?:\[([ xX])\][ \t]+)?(.*)$")
_VERDICT_RE = re.compile(r"^[ \t]+[-*+][ \t]+(not met|not checked):[ \t]*(.*)$", re.I)


class Criterion:
    """One acceptance criterion: its list marker, its first line and the lines under it, and its verdict (one of
    VERDICTS, or None) with the reason for one not met or not checked."""

    def __init__(self, marker, first, verdict=None, reason=""):
        self.marker, self.first, self.rest, self.verdict, self.reason = marker, first, [], verdict, reason

    @property
    def text(self):
        return "\n".join([self.first] + [ln.strip() for ln in self.rest if ln.strip()])

    def render(self):
        box = "[x]" if self.verdict == "met" else "[ ]" if self.verdict else ""
        out = [f"{self.marker} {box + ' ' if box else ''}{self.first}"]
        body = list(self.rest)
        tail = []
        while body and not body[-1].strip():
            tail.insert(0, body.pop())
        out += body
        if self.verdict in ("not met", "not checked"):
            out.append(f"  - {self.verdict}: {self.reason}")
        return out + tail


def criteria(text):
    """(lead, [Criterion]) of an Acceptance criteria section: the lines before the first item, and the items. A
    section with text but no item is one criterion; an empty one, or `new`'s placeholder, has none."""
    if not text.strip() or text.strip().startswith(PLACEHOLDER_CRITERIA):
        return [], []
    lines = text.split("\n")
    if not any(_ITEM_RE.match(ln) for ln in lines):
        c = Criterion("-", lines[0].strip())
        c.rest = ["  " + ln.strip() if ln.strip() else "" for ln in lines[1:]]
        return [], [c]
    lead, items = [], []
    for ln in lines:
        m = _ITEM_RE.match(ln)
        if m:
            box = (m.group(2) or "").lower()
            items.append(Criterion(m.group(1), m.group(3), "met" if box == "x" else None))
            items[-1].boxed = bool(m.group(2))
            continue
        v = _VERDICT_RE.match(ln)
        if items and v and items[-1].verdict is None:
            items[-1].verdict, items[-1].reason = v.group(1).lower(), v.group(2).strip()
        elif items:
            items[-1].rest.append(ln)
        else:
            lead.append(ln)
    return lead, items


def render_criteria(lead, items):
    return "\n".join(lead + [ln for c in items for ln in c.render()]).strip("\n")


def numbered_criteria(text):
    """The section as `show` prints it: each criterion numbered (1. [x] text), so a verdict can name it."""
    lead, items = criteria(text)
    if not items:
        return text
    out = list(lead)
    for n, c in enumerate(items, 1):
        lines = c.render()
        mark = c.marker
        out.append(f"{n}." + lines[0][len(mark):])
        out += lines[1:]
    return "\n".join(out).strip("\n")


def _verdict_args(a, count):
    """{number: (verdict, reason)} from done's --met, --unmet and --unchecked; raises on a number that is not a
    criterion, one given twice, or a reason missing."""
    out, problems = {}, []

    def put(n, verdict, reason=""):
        if n in out:
            problems.append(f"criterion {n} is given twice ({out[n][0]}, {verdict})")
        out[n] = (verdict, reason)
    rest = False
    for x in a.met:
        for part in str(x).replace(",", " ").split():
            if part.casefold() == "all":
                rest = True
            elif part.isdigit():
                put(int(part), "met")
            else:
                problems.append(f"--met {part!r}: criterion numbers (1 2 4), or all")
    for opt, verdict in (("unmet", "not met"), ("unchecked", "not checked")):
        for x in getattr(a, opt):
            num, sep, why = x.partition(":")
            if not num.strip().isdigit() or not sep or not why.strip():
                problems.append(f"--{opt} {x!r}: give the criterion's number and why, as \"3: needs the window\"")
                continue
            put(int(num), verdict, why.strip())
    bad = sorted(n for n in out if not 1 <= n <= count)
    if bad:
        problems.append(f"no criterion {', '.join(map(str, bad))}: the card has {count}")
    if problems:
        raise TodoError("\n".join(problems))
    if rest:
        for n in range(1, count + 1):
            out.setdefault(n, ("met", ""))
    return out


def judge_criteria(c, a):
    """Write done's verdicts into card c's criteria (in memory): gives the words for its Notes line ("3 met, 1 not
    checked"), or "" when it has no criteria. Raises, listing the criteria, when one has no verdict (unless the card
    is dropped)."""
    lead, items = criteria(c.section(CRITERIA))
    given = a.met or a.unmet or a.unchecked
    if not items:
        if given:
            raise TodoError(f"{c.id} has no acceptance criteria to give verdicts on: leave out --met, --unmet and "
                            "--unchecked")
        return ""
    for n, (verdict, reason) in _verdict_args(a, len(items)).items():
        items[n - 1].verdict, items[n - 1].reason = verdict, reason
    missing = [n for n, it in enumerate(items, 1) if it.verdict is None]
    if missing and not a.drop:
        listing = "\n".join(f"  {n}. {_clip(it.text.split(chr(10))[0], WIDTH - 6)}"
                            + ("" if it.verdict is None else f"   ({it.verdict})") for n, it in enumerate(items, 1))
        example = " ".join(str(n) for n in missing)
        raise TodoError(
            f"{c.id} has {len(items)} acceptance criteria; say of each whether it was met ({'criterion ' if len(missing) == 1 else 'criteria '}"
            f"{', '.join(map(str, missing))} not yet):\n{listing}\n"
            f"  `{HOST.name} done {c.id} --met {example} --note \"how it was verified\"` (--met all when every one was; "
            "--unmet \"N: why\" for one that was not; --unchecked \"N: why\" for one nobody checked)")
    c.set_section(CRITERIA, render_criteria(lead, items))
    counts = [(v, sum(it.verdict == v for it in items)) for v in VERDICTS]
    return ", ".join(f"{k} {v}" for v, k in counts if k)


class Item:
    """A card or an annotation: front matter (meta) and a Markdown body."""

    def __init__(self, path, meta, body=""):
        self.path, self.meta, self.body = path, dict(meta), body

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8-sig") as f:
            text = f.read().replace("\r\n", "\n")
        if not text.startswith(FENCE + "\n"):
            raise TodoError(f"{path}: no front matter (the file must start with a {FENCE} line)")
        end = text.find("\n" + FENCE + "\n", len(FENCE))
        if end < 0:
            end = text.find("\n" + FENCE, len(FENCE))
            if end < 0 or text[end + len(FENCE) + 1:].strip():
                raise TodoError(f"{path}: the front matter has no closing {FENCE} line")
        try:
            meta = tomllib.loads(text[len(FENCE) + 1:end])
        except tomllib.TOMLDecodeError as e:
            raise TodoError(f"{path}: front matter: {e}") from None
        return cls(path, meta, text[end + len(FENCE) + 2:].strip("\n"))

    def render(self, order):
        keys = [k for k in order if k in self.meta and self.meta[k] not in (None, "")
                and not (k in OMIT_EMPTY and self.meta[k] == [])]
        keys += sorted(k for k in self.meta if k not in order)
        text = FENCE + "\n" + "".join(f"{k} = {_val(self.meta[k])}\n" for k in keys) + FENCE + "\n"
        if self.body.strip():
            text += "\n" + self.body.strip("\n") + "\n"
        return text

    def save(self, order, text=None):
        if text is None:
            text = self.render(order)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def __getattr__(self, k):
        meta = self.__dict__.get("meta")
        if meta is None:
            raise AttributeError(k)
        defaults = {"name": "", "title": "", "kind": "", "priority": 3, "status": "open", "created": "", "started": "",
                    "done": "", "next": False, "size": "", "needs": "", "depends": [], "relates": [], "found": [],
                    "decisions": [], "accept_waiting": [],
                    "files": [], "author": "", "cards": [],
                    "pinned": False, "handoff": False}
        if k == "id":
            return meta.get("id", os.path.splitext(os.path.basename(self.path))[0])
        if k in defaults:
            v = meta.get(k, defaults[k])
            return str(v) if k in ("created", "started", "done") and v else v
        raise AttributeError(k)

    @property
    def open(self):
        """Unfinished cards retain their names and block dependent cards."""
        return card_filters.unfinished(self.status)

    @property
    def workable(self):
        """The card itself still has work for an agent."""
        return self.status in card_filters.WORKABLE

    def section(self, name):
        return dict(split_sections(self.body)).get(name, "")

    def set_section(self, name, text):
        pairs = split_sections(self.body)
        if any(n == name for n, _ in pairs):
            pairs = [(n, text if n == name else t) for n, t in pairs]
        else:
            pairs.append((name, text))
        self.body = join_sections(pairs)

    def add_note(self, text):
        old = self.section("Notes")
        self.set_section("Notes", (old + "\n\n" if old else "") + text)


def record_items(text):
    """The items of a record's section saying what it left open: each list item that begins a line, with the lines
    under it, and each paragraph or heading that is in none. Joined again they are the text."""
    items, blank = [], True
    for ln in text.split("\n"):
        if ln.strip() and (not items or re.match(r"^([-*+]|\d+[.)])\s", ln) or (blank and not ln[0].isspace())):
            items.append([])
        if items:
            items[-1].append(ln)
        blank = not ln.strip()
    return ["\n".join(i) for i in items]


def is_settled(item, settled=SETTLED):
    """Whether an item of that section has since been settled: its last sentence begins with the words `settled`
    ("... its own card. Settled by record 0036."). One that says so of a part only, in the middle of a sentence,
    is still open."""
    flat = re.sub(r"^([-*+]|\d+[.)])\s+", "", " ".join(item.split()))
    last = re.split(r"(?<=[.!?])[\"'*_`)\]]*\s+", flat)[-1].lstrip("*_`")        # "**Who exports.** Settled by ..."
    return last.casefold().startswith(settled.casefold())


class Record:
    """A decision record: its id, path, title, and the text of its section saying what it left open (`unsettled`:
    None when it has no such section, "" when the section is there and empty or says only "Nothing." or "None.":
    nothing was left open). `open` is that text less the items since settled (is_settled), and `closed` how many
    those are: `unsettled` is what the record says, `open` what is still to be decided."""

    def __init__(self, ident, path, title, unsettled, settled=SETTLED):
        self.id, self.path, self.title, self.unsettled = ident, path, title, unsettled
        items = record_items(unsettled or "")
        still = [i for i in items if not is_settled(i, settled)]
        self.closed = len(items) - len(still)
        self.open = unsettled if not self.closed else "\n".join(still).strip()

    @classmethod
    def load(cls, path, ident, heading=UNSETTLED, settled=SETTLED):
        with open(path, encoding="utf-8-sig") as f:
            text = f.read().replace("\r\n", "\n")
        title, buf, level, unsettled, fence = "", None, 0, None, False
        for ln in text.split("\n"):
            if ln.lstrip().startswith("```"):
                fence = not fence
            m = None if fence else re.match(r"^(#{1,6})\s+(.+?)\s*$", ln)
            if m and buf is not None and len(m.group(1)) <= level:
                unsettled, buf = "\n".join(buf).strip(), None       # the next heading of its level or higher
            if m and not title and len(m.group(1)) == 1:
                title = re.sub(rf"^{re.escape(ident)}\s*:\s*", "", m.group(2))
            if m and unsettled is None and buf is None and m.group(2).casefold() == heading.casefold():
                buf, level = [], len(m.group(1))
                continue
            if buf is not None:
                buf.append(ln)
        if buf is not None:
            unsettled = "\n".join(buf).strip()
        if unsettled is not None and unsettled.rstrip(".").casefold() in ("nothing", "none"):
            unsettled = ""                                         # a record may say so in a word
        record = cls(ident, path, title, unsettled, settled)
        record.body = text
        return record


# --- the backlog ----------------------------------------------------------------------------------------------------

def prepare(changes):
    """Validate every final record before reserving IDs, printing previews or writing files."""
    prepared = []
    for backlog, item, order in changes:
        text = item.render(order)
        if backlog.policy:
            backlog.policy.require(os.path.basename(item.path), text)
        prepared.append((item, order, text))
    return prepared


def publish(changes, book=None, dry_run=False):
    prepared = prepare(changes)
    if not dry_run:
        if book:
            book.reserve()
        for item, order, text in prepared:
            item.save(order, text)


def exception_problem(depends, accepted):
    """Exceptions annotate existing edges. Never remove an edge from an older picker's graph."""
    if not isinstance(accepted, list) or not all(isinstance(i, str) for i in accepted):
        return "accept_waiting must be a list of local prerequisites"
    if len(set(accepted)) != len(accepted):
        return "accept_waiting contains a duplicate prerequisite"
    if not isinstance(depends, list) or not all(isinstance(i, str) for i in depends):
        return "depends must be a list of local prerequisites"
    for ident in accepted:
        if depends.count(ident) != 1:
            return f"accept_waiting requires {ident} exactly once in depends"


class Backlog:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        path = os.path.join(self.root, SETTINGS)
        try:
            with open(path, "rb") as f:
                s = tomllib.load(f)
        except FileNotFoundError:
            raise TodoError(f"no backlog at {self.root} (no {SETTINGS}): `{HOST.prog} init` makes one") from None
        except tomllib.TOMLDecodeError as e:
            raise TodoError(f"{path}: {e}") from None
        self.policy = publication.load(s, HOST.publication_home()) if "publication" in s else None
        self.collections, self.searches = {}, {}
        if "collections" in s or "searches" in s:
            from . import project_searches
            try:
                self.collections, self.searches = project_searches.load(s)
            except ValueError as exc:
                raise TodoError(f"{SETTINGS}: {exc}") from None
        self.vocabulary_settings = s.get("vocabulary", {})
        self.vocabularies = {}
        if "vocabulary" in s:
            from . import vocabulary
            try:
                self.vocabularies = vocabulary.load(self.vocabulary_settings)
            except ValueError as exc:
                raise TodoError(f"{SETTINGS}: {exc}") from None
        self.name = s.get("name", "")
        self.kinds = {k: (v if isinstance(v, dict) else {"name": str(v)}) for k, v in s.get("kinds", {}).items()}
        self.priorities = {int(k): v for k, v in s.get("priorities", {}).items()} or dict(DEFAULT_PRIORITIES)
        self.default_priority = int(s.get("default_priority", 3))
        brief = s.get("brief", {})
        self.brief_file = brief.get("file", "") if isinstance(brief, dict) else None   # "": the host's default
        if not isinstance(self.brief_file, str) or os.path.isabs(self.brief_file):
            raise TodoError(f"{path}: [brief] file must be a path relative to the folder above the backlog "
                            '(file = "docs/AGENT_BRIEF.md")')
        dec = s.get("decisions")
        self.decisions_path, self.unsettled, self.settled = None, UNSETTLED, SETTLED   # None: no table, the feature off
        if dec is not None:
            bad = [k for k in dec if k not in ("path", "unsettled", "settled")] if isinstance(dec, dict) else []
            if (not isinstance(dec, dict) or not isinstance(dec.get("path"), str) or not dec["path"]
                    or not isinstance(dec.get("unsettled", ""), str) or not isinstance(dec.get("settled", ""), str)
                    or bad):
                raise TodoError(f"{path}: [decisions] takes path, the folder of the decision records relative to the "
                                'backlog (path = "../docs/decisions"), unsettled, the heading of what a record '
                                f'left open (default "{UNSETTLED}"), and settled, the words that begin the last '
                                f'sentence of a line since settled (default "{SETTLED}")'
                                + (f"; not {', '.join(bad)}" if bad else ""))
            self.decisions_path = dec["path"]
            self.unsettled = dec.get("unsettled") or UNSETTLED
            self.settled = dec.get("settled") or SETTLED
        self._records = None   # read when asked for: records()
        self.key = ""          # the key naming it, when a command needs one (move: backlog_key)
        self.cards, self.notes, self.problems = {}, {}, []
        self.office_dependencies = None
        self._checkout = self._claims = self._git_of = None   # found when asked for: checkout_of(), live_claims(), git_of()
        for p in sorted(glob.glob(os.path.join(self.root, "*.md"))):
            if not ID_RE.match(os.path.splitext(os.path.basename(p))[0]):
                continue          # a README.md or the like beside the cards
            try:
                it = Item.load(p)
            except TodoError as e:
                self.problems.append(str(e))
                continue
            self.cards[it.id] = it
        for p in sorted(glob.glob(os.path.join(self.root, "notes", "N-*.md"))):
            try:
                it = Item.load(p)
            except TodoError as e:
                self.problems.append(str(e))
                continue
            self.notes[it.id] = it

    # --- settings -------------------------------------------------------------------------------------------------
    def save_settings(self):
        lines = [f"# The backlog's settings ({HOST.prog}; {HOST.doc}). Cards are the <ID>.md files beside it.",
                 f"name = {_val(self.name)}", f"default_priority = {self.default_priority}", "",
                 f"[priorities]               # 1 is the most urgent; `{HOST.name} pick` takes the lowest number first"]
        lines += [f'{k} = {_val(v)}' for k, v in sorted(self.priorities.items())]
        lines += ["", f"[kinds]                    # the id prefixes; agent = false: `{HOST.name} pick` never offers them"]
        for k, v in self.kinds.items():
            fields = ", ".join(f"{kk} = {_val(vv)}" for kk, vv in v.items())
            lines.append(f"{k} = {{ {fields} }}")
        if self.policy:
            lines += ["", "[publication]", f"scope = {_val(self.policy.scope)}"]
        if self.brief_file:
            lines += ["", f"[brief]                    # `{HOST.name} brief`: the agent brief it appends, relative to "
                      "the folder above the backlog", f"file = {_val(self.brief_file)}"]
        if self.decisions_path is not None:
            lines += ["", "[decisions]                # the decision records cards name (`decisions`), relative to "
                      "the backlog", f"path = {_val(self.decisions_path)}"]
            if self.unsettled != UNSETTLED:
                lines.append(f"unsettled = {_val(self.unsettled)}")
            if self.settled != SETTLED:
                lines.append(f"settled = {_val(self.settled)}")
        if self.vocabulary_settings:
            from . import vocabulary
            lines.extend(vocabulary.settings(self.vocabulary_settings))
        for name, group in self.collections.items():
            lines += ["", f"[collections.{name}]", f"type = {_val(group.kind)}", f"ids = {_val(group.ids)}"]
        if self.searches:
            lines += ["", "[searches]"]
            for key, text in self.searches.items():
                lines.append(f"{key.removeprefix('project.')} = {json.dumps(text, ensure_ascii=False)}")
        with open(os.path.join(self.root, SETTINGS), "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")

    # --- decision records -----------------------------------------------------------------------------------------
    def decisions_dir(self):
        """The folder of the decision records, or None when todo.toml has no [decisions] table."""
        if self.decisions_path is None:
            return None
        return os.path.normpath(os.path.join(self.root, self.decisions_path))

    def records(self):
        """{id: Record} of the decision records, by id ({} with no [decisions] table or no folder); read once. Two
        files with one id: the first by name is kept, and record_problems() says so."""
        if self._records is None:
            self._records, self._record_problems = {}, []
            folder = self.decisions_dir()
            if folder is not None and not os.path.isdir(folder):
                self._record_problems.append(f"{SETTINGS} [decisions] path {self.decisions_path!r}: {folder} is not "
                                             "a folder")
            for p in sorted(glob.glob(os.path.join(folder, "*.md"))) if folder and os.path.isdir(folder) else ():
                m = RECORD_RE.match(os.path.basename(p))
                if not m:
                    continue          # a README.md or the like beside the records
                if m.group(1) in self._records:
                    self._record_problems.append(f"decision records {os.path.basename(self._records[m.group(1)].path)} "
                                                 f"and {os.path.basename(p)} have one id, {m.group(1)}")
                    continue
                try:
                    self._records[m.group(1)] = Record.load(p, m.group(1), self.unsettled, self.settled)
                except (OSError, UnicodeDecodeError) as e:
                    self._record_problems.append(f"{p}: {e}")
        return self._records

    def record_problems(self):
        self.records()
        return list(self._record_problems)

    def record_path(self, rec):
        """A record's path as printed: relative to the folder the backlog belongs to, / separators."""
        return os.path.relpath(rec.path, backlog_owner(self.root)[1]).replace("\\", "/")

    def card_records(self, c):
        """[(id, Record or None)] for the records card `c` names, in its order (None: no such record)."""
        recs = self.records()
        return [(r, recs.get(r)) for r in c.decisions if isinstance(r, str)]

    def records_in_text(self, c):
        """The decision records card c's title and text name (a number that is a record's id, not in a date) that its
        decisions field does not, in order. [] with no [decisions] table."""
        recs = self.records() if self.decisions_path is not None else {}
        if not recs:
            return []
        text = re.sub(re.escape(FOREIGN_RECORDS) + r"[^\n]*", "", c.title + "\n" + c.body)
        dates = [m.span() for m in DATE_RE.finditer(text)]
        out = []
        for m in _RECORD_NUM.finditer(text):
            r = m.group(1)
            if r in recs and r not in c.decisions and r not in out and not any(a <= m.start() < b for a, b in dates):
                out.append(r)
        return out

    def decision_problems(self, ids):
        """What is wrong with naming these record ids on a card ([] when nothing is)."""
        if not ids:
            return []
        if self.decisions_path is None:
            return [f"decisions names {', '.join(ids)}, but {SETTINGS} has no [decisions] table saying where the "
                    "records are"]
        recs = self.records()
        return [f"decisions names {r}, which is not a record in {self.decisions_dir()}" for r in ids if r not in recs]

    # --- lookups --------------------------------------------------------------------------------------------------
    def get(self, ident):
        it = self.cards.get(ident) or self.notes.get(ident)
        if it is None:
            raise TodoError(f"no card or annotation {ident!r} in {self.root} (`{HOST.name} list --all` lists them)")
        return it

    def private_dependencies(self, c):
        return (self.office_dependencies or {}).get(c.id, [])

    def private_blockers(self, c):
        return [row["target"] for row in self.private_dependencies(c) if row["state"] != "satisfied"]

    def exception_error(self, c):
        if problem := exception_problem(c.depends, c.accept_waiting):
            return problem
        # Include strict links in the return path, even through closed cards.
        seen = set()
        stack = list(c.accept_waiting)
        while stack:
            ident = stack.pop()
            if ident == c.id:
                return f"dependency cycle through {c.id}"
            if ident in seen:
                continue
            seen.add(ident)
            other = self.cards.get(ident)
            if other and isinstance(other.depends, list):
                stack.extend(i for i in other.depends if isinstance(i, str))

    def accepts_implementation(self, c, target):
        if not target or target.id not in c.accept_waiting or self.exception_error(c):
            return False
        return target.status == "done" or (target.status == "waiting" and not next(waiting_problems(target), None))

    def local_blockers(self, c):
        if problem := exception_problem(c.depends, c.accept_waiting):
            raise TodoError(f"{c.id}: {problem}")
        blocked = []
        for ident in c.depends:
            target = self.cards.get(ident)
            if ident in c.accept_waiting:
                if not self.accepts_implementation(c, target):
                    blocked.append(ident)
            elif (target and target.open) or (not target and c.accept_waiting):
                blocked.append(ident)
        return blocked

    @cached_property
    def risks(self):
        """Derive warnings once per reader snapshot, following started work past completed cards."""
        broken = []
        for card in self.cards.values():
            if card.accept_waiting:
                broken.extend((card.id, i) for i in self.local_blockers(card) if i in card.accept_waiting)
        if not broken:
            return {}
        started = {c.id for c in self.cards.values() if c.status in ("active", "waiting", "done")
                   or (c.status == "open" and (c.started or taken(self, c)))}
        consumers = defaultdict(list)
        for ident in started:
            for dep in self.cards[ident].depends:
                consumers[dep].append(ident)
        risk = defaultdict(set)
        while broken:
            ident, source = broken.pop()
            if ident in started and source not in risk[ident]:
                risk[ident].add(source)
                broken.extend((other, source) for other in consumers[ident])
        return {ident: sorted(sources) for ident, sources in risk.items()}

    def at_risk(self, c):
        return self.risks.get(c.id, [])

    def blocked(self, c):
        return self.local_blockers(c) + self.private_blockers(c)

    def waiting_on(self, c):
        return [i for i in self.local_blockers(c) if i in self.cards and self.cards[i].status == "waiting"]

    def pending_check(self, c):
        return c.status == "waiting" or bool(self.waiting_on(c))

    def claim_barrier(self, c):
        if self.pending_check(c):
            return "pending a human check"
        # An exception only grants access once the whole set of prerequisites is satisfied.
        if c.accept_waiting and (blocked := self.local_blockers(c)):
            return "blocked by " + ", ".join(blocked)
        return ""

    def marked_next(self, c):
        return c.next and c.workable and not self.claim_barrier(c)

    def related(self, c):
        """[(card, how)] for every card linked to `c`, either way."""
        links = related_cards({key: card.meta for key, card in self.cards.items()}, c.id)
        return [(self.cards[i], how) for i, how in links[c.id].items()]

    def notes_for(self, ident):
        return [n for n in self.notes.values() if ident in n.cards]

    def agent_kind(self, kind):
        return self.kinds.get(kind, {}).get("agent", True)

    @staticmethod
    def sort_key(c):
        m = ID_RE.match(c.id)
        return (int(c.priority), c.created or "9999", m.group(1) if m else c.id, int(m.group(2)) if m else 0)

    def card_path(self, ident):
        return os.path.join(self.root, f"{ident}.md")

    def note_path(self, ident):
        return os.path.join(self.root, "notes", f"{ident}.md")

    # --- validation -----------------------------------------------------------------------------------------------
    def check(self, reader=None):
        out = list(self.problems)
        if self.collections or self.searches:
            from . import project_searches
            out.extend(project_searches.problems(self, reader))
        for i, c in self.cards.items():
            where = os.path.relpath(c.path, self.root)
            if c.meta.get("id") != os.path.splitext(os.path.basename(c.path))[0]:
                out.append(f"{where}: id {c.meta.get('id')!r} does not match the file name")
            m = ID_RE.match(i)
            if not c.title:
                out.append(f"{where}: no title")
            if not m or c.kind != m.group(1):
                out.append(f"{where}: kind {c.kind!r} does not match the id")
            if c.kind not in self.kinds:
                out.append(f"{where}: kind {c.kind!r} is not in {SETTINGS} [kinds]")
            if not isinstance(c.priority, int) or c.priority not in self.priorities:
                out.append(f"{where}: priority {c.priority!r} is not one of {sorted(self.priorities)}")
            if c.status not in STATUSES:
                out.append(f"{where}: status {c.status!r} is not one of {', '.join(STATUSES)}")
            for k in ("created", "started", "done"):
                if c.meta.get(k) and not DATE_RE.fullmatch(str(c.meta[k])):
                    out.append(f"{where}: {k} {c.meta[k]!r} is not YYYY-MM-DD")
            if not c.created:
                out.append(f"{where}: no created date")
            if c.status in STATUSES and not c.open and not c.done:
                out.append(f"{where}: {c.status} but no done date")
            if c.status == "waiting":
                out.extend(f"{where}: {problem}" for problem in waiting_problems(c))
            if c.status == "active" and not c.started:
                out.append(f"{where}: active but no started date")
            if problem := self.exception_error(c):
                out.append(f"{where}: {problem}")
            for k in ("depends", "relates", "found"):
                links = getattr(c, k)
                if not isinstance(links, list) or not all(isinstance(r, str) for r in links):
                    if k != "depends":
                        out.append(f"{where}: {k} must be a list of local card IDs")
                    continue
                for r in links:
                    if r not in self.cards:
                        out.append(f"{where}: {k} names {r}, which is not a card")
                    elif r == i:
                        out.append(f"{where}: {k} names the card itself")
            ds = c.meta.get("decisions", [])
            if not isinstance(ds, list) or not all(isinstance(x, str) for x in ds):
                out.append(f"{where}: decisions must be a list of decision record ids (texts), not {ds!r}")
            else:
                out += [f"{where}: {p}" for p in self.decision_problems(ds)]
                unnamed = self.records_in_text(c) if c.open else []
                if unnamed:
                    out.append(f"{where}: its text names decision record{'s' if len(unnamed) > 1 else ''} "
                               f"{', '.join(unnamed)}, which its decisions field does not: `{HOST.name} edit {i} "
                               f"--add decisions={','.join(unnamed)}`")
            if c.needs and c.needs not in NEEDS:
                out.append(f"{where}: needs {c.needs!r} is not one of {', '.join(NEEDS)}")
            if c.name not in ("", None) and not (isinstance(c.name, str) and NAME_RE.fullmatch(c.name)):
                out.append(f"{where}: name {c.name!r} is not {NAME_FORM}")
            for k in c.meta:
                if k not in CARD_FIELDS:
                    out.append(f"{where}: unknown field {k!r} (fields: {', '.join(CARD_FIELDS)})")
        if self.decisions_path is not None:
            out += self.record_problems()
        named = {}
        for i, c in self.cards.items():
            if c.open and isinstance(c.name, str) and c.name:
                named.setdefault(c.name, []).append(i)
        for name, ids in named.items():
            if len(ids) > 1:
                out.append(f"name {name!r} is had by {len(ids)} open cards: {', '.join(ids)}")
        for n in self.notes.values():
            where = os.path.relpath(n.path, self.root)
            if not n.title:
                out.append(f"{where}: no title")
            for r in n.cards:
                if r not in self.cards:
                    out.append(f"{where}: names {r}, which is not a card")
            for k in n.meta:
                if k not in NOTE_FIELDS:
                    out.append(f"{where}: unknown field {k!r} (fields: {', '.join(NOTE_FIELDS)})")
        return out


def find_root(dir_=None, start=None, must_exist=True):
    """The backlog folder: --dir, else the environment (HOST.env_backlog), else the one the host's options name, else
    walking up from `start` (the current folder): the first folder whose configuration names one (the host's) or
    that holds a todo/todo.toml."""
    if dir_:
        root = os.path.abspath(dir_)
    elif _env(HOST.env_backlog)[1]:
        root = os.path.abspath(_env(HOST.env_backlog)[1])
    elif named := HOST.named_backlog():
        root = named
    else:
        d, root = os.path.abspath(start or os.getcwd()), None
        while True:
            root = HOST.backlog_in(d)
            if root:
                break
            if os.path.isfile(os.path.join(d, "todo", SETTINGS)):
                root = os.path.join(d, "todo")
                break
            if os.path.dirname(d) == d:
                break
            d = os.path.dirname(d)
        if root is None:
            raise TodoError(f"no backlog found at or above {start or os.getcwd()}: give --dir, {HOST.find_hint}"
                            f"or make one (`{HOST.prog} init`)")
    if must_exist and not os.path.isfile(os.path.join(root, SETTINGS)):
        raise TodoError(f"no backlog at {root} (no {SETTINGS}): `{HOST.prog} init` makes one")
    return root


# --- printing -------------------------------------------------------------------------------------------------------
# How list, next, show, notes and pick print (--color, --format; main sets both). With colour off the painter returns
# its text unchanged, so the plain output is byte for byte what it was before colour existed: agents read it.

COLORS = ("auto", "always", "never")
FORMATS = ("table", "wide", "markdown", "json")
_SGR = {"bold": "1", "dim": "2", "underline": "4", "red": "31", "green": "32", "yellow": "33", "magenta": "35",
        "cyan": "36", "white": "97", "orange": "38;5;208"}
PRIORITY_STYLE = {1: ("red", "bold"), 2: ("yellow",), 4: ("dim",), 5: ("dim",)}
# What the painter picks out of a line of text: `code`, **bold**, a date, a word that may be a card or annotation id
_INLINE = re.compile(r"(`[^`\n]+`)|(\*\*[^*\n]+\*\*)|((?<![\w-])\d{4}-\d{2}-\d{2}(?![\w-]))|((?<![\w-])[A-Z]+-\d+(?![\w-]))")
_HEADING = re.compile(r"#{1,6} ")
RULES = set("-=─═")   # a line of only these is a separator (the colour and plain outputs draw them differently)


class Painter:
    """Paints text with ANSI escapes when on, and returns it unchanged when off. Every style a piece of text gets is
    applied to that piece alone (never nested), so a painted span inside a bold title leaves the title bold after it."""

    def __init__(self, on=False):
        self.on = on
        self.ids = set()        # the backlog's card and annotation ids, which inline() picks out of text

    def __call__(self, text, *styles):
        if not self.on or not styles or not text:
            return text
        return f"\x1b[{';'.join(_SGR[s] for s in styles)}m{text}\x1b[0m"

    def pad(self, text, width, *styles):
        """f'{text:<width}' with only the text painted."""
        return self(text, *styles) + " " * max(0, width - len(text))

    def width(self):
        """The terminal's width, at most the 118 columns card text is wrapped at."""
        import shutil
        return min(WIDTH, shutil.get_terminal_size((WIDTH, 24)).columns)

    def rule(self, char="─"):
        """A solid line across the terminal (dim)."""
        return self(char * self.width(), "dim")

    def sep(self, plain):
        """A separator line: as given when colour is off (agents read it), a solid line across the terminal when on."""
        return plain if not self.on else self.rule("═" if plain.startswith("=") else "─")

    def inline(self, text, *base):
        """A line of prose: `code` orange, **bold** bold, dates underlined, the backlog's ids cyan; the rest in base."""
        if not self.on:
            return text
        out, pos = [], 0
        for m in _INLINE.finditer(text):
            s = m.group(0)
            if m.group(4) and s not in self.ids:
                continue
            out.append(self(text[pos:m.start()], *base))
            if m.group(1):
                out.append(self(s, "orange"))
            elif m.group(2):
                out.append(self("**", "dim") + self(s[2:-2], *base, "bold") + self("**", "dim"))
            elif m.group(3):
                out.append(self(s, *base, "underline"))
            else:
                out.append(self(s, *[b for b in base if b != "dim"], "cyan"))
            pos = m.end()
        out.append(self(text[pos:], *base))
        return "".join(out)

    def heading(self, line):
        """`## Title` as `## ═══ Title ════...` across the text width (`###` and deeper with ─): the title bold cyan,
        the rule cyan, so a section's start stands out from the text around it."""
        hashes, _, title = line.partition(" ")
        char = "═" if len(hashes) <= 2 else "─"
        fill = max(3, self.width() - len(hashes) - len(title) - 6)
        return (self(f"{hashes} ", "dim") + self(char * 3 + " ", "cyan") + self(title, "bold", "cyan")
                + self(" " + char * fill, "cyan"))

    def body(self, text):
        """A Markdown body: headings drawn by heading(), fenced code blocks white, the rest through inline()."""
        if not self.on:
            return text
        out, fence = [], False
        for ln in text.split("\n"):
            if ln.lstrip().startswith("```"):
                fence = not fence
                out.append(self(ln, "white"))
            elif fence:
                out.append(self(ln, "white"))
            elif _HEADING.match(ln):
                out.append(self.heading(ln))
            else:
                out.append(self.inline(ln))
        return "\n".join(out)


P = Painter()          # replaced by main(); off for every other caller (done, edit, ...)
FMT = "table"


def color_wanted(choice, stream=None):
    """--color: always, never, or auto (a terminal, NO_COLOR unset, TERM not dumb)."""
    stream = stream or sys.stdout
    if choice != "auto":
        return choice == "always"
    return (hasattr(stream, "isatty") and stream.isatty() and not os.environ.get("NO_COLOR")
            and os.environ.get("TERM") != "dumb")


def _windows_ansi():
    """Turn on a Windows console's virtual-terminal mode so it reads ANSI colours (Windows 10 and later)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)
    except (OSError, AttributeError):
        pass


def _clip(s, n):
    return s if FMT == "wide" or len(s) <= n else s[:n - 3] + "..."


def _marks(B, c):
    mark = {"waiting": "w", "done": "x", "dropped": "-", "moved": ">"}.get(c.status) or ("~" if taken(B, c) else "*" if c.next
                                                                         else " ")
    return mark + ("b" if c.open and B.blocked(c) else " ")


def id_label(c):
    """The id, and the card's name beside it when it has one: `T-12 export-csv`."""
    return f"{c.id} {c.name}" if c.name else c.id


def id_width(cs):
    """The width of the id column for these cards: 7, as it always was, or wider to fit the longest id and name."""
    return max([7] + [len(id_label(c)) + 1 for c in cs if c.name])


def one_line(B, c, w=7):
    """One card on a line; w is the id column's width (`id_width` of the cards printed together)."""
    mark = _marks(B, c)
    head = f"{id_label(c):<{w}}{mark} P{c.priority}  {c.created or '?':10s}  {c.size or '':<6}"
    title = _clip(c.title, WIDTH - len(head))
    if not P.on:
        return head + title
    shut = not c.open
    m0 = {"w": P("w", "yellow", "bold"), "*": P("*", "cyan", "bold"), "~": P("~", "yellow", "bold"), "x": P("x", "green"), "-": P("-", "dim"), ">": P(">", "dim")}.get(mark[0], mark[0])
    m1 = P("b", "magenta") if mark[1] == "b" else mark[1]
    created = c.created or "?"
    ident = (P(c.id, "dim" if shut else "bold") + (" " + P(str(c.name), "cyan") if c.name else "")
             + " " * max(0, w - len(id_label(c))))
    return (ident + m0 + m1 + " "
            + P(f"P{c.priority}", *(() if shut else PRIORITY_STYLE.get(c.priority, ()))) + "  "
            + P.pad(created, 10, "dim", *(("underline",) if created != "?" else ())) + "  "
            + P(f"{c.size or '':<6}", "dim") + P.inline(title, *(("dim",) if shut else ())))


def fields_line(B, c):
    bits = [f"kind {c.kind} ({B.kinds.get(c.kind, {}).get('name', '?')})",
            f"priority {c.priority} ({B.priorities.get(c.priority, '?')})", c.status]
    if c.size:
        bits.append(f"size {c.size}")
    if c.needs:
        bits.append(f"needs {c.needs}")
    bits.append(f"created {c.created or '?'}")
    if c.started:
        bits.append(f"started {c.started}")
    if c.done:
        bits.append(f"done {c.done}")
    if c.next:
        bits.append("NEXT")
    if not P.on:
        return " · ".join(bits)
    def paint(b):
        if b == "NEXT":
            return P(b, "cyan", "bold")
        if b.startswith("priority "):
            return P(b, *PRIORITY_STYLE.get(c.priority, ("dim",)))
        return P(b, *{"done": ("green",), "dropped": ("dim",), "open": ()}.get(b, ("dim",))) \
            if b in STATUSES else P.inline(b, "dim")
    return P(" · ", "dim").join(paint(b) for b in bits)


def _label(text):
    """`label: rest` with the label dim."""
    k, sep, rest = text.partition(": ")
    return P(k + ":", "dim") + " " + rest if sep and P.on else text


def show_note(n, out):
    pin = "  [pinned]" if n.pinned else ""
    by = f"  by {n.author}" if n.author else ""
    out.append(f"{P(n.id, 'bold')}  {P(n.created, 'dim', 'underline')}  {P.inline(n.title, 'bold')}{P(pin, 'yellow')}"
               f"{P(by, 'dim')}")
    if n.cards:
        out.append(_label(f"cards: {', '.join(n.cards)}"))
    if n.body:
        out.append("")
        out.append(P.body(n.body))


def dependency_lines(B, c):
    lines = [f"Private dependency {row['target']}: {row['state']} ({row['reason']})"
             for row in B.private_dependencies(c)]
    if c.accept_waiting:
        lines.append("Accepts while awaiting a human check: " + ", ".join(c.accept_waiting))
    if risk := B.at_risk(c):
        lines.append("Work at risk from: " + ", ".join(risk))
    return lines


def show_card(B, c, brief=False, skip_notes=(), git=None):
    name = f" {P(str(c.name), 'cyan')}" if c.name else ""
    out = [f"{P(c.id, 'bold')}{name}  {P.inline(c.title, 'bold')}", fields_line(B, c)]
    out.extend(dependency_lines(B, c))
    blocked = B.local_blockers(c)
    if c.depends:
        label = "BLOCKED by" if c.accept_waiting else "BLOCKED by open"
        out.append(_label(f"depends on: {', '.join(c.depends)}")
                   + (P(f"   ({label} {', '.join(blocked)})", "magenta") if blocked else ""))
    if waiting := B.waiting_on(c):
        out.append(_label("awaiting human check: " + ", ".join(waiting)))
    if c.relates:
        out.append(_label(f"relates to: {', '.join(c.relates)}"))
    if c.found:
        out.append(_label(f"found while working on: {', '.join(c.found)}"))
    if c.decisions:
        out.append(_label(f"decisions: {', '.join(map(str, c.decisions))}"))
    if c.files:
        out.append(_label(f"files: {', '.join(c.files)}"))
    for e in live_claims(B):
        if e["card"] == c.id:
            out.append(_label(f"claimed: {claim_desc(B, e)}"
                              + (f"; writes: {', '.join(e['writes'])}" if e.get("writes") else "")))
            if obs := observed_claim(B, e).get("observed"):
                out.append(_label("  branch: " + branch_claims.summary(obs)))
                for group in branch_claims.GROUPS:
                    if obs[group]:
                        out.append(_label(f"  {group}: {', '.join(obs[group])}"))
    out.append(_label(f"file: {c.path}"))
    stale = stale_line(git, c) if c.open else None
    if stale:
        out.append(P(stale, "yellow"))
    if git and c.open and c.decisions:
        from .decision_drift import compare
        report = compare(git, [c])[c.id]
        if report.changes:
            out.append(P(f"Decision changes since {report.base[:7]}: {report.summary()} "
                         f"(`{HOST.name} stale --diff {c.id}`)", "yellow"))
    out.append("")
    if brief:
        desc = (c.section("Description") or c.body).split("\n\n")[0].split("\n")
        out += [P.inline(ln) for ln in desc[:12]]
        if len(desc) > 12:
            out.append(P(f"  ... ({len(desc) - 12} more lines: {HOST.name} show {c.id})", "dim"))
        if c.status == "waiting":
            out += ["", "Human check:", P.body(c.section(HUMAN_CHECK))]
        acc = c.section(CRITERIA)
        if acc:
            out += ["", P.heading("## Acceptance criteria") if P.on else "Acceptance criteria:",
                    P.body(numbered_criteria(acc))]
    else:
        pairs = [(n, numbered_criteria(t) if n == CRITERIA else t) for n, t in split_sections(c.body)]
        out.append(P.body(join_sections(pairs)))
    rel = B.related(c)
    if rel:
        w = id_width([r for r, _ in rel])
        out += ["", P("related cards:", "bold")] + [f"  {one_line(B, r, w)}   {P(f'({how})', 'dim')}"
                                                   for r, how in rel]
    if c.decisions:
        out += ["", P("decision records:", "bold")] + record_lines(B, B.card_records(c))
    notes = [n for n in B.notes_for(c.id) if n.id not in skip_notes]
    for n in notes:
        out += ["", P.sep("-" * 40)]
        if n.handoff:
            # A handoff names every card of its session, so in full it would repeat under each one: a pointer
            pin = "  [pinned]" if n.pinned else ""
            out.append(f"{P('handoff:', 'bold')} {P(n.id, 'bold')}  {P(n.created, 'dim', 'underline')}  "
                       f"{P.inline(n.title)}{P(pin, 'yellow')}   "
                       + P(f"(`{HOST.name} show {n.id}` prints it" + (f"; `{HOST.name} next` shows it first)" if n.pinned else ")"),
                           "dim"))
            continue
        out.append(P("annotation:", "bold"))
        show_note(n, out)
    return "\n".join(out)


def unsettled_word(B, rec):
    """What a record left open, in a word when there is no text: the section is missing, or there and empty."""
    if rec.unsettled is None:
        return f'(not written: the record has no "{B.unsettled}" section)'
    return rec.unsettled or "(nothing was left open)"


def since_settled(rec):
    """A word for the lines `decisions --open` leaves out of a record, or nothing when it leaves none out."""
    return f"({rec.closed} more since settled, not shown)" if rec.closed else ""


def record_lines(B, pairs, counts=None, still=False):
    """Decision records as `show` and `decisions` print them: the id, how many open cards name it (counts given),
    the title, the path, then what it left open; with still, only what is still open of that. pairs: [(id, Record
    or None)]."""
    out = []
    w = max([4] + [len(i) for i, _ in pairs]) + 2
    for ident, rec in pairs:
        n = f"{counts.get(ident, 0):>3} open card(s)  " if counts is not None else ""
        if rec is None:
            where = (f"no such record in {B.decisions_dir()}" if B.decisions_path is not None
                     else f"no [decisions] table in {SETTINGS} says where records are")
            out.append(f"  {P.pad(ident, w, 'bold')}{P(f'({where})', 'magenta')}")
            continue
        out.append(f"  {P.pad(ident, w, 'bold')}{P(n, 'dim')}{P.inline(rec.title, 'bold')}")
        pad = " " * (w + 2 + len(n))
        out.append(pad + P(B.record_path(rec), "dim"))
        text = rec.open if still and rec.open else unsettled_word(B, rec)
        if rec.unsettled:
            out.append(pad + P(f"{B.unsettled.lower()}:", "dim"))
            out += [(pad + "  " + P.inline(ln)).rstrip() for ln in text.split("\n")]
            if still and rec.closed:
                out.append(pad + "  " + P(since_settled(rec), "dim"))
        else:
            out.append(pad + P(f"{B.unsettled.lower()}: {text}", "dim"))
    return out


# --- the other formats: json (for scripts) and markdown (to paste) ------------------------------------------------------

def card_json(B, c, records=False):
    """A card as JSON: its front-matter fields (as in the card file, defaults filled), body, path, blockers and
    the live claims on it (this machine's); with records, the decision records it names (record_json)."""
    claims = [observed_claim(B, e) for e in live_claims(B) if e["card"] == c.id]
    out = {**{k: getattr(c, k) for k in CARD_FIELDS}, "blocked_by": B.blocked(c), "claims": claims,
           "criteria": [{"n": n, "text": it.text, "verdict": it.verdict, "reason": it.reason}
                        for n, it in enumerate(criteria(c.section(CRITERIA))[1], 1)],
           "path": c.path, "body": c.body}
    if not c.accept_waiting:
        out.pop("accept_waiting")
    if risk := B.at_risk(c):
        out["at_risk"] = risk
    if c.status == "waiting":
        out["human_check"] = c.section(HUMAN_CHECK)
    if waiting := B.waiting_on(c):
        out["waiting_on"] = waiting
    if B.office_dependencies is not None:
        out["office_dependencies"] = B.private_dependencies(c)
    if records:
        out["records"] = [record_json(i, r) for i, r in B.card_records(c)]
    return out


def record_json(ident, rec, cards=None):
    """A decision record as JSON: unsettled is null when the record has no such section, "" when it is empty; open
    is unsettled less the lines since settled; found is false (and the rest empty) when there is no such record;
    cards: the open cards naming it, when given."""
    out = {"id": ident, "found": rec is not None, "title": rec.title if rec else "", "path": rec.path if rec else "",
           "unsettled": rec.unsettled if rec else None, "open": rec.open if rec else None}
    if cards is not None:
        out["cards"] = cards
    return out


def note_json(n):
    return {**{k: getattr(n, k) for k in NOTE_FIELDS}, "path": n.path, "body": n.body}


def item_json(B, item, reader=None, node=None):
    """Full show result, including the current participant's view of correspondence."""
    note = item.id in B.notes
    if note:
        data = note_json(item)
    else:
        data = card_json(B, item, records=True)
        if events := reviews.load(B.root, item.id):
            data["review"] = reviews.summary(events)
    if reader:
        data.update(reader.identity(node))
        if not note:
            data.update(reader.details(node))
    return data


def print_json(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _md_cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def md_table(B, cards, extra=None):
    """Cards as a Markdown table; extra: {card id: text} for a last column."""
    head = "| id | marks | P | created | size | title |" + (" |" if extra else "")
    rows = [head, "|---|---|---|---|---|---|" + ("---|" if extra else "")]
    for c in cards:
        marks = _marks(B, c).strip() or ""
        row = [id_label(c), f"`{marks}`" if marks else "", f"P{c.priority}", c.created or "?", c.size or "", c.title]
        if extra:
            row.append(extra.get(c.id, ""))
        rows.append("| " + " | ".join(_md_cell(x) for x in row) + " |")
    return "\n".join(rows)


def _demote(body, by=2):
    """A card's own `## Section` headings, nested under the heading this output gives the card."""
    return re.sub(r"^(#+) ", lambda m: "#" * min(6, len(m.group(1)) + by) + " ", body, flags=re.M)


def md_note(n, level=3):
    pin = " (pinned)" if n.pinned else ""
    out = [f"{'#' * level} {n.id}: {n.title}{pin}", "", f"{n.created}" + (f", by {n.author}" if n.author else "")
           + (f"; cards: {', '.join(n.cards)}" if n.cards else "")]
    if n.body:
        out += ["", _demote(n.body, level - 1)]
    return "\n".join(out)


def md_card(B, c, brief=False):
    out = [f"### {id_label(c)}: {c.title}", "", fields_line(B, c)]
    out.extend("- " + line for line in dependency_lines(B, c))
    for label, ids in (("depends on", c.depends), ("relates to", c.relates), ("found while working on", c.found),
                       ("decisions", c.decisions), ("files", c.files)):
        if ids:
            out.append(f"- {label}: {', '.join(ids)}")
    if waiting := B.waiting_on(c):
        out.append("- awaiting human check: " + ", ".join(waiting))
    if brief:
        out += ["", (c.section("Description") or c.body).split("\n\n")[0]]
        if c.status == "waiting":
            out += ["", "#### Human check", "", c.section(HUMAN_CHECK)]
        acc = c.section("Acceptance criteria")
        if acc:
            out += ["", "#### Acceptance criteria", "", acc]
    else:
        out += ["", _demote(c.body)]
    rel = B.related(c)
    if rel:
        out += ["", "#### Related cards", "", md_table(B, [r for r, _ in rel], {r.id: how for r, how in rel})]
    if c.decisions:
        out += ["", "#### Decision records"]
        for ident, rec in B.card_records(c):
            out += ["", md_record(B, ident, rec, 5)]
    return "\n".join(out)


def md_record(B, ident, rec, level, count=None, still=False):
    """A decision record as a Markdown section: its heading, its path (and how many open cards name it), what it left
    open; with still, only what is still open of that."""
    if rec is None:
        where = (f"no such record in `{B.decisions_dir()}`" if B.decisions_path is not None
                 else f"no [decisions] table in {SETTINGS} says where records are")
        return f"{'#' * level} {ident}\n\n({where})"
    n = f"; {count} open card(s) name it" if count is not None else ""
    head = f"{'#' * level} {ident}: {rec.title}\n\n`{B.record_path(rec)}`{n}. {B.unsettled}:"
    if still and rec.open:
        return head + f"\n\n{_demote(rec.open, level)}" + (f"\n\n{since_settled(rec)}" if rec.closed else "")
    return head + (f"\n\n{_demote(rec.unsettled, level)}" if rec.unsettled else f" {unsettled_word(B, rec)}")


# --- commands -------------------------------------------------------------------------------------------------------

def _load(a):
    B = Backlog(find_root(a.dir))
    a.policy = B.policy
    P.ids = set(B.cards) | set(B.notes)
    return B


def _office_reader(a, B):
    if a.office is not None:
        from .office_cards import Reader
        return Reader.here(B, a.office)


def select_cards(backlog, *, status=None, kinds=None, max_priority=None):
    """The shared list filters. No status selects unfinished work, 'any' includes closed cards."""
    cards = list(backlog.cards.values())
    if status != "any":
        matches_status = card_filters.one_of((status,)) if status else card_filters.unfinished
        cards = [c for c in cards if matches_status(c.status)]
    if kinds:
        matches_kind = card_filters.one_of(kinds)
        cards = [c for c in cards if matches_kind(c.kind)]
    if max_priority:
        within_priority = card_filters.comparison("<=", max_priority)
        cards = [c for c in cards if within_priority(c.priority)]
    return cards


def cmd_list(a):
    B = _load(a)
    reader = _office_reader(a, B)
    if a.project is not None and not reader:
        raise TodoError("--project requires --office")
    if reader:
        project = reader.project(a.project) if a.project is not None else reader.local
        B = reader.view(project)
        a.policy = B.policy
        P.ids = set(B.cards) | set(B.notes)
    cs = select_cards(B, status="any" if a.all else a.status, kinds=a.kind, max_priority=a.max_priority)
    if a.next:
        cs = [c for c in cs if c.next]
    if a.file:
        cs = [c for c in cs if any(fnmatch.fnmatch(f, g) or g in f for f in c.files for g in a.file)]
    if a.relates:
        ids = {r.id for r, _ in B.related(B.get(a.relates))}
        cs = [c for c in cs if c.id in ids]
    if a.found:
        B.get(a.found)
        cs = [c for c in cs if a.found in c.found]
    if a.decision:
        _decisions_on(B, "--decision")
        if a.decision not in B.records():
            raise TodoError(f"--decision {a.decision}: no such record in {B.decisions_dir()} "
                            f"(`{HOST.name} decisions` lists them)")
        cs = [c for c in cs if a.decision in c.decisions]
    if a.grep:
        rx = re.compile(a.grep.replace("\\|", "|"), re.I)     # grep's `\|` is alternation, as `|` is
        cs = [c for c in cs if rx.search(c.title) or rx.search(c.body)]
    key = {"priority": B.sort_key, "date": lambda c: (c.created or "9999", B.sort_key(c)),
           "id": lambda c: B.sort_key(c)[2:]}[a.sort]
    cs.sort(key=key)
    if FMT == "json":
        return print_json([card_json(B, c) | (reader.identity((project, c.id)) if reader else {}) for c in cs])
    if reader:
        print(f"Project {reader.alias(project)}")
    if FMT == "markdown":
        print(md_table(B, cs))
        return
    moved = ", > moved" if any(c.status == "moved" for c in cs) else ""
    active = "~ active, " if any(taken(B, c) for c in cs) else ""
    waiting = "w waiting for a human check, " if any(c.status == "waiting" for c in cs) else ""
    w = id_width(cs)
    print(P(f"{'id':<{w}}{'':2s} {'P':2s}  {'created':10s}  {'size':<6}title", "dim")
          + P(f"        (* next, {active}{waiting}b blocked, x done, - dropped{moved})", "dim"))
    for c in cs:
        print(one_line(B, c, w))
    print(P(f"\n{len(cs)} card(s); {sum(c.open for c in B.cards.values())} open of {len(B.cards)} in {B.root}", "dim"))


def _decisions_on(B, what):
    """Raise unless the backlog says where its decision records are."""
    if B.decisions_path is None:
        raise TodoError(f"{what}: {B.root}/{SETTINGS} has no [decisions] table saying where the decision records are "
                        f"({HOST.doc} 3)")


def decision_cards(B):
    naming = {}
    for c in sorted(B.cards.values(), key=B.sort_key):
        for r in c.decisions if c.open else ():
            naming.setdefault(r, []).append(c.id)
    return naming


def cmd_decisions(a):
    B = _load(a)
    _decisions_on(B, f"{HOST.name} decisions")
    recs = B.records()
    if not recs and B.record_problems():
        raise TodoError(B.record_problems()[0])
    naming = decision_cards(B)
    shown = [r for r in recs.values() if r.open or not a.open]
    counts = {r: len(ids) for r, ids in naming.items()}
    if FMT == "json":
        return print_json([record_json(r.id, r, naming.get(r.id, [])) for r in shown])
    if FMT == "markdown":
        print("\n\n".join(md_record(B, r.id, r, 3, counts.get(r.id, 0), a.open) for r in shown))
        return
    out = record_lines(B, [(r.id, r) for r in shown], counts, a.open)
    print("\n".join(out))
    left = sum(bool(r.open) for r in recs.values())
    missing = sum(r.unsettled is None for r in recs.values())
    print(P(f"\n{len(shown)} record(s) shown of {len(recs)} in {B.decisions_dir()}; {left} with something "
            f"{B.unsettled.lower()}, {missing} with no \"{B.unsettled}\" section"
            + ("" if a.open else " (--open: only those, and only what is still open of each)"), "dim"))


def cmd_pick(a):
    B = _load(a)
    reader = _office_reader(a, B)
    if reader:
        B = reader.view(reader.local)
    candidates = [c for c in B.cards.values() if c.open and (a.kind is None or c.kind in a.kind)]
    cs = [c for c in candidates if c.workable]
    waiting = len(candidates) - len(cs)
    waiting_hint = f"{waiting} waiting for a human check ({HOST.name} list --status waiting)" if waiting else ""
    skipped_user = [c for c in cs if not B.agent_kind(c.kind)] if not a.any_kind else []
    cs = [c for c in cs if c not in skipped_user]
    blocked = [c for c in cs if B.blocked(c) and
               (not a.blocked or (a.claim and (B.claim_barrier(c) or B.private_blockers(c))))]
    cs = [c for c in cs if c not in blocked]
    active = [c for c in cs if taken(B, c)] if not a.active else []
    cs = [c for c in cs if c not in active]
    not_routine = [c for c in cs if c.needs != "routine"] if a.routine else []
    cs = sorted((c for c in cs if c not in not_routine), key=B.sort_key)
    claimed = None
    if a.claim:
        if a.n > 1:
            raise TodoError("--claim takes the one card picked: not with -n")
        with _Claims(B) as entries:           # under the lock nobody else claims: look again, then take the first
            repo = _record(B, "claims")[1]
            B._claims = [e for e in entries if e.get("repo") == repo and _live_here(B, e)]
            late = [c for c in cs if taken(B, c)] if not a.active else []
            active, cs = active + late, [c for c in cs if c not in late]
            if cs:
                claimed = cs[0]
                claim(B, claimed.id, who=_who(a), entries=entries)
        if claimed:
            mark_active(B, claimed)
    left_active = (f"{len(active)} active ({'; '.join(taken_desc(B, c) for c in active[:3])}"
                   f"{'; ...' if len(active) > 3 else ''}; --active includes them)") if active else ""
    if FMT == "json":
        return print_json([card_json(B, c, records=True) for c in cs[:max(1, a.n)]])
    if not cs:
        print("nothing to pick: no open, unblocked card" + (" of those kinds" if a.kind else ""))
        for card in blocked:
            for line in dependency_lines(B, card):
                print(f"{card.id}: {line}")
        if left_active or waiting_hint:
            print(P("\nleft out: " + "; ".join(filter(None, (left_active, waiting_hint))), "dim"))
        return 0
    if FMT == "markdown":
        print(md_table(B, cs[:a.n]) if a.n > 1 else md_card(B, cs[0], brief=a.brief))
        return 0
    if a.n > 1:
        w = id_width(cs[:a.n])
        for c in cs[:a.n]:
            print(one_line(B, c, w))
    else:
        print(show_card(B, cs[0], brief=a.brief, git=GitView(B)))
        if len(cs) > 1:
            print("\n" + P("then:", "bold"))
            w = id_width(cs[1:5])
            for c in cs[1:5]:
                print("  " + one_line(B, c, w))
    if claimed:
        print(f"\nclaimed: {claimed.id} is active, yours until `{HOST.name} done {claimed.id}` "
              f"(`{HOST.name} edit {claimed.id} --status open` gives it back)")
    left = [waiting_hint] if waiting_hint else []
    if skipped_user:
        left.append(f"{len(skipped_user)} for a person (kinds with agent = false; --any-kind includes them)")
    if blocked:
        hint = "human checks still prevent claims" if a.blocked else "--blocked includes them"
        if reader:
            left.append(f"{len(blocked)} blocked by dependencies (use show --office for details)")
        else:
            if any(c.accept_waiting for c in blocked):
                left.append(f"{len(blocked)} blocked by dependencies (use show for details)")
            else:
                left.append(f"{len(blocked)} blocked by open dependencies ({hint})")
    if left_active:
        left.append(left_active)
    if not_routine:
        design = sum(c.needs == "design" for c in not_routine)
        left.append(f"{len(not_routine)} not marked routine ({design} need design, {len(not_routine) - design} do not "
                    "say; --routine left them out)")
    if left:
        print(P("\nleft out: " + "; ".join(left), "dim"))


def most_urgent(B):
    """The card `pick` gives with no options: open, not blocked, an agent's kind, nobody working on it."""
    cs = [c for c in B.cards.values() if c.workable and B.agent_kind(c.kind) and not B.blocked(c) and not taken(B, c)]
    return min(cs, key=B.sort_key, default=None)


def latest_handoff(B):
    hs = [n for n in B.notes.values() if n.handoff and n.pinned]
    return max(hs, key=lambda n: (n.created, int(NOTE_RE.match(n.id).group(1)) if NOTE_RE.match(n.id) else 0),
               default=None)


def cmd_next(a):
    B = _load(a)
    cs = sorted((c for c in B.cards.values() if B.marked_next(c)), key=B.sort_key)
    suggested = None if cs else most_urgent(B)       # nothing marked: start where `pick` would
    h = latest_handoff(B)
    shown = {n.id for n in B.notes.values() if n.handoff and not n.pinned}   # superseded handoffs: `show` has them
    if FMT in ("json", "markdown"):
        return _next_other(B, cs, h, shown, a, suggested)
    if h:
        out = [P("HANDOFF from the last session", "bold", "yellow") + P.inline(f" (`{HOST.name} handoff` writes the next one)"),
               P.sep("=" * 60)]
        show_note(h, out)
        print("\n".join(out) + "\n\n" + P.sep("=" * 60))
        shown.add(h.id)
    else:
        print(f"no handoff yet: the last session left none (`{HOST.name} handoff` writes one)\n")
    full = a.show or len(cs) == 1
    if suggested:
        print(P("NEXT", "bold", "cyan") + P.inline(f" (no card is marked next, so the most urgent one; "
                                                   f"`{HOST.name} edit ID --next` marks another):"))
        print(show_card(B, suggested, brief=a.brief, skip_notes=shown))
        print()
        shown |= {n.id for n in B.notes_for(suggested.id)}
    elif not cs:
        print("no card is marked next, and no open card is free to pick")
    elif full:
        print(P("NEXT:", "bold", "cyan"))
        for c in cs:
            print(show_card(B, c, brief=a.brief, skip_notes=shown))
            print()
            shown |= {n.id for n in B.notes_for(c.id)}       # show_card printed them
    else:
        print(P("NEXT", "bold", "cyan") + P.inline(f" (`{HOST.name} show ID` for one in full):"))
        w = id_width(cs)
        for c in cs:
            print("  " + one_line(B, c, w))
    if len(cs) > MANY_NEXT:
        print(P(f"\n{len(cs)} cards are marked next, so the mark no longer says where to start: keep it on the few "
                f"to begin with, unmark the rest (`{HOST.name} edit ID... --no-next`; `{HOST.name} pick` still finds them by "
                "priority)", "yellow"))
    for n in _next_extra(B, cs or [suggested] * bool(suggested), shown):
        out = ["", P.sep("-" * 40), P("annotation:", "bold")]
        show_note(n, out)
        print("\n".join(out))


def _next_extra(B, cs, shown):
    """The annotations `next` prints after the cards: pinned ones and those naming a marked card, not yet shown."""
    ids = {c.id for c in cs}
    extra = [n for n in B.notes.values() if n.id not in shown and (n.pinned or ids & set(n.cards))]
    return sorted(extra, key=lambda n: (not n.pinned, n.created))


def _next_other(B, cs, h, shown, a, suggested=None):
    """`next --format json|markdown`: the handoff, the marked cards (or, with none marked, the most urgent one) and
    the annotations, in that order."""
    shown = shown | ({h.id} if h else set())
    if a.show or len(cs) == 1:
        for c in cs:
            shown |= {n.id for n in B.notes_for(c.id)}
    if suggested:
        shown |= {n.id for n in B.notes_for(suggested.id)}
    extra = _next_extra(B, cs or [suggested] * bool(suggested), shown)
    if FMT == "json":
        return print_json({"handoff": note_json(h) if h else None, "next": [card_json(B, c, records=True) for c in cs],
                           "suggested": card_json(B, suggested, records=True) if suggested else None,
                           "annotations": [note_json(n) for n in extra]})
    out = ["## Handoff", "", md_note(h) if h else "No handoff yet.", "", "## Next", ""]
    if suggested:
        out += ["No card is marked next, so the most urgent one:", "", md_card(B, suggested, brief=a.brief)]
    elif not cs:
        out.append("No card is marked next, and no open card is free to pick.")
    elif a.show or len(cs) == 1:
        out += ["\n\n".join(md_card(B, c, brief=a.brief) for c in cs)]
    else:
        out.append(md_table(B, cs))
    if extra:
        out += ["", "## Annotations", "", "\n\n".join(md_note(n) for n in extra)]
    print("\n".join(out))


HANDOFF_TEMPLATE = """\
## Done this session
- what changed and why, with the commits' subjects (or: uncommitted, and why)

## State
- verified: the commands run and their results; what the user checked, in their words
- not verified: what was not tested, known risks

## Next
- where to start (the cards marked next) and why that order; what the user asked for that is not yet a card

## Watch out
- traps met, decisions the user made (and where they are recorded), open questions for the user
"""


def cmd_handoff(a):
    if a.template:
        print(HANDOFF_TEMPLATE, end="")
        return
    B = _load(a)
    if a.last:
        h = latest_handoff(B)
        if not h:
            print("no handoff yet")
            return
        out = []
        show_note(h, out)
        print("\n".join(out))
        return
    if not a.note:
        raise TodoError(f"--note TEXT is required (- reads stdin, a path that file); `{HOST.name} handoff --template` prints the sections to fill")
    _ids_exist(B, a.ids + a.next)
    for ident in a.next:
        if B.cards[ident].status == "waiting":
            raise TodoError(f"{ident} is waiting for a human check and cannot be marked next")
    text = _text(a.note, "--note")
    missing = [s for s in ("Done", "State", "Next") if not re.search(rf"^## {s}", text, re.M)]
    if missing and not a.force:
        raise TodoError(f"the handoff has no section {', '.join(missing)} (`{HOST.name} handoff --template`; --force to "
                        "write it anyway)")
    with IdBook(B) as book:
        ident = book.next_note()
        changes = []
        retired = []
        for n in B.notes.values():
            if n.handoff and n.pinned:
                n.meta["pinned"] = False
                changes.append((B, n, NOTE_FIELDS))
                retired.append(n.id)
        if a.next:
            for c in B.cards.values():
                want = c.id in a.next
                if bool(c.next) != want:
                    c.meta["next"] = want
                    changes.append((B, c, CARD_FIELDS))
        meta = {"id": ident, "title": a.title or f"Handoff {a.date or today()}", "created": a.date or today(),
                "author": a.author or "", "cards": list(dict.fromkeys(a.ids + a.next)), "pinned": True,
                "handoff": True}
        it = Item(B.note_path(ident), meta, text)
        publish([*changes, (B, it, NOTE_FIELDS)], book)
    warn_clashes(book)
    marked = sorted((c.id for c in B.cards.values() if B.marked_next(c)), key=lambda i: B.sort_key(B.cards[i]))
    print(f"{ident}  {meta['title']}  (pinned; `{HOST.name} next` shows it first)\nwrote {it.path}")
    if retired:
        print(f"unpinned the previous handoff: {', '.join(retired)}")
    print("marked next: " + (", ".join(marked) or "nothing (`--next ID...` marks cards)"))


def cmd_show(a):
    B = _load(a)
    reader = _office_reader(a, B)
    node = None
    output = []
    for ident in a.ids:
        if reader:
            node = reader.node(ident)
            B = reader.view(node[0])
            a.policy = B.policy
            P.ids = set(B.cards) | set(B.notes)
            ident = node[1]
        elif ":" in ident:
            raise TodoError("Qualified cards require --office")
        it = B.get(ident)
        if FMT == "json":
            output.append(item_json(B, it, reader, node))
            continue
        note = it.id in B.notes
        events = [] if note else reviews.load(B.root, it.id)
        details = reader.details(node) if reader and not note else {}
        if FMT == "markdown":
            text = md_note(it) if note else md_card(B, it, brief=a.brief)
        elif note:
            lines = []
            show_note(it, lines)
            named = [B.cards[r] for r in it.cards if r in B.cards]
            w = id_width(named)
            lines.extend("  " + one_line(B, c, w) for c in named)
            text = "\n".join(lines)
        else:
            text = show_card(B, it, brief=a.brief, git=GitView(B))
        if events:
            text += f"\n\n{reviews.brief(reviews.summary(events))}\n{HOST.name} review {it.id}"
        if reader:
            from .office_cards import details_text
            text = reader.label(node) + "\n" + text
            if details:
                text += details_text(details)
        output.append(text)
    if FMT == "json":
        return print_json(output)
    if FMT == "markdown":
        print("\n\n".join(output))
        return
    for text in output:
        print(text)
        if len(output) > 1:
            print("\n" + P.sep("=" * 60) + "\n")


def _literal_body(a):
    """Never interpret message or review prose as a local path."""
    if a.body_file is not None:
        return read_file(a.body_file, "--body-file").strip()
    return read_stdin().strip() if a.body == "-" else a.body


def cmd_review(a):
    B = _load(a)
    _ids_exist(B, [a.card])
    events = reviews.load(B.root, a.card)
    fields = {k: getattr(a, k) for k in reviews.OPTIONS if getattr(a, k) is not None}
    if a.action:
        if B.cards[a.card].status == "moved":
            raise TodoError(f"card moved: see {HOST.name} show {a.card}")
        if a.candidate:
            raise TodoError("--candidate is for reading a review")
        body = _literal_body(a)
        event = reviews.append(B.root, a.card, events, a.action, fields, body, B.policy)
        if FMT == "json":
            return print_json(event)
        print(f"{a.card} {a.action} {event['id']} recorded in reviews/{a.card}/{event['id']}.md")
        return
    base = fields.pop("base", None)
    if fields or a.body is not None or a.body_file or (base and not a.candidate):
        raise TodoError("give an event type to write a review, or use --candidate REF [--base REF] to compare")
    data = reviews.history(B.root, a.card, events, a.candidate, base)
    if FMT == "json":
        return print_json(data)
    print(reviews.render(data, FMT == "markdown"))


def _local_ids(ids):
    if any(isinstance(i, str) and ":" in i for i in ids):
        raise TodoError("Tracked references require local card IDs. Use office link for private relationships")


def _ids_exist(B, ids):
    if not all(isinstance(i, str) for i in ids):
        raise TodoError("Expected local card IDs as text")
    _local_ids(ids)
    bad = [i for i in ids if i not in B.cards]
    if bad:
        raise TodoError(f"no card {', '.join(bad)}")


def _new_card(B, ident, f):
    """The Item `todo new` writes for card `ident` from its fields `f` (title, kind, priority, size, description,
    accept, depends, relates, files, note, next, date), already checked."""
    meta = {"id": ident, "title": f["title"], "kind": f["kind"], "priority": f.get("priority") or B.default_priority,
            "status": "open", "created": f.get("date") or today(), "next": bool(f.get("next")),
            "name": f.get("name") or "", "size": f.get("size") or "", "needs": f.get("needs") or "", "depends": list(f.get("depends", [])),
            "relates": list(f.get("relates", [])), "found": list(f.get("found") or []),
            "decisions": list(f.get("decisions", [])), "accept_waiting": list(f.get("accept_waiting", [])),
            "files": list(f.get("files", []))}
    pairs = [("Description", f.get("description") or "(to write: what, why, where to start)"),
             ("Acceptance criteria", "\n".join(f"- {x}" for x in f.get("accept", [])) or "(to write: when is it done)"),
             ("Notes", f.get("note") or "")]
    return Item(B.card_path(ident), meta, join_sections(pairs))


_BRANCH_ID = re.compile(r"(?<![A-Za-z0-9])([A-Za-z]+)-(\d+)(?![0-9])")


def worked_on_here(B):
    """(id, how) of the card the work in this checkout is on, when that is plain: the one card active in this
    checkout (its file says so, or a claim made here), else the first card whose id the branch's name holds
    (feature/t-12-export-csv: T-12). None when neither says."""
    where = checkout_of(B)[1]
    active = [c for c in B.cards.values() if c.open and (c.status == "active" or any(
        e["card"] == c.id and _same(e.get("where") or "", where) for e in live_claims(B)))]
    if len(active) == 1:
        return active[0].id, "the card active here"
    branch = _git(B.root, "symbolic-ref", "--short", "HEAD") if git_of(B)[0] else None   # none: HEAD detached
    kinds = {k.casefold(): k for k in B.kinds}
    for m in _BRANCH_ID.finditer(branch or ""):
        ident = f"{kinds.get(m.group(1).casefold(), '?')}-{int(m.group(2))}"
        if ident in B.cards and B.cards[ident].status != "moved":
            return ident, f"from the branch name {branch}; --found none leaves it out"
    return None


def _found_for(B, given):
    """([ids], how) for a new card's found: the ids given (`none`: no card), else worked_on_here's, with how it was
    found ("" when given)."""
    if given:
        ids = [i for i in given if i.casefold() != "none"]
        if ids and len(ids) < len(given):
            raise TodoError("--found none is alone: no card, or give ids")
        return ids, ""
    guess = worked_on_here(B)
    return ([guess[0]], guess[1]) if guess else ([], "")


def _record_ids(values):
    """--decisions 0039,0043 (or 0039 0043): the ids, each once, in order."""
    return list(dict.fromkeys(x.strip() for v in values for x in str(v).split(",") if x.strip()))


def _check_name(B, name, taken=()):
    """The problems with a name for a new card ([] when it is fine, or none is given): its form, and an open card or
    one of `taken` (names given earlier in the same file) having it already."""
    if not name:
        return []
    if not NAME_RE.fullmatch(name):
        return [f"name {name!r} is not {NAME_FORM}"]
    have = [c.id for c in B.cards.values() if c.open and c.name == name]
    if have:
        return [f"name {name!r} is open card {have[0]}'s"]
    if name in taken:
        return [f"name {name!r} is also card {taken[name]}'s in this file"]
    return []


def _check_kind_priority(B, kind, pr):
    """The problems with a kind and a priority for a new card ([] when both are fine)."""
    out = []
    if kind not in B.kinds:
        out.append(f"kind {kind!r} is not in {SETTINGS} (kinds: {', '.join(B.kinds) or 'none'}); "
                   f"`{HOST.name} init --kind {kind}=NAME` adds it")
    if pr is not None and pr not in B.priorities:
        out.append(f"priority {pr!r} is not one of {sorted(B.priorities)}")
    return out


# The options of `todo new` that describe one card, with their argparse defaults (--from-file takes none of them).
NEW_CARD_OPTIONS = {"name": "", "priority": None, "size": "", "needs": "", "description": None, "accept": [], "depends": [], "relates": [],
                    "accept_waiting": [], "found": None, "decisions": [], "files": [], "note": None, "next": False, "date": None}


def cmd_new(a):
    if a.from_file:
        given = [k for k, v in NEW_CARD_OPTIONS.items() if getattr(a, k) != v]
        if a.kind or a.title or given:
            raise TodoError("--from-file takes the cards from the file: give no KIND, TITLE or card options "
                            f"({', '.join('--' + k for k in given) or 'KIND TITLE'}); its [defaults] table sets "
                            "what every card shares")
        return new_from_file(a)
    if not (a.kind and a.title):
        raise TodoError(f"give KIND and TITLE (`{HOST.name} new T \"One line\"`), or --from-file FILE for many cards")
    B = _load(a)
    problems = _check_kind_priority(B, a.kind, a.priority)
    if problems:
        raise TodoError(problems[0])
    a.found, found_how = _found_for(B, a.found)
    _ids_exist(B, a.depends + a.relates + a.found)
    if problem := exception_problem(a.depends, a.accept_waiting):
        raise TodoError(problem)
    a.decisions = _record_ids(a.decisions)
    problems = B.decision_problems(a.decisions)
    if problems:
        raise TodoError("--" + problems[0])
    if a.date and not DATE_RE.fullmatch(a.date):
        raise TodoError(f"--date {a.date!r} is not YYYY-MM-DD")
    problems = _check_name(B, a.name)
    if problems:
        raise TodoError("--" + problems[0])
    fields = {k: getattr(a, k) for k in NEW_CARD_OPTIONS} | {"kind": a.kind, "title": a.title}
    fields |= {k: _text(fields[k], f"--{k}") for k in ("description", "note")}
    with IdBook(B, write=not a.dry_run) as book:
        ident = book.next(a.kind)
        it = _new_card(B, ident, fields)
        publish([(B, it, CARD_FIELDS)], book, a.dry_run)
    warn_clashes(book)
    passed = f"\n({book.passed(ident)})" if book.passed(ident) else ""
    passed += f"\nfound while working on {', '.join(a.found)} ({found_how})" if found_how else ""
    if a.dry_run:
        print(f"{ident}  {a.title}\n(dry run: nothing written; it would be {it.path}){passed}")
        return
    print(f"{ident}  {a.title}\nwrote {it.path}{passed}")


# --- todo new --from-file -------------------------------------------------------------------------------------------

# field: (the types it may have, what to say when it has another). accept may be one text or a list.
FILE_FIELDS = {
    "key": (str, "a text"), "kind": (str, "a text"), "title": (str, "a text"), "name": (str, "a text"),
    "priority": (int, "a number"),
    "size": (str, "a text"), "needs": (str, "a text"), "description": (str, "a text"),
    "accept": ((str, list), "a text or a list of texts"),
    "depends": (list, "a list of keys or ids"), "relates": (list, "a list of keys or ids"),
    "found": (list, "a list of keys or ids"), "accept_waiting": (list, "a list of keys or ids"),
    "decisions": (list, "a list of decision record ids"),
    "files": (list, "a list of paths"), "note": (str, "a text"), "next": (bool, "true or false"),
    "date": (str, "a YYYY-MM-DD text"),
}
FILE_DEFAULTS = [k for k in FILE_FIELDS if k not in ("key", "title", "name")]


def _check_fields(where, table, allowed):
    out = []
    for k, v in table.items():
        if k not in allowed:
            out.append(f"{where}: unknown key {k!r} (keys: {', '.join(allowed)})")
            continue
        types, what = FILE_FIELDS[k]
        if isinstance(v, bool) and bool not in (types if isinstance(types, tuple) else (types,)):
            out.append(f"{where}: {k} must be {what}, not {v!r}")
        elif not isinstance(v, types):
            out.append(f"{where}: {k} must be {what}, not {v!r}")
        elif isinstance(v, list) and not all(isinstance(x, str) for x in v):
            out.append(f"{where}: {k} must be {what} (texts), not {v!r}")
        elif k == "date" and not DATE_RE.fullmatch(v):
            out.append(f"{where}: date {v!r} is not YYYY-MM-DD")
    return out


def _cycles(deps):
    """Every cycle in {key: [keys it depends on]}, each as a list of keys ending where it started."""
    out, state = [], {}

    def visit(k, path):
        state[k] = 1
        for d in deps.get(k, []):
            if state.get(d) == 1:
                out.append(path[path.index(d):] + [d])
            elif d not in state:
                visit(d, path + [d])
        state[k] = 2
    for k in deps:
        if k not in state:
            visit(k, [k])
    return out


def parse_card_file(B, text, source="FILE", book=None):
    """Check a --from-file TOML text against the backlog `B` and give its cards to write: [(id, key or "", fields)],
    keys in depends and relates already replaced by the new ids, given by `book` (an open IdBook; None: one that
    records nothing). Raises TodoError listing every problem, so nothing is written unless the whole file is sound."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise TodoError(f"{source}: not valid TOML: {e}") from None
    problems = [f"{source}: unknown top-level key {k!r} (keys: card, defaults)" for k in data
                if k not in ("card", "defaults")]
    defaults = data.get("defaults", {})
    cards = data.get("card", [])
    if not isinstance(defaults, dict):
        problems.append(f"{source}: defaults must be a table ([defaults])")
        defaults = {}
    if not isinstance(cards, list) or not all(isinstance(c, dict) for c in cards):
        raise TodoError("\n".join(problems + [f"{source}: cards must be [[card]] tables"]))
    if not cards:
        problems.append(f"{source}: no [[card]] tables")
    problems += _check_fields(f"{source} [defaults]", defaults, FILE_DEFAULTS)
    keys = {}
    for n, c in enumerate(cards, 1):
        where = f"{source} card {n}" + (f" ({c['key']})" if isinstance(c.get("key"), str) else "")
        problems += _check_fields(where, c, list(FILE_FIELDS))
        key = c.get("key")
        if isinstance(key, str):
            if not key.strip():
                problems.append(f"{where}: an empty key")
            elif ID_RE.match(key):
                problems.append(f"{where}: key {key!r} looks like a card id; a key names a card of this file "
                                "(\"parser\", \"ui-1\"), an id an existing card")
            elif key in keys:
                problems.append(f"{where}: key {key!r} is also card {keys[key]}'s")
            else:
                keys[key] = n
        if not isinstance(c.get("title"), str) or not c.get("title", "").strip():
            problems.append(f"{where}: no title")
    if problems:
        raise TodoError("\n".join(problems))
    # every field is the right type from here on
    merged, out, names = [], [], {}
    for n, c in enumerate(cards, 1):
        f = {**defaults, **c}
        f["accept"] = [f["accept"]] if isinstance(f.get("accept"), str) else f.get("accept", [])
        where = f"{source} card {n}" + (f" ({c['key']})" if c.get("key") else "")
        problems += [f"{where}: {p}" for p in _check_name(B, f.get("name"), names)]
        if f.get("name"):
            names.setdefault(f["name"], n)
        if not f.get("kind"):
            problems.append(f"{where}: no kind (give kind, or kind in [defaults])")
        else:
            problems += [f"{where}: {p}" for p in _check_kind_priority(B, f["kind"], f.get("priority"))]
        for k in ("depends", "relates", "found"):
            for r in f.get(k, []):
                if r not in keys and r not in B.cards:
                    problems.append(f"{where}: {k} names {r!r}, which is neither a key in this file nor a card")
                if r == c.get("key"):
                    problems.append(f"{where}: {k} names the card itself")
        problems += [f"{where}: {p}" for p in B.decision_problems(f.get("decisions", []))]
        if problem := exception_problem(f.get("depends", []), f.get("accept_waiting", [])):
            problems.append(f"{where}: {problem}")
        merged.append(f)
    deps = {c["key"]: [d for d in f.get("depends", []) if d in keys and d != c["key"]]
            for c, f in zip(cards, merged) if c.get("key")}
    for cyc in _cycles(deps):
        problems.append(f"{source}: depends goes round in a cycle: {' -> '.join(cyc)}")
    if problems:
        raise TodoError("\n".join(problems))
    if book is None:
        with IdBook(B, write=False) as book:
            return parse_card_file(B, text, source, book)
    ids = {}
    for c, f in zip(cards, merged):
        ident = book.next(f["kind"])
        if c.get("key"):
            ids[c["key"]] = ident
        out.append((ident, c.get("key", ""), f))
    inferred = None if "found" in defaults else _found_for(B, None)
    for _, _, f in out:
        if "found" not in f and inferred and inferred[0]:
            f["found"], f["found_how"] = list(inferred[0]), inferred[1]
        for k in ("depends", "accept_waiting", "relates", "found"):
            f[k] = list(dict.fromkeys(ids.get(r, r) for r in f.get(k, [])))
    return out


def new_from_file(a):
    B = _load(a)
    source = "stdin" if a.from_file == "-" else a.from_file
    text = read_stdin() if a.from_file == "-" else read_file(a.from_file, "--from-file")
    with IdBook(B, write=not a.dry_run) as book:
        cards = parse_card_file(B, text, source, book)
        items = [(_new_card(B, ident, f), key) for ident, key, f in cards]
        publish([(B, it, CARD_FIELDS) for it, _ in items], book, a.dry_run)
    warn_clashes(book)
    w = max(len(k or "-") for _, k in items)
    for it, key in items:
        links = "".join(f"  {k} {', '.join(it.meta[k])}" for k in ("depends", "accept_waiting", "relates", "found") if it.meta[k])
        print(f"{key or '-':{w}s} -> {it.id:<7} {_clip(it.meta['title'], 70)}{links}")
    how = next((f["found_how"] for _, _, f in cards if f.get("found_how")), "")
    if how:
        print(f"(found: {how}; found = [] in [defaults] leaves it out)")
    firsts = {}
    for it, _ in items:
        firsts.setdefault(it.meta["kind"], it.id)            # the first of each kind is the one a gap comes before
    for ident in firsts.values():
        if book.passed(ident):
            print(f"({book.passed(ident)})")
    print(f"\n{len(items)} card(s) " + ("(dry run: nothing written)" if a.dry_run else f"written to {B.root}"))


def waiting_problems(c):
    steps = [text for heading, text in split_sections(c.body) if heading == HUMAN_CHECK]
    if len(steps) != 1 or not steps[0].strip():
        yield "waiting requires exactly one nonempty ## Human check section"
    if c.next:
        yield "a waiting card cannot be marked next"
    if c.done:
        yield "a waiting card cannot have a done date"


def _check_text(raw, option):
    text = (_text(raw, option) or "").strip()
    if not text:
        raise TodoError(f"{option} is required for a human check")
    if sum(line.lstrip().startswith("```") for line in text.splitlines()) % 2:
        raise TodoError(f"{option}: close the code block before the end of the human check")
    if any(name for name, _ in split_sections(text)):
        raise TodoError(f"{option}: use ### for headings inside a human check")
    return text


def _finish_check(c, date):
    """Archive the exact instructions alongside the outcome before a later attempt replaces them."""
    problem = next(waiting_problems(c), None)
    if problem:
        raise TodoError(f"{c.id}: {problem}")
    steps = c.section(HUMAN_CHECK)
    c.body = join_sections([(n, t) for n, t in split_sections(c.body) if n != HUMAN_CHECK])
    c.add_note(f"Human check {date}:\n\n" + textwrap.indent(steps, "> "))


def _dependents(B, c):
    return {o.id: bool(B.blocked(o)) for o in B.cards.values() if c.id in o.depends}


def _report_dependents(B, c, before):
    ready = [i for i, blocked in before.items() if blocked and B.cards[i].open and not B.blocked(B.cards[i])]
    risk = []
    for other in B.cards.values():
        if c.id in B.at_risk(other):
            state = "claimed" if other.status == "open" and taken(B, other) else other.status
            risk.append(f"{other.id} ({state})")
    if ready:
        print("now unblocked: " + ", ".join(ready))
    if risk:
        print(f"work at risk from {c.id}: " + ", ".join(risk))


def cmd_human_check(a):
    B = _load(a)
    c = B.get(a.id)
    if a.id not in B.cards:
        raise TodoError(f"{a.id} is an annotation, expected a card")
    before = _dependents(B, c)
    date = today()
    if hasattr(a, "steps"):
        if not c.workable:
            raise TodoError(f"{c.id}: only open or active cards can enter waiting")
        steps = _check_text(a.steps, "--steps")
        pairs = split_sections(c.body)
        if any(n == HUMAN_CHECK for n, _ in pairs):
            raise TodoError(f"{c.id}: rename the existing ## Human check section before requesting a check")
        c.meta.update(status="waiting", next=False)
        c.meta.pop("done", None)
        index = next((i for i, (name, _) in enumerate(pairs) if name == "Notes"), len(pairs))
        pairs.insert(index, (HUMAN_CHECK, steps))
        c.body = join_sections(pairs)
        c.add_note(f"Requested a human check {date}.")
        problem = next(waiting_problems(c), None)
        if problem:
            raise TodoError(f"{c.id}: {problem}")
    else:
        if c.status != "waiting":
            raise TodoError(f"{c.id}: reopen requires a waiting card")
        note = _check_text(a.note, "--note")
        _finish_check(c, date)
        c.add_note(f"Reopened {date} after a failed check: {note}")
        c.meta.update(status="open", next=False)
        c.meta.pop("started", None)
    publish([(B, c, CARD_FIELDS)])
    release(B, c.id)
    print(f"{c.id} {c.status} {date}")
    _report_dependents(B, c, before)


def cmd_done(a):
    B = _load(a)
    c = B.cards.get(a.id) or B.get(a.id)
    if a.id not in B.cards:
        raise TodoError(f"{a.id} is an annotation; `{HOST.name} edit {a.id} --no-pin` retires it")
    date = a.date or today()
    before = _dependents(B, c)
    was_next = bool(c.next) and c.open
    if c.status == "waiting":
        note = _check_text(a.note, "--note")
        _finish_check(c, date)
    else:
        note = _text(a.note, "--note")
    judged = judge_criteria(c, a)
    c.meta.update(status="dropped" if a.drop else "done", done=date, next=False)
    c.add_note(f"{'Dropped' if a.drop else 'Done'} {date}" + (f" (criteria: {judged})" if judged else "")
               + (f": {note}" if note else "."))
    publish([(B, c, CARD_FIELDS)])
    release(B, c.id)
    print(f"{c.id} {c.meta['status']} {date}")
    _report_dependents(B, c, before)
    if was_next and not any(B.marked_next(o) for o in B.cards.values()):
        top = most_urgent(B)
        print(f"{c.id} was the last card marked next: `{HOST.name} next` now starts from "
              + (f"the most urgent card, {top.id}" if top else "nothing, as no open card is free to pick")
              + f" (`{HOST.name} edit ID --next` marks another)")


def _parse_set(kv):
    if "=" not in kv:
        raise TodoError(f"--set needs KEY=VALUE, got {kv!r}")
    k, v = kv.split("=", 1)
    try:
        return k.strip(), tomllib.loads(f"v = {v}")["v"]
    except tomllib.TOMLDecodeError:
        return k.strip(), v


def cmd_edit(a):
    B = _load(a)
    items = [B.get(i) for i in dict.fromkeys(a.ids)]     # every id checked before anything is written
    if a.editor:
        if len(items) > 1:
            raise TodoError("--editor opens one card at a time")
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or ("notepad" if os.name == "nt" else "vi")
        item = items[0]
        if not B.policy:
            return subprocess.call([*editor.split(), item.path])
        with tempfile.TemporaryDirectory() as folder:
            name = os.path.basename(item.path)
            draft = os.path.join(folder, name)
            with open(item.path, encoding="utf-8") as src, open(draft, "w", encoding="utf-8") as dest:
                dest.write(src.read())
            rc = subprocess.call([*editor.split(), draft])
            if not rc:
                with open(draft, encoding="utf-8") as f:
                    text = f.read()
                B.policy.require(name, text)
                item.save(None, text)
            return rc
    if a.title and len(items) > 1:
        raise TodoError("--title names one card: give one ID")
    plans = [(it, _edit(B, it, a)) for it in items]        # every change checked before anything is written
    if any({"depends", "accept_waiting"}.intersection(changed) for _, (_, changed) in plans):
        # Validate the final graph before writing even the first card of a multi-edit.
        for card in B.cards.values():
            if "accept_waiting" in card.meta or card in items:
                if problem := B.exception_error(card):
                    raise TodoError(f"{card.id}: {problem}")
                if card.accept_waiting:
                    _ids_exist(B, card.depends)
    publish([(B, it, order) for it, (order, _) in plans])
    for it, (_, changed) in plans:
        print(f"{it.id}: {', '.join(dict.fromkeys(changed))} updated ({it.path})")
    for it, _ in plans if a.status else ():
        if it.id in B.cards and a.status == "active":
            claim(B, it.id, who=_who(a))         # keeps the write set of a claim it refreshes
        elif it.id in B.cards:
            release(B, it.id)


def _edit(B, it, a):
    """Apply the options to one card or annotation in memory; returns (its field order, what changed)."""
    is_note = it.id in B.notes
    was_waiting = not is_note and it.status == "waiting"
    order = NOTE_FIELDS if is_note else CARD_FIELDS
    changed = []
    if a.title:
        it.meta["title"] = a.title
        changed.append("title")
    if a.priority is not None:
        if a.priority not in B.priorities:
            raise TodoError(f"priority {a.priority} is not one of {sorted(B.priorities)}")
        it.meta["priority"] = a.priority
        changed.append("priority")
    if a.status:
        it.meta["status"] = a.status
        if a.status in ("open", "active"):
            it.meta.pop("done", None)
        elif not it.meta.get("done"):
            it.meta["done"] = today()
        if a.status == "active" and not it.meta.get("started"):
            it.meta["started"] = today()
        if a.status == "open":
            it.meta.pop("started", None)
        changed.append("status")
    if a.next is not None:
        it.meta["next"] = a.next
        changed.append("next")
    if a.pin is not None:
        it.meta["pinned"] = a.pin
        changed.append("pinned")
    for kv in a.set:
        k, v = _parse_set(kv)
        if k not in order:
            raise TodoError(f"--set {k}: not a field (fields: {', '.join(order)})")
        if k in ("depends", "accept_waiting", "relates", "found", "cards"):
            _local_ids(v if isinstance(v, list) else [v])
        it.meta[k] = v
        changed.append(k)
    for kv in a.add:
        k, v = _parse_set(kv)
        if not isinstance(it.meta.get(k, []), list):
            raise TodoError(f"--add {k}: not a list field")
        vals = v if isinstance(v, list) else [v]
        if k in ("depends", "accept_waiting", "relates", "found", "cards"):
            _ids_exist(B, vals)
        if k == "decisions":
            vals = _record_ids(vals)
        it.meta[k] = list(dict.fromkeys(list(it.meta.get(k, [])) + [str(x) for x in vals]))
        changed.append(k)
    for kv in a.remove:
        k, v = _parse_set(kv)
        vals = {str(x) for x in (v if isinstance(v, list) else [v])}
        it.meta[k] = [x for x in it.meta.get(k, []) if x not in vals]
        changed.append(k)
    for name, text in a.section:
        if was_waiting and name == HUMAN_CHECK:
            replacement = _check_text(text, "--section")
            old_steps = it.section(HUMAN_CHECK)
            if old_steps and old_steps != replacement:
                it.add_note(f"Instructions revised {today()}. Previous steps:\n\n" + textwrap.indent(old_steps, "> "))
            it.set_section(name, replacement)
        else:
            it.set_section(name, _text(text, "--section"))
        changed.append(f"section {name}")
    if a.append_note:
        if is_note:
            it.body = (it.body + "\n\n" if it.body else "") + _text(a.append_note, "--append-note")
        else:
            it.add_note(_text(a.append_note, "--append-note"))
        changed.append("notes")
    if is_note and "accept_waiting" in changed:
        raise TodoError("accept_waiting belongs on a card")
    if not is_note:
        if was_waiting != (it.status == "waiting") or (was_waiting and "status" in changed):
            raise TodoError(f"{it.id}: use wait-for-check, reopen or done to change human check status")
        if it.status == "active" and "status" in changed and (reason := B.claim_barrier(it)):
            raise TodoError(f"{it.id}: cannot claim work {reason}")
        if was_waiting:
            problem = next(waiting_problems(it), None)
            if problem:
                raise TodoError(f"{it.id}: {problem}")
    if "decisions" in changed:
        if is_note:
            raise TodoError(f"{it.id} is an annotation: decisions is a card's field")
        ds = it.meta.get("decisions")
        if ds == "":
            ds = it.meta["decisions"] = []                   # --set decisions= clears it, as --set name= does
        if not isinstance(ds, list) or not all(isinstance(x, str) for x in ds):
            raise TodoError(f"decisions must be a list of decision record ids: --add decisions=0039, or --set "
                            f"'decisions=[\"0039\"]', not {ds!r}")
        problems = B.decision_problems(ds)
        if problems:
            raise TodoError(f"{it.id}: {problems[0]}")
    if not changed:
        raise TodoError("nothing to change: give a field option, --set, --add, --remove, --section, --append-note "
                        f"or --editor (`{HOST.name} edit -h`)")
    return order, changed


# --- TEXT arguments: the text itself, `-` for stdin, or a file ------------------------------------------------------

_STDIN = []        # stdin, read once a run: `edit A B --append-note -` gives both cards the same text


def _decode(data, source):
    """Bytes as text: UTF-8 whatever the console's code page, leading byte-order marks dropped (Windows PowerShell 5.1
    puts one before what it pipes, and a second when its $OutputEncoding has one of its own), LF line ends."""
    try:
        return data.decode("utf-8").lstrip("﻿").replace("\r\n", "\n")
    except UnicodeDecodeError as e:
        raise TodoError(f"{source}: not UTF-8 ({e.reason} at byte {e.start}): save or pipe it as UTF-8") from None


def read_stdin():
    """Everything on stdin, read once: its bytes, not the text the console's code page would make of them (on Windows
    that turned `ʿ` into `Ê¿`, and PowerShell's pipe puts a byte-order mark in front)."""
    if not _STDIN:
        raw = getattr(sys.stdin, "buffer", None)
        _STDIN.append(_decode(raw.read(), "stdin") if raw is not None
                      else sys.stdin.read().lstrip("\ufeff").replace("\r\n", "\n"))
    return _STDIN[0]


def read_file(path, option):
    try:
        with open(path, "rb") as f:
            return _decode(f.read(), f"{option} {path}")
    except OSError as e:
        raise TodoError(f"{option} {path}: {e.strerror}") from None


def _text(t, option="TEXT"):
    """A TEXT argument's text: `-` is stdin; one line that is the path of an existing file is that file's text (said
    on stderr, so it is never silent); anything else is the text as given. None stays None."""
    if t is None:
        return None
    if t == "-":
        return read_stdin().strip()
    if "\n" not in t and len(t) < 1000 and os.path.isfile(t):
        print(f"{HOST.name}: {option}: the text is read from the file {t}", file=sys.stderr)
        return read_file(t, option).strip()
    return t


def cmd_annotate(a):
    B = _load(a)
    _ids_exist(B, a.ids)
    text = _text(a.note, "--note") if a.note else ""
    with IdBook(B) as book:
        ident = book.next_note()
        meta = {"id": ident, "title": a.title, "created": a.date or today(), "author": a.author or "",
                "cards": a.ids, "pinned": a.pin}
        it = Item(B.note_path(ident), meta, text)
        publish([(B, it, NOTE_FIELDS)], book)
    warn_clashes(book)
    print(f"{ident}  {a.title}\nwrote {it.path}")
    if book.passed(ident, note=True):
        print(f"({book.passed(ident, note=True)})")


def cmd_notes(a):
    B = _load(a)
    ns = list(B.notes.values())
    if a.id:
        ns = [n for n in ns if a.id in n.cards]
    ns.sort(key=lambda n: (not n.pinned, n.created), reverse=False)
    if FMT == "json":
        return print_json([note_json(n) for n in ns])
    if FMT == "markdown":
        if a.full:
            print("\n\n".join(md_note(n) for n in ns))
        else:
            print("\n".join(["| id | pinned | created | title | cards |", "|---|---|---|---|---|"]
                            + ["| " + " | ".join(_md_cell(x) for x in (n.id, "yes" if n.pinned else "", n.created,
                                                                       n.title, ", ".join(n.cards))) + " |"
                               for n in ns]))
        return
    if not ns:
        print("no annotations" + (f" naming {a.id}" if a.id else ""))
    for n in ns:
        if a.full:
            out = []
            show_note(n, out)
            print("\n".join(out) + "\n")
        else:
            pin = "pinned " if n.pinned else "       "
            cards = f"  [{', '.join(n.cards)}]" if n.cards else ""
            text = _clip(n.title + cards, WIDTH - 30)
            title, _, rest = text.partition("  [")
            text = P.inline(title) + (P.inline("  [" + rest, "dim") if rest else "") if P.on else text
            print(f"{P.pad(n.id, 6, 'bold')} {P(pin, 'yellow')}{P.pad(n.created, 10, 'dim', 'underline')}  " + text)


def cmd_state(a):
    B = _load(a)
    if not git_of(B)[0]:
        raise TodoError("state requires a Git checkout")
    for home in a.from_home:
        if not any(os.path.isfile(os.path.join(home, name)) for name in ("ids.json", "claims.json")):
            raise TodoError(f"no old state files in {home}")
    if a.repair and not a.dry_run and not a.floor:
        raise TodoError("confirm the last reserved number with --floor ID before repair")
    path, _ = _record(B, "claims")
    with IdBook(B, write=not a.dry_run, homes=a.from_home, repair=a.repair, inspect=True) as book:
        for ident in a.floor:
            key, n = _id_key(ident, note=bool(NOTE_RE.fullmatch(ident)))
            if not key:
                raise TodoError(f"invalid floor {ident}")
            book._raise(book.top, key, n)
        with _locked(B, path) if not a.dry_run else nullcontext():
            entries = _read_claims(B, a.from_home)
            print(f"state: {os.path.dirname(path)}")
            sources = list(book.homes)
            if not os.path.exists(path):
                sources.append(HOST.state_dir())
            for home in dict.fromkeys(sources):
                print(f"old state: {home}")
            print(f"highest numbers: {json.dumps(book.top, sort_keys=True)}")
            print(f"live claims: {len(entries)}")
            if not a.dry_run:
                book.reserve()
                state.write(path, {"claims": entries}, shared=True)
    warn_clashes(book)


def cmd_check(a):
    if a.staged:
        if a.office is not None:
            raise TodoError("--staged checks publication only and cannot be combined with --office")
        if a.branches:
            raise TodoError("--staged checks publication only and cannot be combined with --branches")
        issues = publication.staged(find_root(a.dir, must_exist=False), HOST.publication_home())
    else:
        B = _load(a)
        issues = list(B.policy.working_tree(B.root)) if B.policy else []
    if issues:
        print("\n".join(issues))
        return 1
    if a.staged:
        return 0
    reader = _office_reader(a, B)
    problems = B.check(reader)
    if reader:
        problems.extend(reader.dependencies.problems(reader.local))
    problems.extend(reviews.problems(B.root, B.cards))
    if a.branches:
        with IdBook(B, write=False, inspect=True) as book:
            problems.extend(book.clashes)
    for p in problems:
        print("ERROR    " + p)
    print(f"\n{len(B.cards)} card(s), {len(B.notes)} annotation(s): "
          + ("all well formed" if not problems else f"{len(problems)} problem(s)"))
    return 1 if problems else 0


def cmd_init(a):
    named = a.dir or _env(HOST.env_backlog)[1] or HOST.named_backlog()
    root = find_root(a.dir, must_exist=False) if named else None
    if root is None:
        try:
            root = find_root(None, must_exist=False)
        except TodoError:
            root = os.path.abspath("todo")
    if os.path.isfile(os.path.join(root, SETTINGS)):
        B = Backlog(root)
        if not a.kind:
            raise TodoError(f"a backlog exists at {root}; `{HOST.name} init --kind K=NAME` adds a kind to it")
    else:
        os.makedirs(os.path.join(root, "notes"), exist_ok=True)
        with open(os.path.join(root, SETTINGS), "w", encoding="utf-8", newline="\n") as f:
            f.write(f"name = {_val(a.name or os.path.basename(os.path.dirname(root)))}\n")
        B = Backlog(root)
    for kv in a.kind:
        if "=" not in kv:
            raise TodoError(f"--kind needs K=NAME, got {kv!r}")
        k, name = kv.split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Za-z]*", k):
            raise TodoError(f"--kind {k}: a kind is a capital letter, then letters (it starts card ids: {k}-1)")
        B.kinds[k] = {"name": name}
    for k in a.user_kind:
        B.kinds.setdefault(k, {"name": "needs a person"})["agent"] = False
    if a.name:
        B.name = a.name
    B.save_settings()
    kinds = ", ".join(f"{k} ({v['name']})" for k, v in B.kinds.items())
    print(f"backlog: {root}\nkinds: {kinds or 'none yet'}"
          + ("" if B.kinds else f"\nadd one: {HOST.prog} init --kind T=\"engineering\""))


# --- todo move ------------------------------------------------------------------------------------------------------

# An id in text, maybe qualified by the key of the backlog it lives in (`ie:F-3`: how a reference across backlogs reads)
_REF = re.compile(r"(?<![\w:/.-])(?:([A-Za-z0-9][\w.-]*):)?([A-Z][A-Za-z]*-\d+)(?![\w-])")


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def backlog_owner(root):
    """(key, folder) of what the backlog at `root` belongs to: the host's answer (a key that names the backlog, the
    folder its paths are relative to), else ("", the folder above the backlog)."""
    return HOST.owner(root) or ("", os.path.dirname(os.path.abspath(root)))


def backlog_key(root):
    """The key naming the backlog at `root`, or "" when none does."""
    return backlog_owner(root)[0]


def move_target(to):
    """The backlog folder `move --to` names: a backlog folder, or what the host makes of it (a key, a folder of
    its own kind)."""
    p = os.path.abspath(to)
    if os.path.isfile(os.path.join(p, SETTINGS)):
        return p
    root = HOST.move_target(to)
    if root:
        return root
    raise TodoError(f"--to {to}: no backlog there (no {SETTINGS}); give a backlog folder")


def _ref(B, ident):
    """How text in another backlog names `ident` of backlog B: `KEY:ID`, or `ID in <folder>` when no key names B."""
    return f"{B.key}:{ident}" if B.key else f"{ident} in {B.root}"


def _bname(B):
    return B.key or B.root


def _show_cmd(B, ident):
    return HOST.show_cmd(B.key, B.root, ident)


def _ids_for(olds, taken, renumber, floor=None):
    """{old id: id in the target}: each keeps its id unless `taken` has it (or renumber), else the next number of its
    prefix above everything taken or kept and above floor ({prefix: the highest number given there})."""
    def split(i):
        m = ID_RE.match(i)
        return (m.group(1), int(m.group(2))) if m else (i, 0)
    out = {} if renumber else {o: o for o in olds if o not in taken}
    top = dict(floor or {})
    for i in [*taken, *out.values()]:
        k, n = split(i)
        top[k] = max(top.get(k, 0), n)
    for o in olds:
        if o not in out:
            k, _ = split(o)
            top[k] = top.get(k, 0) + 1
            out[o] = f"{k}-{top[k]}"
    return out


def plan_move(S, T, ids, date, renumber=False, book=None):
    """Move the cards `ids` of backlog S to backlog T, in memory: {"remap": {old id: new id}, "cards": [(old, new
    Item)], "notes": [(old, new Item, ids that stay)], "cut": [(card id, field, id)], "skipped": [handoff ids],
    "save": [(Item, field order) to write, T's first]}. S's items are changed in place (stubs replace the moved
    cards in S.cards); T is not touched. book: an open IdBook of T, whose ids the new ones keep clear of (a card keeps
    its id only when no worktree or branch of T's repository has it either) and which records them."""
    moved = sorted((S.cards[i] for i in dict.fromkeys(ids)), key=lambda c: Backlog.sort_key(c)[2:])
    mset = {c.id for c in moved}
    floor, elsewhere = (book.top, book.used_elsewhere()) if book else ({}, set())
    remap = _ids_for([c.id for c in moved], set(T.cards) | elsewhere, renumber, floor)
    named = [n for n in S.notes.values() if mset & set(n.cards)]
    notes = sorted((n for n in named if not n.handoff), key=lambda n: int(NOTE_RE.match(n.id).group(1))
                   if NOTE_RE.match(n.id) else 0)
    remap |= _ids_for([n.id for n in notes], set(T.notes) | {i for i in elsewhere if NOTE_RE.match(i)}, renumber,
                      {"N": floor.get(NOTES_KEY, 0)})
    if book:
        for c in moved:
            book.take(remap[c.id])
        for n in notes:
            book.take(remap[n.id], note=True)

    def carry(text):
        """Text going from S to T: ids that moved get their new ids, ids that stay read KEY:ID, T's own KEY:ID ID."""
        def sub(m):
            q, ident = m.group(1), m.group(2)
            if q:
                return ident if T.key and q.casefold() == T.key.casefold() else m.group(0)
            if ident in remap:
                return remap[ident]
            return _ref(S, ident) if ident in S.cards or ident in S.notes else ident
        return _REF.sub(sub, text)

    out = {"remap": remap, "cards": [], "notes": [], "cut": [], "records": [],
           "skipped": [n.id for n in named if n.handoff]}

    def same_record(ident):
        """Whether `ident` names the same record file in T as in S (both backlogs read one folder of records)."""
        mine, theirs = S.records().get(ident), T.records().get(ident)
        return mine is not None and theirs is not None and _same(mine.path, theirs.path)
    t_items, s_items = [], []
    for c in moved:
        new = remap[c.id]
        meta, lost = dict(c.meta, id=new), []
        for k in ("depends", "accept_waiting", "relates", "found"):
            meta[k] = [remap[r] for r in getattr(c, k) if r in mset]
            lost += [(k, r) for r in getattr(c, k) if r not in mset]
        recs = [r for r in c.decisions if isinstance(r, str)]
        meta["decisions"] = [r for r in recs if same_record(r)]
        gone = [r for r in recs if r not in meta["decisions"]]
        it = Item(T.card_path(new), meta, carry(c.body))
        it.add_note(f"Moved from {_ref(S, c.id)} on {date}." + (
            " Its links to cards that stayed there became this note (links do not resolve across backlogs): "
            + "; ".join(f"{k} {_ref(S, r)}" for k, r in lost) + "." if lost else "") + (
            f" {FOREIGN_RECORDS}{_bname(S)}'s, not this backlog's, so they became this note: "
            + "; ".join(_record_ref(S, r) for r in gone) + "." if gone else ""))
        out["records"] += [(c.id, r) for r in gone]
        out["cut"] += [(c.id, k, r) for k, r in lost]
        out["cards"].append((c, it))
        t_items.append(it)
        stub = Item(c.path, {"id": c.id, "title": c.title, "kind": c.kind, "priority": c.priority, "status": "moved",
                             "created": c.created, "done": date},
                    join_sections([("Description", f"Moved to {_ref(T, new)} on {date}: `{_show_cmd(T, new)}`.")]))
        S.cards[c.id] = stub
        s_items.append(stub)
    for o in S.cards.values():
        if o.id in mset:
            continue
        hits = [(k, r) for k in ("depends", "accept_waiting", "relates", "found") for r in getattr(o, k) if r in mset]
        if not hits:
            continue
        for k in ("depends", "accept_waiting", "relates", "found"):
            o.meta[k] = [r for r in getattr(o, k) if r not in mset]
        o.add_note(f"On {date} cards it links to moved to {_bname(T)}, so those links became this note (links do not "
                   "resolve across backlogs): " + "; ".join(f"{k} {_ref(T, remap[r])} (was {r})" for k, r in hits)
                   + ".")
        out["cut"] += [(o.id, k, r) for k, r in hits]
        s_items.append(o)
    for n in notes:
        new = remap[n.id]
        stays = [r for r in n.cards if r not in mset]
        it = Item(T.note_path(new), dict(n.meta, id=new, cards=[remap[r] for r in n.cards if r in mset]),
                  carry(n.body))
        it.body = (it.body + "\n\n" if it.body else "") + f"Copied from {_ref(S, n.id)} on {date} with its cards" + (
            f"; it also names cards that stayed there: {', '.join(_ref(S, r) for r in stays)}." if stays else ".")
        n.body = (n.body + "\n\n" if n.body else "") + f"Copied to {_ref(T, new)} on {date} with the cards that moved."
        if not stays:
            n.meta["pinned"] = False       # what it is about lives in T now; the copy keeps the pin
        out["notes"].append((n, it, stays))
        t_items.append(it)
        s_items.append(n)
    out["save"] = [(it, NOTE_FIELDS if it in notes or it in [n for _, n, _ in out["notes"]] else CARD_FIELDS)
                   for it in t_items + s_items]
    return out


def _record_ref(B, ident):
    """How a note names a decision record of backlog B that another backlog cannot: its id, title and path."""
    rec = B.records().get(ident)
    return f"{ident} ({rec.title}, {B.record_path(rec)})" if rec else f"{ident} (no such record)"


def cmd_move(a):
    S = _load(a)
    T = Backlog(move_target(a.to))
    if _same(S.root, T.root):
        raise TodoError(f"--to {a.to} is the backlog the cards are in ({S.root})")
    S.key, T.key = backlog_key(S.root), backlog_key(T.root)
    if a.date and not DATE_RE.fullmatch(a.date):
        raise TodoError(f"--date {a.date!r} is not YYYY-MM-DD")
    problems = []
    for i in dict.fromkeys(a.ids):
        if i in S.notes:
            problems.append(f"{i} is an annotation: annotations move with the cards they name")
        elif i not in S.cards:
            problems.append(f"no card {i} in {S.root}")
        elif S.cards[i].status == "moved":
            problems.append(f"{i} was already moved (`{HOST.name} show {i}` says where)")
    kinds = sorted({S.cards[i].kind for i in a.ids if i in S.cards})
    for k in kinds:
        if k not in T.kinds:
            name = S.kinds.get(k, {}).get("name", "what it is")
            add = HOST.init_kind_cmd(T.key, T.root, k, name)
            problems.append(f"kind {k} is not in {_bname(T)}'s {SETTINGS}: `{add}` adds it")
    for p in sorted({S.cards[i].priority for i in a.ids if i in S.cards} - set(T.priorities), key=str):
        problems.append(f"priority {p!r} is not one of {_bname(T)}'s {sorted(T.priorities)}")
    if problems:
        raise TodoError("\n".join(problems))
    with IdBook(T, write=not a.dry_run) as book:
        _move(a, S, T, book)
    warn_clashes(book)


def _move(a, S, T, book):
    """The rest of `move`, with T's ids open in `book` (reserved before writing the files)."""
    before_s, before_t = set(S.check()), set(T.check())
    was_next = any(S.marked_next(S.cards[i]) for i in a.ids)
    old_open = {i: c.open for i, c in S.cards.items()}       # before the stubs replace the moved cards
    plan = plan_move(S, T, a.ids, a.date or today(), renumber=a.renumber, book=book)
    histories = reviews.plan_copy(S.root, T.root, [(old.id, new.id) for old, new in plan["cards"]])
    new_cards, new_notes = [it for _, it in plan["cards"]], [it for _, it, _ in plan["notes"]]
    incoming = set(new_cards + new_notes)
    prepared = prepare((T if it in incoming else S, it, order) for it, order in plan["save"])
    if T.policy:
        for text, target in histories:
            T.policy.require(target.name, text)
    taken = [it.path for it in new_cards + new_notes if os.path.exists(it.path)]
    if taken:
        raise TodoError("these files are in the way (cards or notes the backlog could not read?): " + ", ".join(taken))
    T2 = copy.copy(T)
    T2.cards = {**T.cards, **{it.id: it for it in new_cards}}
    T2.notes = {**T.notes, **{it.id: it for it in new_notes}}
    new_problems = [f"{_bname(S)}: {p}" for p in S.check() if p not in before_s]
    new_problems += [f"{_bname(T)}: {p}" for p in T2.check() if p not in before_t]
    if new_problems:
        raise TodoError("the move would leave these problems, so nothing was written:\n" + "\n".join(new_problems))

    print(f"from {_bname(S)} ({S.root})\n  to {_bname(T)} ({T.root})")
    print(P("cards:", "bold"))
    for old, it in plan["cards"]:
        print(f"  {old.id:<7} -> {it.id:<7} {_clip(it.title, WIDTH - 22)}")
    if histories:
        print(f"{len(histories)} review event(s) to copy with their original ids")
    if plan["notes"]:
        print(P("annotations, copied (each old one gets a line saying where its copy is):", "bold"))
        for old, it, stays in plan["notes"]:
            print(f"  {old.id:<7} -> {it.id:<7} {_clip(it.title, WIDTH - 22)}")
            if stays:
                print(P(_clip(f"{'':20s}also names cards that stay: {', '.join(stays)}", WIDTH), "dim"))
    if plan["skipped"]:
        print(f"handoffs stay where they were written: {', '.join(plan['skipped'])}")
    if plan["cut"]:
        remap, by_card = plan["remap"], {}
        for ident, k, r in plan["cut"]:
            target = f"{r} -> {remap[r]}" if r in remap else r
            unblocks = k == "depends" and old_open.get(r)
            by_card.setdefault(ident, []).append(f"{k} {target}" + (" (open: no longer blocks it)" if unblocks else ""))
        print(P("links cut, each now a note on its card (links do not resolve across backlogs):", "bold"))
        for ident, links in by_card.items():
            who = f"{ident} -> {remap[ident]}" if ident in remap else f"{ident} (stays)"
            print(f"  {who:<17} {'; '.join(links)}")
    if plan["records"]:
        remap, by_card = plan["remap"], {}
        for ident, r in plan["records"]:
            by_card.setdefault(ident, []).append(r)
        print(P(f"warning: decision records {_bname(T)} does not read from the same folder, each now a note on its "
                "card:", "yellow"))
        for ident, rs in by_card.items():
            print(f"  {ident + ' -> ' + remap[ident]:<17} {', '.join(rs)}")
    print(f"left in {_bname(S)}: each moved card as a stub (status moved) naming its new id, so references to the old "
          "ids still lead somewhere")
    if was_next and not any(S.marked_next(c) for c in S.cards.values()):
        print(f"warning: no card in {_bname(S)} is marked next any more (`{HOST.name} edit ID --next` marks one)")
    if a.dry_run:
        print(f"\n{len(plan['cards'])} card(s), {len(plan['notes'])} annotation(s) (dry run: nothing written)")
        return
    book.reserve()
    reviews.copy_events(histories)
    for it, order, text in prepared:
        it.save(order, text)
    print(f"\n{len(plan['cards'])} card(s), {len(plan['notes'])} annotation(s) moved, and `{HOST.name} check` finds nothing "
          "new in either backlog. Commit each backlog in its own repository, each commit naming the other's subject.")


# --- claims: who is working on what, on this machine ----------------------------------------------------------------
# A card someone works on says so twice. In its file: status active and a started date, which git carries to other
# machines and people. On this machine: a claim in claims.json (the card, where and by whom it was made, when, its
# write set), which every worktree and checkout of the repository sees at once, before anything is merged.

CLAIM_HOURS = 24        # a claim counts as a working agent's for this long after it was made or refreshed


def _record(B, name):
    parent, key, digest = _storage(B)
    if git_of(B)[0]:
        path = os.path.join(parent, "state", digest, name + ".json")
        if os.name == "nt" and not path.startswith("\\\\?\\"):
            # The digest and marker suffix can put even ordinary worktrees over MAX_PATH.
            path = "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path
        return path, key
    return os.path.join(parent, name + ".json"), checkout_of(B)[0]


def _claims_file():
    return os.path.join(HOST.state_dir(), "claims.json")


def _git(folder, *args):
    try:
        r = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def git_of(B):
    """(top, common) of backlog B, asked of git once: this checkout's top folder as git gives it, and the
    repository's common git folder (as given, relative to the backlog); (None, None) outside git."""
    if getattr(B, "_git_of", None) is None:
        out = _git(B.root, "rev-parse", "--show-toplevel", "--git-common-dir")
        lines = out.splitlines() if out else []
        B._git_of = (lines[0], lines[1]) if len(lines) == 2 else (None, None)
    return B._git_of


def checkout_of(B):
    """(repo, where) for backlog B, found once: `repo` names the backlog on this machine whichever worktree it is
    read from (the repository's common git folder and the backlog's path in the checkout; outside git, the backlog's
    folder), `where` is this checkout's top folder (outside git, the folder above the backlog)."""
    if B._checkout is None:
        top, common = git_of(B)
        if top and common:
            top = os.path.realpath(top)
            common = os.path.normcase(os.path.realpath(os.path.join(B.root, common))).replace("\\", "/")
            rel = os.path.relpath(os.path.realpath(B.root), top).replace("\\", "/")
            B._checkout = (f"{common}|{rel}", top)
        else:
            B._checkout = (os.path.normcase(os.path.realpath(B.root)).replace("\\", "/"), os.path.dirname(B.root))
    return B._checkout


def _age(e):
    try:
        return datetime.datetime.now() - datetime.datetime.fromisoformat(e["time"])
    except (KeyError, TypeError, ValueError):
        return None


def _claims_at(path, shared=False):
    try:
        entries = state.read(path, "claims", list, shared=shared) or []
    except state.StateError:
        if shared:
            raise
        return []
    limit = datetime.timedelta(hours=CLAIM_HOURS)
    live = []
    for e in entries:
        if (not isinstance(e, dict) or not isinstance(e.get("card"), str) or not e.get("repo")
                or not isinstance(e.get("writes", []), list) or _age(e) is None):
            if shared:
                raise TodoError(f"invalid claim in {path}")
        elif _age(e) <= limit:
            if ("branch" in e or "base" in e) and not all(
                    isinstance(e.get(k), str) and e[k].isprintable() for k in ("branch", "base")):
                raise TodoError("invalid branch claim")
            live.append(e)
    return live


def _read_claims(B, homes=()):
    path, key = _record(B, "claims")
    if not git_of(B)[0]:
        return _claims_at(path)
    entries = _claims_at(path, shared=True)
    if any(e["repo"] != key for e in entries):
        raise TodoError(f"unexpected backlog key in {path}")
    if not entries and not os.path.exists(path):
        homes = [HOST.state_dir(), *homes]
    legacy = checkout_of(B)[0]
    for home in dict.fromkeys(homes):
        old = os.path.join(home, "claims.json")
        for e in _claims_at(old, shared=True):
            if e.get("repo") != legacy:
                continue
            e["repo"] = key
            same = next((x for x in entries if (x["card"], x.get("name")) == (e["card"], e.get("name"))), None)
            if same and same != e:
                raise TodoError(f"conflicting claims for {e['card']} {e.get('name', '')} in {old} and {path}")
            if not same:
                entries.append(e)
    return entries


@contextmanager
def _locked(B, path):
    if git_of(B)[0]:
        with state.locked(path):
            yield
    else:
        lock = path + ".lock"
        _take_lock(lock)
        try:
            yield
        finally:
            _drop_lock(lock)


def _take_lock(lock):
    """Hold the lock file `lock` (made beside the state it guards), waiting up to 10 s; one left by a run that died
    (older than 30 s) is taken over."""
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    deadline = time.monotonic() + 10
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return
        except OSError:
            try:
                if time.time() - os.path.getmtime(lock) > 30:      # left by a run that died
                    os.remove(lock)
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TodoError(f"{lock} is held by another run: try again (delete it if nothing is running)") from None
            time.sleep(0.05)


def _drop_lock(lock):
    try:
        os.remove(lock)
    except OSError:
        pass


@contextmanager
def _Claims(B):
    path, _ = _record(B, "claims")
    with _locked(B, path):
        entries = _read_claims(B)
        yield entries
        state.write(path, {"claims": entries}, shared=bool(git_of(B)[0]))


def _live_here(B, e):
    c = B.cards.get(e.get("card"))
    return c is not None and c.workable


def live_claims(B):
    """The live claims on backlog B's cards, from every worktree of its repository on this machine (read once)."""
    if B._claims is None:
        entries = _read_claims(B)
        repo = _record(B, "claims")[1] if entries else ""
        B._claims = [e for e in entries if e.get("repo") == repo and _live_here(B, e)]
    return B._claims


def observed_claim(B, entry):
    """One read per branch pair in a backlog snapshot, never written into the claim store."""
    data = {k: entry.get(k, "") for k in ("name", "where", "who", "time", "writes")}
    if "branch" in entry or "base" in entry:
        pair = entry.get("branch"), entry.get("base")
        cache = B.__dict__.setdefault("_observations", {})
        if pair not in cache:
            cache[pair] = branch_claims.observe(git_of(B)[0], backlog_owner(B.root)[1], *pair)
        data["observed"] = cache[pair]
    return data


def taken(B, c):
    """Whether someone is working on the card: its file says active, or a live claim on this machine does."""
    return c.workable and (c.status == "active" or any(e["card"] == c.id for e in live_claims(B)))


def claim_desc(B, e):
    """A claim in words: `as wp-b, here, by a model, 2 h ago` (here: made in this checkout; else its folder)."""
    hours = int((_age(e) or datetime.timedelta()).total_seconds() // 3600)
    here = e.get("where") and _same(e["where"], checkout_of(B)[1])
    bits = [f"as {e['name']}" if e.get("name") else "", "here" if here else f"in {e.get('where') or '?'}",
            f"by {e['who']}" if e.get("who") else "", f"{hours} h ago" if hours else "under 1 h ago"]
    return ", ".join(b for b in bits if b)


def taken_desc(B, c):
    es = [e for e in live_claims(B) if e["card"] == c.id]
    return f"{c.id} " + ("; ".join(claim_desc(B, e) for e in es) if es else f"since {c.started or '?'}")


def _who(a):
    return getattr(a, "who", None) or _env(HOST.env_who)[1]


def mark_active(B, c):
    """Write status active (and started) to an open card's file; False when it is not plainly open."""
    if c.status != "open":
        return False
    c.meta["status"] = "active"
    c.meta["started"] = c.started or today()
    publish([(B, c, CARD_FIELDS)])
    return True


def claim(B, card, name="", writes=None, who="", entries=None, *, tracking=None, report=None):
    """Record a claim on `card` (replacing the card's claim of the same name; writes None keeps that one's write set)
    and give its overlaps with the repository's other live claims, the card's other work packages included:
    [(their claim, their path, ours)]. `entries`: the list of a _Claims block already open."""
    c = B.cards.get(card)
    if c and (reason := B.claim_barrier(c)):
        raise TodoError(f"{card}: cannot claim work {reason}")
    _, repo = _record(B, "claims")
    _, where = checkout_of(B)

    def run(es):
        old = next((e for e in es if e.get("repo") == repo and e.get("card") == card and e.get("name", "") == name),
                   None)
        if old:
            es.remove(old)
        ws = list(writes) if writes is not None else list((old or {}).get("writes", []))
        binding = tracking if tracking is not None else {k: old[k] for k in ("branch", "base") if old and k in old}
        current = {"repo": repo, "card": card, "name": name, "where": where, "who": who or (old or {}).get("who", ""),
                   "writes": ws, "time": datetime.datetime.now().isoformat(timespec="seconds"), **binding}
        es.append(current)
        return current

    if entries is not None:
        current = run(entries)
    else:
        with _Claims(B) as entries:
            current = run(entries)
    B._claims = None
    B.__dict__.pop("risks", None)
    B.__dict__.pop("_observations", None)
    # Only a recorded brief needs collision warnings. Never run Git while holding the claims lock.
    if writes is None:
        return []

    def paths(entry):
        data = observed_claim(B, entry)
        obs = data.get("observed")
        if report and obs and (entry is current or obs["issues"]):
            report(entry, obs)
        declared = dict.fromkeys(data["writes"])
        extra = dict.fromkeys(path for path in branch_claims.paths(data) if path and path not in declared)
        return declared, extra

    ours, observed = paths(current)
    clashes = []
    for other in entries:
        if other is current or other.get("repo") != repo or not _live_here(B, other):
            continue
        theirs, changed = paths(other)
        clashes.extend((other, path, own) for path in theirs for own in ours if paths_overlap(path, own))
        for left, right in ((theirs, observed), (changed, ours)):
            clashes.extend((other, path, own) for path in left for own in right
                           if paths_overlap(path.casefold(), own.casefold()))
        if changed and observed:
            clashes.extend((other, path, own) for path, own in overlap.file_pairs(changed, observed))
    return clashes


def release(B, card, names=None):
    """Take the card's claims (or those named) off the record: their agents are done. Gives the names removed."""
    _, repo = _record(B, "claims")
    with _Claims(B) as es:
        gone = [e for e in es if e.get("repo") == repo and e.get("card") == card
                and (names is None or e.get("name", "") in names)]
        for e in gone:
            es.remove(e)
    B._claims = None
    B.__dict__.pop("risks", None)
    return [e.get("name", "") for e in gone]


# --- ids: a number never given twice in one repository on this machine ----------------------------------------------
NOTES_KEY = "notes"


def _read_ids(path, shared=False):
    repos = state.read(path, "repos", dict, shared=shared)
    if repos is not None:
        for tops in repos.values():
            if not isinstance(tops, dict) or any(type(n) is not int or n < 0 for n in tops.values()):
                raise TodoError(f"invalid counters in {path}")
    return repos


def _id_key(ident, note=False):
    """(the record's key, the number) of a card id (T-6: T, 6) or an annotation id (N-3: notes, 3); (None, 0) for
    anything else."""
    m = (NOTE_RE if note else ID_RE).match(ident)
    if not m:
        return None, 0
    return (NOTES_KEY, int(m.group(1))) if note else (m.group(1), int(m.group(2)))


def _front_title(text):
    """The title in a card file's front matter, or "" when it has none that reads."""
    text = text.replace("\r\n", "\n").lstrip("﻿")
    if not text.startswith(FENCE + "\n"):
        return ""
    end = text.find("\n" + FENCE, len(FENCE))
    try:
        title = tomllib.loads(text[len(FENCE) + 1:end if end >= 0 else len(text)]).get("title", "")
    except tomllib.TOMLDecodeError:
        return ""
    return title if isinstance(title, str) else ""


def _scan(folder, *args, data=None):
    """Unlike the optional Git views, allocation must distinguish an empty result from failure."""
    try:
        return subprocess.run(["git", "-C", folder, *args], capture_output=True, input=data,
                              timeout=60, check=True).stdout
    except (OSError, subprocess.SubprocessError) as e:
        raise TodoError(f"cannot scan {folder} with git {args[0]}: {e}") from e


NOT_COMMITTED = " (not committed)"     # ends a `where` of seen_elsewhere for a file git does not have yet


def _not_committed(top, prefix):
    """The paths (from the top, / separators) of the files under `prefix` in the worktree at `top` that git has not
    been told of."""
    listing = _scan(top, "ls-files", "--others", "--exclude-standard", "--full-name", "--", prefix or ".").decode("utf8", "replace")
    return set(listing.splitlines())


def seen_elsewhere(B, details=True):
    """(cards, top, prefix): the cards and annotations of backlog B's repository outside this checkout, {(key,
    number): {(id, title): [where]}}, from the backlog folder of every other worktree on disk (a file not committed
    there says so: NOT_COMMITTED) and of every local and remote-tracking branch; this checkout's top folder; and the
    backlog folder's path from it ("todo/"). ({}, None, "") outside git."""
    top = git_of(B)[0]
    if not top:
        return {}, None, ""
    rel = os.path.relpath(os.path.realpath(B.root), os.path.realpath(top)).replace("\\", "/")
    prefix = "" if rel == "." else rel + "/"
    out = {}

    def add(path, title, where):
        name = os.path.splitext(os.path.basename(path))[0]
        note = os.path.basename(os.path.dirname(path)) == "notes"
        key = _id_key(name, note)
        if key[0]:
            out.setdefault(key, {}).setdefault((name, title), []).append(where)
    for line in _scan(B.root, "worktree", "list", "--porcelain", "-z").split(b"\0"):
        if not line.startswith(b"worktree "):
            continue
        wt = os.fsdecode(line[len(b"worktree "):])
        if _same(wt, top):
            continue
        os.stat(wt)
        folder = os.path.join(wt, rel)
        new = _not_committed(wt, prefix) if details else set()
        for sub in ("", "notes"):
            directory = os.path.join(folder, sub)
            try:
                names = os.listdir(directory)
            except FileNotFoundError:
                continue
            for name in names:
                if not name.endswith(".md") or (sub and not name.startswith("N-")):
                    continue
                path = os.path.join(directory, name)
                mark = NOT_COMMITTED if prefix + os.path.relpath(path, folder).replace("\\", "/") in new else ""
                title = ""
                if details:
                    with open(path, encoding="utf-8-sig", errors="replace") as f:
                        title = _front_title(f.read())
                add(path, title, f"worktree {wt}{mark}")
    blobs = {}
    refs = _scan(B.root, "for-each-ref", "--format=%(objectname) %(refname)", "refs/heads", "refs/remotes")
    tips = {}
    for line in refs.decode("utf8", "replace").splitlines():
        tip, ref = line.split(" ", 1)
        tips.setdefault(tip, []).append("branch " + ref.removeprefix("refs/heads/").removeprefix("refs/remotes/"))
    for tip, locations in tips.items():
        listing = _scan(top, "ls-tree", "-rz", "--full-tree", tip, "--", prefix or ".")
        for line in listing.split(b"\0"):
            if not line:
                continue
            meta, raw = line.split(b"\t", 1)
            path = os.fsdecode(raw)
            rest = path[len(prefix):]
            _, kind, sha = meta.split()
            if kind == b"blob" and path.startswith(prefix) and (
                    "/" not in rest or (rest.startswith("notes/") and rest.count("/") == 1)):
                if details:
                    blobs.setdefault(sha, []).extend((path, where) for where in locations)
                else:
                    add(path, "", locations[0])
    if blobs:
        data = _scan(B.root, "cat-file", "--batch", data=b"".join(sha + b"\n" for sha in blobs))
        pos = 0
        for sha, paths in blobs.items():
            nl = data.index(b"\n", pos)
            head = data[pos:nl].split()
            if len(head) != 3 or head[0] != sha:
                raise TodoError(f"incomplete git cat-file output in {top}")
            pos = nl + 1
            end = pos + int(head[2])
            title = _front_title(data[pos:end].decode("utf-8-sig", "replace"))
            pos = end + 1
            for path, where in paths:
                add(path, title, where)
    return out, top, prefix


class IdBook:
    """Hold the allocation lock through validation, reservation and publication."""

    def __init__(self, B, write=True, *, homes=(), repair=False, inspect=False):
        self.B, self.write, self.clashes = B, write, []
        self.homes, self.repair, self.inspect = list(homes), repair, inspect
        self.path, self.repo = _record(B, "ids")
        self.shared = bool(git_of(B)[0])
        self.lock = _locked(B, self.path) if write else nullcontext()

    def __enter__(self):
        self.lock.__enter__()
        try:
            self._load()
            return self
        except BaseException:
            self.lock.__exit__(*sys.exc_info())
            raise

    def _load(self):
        try:
            self.repos = _read_ids(self.path, self.shared) or {}
            if self.shared and self.repo not in self.repos and os.path.exists(self.path):
                raise TodoError(f"missing backlog key in {self.path}")
        except (state.StateError, TodoError) as e:
            if not self.repair:
                raise TodoError(f"{e}. Inspect with state --repair --dry-run before restoring counters") from e
            print(f"recovering counters: {e}", file=sys.stderr)
            self.repos = {}
        first = self.repo not in self.repos
        self.top = dict(self.repos.get(self.repo, {}))
        if first and self.shared:
            self.homes.insert(0, HOST.state_dir())
        for home in self.homes:
            old = _read_ids(os.path.join(home, "ids.json")) or {}
            for key, n in old.get(checkout_of(self.B)[0], {}).items():
                self._raise(self.top, key, n)
        self.local = {}
        for ident in self.B.cards:
            self._raise(self.local, *_id_key(ident))
        for ident in self.B.notes:
            self._raise(self.local, *_id_key(ident, note=True))
        for key, n in self.local.items():
            self._raise(self.top, key, n)
        details = first or self.inspect
        self._seen = seen_elsewhere(self.B, details)
        for key, n in self._seen[0]:
            self._raise(self.top, key, n)
        if details:
            self._seed()

    def reserve(self):
        if not self.write:
            raise TodoError("cannot reserve numbers during a dry run")
        self.repos[self.repo] = self.top
        state.write(self.path, {"repos": self.repos}, shared=self.shared)

    @staticmethod
    def _raise(tops, key, n):
        if key:
            tops[key] = max(tops.get(key, 0), n)

    def used_elsewhere(self):
        """The ids of the cards and annotations in the repository's other worktrees and branches (read once)."""
        return {ident for cards in self._seen[0].values() for ident, _ in cards}

    def _seed(self):
        seen, top, prefix = self._seen
        mine_new = _not_committed(top, prefix) if top else set()
        for (key, n), cards in sorted(seen.items()):
            here = self.B.cards.get(f"{key}-{n}") if key != NOTES_KEY else self.B.notes.get(f"N-{n}")
            titles = {t for (_, t) in cards if t} | ({here.title} if here is not None and here.title else set())
            if len(titles) > 1 and self._made(top, prefix, key, n, cards, here, mine_new) > 1:
                ident = here.id if here is not None else next(iter(cards))[0]
                where = ([f'"{here.title}" here'] if here is not None else []) + [
                    f'"{t}" in {", ".join(ws[:2])}{" and more" if len(ws) > 2 else ""}'
                    for (_, t), ws in sorted(cards.items()) if t and (here is None or t != here.title)]
                self.clashes.append(f"{ident} is {len(titles)} different cards: {'; '.join(where)}")

    @staticmethod
    def _made(top, prefix, key, n, cards, here, mine_new):
        """How many times a card (or annotation) of this id was made: the commits that added its file, on any branch,
        and the distinct titles it has where it is not committed yet. A card renamed on one branch was made once."""
        path = prefix + (f"notes/N-{n}.md" if key == NOTES_KEY else f"{key}-{n}.md")
        adds = set(_scan(top, "log", "--all", "--diff-filter=A", "--format=%H", "--", path).split())
        new = {t for (_, t), ws in cards.items() if any(w.endswith(NOT_COMMITTED) for w in ws)}
        if here is not None and path in mine_new:
            new.add(here.title)
        return len(adds) + len(new)

    def next(self, key):
        n = self.top.get(key, 0) + 1
        self.top[key] = n
        return f"N-{n}" if key == NOTES_KEY else f"{key}-{n}"

    def next_note(self):
        return self.next(NOTES_KEY)

    def take(self, ident, note=False):
        self._raise(self.top, *_id_key(ident, note))

    def passed(self, ident, note=False):
        """Words for the numbers below `ident` that this checkout has no card for, because they were given elsewhere
        (in another worktree, on a branch): "" when it follows this checkout's own."""
        key, n = _id_key(ident, note)
        mine = self.local.get(key, 0)
        if n <= mine + 1:
            return ""
        kind = "N" if key == NOTES_KEY else key
        gap = f"{kind}-{mine + 1}" if n == mine + 2 else f"{kind}-{mine + 1} to {kind}-{n - 1}"
        return f"{gap} given already in another worktree or on a branch"

    def __exit__(self, *exc):
        return self.lock.__exit__(*exc)


def warn_clashes(book):
    for c in book.clashes:
        print(f"warning: {c}. Ids are given on this machine so that this does not happen again; this one came before "
              "that, so rename one of them by hand.", file=sys.stderr)


# --- stale: open cards whose files changed since the card was last edited --------------------------------------------
# A card describes code as it was when written; a fresh session believes it. The files a card names are its `files`,
# the paths in backticks in its text, and a backticked name that is the name or the stem of exactly one file git
# tracks (`Program.cs`, `ScaleTests`). What changed is counted from the last commit that changed the card's file to
# the working tree: files deleted or moved, lines changed, commits. Advisory: never part of `check`.

STALE_LINES = 50                 # this many lines changed (added and deleted) and a card is called stale
_NAME_REF = re.compile(r"`([A-Za-z_][\w.-]*)`")


class GitView:
    """What git says of backlog B's repository, read once for many cards: its top folder, the files it tracks, and
    the last commit that changed each card's file. `top` is None outside git."""

    def __init__(self, B):
        self.B, self.top = B, git_of(B)[0]
        self.prefix, self._tracked, self._then = "", None, {}
        if self.top:
            rel = os.path.relpath(os.path.realpath(B.root), os.path.realpath(self.top)).replace("\\", "/")
            self.prefix = "" if rel == "." else rel + "/"

    def _index(self, listing):
        paths = [p for p in listing.splitlines() if not (self.prefix and p.startswith(self.prefix))]
        names, stems = {}, {}
        for p in paths:
            base = p.rsplit("/", 1)[-1]
            names.setdefault(base, []).append(p)
            stems.setdefault(base.split(".", 1)[0], []).append(p)
        return set(paths), names, stems

    def tracked(self, commit=None):
        """(the tracked paths, {name: [paths]}, {stem: [paths]}), the backlog's own files left out: now, or in a
        commit."""
        if commit:
            if commit not in self._then:
                self._then[commit] = self._index(_git(self.top, "ls-tree", "-r", "--name-only", "--full-tree",
                                                      commit) or "")
            return self._then[commit]
        if self._tracked is None:
            self._tracked = self._index(_git(self.top, "ls-files") or "")
        return self._tracked

    @cached_property
    def history(self):
        from .card_history import History
        return History(self.top, self.prefix)

    def base(self, c):
        """Keep the committer's calendar date for the existing stale report."""
        if revision := self.history.revisions.get(self.history.path(c)):
            return revision[0], revision[1][:10]

    def card_paths(self, c, base=None):
        """The paths (from the top, / separators) of what card c names, in order: files and folders, those that
        exist and those that do not (a file it is to make, or one since deleted). A backticked name is looked for
        now, then in commit `base` (the file since moved or deleted)."""
        owner = backlog_owner(self.B.root)[1]
        out = []

        def add(p):
            if p and p not in out and not any(ch in p for ch in "*?["):
                out.append(p)

        def from_owner(p):
            full = os.path.normpath(os.path.join(owner, p))
            rel = os.path.relpath(full, self.top).replace("\\", "/")
            return None if rel.startswith("..") else rel.rstrip("/")
        for f in c.files:
            add(from_owner(f))
        text = c.title + "\n" + c.body
        for m in _PATH_REF.finditer(text):
            add(from_owner(m.group(1)))
        for m in _NAME_REF.finditer(text):
            name = m.group(1)
            if "/" in name or ID_RE.match(name):
                continue
            if "." not in name and not (name[:1].isupper() and len(name) >= 4):
                continue
            for when in (None, base):
                _, names, stems = self.tracked(when)
                hits = names.get(name) if "." in name else stems.get(name)
                if hits:
                    if len(hits) == 1:
                        add(hits[0])
                    break
        return [p for p in out if not (self.prefix and p.startswith(self.prefix))]

    def report(self, c, min_lines=STALE_LINES):
        """What changed in card c's files since it was last edited: {"base", "date", "paths", "gone": {path: what
        became of it}, "lines", "files", "commits", "stale"}; None when the card was never committed or names
        nothing."""
        if not self.top:
            return None
        base = self.base(c)
        paths = self.card_paths(c, base[0] if base else None)
        if not base or not paths:
            return None
        tracked = self.tracked()[0]
        folders_now = {p for p in paths if p not in tracked and any(t.startswith(p + "/") for t in tracked)}
        spec = [p for p in paths if p not in folders_now]
        gone, lines, files = {}, 0, 0
        if spec:
            diff = _git(self.top, "diff", "-M", "--raw", "--numstat", base[0], "--", *spec) or ""
            for ln in diff.splitlines():
                if ln.startswith(":"):
                    meta, _, path = ln.partition("\t")
                    if meta.split()[-1].startswith("D"):
                        named = next((p for p in spec if path == p or path.startswith(p + "/")), path)
                        gone.setdefault(named, []).append(path)
                else:
                    added, deleted, *_ = ln.split("\t") + ["", ""]
                    if added.isdigit() and deleted.isdigit():
                        lines += int(added) + int(deleted)
                        files += 1
        if gone:
            renames = _git(self.top, "diff", "-M", "--name-status", "--diff-filter=R", base[0]) or ""
            moved = {}
            for ln in renames.splitlines():
                bits = ln.split("\t")
                if len(bits) == 3:
                    moved[bits[1]] = bits[2]
            for named, olds in list(gone.items()):
                if named in moved:
                    gone[named] = f"moved to {moved[named]}"
                elif len(olds) == 1 and olds[0] == named:
                    gone[named] = "deleted"
                else:
                    gone[named] = f"deleted, with the {len(olds)} file(s) in it"
        commits = int(_git(self.top, "rev-list", "--count", f"{base[0]}..HEAD", "--", *spec) or 0) if spec else 0
        return {"base": base[0], "date": base[1], "paths": paths, "gone": gone, "lines": lines, "files": files,
                "commits": commits, "stale": bool(gone) or lines >= min_lines}


def stale_words(r):
    """A report in words: `src/a.cs deleted; 240 lines in 3 files, 7 commits`."""
    bits = [f"{p} {what}" for p, what in r["gone"].items()]
    if r["lines"]:
        bits.append(f"{r['lines']} lines in {r['files']} file(s)")
    if r["commits"]:
        bits.append(f"{r['commits']} commit(s)")
    return "; ".join(bits) or "nothing"


def stale_line(G, c):
    """The line `show` and `pick` print for a stale card, or None."""
    r = G.report(c) if G is not None else None
    if not r or not r["stale"]:
        return None
    return (f"stale? since it was last edited ({r['date']}, {r['base'][:7]}): {stale_words(r)} "
            f"(`{HOST.name} stale`)")


def _decision_report(view, args):
    from .decision_drift import compare
    backlog = view.B
    if args.diff:
        card = backlog.cards.get(args.diff)
        if card is None:
            raise TodoError(f"Expected a card ID, got {args.diff!r}")
        cards = [card]
    else:
        cards = sorted((c for c in backlog.cards.values() if c.open and c.decisions), key=backlog.sort_key)
    reports = compare(view, cards)
    rows = []
    for card in cards:
        report = reports[card.id]
        if not (args.diff or args.all or report.changes or report.unknown):
            continue
        rows.append(dict(id=card.id, base=report.base, decision_drift=report.drift, unavailable=report.unknown,
                         changes=[dict(id=c.ident, reason=c.reason, before=c.old_path, after=c.new_path)
                                  for c in report.changes]))
        if args.diff:
            rows[-1]["diff"] = report.diff()
    if FMT == "json":
        return print_json(rows)
    for row in rows:
        report = reports[row["id"]]
        card = backlog.cards[row["id"]]
        print(f"{P(card.id, 'bold')}  {card.title}")
        since = f" since {report.base[:7]}" if report.base else ""
        print(f"  Decisions{since}: " + (report.summary() or "no changes"))
        if args.diff and row["diff"]:
            print("".join(c if c.isprintable() or c in "\n\t" else "�" for c in row["diff"]))
        elif report.changes:
            print(f"  {HOST.name} stale --diff {row['id']}")
    if not rows:
        print("No changed citations on open cards.")


def cmd_stale(a):
    B = _load(a)
    G = GitView(B)
    if a.decisions or a.diff:
        return _decision_report(G, a)
    if not G.top:
        raise TodoError(f"{B.root} is not in a git repository: stale counts changes since a card's last commit")
    cs = sorted((c for c in B.cards.values() if c.open), key=B.sort_key)
    reports = [(c, G.report(c, a.min_lines)) for c in cs]
    shown = [(c, r) for c, r in reports if r and (a.all or r["stale"])]
    shown.sort(key=lambda cr: (not cr[1]["gone"], -cr[1]["lines"]))
    if FMT == "json":
        return print_json([{"id": c.id, **r} for c, r in shown])
    w = id_width([c for c, _ in shown])
    for c, r in shown:
        print(one_line(B, c, w))
        print(P(f"{'':{w}}   since {r['date']} ({r['base'][:7]}): ", "dim") + stale_words(r))
    named = sum(r is not None for _, r in reports)
    print(P(f"\n{len(shown)} of {len(cs)} open card(s) "
            + ("shown" if a.all else f"changed under them (deleted or moved files, or {a.min_lines} lines or more)")
            + f"; {named} name files git has, {len(cs) - named} name none or are not committed"
            + ("" if a.all else "; --all shows every one"), "dim"))


# --- todo brief -----------------------------------------------------------------------------------------------------

# A document named in a card's text, maybe with a section: `INTIMACY.md 8`, `CONFIG.md 9`, `ASSET3D.md 7.1b`
_DOC_REF = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.md)(?:,? (?:sections? )?(\d+(?:\.\d+)*[a-z]?(?:-\d+(?:\.\d+)*)?)\b)?")
_PATH_REF = re.compile(r"`([\w.-]+(?:/[\w.-]+)+/?)`")


def _norm_path(p, base):
    """A write-set path as the brief and the overlap check use it: relative to the owner's folder, / separators."""
    a = os.path.abspath(os.path.join(base, p))
    rel = os.path.relpath(a, base) if os.path.commonpath([a, os.path.abspath(base)]) == os.path.abspath(base) else a
    return rel.replace("\\", "/") + ("/" if p.endswith(("/", "\\")) and not rel.endswith("/") else "")


def paths_overlap(a, b):
    """Whether two write-set entries can name one file: equal, one a folder holding the other, or a glob matching."""
    a, b = a.rstrip("/"), b.rstrip("/")
    return (a == b or a.startswith(b + "/") or b.startswith(a + "/") or fnmatch.fnmatch(a, b)
            or fnmatch.fnmatch(b, a))


def _find_file(name, base):
    """Every file called `name` under `base` (the folders HOST.skip_dir names skipped), as paths relative to it."""
    out = []
    for d, dirs, files in os.walk(base):
        dirs[:] = sorted(x for x in dirs if not HOST.skip_dir(x))
        if name in files:
            out.append(os.path.relpath(os.path.join(d, name), base).replace("\\", "/"))
    return out


def card_references(c, base, extra=(), records=()):
    """[(reference, why)]: what a card points an agent at, each once and in order: the --read ones, the decision
    records the card names (records: [(path relative to base, or the id of a record not found; why)]), the host's own
    documents as it names them (HOST.docs_cmd, HOST.doc_ref), other Markdown documents and backticked paths found
    under `base`, then the card's files. Named, never copied: the agent reads each section itself."""
    out, seen, paths = [], set(), set()

    def add(ref, why, path=None, sec=None):
        """ref: a command or path (shown as code), sec: a section of it, path: the file it is, for the dedupe."""
        shown = f"`{ref}`" + (f" section {sec}" if sec else "")
        named = {os.path.basename(p) for p in paths}
        if not sec and path and (path in paths or os.path.basename(path) in named):
            return                      # a file already listed (with a section, or by its full path)
        if shown not in seen:
            seen.add(shown)
            paths.add(path or ref)
            out.append((shown, why))
    for r in extra:
        add(r, "given")
    for r, why in records:
        add(r, why, path=r)
    text = c.title + "\n" + c.body
    for m in HOST.docs_cmd.finditer(text) if HOST.docs_cmd else ():
        add(m.group(0), "the card names it")
    for m in _DOC_REF.finditer(text):
        name, sec = m.group(1), m.group(2)
        ref = HOST.doc_ref(name, sec)
        if ref:
            add(ref, "the card names it")
            continue
        hits = [name] if os.path.isfile(os.path.join(base, name)) else [] if "/" in name else _find_file(name, base)
        where = hits[0] if len(hits) == 1 else name
        why = "the card names it" if len(hits) == 1 else (
            f"the card names it; not found under {base}" if not hits else f"the card names it; several: {', '.join(hits)}")
        add(where, why, path=where, sec=sec)
    for m in _PATH_REF.finditer(text):
        if os.path.exists(os.path.join(base, m.group(1))):
            add(m.group(1), "the card names it")
    for f in c.files:
        add(f, "the card's files", path=f)
    return out


GENERIC_RULES = """\
No agent brief was found ({path}), so these are the rules:

- Write only the files of your write set, and the new files it needs. A change you need in another file: describe it
  in your report (the file, where, the exact text); the coordinator applies it.
- Never commit, stage or stash.
- Before you report, run the repository's validation (its CLAUDE.md says which) and read the results.

Your final report (your last message): the files you created and changed; what you built, in plain terms; the exact
edits needed in files you don't own; what the validation said; anything uncertain or untested."""


def render_brief(B, c, writes, refs, owner_key, owner_dir, extra_text=""):
    """The prompt for an agent starting on card `c`: who it works for, its write set, what to read, the card in full
    (handoffs left out: they are the coordinator's), then the agent brief (the file the backlog's todo.toml names,
    else the host's), or the generic rules without one; then what the host adds (Host.brief_extra)."""
    where = f"{B.name or owner_key or 'the'} backlog" if not owner_key else f"{owner_key}'s backlog"
    out = [f"# Task: {c.id} {c.title}", "",
           f"You are an agent starting on one card of {where}, in `{owner_dir}`. The coordinator that started you owns "
           "the plan, the shared files, the backlog and the commits. Read this whole prompt before you begin.", "",
           "## Your write set", ""]
    if writes:
        out += ["Only these (paths relative to the folder above), and the new files they need:", ""]
        out += [f"- `{w}`" for w in writes]
        out += ["", "Everything else is read-only to you, the backlog included."]
    else:
        out.append("(None given yet: ask the coordinator for yours before you write anything.)")
    if refs:
        out += ["", "## Read first", ""]
        out += [f"- {r}" + ("" if why in ("given", "the card names it") else f" ({why})") for r, why in refs]
        out += ["", HOST.read_hint]
    handoffs = {n.id for n in B.notes.values() if n.handoff}
    out += ["", "## The card", "", _demote(show_card(B, c, skip_notes=handoffs).strip("\n"), 1)]
    brief_file = (B.brief_file or HOST.brief_file).replace("\\", "/")
    brief = os.path.join(owner_dir, *brief_file.split("/"))
    if os.path.isfile(brief):
        with open(brief, encoding="utf-8-sig") as f:
            lines = [ln for ln in f.read().replace("\r\n", "\n").split("\n")
                     if not ln.startswith(HOST.brief_skip)]
        while lines and not lines[0].startswith("## "):
            lines.pop(0)                # the title, and the opening that speaks to the coordinator
        out += ["", f"## The agent brief ({brief_file})", "", _demote("\n".join(lines).strip("\n"), 1)]
    else:
        out += ["", "## Rules", "", GENERIC_RULES.format(path=brief)]
    if extra_text.strip():
        out += ["", extra_text.strip("\n")]
    return "\n".join(out) + "\n"


def cmd_brief(a):
    B = _load(a)
    if a.id not in B.cards:
        B.get(a.id)
        raise TodoError(f"{a.id} is an annotation: brief a card")
    c = B.cards[a.id]
    tracking = None
    if a.branch is not None or a.base is not None or a.no_branch:
        if a.finish is not None or a.no_record or not a.writes:
            raise TodoError("branch options require a recorded brief with --writes")
        if a.no_branch:
            if a.base is not None:
                raise TodoError("--no-branch cannot be used with --base")
            tracking = {}
        else:
            top = git_of(B)[0]
            if (not top or a.branch == a.base or not branch_claims.valid(top, a.branch)
                    or not branch_claims.valid(top, a.base)):
                raise TodoError("use --branch and --base with two distinct local Git branch names")
            tracking = dict(branch=a.branch, base=a.base)
    if a.finish is not None:
        have = sorted(e.get("name", "") for e in live_claims(B) if e["card"] == c.id)
        missing = [n for n in a.finish if n not in have]
        if missing or not have:
            raise TodoError(f"{c.id} has no live claim" + (f" named {', '.join(missing)}" if missing else "")
                            + (f" (it has: {', '.join(n or '(unnamed)' for n in have)})" if have else ""))
        gone = release(B, c.id, a.finish or None)
        print(f"{c.id}: finished {len(gone)} claim(s)" + (f" ({', '.join(n or 'unnamed' for n in gone)})")
              + f"; the card is still {c.status}" + (f" (`{HOST.name} done {c.id}` closes it)" if c.open else ""))
        return
    reader = _office_reader(a, B)
    if reader:
        B = reader.view(reader.local)
    if not c.open:
        print(f"{HOST.name} brief: {c.id} is {c.status}", file=sys.stderr)
    key, owner = backlog_owner(B.root)
    extra = HOST.brief_extra(a, B, c, owner) or {}
    writes = list(dict.fromkeys(_norm_path(w, owner) for w in [*a.writes, *extra.get("writes", [])]))
    if B.private_blockers(c):
        if writes:
            raise TodoError(f"{c.id}: unresolved private dependencies, omit --writes for a read-only brief")
        print(f"# Read-only brief for {c.id} (unresolved private dependencies)\n\n" + md_card(B, c))
        return
    if reason := B.claim_barrier(c):
        if writes:
            raise TodoError(f"{c.id}: {reason}, omit --writes for a read-only brief")
        print(f"# Read-only brief for {c.id} ({reason})\n\n" + md_card(B, c))
        return
    recs = [(B.record_path(r), "a decision record the card names") if r else
            (i, f"a decision record the card names; not found in {B.decisions_dir() or 'a [decisions] folder'}")
            for i, r in B.card_records(c)]
    refs = card_references(c, owner, a.read, recs)
    print(render_brief(B, c, writes, refs, key, owner, extra.get("text", "")), end="")
    if not writes:
        print(f"{HOST.name} brief: no --writes: the prompt asks the agent to get its write set from you first "
              "(nothing recorded)", file=sys.stderr)
        return
    if a.no_record:
        return

    def report(entry, obs):
        warning = "warning: " if obs["issues"] else ""
        label = entry["card"] + (f" as {entry['name']}" if entry.get("name") else "")
        print(f"{HOST.name} brief: {warning}{label} tracking {branch_claims.summary(obs)}", file=sys.stderr)

    clashes = claim(B, c.id, a.name or "", writes, _who(a), tracking=tracking, report=report)
    if mark_active(B, c):
        print(f"{HOST.name} brief: {c.id} is now active (its card file changed; `{HOST.name} done {c.id}` closes it, "
              f"`{HOST.name} brief {c.id} --finish` ends this claim alone)", file=sys.stderr)
    for e, theirs, ours in clashes:
        source = "in the write set briefed for" if theirs in e.get("writes", []) else f"observed on {e['branch']} for"
        print(f"{HOST.name} brief: warning: {ours} overlaps {theirs}, {source} {e['card']} "
              f"({claim_desc(B, e)}): parallel agents need disjoint write sets (`{HOST.name} brief {e['card']} --finish` "
              "when that agent is done)", file=sys.stderr)


# --- import ---------------------------------------------------------------------------------------------------------

CARD_HEAD = re.compile(r"^### (~~)?([A-Z][A-Za-z]*-\d+)\b\s*(.*)$")
INDEX_DONE = re.compile(r"^\|\s*~~([A-Z][A-Za-z]*-\d+)~~")
TRAILING_PAREN = re.compile(r"\s*\(([^()]*\d{4}-\d{2}-\d{2}[^()]*)\)\s*$")


def _blocks(body):
    out = []
    for ln in body.split("\n"):
        new = ln.startswith("- ") or ln.startswith("#") or (ln and not ln.startswith(" ") and out and out[-1][-1] == "")
        if new or not out:
            out.append([ln])
        else:
            out[-1].append(ln)
    return out


def _bullet_text(block, label):
    first = block[0][len(f"- **{label}:**"):].strip()
    rest = [ln[2:] if ln.startswith("  ") else ln for ln in block[1:]]
    return "\n".join([first] + rest).strip("\n")


def parse_markdown(text, default_date):
    """(cards, annotations, kinds) from a Markdown backlog. cards: [{meta, body}], annotations: [{meta, body}]."""
    lines = text.replace("\r\n", "\n").split("\n")
    segs, cur, buf = [], ("pre", ""), []
    for ln in lines:
        m = CARD_HEAD.match(ln)
        g = None if m else re.match(r"^## (.+?)\s*$", ln)
        if m or g:
            segs.append((cur, buf))
            cur, buf = (("card", (m.group(2), m.group(3), bool(m.group(1)))) if m else ("group", g.group(1))), []
        else:
            buf.append(ln)
    segs.append((cur, buf))

    def clean(b):
        t = "\n".join(b).strip("\n")
        return re.sub(r"(\n\s*---\s*)+$", "", t).strip("\n")

    index_done, kinds, notes, front = set(), {}, [], []
    for (kind, val), b in segs:
        if kind == "group" and val.lower().startswith("quick index"):
            index_done |= {INDEX_DONE.match(ln).group(1) for ln in b if INDEX_DONE.match(ln)}
    cards, group = [], None
    for (kind, val), b in segs:
        body = clean(b)
        if kind == "pre":
            if body:
                front.append(body)
        elif kind == "group":
            group = val
            km = re.match(r"^([A-Z][A-Za-z]*): (.+)$", val)
            if km:
                kinds[km.group(1)] = {"name": re.sub(r"\s*\(.*\)$", "", km.group(2)).strip()}
            if val.lower().startswith("quick index"):
                front.append(f"## {val}\n\n{body}")
            elif body:
                pinned = val.lower().startswith("status")
                d = DATE_RE.search(val)
                notes.append({"meta": {"title": (val if pinned else f"From the old backlog: {val}"),
                                       "created": d.group(0) if d else default_date, "pinned": pinned}, "body": body})
        else:
            ident, head, struck = val
            cards.append(_card(ident, head, struck or ident in index_done, body, default_date, group))
    if front:
        notes.insert(0, {"meta": {"title": "From the old backlog: its preamble and quick index", "created": default_date,
                                  "pinned": False, "handoff": False}, "body": "\n\n".join(front)})
    ids = {c["meta"]["id"] for c in cards}
    for c in cards:
        me = c["meta"]["id"]
        mentioned = set(re.findall(r"\b([A-Z][A-Za-z]*-\d+)\b", c.pop("text")))
        c["meta"]["depends"] = [d for d in c["meta"]["depends"] if d in ids and d != me]
        c["meta"]["relates"] = sorted((mentioned & ids) - {me} - set(c["meta"]["depends"]),
                                      key=lambda i: (i.split("-")[0], int(i.split("-")[1])))
    for k in {c["meta"]["kind"] for c in cards} - set(kinds):
        kinds[k] = {"name": k}
    for v in kinds.values():
        if "user" in v["name"].lower() or "person" in v["name"].lower():
            v["agent"] = False
    return cards, notes, kinds


def _card(ident, head, done, body, default_date, group):
    head = head.replace("~~", "").strip()
    paren = None
    m = TRAILING_PAREN.search(head)
    if m:
        paren, head = m.group(1), head[:m.start()].strip()
    pdates = DATE_RE.findall(paren or "")
    bdates = DATE_RE.findall(body)
    done = done or bool(paren and re.match(r"^\s*done\b", paren))
    if paren and not re.match(r"^\s*done\b", paren) and pdates:
        created = pdates[0]
    else:                 # a done card's heading gives the done date: it was made by the earliest date it mentions
        created = min(pdates + bdates) if pdates + bdates else default_date
    done_date = (pdates[0] if pdates and paren and re.match(r"^\s*done\b", paren) else created) if done else ""
    blocks, size, depends, size_text, accept, files = _blocks(body), "", [], "", "", []
    keep = []
    for b in blocks:
        first = b[0]
        if first.startswith("- **Size:**") and not size_text:
            size_text = _bullet_text(b, "Size")
            sm = re.match(r"^([SML](?:\s*[–-]\s*[SML])?)\b", size_text)
            size = sm.group(1).replace(" ", "") if sm else ""
            dm = re.search(r"\*\*Depends on:\*\*(.*)", size_text, re.S)
            # "nothing; H-7 first because ..." names cards that help, not cards that block: relates, not depends
            hard = dm and not re.match(r"^\s*(nothing|none|no\b|[–-]\s)", dm.group(1), re.I)
            depends = re.findall(r"\b([A-Z][A-Za-z]*-\d+)\b", dm.group(1)) if hard else []
            continue
        if first.startswith("- **Done when:**") and not accept:
            accept = _bullet_text(b, "Done when")
            continue
        if first.startswith(("- **Start here:**", "- **Related:**")):
            for tok in re.findall(r"`([^`\s]+)`", "\n".join(b)):
                tok = tok.rstrip(".,;:")
                if "/" in tok or re.search(r"\.(py|md|toml|txt|yml|glb|asset|gui)$", tok):
                    files.append(tok)
        keep.append(b)
    desc = "\n".join("\n".join(b) for b in keep).strip("\n")
    notes = [f"Imported {today()} from the Markdown backlog" + (f" (section: {group})" if group else "") + "."]
    if paren:
        notes.append(f"Heading note, as written: ({paren})")
    if size_text:
        notes.append(f"Size and dependencies, as written: {size_text}")
    meta = {"id": ident, "title": head, "kind": ident.split("-")[0], "priority": 3,
            "status": "done" if done else "open", "created": created, "done": done_date, "next": False,
            "size": size, "depends": depends, "relates": [], "files": list(dict.fromkeys(files))}
    pairs = [("Description", desc or "(none in the old backlog)")]
    if accept:
        pairs.append(("Acceptance criteria", accept))
    pairs.append(("Notes", "\n\n".join(notes)))
    return {"meta": meta, "body": join_sections(pairs), "text": head + "\n" + body}


def cmd_import(a):
    root = find_root(a.dir)
    B = Backlog(root)
    with open(a.file, encoding="utf-8-sig") as f:
        cards, notes, kinds = parse_markdown(f.read(), a.date or today())
    clash = [c["meta"]["id"] for c in cards if c["meta"]["id"] in B.cards]
    if clash and not a.replace:
        raise TodoError(f"already in the backlog: {', '.join(clash)} (--replace overwrites them)")
    changes = []
    for c in cards:
        changes.append((B, Item(B.card_path(c["meta"]["id"]), c["meta"], c["body"]), CARD_FIELDS))
    n0 = max([int(NOTE_RE.match(i).group(1)) for i in B.notes if NOTE_RE.match(i)], default=0)
    for i, n in enumerate(notes, n0 + 1):
        meta = {"id": f"N-{i}", "author": "", "cards": [], **n["meta"]}
        changes.append((B, Item(B.note_path(f"N-{i}"), meta, n["body"]), NOTE_FIELDS))
    prepared = prepare(changes)
    new_kinds = {k: v for k, v in kinds.items() if k not in B.kinds}
    if a.dry_run:
        for c in cards:
            m = c["meta"]
            print(f"{m['id']:<7} {m['status']:6s} {m['created']}  {m['size']:<6}{_clip(m['title'], 80)}")
        print(f"\n{len(cards)} card(s), {len(notes)} annotation(s); new kinds: "
              + (", ".join(f"{k} ({v['name']})" for k, v in new_kinds.items()) or "none") + " (dry run: nothing written)")
        return
    B.kinds.update(new_kinds)
    B.save_settings()
    for item, order, text in prepared:
        item.save(order, text)
    print(f"imported {len(cards)} card(s) and {len(notes)} annotation(s) into {root}"
          + (f"; new kinds {', '.join(new_kinds)}" if new_kinds else "")
          + f"\nthen: set priorities and next markers (`{HOST.name} edit ID --priority N --next`), and `{HOST.name} check`")


# --- the command line -----------------------------------------------------------------------------------------------

# Local correspondence. The address belongs to the inbox. The return address is the exact request id.
def _storage(B):
    top, common = git_of(B)
    if top:
        parent = os.path.join(os.path.realpath(os.path.join(B.root, common)), "agenda")
        # Distinguish several backlogs in one repository, even if their last folder names match.
        key = os.path.normcase(os.path.relpath(os.path.realpath(B.root), os.path.realpath(top))).replace("\\", "/")
    else:
        # git_of also returns None on a Git failure. Never silently switch a worktree to private mail.
        folder = os.path.realpath(B.root)
        while True:
            if os.path.lexists(os.path.join(folder, ".git")):
                raise TodoError(f"cannot locate the common Git directory for {B.root}: check git rev-parse")
            if os.path.dirname(folder) == folder:
                break
            folder = os.path.dirname(folder)
        parent = HOST.state_dir()
        key, _ = checkout_of(B)
    return parent, key, hashlib.sha256(os.fsencode(key)).hexdigest()


def _mailbox(B):
    from .mail import Mailbox

    parent, key, digest = _storage(B)
    directory = os.path.join(parent, "mail", digest)
    return Mailbox(directory, key), directory, key


def _mail_commit(B, ref):
    if not git_of(B)[0]:
        raise TodoError("mail --base and --head need a Git repository")
    oid = _git(B.root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}") if ref else None
    if not oid:
        raise TodoError(f"no such commit: {ref!r}")
    return oid


def _mail_wait(read, timeout):
    """Read before sleeping, including once at the deadline. No cursor or read receipts."""
    from .mail import MailError

    deadline = None if timeout is None else time.monotonic() + timeout
    retries = 0
    while True:
        try:
            result = read()
        except MailError as e:
            # On Windows even a brief sharing violation can surface as PermissionError.
            # Retry only reads, never publication, and report persistent failures.
            if not isinstance(e.__cause__, PermissionError) or retries >= 3:
                raise
            remaining = 1 if deadline is None else deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(remaining, 0.1 * 2**retries))
            retries += 1
            continue
        retries = 0
        if result:
            return result
        remaining = 1 if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            return result
        time.sleep(min(1, remaining))


def _mail_inbox(box, a):
    if not a.wait and a.timeout is not None:
        raise TodoError("mail inbox --timeout requires --wait")
    address = _mail_name(a.address) if a.address is not None else None
    skip = set(a.skip)
    check_skip = bool(skip)

    def read():
        nonlocal check_skip
        messages = box.read()
        answered = {m["reply_to"] for m in messages if m["reply_to"]}
        pending = [m for m in messages if m["to"] and (address is None or m["to"] == address)
                   and m["id"] not in answered and (not a.card or m["card"] == a.card)]
        # Validate against the first successful read. A parked request may be answered while we wait.
        if check_skip:
            missing = skip.difference(m["id"] for m in pending)
            if missing:
                ids = ", ".join(repr(ident) for ident in sorted(missing))
                raise TodoError(f"--skip {ids} did not match pending requests in this inbox and card selection")
            check_skip = False
        return sorted((m for m in pending if m["id"] not in skip), key=lambda m: (m["to"], m["time"], m["id"]))

    return _mail_wait(read, a.timeout) if a.wait else read()


def mail_history(messages, *, message=None, card=None):
    """One standalone thread, or request summaries for a card or the whole mailbox."""
    replies = {m["reply_to"]: m for m in messages if m["reply_to"]}
    requests = [m for m in messages if not m["reply_to"]]
    if message is not None:
        root = next((m["thread"] for m in messages if m["id"] == message), None)
        if not root:
            raise TodoError(f"no such mail message: {message}")
        requests = [m for m in requests if m["thread"] == root]
    elif card is not None:
        requests = [m for m in requests if m["card"] == card]
    # Keep an answer next to its question even when clocks disagree or timestamps coincide.
    starts = {m["id"]: m["time"] for m in requests if m["id"] == m["thread"]}
    requests.sort(key=lambda m: (starts[m["thread"]], m["thread"], m["id"] != m["thread"], m["time"], m["id"]))
    rows = []
    for m in requests:
        answer = replies.get(m["id"])
        if message is None:
            rows.append({**m, "body": m["body"].splitlines()[0], "answer": answer["id"] if answer else None})
        else:
            rows.append(m)
            if answer:
                rows.append(answer)
    return rows


def _print_mail(action, result):
    if FMT == "json":
        print_json(result)
        return
    if action in ("init", "where"):
        print(f"mailbox {result['id']}\n{result['path']}\nbacklog {result['key']}")
        return
    if not result:
        print("no matching mail")
        return
    for i, m in enumerate(result if isinstance(result, list) else [result]):
        if i:
            print()
        heading = f"{m['card']}  {m['id']}"
        heading += f"  reply to {m['reply_to']}" if m["reply_to"] else f"  to {m['to']}"
        if m["who"]:
            heading += f"  by {m['who']}"
        print("## " + heading if FMT == "markdown" else P(heading, "bold"))
        print(f"{m['time']}  thread {m['thread']}")
        if m["head"]:
            print(f"{m['base']}..{m['head']}")
        if "answer" in m:
            print(f"answered by {m['answer']}" if m["answer"] else "waiting for an answer")
        print()
        print(P.body(m["body"]))


def _mail_name(name):
    if not name.strip() or name != name.strip() or not name.isprintable():
        raise TodoError("mail names must be printable, without leading or trailing whitespace")
    return name


def cmd_mail(a):
    from .mail import MailError, message_id

    B = _load(a)
    action = a.action
    if getattr(a, "office", None) is not None:
        from . import office, office_commands
        if getattr(a, "sender", None) is None:
            a.sender = "main"
        try:
            connection = office.connected(B, a.office)
            if action == "thread":
                a.id = message_id(a.id, "office", connection.store.id)
            return office_commands.run(a, B, connection)
        except MailError as e:
            raise TodoError(str(e)) from None
        except KeyboardInterrupt:
            return 130
    if (action in ("say", "outbox", "associate") or getattr(a, "activity", False) or getattr(a, "after", "")
            or getattr(a, "sender", None) is not None):
        raise TodoError("specify --office NAME for office correspondence")
    box, path, key = _mailbox(B)
    waiting = action == "wait" or (action == "inbox" and a.wait)
    try:
        if action in ("init", "where"):
            ident = box.init() if action == "init" else box.identity()
            result = {"id": ident, "path": path, "key": key}
        elif action in ("send", "reply"):
            body = _literal_body(a)
            if not body.strip():
                raise TodoError("mail needs a nonempty message")
            who = _who(a)
            if who:
                _mail_name(who)
            if action == "reply":
                result = box.reply(a.id, who, body)
            else:
                if not a.thread:
                    _ids_exist(B, [a.card])
                if (a.base is None) != (a.head is None):
                    raise TodoError("give both --base and --head, or neither")
                base = head = ""
                if a.head is not None:
                    base, head = _mail_commit(B, a.base), _mail_commit(B, a.head)
                result = box.send(a.card, _mail_name(a.to), who, body, base, head, a.thread)
        elif action == "inbox":
            result = _mail_inbox(box, a)
        elif action == "wait":
            result = _mail_wait(lambda: box.answer(a.id), a.timeout)
        elif action == "thread":
            ident = message_id(a.id, "local", box.identity())
            result = mail_history(box.read(), message=ident)
        else:
            result = mail_history(box.read(), card=a.card)
    except KeyboardInterrupt:
        if waiting:
            return 130
        raise
    except MailError as e:
        raise TodoError(str(e)) from None
    if waiting and not result:
        if FMT == "json":
            print_json(result)
        return 1
    _print_mail(action, result)


class HelpFormatter(argparse.RawDescriptionHelpFormatter):
    """Every command's -h: descriptions printed as written (they are wrapped at 118 columns by hand), options
    wrapped at the same width whatever the terminal, so the help reads the same in a console and in an agent's log."""

    def __init__(self, prog, **kw):
        kw.setdefault("width", WIDTH)
        kw.setdefault("max_help_position", 32)
        super().__init__(prog, **kw)


def _seconds(value):
    if not re.fullmatch("[0-9]{1,9}", value):
        raise argparse.ArgumentTypeError("expected a whole number of seconds, zero or more")
    return int(value)


def _mail_commands(sub_parser):
    p = sub_parser("mail", "local correspondence shared by linked worktrees")
    commands = p.add_subparsers(dest="action", required=True)

    def command(name, description):
        parser = sub_parser(name, description, group=commands)
        parser.set_defaults(func=cmd_mail)
        if name not in ("init", "where"):
            parser.add_argument("--office", help="explicitly use this shared office instead of standalone mail")
        return parser

    command("init", "create the shared mailbox once, or show its identity")
    command("where", "show this backlog's mailbox path and identity")
    send = command("send", "send a request to an inbox, printing the id to wait for")
    send.add_argument("card", metavar="CARD")
    send.add_argument("--to", required=True, metavar="INBOX", help="a name such as main")
    send.add_argument("--thread", metavar="ROOT", default="", help="continue a thread with a new request id")
    send.add_argument("--base", help="base Git revision to resolve with --head")
    send.add_argument("--head", help="Git revision to review")
    reply = command("reply", "give the one final answer to a request, removing it from the pending inbox")
    reply.add_argument("id", metavar="REQUEST")
    say = command("say", "continue an office request without resolving it")
    say.add_argument("id", metavar="REQUEST")
    for parser in (send, reply, say):
        parser.add_argument("--from", dest="sender", help="office source inbox (default main)")
        parser.add_argument("--who", help="optional author credit, independent of delivery")
        body = parser.add_mutually_exclusive_group(required=True)
        body.add_argument("--body", metavar="TEXT", help="literal message or - for stdin")
        body.add_argument("--body-file", metavar="PATH", help="read the message from a UTF-8 file")
    p = command("inbox", "list unanswered requests without consuming them")
    p.add_argument("address", nargs="?", metavar="INBOX", help="default: all inboxes, grouped by name")
    p.add_argument("--card", help="only requests about this card")
    p.add_argument("--skip", action="append", default=[], metavar="REQUEST",
                   help="skip a pending request matching this inbox and card filter (repeatable)")
    p.add_argument("--wait", action="store_true", help="wait until a matching request arrives")
    p.add_argument("--timeout", type=_seconds, metavar="SECONDS", help="limit --wait to this many seconds (timeout exits 1)")
    p = command("outbox", "list requests sent from a local office inbox")
    p.add_argument("address", nargs="?", metavar="INBOX")
    p.add_argument("--card")
    p = command("wait", "wait for the answer to one request, even when already answered")
    p.add_argument("--activity", action="store_true", help="wait for the next office message")
    p.add_argument("--after", default="", metavar="ID", help="activity cursor within the request")
    p.add_argument("id", metavar="REQUEST")
    p.add_argument("--timeout", type=_seconds, metavar="SECONDS", help="exit 1 after this long (default: wait indefinitely)")
    command("thread", "read a thread by message ID or copied message link").add_argument("id", metavar="MESSAGE")
    p = command("associate", "attach a local card to a participating office conversation")
    p.add_argument("id", metavar="REQUEST")
    p.add_argument("card", metavar="CARD")
    p.add_argument("--remove", action="store_true", help="retire this association")
    command("threads", "list threads and their requests for a card").add_argument("card", metavar="CARD")


def cmd_query(a):
    from .query_cli import run
    return run(a)


def build(prog=None):
    prog = prog or HOST.prog
    epilog = HOST.epilog
    color_env, format_env = HOST.env_color[0], HOST.env_format[0]

    def sub_parser(name, help_, desc=None, group=None):
        desc = desc or help_
        p = (group or sub).add_parser(name, help=help_, description=textwrap.fill(desc[0].upper() + desc[1:], WIDTH),
                                      epilog=epilog, formatter_class=HelpFormatter)
        p.add_argument("--dir", metavar="PATH", default=argparse.SUPPRESS if group else None,
                       help="the backlog folder (default: found as below)")
        if not group and name in ("show", "list", "pick", "brief", "check", "query", "batch"):
            p.add_argument("--office", metavar="NAME", help="resolve cards in a connected private office")
        if not group and name == "list":
            p.add_argument("--project", metavar="ALIAS", help="read this project's backlog with --office")
        if group or name in ("pick", "next", "show", "list", "notes", "decisions", "stale", "review", "query", "batch"):
            p.add_argument("--color", choices=COLORS, default=None,
                           help="colour: auto (the default: only on a terminal, unless NO_COLOR is set), always, "
                                f"never; ${color_env} sets the default")
            detail = "each card's fields, body and path"
            if name in ("query", "batch"):
                detail = "ordered results and unavailable sources"
            p.add_argument("--format", choices=FORMATS, default=None,
                           help="table (the default), wide (titles never clipped), markdown (to paste), json (for "
                                f"scripts: {detail}); ${format_env} sets the default")
        return p

    description = DESCRIPTION.format(n=HOST.name, to=HOST.to_metavar.split("|")[0], color=color_env, format=format_env,
                                     which=HOST.which, doc=HOST.doc)
    ap = argparse.ArgumentParser(prog=prog, description=description, epilog=epilog, formatter_class=HelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="<command>")

    from . import skill
    skill.commands(sub)

    p = sub_parser("query", "search cards, decisions, reviews and visible mail",
                   'Run a reader search without a window. Quote the expression as one argument, for example '
                   '"ready:yes sort:-unblocks,priority", "path:src/layout/", "file:src/**/*.toml", '
                   '"shares-files:T-15", "ready:yes conflicts:0 unscoped:0", '
                   '"-has:size" or "@morning". Use -- before literal '
                   'text beginning with a minus.')
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("expression", nargs="?", metavar="QUERY", help="literal text, fields or saved searches, e.g. (@checks OR @findings) age:>1w")
    mode.add_argument("--ask", nargs=2, action="append", metavar=("NAME", "QUERY"),
                      help="run named queries together (repeatable). --limit applies to each answer.")
    mode.add_argument("--fields", action="store_true", help="list fields, types and sorting support without a backlog")
    mode.add_argument("--saved", action="store_true", help="list private and @project searches")
    mode.add_argument("--collections", action="store_true", help="list $names, target types and IDs in this backlog")
    p.add_argument("--limit", type=int, metavar="N", help="return the first N matches after sorting")
    p.add_argument("--show", metavar="FIELDS", help="comma-separated result fields, e.g. size,needs,blocker")
    p.add_argument("--groups", action="store_true", help="inspect connected groups of matching cards and shared paths")
    p.set_defaults(func=cmd_query)

    p = sub_parser("batch", "propose file-compatible cards without claiming work",
                   "Propose ready cards in priority order or the query's explicit sort order. "
                   "Check ongoing work outside the results. Declared paths cannot guarantee independence.")
    p.add_argument("expression", metavar="QUERY", help="a search expression including optional @names")
    p.add_argument("--limit", type=int, metavar="N", help="maximum cards in the proposal")
    p.add_argument("--strategy", choices=("priority", "throughput"), default="priority",
                   help="ranked greedy selection or maximize count within 10,000 search states")
    p.add_argument("--include", action="append", default=[], metavar="ID", help="require a matching card (repeatable)")
    p.add_argument("--exclude", action="append", default=[], metavar="ID", help="skip a card (repeatable)")
    p.set_defaults(func=cmd_query, groups=False, fields=False, saved=False, collections=False)

    p = sub_parser("pick", "find a free card in this backlog by priority, ignoring next markers",
                   "Choose work in this backlog by priority (1 first), oldest first among equals. "
                   f"Use `{HOST.name} next` to read the handoff and marked cards. "
                   "By default pick skips waiting, blocked, active and claimed cards and kinds reserved for people. "
                   "--office NAME also checks private dependencies while keeping the choice local. "
                   "Only --claim records a claim shared by linked worktrees and marks the local card active.")
    p.add_argument("--kind", nargs="+", metavar="K", help="only these kinds")
    p.add_argument("-n", type=int, default=1, metavar="N", help="list the top N, one line each, instead of the card")
    p.add_argument("--brief", action="store_true", help="the card's fields, first paragraph and criteria only")
    p.add_argument("--blocked", action="store_true", help="include blocked cards for inspection (human checks still prevent claims)")
    p.add_argument("--any-kind", action="store_true", help="include kinds for a person (agent = false)")
    p.add_argument("--routine", action="store_true",
                   help="only cards marked needs = \"routine\": none that need design, none that do not say")
    p.add_argument("--active", action="store_true", help="include cards someone is working on")
    p.add_argument("--claim", action="store_true",
                   help="take the card picked: mark it active and record a claim on this machine")
    p.add_argument("--who", metavar="NAME", help=f"with --claim: who takes it (default ${HOST.env_who[0]})")
    p.set_defaults(func=cmd_pick)

    p = sub_parser("next", "resume this backlog from the handoff and cards marked next",
                   "Read the latest pinned handoff, cards marked next in priority order and relevant annotations. "
                   "A marker records intent and can point to work already in progress. "
                   f"With no markers to show, suggest the same free card as `{HOST.name} pick` when possible. "
                   f"Use `{HOST.name} office next NAME` for turns across projects. This command never claims work.")
    p.add_argument("--show", action="store_true", help="print every marked card in full")
    p.add_argument("--brief", action="store_true", help="with --show: fields, first paragraph and criteria only")
    p.set_defaults(func=cmd_next)

    p = sub_parser("show", "a card (or annotation), its related cards, decision records and the annotations naming it",
                   "A card (or annotation), its related cards, the decision records it names (each with its title, its "
                   "path and what it left open: the text of its \"Not settled\" section, or a word saying the section "
                   "is empty or missing) and the annotations naming it.")
    p.add_argument("ids", nargs="+", metavar="ID", help="card ids (H-19) or annotation ids (N-1)")
    p.add_argument("--brief", action="store_true", help="fields, first paragraph and criteria only")
    p.set_defaults(func=cmd_show)

    p = sub_parser("list", "one line per card (default: the open ones), by priority, then oldest first")
    p.add_argument("--all", action="store_true", help="every card, done, dropped and moved too")
    p.add_argument("--status", choices=[*STATUSES, "any"], help="only this status (default: open, active and waiting)")
    p.add_argument("--kind", nargs="+", metavar="K", help="only these kinds")
    p.add_argument("--max-priority", type=int, metavar="N", help="only priority N or more urgent")
    p.add_argument("--next", action="store_true", help="only cards marked do-this-next")
    p.add_argument("--file", nargs="+", metavar="GLOB",
                   help="match a file substring or system glob (* can span folders). Use query path: for a subtree")
    p.add_argument("--relates", metavar="ID", help="depends, found or relates in either direction (query linked:ID)")
    p.add_argument("--found", metavar="ID", help="only cards found while working on ID")
    p.add_argument("--decision", metavar="ID", help="only cards that name this decision record (0039)")
    p.add_argument("--grep", metavar="REGEX", help="only cards whose title or text matches (a Python regex, "
                                                     "case-insensitive; `a|b`, or grep's `a\\|b`)")
    p.add_argument("--sort", choices=["priority", "date", "id"], default="priority",
                   help="priority (then oldest; the default), date (oldest first), or id")
    p.set_defaults(func=cmd_list)

    p = sub_parser("new", "write a card with the next free id of its kind, or many cards from a TOML file",
                   "Write a card with the next free id of its kind. --from-file FILE writes many at once: [[card]] "
                   "tables with the fields below, a local key each, and depends/relates naming another card's key in "
                   "the file or an existing id; the whole file is checked first (nothing is written on any problem), "
                   f"then each key is printed with its new id. Format: {HOST.doc} 5.1.")
    p.add_argument("kind", nargs="?", metavar="KIND", help="the kind (a key of todo.toml [kinds]; the id prefix)")
    p.add_argument("title", nargs="?", metavar="TITLE", help="one line")
    p.add_argument("--from-file", metavar="FILE",
                   help="write every [[card]] of this TOML file instead (- reads stdin); no KIND, TITLE or card options")
    text_help = " (- reads stdin, a file's path that file)"
    p.add_argument("--dry-run", action="store_true", help="print what would be written (ids included); write nothing")
    p.add_argument("--priority", type=int, metavar="N", help="1 (now) to 5 (someday); default todo.toml default_priority")
    p.add_argument("--name", default="", help="a short name shown beside the id: two to four words of a-z and 0-9 "
                   "joined by hyphens (export-csv)")
    p.add_argument("--size", default="", help="S, M, L, S-M, ... (how much work)")
    p.add_argument("--needs", default="", choices=NEEDS,
                   help="routine: follows what is there, criteria that can be checked; design: a choice not settled")
    p.add_argument("--description", metavar="TEXT", help="what, why, where to start" + text_help)
    p.add_argument("--accept", action="append", default=[], metavar="TEXT", help="an acceptance criterion (repeatable)")
    p.add_argument("--depends", nargs="+", default=[], metavar="ID", help="all prerequisite cards")
    p.add_argument("--accept-waiting", nargs="+", default=[], metavar="ID",
                   help="which of --depends may still be awaiting a human check")
    p.add_argument("--relates", nargs="+", default=[], metavar="ID", help="related cards")
    p.add_argument("--found", nargs="+", metavar="ID",
                   help="the cards whose work turned this one up (default: the card worked on here when that is "
                        "plain: the one active in this checkout, else the one the branch is named for); none: no card")
    p.add_argument("--decisions", nargs="+", default=[], metavar="ID",
                   help="decision records it rests on, by id: 0039,0043 or 0039 0043 (todo.toml [decisions])")
    p.add_argument("--files", nargs="+", default=[], metavar="PATH", help="relevant files")
    p.add_argument("--note", metavar="TEXT", help="additional notes" + text_help)
    p.add_argument("--next", action="store_true", help="mark it do-this-next")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="the created date (default today)")
    p.set_defaults(func=cmd_new)

    p = sub_parser("wait-for-check", "leave a built card open for a human check and release its claims")
    p.add_argument("id", metavar="ID")
    p.add_argument("--steps", required=True, metavar="TEXT", help="what to try and what to expect" + text_help)
    p.set_defaults(func=cmd_human_check)

    p = sub_parser("reopen", "return a waiting card to the work queue after a failed human check")
    p.add_argument("id", metavar="ID")
    p.add_argument("--note", required=True, metavar="TEXT", help="what failed" + text_help)
    p.set_defaults(func=cmd_human_check)

    p = sub_parser("done", "close a card: status done, the date, a verdict on each criterion, how it was verified",
                   "Close a card: status done (or dropped), the date, and a line in Notes saying how it was verified. "
                   "Each acceptance criterion needs a verdict, written into the card as a task box: met (--met), not "
                   "met (--unmet), or not checked (--unchecked), the last two with why. A card with criteria and no "
                   "verdict for one of them is not closed (--drop needs none).")
    p.add_argument("id", metavar="ID")
    p.add_argument("--note", metavar="TEXT", help="how it was verified (required for waiting cards), or what was left" + text_help)
    p.add_argument("--drop", action="store_true",
                   help="dropped (not done): it will not be done, and its criteria need no verdict")
    p.add_argument("--met", nargs="+", default=[], metavar="N",
                   help="the acceptance criteria that were met, by number as show prints them (1 2 4), or all")
    p.add_argument("--unmet", action="append", default=[], metavar="'N: WHY'",
                   help="a criterion that was not met, and why (repeatable)")
    p.add_argument("--unchecked", action="append", default=[], metavar="'N: WHY'",
                   help="a criterion nobody checked, and why (repeatable)")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="default today")
    p.set_defaults(func=cmd_done)

    p = sub_parser("edit", "change a card's or annotation's fields, append a note, replace a section, or open it",
                   "Change a card's or annotation's fields, append a note, replace a section, or open it. Several IDs "
                   f"get the same change (`{HOST.name} edit H-3 H-7 --no-next` unmarks both); every ID and change is checked "
                   "before anything is written, and each card changed prints one line.")
    p.add_argument("ids", nargs="+", metavar="ID")
    p.add_argument("--title")
    p.add_argument("--priority", type=int, metavar="N")
    p.add_argument("--status", choices=STATUSES,
                   help="active claims the card, open gives it back. For waiting use wait-for-check, reopen or done")
    p.add_argument("--next", action=argparse.BooleanOptionalAction, default=None, help="mark (or --no-next unmark)")
    p.add_argument("--pin", action=argparse.BooleanOptionalAction, default=None, help="annotations: pin or unpin")
    p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                   help="any field (a TOML literal, else text): --set size=M --set 'files=[\"a.py\"]'")
    p.add_argument("--add", action="append", default=[], metavar="KEY=VALUE",
                   help="append to a list field: --add relates=H-5, --add decisions=0039")
    p.add_argument("--remove", action="append", default=[], metavar="KEY=VALUE", help="remove from a list field")
    p.add_argument("--section", nargs=2, action="append", default=[], metavar=("NAME", "TEXT"),
                   help="replace (or add) a section, repeatable: --section 'Acceptance criteria' '- ...'"
                        + text_help)
    p.add_argument("--append-note", "--note", dest="append_note", metavar="TEXT",
                   help="append to Notes (an annotation: to its text)" + text_help)
    p.add_argument("--editor", action="store_true", help="open the file in $VISUAL / $EDITOR (notepad on Windows)")
    p.set_defaults(func=cmd_edit)

    p = sub_parser("annotate", "leave an annotation over cards: how they interact, where to start, what to watch",
                   "Write an annotation (notes/N-<n>.md): a note left for whoever comes next, over a set of cards "
                   "(or none): how they interact, which to start with, what to watch for. `show` and `next` print it "
                   "with the cards it names; --pin shows it with every `next` (a status or focus note).")
    p.add_argument("ids", nargs="*", metavar="ID", help="the cards it is about")
    p.add_argument("--title", required=True)
    p.add_argument("--note", metavar="TEXT", help="the text (Markdown)" + text_help)
    p.add_argument("--author", metavar="WHO", help="who left it (a session, a model, a person)")
    p.add_argument("--pin", action="store_true", help=f"show it with every `{HOST.name} next`")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="default today")
    p.set_defaults(func=cmd_annotate)

    p = sub_parser("handoff", "end a session: a pinned, annotated handoff for the next agent",
                   "How a session ends: write a handoff for the next agent, an annotation (notes/N-<n>.md) pinned so "
                   f"`{HOST.name} next` prints it first; the previous handoff is unpinned (kept as history). Its text has the "
                   "sections Done this session, State, Next and Watch out (`--template` prints them to fill). --next "
                   "sets the do-this-next markers to exactly these cards. Commit it with the session's work.")
    p.add_argument("ids", nargs="*", metavar="ID", help="cards the handoff is about (beside the --next ones)")
    p.add_argument("--note", metavar="TEXT", help="the handoff (Markdown with the sections above)" + text_help)
    p.add_argument("--next", nargs="+", default=[], metavar="ID",
                   help="mark exactly these cards do-this-next (others unmarked); omit to leave the markers")
    p.add_argument("--title", help="default: Handoff <date>")
    p.add_argument("--author", metavar="WHO", help="the session: a model name, a person")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="default today")
    p.add_argument("--force", action="store_true", help="write it even if a section is missing")
    p.add_argument("--template", action="store_true", help="print the sections to fill, and write nothing")
    p.add_argument("--last", action="store_true", help="print the last handoff, and write nothing")
    p.set_defaults(func=cmd_handoff)

    # move: not new --from-file (that writes cards into one backlog and cannot leave stubs or rewrite the links in the
    # one they leave), not edit (one backlog, ids fixed), not import (Markdown in): carrying cards between backlogs
    # gives them new ids and rewrites both sides, so it is its own subcommand.
    p = sub_parser("move", "carry cards to another backlog: new ids there, links rewritten, a stub left behind",
                   "Carry cards to another backlog (a project split, a card filed in the wrong one): each keeps its id "
                   "when that is free there (so old references stay true), else gets the next free id of its kind "
                   "(--renumber: always); depends and relates between moved cards follow them, links that "
                   "would cross the two backlogs become a note on the card (as KEY:ID), and ids in the cards' text are "
                   "rewritten the same way. Annotations naming moved cards are copied with them (handoffs stay); "
                   "each moved card leaves a stub (status moved) naming its new id. Everything is checked first: "
                   f"nothing is written if the move would leave either backlog failing `{HOST.name} check`.")
    p.add_argument("ids", nargs="+", metavar="ID", help="the cards to move (from the backlog found as below)")
    p.add_argument("--to", required=True, metavar=HOST.to_metavar, help=HOST.to_help)
    p.add_argument("--dry-run", action="store_true", help="print the old -> new ids and what changes; write nothing")
    p.add_argument("--renumber", action="store_true",
                   help="give every card the next free id of its kind there (default: keep its id when it is free)")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="the date in the notes and stubs (default today)")
    p.set_defaults(func=cmd_move)

    # brief: not show (show prints a card for a reader; brief composes the prompt for another agent from the card, the
    # repository's agent brief, a write set and the references the card cites, and records the write set to warn when two
    # agents' overlap), not an option of show (it records state and takes options show has no use for).
    p = sub_parser("brief", "a card as the prompt for an agent you start: its write set, what to read, the agent brief",
                   "Print the prompt for an agent starting on a card: its write set (--writes), what to read first "
                   "(the documents and sections the card names, as commands and paths, never copied), the card in "
                   "full with its related cards and annotations (handoffs left out), then the repository's agent "
                   f"brief (todo.toml's [brief] file, default {HOST.brief_file}: paths, what it may write, validation, the "
                   "report). The write set is "
                   "recorded as a claim shared by linked worktrees and the card becomes active; a warning "
                   "on stderr names any live claim whose write set overlaps (another card's, or another work package "
                   "of this card: --as), since parallel agents need disjoint ones. --finish ends claims.")
    p.add_argument("id", metavar="ID", help="the card")
    p.add_argument("--writes", nargs="+", default=[], metavar="PATH",
                   help="the files (or folders, or globs) the agent may write, relative to the folder the backlog "
                        "belongs to (the one above it)")
    p.add_argument("--read", nargs="+", default=[], metavar="REF",
                   help="more to read first: a file, a file and section, a command that prints a document")
    binding = p.add_mutually_exclusive_group()
    binding.add_argument("--branch", metavar="NAME", help="also check changes on this local branch (requires --base and --writes)")
    binding.add_argument("--no-branch", action="store_true", help="remove branch tracking when replacing a write set")
    p.add_argument("--base", metavar="NAME", help="local branch to compare from the merge base with --branch")
    p.add_argument("--no-record", action="store_true",
                   help="print the prompt only: record no claim, change no card, warn of nothing")
    p.add_argument("--as", dest="name", metavar="NAME",
                   help="the work package this brief is: briefs of one card with different names are separate "
                        "claims, compared with each other (without it, a brief replaces the card's unnamed one)")
    p.add_argument("--finish", nargs="*", metavar="NAME",
                   help="print no prompt: end the card's claims (or the named work packages'), so they stop warning; "
                        "the card stays active until `done`")
    p.add_argument("--who", metavar="NAME", help=f"who the agent is, on the claim (default ${HOST.env_who[0]})")
    HOST.brief_arguments(p)
    p.set_defaults(func=cmd_brief)

    p = sub_parser("notes", "list the annotations, pinned first (or those naming a card)")
    p.add_argument("id", nargs="?", metavar="ID", help="only those naming this card")
    p.add_argument("--full", action="store_true", help="print their text too")
    p.set_defaults(func=cmd_notes)

    p = sub_parser("decisions", "every decision record: its id, how many open cards name it, its title, what it left open",
                   "Every decision record in the folder todo.toml's [decisions] table names: its id, how many open "
                   "cards name it, its title and path, and the text of its \"Not settled\" section (the heading "
                   "[decisions] unsettled names), or a word saying nothing was left open (the section is empty or says Nothing) or "
                   f"missing (nobody wrote it down). `{HOST.name} list --decision ID` lists the cards naming one. A line "
                   "of that section whose last sentence begins \"Settled by\" ([decisions] settled) has since been "
                   "settled: --open leaves it out, and a record with no other line.")
    p.add_argument("--open", action="store_true",
                   help="only what is still open: the records with a line not since settled, and those lines")
    p.set_defaults(func=cmd_decisions)

    p = sub_parser("stale", "open cards whose files changed since the card was last edited",
                   "Open cards whose files changed since the card was last edited (its last commit): a file deleted "
                   f"or moved, or --min-lines lines changed (default {STALE_LINES}). A card's files are its files "
                   "field, the paths in backticks in its text, and a backticked name that is the name or the stem "
                   "of exactly one file git tracks (`Program.cs`, `ScaleTests`). Deleted and moved first, then by "
                   "lines changed. show and pick print the same as a line on a stale card.")
    p.add_argument("--all", action="store_true", help="every open card that names files git has, stale or not")
    p.add_argument("--min-lines", type=int, default=STALE_LINES, metavar="N",
                   help=f"lines changed (added and deleted) that make a card stale (default {STALE_LINES})")
    p.add_argument("--decisions", action="store_true",
                   help="compare cited decisions separately, including one-line changes and unavailable records")
    p.add_argument("--diff", metavar="ID", help="show the decision diff since this card's last commit")
    p.set_defaults(func=cmd_stale)

    p = sub_parser("check", "validate cards, annotations and review links (exit 1 on problems)")
    p.add_argument("--branches", action="store_true", help="look for conflicting ids in worktrees and branches")
    p.add_argument("--staged", action="store_true", help="check only publication rules on the Git index")
    p.set_defaults(func=cmd_check)

    p = sub_parser("state", "initialize or migrate shared Git counters and claims",
                   "Preview with --dry-run before upgrading a Git backlog. Pause writers and include all previous "
                   "state folders with --from-home. Without --dry-run this writes shared counters and claims.")
    p.add_argument("--from-home", action="append", default=[], metavar="DIR", help="include another old state folder")
    p.add_argument("--floor", action="append", default=[], metavar="ID", help="minimum counter by kind, e.g. T-20 or N-3 (repeatable)")
    p.add_argument("--repair", action="store_true", help="rebuild a lost or damaged counter (requires --floor unless previewing)")
    p.add_argument("--dry-run", action="store_true", help="show recovered totals without writing")
    p.set_defaults(func=cmd_state)

    p = sub_parser("init", "make a backlog (todo.toml and notes/), or add kinds to one",
                   "Make a backlog: the folder (--dir, else where one is looked for, below, else ./todo) with todo.toml and "
                   "notes/. Run again with --kind to add kinds to an existing one.")
    p.add_argument("--name", help="the backlog's name (default: the folder above it)")
    p.add_argument("--kind", action="append", default=[], metavar="K=NAME",
                   help="a kind and what it is: --kind T=\"engineering\" (repeatable)")
    p.add_argument("--user-kind", action="append", default=[], metavar="K",
                   help="a kind for a person, never offered by `pick` (repeatable)")
    p.set_defaults(func=cmd_init)

    p = sub_parser("import", "convert a Markdown backlog of `### ID Title` cards into cards",
                   "Convert a Markdown backlog into cards: every `### ID Title` section becomes a card (its text kept "
                   "as the Description; a `- **Done when:**` bullet becomes Acceptance criteria; `- **Size:** ... "
                   "**Depends on:**` gives size and depends; struck-through ids, here or in a quick index, are done; "
                   "other ids mentioned become relates). `## K: name` headings name the kinds; a `## Status` section "
                   "becomes a pinned annotation; other text becomes annotations. Priorities start at 3.")
    p.add_argument("file", metavar="FILE", help="the Markdown file")
    p.add_argument("--date", metavar="YYYY-MM-DD", help="created date for cards that mention none (default today)")
    p.add_argument("--replace", action="store_true", help="overwrite cards that already exist")
    p.add_argument("--dry-run", action="store_true", help="list what would be written; write nothing")
    p.set_defaults(func=cmd_import)
    p = sub_parser("review", "read a card's review history or append one event",
                   "Read the timeline or append an event with --who ROLE and --body TEXT. "
                   "Use --body - for stdin. Required fields by event: " +
                   ". ".join(kind + " " + " ".join("--" + k for k in fields) for kind, fields in reviews.FIELDS.items()))
    p.add_argument("card", metavar="ID")
    p.add_argument("action", nargs="?", choices=tuple(reviews.FIELDS))
    for name, help_text in reviews.OPTIONS.items():
        p.add_argument("--" + name, type=int if name == "line" else str, help=help_text)
    p.add_argument("--candidate", metavar="REF", help="compare to a commit instead of the recorded integration or HEAD")
    body = p.add_mutually_exclusive_group()
    body.add_argument("--body", help="evidence, correction or reason as literal text, or - for stdin")
    body.add_argument("--body-file", help="read the event body from a UTF-8 file")
    p.set_defaults(func=cmd_review)

    _mail_commands(sub_parser)
    from . import office
    office.commands(sub_parser)
    return ap


def utf8_stdout():
    """Print UTF-8 whatever the console's code page (Windows consoles default to a legacy one)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv=None, prog=None):
    prog = prog or HOST.prog
    ap = build(prog)
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] in (["query"], ["batch"]):
        # argparse treats -has:size as -h with an attached argument. Make
        # only negative field expressions positional, leaving -- untouched.
        for i, arg in enumerate(argv[1:], 1):
            if arg == "--":
                break
            if re.match(r"-[a-zA-Z][\w-]*:", arg):
                argv[i] = "query: " + arg
            elif arg.startswith("-h") and arg != "-h":
                ap.error(f"unknown query option {arg!r}, use -- before literal text")
    a = ap.parse_args(argv)
    _STDIN.clear()
    utf8_stdout()
    global P, FMT
    P, FMT = Painter(), "table"
    if hasattr(a, "format"):
        for names, val, allowed in ((HOST.env_format, a.format, FORMATS), (HOST.env_color, a.color, COLORS)):
            env, got = _env(names)
            if val is None and got not in ("", *allowed):
                ap.error(f"${env} is {got!r}: one of {', '.join(allowed)}")
        FMT = a.format or _env(HOST.env_format)[1] or "table"
        on = FMT in ("table", "wide") and color_wanted(a.color or _env(HOST.env_color)[1] or "auto")
        if on:
            _windows_ansi()
        P = Painter(on)
    try:
        rc = a.func(a)
        return 0 if rc is None else rc
    except (TodoError, OfficeError, publication.PublicationError, reviews.ReviewError, state.StateError, OSError, *HOST.errors) as e:
        policy = getattr(a, "policy", None)
        if policy and not isinstance(e, publication.PublicationError) and policy.rule(str(e)):
            print(f"{prog}: invalid input (details withheld by publication policy)", file=sys.stderr)
        else:
            print(f"{prog}: {e}", file=sys.stderr)
        return 2


def run():
    """The `agenda` command (and `python -m agenda`): --version, else main()."""
    if sys.argv[1:2] == ["--version"]:
        from agenda import __version__
        print(f"agenda {__version__} ({os.path.dirname(os.path.abspath(__file__))}; Python {sys.version.split()[0]})")
        return 0
    return main()


if __name__ == "__main__":
    sys.exit(run())
