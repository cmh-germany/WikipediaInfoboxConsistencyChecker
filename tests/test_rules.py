"""Tests for rules.py.

Organized by infobox *argument* (status, geburtstag, nation, ...)
rather than by individual rule function: every argument that feeds
into a rule gets at least one realistic-data test (using the real
fixtures from tests/fixtures/, via conftest.py) and, where the
argument can be wrong, at least one deliberately-incorrect-data test
that should trigger a finding. Not every one of the ~20 rule
functions gets its own dedicated test -- several are covered
incidentally because they share an argument with another test.

A fixed `today` is passed to run_all_checks throughout so date-based
findings (birth/death/update in the future, outdated update, ...)
don't depend on the wall-clock date the tests happen to run on."""

import ast
from datetime import date
from pathlib import Path

import pytest

import parse
import rules
from rules import Finding, FindingFilter, count_by_severity, run_all_checks

TODAY = date(2026, 8, 1)


def finding_ids(findings):
    return {f.rule_id for f in findings}


def finding_by_id(findings, rule_id):
    return next(f for f in findings if f.rule_id == rule_id)


def check(params, **kwargs):
    kwargs.setdefault("today", TODAY)
    return run_all_checks(params, **kwargs)


# ---------------------------------------------------------------------
# Integration sanity check: real, clean articles produce no findings
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "fixture_name",
    [
        "bolt_params",
        "owens_params",
        "mihambo_params",
        "drechsler_params",
    ],
)
def test_real_clean_articles_produce_no_findings(fixture_name, request):
    params = request.getfixturevalue(fixture_name)
    findings = check(params)
    assert findings == []


# ---------------------------------------------------------------------
# status / sterbedatum
# ---------------------------------------------------------------------


def test_death_date_with_non_deceased_status_is_flagged():
    params = {"status": "a", "sterbedatum": "2020-01-01"}
    findings = check(params)
    assert "death_date_with_non_deceased_status" in finding_ids(findings)
    finding = finding_by_id(findings, "death_date_with_non_deceased_status")
    # Low, not high: Vorlage:Status Sportler renders "verstorben" from
    # sterbedatum anyway, so the stale status has no visible impact.
    assert finding.severity == "low"
    # The rendering-consequence aside lives in `note`, not appended to
    # `message` (issue #2), so message stays the short core fact.
    assert "Vorlage:Status Sportler" not in finding.message
    assert "Vorlage:Status Sportler" in finding.note


def test_status_deceased_without_death_date_is_flagged():
    params = {"status": "v"}
    findings = check(params)
    assert "status_deceased_without_death_date" in finding_ids(findings)
    # High, not very high: a confirmed death with a genuinely unknown
    # date is possible, so this isn't a logical contradiction.
    assert findings[0].severity == "high"
    assert findings[0].note is None


def test_status_deceased_with_death_date_real_owens_no_finding(owens_params):
    findings = check(owens_params)
    assert "status_deceased_without_death_date" not in finding_ids(findings)
    assert "death_date_with_non_deceased_status" not in finding_ids(findings)


def test_status_spelled_out_word_is_flagged():
    params = {"status": "aktiv"}
    findings = check(params)
    assert "status_code_spelled_out" in finding_ids(findings)
    assert findings[0].severity == "low"
    assert "coincidence" not in findings[0].message
    assert "coincidence" in findings[0].note


def test_invalid_status_code_is_flagged():
    params = {"status": "X"}
    findings = check(params)
    assert "invalid_status_code" in finding_ids(findings)
    assert findings[0].severity == "very high"
    assert "as-is" not in findings[0].message
    assert findings[0].note == "The infobox will likely display this raw text as-is."


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("a<ref>DLV, Stand 2019</ref>", "a"),
        ("z{{FN|1}}", "z"),
        # Not valid without the footnote either, but the code is clear.
        ("A<ref>DLV, Stand 2019</ref>", "a"),
        ("aktiv<ref>DLV, Stand 2019</ref>", "a"),
    ],
)
def test_status_with_footnote_names_the_footnote_and_the_code(status, code):
    findings = check({"status": status})
    assert finding_ids(findings) == {"invalid_status_code"}
    finding = finding_by_id(findings, "invalid_status_code")
    assert finding.severity == "very high"
    assert finding.message == (
        f"status='{status}' contains a footnote, which keeps the infobox from "
        "recognizing the status: move the footnote out of the field and leave "
        f"only the code '{code}'."
    )
    assert "footnote included" in finding.note


def test_status_wrong_without_the_footnote_keeps_the_usual_message():
    findings = check({"status": "x<ref>DLV, Stand 2019</ref>"})
    assert finding_ids(findings) == {"invalid_status_code"}
    finding = finding_by_id(findings, "invalid_status_code")
    assert "is not a valid code" in finding.message
    assert finding.note == "The infobox will likely display this raw text as-is."


@pytest.mark.parametrize("code", sorted(rules.VALID_STATUS_CODES))
def test_uppercase_status_code_is_flagged_with_lowercase_code(code):
    status = code.upper()
    # 'v' without a death date would be a finding of its own.
    params = {"status": status} | ({"sterbedatum": "2020-01-01"} if code == "v" else {})
    findings = check(params)
    # Exactly one finding: not invalid_status_code as well.
    assert [f.rule_id for f in findings] == ["status_code_wrong_case"]
    finding = findings[0]
    assert finding.severity == "high"
    assert finding.params == ["status"]
    assert f"change '{status}' to '{code}'" in finding.message


@pytest.mark.parametrize("code", sorted(rules.VALID_STATUS_CODES))
def test_lowercase_status_code_is_not_flagged(code):
    params = {"status": code} | ({"sterbedatum": "2020-01-01"} if code == "v" else {})
    assert check(params) == []


@pytest.mark.parametrize(
    ("status", "rule_id"),
    [
        # Not a code in lowercase either, so there's no code to suggest.
        ("X", "invalid_status_code"),
        ("x", "invalid_status_code"),
        # Spelled-out words keep their own rule in any letter case.
        ("Aktiv", "status_code_spelled_out"),
        ("AKTIV", "status_code_spelled_out"),
    ],
)
def test_other_wrong_status_is_not_flagged_as_wrong_case(status, rule_id):
    assert finding_ids(check({"status": status})) == {rule_id}


@pytest.mark.parametrize(
    ("params", "rule_id"),
    [
        ({"status": "A", "karriereende": "2020-01-01"}, "career_end_despite_active"),
        ({"status": "P", "karriereende": "2020-01-01"}, "career_end_despite_paused"),
        ({"status": "A", "update": "2015-01-01"}, "update_outdated"),
        (
            {"status": "Z", "sterbedatum": "2020-01-01"},
            "death_date_with_non_deceased_status",
        ),
        ({"status": "V"}, "status_deceased_without_death_date"),
    ],
)
def test_uppercase_status_code_is_still_read_by_other_status_rules(params, rule_id):
    assert finding_ids(check(params)) == {"status_code_wrong_case", rule_id}


def test_valid_single_letter_status_real_bolt_no_finding(bolt_params):
    findings = check(bolt_params)
    assert "invalid_status_code" not in finding_ids(findings)
    assert "status_code_spelled_out" not in finding_ids(findings)


def test_deceased_but_living_person_category_is_flagged():
    params = {"status": "v", "sterbedatum": "2020-01-01"}
    findings = check(params, categories=["Kategorie:Lebende Personen"])
    assert "deceased_but_living_person_category" in finding_ids(findings)


# Spelled-out statuses (issue #116): every status rule must read e.g.
# "verstorben" exactly like "v", whatever the case or surrounding
# whitespace; status_code_spelled_out reports the spelling itself.
SPELLED_OUT_DECEASED = ["verstorben", "Verstorben", "VERSTORBEN", "  verstorben "]
SPELLED_OUT_ACTIVE = ["aktiv", "Aktiv", "AKTIV", " aktiv  "]


@pytest.mark.parametrize("status", SPELLED_OUT_DECEASED)
def test_spelled_out_deceased_with_death_date_not_flagged_as_non_deceased(status):
    # Regression test for issue #116: the raw value was compared with
    # "v", so status=verstorben counted as a non-deceased status.
    params = {"status": status, "sterbedatum": "2020-01-01"}
    ids = finding_ids(check(params))
    assert "death_date_with_non_deceased_status" not in ids
    assert ids == {"status_code_spelled_out"}


@pytest.mark.parametrize("status", SPELLED_OUT_DECEASED)
def test_spelled_out_deceased_without_death_date_is_flagged(status):
    findings = check({"status": status})
    finding = finding_by_id(findings, "status_deceased_without_death_date")
    assert finding.severity == "high"
    # The message quotes the status as written, not a code it never had.
    assert f"status='{status.strip()}'" in finding.message


@pytest.mark.parametrize("status", SPELLED_OUT_DECEASED)
def test_spelled_out_deceased_in_living_person_category_is_flagged(status):
    params = {"status": status, "sterbedatum": "2020-01-01"}
    findings = check(params, categories=["Kategorie:Lebende Personen"])
    assert "deceased_but_living_person_category" in finding_ids(findings)


@pytest.mark.parametrize(
    "status",
    [word for word, code in rules.STATUS_FULL_WORDS.items() if code != "v"]
    + ["Aktiv", " Zurückgetreten "],
)
def test_spelled_out_non_deceased_with_death_date_is_flagged(status):
    # Normalizing spelled-out statuses must only spare "verstorben", not
    # every written-out word.
    params = {"status": status, "sterbedatum": "2020-01-01"}
    findings = check(params)
    assert "death_date_with_non_deceased_status" in finding_ids(findings)


@pytest.mark.parametrize("status", SPELLED_OUT_ACTIVE)
def test_spelled_out_active_with_career_end_is_flagged(status):
    params = {"status": status, "karriereende": "2020-01-01"}
    findings = check(params)
    finding = finding_by_id(findings, "career_end_despite_active")
    assert finding.severity == "high"
    assert "career_end_with_unknown_status" not in finding_ids(findings)


@pytest.mark.parametrize("status", SPELLED_OUT_ACTIVE)
def test_spelled_out_active_with_outdated_update_is_flagged(status):
    params = {"status": status, "update": "2015-01-01"}
    findings = check(params)
    assert finding_by_id(findings, "update_outdated").severity == "low"


@pytest.mark.parametrize("status", ["nicht aktiv", "Nicht Aktiv", " zurückgetreten "])
def test_spelled_out_non_active_status_not_treated_as_active(status):
    params = {"status": status, "karriereende": "2020-01-01", "update": "2015-01-01"}
    ids = finding_ids(check(params))
    assert "career_end_despite_active" not in ids
    assert "update_outdated" not in ids


@pytest.mark.parametrize("status", [" u ", "  Unbekannt", "UNBEKANNT "])
def test_career_end_with_unknown_status_whitespace_and_case_variants(status):
    params = {"status": status, "karriereende": "2020-01-01"}
    assert "career_end_with_unknown_status" in finding_ids(check(params))


@pytest.mark.parametrize("status", [" p ", "  Pausierend", "PAUSIEREND "])
def test_career_end_despite_paused_whitespace_and_case_variants(status):
    params = {"status": status, "karriereende": "2020-01-01"}
    assert "career_end_despite_paused" in finding_ids(check(params))


# ---------------------------------------------------------------------
# geburtstag / sterbedatum date comparisons
# ---------------------------------------------------------------------


def test_death_date_before_birth_date_is_flagged():
    params = {"geburtstag": "2000-01-01", "sterbedatum": "1990-01-01"}
    assert "death_date_before_birth_date" in finding_ids(check(params))


@pytest.mark.parametrize(
    ("params", "expected_rule_id"),
    [
        (
            {"geburtstag": "15.05.1990", "sterbedatum": "10.03.1985"},
            "death_date_before_birth_date",
        ),
        (
            {"geburtstag": "15.05.1990", "nationalkader": "01.05.1985 {{GER}}"},
            "national_squad_before_birth",
        ),
        ({"karriereende": "03.08.2026"}, "career_end_in_future"),
    ],
)
def test_numeric_dates_in_other_date_fields_are_checked(params, expected_rule_id):
    assert finding_ids(check(params)) == {expected_rule_id}


def test_birth_date_in_future_is_flagged():
    params = {"geburtstag": "2099-01-01"}
    assert "birth_date_in_future" in finding_ids(check(params))


def test_death_date_in_future_is_flagged():
    params = {"sterbedatum": "2099-01-01"}
    assert "death_date_in_future" in finding_ids(check(params))


def test_death_date_in_future_far_typo_year_is_flagged():
    # Regression test for issue #23: a transposed-digit typo like
    # "2233" (meant as "2023") used to be silently dropped by
    # date_range's old [1850, 2100] plausibility window, so this
    # obviously-future date produced no finding at all.
    params = {"sterbedatum": "2233-01-01"}
    assert "death_date_in_future" in finding_ids(check(params))


def test_impossible_birth_date_produces_no_date_comparison_finding():
    # Regression test for issue #26: "29. Februar 2023" doesn't exist,
    # so it's unparseable and no comparison is made with it -- unlike
    # the valid leap day below, which is compared as usual.
    invalid = {"geburtstag": "29. Februar 2023", "sterbedatum": "2023-01-01"}
    assert "death_date_before_birth_date" not in finding_ids(check(invalid))
    valid = {"geburtstag": "29. Februar 2024", "sterbedatum": "2024-01-01"}
    assert "death_date_before_birth_date" in finding_ids(check(valid))


def test_birth_date_in_future_far_typo_year_is_flagged():
    params = {"geburtstag": "2233-01-01"}
    assert "birth_date_in_future" in finding_ids(check(params))


def test_implausible_age_at_death_far_typo_year_is_flagged():
    # Same root cause as the future-date case above, but on the "too
    # old" side: a typo'd birth year outside the old plausibility
    # window used to be excluded from every comparison, not just
    # future-date checks, silently hiding this mismatch too.
    params = {"geburtstag": "1500-01-01", "sterbedatum": "2020-01-01"}
    assert "implausible_age_at_death" in finding_ids(check(params))


def test_implausible_age_at_death_too_old_is_flagged():
    params = {"geburtstag": "1850-01-01", "sterbedatum": "2020-01-01"}
    assert "implausible_age_at_death" in finding_ids(check(params))


def test_implausible_age_at_death_too_young_is_flagged():
    params = {"geburtstag": "2020-01-01", "sterbedatum": "2020-01-05"}
    assert "implausible_age_at_death" in finding_ids(check(params))


def test_plausible_age_at_death_real_owens_no_finding(owens_params):
    findings = check(owens_params)
    assert "implausible_age_at_death" not in finding_ids(findings)


def test_career_end_before_birth_date_is_flagged():
    params = {"geburtstag": "2000-01-01", "karriereende": "1990-01-01"}
    assert "career_end_before_birth_date" in finding_ids(check(params))


def test_career_end_despite_active_status_is_flagged():
    params = {"status": "a", "karriereende": "2020-01-01"}
    assert "career_end_despite_active" in finding_ids(check(params))


def test_career_end_with_non_active_status_real_bolt_no_finding(bolt_params):
    # Bolt has both status='z' and karriereende set -- fine, since 'z'
    # (zurückgetreten/retired) isn't 'a' (active).
    findings = check(bolt_params)
    assert "career_end_despite_active" not in finding_ids(findings)


@pytest.mark.parametrize("status", ["u", "U", "unbekannt", "Unbekannt"])
def test_career_end_with_unknown_status_is_flagged(status):
    params = {"status": status, "karriereende": "2020-01-01"}
    findings = check(params)
    assert "career_end_with_unknown_status" in finding_ids(findings)
    finding = finding_by_id(findings, "career_end_with_unknown_status")
    # Low: usually just a status nobody updated after the career ended.
    assert finding.severity == "low"
    assert finding.params == ["karriereende", "status"]
    assert "'z'" in finding.note


