"""Tests for main.py's command-line interface: argument parsing/
dispatch (--scan vs. --check, --limit, --output, --no-cache, --open,
--fail-on, --json), the --check target-resolution logic (article title, article
URL, local wikitext file), and the exit codes --fail-on produces
(including via a real subprocess). run_scan's internals (the actual scan loop) are
out of scope here -- these tests are about the CLI surface, not the
scan business logic.

run_check/run_scan themselves make real network calls via fetch.py, so
every test here either fully mocks fetch/report, or (for --scan)
replaces run_scan itself, to keep the suite network-free."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

import main
import report

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")
MAIN_PY = os.path.abspath(main.__file__)


def _recording_stub(calls: list[dict]):
    """Stub for run_scan: records its kwargs into `calls` and returns 0
    (a successful exit code), for tests that assert run_scan was never
    (or was) invoked with particular arguments."""

    def _stub(**kw):
        calls.append(kw)
        return 0

    return _stub


def _has_finding_row(report_html: str, rule_id: str) -> bool:
    """Whether the report has a finding row (main table or suppressed
    section) for `rule_id`. Plain substring checks no longer work since
    the "Suppress whole rules" section names every rule."""
    return f'data-rule="{rule_id}" data-article=' in report_html


# ---------------------------------------------------------------------
# _extract_title_from_input
# ---------------------------------------------------------------------


def test_extract_title_from_https_url():
    url = "https://de.wikipedia.org/wiki/Usain_Bolt"
    assert main._extract_title_from_input(url) == "Usain Bolt"


def test_extract_title_from_http_url():
    url = "http://de.wikipedia.org/wiki/Heike_Drechsler"
    assert main._extract_title_from_input(url) == "Heike Drechsler"


def test_extract_title_from_url_with_multiple_underscores():
    url = "https://de.wikipedia.org/wiki/Leichtathletik-Weltmeisterschaften_2019"
    assert (
        main._extract_title_from_input(url) == "Leichtathletik-Weltmeisterschaften 2019"
    )


def test_extract_title_from_plain_title_is_passthrough():
    assert main._extract_title_from_input("Usain Bolt") == "Usain Bolt"


@pytest.mark.parametrize(
    "plain",
    [
        "Jürgen Schult",
        "J%C3%BCrgen_Schult",  # not a URL, so not decoded
        "Usain Bolt#Erfolge",
        "drafts/athlete.wikitext",
    ],
)
def test_extract_title_leaves_non_url_input_unchanged(plain):
    assert main._extract_title_from_input(plain) == plain


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        # Regression tests for issue #84: browser-copied URLs.
        ("https://de.wikipedia.org/wiki/J%C3%BCrgen_Schult", "Jürgen Schult"),
        ("https://de.wikipedia.org/wiki/Usain_Bolt#Erfolge", "Usain Bolt"),
        ("https://de.wikipedia.org/wiki/Usain_Bolt?oldid=123", "Usain Bolt"),
        (
            "https://de.wikipedia.org/w/index.php?title=Usain_Bolt&oldid=123",
            "Usain Bolt",
        ),
        (
            "https://de.wikipedia.org/w/index.php?title=J%C3%BCrgen_Schult&action=edit",
            "Jürgen Schult",
        ),
        ("https://de.m.wikipedia.org/wiki/Usain_Bolt", "Usain Bolt"),
        ("https://DE.Wikipedia.org/wiki/Usain_Bolt", "Usain Bolt"),
        ("https://de.wikipedia.org/wiki/AC/DC", "AC/DC"),
    ],
)
def test_extract_title_from_browser_copied_url(url, expected):
    assert main._extract_title_from_input(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://en.wikipedia.org/wiki/Usain_Bolt",
        "https://example.com/wiki/Usain_Bolt",
        "https://de.wikipedia.org.example.com/wiki/Usain_Bolt",
    ],
)
def test_extract_title_rejects_non_german_wikipedia_host(url):
    with pytest.raises(main.TargetUrlError, match="not a German Wikipedia address"):
        main._extract_title_from_input(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://de.wikipedia.org/",
        "https://de.wikipedia.org/wiki/",
        "https://de.wikipedia.org/wiki/_",
        "https://de.wikipedia.org/wiki/___",
        "https://de.wikipedia.org/w/index.php?title=__&oldid=123",
        "https://de.wikipedia.org/w/index.php?curid=123",
    ],
)
def test_extract_title_rejects_url_without_article(url):
    with pytest.raises(main.TargetUrlError, match="doesn't name an article"):
        main._extract_title_from_input(url)


def test_extract_title_rejects_malformed_url():
    with pytest.raises(main.TargetUrlError, match="not a valid web address"):
        main._extract_title_from_input("https://[de.wikipedia.org/wiki/Usain_Bolt")


@pytest.mark.parametrize(
    "title",
    [
        "Jürgen Schult",
        "Kurt Bendlin (Leichtathlet)",
        "Jürgen Straub (Leichtathlet, 1953)",
        "Wer wird Millionär?",
        "100 % Leistung",
        "Mann & Frau",
        "Wer wird Millionär? 100 % & mehr, (Show)",
    ],
)
def test_extract_title_round_trips_report_article_url(title):
    # A link copied from the HTML report or the JSON output must lead
    # --check back to the same article.
    assert main._extract_title_from_input(report.article_url(title)) == title


# ---------------------------------------------------------------------
# _print_findings
# ---------------------------------------------------------------------


def test_print_findings_empty(capsys):
    main._print_findings("Test Article", [])
    out = capsys.readouterr().out
    assert "=== Test Article ===" in out
    assert "No findings." in out


def test_print_findings_lists_severity_rule_and_message(capsys):
    from rules import Finding

    finding = Finding("some_rule", "high", "Something is wrong", params=["x"])
    main._print_findings("Test Article", [finding])
    out = capsys.readouterr().out
    assert "HIGH" in out
    assert "some_rule" in out
    assert "Something is wrong" in out


def test_print_findings_prints_severity_summary(capsys):
    from rules import Finding

    findings = [
        Finding("r1", "very high", "m1"),
        Finding("r2", "high", "m2"),
        Finding("r3", "low", "m3"),
    ]
    main._print_findings("Test Article", findings)
    out = capsys.readouterr().out
    assert "Total findings: 3 (Very high: 1, High: 1, Medium: 0, Low: 1)" in out


def test_print_findings_no_summary_line_when_empty(capsys):
    main._print_findings("Test Article", [])
    out = capsys.readouterr().out
    assert "Total findings" not in out


def test_print_findings_shows_note_when_present(capsys):
    from rules import Finding

    finding = Finding("some_rule", "high", "Something is wrong", note="Extra context")
    main._print_findings("Test Article", [finding])
    out = capsys.readouterr().out
    assert "(Note: Extra context)" in out


def test_print_findings_no_note_suffix_when_absent(capsys):
    from rules import Finding

    finding = Finding("some_rule", "high", "Something is wrong")
    main._print_findings("Test Article", [finding])
    out = capsys.readouterr().out
    assert "Note:" not in out


def test_print_findings_escapes_control_chars_in_note(capsys):
    from rules import Finding

    finding = Finding("some_rule", "high", "Something is wrong", note="Bad\x1b[31m")
    main._print_findings("Test Article", [finding])
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\\x1b[31m" in out


def test_print_findings_escapes_control_chars_in_message(capsys):
    from rules import Finding

    # e.g. a crafted "sterbedatum" value smuggling an ANSI escape sequence
    finding = Finding("some_rule", "high", "Some\x1b[31mvalue\x1b[0m")
    main._print_findings("Test Article", [finding])
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\\x1b[31mvalue\\x1b[0m" in out


def test_print_findings_escapes_control_chars_in_title(capsys):
    main._print_findings("Evil\x1b]0;pwned\x07Title", [])
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\x07" not in out
    assert "\\x1b]0;pwned\\x07Title" in out


def test_sanitize_console_text_escapes_newlines_and_carriage_returns():
    assert main._sanitize_console_text("a\nb\rc") == "a\\x0ab\\x0dc"


def test_sanitize_console_text_leaves_plain_text_unchanged():
    text = "Something is wrong with birth year 1990 (ä, ö, ü included)"
    assert main._sanitize_console_text(text) == text


# ---------------------------------------------------------------------
# _cache_status_note
# ---------------------------------------------------------------------


def test_cache_status_note_when_cache_enabled():
    assert main._cache_status_note(True) == " (from cache where possible)"


def test_cache_status_note_when_cache_disabled():
    assert main._cache_status_note(False) == ""


# ---------------------------------------------------------------------
# _warn_if_cache_stale (issue #20)
# ---------------------------------------------------------------------


def _mock_no_untracked_entries(monkeypatch):
    """Most of these tests are only exercising the days-based branch of
    _warn_if_cache_stale, so the untracked-entries check (see
    test_warn_if_cache_stale_warns_about_untracked_entries below) is
    mocked out of the way -- otherwise it would fall through to the
    real fetch.cache_has_untracked_entries(), reading whatever
    cache.json happens to exist on this machine."""
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: False)


def test_warn_if_cache_stale_warns_when_cache_old(monkeypatch, capsys):
    _mock_no_untracked_entries(monkeypatch)
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: 45)
    main._warn_if_cache_stale(use_cache=True, overwrite_cache=False)
    err = capsys.readouterr().err
    assert "45 days old" in err
    assert "oldest" in err.lower()
    assert "--overwrite-cache" in err


def test_warn_if_cache_stale_silent_when_cache_fresh(monkeypatch, capsys):
    _mock_no_untracked_entries(monkeypatch)
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: 5)
    main._warn_if_cache_stale(use_cache=True, overwrite_cache=False)
    assert capsys.readouterr().err == ""


def test_warn_if_cache_stale_silent_when_no_cache_file_yet(monkeypatch, capsys):
    _mock_no_untracked_entries(monkeypatch)
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: None)
    main._warn_if_cache_stale(use_cache=True, overwrite_cache=False)
    assert capsys.readouterr().err == ""


def test_warn_if_cache_stale_silent_when_cache_disabled(monkeypatch, capsys):
    # use_cache=False must short-circuit before either fetch.py call --
    # cache_age_days/cache_has_untracked_entries are deliberately left
    # unmocked so a real (accidental) call would fail loudly.
    main._warn_if_cache_stale(use_cache=False, overwrite_cache=False)
    assert capsys.readouterr().err == ""


def test_warn_if_cache_stale_silent_when_overwriting_cache(monkeypatch, capsys):
    # overwrite_cache=True must short-circuit before either fetch.py
    # call, for the same reason as above.
    main._warn_if_cache_stale(use_cache=True, overwrite_cache=True)
    assert capsys.readouterr().err == ""


def test_warn_if_cache_stale_warns_about_untracked_entries(monkeypatch, capsys):
    # A cache.json from before per-entry fetch timestamps existed: its
    # age is unknown, not "fresh" -- must warn regardless of what
    # cache_age_days() would report, and must not even call it (an
    # untracked cache has no reliable "oldest timestamp" to report).
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: True)
    monkeypatch.setattr(
        main.fetch,
        "cache_age_days",
        lambda: (_ for _ in ()).throw(AssertionError("should not be called")),
    )

    main._warn_if_cache_stale(use_cache=True, overwrite_cache=False)

    err = capsys.readouterr().err
    assert "older version" in err
    assert "--overwrite-cache" in err


def test_run_scan_prints_stale_cache_warning(monkeypatch, capsys, tmp_path):
    _stub_empty_scan(monkeypatch)
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: 31)

    result = main.run_scan(output=str(tmp_path / "report.html"))

    assert result == 0
    assert "31 days old" in capsys.readouterr().err


def test_run_scan_overwrite_cache_skips_stale_warning(monkeypatch, capsys, tmp_path):
    _stub_empty_scan(monkeypatch)
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: 90)

    result = main.run_scan(output=str(tmp_path / "report.html"), overwrite_cache=True)

    assert result == 0
    assert capsys.readouterr().err == ""


def test_run_scan_prints_untracked_cache_entries_warning(monkeypatch, capsys, tmp_path):
    # e.g. a cache.json left over from before per-entry fetch timestamps
    # existed (see issue #20 discussion) -- must warn even though
    # cache_age_days() alone would find nothing to report.
    _stub_empty_scan(monkeypatch)
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: True)

    result = main.run_scan(output=str(tmp_path / "report.html"))

    assert result == 0
    assert "older version" in capsys.readouterr().err


def test_run_scan_passes_overwrite_cache_to_fetch(monkeypatch, tmp_path):
    _stub_empty_scan(monkeypatch)
    seen: dict[str, bool] = {}
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: (
            seen.update(overwrite_cache=overwrite_cache) or {}
        ),
    )

    main.run_scan(output=str(tmp_path / "report.html"), overwrite_cache=True)

    assert seen["overwrite_cache"] is True


# ---------------------------------------------------------------------
# _format_severity_summary
# ---------------------------------------------------------------------


def test_format_severity_summary_matches_issue_example():
    counts = {"very high": 2, "high": 3, "medium": 5, "low": 2}
    assert main._format_severity_summary(counts) == (
        "Total findings: 12 (Very high: 2, High: 3, Medium: 5, Low: 2)"
    )


def test_format_severity_summary_all_zero():
    counts = {"very high": 0, "high": 0, "medium": 0, "low": 0}
    assert main._format_severity_summary(counts) == (
        "Total findings: 0 (Very high: 0, High: 0, Medium: 0, Low: 0)"
    )


# ---------------------------------------------------------------------
# --version
# ---------------------------------------------------------------------


def test_version_flag_prints_version_and_exits_0(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["main.py", "--version"])
    with pytest.raises(SystemExit) as exc_info:
        main.main()
    assert exc_info.value.code == 0
    assert main.__version__ in capsys.readouterr().out


def test_version_flag_does_not_require_scan_or_check(monkeypatch):
    # --version must work standalone, without tripping the otherwise
    # required --scan/--check mutually exclusive group.
    monkeypatch.setattr(sys, "argv", ["main.py", "--version"])
    with pytest.raises(SystemExit) as exc_info:
        main.main()
    assert exc_info.value.code == 0


# ---------------------------------------------------------------------
# Argument parsing / dispatch (main())
# ---------------------------------------------------------------------


def test_scan_and_check_both_missing_is_an_error(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py"])
    with pytest.raises(SystemExit):
        main.main()


def test_scan_and_check_both_given_is_an_error(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--check", "Usain Bolt"])
    with pytest.raises(SystemExit):
        main.main()


def test_limit_must_be_an_integer(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--limit", "not-a-number"])
    with pytest.raises(SystemExit):
        main.main()


def test_limit_rejects_negative_value(monkeypatch):
    # argparse parses "-5" as a value fine (no option string looks
    # like a negative number) -- this must still be rejected, since a
    # negative eilimit would otherwise reach the MediaWiki API.
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--limit", "-5"])
    with pytest.raises(SystemExit):
        main.main()


def test_limit_rejects_zero(monkeypatch):
    # 0 is falsy in Python -- fetch.list_pages_using_template treats a
    # falsy limit as "unlimited", so silently accepting 0 here would
    # mean "--limit 0" scans everything instead of nothing.
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--limit", "0"])
    with pytest.raises(SystemExit):
        main.main()


def test_limit_accepts_positive_value(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--limit", "10"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls["limit"] == 10


def test_check_rejects_empty_target(monkeypatch):
    # args.check == "" is falsy but not None -- without an explicit
    # check, `if args.check:` in main() would misread this as "--scan
    # was chosen" and silently run a full scan instead of erroring.
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", ""])
    calls: list[dict] = []
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))
    with pytest.raises(SystemExit):
        main.main()
    assert calls == []


def test_check_rejects_whitespace_only_target(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "   "])
    with pytest.raises(SystemExit):
        main.main()


def test_scan_invokes_run_scan_with_defaults(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls == {
        "limit": None,
        "output": "report.html",
        "use_cache": True,
        "open_output": False,
        "overwrite_cache": False,
        "finding_filter": main.rules.FindingFilter(),
        "json_output": None,
    }


def test_scan_passes_through_limit_output_no_cache_and_open(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "main.py",
            "--scan",
            "--limit",
            "50",
            "--output",
            "athletes.html",
            "--no-cache",
            "--open",
        ],
    )
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls == {
        "limit": 50,
        "output": "athletes.html",
        "use_cache": False,
        "open_output": True,
        "overwrite_cache": False,
        "finding_filter": main.rules.FindingFilter(),
        "json_output": None,
    }


def test_scan_passes_through_overwrite_cache(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--overwrite-cache"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls["overwrite_cache"] is True


def test_check_invokes_run_check_with_target(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "Usain Bolt"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        main, "run_check", lambda target, **kw: calls.update(target=target, **kw) or 0
    )
    main.main()
    assert calls["target"] == "Usain Bolt"


def test_check_passes_target_through_unmodified_url(monkeypatch):
    # main() itself doesn't resolve titles/URLs -- that happens inside
    # run_check -- so the raw --check value must reach run_check as-is.
    url = "https://de.wikipedia.org/wiki/Usain_Bolt"
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", url])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        main, "run_check", lambda target, **kw: calls.update(target=target, **kw) or 0
    )
    main.main()
    assert calls["target"] == url


# --scan-only flags given with --check are ignored, with one warning line.
SCAN_ONLY_FLAG_ARGS = {
    "--limit": ["--limit", "5"],
    "--output": ["--output", "athletes.html"],
    "--no-cache": ["--no-cache"],
    "--overwrite-cache": ["--overwrite-cache"],
    "--open": ["--open"],
}


def _run_main_with_check_stub(monkeypatch, extra_args, exit_code=main.EXIT_OK):
    """Runs main() for `--check "Usain Bolt"` plus `extra_args` with
    run_check/run_scan stubbed out; returns (exit code, run_check calls,
    run_scan calls)."""
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "Usain Bolt", *extra_args])
    check_calls: list[dict] = []
    scan_calls: list[dict] = []

    def fake_run_check(target, **kw):
        check_calls.append(dict(target=target, **kw))
        return exit_code

    monkeypatch.setattr(main, "run_check", fake_run_check)
    monkeypatch.setattr(main, "run_scan", _recording_stub(scan_calls))
    return main.main(), check_calls, scan_calls


@pytest.mark.parametrize("flag", SCAN_ONLY_FLAG_ARGS)
def test_check_warns_about_each_scan_only_flag(monkeypatch, capsys, flag):
    exit_code, check_calls, scan_calls = _run_main_with_check_stub(
        monkeypatch, SCAN_ONLY_FLAG_ARGS[flag]
    )
    err = capsys.readouterr().err
    warnings = [line for line in err.splitlines() if line.startswith("Warning:")]
    assert len(warnings) == 1
    assert flag in warnings[0]
    assert "--scan only" in warnings[0]
    # The check still runs as usual.
    assert exit_code == main.EXIT_OK
    assert len(check_calls) == 1
    assert scan_calls == []


def test_check_lists_multiple_scan_only_flags_in_one_warning(monkeypatch, capsys):
    _run_main_with_check_stub(
        monkeypatch, ["--output", "athletes.html", "--open", "--limit", "5"]
    )
    warnings = [
        line
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("Warning:")
    ]
    assert len(warnings) == 1
    assert "--limit, --output, --open" in warnings[0]


def test_check_without_scan_only_flags_prints_no_warning(monkeypatch, capsys):
    _run_main_with_check_stub(
        monkeypatch, ["--fail-on", "high", "--include-suppressed"]
    )
    captured = capsys.readouterr()
    assert "Warning" not in captured.err
    assert "Warning" not in captured.out


def test_check_warning_keeps_run_check_exit_code(monkeypatch):
    exit_code, _, _ = _run_main_with_check_stub(
        monkeypatch, ["--open"], exit_code=main.EXIT_FINDINGS
    )
    assert exit_code == main.EXIT_FINDINGS


def test_check_ignores_unwritable_output_path(monkeypatch, tmp_path):
    # --output is ignored with --check, so a bad path mustn't abort the
    # check with an --output error.
    missing_dir_path = str(tmp_path / "missing" / "report.html")
    exit_code, check_calls, _ = _run_main_with_check_stub(
        monkeypatch, ["--output", missing_dir_path]
    )
    assert exit_code == main.EXIT_OK
    assert len(check_calls) == 1


@pytest.mark.parametrize(
    ("extra_args", "flags"),
    [
        (["--output", ""], "--output"),
        (["--output", " "], "--output"),
        (["--no-cache", "--overwrite-cache"], "--no-cache, --overwrite-cache"),
    ],
)
def test_check_only_warns_about_invalid_scan_only_flags(
    monkeypatch, capsys, extra_args, flags
):
    # Arguments --scan rejects are ignored with --check, so they only
    # get the usual warning instead of an error.
    exit_code, check_calls, _ = _run_main_with_check_stub(monkeypatch, extra_args)
    err = capsys.readouterr().err
    assert exit_code == main.EXIT_OK
    assert len(check_calls) == 1
    assert f"Warning: ignoring {flags} (--scan only)" in err


@pytest.mark.parametrize(
    ("args", "messages"),
    [
        # e.g. an unset shell variable: --output "$REPORT"
        (["--output", ""], ["--output:", "must not be empty"]),
        (["--output", "   "], ["--output:", "must not be empty"]),
        (
            ["--no-cache", "--overwrite-cache"],
            ["--no-cache", "--overwrite-cache", "only one of them"],
        ),
    ],
)
def test_scan_rejects_invalid_arguments_before_fetching(
    monkeypatch, capsys, args, messages
):
    calls: list[dict] = []
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", *args])
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))

    with pytest.raises(SystemExit) as exc_info:
        main.main()

    assert exc_info.value.code == main.EXIT_ERROR
    err = capsys.readouterr().err
    for message in messages:
        assert message in err
    assert calls == []


def test_check_json_path_error_is_not_preceded_by_scan_only_warning(
    monkeypatch, capsys, tmp_path
):
    # The warning must only appear once all arguments are valid, so a
    # usage error isn't muddled by a hint about unrelated flags.
    missing_dir_path = str(tmp_path / "missing" / "out.json")
    with pytest.raises(SystemExit) as exc_info:
        _run_main_with_check_stub(monkeypatch, ["--open", "--json", missing_dir_path])
    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "--json:" in err
    assert "Warning" not in err


# --no-cache and --overwrite-cache can't be combined, so leave out one.
@pytest.mark.parametrize("left_out", ["--no-cache", "--overwrite-cache"])
def test_scan_with_scan_only_flags_prints_no_warning(monkeypatch, capsys, left_out):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "main.py",
            "--scan",
            *(
                arg
                for flag, args in SCAN_ONLY_FLAG_ARGS.items()
                if flag != left_out
                for arg in args
            ),
        ],
    )
    monkeypatch.setattr(main, "run_scan", lambda **kw: 0)
    main.main()
    captured = capsys.readouterr()
    assert "Warning" not in captured.err
    assert "Warning" not in captured.out


def test_scan_without_output_still_defaults_to_report_html(monkeypatch):
    # --output defaults to None (so --check can detect it); --scan must
    # still resolve that to report.html, also for a bare --json.
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--json"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls["output"] == "report.html"
    assert calls["json_output"].path == Path("report.json")


# ---------------------------------------------------------------------
# run_check: local file / article title / URL / not-found / no-infobox
# ---------------------------------------------------------------------


def _stub_everything_exists(monkeypatch) -> None:
    """Answers the existence lookups a real article triggers (its nation
    template, its image) without the network."""
    for lookup in ("templates_exist", "files_exist"):
        monkeypatch.setattr(
            main.fetch, lookup, lambda session, titles: dict.fromkeys(titles, True)
        )


def test_run_check_local_wikitext_file(monkeypatch, capsys):
    _stub_everything_exists(monkeypatch)
    path = os.path.join(FIXTURES_DIR, "usain_bolt.wikitext")

    result = main.run_check(path)

    assert result == 0
    out = capsys.readouterr().out
    assert "usain_bolt.wikitext" in out
    assert "No findings." in out


def test_run_check_prints_current_action_message(monkeypatch, capsys):
    _stub_everything_exists(monkeypatch)
    path = os.path.join(FIXTURES_DIR, "usain_bolt.wikitext")

    main.run_check(path)

    out = capsys.readouterr().out
    assert f"Checking '{path}' ..." in out


def test_run_check_resolves_article_url_to_title_before_fetching(monkeypatch):
    seen = {}

    def fake_fetch(session, titles):
        seen["titles"] = titles
        return {}

    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(main.fetch, "fetch_pages_content_and_categories", fake_fetch)

    main.run_check("https://de.wikipedia.org/wiki/Usain_Bolt")

    assert seen["titles"] == ["Usain Bolt"]


def test_run_check_resolves_percent_encoded_url_before_fetching(monkeypatch):
    # Regression test for issue #84.
    seen = {}

    def fake_fetch(session, titles):
        seen["titles"] = titles
        return {}

    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(main.fetch, "fetch_pages_content_and_categories", fake_fetch)

    main.run_check("https://de.wikipedia.org/wiki/J%C3%BCrgen_Schult#Erfolge")

    assert seen["titles"] == ["Jürgen Schult"]


def _fake_api_query_normalizing_usain_bolt(session, params, stop_when=None):
    """Stand-in for fetch._api_query that answers like MediaWiki does
    for a non-canonical spelling: the page comes back under its
    normalized title "Usain Bolt", with a 'normalized' (from -> to)
    entry for the requested title."""
    with open(
        os.path.join(FIXTURES_DIR, "usain_bolt.wikitext"), encoding="utf-8"
    ) as fh:
        wikitext = fh.read()
    requested = params["titles"]
    normalized = []
    if requested != "Usain Bolt":
        normalized.append({"fromencoded": False, "from": requested, "to": "Usain Bolt"})
    page = {
        "title": "Usain Bolt",
        "revisions": [{"slots": {"main": {"content": wikitext}}}],
        "categories": [],
    }
    return {"normalized": normalized, "pages": {"Usain Bolt": page}}


@pytest.mark.parametrize(
    "target",
    [
        "Usain Bolt",
        "usain Bolt",
        "https://de.wikipedia.org/wiki/usain_Bolt",
        "https://de.wikipedia.org/wiki/_Usain_Bolt_",
    ],
)
def test_run_check_finds_article_under_normalized_title(monkeypatch, capsys, target):
    # Regression test for issue #110: MediaWiki uppercases the first
    # letter and trims underscores, so the fetch result must still be
    # found under the title the user typed.
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch, "_api_query", _fake_api_query_normalizing_usain_bolt
    )
    _stub_everything_exists(monkeypatch)

    result = main.run_check(target)

    assert result != main.EXIT_ERROR
    out = capsys.readouterr().out
    assert "not found" not in out
    assert "No Infobox Leichtathlet embedding found" not in out


def test_run_check_escapes_control_characters_from_decoded_url_title(
    monkeypatch, capsys
):
    # A percent-encoded ESC/BEL must not reach the terminal raw once the
    # title is decoded -- it could rewrite the terminal's title bar.
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch, "fetch_pages_content_and_categories", lambda session, titles: {}
    )

    result = main.run_check("https://de.wikipedia.org/wiki/%1B%5D0;pwned%07")

    assert result == main.EXIT_ERROR
    captured = capsys.readouterr()
    for stream in (captured.out, captured.err):
        assert "\x1b" not in stream
        assert "\x07" not in stream
    assert "\\x1b]0;pwned\\x07" in captured.out
    assert "not found" in captured.out


def test_run_check_no_infobox_message_escapes_control_characters(monkeypatch, capsys):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch,
        "fetch_pages_content_and_categories",
        lambda session, titles: {
            titles[0]: {"wikitext": "No infobox here.", "categories": []}
        },
    )

    result = main.run_check("Bad\x1b]0;pwned\x07Title")

    assert result == main.EXIT_ERROR
    out = capsys.readouterr().out
    assert "\x1b" not in out
    assert "\x07" not in out
    assert "No Infobox Leichtathlet embedding found" in out


def test_run_check_foreign_url_returns_2_without_fetching(monkeypatch, capsys):
    def fail_fetch(session, titles):
        raise AssertionError("must not fetch a foreign URL's title")

    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(main.fetch, "fetch_pages_content_and_categories", fail_fetch)

    result = main.run_check("https://en.wikipedia.org/wiki/Usain_Bolt")

    assert result == main.EXIT_ERROR
    out = capsys.readouterr().out
    assert "is not a German Wikipedia address" in out
    assert "en.wikipedia.org" in out


def test_run_check_article_not_found_returns_2_and_prints_message(monkeypatch, capsys):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch,
        "fetch_pages_content_and_categories",
        lambda session, titles: {},
    )

    result = main.run_check("Nonexistent Article XYZ")

    assert result == main.EXIT_ERROR
    assert "not found" in capsys.readouterr().out


def test_run_check_no_infobox_found_returns_2_and_prints_message(monkeypatch, capsys):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch,
        "fetch_pages_content_and_categories",
        lambda session, titles: {
            titles[0]: {"wikitext": "no infobox here", "categories": []}
        },
    )

    result = main.run_check("Some Random Article")

    assert result == main.EXIT_ERROR
    assert "No Infobox Leichtathlet embedding found" in capsys.readouterr().out


def test_run_check_local_file_invalid_encoding_returns_2(tmp_path, capsys):
    # A draft accidentally saved as UTF-16 (e.g. from a word processor
    # default) instead of plain UTF-8 -- realistic given the README
    # explicitly warns against saving as .docx/rich text.
    path = tmp_path / "draft.wikitext"
    path.write_bytes("{{Infobox Leichtathlet|status=a}}".encode("utf-16"))

    result = main.run_check(str(path))

    assert result == main.EXIT_ERROR
    assert "not valid UTF-8" in capsys.readouterr().out


def test_run_check_local_file_unreadable_returns_2(monkeypatch, capsys, tmp_path):
    import builtins

    path = tmp_path / "draft.wikitext"
    path.write_text("{{Infobox Leichtathlet|status=a}}", encoding="utf-8")

    real_open = builtins.open

    def fake_open(file, *args, **kwargs):
        if os.fspath(file) == str(path):
            raise PermissionError(13, "Permission denied")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fake_open)

    result = main.run_check(str(path))

    assert result == main.EXIT_ERROR
    assert "Could not read" in capsys.readouterr().out


# ---------------------------------------------------------------------
# --output validation and report-write failure handling
# ---------------------------------------------------------------------


def test_scan_rejects_output_path_in_nonexistent_directory(monkeypatch, tmp_path):
    bad_output = tmp_path / "no_such_subdir" / "report.html"
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--output", str(bad_output)])
    calls: list[dict] = []
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))

    with pytest.raises(SystemExit):
        main.main()
    # Must fail before doing any (slow, network-bound) scan work.
    assert calls == []


def test_scan_rejects_output_path_that_is_a_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--output", str(tmp_path)])
    calls: list[dict] = []
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))

    with pytest.raises(SystemExit):
        main.main()
    assert calls == []


def test_scan_accepts_output_path_in_existing_writable_directory(monkeypatch, tmp_path):
    output = tmp_path / "report.html"
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--output", str(output)])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)

    main.main()

    assert calls["output"] == str(output)


def test_run_scan_report_write_failure_returns_2_instead_of_crashing(
    monkeypatch, capsys
):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch, "list_pages_using_template", lambda session, limit=None: []
    )
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {},
    )
    monkeypatch.setattr(main.fetch, "templates_exist", lambda session, titles: {})
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: None)
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: False)

    def raise_permission_error(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(main.report, "generate_html_report", raise_permission_error)

    result = main.run_scan(output="Z:/no_access/report.html")

    assert result == main.EXIT_ERROR
    assert "Could not write report" in capsys.readouterr().out


def test_run_scan_prints_severity_summary(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch,
        "list_pages_using_template",
        lambda session, limit=None: ["Retired Athlete"],
    )
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {
            "Retired Athlete": {
                # status='a' (active) with a career end given -- a
                # "high" severity contradiction
                # (career_end_despite_active). The last update is
                # also more than 5 years old, which triggers a "low"
                # severity update_outdated finding.
                "wikitext": (
                    "{{Infobox Leichtathlet|status=a|karriereende=2020-01-01"
                    "|update=2015-01-01}}"
                ),
                "categories": [],
            }
        },
    )
    monkeypatch.setattr(main.fetch, "templates_exist", lambda session, titles: {})
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: None)
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: False)

    result = main.run_scan(output=str(tmp_path / "report.html"))

    assert result == main.EXIT_FINDINGS
    out = capsys.readouterr().out
    assert "Total findings: 2 (Very high: 0, High: 1, Medium: 0, Low: 1)" in out


# ---------------------------------------------------------------------
# run_scan: console-output consistency (issue #15)
# ---------------------------------------------------------------------


def _stub_empty_scan(monkeypatch):
    """Mocks fetch.py so run_scan completes instantly against an empty
    article list, for tests that only care about console output.
    Includes cache_age_days/cache_has_untracked_entries so tests don't
    fall through to the real implementations -- which would read this
    machine's actual cache.json (if any) instead of being isolated."""
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch, "list_pages_using_template", lambda session, limit=None: []
    )
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {},
    )
    monkeypatch.setattr(main.fetch, "templates_exist", lambda session, titles: {})
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: None)
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: False)


