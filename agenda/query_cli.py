"""Run the reader's search engine without importing the desktop interface."""
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import sys

from . import cli, mail
from .conversations import Conversations
from .overlap import COVERAGE_NOTE
from .planning import Plan
from .query import FIELDS, PRIVATE_ALIAS, QueryError
from .reader import Reader, SourceUnavailable
from .references import Resolver, SECTION_PREFIX
from .saved_searches import SavedSearches, query_resolver, resolve
from .search import SearchIndex, compares_files


def _line(value):
    # Collapse multiline titles and keep terminal control sequences out of table cells.
    return "".join(c for c in " ".join(value.split()) if c.isprintable())


def _table(headings, rows):
    def markdown(row):
        print("| " + " | ".join(cli._md_cell(v) for v in row) + " |")

    if cli.FMT == "markdown":
        markdown(headings)
        markdown(["---"] * len(headings))
        for row in rows:
            markdown([_line(v) for v in row])
        return
    rows = [headings, *(tuple(_line(v) for v in row) for row in rows)]
    widths = [max(map(len, column)) for column in zip(*rows)]
    space = max(24, cli.P.width() - sum(widths[:-1]) - 2 * (len(widths) - 1))
    for i, row in enumerate(rows):
        cells = [value.ljust(width) for value, width in zip(row[:-1], widths)]
        line = "  ".join([*cells, cli._clip(row[-1], space)])
        print(cli.P(line, "bold") if not i else line)


# Keep arrays stable even for a single reference or a review with one file.
QUALIFIED = frozenset("mentions depends accept-waiting at-risk blocker relates linked found cited-by card origin".split())
MULTIPLE = QUALIFIED.union("callout links-to linking-card linking-decision claimant file path decision changed-decision verdict desk mail review revision inbox associated".split())


def _show(args):
    if getattr(args, "show", None) is None:
        return ()
    if args.saved or args.fields or args.collections or args.groups:
        raise QueryError("Use --show with individual query results.")
    names = [s.strip().lower() for s in args.show.split(",")]
    for i, key in enumerate(names):
        if key not in FIELDS or not FIELDS[key].sortable:
            raise QueryError(f"Cannot show {key!r}. Choose selectable columns from --fields.")
        if key in names[:i]:
            raise QueryError(f"Duplicate --show field {key!r}.")
    return names


def _value(row, key, now):
    if row.kind not in FIELDS[key].types or key in row.unknown:
        return None
    values = row.values_for(key, now)
    if key in QUALIFIED:
        return list(dict.fromkeys(v for v in values if ":" in v))
    if key in MULTIPLE:
        return values
    if not values:
        return None
    value = values[0]
    if isinstance(value, datetime):
        return value.isoformat()
    if FIELDS[key].format == "bool":
        return value == "yes"
    return value


def _display(value):
    if isinstance(value, list):
        return ", ".join(map(str, value)) or "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return "—" if value is None else str(value)


def _fields():
    if cli.FMT == "json":
        cli.print_json({key: dict(asdict(f), sortable=f.sortable, selectable=f.sortable, multiple=key in MULTIPLE)
                        for key, f in FIELDS.items()})
        return
    _table(("field", "format", "sort", "show", "applies to", "description"),
           ((key, f.format, "yes" if f.sortable else "-", "yes" if f.sortable else "-", ", ".join(f.types), f.description)
            for key, f in FIELDS.items()))


def _result(hit):
    # Project keys in Destination can contain absolute paths. Export only the
    # public label and visible identifiers, never a destination or a raw record.
    evidence = {"matches": hit.evidence()} if hit.occurrences else {}
    return dict(**evidence, type=hit.kind.lower(), id=hit.result_id or hit.source.id, label=hit.label,
                source_id=hit.source.id, section=hit.source.section, title=hit.title,
                field=hit.field, snippet=hit.snippet, sort_label=hit.sort_label, sort_values=dict(hit.sort_values))