@pytest.mark.parametrize(
    "status",
    [
        # Known real-world case that must not be flagged: Rose
        # Jepkemboi Chesire has status=g (gesperrt) because a doping
        # suspension ended her career -- legitimate, not a stale status.
        "g",
        "z",
        "v",
        "gesperrt",
        # 'n' (not active) means the athlete no longer competes, which
        # is exactly what a career end means.
        "n",
        "nicht aktiv",
        # Empty status is missing data, not a contradiction.
        "",
        # Invalid codes are already reported by invalid_status_code.
        "X",
    ],
)
def test_career_end_with_other_status_not_flagged_as_unknown_or_paused(status):
    params = {"status": status, "karriereende": "2020-01-01"}
    ids = finding_ids(check(params))
    assert "career_end_with_unknown_status" not in ids
    assert "career_end_despite_paused" not in ids


@pytest.mark.parametrize(
    ("rule_id", "status"),
    [
        ("career_end_with_unknown_status", "u"),
        ("career_end_despite_paused", "p"),
    ],
)
def test_career_end_hint_suggests_deceased_when_death_date_given(rule_id, status):
    # Suggesting 'z' here would contradict death_date_with_non_deceased_status,
    # which recommends 'v' for the same input.
    params = {
        "status": status,
        "karriereende": "2020-01-01",
        "sterbedatum": "2021-01-01",
    }
    findings = check(params)
    note = finding_by_id(findings, rule_id).note
    assert "'v'" in note
    assert "'z'" not in note
    assert "'v'" in finding_by_id(findings, "death_date_with_non_deceased_status").note


@pytest.mark.parametrize("status", ["p", "P", "pausierend", "Pausierend"])
def test_career_end_despite_paused_status_is_flagged(status):
    params = {"status": status, "karriereende": "2020-01-01"}
    findings = check(params)
    finding = finding_by_id(findings, "career_end_despite_paused")
    assert finding.severity == "low"
    assert finding.params == ["karriereende", "status"]
    assert "'z'" in finding.note
    assert "prematurely" in finding.note
    assert "career_end_with_unknown_status" not in finding_ids(findings)


def test_paused_status_without_career_end_no_finding():
    assert "career_end_despite_paused" not in finding_ids(check({"status": "p"}))


def test_unknown_status_without_career_end_no_finding():
    assert "career_end_with_unknown_status" not in finding_ids(check({"status": "u"}))


def test_career_end_with_active_status_not_also_flagged_as_unknown():
    # status=a is career_end_despite_active's case; the unknown-status
    # rule must not produce a second finding for the same input.
    params = {"status": "a", "karriereende": "2020-01-01"}
    ids = finding_ids(check(params))
    assert "career_end_despite_active" in ids
    assert "career_end_with_unknown_status" not in ids


# ---------------------------------------------------------------------
# Date fields no rule can read (issue #39)
# ---------------------------------------------------------------------


DATE_FIELDS = ["geburtstag", "sterbedatum", "karriereende", "nationalkader", "update"]


@pytest.mark.parametrize("field_name", DATE_FIELDS)
def test_date_unparseable_garbled_value_is_flagged(field_name):
    # Real-world case: the field's own label pasted in as its value.
    findings = check({field_name: "Karriereende"})
    finding = finding_by_id(findings, "date_unparseable")
    assert finding.severity == "low"
    assert finding.params == [field_name]
    assert "is not a date, or could not be interpreted as one" in finding.message
    assert "Karriereende" in finding.message
    assert "date_impossible" not in finding_ids(findings)


def test_date_unparseable_day_and_month_without_year_is_flagged():
    # Real-world case (Muhammed Anas): the update date lacks its year.
    assert "date_unparseable" in finding_ids(check({"update": "19. August"}))


@pytest.mark.parametrize("field_name", DATE_FIELDS)
@pytest.mark.parametrize(
    "value", ["31. Februar 1995", "2020-13-45", "{{DATUM|29|2|2023}}"]
)
def test_date_impossible_is_flagged_high(field_name, value):
    findings = check({field_name: value})
    finding = finding_by_id(findings, "date_impossible")
    assert finding.severity == "high"
    assert finding.params == [field_name]
    assert value in finding.message
    assert "date_unparseable" not in finding_ids(findings)


@pytest.mark.parametrize("field_name", DATE_FIELDS)
@pytest.mark.parametrize(
    "value",
    ["31.02.2017", "45.13.2017", "29.02.2023", "0.5.2017", "31.02.2017<ref>x</ref>"],
)
def test_date_impossible_numeric_date_is_flagged_high(field_name, value):
    findings = check({field_name: value})
    assert finding_by_id(findings, "date_impossible").severity == "high"
    assert "date_unparseable" not in finding_ids(findings)


@pytest.mark.parametrize("field_name", DATE_FIELDS)
@pytest.mark.parametrize(
    "value", ["?", "??", "unbekannt", "Unbekannt", "-", "–", "—", "k. A.", "k.A."]
)
def test_date_unparseable_placeholder_is_flagged(field_name, value):
    # Maintainer decision on PR #137: placeholders for an unknown date
    # are reported, not exempted.
    findings = check({field_name: value})
    assert finding_by_id(findings, "date_unparseable").severity == "low"
    assert "date_impossible" not in finding_ids(findings)


def test_date_impossible_leading_nationalkader_date_is_flagged():
    params = {"nationalkader": "31. Februar 1995 (Halle)"}
    assert "date_impossible" in finding_ids(check(params))


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        # Readable by the rules.
        ("geburtstag", "29. Februar 2024"),
        ("sterbedatum", "Ende [[Februar]] [[2025]]"),
        ("update", "November 2020"),
        ("karriereende", "Juni 2021"),
        ("karriereende", "Jänner 2004 <small>(international)</small>"),
        ("karriereende", "2004/05"),
        ("karriereende", "2004 (Halle), 2006 (Freiluft)"),
        ("karriereende", "2004 (Comeback 2008, endgültig 2012)"),
        ("karriereende", "2008 bzw. 2014"),
        ("karriereende", "1955–1972"),
        ("nationalkader", "2002 {{SVN}}"),
        ("nationalkader", "1999 (ab 1. Januar 2013 für Deutschland)"),
        # Fine on purpose, though no rule reads a date from it, also with
        # a trailing ref, comment or note.
        ("karriereende", "um 1914"),
        ("geburtstag", "ca. 1890"),
        ("update", "13.01.2017"),
        ("update", "4.1.2023"),
        ("update", "29.02.2024"),
        ("update", "13.01.2017<ref>x</ref>"),
        ("update", '13.01.2017<ref name="a" />'),
        ("update", "13.01.2017 <small>(Stand)</small>"),
        ("update", "13.01.2017 <!-- Stand -->"),
        ("karriereende", "um 1914 <small>(laut Quelle)</small>"),
        ("karriereende", "um 1914<ref>Bericht</ref>"),
        # Review of #137: narrowed-down years are read, more approximate
        # forms and decades are fine on purpose.
        ("karriereende", "Ende 2019"),
        ("karriereende", "Anfang 2010"),
        ("karriereende", "Mitte 2015"),
        ("nationalkader", "Ende 2010"),
        ("karriereende", "ca.1990"),
        ("karriereende", "ca. 13.01.2017"),
        ("karriereende", "Sommer 2012"),
        ("karriereende", "Frühjahr 2012"),
        ("karriereende", "Herbst 2012 <small>(Halle)</small>"),
        ("karriereende", "Winter 2011/12"),
        ("karriereende", "nach 2010"),
        ("karriereende", "vor 2010"),
        ("karriereende", "1990er"),
        ("geburtstag", "1890er Jahre"),
        ("update", "13.01.2017 (Stand)"),
        ("geburtstag", "2020-05-12 (Halle)"),
        # Review of #140: a date in a <ref> is not part of the value.
        ("karriereende", "2004<ref>Bericht vom 31. Juni 2005</ref>"),
        # Review 5 of #140: footnote templates, like <ref>s.
        ("karriereende", "2004{{#tag:ref|Bericht vom 31. Juni 2005}}"),
        ("karriereende", "2004{{FN|31. Juni 2005}}"),
        ("update", "13.01.2017{{efn|31.02.2017}}"),
        # A dash inside a note is not a placeholder.
        ("update", "13.01.2017 – Halle"),
        # Review 6 of #140: numbers other than a year in a note.
        ("update", "13.01.2017 (U20)"),
        ("update", "13.01.2017, 10:00 Uhr"),
        ("update", "13.01.2017 (Seite 3)"),
        # Review 7 of #140: distances and other non-year numbers.
        ("update", "13.01.2017 (800 m)"),
        ("karriereende", "1990er (1500 m Halle)"),
        ("update", "13.01.2017 (Seite 123)"),
        # Review 7 of #140: a decade after an approximate prefix.
        ("karriereende", "ca. 1990er Jahre"),
        ("karriereende", "um 1990er"),
        ("karriereende", "ca. 1990er Jahre (Halle)"),
        # Review 6 of #140: HTML entities.
        ("karriereende", "um 1914&ndash;1918"),
        ("update", "13.01.2017&#160;(Stand)"),
        ("update", "13.01.2017&nbsp;(Stand)"),
        # Review of #140: trailing punctuation or a short note.
        ("update", "13.01.2017."),
        ("update", "13.01.2017, Halle"),
        ("karriereende", "1990er Jahre (Halle)"),
        ("karriereende", "Sommer 2012, Halle"),
        # Review of #140: nationalkader only by its leading date.
        ("nationalkader", "01.05.2010 {{GER}}"),
        ("nationalkader", "13.01.2017 (ab 2018 für GER)"),
        ("nationalkader", "2010 (ab 31. Februar 2013 für GER)"),
        ("nationalkader", "ca. 2010 {{GER}}"),
        # Review round 3 of #140: spans and parenthesised notes naming
        # years after an approximate date.
        ("karriereende", "um 1914–1918"),
        ("karriereende", "um 1914-1918"),
        ("karriereende", "um 1914/18"),
        ("karriereende", "ca. 1990 (laut Quelle 1992)"),
        ("karriereende", "um 1914–1918 (laut Quelle 1920)"),
        # Review round 3 of #140: a ref nested in another tag.
        ("karriereende", "2004 <small><ref>Bericht vom 31. Juni 2005</ref></small>"),
        ("update", "13.01.2017 <small><!-- 31.02.2017 --></small>"),
    ],
)
def test_date_values_legitimate_forms_no_finding(field_name, value):
    ids = finding_ids(check({field_name: value}))
    assert "date_unparseable" not in ids
    assert "date_impossible" not in ids


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        # Text around "?" or an approximate marker is not on purpose.
        ("karriereende", "? (vermutlich)"),
        ("karriereende", "um irgendwann"),
        ("karriereende", "Sommer"),
        ("karriereende", "1995er"),
        # nationalkader is read by its leading date only.
        ("nationalkader", "seit 2010"),
        # Review of #137: a numeric date with more than a note after it.
        ("update", "13.01.2017 ? unbekannt"),
        ("update", "1.1.1990 oder 2.2.1991"),
        # Review of #137: a later impossible date in nationalkader is
        # trailing context, so it's low, not high.
        ("nationalkader", "seit 2010 (ab 31. Februar 2013 für GER)"),
        # Review of #140: a decade or approximate date followed by a
        # placeholder or a second date.
        ("karriereende", "1990er ?"),
        ("karriereende", "1990er oder unbekannt"),
        ("karriereende", "1990er oder 2000er"),
        ("karriereende", "nach 2010 ? unbekannt"),
        ("karriereende", "Sommer 2012 oder 2013"),
        ("update", "13.01.2017 (k. A.)"),
        # Review round 3 of #140: a parenthesised note may name years,
        # but not hold a placeholder; years outside parentheses are a
        # second date.
        ("karriereende", "ca. 1990 (laut Quelle ?)"),
        ("karriereende", "ca. 1990 (unbekannt)"),
        ("karriereende", "ca. 1990 1992"),
        ("karriereende", "um 1914–1918 oder 1920"),
        # Review 5 of #140: more placeholder spellings, and a lone dash.
        ("update", "13.01.2017 / k.A"),
        ("update", "13.01.2017 (k. A)"),
        ("update", "13.01.2017 (n. b.)"),
        ("update", "13.01.2017 n.b."),
        ("update", "13.01.2017 -"),
        ("karriereende", "1990er –"),
        ("karriereende", "Sommer 2012 (unbek.)"),
        # Review 6 of #140: a year or day-and-month still makes a note a
        # second date.
        ("update", "13.01.2017 (Stand 2018)"),
        ("update", "13.01.2017 (Stand 1. Mai 2018)"),
        ("update", "13.01.2017 (Stand {{DATUM|1|5|2018}})"),
        ("update", "13.01.2017 (Stand 2.3.)"),
        # Review 7 of #140: still reported after a decade with a prefix.
        ("karriereende", "ca. 1990er ?"),
        ("karriereende", "um 1990er oder 2005"),
        # Maintainer decision: numeric date with {{Alter|...}} stays flagged.
        ("geburtstag", "16.12.1990 ({{Alter|1990|12|16}} Jahre)"),
    ],
)
def test_date_unparseable_near_miss_of_legitimate_form_is_flagged(field_name, value):
    ids = finding_ids(check({field_name: value}))
    assert "date_unparseable" in ids
    assert "date_impossible" not in ids


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        # Review of #137: the leading numeric date counts, even though
        # parse_date reads the later one.
        ("update", "31.02.2017 (Stand 1. Mai 2017)"),
        ("geburtstag", "31.02.2017 (Stand 1. Mai 2017)"),
        ("nationalkader", "31.02.2017 (Halle)"),
        # Review of #137: an ISO date with trailing text.
        ("update", "2020-13-45<ref>x</ref>"),
        ("karriereende", "2020-13-45 (Halle)"),
        ("nationalkader", "2020-13-45 (Halle)"),
        # Review of #140: an impossible date after a valid numeric one.
        ("update", "13.01.2017 (Stand 31. Februar 2017)"),
        ("nationalkader", "31.02.2017 {{GER}}"),
        # Review 4 of #140: an impossible date anywhere in the value.
        ("update", "1. Mai 2017 (Stand 31. Februar 2017)"),
        ("update", "13.01.2017 (Stand 31.02.2017)"),
        ("karriereende", "2010 (Stand 31.02.2013)"),
    ],
)
def test_date_impossible_leading_date_with_trailing_text_is_flagged(field_name, value):
    ids = finding_ids(check({field_name: value}))
    assert "date_impossible" in ids
    assert "date_unparseable" not in ids


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        # Review 4 of #140: several dates, all valid.
        ("update", "1. Mai 2017 (Stand 13.01.2017, 2017-05-02)"),
        ("karriereende", "2010 (Stand 28.02.2013)"),
        # nationalkader: an impossible date in the trailing note is
        # context, not the squad start.
        ("nationalkader", "2010 (Stand 31.02.2013)"),
        ("nationalkader", "2010 (ab 31. Februar 2013 für GER)"),
    ],
)
def test_date_impossible_not_flagged_for_valid_or_trailing_dates(field_name, value):
    assert "date_impossible" not in finding_ids(check({field_name: value}))


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("geburtstag", "1990<ref>Bericht vom 31. Juni 2005</ref>"),
        ("geburtstag", "2004{{FN|31. Juni 2005}}"),
        ("nationalkader", "<small>2010</small>"),
        ("geburtstag", "<small>1995</small>"),
        ("sterbedatum", "2004 <small><ref>Bericht vom 31. Juni 2005</ref></small>"),
        ("update", "Mai 2015 <!-- 31. Juni 2005 -->"),
    ],
)
def test_date_values_visibly_fine_value_no_finding(field_name, value):
    # Issue #141: the rules read the visible text too, so a fine date
    # with a ref or markup around it is readable. Until then, these were
    # a low date_unparseable (review 6 of #140).
    ids = finding_ids(check({field_name: value}))
    assert "date_unparseable" not in ids
    assert "date_impossible" not in ids