def test_run_scan_no_cache_hint_when_cache_disabled(monkeypatch, capsys, tmp_path):
    _stub_empty_scan(monkeypatch)

    result = main.run_scan(output=str(tmp_path / "report.html"), use_cache=False)

    assert result == 0
    assert "from cache where possible" not in capsys.readouterr().out


def test_run_scan_shows_cache_hint_when_cache_enabled(monkeypatch, capsys, tmp_path):
    _stub_empty_scan(monkeypatch)

    result = main.run_scan(output=str(tmp_path / "report.html"), use_cache=True)

    assert result == 0
    assert "from cache where possible" in capsys.readouterr().out


def test_run_scan_prints_writing_report_message(monkeypatch, capsys, tmp_path):
    _stub_empty_scan(monkeypatch)
    output = tmp_path / "report.html"

    result = main.run_scan(output=str(output))

    assert result == 0
    assert (
        f"Writing report to '{os.path.abspath(str(output))}'" in capsys.readouterr().out
    )


def test_run_scan_open_prints_opening_and_opened_messages(
    monkeypatch, capsys, tmp_path
):
    _stub_empty_scan(monkeypatch)
    opened_urls: list[str] = []
    monkeypatch.setattr(main.webbrowser, "open", opened_urls.append)
    output = tmp_path / "report.html"

    result = main.run_scan(output=str(output), open_output=True)

    assert result == 0
    out = capsys.readouterr().out
    assert "Opening report in your default browser" in out
    assert "Opened report." in out
    assert opened_urls == [f"file://{os.path.abspath(str(output))}"]


