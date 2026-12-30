"""CLI for the Infobox template consistency checker.

Two modes:
  python main.py --scan [--limit N] [--output report.html]
                  [--no-cache | --overwrite-cache]
      Scans all Wikipedia articles that embed the template and
      generates an HTML report.

  python main.py --check <article_title|URL|local_file> [--output PATH] [--open]
      Checks a single article or a local wikitext file (e.g. a draft)
      and prints the findings directly to the console. Writes an HTML
      report only with --output or --open (the latter defaults to report.html).

Both modes accept --fail-on SEVERITY, --disable-rule RULE_ID[,...],
--include-suppressed and --json [PATH]. The --scan-only flags (--limit,
--no-cache, --overwrite-cache) are ignored by --check, with a warning on
stderr.

--json [PATH] additionally writes the results as machine-readable JSON
(see json_report.py) to PATH, or to stdout if PATH is "-". Without a
PATH it goes next to the HTML report (report.json) when one is written,
and to stdout otherwise. Whenever JSON goes to stdout, all other console
output goes to stderr, so stdout carries exactly one JSON document.

--fail-on SEVERITY (default: low, i.e. everything) hides findings
below SEVERITY from the console and the report ("none" hides nothing
and never fails). Findings suppressed in suppressions.json (see
suppress.py) are hidden unless --include-suppressed is given, and never
count. Exit codes: 0 = no finding at or above --fail-on SEVERITY,
1 = such findings present, 2 = the run failed or the arguments were
invalid.
"""

import argparse
import contextlib
import difflib
import os
import re
import sys
import urllib.parse
import webbrowser
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import requests

import fetch
import json_report
import parse
import report
import rules
import suppress
from version import __version__

# Process exit codes. EXIT_ERROR deliberately matches argparse's own
# exit code for invalid arguments, so CI can treat "the tool couldn't do
# its job" (2) differently from "the tool found problems" (1).
EXIT_OK = 0
EXIT_FINDINGS = 1
EXIT_ERROR = 2

# Fail on any finding unless told otherwise (--fail-on none).
DEFAULT_FAIL_ON: str | None = rules.LOW

# Where --scan (or --check --open) writes HTML unless --output says otherwise.
DEFAULT_REPORT_PATH = "report.html"

# --json PATH value meaning "standard output".
JSON_STDOUT = "-"
# What argparse stores for a bare --json (no PATH): a unique object, so
# it can't be confused with any path the user actually typed.
_JSON_DEFAULT: Any = object()

# The one rule that can report an infobox too broken to be read. With it
# switched off, such a page must not pass for a clean one.
_BRACES_RULE_ID = "infobox_braces_unbalanced"

# Path prefix of an article URL (https://de.wikipedia.org/wiki/Title).
_WIKI_PATH_PREFIX = "/wiki/"
# Hosts a --check URL may point to: German Wikipedia, desktop and mobile.
# Every article is fetched from German Wikipedia (see fetch.py), so a URL
# from anywhere else would silently check a different article, if any.
_GERMAN_WIKIPEDIA_HOSTS = frozenset({"de.wikipedia.org", "de.m.wikipedia.org"})


class TargetUrlError(ValueError):
    """A --check URL that can't be turned into a German Wikipedia
    article title. Its message is meant for the console as-is."""


def _extract_title_from_input(user_input: str) -> str:
    """Turns a --check target into an article title. Plain titles pass
    through unchanged; URLs are parsed the way a browser copies them:
    percent-encoded (Chrome/Edge copy "J%C3%BCrgen_Schult"), possibly
    with a #section or ?oldid=..., or in the /w/index.php?title=...
    form of an old revision or edit link. Raises TargetUrlError for a
    URL that isn't on German Wikipedia or names no article, since
    looking it up anyway would only end in a confusing "not found"."""
    if not user_input.startswith(("http://", "https://")):
        return user_input
    try:
        url = urllib.parse.urlsplit(user_input)
    except ValueError as exc:  # e.g. an unbalanced "[" in the host
        raise TargetUrlError(
            f"'{user_input}' is not a valid web address -- copy the "
            "article's address from your browser's address bar again"
        ) from exc
    if url.hostname not in _GERMAN_WIKIPEDIA_HOSTS:
        raise TargetUrlError(
            f"'{user_input}' is not a German Wikipedia address (it points "
            f"to '{url.hostname or ''}') -- this tool only checks articles "
            "on de.wikipedia.org. Open the article on German Wikipedia and "
            "copy its address, or give just the article title instead"
        )
    if url.path.startswith(_WIKI_PATH_PREFIX):
        title = urllib.parse.unquote(url.path.removeprefix(_WIKI_PATH_PREFIX))
    else:
        title = urllib.parse.parse_qs(url.query).get("title", [""])[0]
    title = title.replace("_", " ").strip()
    if not title:
        raise TargetUrlError(
            f"'{user_input}' doesn't name an article -- open the article "
            "itself and copy its address (it looks like "
            "https://de.wikipedia.org/wiki/Usain_Bolt), or give just the "
            "article title instead"
        )
    return title


