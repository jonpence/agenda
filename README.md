# agenda

Task cards for a repository, kept as files: one Markdown card per task in `todo/`, with a command that picks the next
one, shows it with everything linked to it, and hands a session over to the next agent. Standard library only,
Python 3.11 or later. No database, no server: the cards read in an editor and diff in git.

Contents: 1 Install · 2 A first backlog · 3 The commands · 4 Documents · 5 Working on agenda

## 1. Install

From a checkout, to use it and work on it:

```bash
python -m pip install -e path/to/agenda
```

That puts the `agenda` command in Python's Scripts folder; `python -m agenda` works wherever that Python runs.
`agenda --version` says which copy is running.

The name `agenda` on PyPI belongs to another project: never `pip install agenda`. Install by path or by git URL.

## 2. A first backlog

```bash
agenda init --kind T="engineering" --user-kind D     # makes todo/todo.toml; D cards are for a person, never picked
agenda new T "Parse the config" --priority 2 --description "What, why, where to start." --accept "it parses"
agenda pick                                          # the most urgent open card an agent may do
agenda done T-1 --note "tests pass"
agenda check                                         # every card well formed (exit 1 if not)
```

The backlog is found by walking up from the current folder to the first `todo/todo.toml`, so the commands work
from anywhere in the repository; `--dir PATH` or `AGENDA_BACKLOG` names one outright.

## 3. The commands

`agenda -h` lists them; `agenda <command> -h` has every option.

| Command | What |
|---|---|
| `next` | start a session: the last handoff, then the cards it marked do-this-next |
| `pick` | the card to do now: most urgent, oldest first, not blocked, a kind an agent may do |
| `show ID...` | a card in full, its related cards both ways, the annotations naming it |
| `list` | one line per card, with filters |
| `new`, `done`, `edit` | write, close and change cards (`new --from-file`: many at once, linked by keys) |
| `annotate`, `notes` | notes over several cards: how they interact, where to start |
| `handoff` | end a session: a pinned note the next `next` prints first |
| `move` | carry cards to another backlog, leaving stubs |
| `brief` | a card as the prompt for an agent you start, with its write set |
| `check` | validate the backlog (for CI) |
| `init`, `import` | make a backlog; convert a Markdown one |

Reading commands take `--format table|wide|markdown|json` and `--color auto|always|never`; plain output is stable
(the golden tests hold it byte for byte), since agents read it.

## 4. Documents

| Document | What |
|---|---|
| `docs/TASKS.md` | the manual: the card format, annotations, every command, moving cards, briefs, importing, how the backlog is found, embedding agenda in another program |

## 5. Working on agenda

```bash
python -m pip install -e .[dev]
python -m pytest          # seconds; must pass
python -m ruff check .    # must say "All checks passed!"
```

`tests/test_golden.py` compares every view's plain output with the files in `tests/golden/`. After a deliberate
change to the output, look at the difference, regenerate with `AGENDA_UPDATE_GOLDEN=1 python -m pytest
tests/test_golden.py`, and say why in the commit. The tool is one module, `agenda/cli.py`; a program that embeds it
supplies a `Host` (`docs/TASKS.md` 8).