def test_run_scan_no_open_messages_or_browser_call_when_open_output_false(
    monkeypatch, capsys, tmp_path
):
    _stub_empty_scan(monkeypatch)
    opened_urls: list[str] = []
    monkeypatch.setattr(main.webbrowser, "open", opened_urls.append)

    result = main.run_scan(output=str(tmp_path / "report.html"), open_output=False)

    assert result == 0
    out = capsys.readouterr().out
    assert "Opening report" not in out
    assert "Opened report." not in out
    assert opened_urls == []


def test_run_scan_done_line_ends_with_newline_before_next_output(
    monkeypatch, capsys, tmp_path
):
    # The "Done." line must be its own line, cleanly separated from
    # whatever prints next (here: the --open messages) rather than
    # running together on one line.
    _stub_empty_scan(monkeypatch)
    monkeypatch.setattr(main.webbrowser, "open", lambda url: True)

    result = main.run_scan(output=str(tmp_path / "report.html"), open_output=True)

    assert result == 0
    lines = capsys.readouterr().out.splitlines()
    done_index = next(i for i, line in enumerate(lines) if line.startswith("Done."))
    opening_index = next(
        i for i, line in enumerate(lines) if line.startswith("Opening report")
    )
    # "Done." must be a self-contained line, with a blank line before
    # the next message rather than the two running together.
    assert lines[done_index + 1] == ""
    assert opening_index > done_index + 1


# ---------------------------------------------------------------------
# --fail-on: CI-friendly exit codes (issue #12)
# ---------------------------------------------------------------------

# status='a' (active) with a career end -> one "high" finding
# (career_end_despite_active); an update more than 5 years old -> one
# "low" finding (update_outdated). No nation/disziplin, so run_check
# needs no template-existence lookups (and so no network) for it.
_HIGH_AND_LOW_WIKITEXT = (
    "{{Infobox Leichtathlet|status=a|karriereende=2020-01-01|update=2015-01-01}}"
)