def _positive_int(value):
    """argparse type for --limit. Plain int() would silently accept a
    negative value (none of this parser's option strings look like a
    negative number, so argparse doesn't reject e.g. "-5" as an
    unrecognized flag) -- the MediaWiki API would only reject it much
    later, as an invalid 'eilimit'. Zero is rejected too:
    fetch.list_pages_using_template treats a falsy limit as
    "unlimited", so --limit 0 would silently scan everything instead
    of nothing."""
    try:
        n = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: '{value}'") from exc
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, got {n}")
    return n


def _severity(value: str) -> str | None:
    """argparse type for --fail-on. The canonical severity names (see
    rules.SEVERITY_ORDER) include "very high" with a space, which is
    awkward to type unquoted in a shell -- so "very-high" (and any
    capitalization) is accepted too and normalized to the canonical
    name. "none" maps to None, the only way to switch off failing on
    findings now that --fail-on defaults to "low"."""
    severity = value.strip().lower().replace("-", " ").replace("_", " ")
    if severity == "none":
        return None
    if severity not in rules.SEVERITY_ORDER:
        valid = ", ".join(s.replace(" ", "-") for s in rules.SEVERITY_ORDER)
        raise argparse.ArgumentTypeError(
            f"unknown severity '{value}' -- choose one of: {valid}, none"
        )
    return severity


def _rule_ids(value: str) -> list[str]:
    """argparse type for --disable-rule. Accepts a comma-separated list
    so several rules fit in one flag, and -- like _severity -- accepts
    "-" in place of "_" so ids can be typed either way. Unknown ids are
    rejected up front (with a "did you mean" hint for typos) rather
    than silently ignored: a mistyped id would otherwise leave the rule
    running, which looks exactly like the flag being broken."""
    ids = [item.strip().lower().replace("-", "_") for item in value.split(",")]
    if not all(ids):
        raise argparse.ArgumentTypeError(
            f"empty rule ID in '{value}' -- separate rule IDs with single "
            "commas, e.g. nation_nonstandard_format,update_outdated"
        )
    for rule_id in ids:
        if rule_id in rules.RULE_TITLES:
            continue
        if removed := rules.removed_rule_note(rule_id):
            raise argparse.ArgumentTypeError(
                f"{removed} -- delete it from --disable-rule"
            )
        message = f"unknown rule ID '{rule_id}'"
        if close := difflib.get_close_matches(rule_id, rules.RULE_TITLES, n=1):
            message += f" -- did you mean '{close[0]}'?"
        raise argparse.ArgumentTypeError(
            f"{message} (see the list of rule IDs in the README, or the "
            "rule ID shown next to each finding in --check output)"
        )
    return ids


def _check_output_path(path):
    """Best-effort pre-flight check for --output, so an obviously bad
    path fails immediately instead of after a multi-minute scan.
    Returns an error string, or None if the path looks writable. Not
    authoritative -- os.access doesn't reflect real ACL-based write
    permission on Windows, and the target could still change between
    this check and the actual write -- so the write itself (in
    run_scan) is still wrapped in a try/except as the final guard."""
    if not path.strip():
        return "the path must not be empty -- give a file name, e.g. report.html"
    if os.path.isdir(path):
        return f"'{path}' is a directory, not a file path"
    directory = os.path.dirname(os.path.abspath(path)) or "."
    if not os.path.isdir(directory):
        return f"directory '{directory}' does not exist"
    if not os.access(directory, os.W_OK):
        return f"no write permission for directory '{directory}'"
    return None


def _json_destination(value: Any, *, output: str | None) -> str | None:
    """A bare --json writes next to the HTML report when one is being
    written (report.html -> report.json), or prints JSON otherwise."""
    if value is None:
        return None
    if value is _JSON_DEFAULT:
        return (
            str(Path(output).with_suffix(".json"))
            if output is not None
            else JSON_STDOUT
        )
    return value


def _check_json_path(path: str, *, output: str | None) -> str | None:
    """Pre-flight check for a --json file path, like _check_output_path
    for --output, plus a guard against overwriting the HTML report (e.g.
    `--output results.json --json` would otherwise resolve both to the
    same file). Returns an error string, or None if the path looks OK."""
    if not path.strip():
        return (
            "the path must not be empty -- give a file name, or '-' to "
            "print the JSON to the console"
        )
    if output is not None and _same_path(path, output):
        return (
            f"'{path}' is also the HTML report's path (--output) -- give a "
            "different file name for the JSON"
        )
    return _check_output_path(path)