@pytest.mark.parametrize(
    "geburtstag",
    [
        "1990<ref>Abgerufen am 1. Mai 2030.</ref>",
        "<ref>Abgerufen am 1. Mai 2030.</ref>1990",
        "1990 <small><ref>Abgerufen am 1. Mai 2030.</ref></small>",
        "1990{{FN|Abgerufen am 1. Mai 2030.}}",
        "1990{{#tag:ref|Abgerufen am 1. Mai 2030.}}",
        "1990 <!-- 1. Mai 2030 -->",
    ],
)
def test_date_rules_ignore_a_date_in_a_footnote(geburtstag):
    # Issue #141: parse_date used to search the raw value and read the
    # citation's date 2030 as the birth date.
    params = {"geburtstag": geburtstag, "nationalkader": "2010"}
    assert check(params) == []


@pytest.mark.parametrize(
    "sterbedatum",
    ["2004<ref>Bericht vom 31. Juni 2005</ref>", "2004{{efn|31.02.2005}}"],
)
def test_date_rules_read_visible_date_next_to_an_impossible_footnote_date(
    sterbedatum,
):
    # The visible date is read (here: before the birth date), the
    # impossible one in the footnote is not reported.
    ids = finding_ids(check({"geburtstag": "2010", "sterbedatum": sterbedatum}))
    assert "death_date_before_birth_date" in ids
    assert "date_impossible" not in ids


def test_date_rules_read_a_date_wrapped_in_markup():
    # Issue #141: "<small>1995</small>" didn't start with a year, so every
    # rule skipped the field.
    params = {"geburtstag": "<small>1995</small>", "nationalkader": "1990"}
    assert "national_squad_before_birth" in finding_ids(check(params))
    params = {"geburtstag": "2005", "nationalkader": "<small>2010</small>"}
    assert "national_squad_implausibly_young" in finding_ids(check(params))
    params = {"karriereende": "<small>1990</small>", "nationalkader": "2000"}
    assert "career_end_before_national_squad" in finding_ids(check(params))


def test_date_rules_read_datum_template():
    # {{DATUM|...}} is a template, not markup: it stays readable.
    ids = finding_ids(check({"geburtstag": "{{DATUM|1|5|2030}}<ref>x</ref>"}))
    assert "birth_date_in_future" in ids
    assert "date_unparseable" not in ids
    assert "date_impossible" in finding_ids(check({"update": "{{DATUM|31|2|2020}}"}))


@pytest.mark.parametrize("field_name", DATE_FIELDS)
def test_date_values_empty_no_finding(field_name):
    ids = finding_ids(check({field_name: "   "}))
    assert "date_unparseable" not in ids
    assert "date_impossible" not in ids


def test_date_values_real_articles_no_finding(mihambo_params):
    ids = finding_ids(check(mihambo_params))
    assert "date_unparseable" not in ids
    assert "date_impossible" not in ids


def test_update_outdated_reads_month_and_year():
    # Month and year without a day used to be unreadable, so this rule
    # skipped it.
    params = {"status": "a", "update": "Mai 2015"}
    assert "update_outdated" in finding_ids(check(params))


# ---------------------------------------------------------------------
# nationalkader
# ---------------------------------------------------------------------


def test_national_squad_before_birth_is_flagged():
    params = {"geburtstag": "2000-01-01", "nationalkader": "1990"}
    assert "national_squad_before_birth" in finding_ids(check(params))


def test_national_squad_implausibly_young_is_flagged():
    params = {"geburtstag": "2000-01-01", "nationalkader": "2005"}
    findings = check(params)
    assert "national_squad_implausibly_young" in finding_ids(findings)
    assert finding_by_id(findings, "national_squad_implausibly_young").severity == (
        "low"
    )


def test_national_squad_plausible_real_mihambo_no_finding(mihambo_params):
    # geburtstag 1994, nationalkader 2013 -> ~age 19, plausible.
    findings = check(mihambo_params)
    assert "national_squad_before_birth" not in finding_ids(findings)
    assert "national_squad_implausibly_young" not in finding_ids(findings)


@pytest.mark.parametrize(
    ("geburtstag", "nationalkader", "rule_id"),
    [
        # The date in the note alone would be implausibly young.
        (
            "2005",
            "1999 (ab 1. Januar 2013 für Deutschland)",
            "national_squad_before_birth",
        ),
        ("4. Mai 2005", "2002 {{SVN}}", "national_squad_before_birth"),
        ("1960", "1955–1972", "national_squad_before_birth"),
        # The date in the note alone would be plausible.
        (
            "2005",
            "2010 (ab 1. Januar 2024 für Deutschland)",
            "national_squad_implausibly_young",
        ),
        ("4. Mai 1995", "2002 {{SVN}}", "national_squad_implausibly_young"),
        ("1948", "1955–1972", "national_squad_implausibly_young"),
    ],
)
def test_national_squad_age_rules_read_only_the_leading_date(
    geburtstag, nationalkader, rule_id
):
    params = {"geburtstag": geburtstag, "nationalkader": nationalkader}
    assert finding_ids(check(params)) == {rule_id}


@pytest.mark.parametrize(
    ("geburtstag", "nationalkader"),
    [
        # Only the date in the note would be implausibly young or before
        # the birth.
        ("1990", "2012 (Jugendkader ab 1. Januar 1999)"),
        ("1990", "2012 (Verband gegründet am 1. Mai 1950)"),
        ("4. Mai 1980", "2002 {{SVN}}"),
        ("1935", "1955–1972"),
    ],
)
def test_national_squad_plausible_with_trailing_context_no_finding(
    geburtstag, nationalkader
):
    params = {"geburtstag": geburtstag, "nationalkader": nationalkader}
    assert finding_ids(check(params)) == set()


@pytest.mark.parametrize(
    ("nationalkader", "karriereende"),
    [
        ("2010", "2008"),
        ("2010", "31. Dezember 2009"),
        ("2010", "2009-06-30"),
        # Real-world shapes: trailing nation template, start-end range.
        ("2002 {{SVN}}", "2001"),
        ("1955–1972", "1950"),
        ("2013 (1999–2013: Ghana)", "2012"),
        # Month and year without a day (issue #39), on either side.
        ("2010", "Mai 2000"),
        ("Juni 2010", "2008"),
    ],
)
def test_career_end_before_national_squad_is_flagged(nationalkader, karriereende):
    params = {"nationalkader": nationalkader, "karriereende": karriereende}
    finding = finding_by_id(check(params), "career_end_before_national_squad")
    assert finding.severity == "high"
    assert finding.params == ["nationalkader", "karriereende"]
    assert nationalkader in finding.message
    assert karriereende in finding.message


@pytest.mark.parametrize(
    ("nationalkader", "karriereende"),
    [
        # Same year, also when one side is a full date.
        ("2010", "2010"),
        ("2010", "1. Januar 2010"),
        ("15. Mai 2010", "2010-03-01"),
        # Later career end; a range's end year is not the start.
        ("2010", "2015"),
        ("1955–1972", "1960"),
        # A full date in trailing context is not the start (review of #131).
        ("1999 (ab 1. Januar 2013 für Deutschland)", "2010"),
    ],
)
def test_career_end_not_before_national_squad_no_finding(nationalkader, karriereende):
    params = {"nationalkader": nationalkader, "karriereende": karriereende}
    assert "career_end_before_national_squad" not in finding_ids(check(params))


@pytest.mark.parametrize(
    ("nationalkader", "karriereende"),
    [
        ("?", "2000"),
        ("seit 2010", "2000"),
        ("2010", "Jan. 2000"),
        ("2010", "unbekannt"),
        ("2010", "2004 bzw. 2008"),
        ("2010", "2004 (Comeback 2008)"),
        ("", "2000"),
        ("2010", ""),
    ],
)
def test_career_end_before_national_squad_unparseable_no_finding(
    nationalkader, karriereende
):
    params = {"nationalkader": nationalkader, "karriereende": karriereende}
    assert "career_end_before_national_squad" not in finding_ids(check(params))


@pytest.mark.parametrize(
    ("nationalkader", "karriereende"),
    [
        ("2006", "2004/05"),
        ("2001", "1999/00"),
        ("2007", "2004 (Halle), 2006 (Freiluft)"),
        ("2013", "2004 (Comeback 2008, endgültig 2012)"),
    ],
)
def test_multi_year_career_end_before_national_squad_is_flagged(
    nationalkader, karriereende
):
    # The latest year of the career end is still before the squad start.
    params = {"nationalkader": nationalkader, "karriereende": karriereende}
    finding = finding_by_id(check(params), "career_end_before_national_squad")
    assert karriereende in finding.message


@pytest.mark.parametrize(
    ("nationalkader", "karriereende"),
    [
        # Regression tests: parse_date reads these as their first year
        # (2004 / 1999), which is before the squad start.
        ("2005", "2004/05"),
        ("2000", "1999/00"),
        ("2006", "2004 (Halle), 2006 (Freiluft)"),
        ("2006", "2004 (Comeback 2008, endgültig 2012)"),
        ("2012", "2004 (Comeback 2008, endgültig 2012)"),
    ],
)
def test_multi_year_career_end_not_before_national_squad_no_finding(
    nationalkader, karriereende
):
    params = {"nationalkader": nationalkader, "karriereende": karriereende}
    assert "career_end_before_national_squad" not in finding_ids(check(params))


def test_career_end_before_national_squad_real_drechsler_no_finding(
    drechsler_params,
):
    # Drechsler's nationalkader is empty; give it a start before her
    # real career end (2004) to exercise the rule on a full infobox.
    params = {**drechsler_params, "nationalkader": "1981"}
    assert "career_end_before_national_squad" not in finding_ids(check(params))


# ---------------------------------------------------------------------
# karriereende / nationalkader in the future
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("karriereende", "3. August 2026"),  # first day beyond the slack
        ("karriereende", "September 2026"),
        ("karriereende", "2027"),
        ("karriereende", "2042<ref>Interview, abgerufen am 2. März 2015</ref>"),
        ("karriereende", "2027/28"),
        ("karriereende", "2024 (Halle), 2027 (Freiluft)"),
        ("karriereende", "2004 (Comeback 2008, endgültig 2042)"),
        ("nationalkader", "3. August 2026"),
        ("nationalkader", "2027"),
        ("nationalkader", "2042 {{SVN}}"),
        ("nationalkader", "2027/28"),
        # A past date in trailing context doesn't make the start past.
        ("nationalkader", "2042 (bis 1. Januar 2013 für Ghana)"),
    ],
)
def test_future_career_end_or_national_squad_is_flagged(field_name, value):
    rule_id, label = {
        "karriereende": ("career_end_in_future", "Career end"),
        "nationalkader": ("national_squad_in_future", "National squad start"),
    }[field_name]
    findings = check({field_name: value})
    assert finding_ids(findings) == {rule_id}
    finding = finding_by_id(findings, rule_id)
    assert finding.severity == "high"
    assert finding.params == [field_name]
    assert finding.message == f"{label} ({value}) is in the future."


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        # Time-zone slack, and the current month, year and season.
        ("karriereende", "2. August 2026"),
        ("karriereende", "August 2026"),
        ("karriereende", "2026"),
        ("karriereende", "2026/27"),
        # A future year outside the visible value.
        ("karriereende", "2024<ref>Abgerufen am 2. März 2042</ref>"),
        ("karriereende", "2024 <!-- 1. Mai 2042? -->"),
        # Unclear which year counts, or not the career end's own date.
        ("karriereende", "2014 bzw. 2042"),
        ("karriereende", "2024 (Trainer ab 1. Januar 2027)"),
        ("nationalkader", "2. August 2026"),
        ("nationalkader", "2026"),
        ("nationalkader", "2026/27"),
        ("nationalkader", "2013 (1999–2013: Ghana)"),  # real: Ignisious Gaisah
        ("nationalkader", "2013<ref>Abgerufen am 2. März 2042</ref>"),
        # Only the start counts, not a range's end or trailing context.
        ("nationalkader", "2024–2028"),
        ("nationalkader", "2010 (ab 1. Januar 2027 für Deutschland)"),
    ],
)
def test_career_end_or_national_squad_not_in_future_no_finding(field_name, value):
    assert finding_ids(check({field_name: value})) == set()


def test_future_national_squad_not_also_reported_against_career_end():
    # Every past career end is before a mistyped 2042.
    params = {"nationalkader": "2042", "karriereende": "2012"}
    assert finding_ids(check(params)) == {"national_squad_in_future"}


@pytest.mark.parametrize(
    ("status", "status_rule_id"),
    [
        ("a", "career_end_despite_active"),
        ("u", "career_end_with_unknown_status"),
        ("p", "career_end_despite_paused"),
    ],
)
def test_status_is_compared_only_with_a_career_end_to_date(status, status_rule_id):
    # Someone retiring next year is still active today.
    params = {"status": status, "karriereende": "2027"}
    assert finding_ids(check(params)) == {"career_end_in_future"}
    # The current year isn't in the future, and an unclear value may not be.
    for career_end in ("2026", "2014 bzw. 2042"):
        params = {"status": status, "karriereende": career_end}
        assert finding_ids(check(params)) == {status_rule_id}


@pytest.mark.parametrize(
    ("params", "rule_id"),
    [
        ({"karriereende": "2027"}, "career_end_in_future"),
        ({"nationalkader": "2027"}, "national_squad_in_future"),
        (
            {"medaillen": "{{Medaillen Sommersport|Gold|2027 Peking|100 m}}"},
            "medal_year_in_future",
        ),
    ],
)
def test_next_year_is_tolerated_only_on_new_years_eve(params, rule_id):
    # On 31 December it may already be next year in Germany.
    assert finding_ids(check(params, today=date(2026, 12, 31))) == set()
    assert finding_ids(check(params, today=date(2026, 12, 30))) == {rule_id}


# ---------------------------------------------------------------------
# groesse / gewicht
# ---------------------------------------------------------------------


def test_height_comma_format_is_flagged():
    params = {"groesse": "1,95"}
    findings = check(params)
    assert "height_comma_format" in finding_ids(findings)
    assert finding_by_id(findings, "height_comma_format").severity == "very high"


def test_weight_comma_format_is_flagged():
    params = {"gewicht": "72,5"}
    findings = check(params)
    assert "weight_comma_format" in finding_ids(findings)
    assert finding_by_id(findings, "weight_comma_format").severity == "very high"


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        (  # real: Charles Friedek
            "groesse",
            '184<ref name="olympedia">[http://www.olympedia.org/athletes/70232'
            " ''Charles Friedek – Biographical information.''] In: ''Olympedia"
            " Athletes'', 2020. Auf Olympedia.org (englisch), abgerufen am"
            " 16.&nbsp;Oktober 2020.</ref>",
        ),
        (
            "groesse",
            "185<ref>Athletenprofil, World Athletics, abgerufen am 3. Mai 2019.</ref>",
        ),
        ("groesse", '185<ref name="DLV, Bestenliste 2019" />'),
        ("groesse", "185{{#tag:ref|Laut Verband, Stand 2019}}"),
        (
            "gewicht",
            "78<small><ref>DLV-Porträt, abgerufen am 3. Mai 2019</ref></small>",
        ),
    ],
)
def test_height_weight_comma_only_in_footnote_no_finding(field_name, value):
    assert check({field_name: value}) == []


def test_height_comma_only_in_comment_no_finding():
    wikitext = (
        "{{Infobox Leichtathlet\n| groesse = 185<!-- laut DLV, Stand 2019 -->\n}}"
    )
    params = parse.parse_infobox_params(wikitext)
    assert check(params) == []


@pytest.mark.parametrize(
    ("field_name", "value", "rule_id"),
    [
        (
            "groesse",
            "1,85<ref>Athletenprofil, World Athletics, abgerufen am 3. Mai 2019.</ref>",
            "height_comma_format",
        ),
        ("gewicht", '72,5<ref name="wa" />', "weight_comma_format"),
        # A comma in visible text after the number still counts.
        ("groesse", "185 <small>(2019, laut Verband)</small>", "height_comma_format"),
    ],
)
def test_height_weight_comma_outside_footnote_is_flagged(field_name, value, rule_id):
    assert finding_ids(check({field_name: value})) == {rule_id}