def _stub_scan_with_high_and_low_findings(monkeypatch):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch,
        "list_pages_using_template",
        lambda session, limit=None: ["Retired Athlete"],
    )
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {
            "Retired Athlete": {"wikitext": _HIGH_AND_LOW_WIKITEXT, "categories": []}
        },
    )
    monkeypatch.setattr(main.fetch, "templates_exist", lambda session, titles: {})
    monkeypatch.setattr(main.fetch, "cache_age_days", lambda: None)
    monkeypatch.setattr(main.fetch, "cache_has_untracked_entries", lambda: False)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("low", "low"),
        ("HIGH", "high"),
        ("very-high", "very high"),
        ("very_high", "very high"),
        ("very high", "very high"),
    ],
)
def test_severity_type_normalizes_spelling(value, expected):
    assert main._severity(value) == expected


@pytest.mark.parametrize("value", ["none", "None", " NONE "])
def test_severity_type_none_disables_failing(value):
    assert main._severity(value) is None


def test_severity_type_rejects_unknown_value_and_lists_choices():
    with pytest.raises(main.argparse.ArgumentTypeError) as exc_info:
        main._severity("critical")
    message = str(exc_info.value)
    assert "critical" in message
    assert "very-high, high, medium, low, none" in message


@pytest.mark.parametrize(
    ("fail_on", "expected"),
    [
        (None, 0),
        ("low", 1),
        ("medium", 1),
        ("high", 1),
        ("very high", 0),
    ],
)
def test_findings_exit_code_thresholds(fail_on, expected):
    counts = {"very high": 0, "high": 1, "medium": 0, "low": 2}
    assert main._findings_exit_code(counts, fail_on) == expected


def test_findings_exit_code_zero_when_no_findings():
    counts = dict.fromkeys(main.rules.SEVERITY_ORDER, 0)
    assert main._findings_exit_code(counts, "low") == 0


def test_findings_exit_code_explains_failure_on_stderr(capsys):
    counts = {"very high": 1, "high": 2, "medium": 0, "low": 5}
    main._findings_exit_code(counts, "high")
    err = capsys.readouterr().err
    assert "3 finding(s) at or above 'high' severity" in err


def test_fail_on_rejects_unknown_severity(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--fail-on", "critical"])
    calls: list[dict] = []
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))
    with pytest.raises(SystemExit) as exc_info:
        main.main()
    assert exc_info.value.code == 2
    assert calls == []


def test_scan_passes_through_fail_on(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--fail-on", "very-high"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls["finding_filter"].fail_on == "very high"


def test_scan_fail_on_none_passes_none(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--fail-on", "none"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls["finding_filter"].fail_on is None


def test_check_defaults_to_fail_on_low(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "X"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        main, "run_check", lambda target, **kw: calls.update(target=target, **kw) or 0
    )
    main.main()
    assert calls["finding_filter"].fail_on == "low"


def test_check_passes_through_fail_on(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "X", "--fail-on", "low"])
    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        main, "run_check", lambda target, **kw: calls.update(target=target, **kw) or 0
    )
    main.main()
    assert calls["finding_filter"].fail_on == "low"


@pytest.mark.parametrize(
    ("fail_on", "expected"),
    [(None, 0), ("high", 1), ("low", 1), ("very high", 0)],
)
def test_run_check_exit_code_respects_fail_on(tmp_path, fail_on, expected):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    assert (
        main.run_check(
            str(path), finding_filter=main.rules.FindingFilter(fail_on=fail_on)
        )
        == expected
    )


def test_run_check_fails_on_any_finding_by_default(tmp_path):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    assert main.run_check(str(path)) == main.EXIT_FINDINGS


def test_run_scan_fails_on_any_finding_by_default(monkeypatch, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    result = main.run_scan(output=str(tmp_path / "report.html"))
    assert result == main.EXIT_FINDINGS


def test_run_scan_without_findings_exits_0_by_default(monkeypatch, tmp_path):
    _stub_empty_scan(monkeypatch)
    result = main.run_scan(output=str(tmp_path / "report.html"))
    assert result == main.EXIT_OK


def test_run_check_fail_on_still_prints_findings(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    main.run_check(str(path), finding_filter=main.rules.FindingFilter(fail_on="low"))
    assert "career_end_despite_active" in capsys.readouterr().out


def test_run_check_fail_on_hides_findings_below_threshold(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    main.run_check(str(path), finding_filter=main.rules.FindingFilter(fail_on="high"))
    out = capsys.readouterr().out
    assert "career_end_despite_active" in out
    assert "update_outdated" not in out
    assert "Total findings: 1 (Very high: 0, High: 1, Medium: 0, Low: 0)" in out


def test_run_check_fail_on_none_still_shows_every_finding(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    result = main.run_check(
        str(path), finding_filter=main.rules.FindingFilter(fail_on=None)
    )
    out = capsys.readouterr().out
    assert result == main.EXIT_OK
    assert "career_end_despite_active" in out
    assert "update_outdated" in out


def test_run_check_only_low_findings_hidden_by_fail_on_exits_0(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=a|update=2015-01-01}}", encoding="utf-8"
    )
    result = main.run_check(
        str(path), finding_filter=main.rules.FindingFilter(fail_on="medium")
    )
    assert result == main.EXIT_OK
    assert "No findings." in capsys.readouterr().out


def test_run_scan_fail_on_hides_findings_in_report_and_summary(
    monkeypatch, capsys, tmp_path
):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    output = tmp_path / "report.html"

    main.run_scan(
        output=str(output), finding_filter=main.rules.FindingFilter(fail_on="high")
    )

    out = capsys.readouterr().out
    assert "Total findings: 1 (Very high: 0, High: 1, Medium: 0, Low: 0)" in out
    report_html = output.read_text(encoding="utf-8")
    assert _has_finding_row(report_html, "career_end_despite_active")
    assert not _has_finding_row(report_html, "update_outdated")


@pytest.mark.parametrize(
    ("fail_on", "expected"),
    [(None, 0), ("medium", 1), ("very high", 0)],
)
def test_run_scan_exit_code_respects_fail_on(monkeypatch, tmp_path, fail_on, expected):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    result = main.run_scan(
        output=str(tmp_path / "report.html"),
        finding_filter=main.rules.FindingFilter(fail_on=fail_on),
    )
    assert result == expected


def test_run_scan_fail_on_still_writes_and_opens_report(monkeypatch, tmp_path):
    # The non-zero exit must not cost CI users the report itself.
    _stub_scan_with_high_and_low_findings(monkeypatch)
    opened_urls: list[str] = []
    monkeypatch.setattr(main.webbrowser, "open", opened_urls.append)
    output = tmp_path / "report.html"

    result = main.run_scan(
        output=str(output),
        open_output=True,
        finding_filter=main.rules.FindingFilter(fail_on="low"),
    )

    assert result == 1
    assert output.is_file()
    assert len(opened_urls) == 1


def test_run_scan_report_write_failure_still_returns_2_with_fail_on(
    monkeypatch, capsys
):
    _stub_scan_with_high_and_low_findings(monkeypatch)

    def raise_permission_error(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(main.report, "generate_html_report", raise_permission_error)

    assert (
        main.run_scan(
            output="Z:/no_access/report.html",
            finding_filter=main.rules.FindingFilter(fail_on="low"),
        )
        == main.EXIT_ERROR
    )
    assert "Could not write report" in capsys.readouterr().out


# ---------------------------------------------------------------------
# --disable-rule (issue #10)
# ---------------------------------------------------------------------


def test_rule_ids_type_splits_on_commas_and_strips_whitespace():
    assert main._rule_ids("nation_nonstandard_format, update_outdated") == [
        "nation_nonstandard_format",
        "update_outdated",
    ]


def test_rule_ids_type_accepts_hyphens_and_capitals():
    assert main._rule_ids("Update-Outdated") == ["update_outdated"]


def test_rule_ids_type_rejects_unknown_id_with_suggestion():
    with pytest.raises(main.argparse.ArgumentTypeError) as exc_info:
        main._rule_ids("update_outdate")
    message = str(exc_info.value)
    assert "unknown rule ID 'update_outdate'" in message
    assert "did you mean 'update_outdated'?" in message


def test_rule_ids_type_rejects_removed_missing_birthplace():
    # Removed in v0.4 (issue #41); no compatibility alias is kept, but
    # the error says why and how to fix it.
    with pytest.raises(main.argparse.ArgumentTypeError) as exc_info:
        main._rule_ids("Missing-Birthplace")
    message = str(exc_info.value)
    assert message == (
        "the rule 'missing_birthplace' was removed in v0.4 (missing data "
        "isn't a consistency error) -- delete it from --disable-rule"
    )


def test_rule_ids_type_typo_of_removed_id_gets_generic_message():
    with pytest.raises(main.argparse.ArgumentTypeError) as exc_info:
        main._rule_ids("missing_birthplac")
    message = str(exc_info.value)
    assert "unknown rule ID 'missing_birthplac'" in message
    assert "was removed" not in message


def test_rule_ids_type_rejects_unknown_id_without_close_match():
    with pytest.raises(main.argparse.ArgumentTypeError) as exc_info:
        main._rule_ids("xyz")
    message = str(exc_info.value)
    assert "unknown rule ID 'xyz'" in message
    assert "did you mean" not in message


@pytest.mark.parametrize("value", ["", "update_outdated,", "a,,b"])
def test_rule_ids_type_rejects_empty_items(value):
    with pytest.raises(main.argparse.ArgumentTypeError) as exc_info:
        main._rule_ids(value)
    assert "empty rule ID" in str(exc_info.value)


def test_disable_rule_repeated_flags_are_merged(monkeypatch):
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "main.py",
            "--scan",
            "--disable-rule",
            "nation_nonstandard_format,update_outdated",
            "--disable-rule",
            "height_implausible",
            "--fail-on",
            "high",
        ],
    )
    calls: dict[str, Any] = {}
    monkeypatch.setattr(main, "run_scan", lambda **kw: calls.update(kw) or 0)
    main.main()
    assert calls["finding_filter"] == main.rules.FindingFilter(
        disabled_rules=frozenset(
            {"nation_nonstandard_format", "update_outdated", "height_implausible"}
        ),
        fail_on="high",
    )


def test_check_passes_disabled_rules_to_run_check(monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["main.py", "--check", "X", "--disable-rule", "update_outdated"]
    )
    calls: dict[str, Any] = {}
    monkeypatch.setattr(
        main, "run_check", lambda target, **kw: calls.update(target=target, **kw) or 0
    )
    main.main()
    assert calls["finding_filter"].disabled_rules == {"update_outdated"}


def test_disable_rule_rejects_unknown_id_before_running(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--disable-rule", "bogus"])
    calls: list[dict] = []
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))
    with pytest.raises(SystemExit) as exc_info:
        main.main()
    assert exc_info.value.code == 2
    assert calls == []


def test_run_check_disabled_rule_is_not_printed_and_does_not_fail(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=a|update=2015-01-01}}", encoding="utf-8"
    )
    finding_filter = main.rules.FindingFilter(
        disabled_rules=frozenset({"update_outdated"})
    )
    result = main.run_check(str(path), finding_filter=finding_filter)
    out = capsys.readouterr().out
    assert result == main.EXIT_OK
    assert "] update_outdated:" not in out
    assert "No findings." in out


def test_run_check_disabled_rule_is_not_run(monkeypatch, tmp_path):
    called = []

    def _spy_check(ctx):
        called.append(ctx)
        return []

    monkeypatch.setattr(
        main.rules, "CHECK_RULE_IDS", {_spy_check: frozenset({"update_outdated"})}
    )
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=a|update=2015-01-01}}", encoding="utf-8"
    )
    finding_filter = main.rules.FindingFilter(
        disabled_rules=frozenset({"update_outdated"})
    )

    main.run_check(str(path), finding_filter=finding_filter)

    assert called == []


def test_run_check_disabled_rule_combined_with_fail_on(tmp_path, capsys):
    # The high finding is disabled and the low one is below --fail-on,
    # so nothing is left.
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    finding_filter = main.rules.FindingFilter(
        disabled_rules=frozenset({"career_end_despite_active"}),
        fail_on="medium",
    )
    assert main.run_check(str(path), finding_filter=finding_filter) == main.EXIT_OK
    assert "No findings." in capsys.readouterr().out