def _same_path(first: str | Path, second: str | Path) -> bool:
    """Also recognize aliases of an existing file, including hard links."""
    if Path(first).resolve() == Path(second).resolve():
        return True
    try:
        return Path(first).samefile(second)
    except OSError:
        return False


def _check_report_destination(path: str, target: str) -> str | None:
    """Protect the local draft and the suppressions file from being replaced
    by an exported report, including paths that resolve to the same file."""
    if os.path.isfile(target) and _same_path(path, target):
        return (
            f"'{path}' is also the draft file being checked -- "
            "give a different file name"
        )
    if _same_path(path, suppress.default_path()):
        return (
            f"'{path}' is also the suppressions.json file -- give a different file name"
        )
    return None


def _write_json(
    json_output: json_report.JsonOutput,
    results: dict[str, list[rules.Finding]],
    view: report.SuppressionView,
    run_info: json_report.RunInfo,
) -> bool:
    """Builds and writes the --json document. Returns False (after
    saying why) if the file couldn't be written, so the caller can end
    the run with EXIT_ERROR like a failed HTML report write."""
    document = json_report.build_document(results, view, run_info)
    try:
        json_output.write(document)
    except OSError as e:
        print(
            f"\nCould not write JSON to {json_output.description}: {e.strerror or e}."
        )
        return False
    return True


def _cache_status_note(use_cache: bool) -> str:
    """Composes the "(from cache where possible)" hint shown while
    loading article content and checking images, centralized here so every caller
    advertises the cache status consistently -- in particular, so the
    hint never appears when --no-cache (use_cache=False) disabled the
    cache."""
    return " (from cache where possible)" if use_cache else ""


def _format_severity_summary(counts: dict[str, int]) -> str:
    """Formats a counts-by-severity dict (see rules.count_by_severity)
    as e.g. "Total findings: 12 (Very high: 2, High: 3, Medium: 5,
    Low: 2)", for both --check and --scan console output."""
    total = sum(counts.values())
    breakdown = ", ".join(
        f"{severity.capitalize()}: {count}" for severity, count in counts.items()
    )
    return f"Total findings: {total} ({breakdown})"


def _describe_filter(
    finding_filter: rules.FindingFilter,
    suppressed_rules: frozenset[str] = frozenset(),
) -> str | None:
    """One-line description of an active --fail-on/--disable-rule
    filter and of rules suppressed as a whole in suppressions.json, for
    the console and the report, so a filtered (shorter) result isn't
    mistaken for a cleaner one. None if nothing is hidden (--fail-on low
    or none, no disabled or suppressed rules)."""
    parts = []
    if finding_filter.fail_on not in (None, rules.LOW):
        parts.append(
            f"showing only findings at or above '{finding_filter.fail_on}' "
            "severity (--fail-on)"
        )
    if finding_filter.disabled_rules:
        disabled = ", ".join(sorted(finding_filter.disabled_rules))
        parts.append(f"hiding findings of rule(s) {disabled} (--disable-rule)")
    if suppressed_rules and not finding_filter.include_suppressed:
        suppressed = ", ".join(sorted(suppressed_rules))
        parts.append(
            f"not running rule(s) {suppressed} (suppressed in "
            f"{suppress.SUPPRESSIONS_FILENAME})"
        )
    if not parts:
        return None
    return f"Filter active: {'; '.join(parts)}."


def _load_suppressions() -> suppress.SuppressionStore | None:
    """Loads suppressions.json from the working directory, printing the
    (already plain-language) reason and returning None if it's broken,
    so the caller can stop with EXIT_ERROR before any slow work."""
    try:
        return suppress.load(suppress.default_path())
    except suppress.SuppressionFileError as e:
        print(e)
        return None


def _skipped_rules(
    finding_filter: rules.FindingFilter, store: suppress.SuppressionStore
) -> frozenset[str]:
    """Rules not to run at all: --disable-rule ones, plus rules
    suppressed as a whole -- unless --include-suppressed asks to see
    their findings anyway."""
    if finding_filter.include_suppressed:
        return finding_filter.disabled_rules
    return finding_filter.disabled_rules | store.suppressed_rules


def _suppressed_hint(n_suppressed: int) -> str:
    return (
        f"{n_suppressed} suppressed finding(s) hidden (see "
        f"{suppress.SUPPRESSIONS_FILENAME}; use --include-suppressed to show "
        "them)."
    )


