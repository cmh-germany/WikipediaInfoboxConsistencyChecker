# CLAUDE.md

Guidance for Claude Code (and any other AI assistant) working in this repository.

## Project Overview

WikipediaInfoboxConsistencyChecker finds consistency errors in German Wikipedia
article templates (currently only `Vorlage:Infobox Leichtathlet` template, e.g. a death date
given despite an "active" status), either for a single article/draft or across
all ~15,000 articles embedding the template. See [`README.md`](README.md) for
the full description, usage, severity levels, and known limitations — read it
before making non-trivial changes, and keep it in sync with the code (see
[Documentation](#documentation) below).

The program and all documentation, comments, commit messages, and CLI output
are in **English**, even though the target Wikipedia and its templates are
German-language.

## Project Structure

See [README.md](README.md#project-structure) for the file layout.

When adding a genuinely new concern (e.g. support for a second infobox
template), prefer a new module over growing an existing one into a grab-bag.
For anything smaller, extend the module that already owns that concern.

## Environment

* Python 3.11+ only. Use the local virtual environment (`.venv`).
* Install dependencies: `python -m pip install -r requirements-dev.txt`
  (pulls in `requirements.txt` plus test/lint tooling).

## Code Style

* Target Python 3.11+ and write modern, idiomatic, readable code: f-strings,
  `pathlib` over `os.path` in new code, `match` statements where they're
  clearer than an `if`/`elif` chain, built-in generics (`list[str]`, `dict[str,
  int]`) rather than `typing.List`/`typing.Dict`, dataclasses for simple data
  containers, walrus operator where it removes real duplication — but never
  cleverness for its own sake. Readability beats brevity.
* Follow PEP 8. `ruff format` is the formatter and is the final word on
  layout — don't hand-format against it.
* **Type hints are required on all public functions and methods** (parameters
  and return type). Private helpers (leading underscore) should be typed too
  whenever it aids readability, but it's not mandatory.
* **Docstrings are required on all public classes and on any function whose
  behavior isn't obvious from its name and signature** — in particular, explain
  *why* when a function works around a non-obvious constraint (see
  `main.py`'s `_positive_int` and `_check_output_path` for the tone/level of
  detail expected: short, focused on the non-obvious reasoning, not restating
  the code). Trivial one-line functions don't need one.
* Existing code predates some of these conventions (e.g. missing type hints).
  When you touch a function for another reason, it's fine to add hints/a
  docstring while you're there — but don't do drive-by rewrites of unrelated
  code just to backfill style.
* Use `is`/`is not` when comparing with `None`, `True`, or `False`; prefer
  list/dict comprehensions, generator expressions, and `enumerate()` over
  manually-managed index/counter variables.
* Use context managers (`with`) for file and other resource handling instead
  of manual open/close.

### Function design

* Keep each function to a single responsibility; prefer returning early over
  nesting the main logic inside conditionals.
* Never use a mutable object (list, dict, set) as a default argument value —
  use `None` and construct the mutable default inside the function body.
* Five or fewer parameters is the target; beyond that, group related values
  into a dataclass rather than adding more positional/keyword arguments.

### Class design

* Keep each class to a single responsibility with a simple `__init__`; if the
  class is just a data container, use `@dataclass` instead of hand-writing it.
* Prefer composition over inheritance.
* Use `@property` for computed attributes rather than a getter-style method.

## Rule Accuracy

The goal is to find true errors and to keep false positives to a minimum.

* When a case can't be told apart reliably from a correct article, or has no
  safe fix, don't report it.
* **Document what is ignored in a follow-up issue.** When a change knowingly
  leaves out cases that may be true errors, open a GitHub issue for them (or
  extend an existing one) instead of only mentioning them in the PR. State
  what is ignored and why, how many articles are affected, real examples, and
  what would be needed to report them. Link the issue in the PR, and describe
  the gap in the README's Known Limitations.
* No issue is needed for cases that are correct as they are, or that the
  maintainer has decided not to track.

## Error Handling

* Never swallow an exception silently — at minimum log it; a bare `except:`
  (or `except Exception:` used as a catch-all) is not acceptable where a
  specific exception type is known.
* Catch the specific exception type you expect and can meaningfully handle,
  not a broad type that also hides unrelated bugs.
* Error messages must be meaningful and actionable — see [CLI
  Design](#cli-design) for the additional bar CLI-facing errors must clear.

## Security

* This tool only ever reads public Wikipedia content (`fetch.py`); it does
  not currently need credentials. If a future change introduces any secret,
  token, or API key, it must come from an environment variable or a local,
  `.gitignore`d file — never be hard-coded or committed.
* Never log or print a URL, header, or other value that could carry a secret
  (e.g. an API key in a query string).

## Linting, Formatting & Type Checking

Run these before considering any change finished:

```sh
ruff format .
ruff check .
mypy .
```

Fix everything both tools report for lines you touched; don't suppress
warnings with blanket `# noqa` / `# type: ignore` — narrow, justified
exceptions (with a short comment explaining why) are fine when a rule
genuinely doesn't apply.

## Testing

* **Run the full test suite after every change**, not just tests you think
  are related:
  ```sh
  python -m pytest
  ```
  All tests must pass before a change is considered done.
* **Add tests for every new feature, CLI flag, or rule** — don't leave new
  functionality uncovered. Follow the existing suite's approach: real
  Infobox Leichtathlet snapshots in `tests/fixtures/` plus hand-crafted edge
  cases, no real network calls (`fetch.py` is mocked).
* When fixing a bug, add a regression test that fails before the fix and
  passes after.
* **Aim for >80% coverage on business logic** (`parse.py`, `rules.py`,
  `report.py`, and `main.py`'s `run_check`/`run_scan`) — check with:
  ```sh
  python -m pytest --cov=. --cov-report=term-missing
  ```
  (requires `pytest-cov`, see `requirements-dev.txt`). Argument-parsing
  boilerplate and `__main__` guards don't need to be chased for coverage's
  own sake — focus on the logic that decides what's flagged and how.
  Coverage is a floor, not proof of good tests: see below.

### Test design

Good tests matter more than many tests. This tool's value is that it
flags real errors and stays quiet on correct articles, so a test that
can't fail, or that runs on data the tool never meets, is worse than no
test: it gives false confidence. Line coverage says nothing about this
(a real bug once hid behind 100% coverage of `rules.py`, see #147).

* **Every test must be able to fail.** When you write a test, break the
  code it covers on purpose (delete the check, flip the comparison) and
  confirm the test fails; then restore it. Watch for inputs that make
  the assertion true anyway, e.g. an empty existence map that can't
  flag anything, or a value parsed differently than the test name
  claims (`"2026-08"` is a year, not a month).
* **Test both sides.** Every rule and every branch needs at least one
  case where it fires and one realistic near-miss where it doesn't (a
  different status, the same value in trailing context, a similar
  category name). For thresholds, test just inside and just outside
  each limit.
* **Use realistic data.**
  * Prefer real wikitext: the snapshots in `tests/fixtures/` (each with
    its revision id and capture date, so it can be checked against the
    live article), or values copied from real articles. Mark such
    values in parametrize lists (`# real: <article>`), so nobody drops
    them as hypothetical.
  * Hand-written inputs must look like what editors actually write
    (refs, `<small>`, templates, wikilinks around values), not just the
    clean textbook form.
  * Synthetic `Finding`s must be ones the code can produce: real rule
    id, its real severity and params. Better: get them from
    `run_all_checks` on realistic params. Never feed in values the
    parser can't produce (e.g. empty strings, which `extract_params`
    drops).
  * Clearly label adversarial inputs (huge digit runs, control
    characters) as robustness tests.
* **Assert precisely.** Check exactly what the test is about: the full
  set of rule ids where unrelated findings would be a bug, the exact
  exit code, the message where the message is the subject. Avoid weak
  checks like `result != EXIT_ERROR` or a bare `SystemExit`, and don't
  rely on sort order (`findings[0]`); use a lookup by rule id. Don't
  assert on incidental console wording in tests about something else.
* **Don't repeat yourself.**
  * Test each behaviour once, at the lowest level that owns it: the
    full matrix of input forms in `test_parse.py`, and in
    `test_rules.py` one representative case per kind of input, showing
    the rule uses the parsed value.
  * Use `@pytest.mark.parametrize` instead of near-identical test
    functions, and don't add a test that checks nothing an existing one
    doesn't already check.
  * Put shared setup (fake fetch responses, sample drafts, stubs) in
    one helper or fixture, never in copied `monkeypatch.setattr` blocks.
* **Keep tests isolated and deterministic.** No real network calls, no
  reading or writing the real `cache.json` or `suppressions.json`, and a
  fixed `today` for anything date-based. A missing stub should make the
  test fail, not quietly reach Wikipedia or the developer's files.
* **Comments say what a case covers, not when it was added.** Write
  "footnotes are ignored", not "Review 5 of #140"; the history is in
  git.

## CLI Design

* All functionality is exposed via CLI flags in `main.py` (`argparse`) — this
  tool is meant to be usable by non-developers, not just as a library.
* Keep flag names consistent and few: reuse an existing flag's name and
  meaning for the same concept elsewhere rather than inventing a synonym
  (e.g. `--output` always means "path to write a report to"). Prefer
  long, descriptive `--flag-names` over single-letter shortcuts — this is a
  low-frequency, occasionally-used tool, not a daily-driver CLI where typing
  speed matters.
* Every flag needs clear `help=` text usable by someone without programming
  background, and errors from bad input (see `_positive_int`,
  `_check_output_path`) should say in plain language what was wrong and,
  where possible, how to fix it — the target audience includes non-developer
  Wikipedia editors, per the [Troubleshooting section of the
  README](README.md#troubleshooting).
* Don't add a new flag for something that can be inferred or reasonably
  defaulted — every flag is a small tax on the non-developer users this tool
  is for.

## Git Workflow

* When starting work on a GitHub issue, first `git fetch origin` and pull all
  changes from the `main` branch. Then create a new branch named after the
  issue (e.g. `20-cli-argument---overwrite-cache-flag-with-cache-age-detection`
  for
  https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/20).
  All commits for that issue happen on this branch.
* Commit in small, focused, logically-independent steps rather than one
  large commit per task — each commit should represent one coherent change
  that could be reviewed on its own. Split by logical change, not by file:
  e.g. one commit per rule/behavior fixed, not one commit for "all the fixes"
  plus one for "all the READMEs". Tests always get their own commit,
  separate from the implementation they cover.
* Write clear, descriptive commit messages in English: a concise summary
  line (imperative mood, e.g. "Add medal-year range check"), and, when the
  *why* isn't obvious from the diff alone, a body of **at most three bullet
  points** — if it doesn't fit in three, the commit is probably doing too
  much and should be split instead of the message padded out.
* Don't mix formatting-only changes with behavioral changes in the same
  commit.

## Documentation

* `README.md` is the primary entry point for developers and users and should
  stay thorough: when you add a flag, rule, module, or limitation, update the
  corresponding README section (Usage, Severity Levels, Project Structure,
  Known Limitations) in the same change, not as a follow-up.
* If a new rule was validated against live articles, follow the existing
  "Rule Validation" convention described in the README.