def test_run_scan_disabled_rule_is_left_out_of_report(monkeypatch, capsys, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    output = tmp_path / "report.html"
    finding_filter = main.rules.FindingFilter(
        disabled_rules=frozenset({"career_end_despite_active"})
    )

    result = main.run_scan(output=str(output), finding_filter=finding_filter)

    assert result == main.EXIT_FINDINGS  # the low finding is still there
    assert "Total findings: 1 (Very high: 0, High: 0, Medium: 0, Low: 1)" in (
        capsys.readouterr().out
    )
    # The disabled id itself is still named in the report's filter note
    # and its "Suppress whole rules" row, just not in a finding row.
    report_html = output.read_text(encoding="utf-8")
    assert _has_finding_row(report_html, "update_outdated")
    assert not _has_finding_row(report_html, "career_end_despite_active")


_NATION_AND_DISCIPLINE_WIKITEXT = (
    "{{Infobox Leichtathlet|status=a|geburtsort=Berlin"
    "|nation={{XYZ}}|disziplin=Blitzlauf}}"
)


def _record_template_lookups(monkeypatch) -> list[list[str]]:
    lookups: list[list[str]] = []

    def _templates_exist(session, titles):
        lookups.append(list(titles))
        return dict.fromkeys(titles, False)

    monkeypatch.setattr(main.fetch, "templates_exist", _templates_exist)
    return lookups


@pytest.mark.parametrize(
    ("disabled", "expected_lookups"),
    [
        (set(), [["Vorlage:XYZ"], ["Blitzlauf"]]),
        # The wrong-case rule still needs the nation lookup.
        ({"nation_code_unknown"}, [["Vorlage:XYZ"], ["Blitzlauf"]]),
        ({"nation_code_wrong_case"}, [["Vorlage:XYZ"], ["Blitzlauf"]]),
        ({"nation_code_unknown", "nation_code_wrong_case"}, [["Blitzlauf"]]),
        ({"discipline_link_unknown"}, [["Vorlage:XYZ"]]),
        (
            {
                "nation_code_unknown",
                "nation_code_wrong_case",
                "discipline_link_unknown",
            },
            [],
        ),
    ],
)
def test_run_check_skips_lookups_for_disabled_rules(
    monkeypatch, tmp_path, disabled, expected_lookups
):
    lookups = _record_template_lookups(monkeypatch)
    path = tmp_path / "draft.wikitext"
    path.write_text(_NATION_AND_DISCIPLINE_WIKITEXT, encoding="utf-8")
    finding_filter = main.rules.FindingFilter(disabled_rules=frozenset(disabled))

    main.run_check(str(path), finding_filter=finding_filter)

    assert lookups == expected_lookups


def test_run_scan_skips_lookups_for_disabled_rules(monkeypatch, capsys, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {
            "Athlete": {"wikitext": _NATION_AND_DISCIPLINE_WIKITEXT, "categories": []}
        },
    )
    lookups = _record_template_lookups(monkeypatch)
    finding_filter = main.rules.FindingFilter(
        disabled_rules=frozenset({"nation_code_unknown", "nation_code_wrong_case"})
    )

    main.run_scan(output=str(tmp_path / "report.html"), finding_filter=finding_filter)

    assert lookups == [["Blitzlauf"]]
    out = capsys.readouterr().out
    assert "distinct nation codes" not in out
    assert "distinct bare discipline links" in out


_LINKED_EVENT_RULE = "medal_event_link_without_logo"
# The status also gives a finding that needs no lookup.
_LINKED_EVENT_WIKITEXT = (
    "{{Infobox Leichtathlet|status=aktiv|medaillen="
    "{{Medaillen Sommersport|Wo=[[Leichtathletik-Afrikameisterschaften|"
    "Afrikameisterschaften]]|Gold|Kairo 1987|100 m}}}}"
)


def _record_source_requests(monkeypatch, answer) -> list[str]:
    """Makes fetch.fetch_page_source answer with `answer` (raised if it is
    an exception) and records the titles asked for."""
    requested: list[str] = []

    def _fetch_page_source(session, title):
        requested.append(title)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(main.fetch, "fetch_page_source", _fetch_page_source)
    return requested


def _rule_ids_in_mode(
    monkeypatch, tmp_path, mode, wikitext=_LINKED_EVENT_WIKITEXT, disabled=()
) -> list[str]:
    """The sorted rule IDs found in a draft (--check), or in two articles
    with the same wikitext (--scan)."""
    json_path, json_output = _json_file(tmp_path)
    finding_filter = main.rules.FindingFilter(disabled_rules=frozenset(disabled))
    if mode == "check":
        draft = tmp_path / "draft.wikitext"
        draft.write_text(wikitext, encoding="utf-8")
        result = main.run_check(
            str(draft), finding_filter=finding_filter, json_output=json_output
        )
    else:
        _stub_scan_with_high_and_low_findings(monkeypatch)
        monkeypatch.setattr(
            main.fetch,
            "fetch_all_with_cache",
            lambda session, titles, use_cache=True, overwrite_cache=False: {
                title: {"wikitext": wikitext, "categories": []}
                for title in ("Athlete A", "Athlete B")
            },
        )
        result = main.run_scan(
            output=str(tmp_path / "report.html"),
            finding_filter=finding_filter,
            json_output=json_output,
        )
    assert result == main.EXIT_FINDINGS
    document = json.loads(json_path.read_text(encoding="utf-8"))
    return sorted(finding["rule_id"] for finding in document["findings"])


@pytest.mark.parametrize(("mode", "articles"), [("check", 1), ("scan", 2)])
def test_linked_medal_event_found_with_one_request(
    monkeypatch, tmp_path, capsys, medal_template_source, mode, articles
):
    requested = _record_source_requests(monkeypatch, medal_template_source)

    rule_ids = _rule_ids_in_mode(monkeypatch, tmp_path, mode)

    assert (
        rule_ids
        == [_LINKED_EVENT_RULE] * articles + ["status_code_spelled_out"] * articles
    )
    assert requested == ["Vorlage:Medaillen Sommersport"]
    assert "Warning" not in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["check", "scan"])
@pytest.mark.parametrize("reason", ["disabled", "suppressed", "no linked name"])
def test_medal_template_not_requested_if_not_needed(
    monkeypatch, tmp_path, medal_template_source, mode, reason
):
    requested = _record_source_requests(monkeypatch, medal_template_source)
    wikitext = _LINKED_EVENT_WIKITEXT
    if reason == "suppressed":
        _write_suppressions({"rule_id": _LINKED_EVENT_RULE})
    elif reason == "no linked name":
        wikitext = (
            "{{Infobox Leichtathlet|status=aktiv|medaillen={{Medaillen "
            "Sommersport|Wo=Leichtathletik-EM|Gold|[[Rom]] 1987|100 m}}}}"
        )
    disabled = {_LINKED_EVENT_RULE} if reason == "disabled" else ()

    rule_ids = _rule_ids_in_mode(monkeypatch, tmp_path, mode, wikitext, disabled)

    assert set(rule_ids) == {"status_code_spelled_out"}
    assert requested == []


@pytest.mark.parametrize("mode", ["check", "scan"])
@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        (main.requests.ConnectionError("timed out"), "could not be read (timed out)"),
        (RuntimeError("maxlag"), "could not be read (maxlag)"),
        (None, "holds no list of competition names"),
        ("#WEITERLEITUNG [[Vorlage:X]]", "holds no list of competition names"),
    ],
)
def test_unreadable_medal_template_only_skips_its_rule(
    monkeypatch, tmp_path, capsys, mode, answer, problem
):
    _record_source_requests(monkeypatch, answer)

    rule_ids = _rule_ids_in_mode(monkeypatch, tmp_path, mode)

    assert set(rule_ids) == {"status_code_spelled_out"}
    warning = f"Warning: Vorlage:Medaillen Sommersport {problem} -- skipping the rule"
    err = capsys.readouterr().err
    assert err.count(warning) == 1
    assert _LINKED_EVENT_RULE in err


_IMAGE_PAGES = {
    "Heike Muster": "{{Infobox Leichtathlet|bild=[[Datei:Fehlt.jpg|240px]]}}",
    "Rick Mitchell": "{{Infobox Leichtathlet|bild=Rick Mitchell.jpg}}",
    "Ohne Bild": "{{Infobox Leichtathlet|bild=}}",
}


def _stub_image_scan(monkeypatch) -> list[list[str]]:
    """Stubs a scan of _IMAGE_PAGES where only 'Datei:Fehlt.jpg' doesn't
    exist. Returns the list of file lookups made, each as sorted titles."""
    _stub_scan_with_high_and_low_findings(monkeypatch)
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {
            title: {"wikitext": wikitext, "categories": []}
            for title, wikitext in _IMAGE_PAGES.items()
        },
    )
    lookups: list[list[str]] = []

    def files_exist(session, titles):
        lookups.append(sorted(titles))
        return {title: title != "Datei:Fehlt.jpg" for title in titles}

    monkeypatch.setattr(main.fetch, "files_exist", files_exist)
    return lookups


def test_run_scan_reports_missing_image(monkeypatch, capsys, tmp_path):
    lookups = _stub_image_scan(monkeypatch)
    report_path = tmp_path / "report.html"

    assert main.run_scan(output=str(report_path)) == main.EXIT_FINDINGS

    assert lookups == [["Datei:Fehlt.jpg", "Datei:Rick Mitchell.jpg"]]
    out = capsys.readouterr().out
    assert "Checking 2 distinct image files (from cache where possible) ..." in out
    assert "1 of 3 articles have findings" in out
    report_html = report_path.read_text(encoding="utf-8")
    assert 'data-rule="image_missing" data-article="Heike Muster"' in report_html


@pytest.mark.parametrize(
    ("cache_args", "second_lookup"),
    [
        ({}, ["Datei:Fehlt.jpg"]),
        ({"use_cache": False}, ["Datei:Fehlt.jpg", "Datei:Rick Mitchell.jpg"]),
        ({"overwrite_cache": True}, ["Datei:Fehlt.jpg", "Datei:Rick Mitchell.jpg"]),
    ],
)
def test_run_scan_passes_cache_flags_to_image_lookup(
    monkeypatch, tmp_path, cache_args, second_lookup
):
    lookups = _stub_image_scan(monkeypatch)
    output = str(tmp_path / "report.html")

    main.run_scan(output=output)
    main.run_scan(output=output, **cache_args)

    assert lookups[1:] == [second_lookup]


@pytest.mark.parametrize("skipped_by", ["--disable-rule", "suppressions.json"])
def test_run_scan_skips_image_lookup_without_its_rule(
    monkeypatch, capsys, tmp_path, skipped_by
):
    lookups = _stub_image_scan(monkeypatch)
    disabled = frozenset({"image_missing"})
    if skipped_by == "suppressions.json":
        _write_suppressions({"rule_id": "image_missing"})
        disabled = frozenset()

    exit_code = main.run_scan(
        output=str(tmp_path / "report.html"),
        finding_filter=main.rules.FindingFilter(disabled_rules=disabled),
    )

    assert exit_code == main.EXIT_OK
    assert lookups == []
    assert "distinct image files" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("article", "disabled", "expected_lookups", "expected_exit_code"),
    [
        ("Heike Muster", set(), [["Datei:Fehlt.jpg"]], main.EXIT_FINDINGS),
        ("Rick Mitchell", set(), [["Datei:Rick Mitchell.jpg"]], main.EXIT_OK),
        ("Ohne Bild", set(), [], main.EXIT_OK),
        ("Heike Muster", {"image_missing"}, [], main.EXIT_OK),
    ],
)
def test_run_check_looks_up_image_without_cache(
    monkeypatch,
    capsys,
    tmp_path,
    image_cache_file,
    article,
    disabled,
    expected_lookups,
    expected_exit_code,
):
    lookups = _stub_image_scan(monkeypatch)
    # Claims that the missing image exists.
    cached = json.dumps({"Datei:Fehlt.jpg": time.time()})
    image_cache_file.write_text(cached, encoding="utf-8")
    draft = tmp_path / "draft.wikitext"
    draft.write_text(_IMAGE_PAGES[article], encoding="utf-8")
    finding_filter = main.rules.FindingFilter(disabled_rules=frozenset(disabled))

    exit_code = main.run_check(str(draft), finding_filter=finding_filter)

    assert exit_code == expected_exit_code
    assert lookups == expected_lookups
    findings_expected = expected_exit_code == main.EXIT_FINDINGS
    assert ("image_missing: " in capsys.readouterr().out) == findings_expected
    assert image_cache_file.read_text(encoding="utf-8") == cached