def _findings_exit_code(counts: dict[str, int], fail_on: str | None) -> int:
    """Returns EXIT_FINDINGS if --fail-on is set and at least one
    finding is at or above that severity, else EXIT_OK -- so CI jobs
    can gate on findings without parsing console output or the report.
    Prints the reason to stderr, since a non-zero exit would otherwise
    look like a crash to whoever reads the CI log."""
    if fail_on is None:
        return EXIT_OK
    threshold = rules.SEVERITY_ORDER[fail_on]
    n_failing = sum(
        count
        for severity, count in counts.items()
        if rules.SEVERITY_ORDER[severity] <= threshold
    )
    if n_failing == 0:
        return EXIT_OK
    print(
        f"Exiting with code {EXIT_FINDINGS}: {n_failing} finding(s) at or "
        f"above '{fail_on}' severity (--fail-on).",
        file=sys.stderr,
    )
    return EXIT_FINDINGS


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_console_text(text: str) -> str:
    """Escapes ASCII control characters -- including ANSI/terminal
    escape sequences (\\x1b), newlines, and carriage returns -- in text
    that ultimately originates from a Wikipedia article's wikitext
    (a finding's message) or from a user-supplied URL (the article
    title). Left unescaped, a crafted field value could move the
    cursor, hide/rewrite prior output, or change the terminal's title
    bar when printed verbatim; every finding is expected to render as
    a single plain-text console line anyway."""
    return _CONTROL_CHAR_RE.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def _print_findings(title, findings):
    print(f"\n=== {_sanitize_console_text(title)} ===")
    if not findings:
        print("  No findings.")
        return
    for f in findings:
        message = _sanitize_console_text(f.message)
        line = f"  [{f.severity.upper():9s}] {f.rule_id}: {message}"
        if f.note:
            line += f" (Note: {_sanitize_console_text(f.note)})"
        print(line)
    print(f"  {_format_severity_summary(rules.count_by_severity(findings))}")


def _print_suppressed(
    suppressed: list[tuple[rules.Finding, suppress.Suppression]],
    include_suppressed: bool,
) -> None:
    """Lists suppressed findings (--include-suppressed) or just says
    how many were hidden, so a quieter --check isn't mistaken for a
    cleaner article."""
    if not suppressed:
        return
    if not include_suppressed:
        print(f"  {_suppressed_hint(len(suppressed))}")
        return
    print(f"  Suppressed findings ({len(suppressed)}, not counted above):")
    for f, suppression in suppressed:
        message = _sanitize_console_text(f.message)
        reason = _sanitize_console_text(suppression.reason or "no reason given")
        print(
            f"  [{f.severity.upper():9s}] {f.rule_id}: {message} (Suppressed: {reason})"
        )


def _load_medal_aliases(
    session: requests.Session, medal_fields: Iterable[str], skipped: frozenset[str]
) -> dict[str, str | None] | None:
    """The competition names Vorlage:Medaillen Sommersport knows, for the
    rule medal_event_link_without_logo; None if the rule can't or needn't
    run. Costs one request, made only if one of the 'medaillen' values
    holds a linked name. As only this low-severity rule depends on it, a
    failure is a warning rather than the end of the run."""
    if "medal_event_link_without_logo" in skipped:
        return None
    if not any(parse.extract_linked_medal_events(value) for value in medal_fields):
        return None
    try:
        source = fetch.fetch_page_source(session, fetch.MEDAL_TEMPLATE_NAME)
    except (requests.RequestException, RuntimeError) as e:
        problem = f"could not be read ({_sanitize_console_text(str(e))})"
    else:
        if aliases := parse.parse_medal_aliases(source or ""):
            return aliases
        problem = "holds no list of competition names"
    print(
        f"Warning: {fetch.MEDAL_TEMPLATE_NAME} {problem} -- skipping the rule "
        "medal_event_link_without_logo in this run.",
        file=sys.stderr,
    )
    return None