def test_weight_not_numeric_is_flagged():
    params = {"gewicht": "schwer"}
    assert "weight_not_numeric" in finding_ids(check(params))


def test_height_implausible_too_short_is_flagged():
    params = {"groesse": "50"}
    findings = check(params)
    assert "height_implausible" in finding_ids(findings)
    assert finding_by_id(findings, "height_implausible").severity == "high"


def test_weight_implausible_too_heavy_is_flagged():
    params = {"gewicht": "400"}
    findings = check(params)
    assert "weight_implausible" in finding_ids(findings)
    assert finding_by_id(findings, "weight_implausible").severity == "high"


@pytest.mark.parametrize(
    ("value", "centimetres"),
    [
        ("1.57", 157),  # real: Rose Lokonyen
        ("1.79", 179),  # real: Sabrina Boss
        ("1.79 m", 179),
        ("1.8 m", 180),
        ("1.790", 179),
        ("1.79<ref>https://example.org/2015/1.300</ref>", 179),
        # Just inside the plausible range.
        ("1.00", 100),
        ("2.50", 250),
    ],
)
def test_height_in_metres_message_names_the_cause(value, centimetres):
    (finding,) = check({"groesse": value})
    assert (finding.rule_id, finding.severity, finding.params) == (
        "height_implausible",
        "high",
        ["groesse"],
    )
    assert finding.message == (
        f"groesse='{value}' looks like a height in metres -- it should be "
        f"given in whole centimetres ({centimetres})."
    )


@pytest.mark.parametrize(
    ("field_name", "value", "message"),
    [
        (
            "groesse",
            "19",
            "groesse=19 cm is outside the plausible range (100-250 cm).",
        ),
        # The decimal point is in the footnote, not in the value.
        (
            "groesse",
            "19<ref>https://example.org/2015/1.300</ref>",
            "groesse=19 cm is outside the plausible range (100-250 cm).",
        ),
        (
            "groesse",
            "19.5",
            "groesse='19.5' is outside the plausible range (100-250 cm).",
        ),
        # Just outside the plausible range as metres, too.
        (
            "groesse",
            "0.99",
            "groesse='0.99' is outside the plausible range (100-250 cm).",
        ),
        (
            "groesse",
            "2.51",
            "groesse='2.51' is outside the plausible range (100-250 cm).",
        ),
        # Millimetres: no exact whole number of centimetres to suggest.
        (
            "groesse",
            "1.795",
            "groesse='1.795' is outside the plausible range (100-250 cm).",
        ),
        # A date in the wrong field is no height in metres.
        (
            "groesse",
            "1.12.1995",
            "groesse='1.12.1995' is outside the plausible range (100-250 cm).",
        ),
        # Weights are never read as metres.
        (
            "gewicht",
            "1.79",
            "gewicht='1.79' is outside the plausible range (30-250 kg).",
        ),
        (
            "gewicht",
            "400",
            "gewicht=400 kg is outside the plausible range (30-250 kg).",
        ),
    ],
)
def test_implausible_number_message_shows_the_whole_number(field_name, value, message):
    (finding,) = check({field_name: value})
    assert finding.rule_id in {"height_implausible", "weight_implausible"}
    assert finding.message == message


@pytest.mark.parametrize("value", ["1,79", "1,79 m"])
def test_height_in_metres_with_comma_only_gets_comma_finding(value):
    assert finding_ids(check({"groesse": value})) == {"height_comma_format"}


@pytest.mark.parametrize(
    ("field_name", "value"),
    [
        ("groesse", "195"),
        ("groesse", "195 cm"),
        ("groesse", "195.5"),
        ("groesse", "195<ref>https://example.org/2015/1.300</ref>"),
        ("gewicht", "72.5"),
    ],
)
def test_plausible_height_weight_no_finding(field_name, value):
    assert check({field_name: value}) == []


def test_height_in_metres_huge_decimal_part_does_not_crash():
    # Robustness: int() refuses this many digits, see the next test.
    assert finding_ids(check({"groesse": "1." + "9" * 5000})) == {"height_implausible"}


def test_height_huge_digit_run_does_not_crash():
    # Python 3.11+'s int() refuses digit runs beyond a fixed length
    # (sys.get_int_max_str_digits(), 4300 by default) and raises
    # ValueError instead of converting. groesse/gewicht is regular
    # wikitext, so a hostile or corrupted value like this must be
    # reported as a finding, not crash the checker.
    params = {"groesse": "9" * 5000}
    assert "height_not_numeric" in finding_ids(check(params))


@pytest.mark.parametrize(
    ("groesse", "gewicht", "bmi"),
    [
        ("192", "30", 8),  # real: Tejinder Pal Singh
        ("172", "192", 65),  # real: Sviatlana Sudak
        ("182<ref>[[World Athletics]]</ref>", "181 kg", 55),
        # Just outside the limits of 12 and 50.
        ("200", "47", 12),
        ("200", "201", 50),
    ],
)
def test_height_weight_combination_implausible_is_flagged(groesse, gewicht, bmi):
    findings = check({"groesse": groesse, "gewicht": gewicht})
    assert finding_ids(findings) == {"height_weight_combination_implausible"}
    finding = finding_by_id(findings, "height_weight_combination_implausible")
    assert finding.severity == "high"
    assert finding.params == ["groesse", "gewicht"]
    assert f"(body mass index {bmi})" in finding.message


@pytest.mark.parametrize(
    ("groesse", "gewicht"),
    [
        # Extreme, but possible. real: Levern Spencer, Eldred Henry
        ("179", "48"),
        ("196", "180"),
        # Exactly at the limits.
        ("200", "48"),
        ("200", "200"),
        ("192", ""),
        ("", "30"),
    ],
)
def test_height_weight_combination_plausible_no_finding(groesse, gewicht):
    params = {"groesse": groesse, "gewicht": gewicht}
    assert check({name: value for name, value in params.items() if value}) == []


@pytest.mark.parametrize(
    ("groesse", "gewicht", "rule_id"),
    [
        ("19", "80", "height_implausible"),
        ("185", "665", "weight_implausible"),  # real: Ramasamy Subramaniam
        ("185", "9" * 5000, "weight_not_numeric"),  # robustness
    ],
)
def test_height_weight_combination_skips_values_reported_alone(
    groesse, gewicht, rule_id
):
    findings = check({"groesse": groesse, "gewicht": gewicht})
    assert finding_ids(findings) == {rule_id}


def test_height_weight_real_bolt_plausible_no_finding(bolt_params):
    findings = check(bolt_params)
    ids = finding_ids(findings)
    assert (
        not {
            "height_comma_format",
            "height_not_numeric",
            "height_implausible",
            "weight_comma_format",
            "weight_not_numeric",
            "weight_implausible",
        }
        & ids
    )


# ---------------------------------------------------------------------
# unbalanced braces
# ---------------------------------------------------------------------


def _check_wikitext(wikitext):
    infobox = parse.parse_infobox(wikitext)
    ctx = rules.Context(
        params=infobox.params or {},
        categories=["Kategorie:Lebende Personen"],
        today=TODAY,
        infobox=infobox,
    )
    return rules.run_checks(ctx)


@pytest.mark.parametrize(
    "nation",
    ["{{GER", "{{GER}"],  # the parser reads the parameters despite "{{GER}"
)
def test_never_closed_infobox_is_the_only_finding(nation):
    # Once closed, the status would be reported, too.
    wikitext = (
        "{{Infobox Leichtathlet\n| kurzname   = Heike Muster\n"
        f"| nation     = {nation}\n| status     = v\n}}}}\n\n'''Heike Muster'''"
    )
    [finding] = _check_wikitext(wikitext)
    assert finding.rule_id == "infobox_braces_unbalanced"
    assert finding.severity == "very high"
    assert finding.params == []
    assert finding.message == (
        "The infobox is never closed: a '}}' is missing, either at its end or in "
        "a template inside it. It starts with: '{{Infobox Leichtathlet | kurzname "
        f"= Heike Muster | nation = {nation} | status = v }}}} '''Heike Muster''''"
    )
    assert finding.note is not None
    assert "doesn't show the infobox at all" in finding.note


def test_infobox_ended_early_is_flagged_next_to_other_findings():
    findings = _check_wikitext(
        "{{Infobox Leichtathlet\n| kurzname = Heike Muster\n| status = v\n"
        "| nation = {{GER}}}}\n| sterbedatum = 1. Mai 2020\n}}\n"
    )
    # The lost death date causes the finding about the status.
    assert finding_ids(findings) == {
        "infobox_braces_unbalanced",
        "status_deceased_without_death_date",
        "deceased_but_living_person_category",
    }
    finding = finding_by_id(findings, "infobox_braces_unbalanced")
    assert finding.severity == "very high"
    assert finding.message.startswith("An extra '}}' ends the infobox too early, near:")
    assert "{{GER}}}} | sterbedatum = 1. Mai 2020 }}" in finding.message
    assert finding.note is not None
    assert "further findings" in finding.note


@pytest.mark.parametrize(
    "fixture_name", ["bolt_wikitext", "owens_wikitext", "drechsler_wikitext"]
)
def test_balanced_real_infobox_with_stray_braces_later_is_not_flagged(
    fixture_name, request
):
    wikitext = request.getfixturevalue(fixture_name) + "\nText {{GER und mehr. }} }}"
    assert "infobox_braces_unbalanced" not in finding_ids(_check_wikitext(wikitext))


# ---------------------------------------------------------------------
# more than one infobox
# ---------------------------------------------------------------------

_SECOND_INFOBOX = "{{Infobox Leichtathlet\n| kurzname = Jana Muster\n| status = x\n}}"


@pytest.mark.parametrize("extra", [1, 2])
def test_multiple_infoboxes_are_flagged_once(bolt_wikitext, extra):
    article = bolt_wikitext + "\n'''Usain Bolt''' ist ein Sprinter.\n"
    findings = _check_wikitext(article + extra * _SECOND_INFOBOX)
    finding = finding_by_id(findings, "infobox_multiple")
    assert finding.severity == "medium"
    assert finding.params == []
    assert finding.message == (
        f"The article contains {extra + 1} Infobox Leichtathlet templates instead "
        "of one."
    )
    # Everything else is as without the further infoboxes, whose invalid
    # status isn't reported.
    assert [f for f in findings if f is not finding] == _check_wikitext(article)


@pytest.mark.parametrize(
    "addition",
    [
        "",
        f"<!-- {_SECOND_INFOBOX} -->",
        f"<nowiki>{_SECOND_INFOBOX}</nowiki>",
        "{{Infobox Fußballspieler\n| kurzname = Usain Bolt\n}}",
    ],
)
def test_single_infobox_is_not_flagged_as_multiple(bolt_wikitext, addition):
    findings = _check_wikitext(bolt_wikitext + "\n" + addition)
    assert "infobox_multiple" not in finding_ids(findings)


@pytest.mark.parametrize(
    "wikitext",
    [
        # An extra "}}" ends the only infobox early.
        "{{Infobox Leichtathlet\n| nation = {{GER}}}}\n| verein = SC Halle\n}}",
        # The opening line is there twice, the first one never closed.
        "{{Infobox Leichtathlet\n" + _SECOND_INFOBOX,
        # The second infobox is never closed.
        _SECOND_INFOBOX + "\n{{Infobox Leichtathlet\n| kurzname = Heike Muster\n",
    ],
)
def test_broken_infobox_is_not_flagged_as_multiple(wikitext):
    ids = finding_ids(_check_wikitext(wikitext))
    assert "infobox_braces_unbalanced" in ids
    assert "infobox_multiple" not in ids


# ---------------------------------------------------------------------
# parameter names
# ---------------------------------------------------------------------


def _parameter_name_findings(params):
    return [f for f in check(params) if f.rule_id.startswith("parameter_")]


@pytest.mark.parametrize(
    ("name", "suggestion"),
    [
        ("medallien", "medaillen"),
        ("karierreende", "karriereende"),
        ("größe", "groesse"),  # umlauts are spelled out in the real name
        ("medaillenspiegl", "Medaillenspiegel"),  # wrong case and a typo
    ],
)
def test_misspelled_parameter_name_is_flagged_with_a_hint(name, suggestion):
    [finding] = _parameter_name_findings({"status": "z", name: "2012"})
    assert finding.rule_id == "parameter_unknown"
    assert finding.severity == "medium"
    assert finding.params == [name]
    assert finding.message == (
        f"The infobox has no parameter named '{name}'. Did you mean '{suggestion}'?"
    )


@pytest.mark.parametrize(
    "name",
    [
        "website",
        "karrierebeginn",  # shares a word with karriereende, but is no typo of it
        "2008",  # a stray "|2008 = ...", not an unnamed value
    ],
)
def test_unknown_parameter_name_without_similar_name_has_no_hint(name):
    [finding] = _parameter_name_findings({name: "2004"})
    assert finding.rule_id == "parameter_unknown"
    assert finding.message == f"The infobox has no parameter named '{name}'."


@pytest.mark.parametrize(
    ("name", "correct"),
    [
        ("Status", "status"),
        ("GEBURTSTAG", "geburtstag"),
        ("medaillenspiegel", "Medaillenspiegel"),
    ],
)
def test_parameter_name_in_wrong_case_is_flagged(name, correct):
    [finding] = _parameter_name_findings({name: "1. Mai 1990"})
    assert finding.rule_id == "parameter_wrong_case"
    assert finding.severity == "high"
    assert finding.params == [name]
    assert f"'{name}'" in finding.message
    assert f"must be written '{correct}'" in finding.message


@pytest.mark.parametrize(
    ("wikitext", "names", "quoted"),
    [
        ("|status=a|[[Berlin]]", ["1"], ["[[Berlin]]"]),
        # The first unnamed value is empty and thus ignored; the second
        # one keeps its number.
        ("|status=a||LG Nord Berlin", ["2"], ["LG Nord Berlin"]),
        # A line break in the value, and a value too long to quote.
        ("|Berlin<br />\nLeipzig", ["1"], ["Berlin<br /> Leipzig"]),
        ("|" + 61 * "x", ["1"], [60 * "x" + "..."]),
        ("|" + 60 * "x", ["1"], [60 * "x"]),
        ("|Berlin|Leipzig", ["1", "2"], ["Berlin", "Leipzig"]),
    ],
)
def test_value_without_a_name_is_reported_as_such(wikitext, names, quoted):
    params = parse.parse_infobox_params(f"{{{{Infobox Leichtathlet{wikitext}}}}}")
    findings = _parameter_name_findings(params)
    assert {f.rule_id for f in findings} == {"parameter_unknown"}
    assert [f.params for f in findings] == [[name] for name in names]
    assert [f.message for f in findings] == [
        f"The value '{value}' is given without a parameter name "
        "(expected '| name = value')."
        for value in quoted
    ]


def test_every_documented_parameter_name_no_finding():
    # The names in the template's TemplateData, plus "ß" (see README).
    names = [
        "kurzname",
        "langname",
        "bild",
        "bildbeschreibung",
        "nation",
        "geburtstag",
        "geburtsort",
        "geburtsland",
        "groesse",
        "gewicht",
        "beruf",
        "sterbedatum",
        "sterbeort",
        "sterbeland",
        "disziplin",
        "bestleistung",
        "verein",
        "trainer",
        "nationalkader",
        "status",
        "karriereende",
        "Medaillenspiegel",
        "medaillen",
        "update",
        "ß",
    ]
    assert _parameter_name_findings(dict.fromkeys(names, "x")) == []


def test_unknown_and_wrong_case_parameters_without_value_no_finding():
    params = parse.parse_infobox_params(
        "{{Infobox Leichtathlet|status=a|website=|Trainer= <!-- offen -->|}}"
    )
    assert _parameter_name_findings(params) == []


