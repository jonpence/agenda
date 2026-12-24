# Review evidence

Read the card and compare the candidate with previous reviews. Check the
actual base and head revisions. A coverage match shows what was examined.
Only the reviewer can say whether the change passed.

```sh
agenda review T-1 --candidate HEAD --base main
```

When asked to record a review, use a public role and repository-relative
paths. Keep review records separate from the change under examination.
Use unique event IDs and check the timeline before retrying an interrupted
write. Here the reviewed branch starts at main and changes the parser limit.

```sh
agenda review T-1 round --event parser-round --who reviewer --base main --head HEAD --scope "Parser limit" --checks "Small inputs passed" --omitted "Load test" --body "Checked boundary inputs."
agenda review T-1 finding --event parser-limit --who reviewer --round parser-round --severity high --file src/parser.py --line 1 --expected "Accept 32 bytes" --body "Input of 21 bytes fails."
```

After committing the fix, the builder records the new revision. The finding
remains open for a reviewer to verify.

```sh
agenda review T-1 fix --who builder --finding parser-limit --head HEAD --body "Raised the limit to 32 bytes."
```

After independently checking that revision, the reviewer records the
observed result. A failing recheck uses `--result fail`. Inspect remaining
findings before reporting the outcome. Agenda stores events under
`todo/reviews/T-1/` in the default layout.

```sh
agenda review T-1 recheck --who reviewer --finding parser-limit --head HEAD --result pass --body "Inputs of 21 and 32 bytes now pass."
agenda review T-1 --format json
```