def run_check(
    target,
    session=None,
    finding_filter: rules.FindingFilter | None = None,
    json_output: json_report.JsonOutput | None = None,
    *,
    output: str | None = None,
    open_output: bool = False,
) -> int:
    """Checks a single article (title/URL) or local wikitext file and
    prints the findings `finding_filter` keeps (default: all) to the
    console, minus suppressed ones (see suppress.py), and also writes
    them as JSON to `json_output` if given. Writes the same HTML report
    as --scan if `output` or `open_output` is given. Returns EXIT_ERROR
    if the suppressions file is broken, the target/template couldn't
    be resolved or a report couldn't be written, else EXIT_FINDINGS if
    the filter's `fail_on` is set and a kept, unsuppressed finding reaches
    that severity, else EXIT_OK."""
    if open_output and output is None:
        output = DEFAULT_REPORT_PATH
    session = session or fetch.get_session()
    finding_filter = finding_filter or rules.FindingFilter()
    store = _load_suppressions()
    if store is None:
        return EXIT_ERROR
    skipped = _skipped_rules(finding_filter, store)

    print(f"Checking '{_sanitize_console_text(target)}' ...")
    filter_note = _describe_filter(finding_filter, store.suppressed_rules)
    if filter_note:
        print(filter_note)

    if os.path.isfile(target):
        try:
            with open(target, encoding="utf-8") as fh:
                wikitext = fh.read()
        except UnicodeDecodeError:
            print(
                f"Could not read '{target}': not valid UTF-8 text -- "
                "save the draft as plain UTF-8 text, not .docx or "
                "another encoding (see README)."
            )
            return EXIT_ERROR
        except OSError as e:
            print(f"Could not read '{target}': {e.strerror or e}.")
            return EXIT_ERROR
        title = os.path.basename(target)
        categories = []
        source = "local_file"
    else:
        try:
            title = _extract_title_from_input(target)
        except TargetUrlError as e:
            print(_sanitize_console_text(f"{e}."))
            return EXIT_ERROR
        source = "wikipedia"
        data = fetch.fetch_pages_content_and_categories(session, [title])
        if title not in data:
            print(
                f"Article '{_sanitize_console_text(title)}' not found or has "
                "no retrievable wikitext revision."
            )
            return EXIT_ERROR
        page = data[title]
        wikitext = page["wikitext"]
        categories = page["categories"]
        # Report under Wikipedia's spelling ("usain Bolt" -> "Usain
        # Bolt"), so suppressions and JSON keys match a --scan's.
        title = page.get("title", title)

    infobox = parse.parse_infobox(wikitext)
    params = infobox.params
    if params is None:
        if infobox.broken_excerpt is None:
            print(
                "No Infobox Leichtathlet embedding found in "
                f"'{_sanitize_console_text(target)}'."
            )
            return EXIT_ERROR
        if _BRACES_RULE_ID in skipped:
            print(
                f"The infobox in '{_sanitize_console_text(target)}' can't be "
                "checked: its '{{' and '}}' don't match up. Enable the rule "
                f"{_BRACES_RULE_ID} for details."
            )
            return EXIT_ERROR
        params = {}

    # The existence lookups are the only costly part of a rule, so skip
    # them when the only rules needing them are disabled anyway.
    nation_codes = []
    if not skipped.issuperset(rules.NATION_EXISTENCE_RULE_IDS):
        nation_codes = rules.nation_codes_to_check(params.get("nation", ""))
    nation_exists = None
    if nation_codes:
        nation_exists = fetch.templates_exist(
            session, rules.nation_template_titles(nation_codes)
        )

    discipline = None
    if "discipline_link_unknown" not in skipped:
        discipline = rules.discipline_candidate(params.get("disziplin", ""))
    discipline_exists = None
    if discipline:
        discipline_exists = fetch.templates_exist(session, [discipline])

    medal_aliases = _load_medal_aliases(session, [params.get("medaillen", "")], skipped)

    image_titles = []
    if "image_missing" not in skipped:
        image_titles = parse.image_file_titles(params.get("bild", ""))
    image_exists = None
    if image_titles:
        image_exists = fetch.files_exist(session, image_titles)

    ctx = rules.Context(
        params=params,
        categories=categories,
        nation_exists=nation_exists,
        discipline_exists=discipline_exists,
        medal_aliases=medal_aliases,
        image_exists=image_exists,
        infobox=infobox,
    )
    findings = finding_filter.apply(rules.run_checks(ctx, skipped))
    findings, suppressed = store.partition(title, findings, params)
    _print_findings(title, findings)
    _print_suppressed(suppressed, finding_filter.include_suppressed)

    if output is not None or json_output is not None:
        view = report.SuppressionView(
            store=store, include_suppressed=finding_filter.include_suppressed
        )
        view.add_article(title, params, findings, suppressed)
        results = {title: findings}

        if output is not None:
            print(f"Writing report to '{os.path.abspath(output)}' ...")
            try:
                report.generate_html_report(
                    results,
                    output,
                    filter_note=filter_note,
                    suppressions=view,
                    draft_title=title if source == "local_file" else None,
                )
            except OSError as e:
                print(f"\nCould not write report to '{output}': {e.strerror or e}.")
                return EXIT_ERROR

        if json_output is not None:
            run_info = json_report.RunInfo(
                mode="check",
                tool_version=__version__,
                target=target,
                source=source,
                finding_filter=finding_filter,
                suppressed_rules=store.suppressed_rules,
            )
            if not _write_json(json_output, results, view, run_info):
                return EXIT_ERROR

    if open_output and output is not None:
        path = Path(output).resolve()
        print(f"Opening report in your default browser: {path} ...")
        webbrowser.open(path.as_uri())
        print("Opened report.")

    return _findings_exit_code(
        rules.count_by_severity(findings), finding_filter.fail_on
    )