_EXISTING_TEMPLATES = {"Vorlage:GER", "Weitsprung"}


def _fake_api_query_template_existence(session, params, stop_when=None):
    """Stand-in for fetch._api_query answering an existence query like
    MediaWiki: the first letter after the namespace prefix is uppercased,
    listed in 'normalized', and pages are keyed by the normalized title.
    Only _EXISTING_TEMPLATES exist; a title with a footnote is invalid."""
    normalized = []
    pages: dict[str, dict[str, object]] = {}
    for title in params["titles"].split("|"):
        namespace, sep, name = title.rpartition(":")
        canonical = f"{namespace}{sep}{name[:1].upper()}{name[1:]}"
        if canonical != title:
            normalized.append({"from": title, "to": canonical})
        pages[canonical] = {"title": canonical}
        if "<" in canonical:
            pages[canonical]["invalid"] = True
        elif canonical not in _EXISTING_TEMPLATES:
            pages[canonical]["missing"] = True
    return {"normalized": normalized, "pages": pages}


@pytest.mark.parametrize(
    ("nation", "expected_id"),
    [
        ("{{ger}}", "nation_code_wrong_case"),
        ("ger", "nation_code_wrong_case"),
        ("{{zzz}}", "nation_code_unknown"),
        ("{{GER}}", None),
        # Lowercase plain text with no uppercase template isn't a code.
        ("ohne", "nation_nonstandard_format"),
        ("frei", "nation_nonstandard_format"),
    ],
)
def test_run_check_resolves_lowercase_nation_codes(
    monkeypatch, capsys, tmp_path, nation, expected_id
):
    # Regression test for issue #117: a lowercase code used to come back
    # under its normalized title, so its lookup missed and the check was
    # silently skipped. 'weitsprung' exists as 'Weitsprung'.
    monkeypatch.setattr(main.fetch, "_api_query", _fake_api_query_template_existence)
    path = tmp_path / "draft.wikitext"
    path.write_text(
        f"{{{{Infobox Leichtathlet|nation={nation}|disziplin=weitsprung}}}}",
        encoding="utf-8",
    )

    main.run_check(str(path), session=object())

    out = capsys.readouterr().out
    other_ids = {"nation_code_wrong_case", "nation_code_unknown"} - {expected_id}
    assert all(rule_id not in out for rule_id in other_ids)
    assert "discipline_link_unknown" not in out
    if expected_id is None:
        assert "No findings." in out
    else:
        assert expected_id in out


def test_run_check_looks_up_values_without_their_footnote(
    monkeypatch, capsys, tmp_path
):
    monkeypatch.setattr(main.fetch, "_api_query", _fake_api_query_template_existence)
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|nation=GER<ref>DLV</ref>"
        "|disziplin=Weitsprung<ref>DLV</ref>}}",
        encoding="utf-8",
    )

    main.run_check(str(path), session=object())

    out = capsys.readouterr().out
    assert "'GER' is a valid code, but the footnote" in out
    assert "the article 'Weitsprung' exists, but the footnote" in out


@pytest.mark.parametrize("nation", ["{{lc:GER}}", "{{ucfirst:ger}}", "{{#if:x|GER}}"])
def test_run_check_does_not_look_up_parser_functions(
    monkeypatch, capsys, tmp_path, nation
):
    # Regression test: '{{lc:GER}}' was looked up as 'Vorlage:lc:GER',
    # found missing and reported as nation_code_unknown although it
    # renders fine.
    lookups = _record_template_lookups(monkeypatch)
    path = tmp_path / "draft.wikitext"
    path.write_text(
        f"{{{{Infobox Leichtathlet|nation={nation}}}}}",
        encoding="utf-8",
    )

    main.run_check(str(path))

    assert lookups == []
    assert "nation_" not in capsys.readouterr().out


def test_run_check_invalid_titles_are_unchecked_not_flagged(
    monkeypatch, capsys, tmp_path
):
    # Titles the API marks 'invalid' are left out of the existence result;
    # that must mean "unchecked", not "missing".
    def fake_api_query(session, params, stop_when=None):
        titles = params["titles"].split("|")
        return {"pages": {t: {"title": t, "invalid": True} for t in titles}}

    monkeypatch.setattr(main.fetch, "_api_query", fake_api_query)
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|nation={{ger}}|disziplin=Weitsprung}}",
        encoding="utf-8",
    )

    main.run_check(str(path), session=object())

    out = capsys.readouterr().out
    assert "No findings." in out


# ---------------------------------------------------------------------
# Filter note (console + report)
# ---------------------------------------------------------------------


@pytest.mark.parametrize("fail_on", [None, "low"])
def test_describe_filter_none_when_nothing_hidden(fail_on):
    assert main._describe_filter(main.rules.FindingFilter(fail_on=fail_on)) is None


def test_describe_filter_mentions_fail_on_and_sorted_disabled_rules():
    note = main._describe_filter(
        main.rules.FindingFilter(
            disabled_rules=frozenset({"update_outdated", "nation_nonstandard_format"}),
            fail_on="high",
        )
    )
    assert note == (
        "Filter active: showing only findings at or above 'high' severity "
        "(--fail-on); hiding findings of rule(s) nation_nonstandard_format, "
        "update_outdated (--disable-rule)."
    )


def test_run_check_prints_filter_note(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    main.run_check(str(path), finding_filter=main.rules.FindingFilter(fail_on="high"))
    assert "Filter active: showing only findings at or above 'high'" in (
        capsys.readouterr().out
    )


def test_run_check_no_filter_note_by_default(tmp_path, capsys):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    main.run_check(str(path))
    assert "Filter active" not in capsys.readouterr().out


def test_run_scan_prints_filter_note_and_passes_it_to_report(
    monkeypatch, capsys, tmp_path
):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    output = tmp_path / "report.html"
    finding_filter = main.rules.FindingFilter(
        disabled_rules=frozenset({"update_outdated"})
    )

    main.run_scan(output=str(output), finding_filter=finding_filter)

    expected = "Filter active: hiding findings of rule(s) update_outdated"
    assert expected in capsys.readouterr().out
    assert expected in output.read_text(encoding="utf-8")


def test_run_scan_report_has_no_filter_note_by_default(monkeypatch, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    output = tmp_path / "report.html"
    main.run_scan(output=str(output))
    assert '<div class="filter-note">' not in output.read_text(encoding="utf-8")


# Integration: the real CLI in a subprocess, so the exit code that
# actually reaches the shell (via sys.exit(main())) is what's asserted.
# --check on a local file with no nation/disziplin makes no network calls.


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    # Runs in the test's throwaway working directory (see conftest.py),
    # so a real suppressions.json next to main.py can't change the
    # asserted exit codes.
    return subprocess.run(
        [sys.executable, MAIN_PY, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=os.getcwd(),
        timeout=60,
    )


@pytest.mark.parametrize(
    ("extra_args", "expected"),
    [
        ([], 1),
        (["--fail-on", "none"], 0),
        (["--fail-on", "low"], 1),
        (["--fail-on", "high"], 1),
        (["--fail-on", "very-high"], 0),
    ],
)
def test_cli_check_exit_code_with_fail_on(tmp_path, extra_args, expected):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    result = _run_cli("--check", str(path), *extra_args)
    assert result.returncode == expected, result.stderr


def test_cli_check_fail_on_hides_lower_findings_from_output(tmp_path):
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    result = _run_cli("--check", str(path), "--fail-on", "high")
    assert "career_end_despite_active" in result.stdout
    assert "update_outdated" not in result.stdout


def test_cli_check_clean_draft_exits_0_with_fail_on_low(tmp_path):
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=a|geburtsort=Berlin}}", encoding="utf-8"
    )
    result = _run_cli("--check", str(path), "--fail-on", "low")
    assert result.returncode == 0, result.stdout + result.stderr


def test_cli_check_error_exits_2_not_1(tmp_path):
    # A run that fails (here: no infobox in the draft) must be
    # distinguishable from one that merely found problems.
    path = tmp_path / "draft.wikitext"
    path.write_text("no infobox here", encoding="utf-8")
    result = _run_cli("--check", str(path), "--fail-on", "low")
    assert result.returncode == 2


def test_cli_rejects_unknown_fail_on_severity_with_exit_2(tmp_path):
    result = _run_cli("--check", "whatever", "--fail-on", "critical")
    assert result.returncode == 2
    assert "unknown severity 'critical'" in result.stderr


def test_cli_rejects_unknown_rule_id_with_exit_2():
    result = _run_cli("--check", "whatever", "--disable-rule", "update-outdate")
    assert result.returncode == 2
    assert "did you mean 'update_outdated'?" in result.stderr


def test_cli_rejects_removed_rule_id_with_exit_2_and_explanation():
    result = _run_cli("--check", "whatever", "--disable-rule", "missing_birthplace")
    assert result.returncode == 2
    assert "the rule 'missing_birthplace' was removed in v0.4" in result.stderr
    assert "delete it from --disable-rule" in result.stderr
    assert "unknown rule ID" not in result.stderr


def test_cli_check_disabling_the_only_firing_rule_exits_0(tmp_path):
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=a|update=2015-01-01}}", encoding="utf-8"
    )
    result = _run_cli("--check", str(path), "--disable-rule", "update_outdated")
    assert result.returncode == 0, result.stdout + result.stderr


# ---------------------------------------------------------------------
# Suppressions (suppressions.json in the working directory, which
# conftest.py points at the test's tmp_path)
# ---------------------------------------------------------------------


def _write_suppressions(*entries: dict) -> None:
    main.suppress.default_path().write_text(
        json.dumps({"version": 1, "suppressions": list(entries)}), encoding="utf-8"
    )


def _high_and_low_draft(tmp_path) -> str:
    path = tmp_path / "draft.wikitext"
    path.write_text(_HIGH_AND_LOW_WIKITEXT, encoding="utf-8")
    return str(path)


def test_include_suppressed_flag_defaults_to_false(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan"])
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))
    main.main()
    assert calls[0]["finding_filter"].include_suppressed is False