def _duplicate_findings(arguments):
    infobox = parse.parse_infobox(f"{{{{Infobox Leichtathlet\n{arguments}\n}}}}")
    assert infobox.params is not None
    ctx = rules.Context(params=infobox.params, today=TODAY, infobox=infobox)
    return [f for f in rules.run_checks(ctx) if f.rule_id == "parameter_duplicated"]


@pytest.mark.parametrize(
    ("arguments", "used", "lost"),
    [
        ("| verein = SC Halle\n| verein = USC Mainz", "'USC Mainz'", "'SC Halle'"),
        ("| verein = SC Halle\n| verein = <!-- ? -->", "which is empty", "'SC Halle'"),
        # Every lost value is named once, without the empty one and the
        # one that is used in the end.
        (
            "| verein = USC Mainz\n| verein = SC Halle\n| verein =\n"
            "| verein = [[LG Nord Berlin]]\n| verein = SC Halle\n| verein = USC Mainz",
            "'USC Mainz'",
            "'SC Halle', '[[LG Nord Berlin]]'",
        ),
        # Too long to quote in full.
        (
            f"| verein = {61 * 'x'}\n| verein = {61 * 'y'}",
            f"'{60 * 'y'}...'",
            f"'{60 * 'x'}...'",
        ),
    ],
)
def test_parameter_set_twice_is_flagged_if_a_value_is_lost(arguments, used, lost):
    [finding] = _duplicate_findings(arguments)
    assert finding.severity == "medium"
    assert finding.params == ["verein"]
    assert finding.message == (
        "The parameter 'verein' is set more than once with different values. "
        f"Only the last one counts, {used}; lost: {lost}."
    )
    assert finding.note is None


def test_each_duplicated_parameter_gets_its_own_finding():
    findings = _duplicate_findings(
        "| status = a\n| verein = SC Halle\n| status = z\n| verein = USC Mainz"
    )
    assert [f.params for f in findings] == [["status"], ["verein"]]


def test_unnamed_value_colliding_with_a_numbered_parameter_is_explained():
    [finding] = _duplicate_findings("| status = z | SC Halle | 1 = USC Mainz")
    assert finding.params == ["1"]
    assert "lost: 'SC Halle'" in finding.message
    assert "without a parameter name" in finding.note


@pytest.mark.parametrize(
    "arguments",
    [
        "| verein = SC Halle\n| verein = SC Halle <!-- bis 1990 -->",
        "| sterbedatum =\n| sterbedatum =",
        "| verein =\n| verein = SC Halle",
        # Two different parameters: names are case-sensitive.
        "| verein = SC Halle\n| Verein = USC Mainz",
        "| status = z | SC Halle | USC Mainz",
    ],
)
def test_repeated_parameter_without_a_lost_value_no_finding(arguments):
    assert _duplicate_findings(arguments) == []


def test_duplicated_parameters_are_not_checked_without_the_raw_infobox():
    assert "parameter_duplicated" not in finding_ids(check({"verein": "USC Mainz"}))


# ---------------------------------------------------------------------
# nation
# ---------------------------------------------------------------------


def test_nation_nonstandard_format_is_flagged():
    params = {"nation": "Philippinen"}
    findings = check(params)
    assert "nation_nonstandard_format" in finding_ids(findings)
    assert finding_by_id(findings, "nation_nonstandard_format").note is None


def test_nation_unknown_code_is_flagged():
    params = {"nation": "{{ZZZ}}"}
    findings = check(params, nation_exists={"Vorlage:ZZZ": False})
    assert "nation_code_unknown" in finding_ids(findings)
    finding = finding_by_id(findings, "nation_code_unknown")
    assert finding.severity == "high"
    assert "flag/country name" not in finding.message
    assert "flag/country name" in finding.note


def test_nation_known_templated_code_real_bolt_no_finding(bolt_params):
    findings = check(bolt_params, nation_exists={"Vorlage:JAM": True})
    ids = finding_ids(findings)
    assert "nation_nonstandard_format" not in ids
    assert "nation_code_unknown" not in ids


def test_nation_bare_iso_code_real_mihambo_no_finding(mihambo_params):
    # 'DEU' is a bare ISO-3166-1 code -- the documented form, even
    # though real articles more commonly use a {{XXX}} flag template.
    findings = check(mihambo_params, nation_exists={"Vorlage:DEU": True})
    ids = finding_ids(findings)
    assert "nation_nonstandard_format" not in ids
    assert "nation_code_unknown" not in ids


def test_nation_multiple_templates_real_drechsler_no_finding(drechsler_params):
    # Athlete who changed national teams (GDR -> DEU) -- both codes
    # must be recognized without flagging the field as nonstandard.
    findings = check(
        drechsler_params,
        nation_exists={"Vorlage:GDR": True, "Vorlage:DEU": True},
    )
    ids = finding_ids(findings)
    assert "nation_nonstandard_format" not in ids
    assert "nation_code_unknown" not in ids


@pytest.mark.parametrize("nation", ["{{ger}}", "ger", "{{Ger}}"])
def test_nation_code_wrong_case_is_flagged(nation):
    code = nation.strip("{}")
    findings = check(
        {"nation": nation},
        nation_exists={f"Vorlage:{code}": False, "Vorlage:GER": True},
    )
    assert finding_ids(findings) == {"nation_code_wrong_case"}
    finding = finding_by_id(findings, "nation_code_wrong_case")
    assert finding.severity == "high"
    assert finding.params == ["nation"]


@pytest.mark.parametrize(
    ("nation", "suggestion"),
    [
        ("{{ger}}", "change 'ger' to 'GER'"),
        ("{{Ger}}", "change 'Ger' to 'GER'"),
        ("ger", "change 'ger' to 'GER'"),
    ],
)
def test_nation_wrong_case_suggestion_names_the_code_to_change(nation, suggestion):
    code = nation.strip("{}")
    findings = check(
        {"nation": nation},
        nation_exists={f"Vorlage:{code}": False, "Vorlage:GER": True},
    )
    assert suggestion in finding_by_id(findings, "nation_code_wrong_case").message


def test_nation_wrong_case_message_keeps_template_arguments():
    # Regression test: '{{ger|1990}}' was told to "write '{{GER}}'
    # instead", which drops the '|1990' argument when pasted.
    findings = check(
        {"nation": "{{ger|1990}}"},
        nation_exists={"Vorlage:ger": False, "Vorlage:GER": True},
    )
    message = finding_by_id(findings, "nation_code_wrong_case").message
    assert "change 'ger' to 'GER'" in message
    assert "{{GER}}" not in message


def test_nation_lowercase_code_unknown_in_any_case_is_flagged_as_unknown():
    findings = check(
        {"nation": "{{zzz}}"},
        nation_exists={"Vorlage:zzz": False, "Vorlage:ZZZ": False},
    )
    assert finding_ids(findings) == {"nation_code_unknown"}


def test_nation_lowercase_code_existing_as_written_no_finding():
    findings = check({"nation": "{{ger}}"}, nation_exists={"Vorlage:ger": True})
    assert findings == []


def test_nation_wrong_case_only_flags_the_affected_code():
    findings = check(
        {"nation": "{{GDR}}<br />{{ger}}"},
        nation_exists={"Vorlage:GDR": True, "Vorlage:ger": False, "Vorlage:GER": True},
    )
    assert [f.rule_id for f in findings] == ["nation_code_wrong_case"]


def test_nation_mixed_case_bare_value_is_plain_text():
    findings = check({"nation": "Peru"}, nation_exists={})
    assert finding_ids(findings) == {"nation_nonstandard_format"}


@pytest.mark.parametrize("nation", ["ohne", "frei"])
def test_nation_lowercase_plain_text_is_nonstandard_not_unknown(nation):
    # Short lowercase plain text only counts as a nation code if its
    # uppercase template exists; otherwise it stays a low format hint
    # rather than a high nation_code_unknown.
    findings = check(
        {"nation": nation},
        nation_exists={
            f"Vorlage:{nation}": False,
            f"Vorlage:{nation.upper()}": False,
        },
    )
    assert finding_ids(findings) == {"nation_nonstandard_format"}
    assert finding_by_id(findings, "nation_nonstandard_format").severity == "low"


def test_nation_lowercase_plain_text_without_lookup_is_nonstandard():
    findings = check({"nation": "ohne"}, nation_exists=None)
    assert finding_ids(findings) == {"nation_nonstandard_format"}


def test_nation_lowercase_bare_code_with_existing_uppercase_is_wrong_case():
    findings = check(
        {"nation": "ger"},
        nation_exists={"Vorlage:ger": False, "Vorlage:GER": True},
    )
    assert finding_ids(findings) == {"nation_code_wrong_case"}


@pytest.mark.parametrize("uppercase_exists", [True, False])
def test_nation_lowercase_bare_code_existing_as_written_no_finding(uppercase_exists):
    # 'usa' resolves to the existing 'Vorlage:Usa', so it renders fine and
    # is neither plain text nor a wrongly cased code -- like '{{Ger}}'
    # when 'Vorlage:Ger' exists.
    findings = check(
        {"nation": "usa"},
        nation_exists={"Vorlage:usa": True, "Vorlage:USA": uppercase_exists},
    )
    assert findings == []


def test_nation_lowercase_template_call_unknown_stays_unknown():
    # Only bare values fall back to plain text; a {{...}} call is a code.
    findings = check(
        {"nation": "{{ohne}}"},
        nation_exists={"Vorlage:ohne": False, "Vorlage:OHNE": False},
    )
    assert finding_ids(findings) == {"nation_code_unknown"}


@pytest.mark.parametrize("nation", ["{{lc:GER}}", "{{ucfirst:ger}}", "{{#if:x|GER}}"])
def test_nation_parser_function_is_not_looked_up_or_flagged(nation):
    # Parser functions/magic words render fine but have no Vorlage: page;
    # looking them up used to report them as unknown nation codes.
    assert rules.nation_codes_to_check(nation) == []
    findings = check(
        {"nation": nation},
        nation_exists={"Vorlage:Lc:GER": False, "Vorlage:LC:GER": False},
    )
    assert findings == []


def test_nation_parser_function_next_to_a_code_checks_only_the_code():
    assert rules.nation_codes_to_check("{{GDR}}<br />{{lc:GER}}") == ["GDR"]


_NATION_CITATION = (
    "<ref>{{Internetquele |url=https://worldathletics.org/athletes/kenya/"
    "eliud-kipchoge-14208194 |titel=Eliud Kipchoge, Profil |abruf=2019-05-03}}</ref>"
)


@pytest.mark.parametrize(
    "nation",
    [
        # A typo'd citation template, which doesn't exist either.
        "{{KEN}}" + _NATION_CITATION,
        "{{KEN}}{{FN|1}}",
    ],
)
def test_nation_templates_in_footnotes_are_not_codes(nation):
    assert rules.nation_codes_to_check(nation) == ["KEN"]
    findings = check(
        {"nation": nation},
        nation_exists={
            "Vorlage:KEN": True,
            "Vorlage:Internetquele": False,
            "Vorlage:INTERNETQUELE": False,
            "Vorlage:FN": True,
        },
    )
    assert findings == []


def test_nation_code_with_footnote_names_the_footnote():
    nation = "KEN<ref>DLV</ref>"
    assert rules.nation_codes_to_check(nation) == ["KEN"]
    findings = check({"nation": nation}, nation_exists={"Vorlage:KEN": True})
    assert finding_ids(findings) == {"nation_nonstandard_format"}
    finding = finding_by_id(findings, "nation_nonstandard_format")
    assert finding.severity == "low"
    assert finding.message == (
        "nation='KEN<ref>DLV</ref>' -- 'KEN' is a valid code, but the footnote "
        "after it keeps the infobox from recognizing it: move the footnote out "
        "of the field."
    )
    assert "footnote included" in finding.note


@pytest.mark.parametrize(
    ("nation", "nation_exists"),
    [
        ("Kenia" + _NATION_CITATION, {}),
        ("[[Kenia|KEN]]<ref>DLV</ref>", {"Vorlage:KEN": True}),
        ("KNE<ref>DLV</ref>", {"Vorlage:KNE": False}),
        ("ken<ref>DLV</ref>", {"Vorlage:ken": False, "Vorlage:KEN": True}),
        # Lookup skipped or without an answer: the code may be wrong.
        ("KEN<ref>DLV</ref>", None),
        ("KEN<ref>DLV</ref>", {}),
    ],
)
def test_nation_not_known_to_be_valid_without_footnote_keeps_the_usual_message(
    nation, nation_exists
):
    findings = check({"nation": nation}, nation_exists=nation_exists)
    assert finding_ids(findings) == {"nation_nonstandard_format"}
    finding = finding_by_id(findings, "nation_nonstandard_format")
    assert "it's plain text or a wikilink" in finding.message
    assert finding.note is None


@pytest.mark.parametrize(
    ("codes", "expected"),
    [
        (["GER"], ["Vorlage:GER"]),
        (["ger"], ["Vorlage:ger", "Vorlage:GER"]),
        (["GDR", "Ger"], ["Vorlage:GDR", "Vorlage:Ger", "Vorlage:GER"]),
        (["frg-1949"], ["Vorlage:frg-1949", "Vorlage:FRG-1949"]),
    ],
)
def test_nation_template_titles_adds_uppercase_spelling(codes, expected):
    assert rules.nation_template_titles(codes) == expected


# ---------------------------------------------------------------------
# disziplin
# ---------------------------------------------------------------------


def test_discipline_link_unknown_is_flagged():
    params = {"disziplin": "Bogenschiessen"}
    findings = check(params, discipline_exists={"Bogenschiessen": False})
    assert "discipline_link_unknown" in finding_ids(findings)
    finding = finding_by_id(findings, "discipline_link_unknown")
    assert finding.severity == "medium"
    assert "typo" not in finding.message
    assert finding.note == "Possibly a typo."


def test_discipline_known_bare_value_no_finding():
    params = {"disziplin": "Weitsprung"}
    findings = check(params, discipline_exists={"Weitsprung": True})
    assert "discipline_link_unknown" not in finding_ids(findings)


def test_discipline_lowercase_first_letter_is_looked_up_as_written():
    # fetch.templates_exist keys its answer by the requested spelling
    # ('weitsprung'), even though Wikipedia resolves it to 'Weitsprung'.
    params = {"disziplin": "weitsprung"}
    findings = check(params, discipline_exists={"weitsprung": True})
    assert "discipline_link_unknown" not in finding_ids(findings)
    findings = check(params, discipline_exists={"weitsprung": False})
    assert "discipline_link_unknown" in finding_ids(findings)


@pytest.mark.parametrize(
    "disziplin",
    ["Weitsprung<ref>DLV</ref>", "Weitsprung<ref>[[Deutscher Meister]] 2019</ref>"],
)
def test_discipline_with_footnote_names_the_footnote(disziplin):
    assert rules.discipline_candidate(disziplin) == "Weitsprung"
    findings = check({"disziplin": disziplin}, discipline_exists={"Weitsprung": True})
    assert finding_ids(findings) == {"discipline_link_unknown"}
    finding = finding_by_id(findings, "discipline_link_unknown")
    assert finding.severity == "medium"
    assert finding.message == (
        f"disziplin='{disziplin}' -- the article 'Weitsprung' exists, but the "
        "footnote after it keeps the infobox from linking it: move the footnote "
        "out of the field."
    )
    assert "footnote included" in finding.note


def test_discipline_unknown_without_the_footnote_keeps_the_usual_message():
    findings = check(
        {"disziplin": "Bogenschiessen<ref>DLV</ref>"},
        discipline_exists={"Bogenschiessen": False},
    )
    finding = finding_by_id(findings, "discipline_link_unknown")
    assert "does not match an existing article" in finding.message
    assert finding.note == "Possibly a typo."


