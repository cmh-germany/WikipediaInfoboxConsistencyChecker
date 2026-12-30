"""Offline --check HTML reports, using only fictional local drafts and responses."""

import json
import sys
from html.parser import HTMLParser
from pathlib import Path

import pytest

import main

DRAFT = "{{Infobox Leichtathlet|status=a|karriereende=2020-01-01|update=2015-01-01}}"
CLEAN = "{{Infobox Leichtathlet|status=a|geburtsort=Beispielstadt}}"
TITLE = "Beispielathlet"
HIGH_RULE = "career_end_despite_active"
LOW_RULE = "update_outdated"


class ReportParser(HTMLParser):
    """Read actual generated finding rows and links, not template placeholders."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, str | None]] = []
        self.links: list[str | None] = []

    def handle_starttag(self, tag, attrs) -> None:
        values = dict(attrs)
        if tag == "tr" and "data-article" in values:
            self.rows.append(values)
        if tag == "a":
            self.links.append(values.get("href"))


def read_report(path: Path) -> ReportParser:
    parser = ReportParser()
    parser.feed(path.read_text(encoding="utf-8"))
    return parser


def run_cli(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["main.py", *args])
    return main.main()


@pytest.fixture
def draft(tmp_path):
    path = tmp_path / "fictional draft.wikitext"
    path.write_text(DRAFT, encoding="utf-8")
    return path


@pytest.fixture
def browser_calls(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(main.webbrowser, "open", calls.append)
    return calls


@pytest.mark.parametrize("args", [[], ["--json"], ["--json", "-"]])
def test_plain_check_creates_no_report(draft, monkeypatch, capsys, browser_calls, args):
    assert run_cli(monkeypatch, "--check", str(draft), *args) == main.EXIT_FINDINGS
    assert not Path("report.html").exists()
    assert not Path("report.json").exists()
    assert browser_calls == []
    captured = capsys.readouterr()
    if args:
        assert json.loads(captured.out)["run"]["mode"] == "check"
        assert HIGH_RULE in captured.err
    else:
        assert HIGH_RULE in captured.out


@pytest.mark.parametrize(
    ("extra", "output", "opens"),
    [
        (["--output", "check results.html"], "check results.html", False),
        (["--open"], "report.html", True),
        (["--output", "check results.html", "--open"], "check results.html", True),
    ],
)
def test_check_draft_report_and_open(
    draft, monkeypatch, browser_calls, capsys, extra, output, opens
):
    assert run_cli(monkeypatch, "--check", str(draft), *extra) == main.EXIT_FINDINGS
    path = Path(output)
    html = path.read_text(encoding="utf-8")
    report = read_report(path)
    assert {row["data-rule"] for row in report.rows} == {HIGH_RULE, LOW_RULE}
    assert {row["data-article"] for row in report.rows} == {draft.name}
    assert all(row["data-fingerprint"] for row in report.rows)
    assert "fictional draft.wikitext (draft)" in html
    assert not any(link and "/wiki/fictional" in link for link in report.links)
    assert browser_calls == ([path.resolve().as_uri()] if opens else [])
    assert "Writing report to" in capsys.readouterr().out
    assert draft.read_text(encoding="utf-8") == DRAFT


def test_check_uses_canonical_page_title_and_normal_article_link(
    monkeypatch, fake_wikipedia
):
    def response(session, titles):
        assert titles == ["beispielathlet"]
        return {"beispielathlet": {"title": TITLE, "wikitext": DRAFT, "categories": []}}

    monkeypatch.setattr(main.fetch, "fetch_pages_content_and_categories", response)
    assert (
        run_cli(monkeypatch, "--check", "beispielathlet", "--output", "article.html")
        == main.EXIT_FINDINGS
    )
    report = read_report(Path("article.html"))
    assert {row["data-article"] for row in report.rows} == {TITLE}
    assert "https://de.wikipedia.org/wiki/Beispielathlet" in report.links


def test_check_clean_draft_report_includes_checked_draft(draft, monkeypatch):
    draft.write_text(CLEAN, encoding="utf-8")
    assert run_cli(monkeypatch, "--check", str(draft), "--output", "out.html") == 0
    path = Path("out.html")
    assert read_report(path).rows == []
    assert "fictional draft.wikitext (draft)" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("options", "json_file"),
    [
        (["--output", "pair.html", "--json"], "pair.json"),
        (["--open", "--json"], "report.json"),
        (["--output", "pair.html", "--json", "custom.json"], "custom.json"),
        (["--output", "pair.html", "--json", "-"], None),
    ],
)
def test_check_html_json_pair(
    draft, monkeypatch, capsys, browser_calls, options, json_file
):
    assert run_cli(monkeypatch, "--check", str(draft), *options) == main.EXIT_FINDINGS
    output = Path("pair.html" if "--output" in options else "report.html")
    report = read_report(output)
    captured = capsys.readouterr()
    document = json.loads(
        Path(json_file).read_text(encoding="utf-8") if json_file else captured.out
    )
    assert document["run"]["mode"] == "check"
    assert document["run"]["source"] == "local_file"
    assert document["articles"] == [{"title": draft.name, "url": None, "findings": 2}]
    assert {row["data-fingerprint"] for row in report.rows} == {
        item["fingerprint"] for item in document["findings"]
    }
    if json_file is None:
        assert "Writing report to" in captured.err
        assert not Path("pair.json").exists()


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--output", ""], "must not be empty"),
        (["--output", "."], "is a directory"),
        (["--output", "missing/results.html"], "does not exist"),
        (["--output", "same.json", "--json"], "also the HTML report's path"),
        (["--open", "--json", "report.html"], "also the HTML report's path"),
        (["--output", "fictional draft.wikitext"], "draft"),
        (["--output", "suppressions.json"], "suppressions.json"),
        (["--output", "out.html", "--json", "fictional draft.wikitext"], "draft"),
        (["--output", "out.html", "--json", "suppressions.json"], "suppressions.json"),
    ],
)
def test_check_rejects_output_collision_before_checking(
    draft, monkeypatch, capsys, options, message
):
    calls: list[str] = []
    monkeypatch.setattr(main, "run_check", lambda target, **kw: calls.append(target))
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "--check", str(draft), *options)
    assert exc.value.code == main.EXIT_ERROR
    assert message in capsys.readouterr().err
    assert not calls
    assert draft.read_text(encoding="utf-8") == DRAFT
    assert not Path("suppressions.json").exists()


def test_suppression_fingerprint_from_check_report_matches_later_check_and_scan(
    monkeypatch, fake_wikipedia
):
    fake_wikipedia.articles = {TITLE: DRAFT}
    assert run_cli(monkeypatch, "--check", TITLE, "--output", "one.html") == 1
    rows = {row["data-rule"]: row for row in read_report(Path("one.html")).rows}
    row = rows[HIGH_RULE]
    # Same payload the report's save action constructs using these attributes.
    entry = {
        "rule_id": row["data-rule"],
        "article": row["data-article"],
        "fingerprint": row["data-fingerprint"],
        "message": row["data-message"],
        "reason": "Fictional example",
    }
    Path("suppressions.json").write_text(
        json.dumps({"version": 1, "suppressions": [entry]}), encoding="utf-8"
    )
    for mode in (["--check", TITLE], ["--scan", "--no-cache"]):
        assert (
            run_cli(monkeypatch, *mode, "--output", "again.html", "--fail-on", "high")
            == 0
        )
        report = read_report(Path("again.html"))
        assert len(report.rows) == 1
        assert report.rows[0]["data-suppression"] == "0"
        assert report.rows[0]["data-fingerprint"] == row["data-fingerprint"]


def test_check_report_write_failure_keeps_error_exit(draft, monkeypatch, browser_calls):
    def fail(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(main.report, "generate_html_report", fail)
    assert run_cli(monkeypatch, "--check", str(draft), "--open") == main.EXIT_ERROR
    assert browser_calls == []


@pytest.mark.parametrize("include", [False, True])
def test_draft_report_reuses_suppressions_and_filter(draft, monkeypatch, include):
    assert (
        run_cli(monkeypatch, "--check", str(draft), "--output", "first.html")
        == main.EXIT_FINDINGS
    )
    row = next(
        row
        for row in read_report(Path("first.html")).rows
        if row["data-rule"] == HIGH_RULE
    )
    Path("suppressions.json").write_text(
        json.dumps(
            {
                "version": 1,
                "suppressions": [
                    {
                        "rule_id": HIGH_RULE,
                        "article": draft.name,
                        "fingerprint": row["data-fingerprint"],
                        "reason": "Fictional example",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    extra = ["--include-suppressed"] if include else []
    assert (
        run_cli(
            monkeypatch,
            "--check",
            str(draft),
            "--output",
            "second.html",
            "--fail-on",
            "high",
            *extra,
        )
        == main.EXIT_OK
    )
    result = read_report(Path("second.html"))
    assert len(result.rows) == 1
    suppressed = result.rows[0]
    assert suppressed["data-rule"] == HIGH_RULE
    assert suppressed["data-article"] == draft.name
    assert suppressed["data-suppression"] == "0"
    assert suppressed["data-fingerprint"] == row["data-fingerprint"]
    assert not any(link and "/wiki/fictional" in link for link in result.links)
    html = Path("second.html").read_text(encoding="utf-8")
    assert "Filter active:" in html
    assert "Fictional example" in html
    assert 'class="suppressed-row"' in html
    assert ('class="suppressed-section"' in html) == (not include)


def test_missing_infobox_writes_no_report_and_does_not_open(
    draft, monkeypatch, browser_calls
):
    draft.write_text("Fictional draft without an infobox.", encoding="utf-8")
    assert run_cli(monkeypatch, "--check", str(draft), "--open", "--json") == 2
    assert browser_calls == []
    assert not Path("report.html").exists()
    assert not Path("report.json").exists()


def test_open_default_cannot_replace_a_draft_named_report_html(
    draft, monkeypatch, browser_calls, capsys
):
    path = draft.rename("report.html")
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "--check", str(path), "--open")
    assert exc.value.code == main.EXIT_ERROR
    assert "draft file being checked" in capsys.readouterr().err
    assert path.read_text(encoding="utf-8") == DRAFT
    assert browser_calls == []


def test_plain_check_does_not_replace_an_existing_report(draft, monkeypatch):
    path = Path("report.html")
    path.write_text("Existing report", encoding="utf-8")
    assert run_cli(monkeypatch, "--check", str(draft)) == 1
    assert path.read_text(encoding="utf-8") == "Existing report"


def test_check_rejects_existing_hardlink_to_draft(draft, monkeypatch, capsys):
    # Both paths are ordinary files, but writing the report through the
    # alias would also overwrite the draft's contents.
    alias = Path("alias.html")
    try:
        alias.hardlink_to(draft)
    except OSError:
        pytest.skip("this filesystem does not support hard links")
    with pytest.raises(SystemExit) as exc:
        run_cli(monkeypatch, "--check", str(draft), "--output", str(alias))
    assert exc.value.code == main.EXIT_ERROR
    assert "draft file being checked" in capsys.readouterr().err
    assert draft.read_text(encoding="utf-8") == DRAFT