def _report(report):
    if cli.FMT == "json":
        cli.print_json(asdict(report))
        return
    for title, detail in report.lines():
        if cli.FMT == "markdown":
            print("- **" + cli._md_cell(_line(title)) + "**  " + cli._md_cell(_line(detail)))
        else:
            print(cli.P(_line(title), "bold") + "  " + _line(detail))


def _hits(index, query, now):
    if query.literal is not None and query.literal.lower().startswith(SECTION_PREFIX):
        hits, error = index.section_hits(query.literal)
        if not hits:
            raise QueryError(error)
    else:
        hits = index.run(query, now)
        if not hits and query.direct and query.literal.lower().startswith(mail.MESSAGE_PREFIX):
            raise QueryError("Message link unavailable. Check the link and the selected mailbox.")
    return hits


def _results(index, query, args, show):
    now = datetime.now(UTC)
    hits = _hits(index, query, now)
    limit = args.limit
    if args.cmd == "batch" or args.groups:
        if missing := index.missing_vocabularies(query):
            raise QueryError("Cannot group incomplete vocabulary results. Unavailable: " + ", ".join(missing))
    if args.cmd == "batch":
        plan = Plan(index, hits)
        labels = {name.casefold(): name for name in plan.cards}
        local = index.resolver.projects[index.resolver.local]
        labels.update({card.id.casefold(): name for name, card in plan.cards.items() if card.project == local})

        def resolve(names):
            return [labels.get(name.casefold(), name) for name in names]

        report = plan.batch(limit=limit, strategy=args.strategy, ordered=bool(query.sort),
                            include=resolve(args.include), exclude=resolve(args.exclude))
        _report(report)
        return 2 if report.errors else 0
    if args.groups:
        return _report(Plan(index, hits[:limit]).groups())
    answer = _answer(index, query, hits, limit, show, now)
    if cli.FMT == "json":
        cli.print_json(answer.json())
    else:
        _print_answer(answer, show)


@dataclass
class _Answer:
    total: int
    results: list
    missing: list
    coverage: tuple
    sort: list

    def json(self):
        data = dict(total=self.total, results=self.results, unavailable=self.missing)
        if self.coverage:
            data["coverage"] = [asdict(row) for row in self.coverage]
        return data


def _answer(index, query, hits, limit, show, now):
    missing = set(index.unavailable).union(index.missing_vocabularies(query))
    if any(t.key == "heading" for t in query.terms) and any("heading" in row.unknown for row in index.rows):
        missing.add("decision headings")
    results = [_result(hit) for hit in hits[:limit]]
    if show:
        index.prepare_fields(show)
        # A thread match belongs to the particular visible letter that matched.
        rows = {(r.record.source, r.kind, r.values["id"]): r for r in index.rows}
        for result, hit in zip(results, hits):
            row = rows[hit.source.record, result["type"], result["id"]]
            result["fields"] = {key: _value(row, key, now) for key in show}
    coverage = index.coverage if compares_files(query) else ()
    sort = [key for key in query.sort if key.lstrip("-") not in ("relevance", "unseen")]
    return _Answer(len(hits), results, sorted(missing), coverage, sort)


def _print_answer(answer, show):
    results, coverage = answer.results, answer.coverage
    # Diagnostics stay off stdout so existing tables and pipelines keep their shape.
    for row in coverage:
        print(f"Coverage  {_line(row.project)}  {row.summary(' / ')}", file=sys.stderr)
    if coverage:
        print(COVERAGE_NOTE, file=sys.stderr)
    if answer.missing:
        print("Unavailable: " + _line(", ".join(answer.missing)), file=sys.stderr)
    if results:
        sort = answer.sort
        evidence = any("matches" in row for row in results)
        headings = ["type", "record", *(show or ([", ".join(sort)] if sort else [])), "title"]
        if evidence:
            headings.insert(-1, "matches")
        rows = []
        for row in results:
            label = row["label"]
            if row["type"] in ("review", "request", "thread", "message"):
                label += " " + row["id"]
            cells = [_display(row["fields"][key]) for key in show] if show else ([row["sort_label"]] if sort else [])
            if evidence:
                cells.append(", ".join(f"{m['vocabulary']} · {m['term']} ({m['field']} ×{m['count']})"
                                       for m in row.get("matches", ())))
            rows.append([row["type"], label, *cells, row["title"]])
        _table(headings, rows)
    if len(results) < answer.total:
        print(f"{len(results)} of {answer.total} matches")
    else:
        print("1 match" if answer.total == 1 else f"{answer.total} matches")


