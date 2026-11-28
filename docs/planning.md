# Plan findings

Before `/plan` drafts a contract, it writes down what the code does today and the proof for it. Defects in a plan are cheapest to catch here, before any code is written: a reviewer (or you) can check each claim against the line it cites. This page is the full format; [`commands/plan.md`](../commands/plan.md) carries a compact copy.

## Where the files go

Three paths come from the optional `planning` object in `.claude/harness.json` (see [configuration.md](configuration.md#the-planning-keys)); `dev-harness-config get planning` prints them. `/plan` fills in `<yyyy-mm-dd>` (today) and `<slug>` (a short kebab-case name for the plan, the same in every path).

| Key | Default | What goes there |
|---|---|---|
| `planning.findingsPath` | `docs/plans/<yyyy-mm-dd>-<slug>.findings.md` | The findings file described below. |
| `planning.researchDir` | `docs/plans/<yyyy-mm-dd>-<slug>.research/` | Outside sources: one file per source, with its link and short quotes. |
| `planning.reviewPath` | `docs/plans/<yyyy-mm-dd>-<slug>.review.md` | The plan review file. `/plan` does not write it. |

The defaults sit next to the plan itself (`docs/plans/<yyyy-mm-dd>-<slug>.md`, when the project has no ticket tracker). The findings file and the research folder are the only files `/plan` writes before the owner approves; tickets are still written only after approval, and `/plan` commits nothing.

## The findings file

1. **Contradictions** come first: every place where the code disagrees with the spec, the plan or the owner's assumptions, each with file and line. Write `none found` when there are none, so a reader knows the check was made.
2. Then one entry per code area the plan touches, numbered `F1`, `F2`, ... under a heading that is only the ID (`## F3`). The anchor is then just `#f3`, so links from tickets keep working; never renumber, and mark a dropped entry `(dropped)` instead of deleting it. Each entry has:
   - **Where**: file and line range.
   - **Today**: what the code does now, as a short quote or an exact description.
   - **Change**: what must change, and which task changes it.
   - **Evidence**: the proof for each design choice: file and line, a test that pins the behaviour, or a command and its output.
3. A claim the code does not prove is marked `UNVERIFIED`, with what would prove it (a test to run, a file to read, a question for the owner). The contract's **Unknowns** point to these entries.
4. Outside sources (library docs, platform guidelines, store rules) go in the research folder, not in the findings file: one file per source with the link, the date read and short quotes. The entry that relies on one links to it.

## Example

```markdown
# Findings: search-accents

## Contradictions

- The spec says search already folds case; `src/search/query.py:41` compares the raw strings.

## F1

- **Where**: `src/search/query.py:30-58`
- **Today**: `match()` compares `term in title` with no normalisation (line 41).
- **Change**: fold case and accents on both sides before comparing (task 1).
- **Evidence**: `tests/test_query.py:12` pins the current case-sensitive result, so task 1 updates that test. Unicode folding uses the standard library only (see [research](2026-03-02-search-accents.research/unicode-nfkd.md)).

## F2

- **Where**: `src/search/index.py:88-102`
- **Today**: the index stores titles as typed.
- **Change**: none planned.
- **Evidence**: UNVERIFIED that the index is rebuilt on start; would be proved by reading `src/app/startup.py` or running the app with an empty cache.
```

## Linking from tickets

After approval, each ticket `/plan` writes links the entries it relies on, on the `Plan findings:` line under Scope in the ticket template, for example a link named `F1` to `../plans/2026-03-02-search-accents.findings.md#f1` (the target is relative to the ticket file). The ticket's `## Findings` heading is a different thing: it holds review findings.
