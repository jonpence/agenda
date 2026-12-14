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

**From git, with no checkout** (another repository's CI, another machine). Pin a tag, so a change here cannot break
a build there:

```bash
python -m pip install "git+https://github.com/jonpence/agenda.git@v0.3.0"
```

pip clones the repository, builds a wheel and installs it; nothing but Python 3.11+ and git is needed, and agenda
has no dependencies. A local repository works the same way, which is how this is tested before a push:
`python -m pip install "git+file:///C:/Users/you/dev/agenda@v0.3.0"`.

**In CI: check the backlog on every push.** `agenda check` exits 1 when a card is malformed (front matter that does
not parse, an id that does not match its file, an unknown kind or priority, a link to a card that is not there). A
minimal GitHub Actions job for a repository with a `todo/` folder:

```yaml
jobs:
  backlog:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install "git+https://github.com/jonpence/agenda.git@v0.3.0"
      - run: agenda check
```

`agenda check` finds `todo/todo.toml` from the repository's top, where a job starts; `agenda check --dir PATH` names
another folder. While this repository is private, the job's own token cannot read it: store a fine-grained personal
access token with read access to this repository's contents as the secret `AGENDA_TOKEN` in the repository that
runs the job, and install with it:

```yaml
      - run: python -m pip install "git+https://x-access-token:${{ secrets.AGENDA_TOKEN }}@github.com/jonpence/agenda.git@v0.3.0"
```

## 2. A first backlog

```bash
agenda init --kind T="engineering" --user-kind D     # makes todo/todo.toml; D cards are for a person, never picked
agenda new T "Parse the config" --name config-parser --priority 2 --description "What, why, where to start." \
    --accept "it parses"
agenda pick                                          # the most urgent open card an agent may do
agenda done T-1 --note "tests pass"
agenda check                                         # every card well formed (exit 1 if not)
```

The backlog is found by walking up from the current folder to the first `todo/todo.toml`, so the commands work
from anywhere in the repository; `--dir PATH` or `AGENDA_BACKLOG` names one outright.

`--name` is optional: a short name of two to four hyphenated words, printed beside the id (`T-1 config-parser`) so
a list says what each card is. Cards are still referred to by id (`docs/TASKS.md` 3).

## 3. The commands

`agenda -h` lists them; `agenda <command> -h` has every option.

| Command | What |
|---|---|
| `next` | start a session: the last handoff, then the cards it marked do-this-next |
| `pick` | the card to do now: most urgent, oldest first, not blocked, not taken, a kind an agent may do; `--claim` takes it, so two agents never pick one card |
| `show ID...` | a card in full, its related cards both ways, the decision records it names with what each left open, the annotations naming it |
| `list` | one line per card, with filters |
| `new`, `done`, `edit` | write, close and change cards (`new --from-file`: many at once, linked by keys) |
| `annotate`, `notes` | notes over several cards: how they interact, where to start |
| `handoff` | end a session: a pinned note the next `next` prints first |
| `move` | carry cards to another backlog, leaving stubs |
| `brief` | a card as the prompt for an agent you start, with its write set |
| `decisions` | every decision record cards may name: how many open cards name it, what it left open (`--open`: only those) |
| `check` | validate the backlog (for CI): fields, links, names, decision records |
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