def _named_queries(pairs, resolver):
    queries = {}
    seen = set()
    compile_query = query_resolver(resolver)
    for name, text in pairs:
        if not PRIVATE_ALIAS.fullmatch("@" + name):
            raise QueryError("Use a letter followed by up to 47 letters, digits, underscores or dashes for --ask names.")
        if name.lower() in seen:
            raise QueryError(f"Duplicate --ask name {name!r}.")
        seen.add(name.lower())
        text = text.strip()
        if not text:
            raise QueryError(f"Enter a query for --ask {name}.")
        try:
            queries[name] = compile_query(text)
        except QueryError as exc:
            raise QueryError(f"--ask {name}: {exc}") from None
    return queries


def _named_results(index, queries, args, show):
    # Finish every search before writing anything so a later error cannot leave a partial report.
    now = datetime.now(UTC)
    answers = {}
    for name, query in queries.items():
        try:
            hits = _hits(index, query, now)
            answers[name] = _answer(index, query, hits, args.limit, show, now)
        except QueryError as exc:
            raise QueryError(f"--ask {name}: {exc}") from None
    if cli.FMT == "json":
        return cli.print_json({name: answer.json() for name, answer in answers.items()})
    for i, (name, answer) in enumerate(answers.items()):
        if i:
            print()
        print(f"## {name}\n" if cli.FMT == "markdown" else cli.P(name, "bold"))
        if answer.coverage or answer.missing:
            print(f"[{name}]", file=sys.stderr)
        _print_answer(answer, show)


def _run(args):
    pairs = getattr(args, "ask", None)
    if pairs and args.groups:
        raise QueryError("Use --groups with a single query, without --ask.")
    show = _show(args)
    listing = args.fields or args.saved or args.collections
    if args.limit is not None and (args.limit < 1 or listing):
        raise QueryError("Use --limit with a query and a positive number.")
    if args.groups and listing:
        raise QueryError("Use --groups with a search expression.")
    if args.fields:
        return _fields()

    reader = Reader(cli.find_root(args.dir), office=args.office)
    if args.collections:
        collections, _ = reader.search_definitions()
        if cli.FMT == "json":
            cli.print_json({k: dict(type=v.kind, ids=list(v.ids)) for k, v in collections.items()})
        else:
            _table(("collection", "type", "IDs"), (("$" + k, v.kind, ", ".join(v.ids)) for k, v in collections.items()))
        return
    resolver = Resolver(reader)
    # Reading standalone mail establishes the identity used to scope local aliases.
    try:
        conversations = Conversations(reader.threads())
    except SourceUnavailable:
        conversations = None
    expression = (args.expression or "").strip()
    if args.saved:
        saved = SavedSearches(resolver).read()
        if cli.FMT == "json":
            cli.print_json(saved)
        else:
            _table(("alias", "expression"), (("@" + k, v) for k, v in saved.items()))
        return
    if pairs:
        queries = _named_queries(pairs, resolver)
    elif expression:
        query = resolve(expression, resolver)
    else:
        raise QueryError("Enter a query or choose --fields or --saved.")
    index = SearchIndex(resolver, conversations if conversations is not None else Conversations())
    if conversations is None:
        index.unavailable.add("mail")
    if pairs:
        return _named_results(index, queries, args, show)
    return _results(index, query, args, show)


def run(args):
    try:
        return _run(args)
    except (QueryError, SourceUnavailable) as exc:
        raise cli.TodoError(str(exc)) from exc