def test_include_suppressed_flag_is_passed_through(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(sys, "argv", ["main.py", "--scan", "--include-suppressed"])
    monkeypatch.setattr(main, "run_scan", _recording_stub(calls))
    main.main()
    assert calls[0]["finding_filter"].include_suppressed is True


# The surplus "}}" after the nation ends the infobox early.
_BROKEN_INFOBOX_PAGE = (
    "{{Infobox Leichtathlet\n| verein = SC Halle\n| verein =\n"
    "| nation = {{GDR}}}}\n| status = z\n}}\n" + "Artikeltext. " * 50 + "Seitenende"
)


@pytest.mark.parametrize("mode", ["check", "scan"])
def test_raw_infobox_reaches_rules(monkeypatch, tmp_path, mode):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    contexts: list[Any] = []

    def recording_rule(ctx):
        contexts.append(ctx)
        return []

    monkeypatch.setitem(
        main.rules.CHECK_RULE_IDS, recording_rule, frozenset({"recording_rule"})
    )
    if mode == "check":
        draft = tmp_path / "draft.wikitext"
        draft.write_text(_BROKEN_INFOBOX_PAGE, encoding="utf-8")
        main.run_check(str(draft))
    else:
        monkeypatch.setattr(
            main.fetch,
            "fetch_all_with_cache",
            lambda session, titles, use_cache=True, overwrite_cache=False: {
                "Heike Muster": {"wikitext": _BROKEN_INFOBOX_PAGE, "categories": []}
            },
        )
        main.run_scan(output=str(tmp_path / "report.html"))

    [ctx] = contexts
    assert ctx.infobox == main.parse.parse_infobox(_BROKEN_INFOBOX_PAGE)
    assert ctx.infobox.calls and ctx.infobox.broken_excerpt
    assert ("verein", "") in ctx.infobox.ordered_params
    # Never the whole page (see #120).
    assert "Seitenende" not in repr(ctx)


# The nation's flag template is only half closed, so the infobox never is.
_UNCLOSED_INFOBOX_PAGE = (
    "{{Infobox Leichtathlet\n| kurzname = Heike Muster\n| nation = {{GER}\n"
    "| disziplin = Weitsprung\n| status = v\n}}\n\n'''Heike Muster''' ist ..."
)
_BRACES_RULE = "infobox_braces_unbalanced"


def _unclosed_draft(tmp_path) -> str:
    path = tmp_path / "draft.wikitext"
    path.write_text(_UNCLOSED_INFOBOX_PAGE, encoding="utf-8")
    return str(path)


def _stub_scan_with_unclosed_infobox(monkeypatch) -> None:
    """A scan of one clean article, one with an unclosed infobox and one
    without any infobox."""
    _stub_scan_with_high_and_low_findings(monkeypatch)
    pages = {
        "Clean Athlete": "{{Infobox Leichtathlet|status=z}}",
        "Heike Muster": _UNCLOSED_INFOBOX_PAGE,
        "No Athlete": "Kein Infobox-Aufruf.",
    }
    monkeypatch.setattr(
        main.fetch,
        "fetch_all_with_cache",
        lambda session, titles, use_cache=True, overwrite_cache=False: {
            title: {"wikitext": wikitext, "categories": []}
            for title, wikitext in pages.items()
        },
    )


def test_run_check_reports_unclosed_infobox(monkeypatch, tmp_path, capsys):
    def fail_lookup(session, titles):
        raise AssertionError("nothing to look up without parameters")

    monkeypatch.setattr(main.fetch, "templates_exist", fail_lookup)
    path, json_output = _json_file(tmp_path)

    result = main.run_check(_unclosed_draft(tmp_path), json_output=json_output)

    assert result == main.EXIT_FINDINGS
    out = capsys.readouterr().out
    assert f"[VERY HIGH] {_BRACES_RULE}: The infobox is never closed" in out
    assert "No Infobox Leichtathlet embedding found" not in out
    document = json.loads(path.read_text(encoding="utf-8"))
    [finding] = document["findings"]
    assert finding["rule_id"] == _BRACES_RULE
    assert finding["params"] == []


def test_run_check_unclosed_infobox_respects_fail_on_none(tmp_path):
    finding_filter = main.rules.FindingFilter(fail_on=None)
    result = main.run_check(_unclosed_draft(tmp_path), finding_filter=finding_filter)
    assert result == main.EXIT_OK


@pytest.mark.parametrize("switched_off_by", ["flag", "suppression"])
def test_run_check_unclosed_infobox_is_an_error_without_its_rule(
    tmp_path, capsys, switched_off_by
):
    disabled = frozenset({_BRACES_RULE} if switched_off_by == "flag" else ())
    if switched_off_by == "suppression":
        _write_suppressions({"rule_id": _BRACES_RULE})

    result = main.run_check(
        _unclosed_draft(tmp_path),
        finding_filter=main.rules.FindingFilter(disabled_rules=disabled),
    )

    assert result == main.EXIT_ERROR
    out = capsys.readouterr().out
    assert "can't be checked: its '{{' and '}}' don't match up" in out
    assert "No findings." not in out


def test_run_check_unclosed_infobox_suppression_lapses_with_the_excerpt(tmp_path):
    draft = _unclosed_draft(tmp_path)
    ctx = main.rules.Context(
        params={}, infobox=main.parse.parse_infobox(_UNCLOSED_INFOBOX_PAGE)
    )
    [finding] = main.rules.run_checks(ctx)
    _write_suppressions(
        {
            "rule_id": _BRACES_RULE,
            "article": "draft.wikitext",
            "fingerprint": main.suppress.fingerprint(finding, {}),
        }
    )
    assert main.run_check(draft) == main.EXIT_OK

    Path(draft).write_text(
        _UNCLOSED_INFOBOX_PAGE.replace("{{GER}", "{{GDR}"), encoding="utf-8"
    )
    assert main.run_check(draft) == main.EXIT_FINDINGS


def test_run_scan_reports_unclosed_infobox(monkeypatch, tmp_path, capsys):
    _stub_scan_with_unclosed_infobox(monkeypatch)
    report_path = tmp_path / "report.html"
    json_path, json_output = _json_file(tmp_path)

    result = main.run_scan(output=str(report_path), json_output=json_output)

    assert result == main.EXIT_FINDINGS
    assert "1 of 2 articles have findings" in capsys.readouterr().out
    assert _has_finding_row(report_path.read_text(encoding="utf-8"), _BRACES_RULE)
    document = json.loads(json_path.read_text(encoding="utf-8"))
    assert {a["title"]: a["findings"] for a in document["articles"]} == {
        "Clean Athlete": 0,
        "Heike Muster": 1,
    }
    assert [f["rule_id"] for f in document["findings"]] == [_BRACES_RULE]


def test_run_scan_names_unclosed_infobox_left_out_without_its_rule(
    monkeypatch, tmp_path, capsys
):
    _stub_scan_with_unclosed_infobox(monkeypatch)
    json_path, json_output = _json_file(tmp_path)

    result = main.run_scan(
        output=str(tmp_path / "report.html"),
        finding_filter=main.rules.FindingFilter(
            disabled_rules=frozenset({_BRACES_RULE})
        ),
        json_output=json_output,
    )

    assert result == main.EXIT_OK
    captured = capsys.readouterr()
    assert "0 of 1 articles have findings" in captured.out
    assert "Warning: 1 article(s) left out" in captured.err
    assert "Heike Muster" in captured.err
    assert "No Athlete" not in captured.err
    document = json.loads(json_path.read_text(encoding="utf-8"))
    assert [a["title"] for a in document["articles"]] == ["Clean Athlete"]


def test_run_check_hides_suppressed_finding_and_prints_hint(tmp_path, capsys):
    _write_suppressions(
        {"rule_id": "career_end_despite_active", "article": "draft.wikitext"}
    )

    result = main.run_check(_high_and_low_draft(tmp_path))

    out = capsys.readouterr().out
    assert "] career_end_despite_active:" not in out
    assert "] update_outdated:" in out
    assert "Total findings: 1 (Very high: 0, High: 0, Medium: 0, Low: 1)" in out
    assert "1 suppressed finding(s) hidden" in out
    assert "--include-suppressed" in out
    assert result == main.EXIT_FINDINGS  # the low finding is still there


def test_run_check_suppressed_findings_never_cause_exit_1(tmp_path):
    _write_suppressions(
        {"rule_id": "career_end_despite_active", "article": "draft.wikitext"},
        {"rule_id": "update_outdated", "article": "draft.wikitext"},
    )
    assert main.run_check(_high_and_low_draft(tmp_path)) == main.EXIT_OK


def test_run_check_include_suppressed_lists_them_marked(tmp_path, capsys):
    _write_suppressions(
        {
            "rule_id": "career_end_despite_active",
            "article": "draft.wikitext",
            "reason": "known \x1b[2J case",
        },
        {"rule_id": "update_outdated", "article": "draft.wikitext"},
    )
    finding_filter = main.rules.FindingFilter(include_suppressed=True)

    result = main.run_check(
        _high_and_low_draft(tmp_path), finding_filter=finding_filter
    )

    out = capsys.readouterr().out
    assert result == main.EXIT_OK
    assert "No findings." in out
    assert "Suppressed findings (2, not counted above):" in out
    assert "(Suppressed: known \\x1b[2J case)" in out
    assert "(Suppressed: no reason given)" in out


def test_run_check_suppression_lapses_when_field_changes(tmp_path, capsys):
    draft = _high_and_low_draft(tmp_path)
    params = main.parse.parse_infobox_params(_HIGH_AND_LOW_WIKITEXT)
    assert params is not None
    finding = next(
        f
        for f in main.rules.run_all_checks(params)
        if f.rule_id == "career_end_despite_active"
    )
    _write_suppressions(
        {
            "rule_id": finding.rule_id,
            "article": "draft.wikitext",
            "fingerprint": main.suppress.fingerprint(finding, params),
        }
    )
    main.run_check(draft)
    assert "] career_end_despite_active:" not in capsys.readouterr().out

    Path(draft).write_text(
        _HIGH_AND_LOW_WIKITEXT.replace("2020-01-01", "2021-01-01"), encoding="utf-8"
    )
    main.run_check(draft)
    assert "] career_end_despite_active:" in capsys.readouterr().out


def test_run_check_whole_rule_suppression_is_not_run(monkeypatch, tmp_path, capsys):
    called = []

    def _spy_check(ctx):
        called.append(ctx)
        return []

    monkeypatch.setattr(
        main.rules, "CHECK_RULE_IDS", {_spy_check: frozenset({"update_outdated"})}
    )
    _write_suppressions({"rule_id": "update_outdated"})

    main.run_check(_high_and_low_draft(tmp_path))

    assert called == []
    assert (
        "not running rule(s) update_outdated (suppressed in suppressions.json)"
        in capsys.readouterr().out
    )


def test_run_check_include_suppressed_runs_whole_rule_suppressions(tmp_path, capsys):
    _write_suppressions({"rule_id": "update_outdated", "reason": "noise"})
    finding_filter = main.rules.FindingFilter(include_suppressed=True)

    main.run_check(_high_and_low_draft(tmp_path), finding_filter=finding_filter)

    out = capsys.readouterr().out
    assert "update_outdated: " in out
    assert "(Suppressed: noise)" in out
    assert "not running rule(s)" not in out


def test_run_check_whole_rule_suppression_skips_lookups(monkeypatch, tmp_path):
    lookups = _record_template_lookups(monkeypatch)
    path = tmp_path / "draft.wikitext"
    path.write_text(_NATION_AND_DISCIPLINE_WIKITEXT, encoding="utf-8")
    _write_suppressions(
        {"rule_id": "nation_code_unknown"}, {"rule_id": "nation_code_wrong_case"}
    )

    main.run_check(str(path))

    assert lookups == [["Blitzlauf"]]


def test_run_check_whole_rule_suppression_of_one_id_in_shared_check(tmp_path, capsys):
    # death_date_in_future shares check_dates_in_future with
    # birth_date_in_future, so that check still runs; the suppressed id
    # must still be dropped as if it had its own function, not show up
    # as a hidden suppressed finding.
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=v|geburtstag=1950-01-01"
        "|sterbedatum=2999-01-01|geburtsort=Berlin}}",
        encoding="utf-8",
    )
    _write_suppressions({"rule_id": "death_date_in_future"})

    main.run_check(str(path))

    out = capsys.readouterr().out
    assert "death_date_in_future:" not in out
    assert "suppressed finding(s) hidden" not in out


def test_run_check_broken_suppressions_file_exits_2(tmp_path, capsys):
    main.suppress.default_path().write_text("{broken", encoding="utf-8")

    result = main.run_check(_high_and_low_draft(tmp_path))

    assert result == main.EXIT_ERROR
    assert "suppressions file" in capsys.readouterr().out