@pytest.mark.parametrize(
    ("disziplin", "discipline_exists"),
    [
        ("[[Weitsprung]]<ref>DLV</ref>", {"Weitsprung": True}),
        # No answer from the lookup.
        ("Weitsprung<ref>DLV</ref>", {}),
        ("Weitsprung<ref>DLV</ref>", None),
    ],
)
def test_discipline_with_footnote_linked_or_unchecked_no_finding(
    disziplin, discipline_exists
):
    assert check({"disziplin": disziplin}, discipline_exists=discipline_exists) == []


def test_discipline_already_wikilinked_real_bolt_skips_check(bolt_params):
    # Bolt's disziplin already contains hand-written [[...]] links, so
    # the auto-link existence check doesn't apply at all -- even with
    # an existence map that would otherwise flag it.
    findings = check(bolt_params, discipline_exists={})
    assert "discipline_link_unknown" not in finding_ids(findings)


# ---------------------------------------------------------------------
# medaillen / Medaillenspiegel
# ---------------------------------------------------------------------


def test_medal_count_mismatch_is_flagged():
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Weltmeisterschaften"
            "|Gold|2019 Doha|100 m|Gold|2021 Berlin|100 m}}"
        ),
        "Medaillenspiegel": "{{Medaillenspiegel|Weltmeisterschaften|3|0|0}}",
    }
    findings = check(params)
    assert "medal_count_mismatch" in finding_ids(findings)


@pytest.mark.parametrize(
    ("entries", "expected_ids"),
    [
        # Two bronze medals listed, but the short call shows 0 bronze.
        (
            "|Gold|2012 London|100 m|Bronze|2016 Rio|100 m|Bronze|2020 Tokio|100 m",
            {"medal_count_mismatch"},
        ),
        # Near miss: only the gold medal listed, so the omitted bronze
        # count (shown as 0) agrees and nothing is flagged.
        ("|Gold|2012 London|100 m", set()),
    ],
)
def test_medal_count_mismatch_compares_omitted_bronze_to_zero(
    entries: str, expected_ids: set[str]
) -> None:
    params = {
        "medaillen": f"{{{{Medaillen Sommersport|Wo=Olympische Spiele{entries}}}}}",
        "Medaillenspiegel": "{{Medaillenspiegel|Olympische Spiele|1|0}}",
    }
    findings = check(params)
    assert finding_ids(findings) == expected_ids
    if expected_ids:
        message = finding_by_id(findings, "medal_count_mismatch").message
        assert "bronze 2 vs. 0" in message


@pytest.mark.parametrize(
    ("totals", "flagged"),
    [
        # Only the senior medal is counted.
        ("0|1|0", False),
        # All medals are counted.
        ("2|1|1", False),
        # Neither with nor without the junior medals.
        ("1|1|0", True),
        ("0|0|0", True),
        # Gold only matches with the junior medals, bronze only without.
        ("2|1|0", True),
    ],
)
def test_medal_count_mismatch_accepts_totals_without_junior_medals(totals, flagged):
    # Form of a real entry (Binnaz Uslu), with a junior bronze added.
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Crosslauf-Europameisterschaften"
            "|Gold|Heringsdorf 2004|U20-Einzel|Bronze|Heringsdorf 2004|U20-Team"
            "|Gold|San Giorgio su Legnano 2006|U23-Einzel"
            "|Silber|Albufeira 2010|Einzel}}"
        ),
        "Medaillenspiegel": (
            f"{{{{Medaillenspiegel|Crosslauf-Europameisterschaften|{totals}}}}}"
        ),
    }
    assert ("medal_count_mismatch" in finding_ids(check(params))) is flagged


def test_medal_count_mismatch_accepts_zero_totals_if_all_medals_are_junior_ones():
    # Form of a real entry (Miliza Mirtschewa).
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Crosslauf-Europameisterschaften"
            "|Silber|Samokow 2014|U23-Einzel}}"
        ),
        "Medaillenspiegel": (
            "{{Medaillenspiegel|Crosslauf-Europameisterschaften|0|0|0}}"
        ),
    }
    assert "medal_count_mismatch" not in finding_ids(check(params))


@pytest.mark.parametrize(
    ("entries", "totals"),
    [
        # Each medal needs an entry of its own.
        ("|Gold|Doha 2019|100 und 200 m", "2|0|0"),
        # The footnote breaks the template's display of the color.
        ("|Bronze<ref>Nachgerückt</ref>|Doha 2019|100 m", "0|0|1"),
    ],
)
def test_medal_count_mismatch_flags_malformed_medal_entries(entries, totals):
    params = {
        "medaillen": f"{{{{Medaillen Sommersport|Wo=Weltmeisterschaften{entries}}}}}",
        "Medaillenspiegel": f"{{{{Medaillenspiegel|Weltmeisterschaften|{totals}}}}}",
    }
    assert "medal_count_mismatch" in finding_ids(check(params))


def test_medal_count_mismatch_huge_digit_run_does_not_crash():
    # Python 3.11+'s int() refuses digit runs beyond a fixed length
    # (sys.get_int_max_str_digits(), 4300 by default) and raises
    # ValueError instead of converting. A hostile or corrupted
    # Medaillenspiegel gold count like this must be treated as not a
    # number, not crash run_all_checks -- it's reported as such and left
    # out of the count comparison.
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Weltmeisterschaften|Gold|2019 Doha|100 m}}"
        ),
        "Medaillenspiegel": (
            "{{Medaillenspiegel|Weltmeisterschaften|" + "9" * 5000 + "|0|0}}"
        ),
    }
    findings = check(params)
    assert "medal_total_not_a_number" in finding_ids(findings)
    assert "medal_count_mismatch" not in finding_ids(findings)


def _medal_findings(spiegel, rule_id):
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Weltmeisterschaften"
            "|Gold|2019 Doha|100 m|Gold|2021 Berlin|100 m}}"
        ),
        "Medaillenspiegel": spiegel,
    }
    return [f for f in check(params) if f.rule_id == rule_id]


def _medal_mismatch_messages(spiegel):
    return [f.message for f in _medal_findings(spiegel, "medal_count_mismatch")]


def _not_a_number_findings(spiegel):
    return _medal_findings(spiegel, "medal_total_not_a_number")


def test_medal_count_mismatch_plain_number_message_unchanged():
    messages = _medal_mismatch_messages(
        "{{Medaillenspiegel|Weltmeisterschaften|3|0|0}}"
    )
    assert messages == [
        "'Weltmeisterschaften': medal count mismatch between 'medaillen' and "
        "'Medaillenspiegel' (gold 2 vs. 3, individual medals listed vs. "
        "declared total)."
    ]


def test_medal_total_not_a_number_free_text():
    # Regression test for #27: used to give a high mismatch "gold 2 vs. 0".
    spiegel = "{{Medaillenspiegel|Weltmeisterschaften|viele|0|0}}"
    findings = _not_a_number_findings(spiegel)
    assert [(f.severity, f.message, f.params) for f in findings] == [
        (
            rules.LOW,
            "Gold total 'viele' in 'Weltmeisterschaften' is not a number.",
            ["Medaillenspiegel"],
        )
    ]
    assert _medal_mismatch_messages(spiegel) == []


def test_medal_total_not_a_number_other_colors_still_compared():
    spiegel = "{{Medaillenspiegel|Weltmeisterschaften|viele|1|0}}"
    assert len(_not_a_number_findings(spiegel)) == 1
    messages = _medal_mismatch_messages(spiegel)
    assert len(messages) == 1
    assert "silber 0 vs. 1" in messages[0]
    assert "gold" not in messages[0]


def test_medal_total_not_a_number_without_medaillen():
    # Reported for every competition, even one 'medaillen' doesn't list.
    findings = check(
        {"Medaillenspiegel": "{{Medaillenspiegel|Olympische Spiele|1|{{?}}|0}}"}
    )
    assert [f.message for f in findings if f.rule_id == "medal_total_not_a_number"] == [
        "Silber total '{{?}}' in 'Olympische Spiele' is not a number."
    ]


def test_medal_total_not_a_number_plain_numbers_not_flagged(bolt_params):
    assert "medal_total_not_a_number" not in finding_ids(check(bolt_params))


@pytest.mark.parametrize(
    "gold",
    [
        "2<ref>Quelle</ref>",
        "2<!-- Stand 2021 -->",
        "<small>2</small>",
        "[[Leichtathletik-Weltmeisterschaften|2]]",
        "{{formatnum:2}}",
        # Regression: an annotated matching total isn't a mismatch.
        "2 (+1)",
        "2*",
        "2<small>(+1 Staffel)</small>",
        # Review regressions: nested formatnum, struck-out old count.
        "<small>{{formatnum:2}}</small>",
        "<s>1</s> 2",
        "<del>3</del>2",
    ],
)
def test_medal_count_mismatch_number_in_markup_matches(gold):
    spiegel = f"{{{{Medaillenspiegel|Weltmeisterschaften|{gold}|0|0}}}}"
    assert _medal_mismatch_messages(spiegel) == []
    assert _not_a_number_findings(spiegel) == []


def test_medal_count_mismatch_annotated_total_mismatch_is_numeric():
    messages = _medal_mismatch_messages(
        "{{Medaillenspiegel|Weltmeisterschaften|3 (+1)|0|0}}"
    )
    assert len(messages) == 1
    assert "gold 2 vs. 3," in messages[0]
    assert "not a number" not in messages[0]


@pytest.mark.parametrize("silber", ["{{?}}", "{{k.A.}}", "<!-- unbekannt -->"])
def test_medal_total_placeholder_with_matching_counts_is_only_low(silber):
    # Review regression: a placeholder used to give a HIGH mismatch even
    # though every numeric count matches.
    spiegel = f"{{{{Medaillenspiegel|Weltmeisterschaften|2|{silber}|0}}}}"
    assert _medal_mismatch_messages(spiegel) == []
    findings = _not_a_number_findings(spiegel)
    assert [(f.severity, f.message) for f in findings] == [
        (
            rules.LOW,
            f"Silber total '{silber}' in 'Weltmeisterschaften' is not a number.",
        )
    ]


@pytest.mark.parametrize(
    "silber",
    [
        "",
        "-",
        "–",
        "{{0}}",
        # Review regressions: dashes and blanks in markup or entities.
        "&ndash;",
        "&mdash;",
        "–<ref>Quelle</ref>",
        "''–''",
        "<small>-</small>",
        "&nbsp;",
        "<ref>Quelle</ref>",
        # Review 4 regressions: dash with comment/template around it,
        # nested refs, and other Unicode dashes.
        "–<!-- keine -->",
        "{{nowrap|–}}",
        "{{center|-}}",
        "<small>-<ref>{{World Athletics|id=123}}</ref></small>",
        "<small><ref>{{World Athletics|id=123}}</ref></small>",
        "−",
        "‒",
        "‐",
        "‑",
        # Review 5 regressions: not an "unknown" marker.
        "<!-- Stand 2019 -->",
        "<!-- bitte aktualisieren -->",
        "{{nbsp}}",
        "{{–}}",
    ],
)
def test_medal_count_mismatch_empty_or_dash_counts_as_zero(silber):
    spiegel = f"{{{{Medaillenspiegel|Weltmeisterschaften|2|{silber}|0}}}}"
    assert _medal_mismatch_messages(spiegel) == []
    assert _not_a_number_findings(spiegel) == []


@pytest.mark.parametrize(
    "gold",
    ["<!-- Stand 2019 -->", "<!-- bitte aktualisieren -->", "{{nbsp}}", "{{–}}"],
)
def test_medal_count_mismatch_empty_count_without_marker_is_compared(gold):
    # Review 5: such a count is an empty 0, compared like any other.
    spiegel = f"{{{{Medaillenspiegel|Weltmeisterschaften|{gold}|0|0}}}}"
    messages = _medal_mismatch_messages(spiegel)
    assert len(messages) == 1
    assert "gold 2 vs. 0" in messages[0]
    assert _not_a_number_findings(spiegel) == []


def test_medal_counts_real_bolt_consistent_no_mismatch(bolt_params):
    findings = check(bolt_params)
    assert "medal_count_mismatch" not in finding_ids(findings)


def test_medal_counts_real_drechsler_consistent_no_mismatch(drechsler_params):
    findings = check(drechsler_params)
    assert "medal_count_mismatch" not in finding_ids(findings)


def test_medal_year_before_birth_is_flagged():
    params = {
        "geburtstag": "2000-01-01",
        "medaillen": "{{Medaillen Sommersport|Gold|1995 Testort|100 m}}",
    }
    assert "medal_before_birth" in finding_ids(check(params))


def test_medal_implausibly_young_is_flagged():
    params = {
        "geburtstag": "2000-01-01",
        "medaillen": "{{Medaillen Sommersport|Gold|2008 Testort|100 m}}",
    }
    findings = check(params)
    assert "medal_implausibly_young" in finding_ids(findings)
    assert finding_by_id(findings, "medal_implausibly_young").severity == "low"


@pytest.mark.parametrize("year", ["2105", "1799", "1023"])
def test_implausible_medal_year_is_flagged(year):
    # Issue #24: a typo'd medal year is reported as such, instead of
    # being silently dropped or compared with the birth date (a "1023"
    # used to show up as medal_before_birth).
    params = {
        "geburtstag": "2000-01-01",
        "medaillen": f"{{{{Medaillen Sommersport|Gold|{year} Testort|100 m}}}}",
    }
    findings = check(params)
    assert finding_ids(findings) == {"medal_year_implausible"}
    finding = finding_by_id(findings, "medal_year_implausible")
    assert finding.severity == "medium"
    assert finding.params == ["medaillen"]
    assert finding.message == (
        f"Medal entry year {year} is not a plausible year (expected 1800-2099)."
    )


def test_implausible_medal_year_not_hidden_by_ref_template():
    # The #tag:ref's access date 2015 used to count as the entry's
    # plausible year, hiding the 2105 typo.
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Gold|2105 Doha"
            "{{#tag:ref|Ergebnisliste, abgerufen am 2. März 2015}}|100 m}}"
        )
    }
    finding = finding_by_id(check(params), "medal_year_implausible")
    assert "2105" in finding.message
    assert "2015" not in finding.message


def test_several_implausible_medal_years_in_one_finding():
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Gold|2105 Doha|100 m|Silber|Rom 1799|200 m}}"
        )
    }
    findings = check(params)
    assert [f.rule_id for f in findings] == ["medal_year_implausible"]
    assert findings[0].message.startswith("Medal entry years 2105, 1799 are not")


def test_medal_link_year_mismatch_is_flagged():
    # real: Sara Simeoni
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Halleneuropameisterschaften|Gold"
            "|[[Leichtathletik-Halleneuropameisterschaften 1977|San Sebastian 1978]]"
            "|1,92&nbsp;m}}"
        )
    }
    findings = check(params)
    assert finding_ids(findings) == {"medal_link_year_mismatch"}
    finding = finding_by_id(findings, "medal_link_year_mismatch")
    assert finding.severity == "medium"
    assert finding.params == ["medaillen"]
    assert finding.message == (
        "Medal entry 'Gold | San Sebastian 1978 | 1,92 m' shows 1978 but links to "
        "'Leichtathletik-Halleneuropameisterschaften 1977' (1977)."
    )


def test_several_medal_link_year_mismatches_in_one_finding():
    # The matching entry in between must not be listed.
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=EM"
            "|Gold|[[Leichtathletik-Europameisterschaften 1980|Prag 1978]]|100 m"
            "|Gold|[[Leichtathletik-Europameisterschaften 1982|Athen 1982]]|100 m}}\n"
            "{{Medaillen Sommersport|Wo=Olympia"
            "|Silber|[[Olympische Sommerspiele 1996|Sydney 2000]]|200 m}}"
        )
    }
    findings = check(params)
    assert [f.rule_id for f in findings] == ["medal_link_year_mismatch"]
    assert findings[0].message == (
        "2 medal entries link to another year than they show: "
        "'Gold | Prag 1978 | 100 m' shows 1978 but links to "
        "'Leichtathletik-Europameisterschaften 1980' (1980); "
        "'Silber | Sydney 2000 | 200 m' shows 2000 but links to "
        "'Olympische Sommerspiele 1996' (1996)."
    )