def _warn_if_cache_stale(use_cache: bool, overwrite_cache: bool) -> None:
    """Prints a stderr warning suggesting --overwrite-cache once the
    oldest entry still in the cache is fetch.CACHE_STALE_AGE_DAYS or
    more days old (see fetch.cache_age_days() for why this is based on
    per-entry fetch timestamps rather than cache.json's own file age).
    A cache.json left over from a version of this tool older than that
    per-entry tracking has entries with no timestamp at all -- their age
    is unknown rather than 0, so that's flagged with its own message
    instead of being silently treated as fresh forever (see
    fetch.cache_has_untracked_entries()). Skipped entirely when the
    cache isn't actually being read (--no-cache) or is about to be
    refreshed anyway (--overwrite-cache), since neither case leaves
    stale data in play."""
    if not use_cache or overwrite_cache:
        return
    if fetch.cache_has_untracked_entries():
        print(
            "Warning: cache.json has entries from an older version of "
            "this tool that don't record when they were fetched, so "
            "their age can't be checked and they may be outdated. "
            "Re-run with --overwrite-cache to refresh them.",
            file=sys.stderr,
        )
        return
    age_days = fetch.cache_age_days()
    if age_days is None or age_days < fetch.CACHE_STALE_AGE_DAYS:
        return
    print(
        f"Warning: cache.json's oldest cached article data is "
        f"{age_days:.0f} days old (>= {fetch.CACHE_STALE_AGE_DAYS} days) "
        "and may be outdated. Re-run with --overwrite-cache to force a "
        "fresh fetch from Wikipedia.",
        file=sys.stderr,
    )


def run_scan(
    limit=None,
    output=DEFAULT_REPORT_PATH,
    use_cache=True,
    open_output=False,
    overwrite_cache=False,
    finding_filter: rules.FindingFilter | None = None,
    json_output: json_report.JsonOutput | None = None,
) -> int:
    """Fetches all articles embedding the template, runs the rule checks
    across the whole corpus, and writes the HTML report with the
    findings `finding_filter` keeps (default: all); suppressed findings
    (see suppress.py) go to a separate report section. The same results
    are also written as JSON to `json_output` if given. Returns a process
    exit code: EXIT_ERROR if the suppressions file is broken or the
    report or JSON couldn't be written, else EXIT_FINDINGS if the filter's
    `fail_on` is set and a kept, unsuppressed finding reaches that
    severity, else EXIT_OK. Findings are checked only after the report
    is written and opened, so a failing CI run still leaves the report
    behind."""
    session = fetch.get_session()
    finding_filter = finding_filter or rules.FindingFilter()
    store = _load_suppressions()
    if store is None:
        return EXIT_ERROR
    skipped = _skipped_rules(finding_filter, store)

    _warn_if_cache_stale(use_cache, overwrite_cache)
    filter_note = _describe_filter(finding_filter, store.suppressed_rules)
    if filter_note:
        print(filter_note)

    print("Fetching articles that embed the template ...")
    titles = fetch.list_pages_using_template(session, limit=limit)
    print(f"{len(titles)} articles found.")

    print(f"Loading wikitext and categories{_cache_status_note(use_cache)} ...")
    pages = fetch.fetch_all_with_cache(
        session, titles, use_cache=use_cache, overwrite_cache=overwrite_cache
    )

    print("Extracting infobox parameters ...")
    parsed = {}
    unreadable: list[str] = []
    all_nation_codes = set()
    all_disciplines = set()
    all_images: set[str] = set()
    for title, data in pages.items():
        infobox = parse.parse_infobox(data["wikitext"])
        params = infobox.params
        if params is None:
            if infobox.broken_excerpt is None:
                continue
            if _BRACES_RULE_ID in skipped:
                unreadable.append(title)
                continue
            params = {}
        parsed[title] = (infobox, params, data["categories"])
        all_nation_codes.update(rules.nation_codes_to_check(params.get("nation", "")))
        discipline = rules.discipline_candidate(params.get("disziplin", ""))
        if discipline:
            all_disciplines.add(discipline)
        all_images.update(parse.image_file_titles(params.get("bild", "")))

    if unreadable:
        print(
            f"Warning: {len(unreadable)} article(s) left out, since the braces of "
            f"their infobox don't balance and the rule {_BRACES_RULE_ID} is "
            f"switched off: {_sanitize_console_text(', '.join(unreadable))}",
            file=sys.stderr,
        )

    # Skip the existence lookups (the only costly part of a rule) when
    # the only rules needing them are disabled or suppressed anyway.
    nation_exists = None
    if not skipped.issuperset(rules.NATION_EXISTENCE_RULE_IDS):
        print(f"Checking {len(all_nation_codes)} distinct nation codes ...")
        nation_exists = fetch.templates_exist(
            session, rules.nation_template_titles(sorted(all_nation_codes))
        )

    discipline_exists = None
    if "discipline_link_unknown" not in skipped:
        print(f"Checking {len(all_disciplines)} distinct bare discipline links ...")
        discipline_exists = fetch.templates_exist(session, list(all_disciplines))

    medal_aliases = _load_medal_aliases(
        session,
        (params.get("medaillen", "") for _, params, _ in parsed.values()),
        skipped,
    )

    image_exists = None
    if "image_missing" not in skipped:
        print(
            f"Checking {len(all_images)} distinct image files"
            f"{_cache_status_note(use_cache)} ..."
        )
        image_exists = fetch.files_exist_with_cache(
            session, all_images, use_cache=use_cache, overwrite_cache=overwrite_cache
        )

    print("Running rule checks ...")
    results = {}
    suppression_view = report.SuppressionView(
        store=store,
        path=suppress.default_path(),
        include_suppressed=finding_filter.include_suppressed,
    )
    for title, (infobox, params, categories) in parsed.items():
        ctx = rules.Context(
            params=params,
            categories=categories,
            nation_exists=nation_exists,
            discipline_exists=discipline_exists,
            medal_aliases=medal_aliases,
            image_exists=image_exists,
            infobox=infobox,
        )
        findings = finding_filter.apply(rules.run_checks(ctx, skipped))
        results[title], suppressed = store.partition(title, findings, params)
        suppression_view.add_article(title, params, results[title], suppressed)

    output_path = os.path.abspath(output)
    print(f"Writing report to '{output_path}' ...")
    try:
        report.generate_html_report(
            results,
            output,
            n_scanned=len(parsed),
            filter_note=filter_note,
            suppressions=suppression_view,
        )
    except OSError as e:
        print(f"\nCould not write report to '{output}': {e.strerror or e}.")
        return EXIT_ERROR

    if json_output is not None:
        print(f"Writing JSON to {json_output.description} ...")
        run_info = json_report.RunInfo(
            mode="scan",
            tool_version=__version__,
            limit=limit,
            finding_filter=finding_filter,
            suppressed_rules=store.suppressed_rules,
        )
        if not _write_json(json_output, results, suppression_view, run_info):
            return EXIT_ERROR

    n_with_findings = sum(1 for f in results.values() if f)
    all_findings = [finding for findings in results.values() for finding in findings]
    counts = rules.count_by_severity(all_findings)
    severity_summary = _format_severity_summary(counts)
    print(
        f"\nDone. {n_with_findings} of {len(parsed)} articles have "
        f"findings. {severity_summary} Report: {output_path}"
    )
    if n_suppressed := len(suppression_view.suppressed):
        if finding_filter.include_suppressed:
            print(
                f"{n_suppressed} suppressed finding(s) are marked as such in "
                "the report and not counted above."
            )
        else:
            print(_suppressed_hint(n_suppressed))
    print()

    if open_output:
        print(f"Opening report in your default browser: {output_path} ...")
        webbrowser.open(f"file://{output_path}")
        print("Opened report.")

    return _findings_exit_code(counts, finding_filter.fail_on)