def test_run_scan_broken_suppressions_file_exits_2(monkeypatch, capsys, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    main.suppress.default_path().write_text("{broken", encoding="utf-8")

    result = main.run_scan(output=str(tmp_path / "report.html"))

    assert result == main.EXIT_ERROR
    assert not (tmp_path / "report.html").exists()


def test_run_scan_moves_suppressed_findings_to_their_own_section(
    monkeypatch, capsys, tmp_path
):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    _write_suppressions(
        {
            "rule_id": "career_end_despite_active",
            "article": "Retired Athlete",
            "reason": "checked by hand",
        }
    )
    output = tmp_path / "report.html"

    result = main.run_scan(output=str(output))

    out = capsys.readouterr().out
    assert result == main.EXIT_FINDINGS
    assert "Total findings: 1 (Very high: 0, High: 0, Medium: 0, Low: 1)" in out
    assert "1 suppressed finding(s) hidden" in out
    report_html = output.read_text(encoding="utf-8")
    main_table, suppressed_section = report_html.split('class="suppressed-section"')
    assert _has_finding_row(main_table, "update_outdated")
    assert not _has_finding_row(main_table, "career_end_despite_active")
    assert _has_finding_row(suppressed_section, "career_end_despite_active")
    assert 'value="checked by hand"' in suppressed_section


def test_run_scan_include_suppressed_marks_them_in_main_table(
    monkeypatch, capsys, tmp_path
):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    _write_suppressions(
        {"rule_id": "career_end_despite_active", "article": "Retired Athlete"}
    )
    output = tmp_path / "report.html"
    finding_filter = main.rules.FindingFilter(include_suppressed=True)

    main.run_scan(output=str(output), finding_filter=finding_filter)

    out = capsys.readouterr().out
    assert "Total findings: 1 (Very high: 0, High: 0, Medium: 0, Low: 1)" in out
    assert "1 suppressed finding(s) are marked as such in the report" in out
    report_html = output.read_text(encoding="utf-8")
    assert 'class="suppressed-section"' not in report_html
    assert 'class="suppressed-row"' in report_html


def test_cli_check_suppressed_findings_exit_0(tmp_path):
    _write_suppressions({"rule_id": "update_outdated"})
    path = tmp_path / "draft.wikitext"
    path.write_text(
        "{{Infobox Leichtathlet|status=a|update=2015-01-01}}", encoding="utf-8"
    )
    result = _run_cli("--check", str(path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "not running rule(s) update_outdated" in result.stdout


def test_cli_check_suppression_of_removed_rule_exits_2_with_explanation(tmp_path):
    _write_suppressions({"rule_id": "missing_birthplace"})
    result = _run_cli("--check", _high_and_low_draft(tmp_path))
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "the rule 'missing_birthplace' was removed in v0.4" in output
    assert "delete this entry from suppressions.json" in output


# ---------------------------------------------------------------------
# --json: machine-readable output (issue #16)
# ---------------------------------------------------------------------


def _json_output_passed(monkeypatch, *args: str) -> Any:
    """Runs main() with `args` (run_scan/run_check stubbed out) and
    returns the json_output it handed to them."""
    calls: list[dict] = []
    stub = _recording_stub(calls)
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    monkeypatch.setattr(main, "run_scan", stub)
    monkeypatch.setattr(main, "run_check", lambda target, **kw: stub(**kw))
    main.main()
    return calls[0]["json_output"]


def test_no_json_flag_passes_no_json_output(monkeypatch):
    assert _json_output_passed(monkeypatch, "--scan") is None
    assert _json_output_passed(monkeypatch, "--check", "Usain Bolt") is None


def test_bare_json_with_scan_writes_next_to_report(monkeypatch):
    json_output = _json_output_passed(monkeypatch, "--scan", "--json")
    assert json_output.path == Path("report.json")
    assert json_output.stream is None


def test_bare_json_follows_custom_output_name(monkeypatch):
    json_output = _json_output_passed(
        monkeypatch, "--scan", "--output", "athletes.html", "--json"
    )
    assert json_output.path == Path("athletes.json")


@pytest.mark.parametrize("mode", [["--scan"], ["--check", "Usain Bolt"]])
def test_json_with_explicit_path(monkeypatch, mode):
    json_output = _json_output_passed(monkeypatch, *mode, "--json", "out.json")
    assert json_output.path == Path("out.json")
    assert json_output.stream is None


@pytest.mark.parametrize(
    "args",
    [
        ["--check", "Usain Bolt", "--json"],
        ["--check", "Usain Bolt", "--json", "-"],
        ["--scan", "--json", "-"],
    ],
)
def test_json_to_stdout(monkeypatch, args):
    json_output = _json_output_passed(monkeypatch, *args)
    assert json_output.path is None
    assert json_output.stream is not None


def test_json_to_stdout_moves_console_output_to_stderr(monkeypatch, capsys):
    def fake_check(target, **kw):
        print("Checking ...")
        kw["json_output"].write({"ok": True})
        return main.EXIT_OK

    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "X", "--json", "-"])
    monkeypatch.setattr(main, "run_check", fake_check)

    main.main()

    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"ok": True}
    assert "Checking ..." in captured.err


def test_json_file_keeps_console_output_on_stdout(monkeypatch, capsys):
    def fake_check(target, **kw):
        print("Checking ...")
        return main.EXIT_OK

    monkeypatch.setattr(sys, "argv", ["main.py", "--check", "X", "--json", "o.json"])
    monkeypatch.setattr(main, "run_check", fake_check)

    main.main()

    assert "Checking ..." in capsys.readouterr().out


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--scan", "--output", "r.json", "--json"], "also the HTML report's path"),
        (["--scan", "--json", "report.html"], "also the HTML report's path"),
        (["--check", "X", "--json", " "], "must not be empty"),
        (["--scan", "--json", "missing_dir/out.json"], "does not exist"),
        (["--check", "X", "--json", "."], "is a directory"),
    ],
)
def test_json_rejects_bad_paths_before_running(monkeypatch, capsys, args, message):
    calls: list[dict] = []
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    stub = _recording_stub(calls)
    monkeypatch.setattr(main, "run_scan", stub)
    monkeypatch.setattr(main, "run_check", lambda target, **kw: stub(**kw))

    with pytest.raises(SystemExit) as exc_info:
        main.main()

    assert exc_info.value.code == main.EXIT_ERROR
    err = capsys.readouterr().err
    assert "--json:" in err
    assert message in err
    assert calls == []


def _json_file(tmp_path) -> tuple[Path, Any]:
    path = tmp_path / "out.json"
    return path, main.json_report.JsonOutput(path=path)


def test_run_check_writes_json_file(tmp_path):
    path, json_output = _json_file(tmp_path)
    draft = _high_and_low_draft(tmp_path)

    result = main.run_check(draft, json_output=json_output)

    assert result == main.EXIT_FINDINGS  # exit code unaffected by --json
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["generator"]["version"] == main.__version__
    assert document["run"]["mode"] == "check"
    assert document["run"]["target"] == draft
    assert document["run"]["source"] == "local_file"
    assert [f["rule_id"] for f in document["findings"]] == [
        "career_end_despite_active",
        "update_outdated",
    ]
    assert document["findings"][0]["article"] == "draft.wikitext"
    assert document["findings"][0]["article_url"] is None
    assert document["summary"]["articles_checked"] == 1


def test_run_check_json_links_wikipedia_article(monkeypatch, tmp_path):
    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(
        main.fetch,
        "fetch_pages_content_and_categories",
        lambda session, titles: {
            "Retired Athlete": {"wikitext": _HIGH_AND_LOW_WIKITEXT, "categories": []}
        },
    )
    path, json_output = _json_file(tmp_path)

    main.run_check("Retired Athlete", json_output=json_output)

    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["run"]["source"] == "wikipedia"
    assert document["findings"][0]["article_url"] == (
        "https://de.wikipedia.org/wiki/Retired_Athlete"
    )


def test_run_check_json_respects_fail_on_and_lists_suppressed(tmp_path):
    _write_suppressions(
        {
            "rule_id": "career_end_despite_active",
            "article": "draft.wikitext",
            "reason": "checked by hand",
        }
    )
    path, json_output = _json_file(tmp_path)
    finding_filter = main.rules.FindingFilter(fail_on=main.rules.HIGH)

    result = main.run_check(
        _high_and_low_draft(tmp_path),
        finding_filter=finding_filter,
        json_output=json_output,
    )

    assert result == main.EXIT_OK
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["run"]["fail_on"] == "high"
    assert document["findings"] == []  # the low finding is filtered out
    [suppressed] = document["suppressed_findings"]
    assert suppressed["rule_id"] == "career_end_despite_active"
    assert suppressed["suppression"] == {
        "reason": "checked by hand",
        "scope": "article",
    }


def test_run_check_json_write_failure_returns_2(tmp_path, capsys):
    json_output = main.json_report.JsonOutput(path=tmp_path / "missing" / "out.json")

    result = main.run_check(_high_and_low_draft(tmp_path), json_output=json_output)

    assert result == main.EXIT_ERROR
    assert "Could not write JSON to" in capsys.readouterr().out


def test_run_scan_writes_json_file(monkeypatch, capsys, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    _write_suppressions(
        {"rule_id": "update_outdated", "article": "Retired Athlete", "reason": "r"}
    )
    path, json_output = _json_file(tmp_path)

    result = main.run_scan(
        limit=5, output=str(tmp_path / "report.html"), json_output=json_output
    )

    assert result == main.EXIT_FINDINGS
    assert f"Writing JSON to '{path.resolve()}' ..." in capsys.readouterr().out
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["run"]["mode"] == "scan"
    assert document["run"]["limit"] == 5
    assert document["articles"] == [
        {
            "title": "Retired Athlete",
            "url": "https://de.wikipedia.org/wiki/Retired_Athlete",
            "findings": 1,
        }
    ]
    assert document["summary"]["findings"] == 1
    assert document["summary"]["suppressed_findings"] == 1
    assert document["suppressed_findings"][0]["suppression"]["reason"] == "r"


def test_run_scan_json_write_failure_returns_2_but_keeps_report(
    monkeypatch, capsys, tmp_path
):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    json_output = main.json_report.JsonOutput(path=tmp_path / "missing" / "out.json")

    result = main.run_scan(
        output=str(tmp_path / "report.html"), json_output=json_output
    )

    assert result == main.EXIT_ERROR
    assert (tmp_path / "report.html").exists()
    assert "Could not write JSON to" in capsys.readouterr().out


def test_run_scan_without_json_writes_no_json_file(monkeypatch, tmp_path):
    _stub_scan_with_high_and_low_findings(monkeypatch)
    main.run_scan(output=str(tmp_path / "report.html"))
    assert list(tmp_path.glob("*.json")) == []


@pytest.mark.parametrize("json_args", [["--json", "-"], ["--json"]])
def test_cli_check_json_to_stdout_is_one_json_document(tmp_path, json_args):
    result = _run_cli("--check", _high_and_low_draft(tmp_path), *json_args)

    assert result.returncode == main.EXIT_FINDINGS, result.stderr
    document = json.loads(result.stdout)
    assert document["format_version"] == main.json_report.FORMAT_VERSION
    assert {
        "generator",
        "generated_at",
        "template",
        "run",
        "summary",
        "articles",
        "findings",
        "suppressed_findings",
    } <= document.keys()
    assert document["summary"]["findings"] == 2
    assert "Checking '" in result.stderr
    assert "Exiting with code 1" in result.stderr


def test_cli_check_json_file(tmp_path):
    path = tmp_path / "out.json"
    result = _run_cli("--check", _high_and_low_draft(tmp_path), "--json", str(path))
    assert result.returncode == main.EXIT_FINDINGS, result.stderr
    assert "Checking '" in result.stdout
    assert json.loads(path.read_text(encoding="utf-8"))["summary"]["findings"] == 2


# ---------------------------------------------------------------------
# Titles MediaWiki normalizes (issue #110): everything downstream of the
# fetch uses the page's real title, not the spelling typed for --check.
# ---------------------------------------------------------------------


def _use_api_normalizing_to_retired_athlete(monkeypatch) -> None:
    """Fakes fetch._api_query like MediaWiki answering a request for
    any spelling of "Retired Athlete": the page comes back under its
    real title, with a 'normalized' entry if the spelling differed."""

    def fake_api_query(session, params, stop_when=None):
        requested = params["titles"]
        normalized = []
        if requested != "Retired Athlete":
            normalized.append({"from": requested, "to": "Retired Athlete"})
        page = {
            "title": "Retired Athlete",
            "revisions": [{"slots": {"main": {"content": _HIGH_AND_LOW_WIKITEXT}}}],
            "categories": [],
        }
        return {"normalized": normalized, "pages": {"Retired Athlete": page}}

    monkeypatch.setattr(main.fetch, "get_session", lambda: object())
    monkeypatch.setattr(main.fetch, "_api_query", fake_api_query)


def test_run_check_prints_real_title_for_normalized_input(monkeypatch, capsys):
    _use_api_normalizing_to_retired_athlete(monkeypatch)

    main.run_check("retired_Athlete")

    out = capsys.readouterr().out
    assert "=== Retired Athlete ===" in out
    assert "=== retired" not in out


def test_run_check_applies_suppression_for_real_title(monkeypatch, capsys):
    _use_api_normalizing_to_retired_athlete(monkeypatch)
    _write_suppressions(
        {"rule_id": "career_end_despite_active", "article": "Retired Athlete"}
    )

    main.run_check("retired Athlete")

    out = capsys.readouterr().out
    assert "] career_end_despite_active:" not in out
    assert "1 suppressed finding(s) hidden" in out


def test_run_check_json_uses_real_title(monkeypatch, tmp_path):
    _use_api_normalizing_to_retired_athlete(monkeypatch)
    path, json_output = _json_file(tmp_path)

    main.run_check("retired Athlete", json_output=json_output)

    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["run"]["target"] == "retired Athlete"
    assert {f["article"] for f in document["findings"]} == {"Retired Athlete"}
    assert document["findings"][0]["article_url"] == (
        "https://de.wikipedia.org/wiki/Retired_Athlete"
    )