def test_medal_links_real_bolt_match_no_finding(bolt_params):
    assert "medal_link_year_mismatch" not in finding_ids(check(bolt_params))


def test_medal_link_year_mismatch_flag_template_is_flagged():
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Olympische Spiele|Silber"
            "|{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}|4 × 100 m}}"
        )
    }
    findings = check(params)
    assert finding_ids(findings) == {"medal_link_year_mismatch"}
    finding = finding_by_id(findings, "medal_link_year_mismatch")
    assert finding.severity == "medium"
    assert finding.params == ["medaillen"]
    assert finding.message == (
        "Medal entry 'Silber | 1977 Montreal | 4 × 100 m' shows 1977 but "
        "links to 'Olympische Sommerspiele 1976' (1976)."
    )


@pytest.mark.parametrize(
    "medaillen",
    [
        # real: Inge Helten
        (
            "{{Medaillen Sommersport|Wo=Olympische Spiele|Silber"
            "|{{CAN|Olympische Sommerspiele 1976|2=1976 Montreal}}|4 × 100 m}}"
        ),
        # real: Ute Hedicke
        (
            "{{Medaillen Sommersport|Wo=Deutsche Hallenmeisterschaften|Gold"
            "|{{DEU|Deutsche Leichtathletik-Hallenmeisterschaften 1976"
            "|2=1976 Dortmund}}|Weitsprung}}"
        ),
    ],
)
def test_medal_link_flag_template_matching_real_entries_no_finding(medaillen):
    assert "medal_link_year_mismatch" not in finding_ids(
        check({"medaillen": medaillen})
    )


@pytest.mark.parametrize(
    "tail,expected",
    [
        ("|Gold|Rom 1987", "Medal entry 'Gold | Rom 1987' has no discipline"),
        ("|Gold", "Medal entry 'Gold' has no year/place and no discipline"),
        ("|Gold|Rom 1987|", "Medal entry 'Gold | Rom 1987' has no discipline"),
        ("|Gold||100 m", "Medal entry 'Gold | 100 m' has no year/place"),
        (
            "|Gold|[[Leichtathletik-Team-Europameisterschaft 2010|2010 Bergen]]| ",
            "Medal entry 'Gold | 2010 Bergen' has no discipline",
        ),
    ],
)
def test_incomplete_medal_entry_is_flagged(tail, expected):
    # Issue #25: a truncated or partly empty medal entry used to be
    # silently dropped.
    params = {
        "medaillen": "{{Medaillen Sommersport|Wo=EM|Silber|2009 Berlin|200 m"
        + tail
        + "}}"
    }
    findings = check(params)
    assert finding_ids(findings) == {"medal_entry_incomplete"}
    finding = finding_by_id(findings, "medal_entry_incomplete")
    assert finding.severity == "medium"
    assert finding.params == ["medaillen"]
    assert finding.message == (f"{expected} (expected color, year/place, discipline).")


def test_several_incomplete_medal_entries_in_one_finding():
    params = {
        "medaillen": (
            "{{Medaillen Sommersport|Wo=Olympia|Gold|2008 Peking|100 m|Silber}}\n"
            "{{Medaillen Sommersport|Wo=WM|Bronze|Rom 1987}}"
        )
    }
    findings = check(params)
    assert [f.rule_id for f in findings] == ["medal_entry_incomplete"]
    assert findings[0].message == (
        "2 medal entries are incomplete: 'Silber' has no year/place and no "
        "discipline; 'Bronze | Rom 1987' has no discipline "
        "(expected color, year/place, discipline)."
    )


@pytest.mark.parametrize(
    "medaillen",
    [
        "{{Medaillen Sommersport|Wo=EM|Gold|2009 Berlin|200 m|}}",
        "{{Medaillen Sommersport|Kopf=Für {{GDR}}|Wo=EM|Gold|1980 Rom|100 m}}",
        "{{Medaillen Sommersport|Wo=EM|Platz 5|1975 Kattowitz|6,25 m}}",
    ],
)
def test_complete_medal_entries_not_flagged(medaillen):
    assert "medal_entry_incomplete" not in finding_ids(check({"medaillen": medaillen}))


def _check_medal_events(template_source, *wo_values):
    """The findings for one {{Medaillen Sommersport}} call per value, with
    the names known to the real template (excerpt)."""
    calls = (
        f"{{{{Medaillen Sommersport|Wo={wo}|Gold|Rom 1987|100 m}}}}" for wo in wo_values
    )
    ctx = rules.Context(
        params={"medaillen": "\n".join(calls)},
        today=TODAY,
        medal_aliases=parse.parse_medal_aliases(template_source),
    )
    return rules.run_checks(ctx)


def test_linked_medal_event_hiding_its_logo_is_flagged(medal_template_source):
    [finding] = _check_medal_events(
        medal_template_source,
        # real: Haile Gebrselassie
        "[[Leichtathletik-Afrikameisterschaften|Afrikameisterschaften]]",
    )
    assert finding.rule_id == "medal_event_link_without_logo"
    assert finding.severity == "low"
    assert finding.params == ["medaillen"]
    assert finding.message == (
        "A competition is shown without its logo because its name is linked. "
        "Use the plain name instead: 'Wo=[[Leichtathletik-Afrikameisterschaften|"
        "Afrikameisterschaften]]' -> 'Wo=Leichtathletik-Afrikameisterschaften'."
    )
    assert "text shown stays the same" in finding.note


def test_several_linked_medal_events_in_one_finding(medal_template_source):
    [finding] = _check_medal_events(
        medal_template_source,
        "[[Leichtathletik-Europameisterschaften|Europameisterschaften]]",
        "[[Leichtathletik-Asienmeisterschaften]]",  # no logo, so not listed
        # Known as "[[Olympische Spiele]]", but not with a label.
        "[[Olympische Spiele|Olympische Spiele]]",
    )
    assert finding.message == (
        "2 competitions are shown without their logo because their names are "
        "linked. Use the plain name instead: "
        "'Wo=[[Leichtathletik-Europameisterschaften|Europameisterschaften]]' -> "
        "'Wo=Leichtathletik-Europameisterschaften'; "
        "'Wo=[[Olympische Spiele|Olympische Spiele]]' -> 'Wo=Olympische Spiele'."
    )


@pytest.mark.parametrize(
    "wo",
    [
        "Leichtathletik-Afrikameisterschaften",
        # The template knows this linked form and shows the logo.
        "[[Olympische Spiele]]",
        # Known, but shown without a logo either way.
        "[[Leichtathletik-Asienmeisterschaften|Asienmeisterschaften]]",
        # The plain name would show another text.
        "[[Olympische Spiele|Olympische Zwischenspiele]]",  # real: Martin Sheridan
        # real: Roger Bannister
        "[[Commonwealth Games|British Empire and Commonwealth Games]]",
        # Not a known name, so there is nothing to suggest.
        "[[Balkanspiele]]",
        "Schweizer Meisterschaften",
        # Names are case-sensitive.
        "[[Commonwealth games]]",
    ],
)
def test_medal_event_without_a_fix_not_flagged(medal_template_source, wo):
    assert _check_medal_events(medal_template_source, wo) == []


def test_linked_medal_event_skipped_without_the_known_names():
    medaillen = "{{Medaillen Sommersport|Wo=[[World Games]]|Gold|2001 Akita|OL}}"
    assert check({"medaillen": medaillen}) == []


@pytest.mark.parametrize(
    "year_place",
    [
        "1800 Testort",
        "Testort 2008",
        "2099 Testort",
        "Winnipeg",
        "",
        "Doha&#160;2019",
        "Doha&nbsp;2019",
        "1.&#8211;3. Juli 2019",
        "4×100 m Rom 1987",
        "400-m-Hürden Rom 1987",
        "1500 m Rom 2019",
        "3000 m Hindernis Rom 2019",
        "4×400 m Staffel",
        "10.000 m Rom",
        '<span style="color:#808080">Doha</span> 2019',
        '<span style="width:100px">Rom</span>',
        "Rom {{0|00}}",
        # Never reported: not a 4-digit number (maintainer decision).
        "Rom 205",
        "20190",
        "20191 Rom",
        "9" * 5000,
        # Markup separates rather than glues digits.
        "2008<br />2012 Peking",
        "Doha 2019<sup>1</sup>",
        "Doha 2019{{FN|1}}",
        "{{nowrap|Rom {{0|000}}}}",
        "[[Datei:Flagge.svg|100px]] Rom",
        "10&#160;000 Rom",
        "100 mH Rom 2019",
        "2000 Metern Hindernis Rom 2019",
        "1500 Metres",
        "3000 <small> m</small> Hindernis Rom",
        "3000 {{nbsp}} m Hindernis Rom",
    ],
)
def test_plausible_or_missing_medal_year_not_flagged(year_place):
    params = {
        "medaillen": f"{{{{Medaillen Sommersport|Gold|{year_place}|100 m}}}}",
    }
    assert "medal_year_implausible" not in finding_ids(check(params))


def test_medal_year_rules_ignore_distance_that_looks_like_a_year():
    # "2000 m Hindernis" used to be read as the medal year 2000, which
    # made karriereende=2010 look fine although the medal is from 2019.
    params = {
        "karriereende": "2010",
        "medaillen": (
            "{{Medaillen Sommersport|Gold|2000 m Hindernis Rom 2019|2000 m Hindernis}}"
        ),
    }
    assert finding_ids(check(params)) == {"career_end_before_medal"}


def test_medal_year_rules_ignore_implausible_year():
    # The 2105 typo must neither be the latest medal (career end 2010
    # would look premature) nor the earliest (a "1023" would precede the
    # birth); only the plausible 2008 counts, which is fine.
    params = {
        "geburtstag": "1990-01-01",
        "karriereende": "2010",
        "medaillen": (
            "{{Medaillen Sommersport|Gold|2105 Peking|100 m"
            "|Gold|2008 Peking|200 m|Silber|1023 Rom|100 m}}"
        ),
    }
    assert finding_ids(check(params)) == {"medal_year_implausible"}


# real: Owen Ansah
_ANSAH_RELAY_MEDALS = (
    "{{Medaillen Sommersport | Wo = World Athletics Relays\n"
    "| Gold | [[World Athletics Relays 2021|Chorzów 2021]] | 4 × 200 m\n"
    "| Bronze | [[World Athletics Relays 2026|2026 Gaborone]] | 4 × 100 m }}"
)


def test_medal_year_in_future_is_flagged():
    findings = check({"medaillen": _ANSAH_RELAY_MEDALS}, today=date(2025, 8, 1))
    assert finding_ids(findings) == {"medal_year_in_future"}
    finding = finding_by_id(findings, "medal_year_in_future")
    assert finding.severity == "high"
    assert finding.params == ["medaillen"]
    assert finding.message == "Medal entry year 2026 is in the future."


def test_medal_year_current_year_no_finding():
    assert finding_ids(check({"medaillen": _ANSAH_RELAY_MEDALS})) == set()


def test_several_future_medal_years_in_one_finding():
    # Each year is named once; one after 2099 belongs to the other rule.
    entries = "|".join(
        f"Gold|{year} Peking|100 m" for year in (2042, 2008, 2031, 2042, 2099, 2100)
    )
    findings = check({"medaillen": f"{{{{Medaillen Sommersport|{entries}}}}}"})
    assert sorted(f.rule_id for f in findings) == [
        "medal_year_implausible",
        "medal_year_in_future",
    ]
    assert finding_by_id(findings, "medal_year_in_future").message == (
        "Medal entry years 2031, 2042, 2099 are in the future."
    )
    assert "year 2100 is" in finding_by_id(findings, "medal_year_implausible").message


@pytest.mark.parametrize(
    ("birth", "career_end", "other_year", "other_rule_ids"),
    [
        # Only the valid medal counts, and it's fine.
        ("1990-01-01", "2010", 2008, set()),
        # It still counts where it's wrong itself.
        ("1990-01-01", "2010", 2012, {"career_end_before_medal"}),
        ("1990-01-01", "2010", 1985, {"medal_before_birth"}),
        ("1990-01-01", "2010", 1996, {"medal_implausibly_young"}),
        # No valid medal at all; a 2027 one would make a child of 7.
        ("2020-01-01", "", 2027, set()),
    ],
)
def test_medal_year_rules_ignore_future_year(
    birth, career_end, other_year, other_rule_ids
):
    params = {
        "geburtstag": birth,
        **_career_end_and_medals(career_end, 2042, other_year),
    }
    assert finding_ids(check(params)) == {"medal_year_in_future"} | other_rule_ids


def test_medal_years_real_bolt_plausible_no_finding(bolt_params):
    findings = check(bolt_params)
    ids = finding_ids(findings)
    assert "medal_before_birth" not in ids
    assert "medal_implausibly_young" not in ids


def _career_end_and_medals(karriereende, *years):
    entries = "|".join(f"Gold|{year} Testort|100 m" for year in years)
    return {
        "karriereende": karriereende,
        "medaillen": f"{{{{Medaillen Sommersport|{entries}}}}}",
    }


def test_career_end_before_latest_medal_is_flagged():
    # Real case from the #30 sample: Céline Thélamon, karriereende=2004
    # with the most recent medal in 2005.
    findings = check(_career_end_and_medals("2004", 2001, 2005, 2003))
    finding = finding_by_id(findings, "career_end_before_medal")
    assert finding.severity == "medium"
    assert finding.params == ["karriereende", "medaillen"]
    assert "2004" in finding.message
    assert "2005" in finding.message


@pytest.mark.parametrize(
    "karriereende",
    [
        "2010",  # after all medals
        "2005",  # bare year, same as the latest medal
        "1. Januar 2005",  # full date, medal could still be later that year
        "",
        "unbekannt",  # unparseable
    ],
)
def test_career_end_not_before_latest_medal_no_finding(karriereende):
    params = _career_end_and_medals(karriereende, 2001, 2005)
    assert "career_end_before_medal" not in finding_ids(check(params))


@pytest.mark.parametrize(
    "karriereende",
    [
        "2004/05",  # season: may well end in the 2005 medal year
        "2004/5",  # same, single-digit short form
        "2004 (Comeback 2008, endgültig 2012)",
        "2004 (Halle), 2006 (Freiluft)",
        "2004 bzw. 2008",  # unclear which year counts, so skipped
        "2004 (Comeback 2008)",  # no final end, so skipped
    ],
)
def test_career_end_with_several_years_no_finding(karriereende):
    # Regression test: parse_date reads these as their first year (2004),
    # which used to look like a career end before the 2005 medal.
    params = _career_end_and_medals(karriereende, 2001, 2005)
    assert "career_end_before_medal" not in finding_ids(check(params))


@pytest.mark.parametrize(
    ("karriereende", "latest_medal"),
    [
        ("2004/05", 2006),
        ("1999/00", 2001),
        ("2004 (Halle), 2006 (Freiluft)", 2007),
        ("2004 (Comeback 2008, endgültig 2012)", 2013),
        ("2004<ref>Abgerufen am 2. März 2015.</ref>", 2006),
    ],
)
def test_multi_year_career_end_before_latest_medal_is_flagged(
    karriereende, latest_medal
):
    # The latest year of the career end is still before the latest medal.
    params = _career_end_and_medals(karriereende, 2001, latest_medal)
    finding = finding_by_id(check(params), "career_end_before_medal")
    assert karriereende in finding.message
    assert str(latest_medal) in finding.message


@pytest.mark.parametrize(
    ("karriereende", "latest_medal"),
    [
        ("1999/00", 2000),
        ("2004 (Halle), 2006 (Freiluft)", 2006),
        ("2004 (Comeback 2008, endgültig 2012)", 2010),
        ("2004<ref>Abgerufen am 2. März 2015.</ref>", 2004),
    ],
)
def test_multi_year_career_end_not_before_latest_medal_no_finding(
    karriereende, latest_medal
):
    params = _career_end_and_medals(karriereende, 1998, latest_medal)
    assert "career_end_before_medal" not in finding_ids(check(params))