def _scan_only_flags_given(args: argparse.Namespace) -> list[str]:
    """Names of the --scan-only flags given on the command line. Each is
    detected by its argparse default (None or False). --check never
    reads or writes the caches, so the cache flags count too."""
    given = {
        "--limit": args.limit is not None,
        "--no-cache": args.no_cache,
        "--overwrite-cache": args.overwrite_cache,
    }
    return [flag for flag, is_given in given.items() if is_given]


def _warn_scan_only_flags(flags: list[str]) -> None:
    """Warns on stderr that scan-only flags are ignored with --check."""
    if not flags:
        return
    print(
        f"Warning: ignoring {', '.join(flags)} (--scan only) -- --check "
        "does not use the scan limit or caches.",
        file=sys.stderr,
    )


def main():
    """Parses CLI arguments and dispatches to run_check or run_scan.
    Returns a process exit code."""
    parser = argparse.ArgumentParser(
        description=(
            "WikipediaInfoboxConsistencyChecker - Consistency checker for "
            "Wikipedia Vorlage:Infobox templates"
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"WikipediaInfoboxConsistencyChecker {__version__}",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--scan",
        action="store_true",
        help="Check all articles that embed the template via the Wikipedia API",
    )
    group.add_argument(
        "--check",
        metavar="TARGET",
        help="Check a single article (title or URL) or a local wikitext file",
    )
    parser.add_argument(
        "--limit",
        type=_positive_int,
        default=None,
        help="Only scan the first N articles (for testing; --scan only)",
    )
    parser.add_argument(
        "--output",
        # None distinguishes plain --check from a requested report.
        default=None,
        help=f"Path for the HTML report (default with --scan or --open: "
        f"{DEFAULT_REPORT_PATH}; plain --check writes no HTML)",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore the local caches (cache.json and image_cache.json) and "
        "reload everything, without updating them. Can't be combined with "
        "--overwrite-cache (--scan only; --check never uses the caches)",
    )
    parser.add_argument(
        "--overwrite-cache",
        action="store_true",
        help="Force a fresh fetch from Wikipedia for every scanned article, "
        "overwriting their entries in the local cache (cache.json) even if "
        "already present, and check every image again instead of trusting "
        "image_cache.json. Use this to refresh outdated cached data -- the "
        "tool suggests it automatically once the cache is 30+ days old "
        "(--scan only; can't be combined with --no-cache)",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open the generated HTML report in the default browser "
        "after the check or scan finishes (writes report.html unless "
        "--output is given)",
    )
    parser.add_argument(
        "--fail-on",
        type=_severity,
        metavar="SEVERITY",
        default=DEFAULT_FAIL_ON,
        help="Only show findings with this severity or higher (in the "
        "console and the report), and exit with code 1 if any are left "
        "(one of: low, medium, high, very-high, none). Default: low, i.e. "
        "show every finding and exit with code 1 on any finding. Use "
        "'none' to show every finding but always exit with code 0 when "
        "the run completes. Errors (e.g. article not found) always exit "
        "with code 2",
    )
    parser.add_argument(
        "--disable-rule",
        type=_rule_ids,
        action="append",
        default=[],
        metavar="RULE_ID[,RULE_ID...]",
        help="Don't run these rules for this run (comma-separated, and "
        "the flag can be repeated), e.g. --disable-rule "
        "nation_nonstandard_format,update_outdated. The rule ID is shown next to "
        "each finding in --check output and in the report's Rule column; "
        "the README lists all of them. Disabled findings never cause "
        "exit code 1",
    )
    parser.add_argument(
        "--include-suppressed",
        action="store_true",
        help="Also show findings you suppressed as false positives (in "
        "suppressions.json, created from the HTML report), marked as "
        "suppressed and with your reason. They still never cause exit "
        "code 1",
    )
    parser.add_argument(
        "--json",
        nargs="?",
        const=_JSON_DEFAULT,
        default=None,
        metavar="PATH",
        help="Also save the results as machine-readable JSON, for scripts "
        "and CI (e.g. GitHub Actions). Give a file name, or '-' to print "
        "the JSON to the console instead (all other messages then go to "
        "stderr). Without a file name, saves it next to the HTML report "
        "(e.g. report.json) if one is written; otherwise prints it",
    )
    args = parser.parse_args()
    finding_filter = rules.FindingFilter(
        disabled_rules=frozenset(
            rule_id for ids in args.disable_rule for rule_id in ids
        ),
        fail_on=args.fail_on,
        include_suppressed=args.include_suppressed,
    )

    # args.check is "" (falsy, but not None) when the user passes
    # --check with an empty/whitespace-only value -- reject it
    # explicitly, since the truthiness check below would otherwise
    # silently misinterpret it as "--scan was chosen" instead.
    if args.check is not None and not args.check.strip():
        parser.error("--check TARGET must not be empty")

    scan = not args.check
    if scan and args.no_cache and args.overwrite_cache:
        parser.error(
            "--no-cache and --overwrite-cache can't be used together -- "
            "--no-cache neither reads nor updates the caches, while "
            "--overwrite-cache fetches everything fresh and saves it to the "
            "caches; use only one of them"
        )
    output = args.output
    if output is None and (scan or args.open):
        output = DEFAULT_REPORT_PATH
    if output is not None:
        output_error = _check_output_path(output)
        if not output_error and args.check:
            output_error = _check_report_destination(output, args.check)
        if output_error:
            parser.error(f"--output: {output_error}")

    json_output = None
    json_path = _json_destination(args.json, output=output)
    if json_path == JSON_STDOUT:
        json_output = json_report.JsonOutput(stream=sys.stdout)
    elif json_path is not None:
        json_error = _check_json_path(json_path, output=output)
        if not json_error and args.check:
            json_error = _check_report_destination(json_path, args.check)
        if json_error:
            parser.error(f"--json: {json_error}")
        json_output = json_report.JsonOutput(path=Path(json_path))

    # With the JSON on stdout, everything else goes to stderr, so a
    # script reading stdout gets exactly one JSON document.
    console = (
        contextlib.redirect_stdout(sys.stderr)
        if json_output is not None and json_output.stream is not None
        else contextlib.nullcontext()
    )
    with console:
        if args.check:
            # Only warn once all arguments are known to be valid, so a
            # usage error isn't preceded by a warning about other flags.
            _warn_scan_only_flags(_scan_only_flags_given(args))
            return run_check(
                args.check,
                finding_filter=finding_filter,
                json_output=json_output,
                output=output,
                open_output=args.open,
            )
        return run_scan(
            limit=args.limit,
            output=output,
            use_cache=not args.no_cache,
            open_output=args.open,
            overwrite_cache=args.overwrite_cache,
            finding_filter=finding_filter,
            json_output=json_output,
        )


if __name__ == "__main__":
    sys.exit(main())