def test_career_end_ignores_year_in_medal_ref():
    # Regression test: the ref's access date (2015) used to count as the
    # latest medal year, making karriereende=2010 look premature.
    params = {
        "karriereende": "2010",
        "medaillen": (
            "{{Medaillen Sommersport|Gold|2008 Peking"
            "<ref>Ergebnisse, abgerufen am 2. März 2015</ref>|100 m}}"
        ),
    }
    assert "career_end_before_medal" not in finding_ids(check(params))


def test_career_end_without_medals_no_finding():
    assert "career_end_before_medal" not in finding_ids(check({"karriereende": "2004"}))


def test_career_end_real_bolt_after_last_medal_no_finding(bolt_params):
    assert "career_end_before_medal" not in finding_ids(check(bolt_params))


def test_missing_birthplace_is_not_flagged():
    # Missing data isn't a consistency error; the former
    # missing_birthplace rule was removed in v0.4 (issue #41).
    assert "missing_birthplace" not in finding_ids(check({"status": "a"}))
    assert "missing_birthplace" not in rules.RULE_TITLES


# ---------------------------------------------------------------------
# bild / bildbeschreibung
# ---------------------------------------------------------------------


@pytest.mark.parametrize("bild", [None, "", "   "])
def test_caption_without_image_is_flagged(bild):
    # Real case from the #30 sample: Rick Mitchell had a caption but no
    # image. A missing, empty, or whitespace-only bild all count as unset.
    params = {"bildbeschreibung": "Rick Mitchell (1984)"}
    if bild is not None:
        params["bild"] = bild
    findings = check(params)
    finding = finding_by_id(findings, "caption_without_image")
    assert finding.severity == "low"
    assert finding.params == ["bildbeschreibung", "bild"]


@pytest.mark.parametrize(
    "params",
    [
        {"bild": "Rick Mitchell.jpg", "bildbeschreibung": "Rick Mitchell (1984)"},
        {"bild": "Rick Mitchell.jpg"},
        {"bild": "Rick Mitchell.jpg", "bildbeschreibung": "  "},
        {"bild": "", "bildbeschreibung": ""},
        {"bild": " ", "bildbeschreibung": " "},
        {},
    ],
)
def test_caption_without_image_not_flagged(params):
    assert "caption_without_image" not in finding_ids(check(params))


def test_caption_with_image_real_bolt_no_finding(bolt_params):
    # Bolt's bild is ready-made [[Datei:...]] wikitext rather than a bare
    # filename; it still counts as an image.
    assert "caption_without_image" not in finding_ids(check(bolt_params))


def test_image_missing_is_flagged_for_each_missing_file():
    # real: Otto Peltzer (image sizes shortened); only the signature is
    # made to be missing here.
    photo = "Datei:Bundesarchiv Bild 102-05769, Otto Peltzer.jpg"
    signature = "Datei:Signatur Dr. Otto Peltzer.png"
    params = {"bild": f"[[{photo}|250px]]\n[[{signature}|250px]]"}

    findings = check(params, image_exists={photo: True, signature: False})

    assert finding_ids(findings) == {"image_missing"}
    [finding] = findings
    assert finding.severity == "high"
    assert finding.params == ["bild"]
    assert signature in finding.message
    assert len(check(params, image_exists={photo: False, signature: False})) == 2


def test_image_missing_bare_file_name():
    params = {"bild": "Rick Mitchell.jpg"}
    title = "Datei:Rick Mitchell.jpg"
    assert finding_ids(check(params, image_exists={title: False})) == {"image_missing"}
    assert check(params, image_exists={title: True}) == []


@pytest.mark.parametrize(
    "image_exists",
    [
        pytest.param(None, id="not looked up"),
        pytest.param({}, id="title rejected by the API"),
    ],
)
def test_image_missing_skipped_without_lookup_result(image_exists):
    assert check({"bild": "Rick Mitchell.jpg"}, image_exists=image_exists) == []


# ---------------------------------------------------------------------
# update
# ---------------------------------------------------------------------


def test_outdated_update_while_active_is_flagged():
    params = {"status": "a", "update": "2015-01-01"}
    assert "update_outdated" in finding_ids(check(params))


def test_outdated_numeric_update_while_active_is_flagged():
    # real: Yusneysi Santiusti
    assert finding_ids(check({"status": "a", "update": "13.01.2017"})) == {
        "update_outdated"
    }


def test_outdated_numeric_update_while_inactive_no_finding():
    assert check({"status": "z", "update": "13.01.2017"}) == []


@pytest.mark.parametrize(
    "update",
    [
        "18.03.2025",  # real: Gerhard Hartmann (Leichtathlet)
        "04.01.2023",  # real: Jana Hartmann
        "02.08.2026",  # tomorrow: tolerated as time-zone slack
    ],
)
def test_recent_numeric_update_while_active_no_finding(update):
    assert check({"status": "a", "update": update}) == []


def test_numeric_update_date_in_future_is_flagged():
    assert finding_ids(check({"update": "03.08.2026"})) == {"update_date_in_future"}


@pytest.mark.parametrize(
    ("update", "years"),
    [
        # 6.5 years before TODAY (2026-08-01). real: Kalle Berglund
        ("26. Januar 2020", 6),
        # Just short of, and just past, 7 full years.
        ("2. August 2019", 6),
        ("31. Juli 2019", 7),
    ],
)
def test_outdated_update_message_names_full_years(update, years):
    finding = finding_by_id(check({"status": "a", "update": update}), "update_outdated")
    assert f"is more than {years} years old" in finding.message


def test_recent_update_real_mihambo_active_no_finding(mihambo_params):
    # status='a', update = 1. März 2026, evaluated as of TODAY
    # (2026-08-01) -- recent, should not be flagged as outdated.
    findings = check(mihambo_params)
    assert "update_outdated" not in finding_ids(findings)


def test_update_date_in_future_is_flagged():
    # TODAY + 2 days: beyond the one day of time-zone slack.
    params = {"status": "a", "update": "3. August 2026"}
    findings = check(params)
    finding = finding_by_id(findings, "update_date_in_future")
    # High, not very high: an impossible value, but only page metadata.
    assert finding.severity == "high"
    assert finding.params == ["update"]
    # A future update must not also be reported as outdated.
    assert "update_outdated" not in finding_ids(findings)


def test_update_date_in_future_corrupted_real_value_is_flagged():
    # Issue #32's real-world hit: parse_date still reads the date out of
    # this visibly corrupted value, so the future date is caught.
    params = {"update": "„9. Januar 2027´6“"}
    assert "update_date_in_future" in finding_ids(check(params))


@pytest.mark.parametrize("update", ["1. August 2026", "2026-08", "2026", "2015"])
def test_update_date_today_or_past_no_finding(update):
    # A partial date only counts as future if it lies entirely after
    # TODAY, so the current month/year is not flagged.
    assert "update_date_in_future" not in finding_ids(check({"update": update}))


def test_update_date_tomorrow_is_tolerated_as_time_zone_slack():
    # An update stamped with today's German date looks like tomorrow on
    # a machine behind German time, so TODAY + 1 day is not flagged.
    params = {"update": "2. August 2026"}
    assert "update_date_in_future" not in finding_ids(check(params))


def test_birth_date_tomorrow_still_flagged_without_slack():
    # The update row's slack must not leak into the other future-date rows.
    params = {"geburtstag": "2. August 2026"}
    assert "birth_date_in_future" in finding_ids(check(params))


def test_update_date_unparseable_no_finding():
    params = {"update": "irgendwann"}
    assert "update_date_in_future" not in finding_ids(check(params))


# ---------------------------------------------------------------------
# count_by_severity
# ---------------------------------------------------------------------


def test_count_by_severity_counts_each_severity():
    findings = [
        Finding("r1", "very high", "m1"),
        Finding("r2", "high", "m2"),
        Finding("r3", "high", "m3"),
        Finding("r4", "low", "m4"),
    ]
    assert count_by_severity(findings) == {
        "very high": 1,
        "high": 2,
        "medium": 0,
        "low": 1,
    }


def test_count_by_severity_empty_list_returns_all_zero():
    assert count_by_severity([]) == {
        "very high": 0,
        "high": 0,
        "medium": 0,
        "low": 0,
    }


def test_count_by_severity_result_is_in_severity_order():
    # dict.fromkeys(SEVERITY_ORDER, ...) preserves SEVERITY_ORDER's
    # insertion order -- callers (CLI/report summaries) rely on this
    # to print severities from most to least severe without re-sorting.
    counts = count_by_severity([Finding("r1", "low", "m1")])
    assert list(counts) == ["very high", "high", "medium", "low"]


# ---------------------------------------------------------------------
# FindingFilter
# ---------------------------------------------------------------------


ONE_PER_SEVERITY = [
    Finding("r_very_high", "very high", "m1"),
    Finding("r_high", "high", "m2"),
    Finding("r_medium", "medium", "m3"),
    Finding("r_low", "low", "m4"),
]


def test_finding_filter_default_keeps_everything():
    assert FindingFilter().apply(ONE_PER_SEVERITY) == ONE_PER_SEVERITY


def test_finding_filter_fail_on_none_keeps_everything():
    assert FindingFilter(fail_on=None).apply(ONE_PER_SEVERITY) == ONE_PER_SEVERITY


@pytest.mark.parametrize(
    ("fail_on", "expected_ids"),
    [
        ("low", ["r_very_high", "r_high", "r_medium", "r_low"]),
        ("medium", ["r_very_high", "r_high", "r_medium"]),
        ("high", ["r_very_high", "r_high"]),
        ("very high", ["r_very_high"]),
    ],
)
def test_finding_filter_fail_on_hides_lower_severities(fail_on, expected_ids):
    kept = FindingFilter(fail_on=fail_on).apply(ONE_PER_SEVERITY)
    assert [f.rule_id for f in kept] == expected_ids


def test_finding_filter_drops_disabled_rules():
    finding_filter = FindingFilter(disabled_rules=frozenset({"r_high", "r_low"}))
    kept = finding_filter.apply(ONE_PER_SEVERITY)
    assert [f.rule_id for f in kept] == ["r_very_high", "r_medium"]
    assert finding_filter.is_disabled("r_high")
    assert not finding_filter.is_disabled("r_medium")


def test_finding_filter_combines_disabled_rules_and_fail_on():
    finding_filter = FindingFilter(
        disabled_rules=frozenset({"r_very_high"}), fail_on="high"
    )
    kept = finding_filter.apply(ONE_PER_SEVERITY)
    assert [f.rule_id for f in kept] == ["r_high"]


def test_finding_filter_on_real_findings(bolt_params):
    # update_outdated (low) is the only finding once Bolt is marked as
    # active without a career end (his last update is from 2018); hiding
    # low findings or disabling the rule must both suppress it.
    params = {**bolt_params, "status": "a", "karriereende": ""}
    findings = check(params)
    assert finding_ids(findings) == {"update_outdated"}
    assert FindingFilter(fail_on="medium").apply(findings) == []
    disabled = FindingFilter(disabled_rules=frozenset({"update_outdated"}))
    assert disabled.apply(findings) == []


def _table_rule_ids(tree: ast.AST, name: str) -> set[str]:
    """Rule ids a table-driven check emits via a loop variable `name`,
    e.g. `for rule_id, ... in _FUTURE_DATE_CHECKS:`: the first column of
    every row of the module-level table that loop iterates over. Fails
    loudly on any other shape rather than guessing ids."""
    ids: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.For) and isinstance(node.target, ast.Tuple)):
            continue
        names = [
            elt.id if isinstance(elt, ast.Name) else None for elt in node.target.elts
        ]
        if name not in names:
            continue
        if names.index(name) != 0:
            pytest.fail(
                f"loop binds {name!r} at position {names.index(name)}, but "
                "table-driven checks must take the rule id from column 0"
            )
        if not isinstance(node.iter, ast.Name):
            pytest.fail(
                f"loop binding {name!r} must iterate over a module-level table "
                f"name, not {ast.unparse(node.iter)!r}"
            )
        table = getattr(rules, node.iter.id)
        if not (
            isinstance(table, tuple | list)
            and all(isinstance(row, tuple) and row for row in table)
        ):
            pytest.fail(f"rules.{node.iter.id} must be a tuple/list of tuples")
        for row in table:
            rule_id = row[0]
            if not (isinstance(rule_id, str) and rule_id in rules.RULE_TITLES):
                pytest.fail(
                    f"rules.{node.iter.id} row {row!r} has no known rule id "
                    "(a str in RULE_TITLES) in column 0"
                )
            ids.add(rule_id)
    if not ids:
        pytest.fail(f"no loop over a rules table binds {name!r}")
    return ids


def _emitted_rule_ids(tree: ast.AST | None = None) -> set[str]:
    """Collects every rule_id passed to a Finding(...) call in
    rules.py (or just in `tree`, e.g. one function), expanding the
    f"{label}_..." ids of check_height_weight_plausibility for both of
    its labels and the table rows of table-driven checks."""
    if tree is None:
        tree = ast.parse(Path(rules.__file__).read_text(encoding="utf-8"))
    ids: set[str] = set()
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Finding"
        ):
            continue
        first = node.args[0]
        if isinstance(first, ast.Constant):
            ids.add(str(first.value))
        elif isinstance(first, ast.Name):
            ids.update(_table_rule_ids(tree, first.id))
        else:
            assert isinstance(first, ast.JoinedStr)
            template = "".join(
                str(part.value) if isinstance(part, ast.Constant) else "{label}"
                for part in first.values
            )
            ids.update(template.format(label=label) for label in ("height", "weight"))
    return ids


def test_every_emitted_rule_id_has_a_title():
    # --disable-rule validates against RULE_TITLES, so an emitted id
    # missing there could never be disabled.
    emitted = _emitted_rule_ids()
    assert emitted
    assert emitted <= set(rules.RULE_TITLES)


def test_check_rule_ids_match_the_ids_each_check_emits():
    # run_all_checks skips a check function based on CHECK_RULE_IDS, so
    # an id missing there would make the function look skippable while
    # it can still emit that id (or never skip it at all).
    tree = ast.parse(Path(rules.__file__).read_text(encoding="utf-8"))
    functions = {
        node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)
    }
    for check_fn, declared in rules.CHECK_RULE_IDS.items():
        assert _emitted_rule_ids(functions[check_fn.__name__]) == declared, (
            check_fn.__name__
        )


def test_check_rule_ids_cover_every_titled_rule():
    covered = set().union(*rules.CHECK_RULE_IDS.values())
    assert covered == set(rules.RULE_TITLES)


def _raising_check(ctx):
    raise AssertionError("a fully skipped check must not run")


def test_run_all_checks_skips_check_when_all_its_ids_are_skipped(monkeypatch):
    monkeypatch.setattr(
        rules,
        "CHECK_RULE_IDS",
        {_raising_check: frozenset({"update_outdated"})},
    )
    assert check({}, skip_rules=frozenset({"update_outdated"})) == []


def test_run_all_checks_runs_check_when_only_some_ids_are_skipped():
    # status_code_spelled_out shares check_invalid_status_code with
    # invalid_status_code, so skipping the latter alone must not stop
    # the former from being found.
    params = {"status": "aktiv", "geburtsort": "Berlin"}
    findings = check(params, skip_rules=frozenset({"invalid_status_code"}))
    assert "status_code_spelled_out" in finding_ids(findings)


def test_run_all_checks_skipped_rule_produces_no_findings():
    params = {"status": "a", "update": "2015-01-01"}
    assert "update_outdated" in finding_ids(check(params))
    skipped = check(params, skip_rules=frozenset({"update_outdated"}))
    assert "update_outdated" not in finding_ids(skipped)
