"""Consistency rules for the Infobox Leichtathlet parameters.

Each rule is a standalone function `check_*(ctx) -> list[Finding]`. New
rules can simply be added and registered in CHECK_RULE_IDS (together
with the rule IDs they emit) without touching existing rules.
"""

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import NamedTuple

from parse import (
    MEDAL_YEAR_MAX,
    MEDAL_YEAR_MIN,
    AgeCall,
    DateParts,
    Infobox,
    certain_date,
    date_range,
    extract_implausible_medal_years,
    extract_incomplete_medal_entries,
    extract_linked_medal_events,
    extract_medal_link_mismatches,
    extract_medal_years,
    extract_template_names,
    image_file_titles,
    is_impossible_date,
    is_plain_note,
    latest_career_end_range,
    latest_career_end_year,
    leading_date_text,
    medal_counts_by_category,
    medal_totals_by_category,
    numeric_date,
    parse_date,
    parse_leading_date,
    plain_date_text,
    split_age_calls,
    text_before_footnote,
    text_without_refs,
    visible_text,
)

VERY_HIGH = "very high"
HIGH = "high"
MEDIUM = "medium"
LOW = "low"

SEVERITY_ORDER = {VERY_HIGH: 0, HIGH: 1, MEDIUM: 2, LOW: 3}

VALID_STATUS_CODES = {"a", "g", "n", "p", "u", "v", "z"}

# Vorlage:Status Sportler's #switch also happens to fall through to
# outputting {{{1}}} verbatim for anything it doesn't recognize, which
# means these spelled-out German words render correctly by coincidence
# even though they're not the documented single-letter codes.
STATUS_FULL_WORDS = {
    "aktiv": "a",
    "gesperrt": "g",
    "nicht aktiv": "n",
    "pausierend": "p",
    "unbekannt": "u",
    "verstorben": "v",
    "zurückgetreten": "z",
}


# Natural-language rule names for the HTML report, keyed by the
# internal rule_id (which stays a stable, code-friendly identifier used
# in --check console output and for filtering/linking). Falls back to
# the raw rule_id itself if a title is missing here, so a forgotten
# entry never breaks the report.
RULE_TITLES = {
    "death_date_with_non_deceased_status": (
        "Death date given despite non-deceased status"
    ),
    "status_deceased_without_death_date": "Deceased status without a death date",
    "status_code_spelled_out": "Status code spelled out instead of abbreviated",
    "invalid_status_code": "Invalid status code",
    "status_code_wrong_case": "Status code in the wrong letter case",
    "deceased_but_living_person_category": (
        "Deceased but still in the living-people category"
    ),
    "death_date_before_birth_date": "Death date before birth date",
    "birth_date_in_future": "Birth date in the future",
    "death_date_in_future": "Death date in the future",
    "update_date_in_future": "Update date in the future",
    "career_end_in_future": "Career end in the future",
    "national_squad_in_future": "National squad start in the future",
    "date_impossible": "Date that doesn't exist in the calendar",
    "date_unparseable": "Date that could not be interpreted",
    "age_contradicts_birth_date": "Age computed from another date than the birth date",
    "current_age_despite_death_date": "Today's age shown despite a death date",
    "career_end_before_birth_date": "Career end before birth date",
    "career_end_despite_active": "Career end given despite active status",
    "career_end_with_unknown_status": "Career end given despite unknown status",
    "career_end_despite_paused": "Career end given despite paused status",
    "career_end_before_national_squad": "Career end before national squad start",
    "implausible_age_at_death": "Implausible age at death",
    "national_squad_before_birth": "National squad year before birth",
    "national_squad_implausibly_young": "Implausibly young national squad start",
    "height_comma_format": "Height uses a comma instead of a plain number",
    "weight_comma_format": "Weight uses a comma instead of a plain number",
    "height_not_numeric": "Height is not a plain number",
    "weight_not_numeric": "Weight is not a plain number",
    "height_implausible": "Implausible height",
    "weight_implausible": "Implausible weight",
    "infobox_braces_unbalanced": "Unbalanced braces in the infobox",
    "infobox_multiple": "More than one infobox in the article",
    "parameter_unknown": "Unknown parameter name",
    "parameter_wrong_case": "Parameter name in the wrong letter case",
    "parameter_duplicated": "Parameter set more than once",
    "nation_nonstandard_format": "Nation field in a non-standard format",
    "nation_code_unknown": "Unknown nation code",
    "nation_code_wrong_case": "Nation code in the wrong letter case",
    "discipline_link_unknown": "Unknown discipline link",
    "medal_count_mismatch": "Medal count mismatch",
    "medal_total_not_a_number": "Medal total is not a number",
    "medal_year_implausible": "Implausible medal year",
    "medal_link_year_mismatch": "Medal link leads to a different year",
    "medal_entry_incomplete": "Incomplete medal entry",
    "medal_event_link_without_logo": "Linked competition name hides the logo",
    "medal_year_in_future": "Medal year in the future",
    "medal_before_birth": "Medal year before birth",
    "medal_implausibly_young": "Implausibly young age at first medal",
    "career_end_before_medal": "Career end before the most recent medal year",
    "image_missing": "Image file that doesn't exist",
    "caption_without_image": "Image caption given without an image",
    "update_outdated": "Outdated update despite active status",
}


def rule_title(rule_id):
    return RULE_TITLES.get(rule_id, rule_id)


@dataclass(frozen=True)
class RemovedRule:
    """A rule ID that existed in an earlier version. Kept only so that
    naming it (--disable-rule, suppressions.json) can explain what
    happened instead of a bare "unknown rule ID"; it is still rejected."""

    version: str
    reason: str


REMOVED_RULES: dict[str, RemovedRule] = {
    "missing_birthplace": RemovedRule("v0.4", "missing data isn't a consistency error"),
}


def removed_rule_note(rule_id: str) -> str | None:
    """Plain-language "was removed in ..." text for a removed rule ID,
    or None if the ID was never removed."""
    if (removed := REMOVED_RULES.get(rule_id)) is None:
        return None
    return f"the rule '{rule_id}' was removed in {removed.version} ({removed.reason})"


@dataclass
class Finding:
    """A single consistency-check result produced by a check_* rule.

    `note` is optional, auxiliary context that isn't part of the core
    finding -- typically what the template will likely render given the
    bad value -- kept separate from `message` so report consumers (the
    HTML report's own column, CSV-style copy/paste, filtering) can treat
    the core finding text and the aside independently instead of having
    to parse one out of the other.

    `extra_values` holds values the finding is about that aren't in the
    parsed params (e.g. the lost ones of a repeated parameter), so that a
    suppression lapses when they change (see suppress.fingerprint).
    """

    rule_id: str
    severity: str
    message: str
    params: list = field(default_factory=list)
    note: str | None = None
    extra_values: tuple[str, ...] = ()

    @property
    def title(self):
        return rule_title(self.rule_id)


def count_by_severity(findings: list[Finding]) -> dict[str, int]:
    """Counts findings by severity. Always returns all four severities
    in SEVERITY_ORDER order, including zero counts, so CLI/report
    summary displays don't need to special-case a missing key."""
    counts = dict.fromkeys(SEVERITY_ORDER, 0)
    for finding in findings:
        counts[finding.severity] += 1
    return counts


@dataclass(frozen=True)
class FindingFilter:
    """Decides which findings a run shows and counts (--fail-on,
    --disable-rule).

    Filters by each finding's emitted `rule_id` rather than by check_*
    function, since one function can emit several ids (e.g.
    check_height_weight_plausibility emits six) and the ids are what
    users see in --check output and the report. `fail_on=None` (the
    CLI's "none") means no severity filtering at all.
    """

    disabled_rules: frozenset[str] = frozenset()
    fail_on: str | None = LOW
    # --include-suppressed: show suppressed findings (marked as such)
    # instead of hiding them; they still never count towards the exit
    # code. Applied by the caller, since matching a suppression needs
    # the article and its infobox values (see suppress.py).
    include_suppressed: bool = False

    def is_disabled(self, rule_id: str) -> bool:
        return rule_id in self.disabled_rules

    def keeps(self, finding: Finding) -> bool:
        if self.is_disabled(finding.rule_id):
            return False
        if self.fail_on is None:
            return True
        return SEVERITY_ORDER[finding.severity] <= SEVERITY_ORDER[self.fail_on]

    def apply(self, findings: list[Finding]) -> list[Finding]:
        return [finding for finding in findings if self.keeps(finding)]


@dataclass
class Context:
    """Bundles all the inputs a rule might need."""

    params: dict
    categories: list = field(default_factory=list)
    today: date | None = None
    nation_exists: dict | None = None  # {"Vorlage:GER": True, ...}, optional
    discipline_exists: dict | None = None  # {"100-Meter-Lauf": True, ...}, optional
    # {"Leichtathletik-EM": "Europameisterschaften", ...}: the names
    # Vorlage:Medaillen Sommersport knows and the text shown next to their
    # logo (None: no logo), optional
    medal_aliases: dict[str, str | None] | None = None
    image_exists: dict | None = None  # {"Datei:Foo.jpg": True, ...}, optional
    infobox: Infobox | None = None  # raw details that params loses, optional

    def get(self, key):
        """Like dict.get, but defaults to "" (not None) and strips
        whitespace, so rules can use the result directly in truthiness
        checks and string formatting without a None-guard."""
        return self.params.get(key, "").strip()


def _today(ctx):
    return ctx.today or date.today()


# ---------------------------------------------------------------------
# Status / death date
# ---------------------------------------------------------------------


def _status_code(ctx: Context) -> str:
    """The status as a lower-case single-letter code, with spelled-out
    German words ("verstorben", ...) mapped to their code. Every rule
    reading the status goes through this, so none misses a status just
    because it's written out or in the wrong letter case
    (check_invalid_status_code still flags the spelling itself)."""
    status = ctx.get("status").lower()
    return STATUS_FULL_WORDS.get(status, status)


def check_death_date_with_non_deceased_status(ctx: Context) -> list[Finding]:
    status = _status_code(ctx)
    if ctx.get("sterbedatum") and status and status != "v":
        return [
            Finding(
                "death_date_with_non_deceased_status",
                LOW,
                f"Death date (sterbedatum) is given, but status='{ctx.get('status')}' "
                "(not 'v').",
                params=["sterbedatum", "status"],
                note=(
                    "Vorlage:Status Sportler will still render 'verstorben' "
                    "automatically, but the status field itself is stale and "
                    "should be updated to 'v'."
                ),
            )
        ]
    return []


def check_status_deceased_without_death_date(ctx: Context) -> list[Finding]:
    if _status_code(ctx) == "v" and not ctx.get("sterbedatum"):
        return [
            Finding(
                "status_deceased_without_death_date",
                HIGH,
                f"status='{ctx.get('status')}' (deceased), but no death date "
                "(sterbedatum) is given.",
                params=["status", "sterbedatum"],
            )
        ]
    return []


def check_invalid_status_code(ctx: Context) -> list[Finding]:
    """Flags a status that isn't one of the documented codes, with exactly
    one finding: a valid code in uppercase and a spelled-out word get their
    own, more actionable rule instead of invalid_status_code. A footnote
    after any of these stays an invalid_status_code, but is named as the
    cause."""
    status = ctx.get("status")
    if not status or status in VALID_STATUS_CODES:
        return []
    normalized = status.lower()
    if normalized in VALID_STATUS_CODES:
        return [
            Finding(
                "status_code_wrong_case",
                HIGH,
                f"status='{status}' is in the wrong letter case: change "
                f"'{status}' to '{normalized}'.",
                params=["status"],
                note=(
                    "Vorlage:Status Sportler only knows the lowercase codes, "
                    f"so the infobox will likely display '{status}' as-is "
                    "instead of the status (unless a death date is given, "
                    "which hides the status)."
                ),
            )
        ]
    if normalized in STATUS_FULL_WORDS:
        return [
            Finding(
                "status_code_spelled_out",
                LOW,
                f"status='{status}' spells out the German word instead of "
                f"using the documented single-letter code "
                f"('{STATUS_FULL_WORDS[normalized]}').",
                params=["status"],
                note=(
                    "Renders correctly by coincidence (Vorlage:Status Sportler "
                    "falls back to displaying the raw value), but should be "
                    "normalized."
                ),
            )
        ]
    footnoted = (text_before_footnote(status) or "").lower()
    code = STATUS_FULL_WORDS.get(footnoted, footnoted)
    if code in VALID_STATUS_CODES:
        return [
            Finding(
                "invalid_status_code",
                VERY_HIGH,
                f"status='{status}' contains a footnote, which keeps the infobox "
                f"from recognizing the status: move the footnote out of the field "
                f"and leave only the code '{code}'.",
                params=["status"],
                note=(
                    "The infobox looks up the whole field, footnote included, "
                    "and will likely display this raw text as-is."
                ),
            )
        ]
    return [
        Finding(
            "invalid_status_code",
            VERY_HIGH,
            f"status='{status}' is not a valid code (allowed: a, g, n, p, u, "
            "v, z) and doesn't match a known spelled-out status word either.",
            params=["status"],
            note="The infobox will likely display this raw text as-is.",
        )
    ]


def check_deceased_but_living_person_category(ctx: Context) -> list[Finding]:
    if _status_code(ctx) == "v" and any(
        "Lebende Personen" in c for c in ctx.categories
    ):
        return [
            Finding(
                "deceased_but_living_person_category",
                HIGH,
                f"status='{ctx.get('status')}' (deceased), but the article is "
                "still categorized "
                "under 'Kategorie:Lebende Personen' (living people).",
                params=["status"],
            )
        ]
    return []


# ---------------------------------------------------------------------
# Date comparisons
# ---------------------------------------------------------------------


# (rule_id, severity, field, label[, slack_days, read]) rows for the two
# table-driven date checks below; `label` starts the finding's message,
# so adding a field is a one-row change.
_DATE_BEFORE_BIRTH_CHECKS: tuple[tuple[str, str, str, str], ...] = (
    ("death_date_before_birth_date", VERY_HIGH, "sterbedatum", "Death date"),
    ("career_end_before_birth_date", VERY_HIGH, "karriereende", "Career end"),
)


def _parsed_date_range(value: str) -> tuple[date, date] | None:
    return date_range(parse_date(value))


def _national_squad_start(value: str) -> tuple[date, date] | None:
    """nationalkader is rendered as "seit <value>", so only the date or
    year at its very start counts, never one in trailing context
    ("2002 {{SVN}}", "1999 (ab 1. Januar 2013 ...)")."""
    return date_range(parse_leading_date(value))


# Today's German date looks like tomorrow on a machine in a time zone
# behind Germany (_today uses the local date), and on 31 December even
# like next year.
_TIME_ZONE_SLACK_DAYS = 1


def _is_in_future(
    ctx: Context, value: tuple[date, date], slack_days: int = _TIME_ZONE_SLACK_DAYS
) -> bool:
    """Whether a date range lies entirely after today plus slack_days,
    so a bare current year or month never does."""
    return value[0] > _today(ctx) + timedelta(days=slack_days)


class _FutureDateCheck(NamedTuple):
    """A _FUTURE_DATE_CHECKS row. `slack_days` tolerates dates up to that
    many days after today, for fields where a "tomorrow" is just a
    time-zone artifact rather than an error. `read` turns the field's
    value into a date range, for fields parse_date would misread."""

    rule_id: str
    severity: str
    field_name: str
    label: str
    slack_days: int = 0
    read: Callable[[str], tuple[date, date] | None] = _parsed_date_range


_FUTURE_DATE_CHECKS: tuple[_FutureDateCheck, ...] = (
    _FutureDateCheck("birth_date_in_future", VERY_HIGH, "geburtstag", "Birth date"),
    _FutureDateCheck("death_date_in_future", VERY_HIGH, "sterbedatum", "Death date"),
    # Only page metadata, so high rather than very high.
    _FutureDateCheck(
        "update_date_in_future", HIGH, "update", "Update date", _TIME_ZONE_SLACK_DAYS
    ),
    # High rather than very high: it may be an announced retirement, which
    # still doesn't belong here before it has happened.
    _FutureDateCheck(
        "career_end_in_future",
        HIGH,
        "karriereende",
        "Career end",
        _TIME_ZONE_SLACK_DAYS,
        latest_career_end_range,
    ),
    _FutureDateCheck(
        "national_squad_in_future",
        HIGH,
        "nationalkader",
        "National squad start",
        _TIME_ZONE_SLACK_DAYS,
        _national_squad_start,
    ),
)


def check_dates_before_birth(ctx: Context) -> list[Finding]:
    """Flags each _DATE_BEFORE_BIRTH_CHECKS field whose date lies
    entirely before the birth date. Partial dates (e.g. a bare year) are
    compared as ranges, so only a certain contradiction is reported."""
    birth = date_range(parse_date(ctx.get("geburtstag")))
    if not birth:
        return []
    findings = []
    for rule_id, severity, field_name, label in _DATE_BEFORE_BIRTH_CHECKS:
        value = date_range(parse_date(ctx.get(field_name)))
        if value and value[1] < birth[0]:
            findings.append(
                Finding(
                    rule_id,
                    severity,
                    f"{label} ({ctx.get(field_name)}) is before the "
                    f"birth date ({ctx.get('geburtstag')}).",
                    params=["geburtstag", field_name],
                )
            )
    return findings


def check_dates_in_future(ctx: Context) -> list[Finding]:
    """Flags each _FUTURE_DATE_CHECKS field whose date lies entirely
    after today (ctx.today, if set, so tests are deterministic) plus the
    row's slack_days. Medal years have their own check,
    check_medal_year_in_future."""
    findings = []
    for rule_id, severity, field_name, label, slack_days, read in _FUTURE_DATE_CHECKS:
        value = read(ctx.get(field_name))
        if value and _is_in_future(ctx, value, slack_days):
            findings.append(
                Finding(
                    rule_id,
                    severity,
                    f"{label} ({ctx.get(field_name)}) is in the future.",
                    params=[field_name],
                )
            )
    return findings


# Every date field, in infobox order, for check_date_values.
_DATE_FIELDS = ("geburtstag", "sterbedatum", "karriereende", "nationalkader", "update")
# An approximate date ("um 1914", "ca.1990", "Sommer 2012", "nach 2010")
# or a decade ("1990er"): fine on purpose, though no rule reads a date
# from it. "nach"/"vor" only give a bound, so comparing them as that
# year could report contradictions that aren't there.
_APPROXIMATE_PREFIX_RE = re.compile(
    r"(?:(?:um|circa|etwa|nach|vor|Frühjahr|Frühling|Sommer|Herbst|Winter)\s+"
    r"|ca\.\s*)",
    re.IGNORECASE,
)
_DECADE_RE = re.compile(r"\d{3}0er(?:\s+Jahren?)?\b", re.IGNORECASE)
# The end of a season or span after an approximate date ("Winter
# 2011/12", "um 1914–1918"), which belongs to the date rather than being
# a second one.
_SPAN_END_RE = re.compile(r"\s*[/–-]\s*\d{1,4}(?!\d)")
# A note in parentheses, which may name years ("ca. 1990 (laut Quelle
# 1992)") since it's clearly an aside to the approximate date.
_PARENTHESISED_NOTE_RE = re.compile(r"\s*\([^()]*\)\s*")


def _is_readable_date(field_name: str, value: str) -> bool:
    """Whether at least one rule can read a date out of this field's
    value, using the same reading the rules use: nationalkader only by
    its leading date (it's rendered as "seit <value>"), karriereende
    also as a season or several labelled ends. Like the rules, these read
    the visible text (parse.plain_date_text), so a fine date with a
    <ref> or markup around it ("1990<ref>... 31. Juni 2005</ref>",
    "<small>1995</small>") is readable."""
    match field_name:
        case "nationalkader":
            return parse_leading_date(value) is not None
        case "karriereende":
            return (
                parse_date(value) is not None
                or latest_career_end_year(value) is not None
            )
        case _:
            return parse_date(value) is not None


def _is_approximate_date(text: str, *, leading_only: bool) -> bool:
    """Whether text (already plain_date_text) is an approximate date: a
    prefix like "um" or "Sommer" followed by a readable date, span ("um
    1914–1918") or decade ("ca. 1990er Jahre"), then nothing but a plain note
    (parse.is_plain_note) or a note in parentheses, which may name years
    but no placeholder ("ca. 1990 (laut Quelle 1992)"); anything goes
    with leading_only. "Sommer 2012 oder 2013" or "nach 2010 ?
    unbekannt" don't count."""
    if not (prefix := _APPROXIMATE_PREFIX_RE.match(text)):
        return False
    rest = text[prefix.end() :]
    if decade := _DECADE_RE.match(rest):
        after = rest[decade.end() :]
    elif (date_text := leading_date_text(rest)) and parse_date(date_text):
        after = rest[len(date_text) :]
    else:
        return False
    if span_end := _SPAN_END_RE.match(after):
        after = after[span_end.end() :]
    if leading_only or is_plain_note(after):
        return True
    # Digits are fine in a parenthesised note; "?" and placeholder words
    # still aren't, which is_plain_note checks once the digits are gone.
    return _PARENTHESISED_NOTE_RE.fullmatch(after) is not None and is_plain_note(
        re.sub(r"\d", "", after)
    )


def _is_decade(text: str, *, leading_only: bool) -> bool:
    """Whether text (already plain_date_text) is a decade, "1990er" or
    "1990er Jahre", followed by nothing but a plain note unless
    leading_only."""
    if not (decade := _DECADE_RE.match(text)):
        return False
    return leading_only or is_plain_note(text[decade.end() :])


def _is_deliberately_undated(value: str, *, leading_only: bool) -> bool:
    """Whether value is a date no rule reads but that is fine on purpose:
    a valid numeric date ("13.01.2017", which parse_date doesn't support
    yet), an approximate date ("um 1914") or a decade ("1990er"), each
    optionally followed by a plain note ("13.01.2017, Halle").
    Placeholders like "?" or "unbekannt" are not: they're reported, also
    after such a date. Matched on the visible text, so a trailing <ref>
    or <small> note doesn't hide the form; with leading_only
    (nationalkader) anything after the date is ignored."""
    if numeric_date(value, leading_only=leading_only) is not None:
        return True
    text = plain_date_text(value)
    return _is_decade(text, leading_only=leading_only) or _is_approximate_date(
        text, leading_only=leading_only
    )


def check_date_values(ctx: Context) -> list[Finding]:
    """Flags a non-empty date field that no rule can read a date from:
    high if it's written as a date that doesn't exist in the calendar
    ("31. Februar 1995", "31.02.2017"), otherwise low and worded
    cautiously, since the value may be a placeholder ("?", "unbekannt")
    or just in a format the tool doesn't know. Usually every date-based
    rule silently skips such a field. Forms that are fine on
    purpose (see _is_deliberately_undated) aren't flagged. An impossible
    leading date is flagged even if a later date in the value is
    readable ("31.02.2017 (Stand 1. Mai 2017)"): the value is still
    wrong where it matters most."""
    findings = []
    for field_name in _DATE_FIELDS:
        value = ctx.get(field_name)
        if not value:
            continue
        # nationalkader is rendered as "seit <value>": only its leading
        # date counts, here as for every rule reading it.
        leading_only = field_name == "nationalkader"
        if is_impossible_date(value, leading_only=leading_only):
            findings.append(
                Finding(
                    "date_impossible",
                    HIGH,
                    f"{field_name}='{value}' is not a date that exists in the "
                    "calendar.",
                    params=[field_name],
                    note="Check the day and month.",
                )
            )
        elif not (
            _is_readable_date(field_name, value)
            or _is_deliberately_undated(value, leading_only=leading_only)
        ):
            findings.append(
                Finding(
                    "date_unparseable",
                    LOW,
                    f"{field_name}='{value}' is not a date, or could not be "
                    "interpreted as one.",
                    params=[field_name],
                    note=(
                        "Possibly a placeholder for an unknown date, a typo, or "
                        "a format the tool doesn't recognize; date-based rules "
                        "skip this field."
                    ),
                )
            )
    return findings


def _has_career_end_to_date(ctx: Context) -> bool:
    """Whether a career end is given that isn't in the future. The status
    checks below skip a future one: until then, any of these statuses can
    be right (an athlete retiring next year is still active), and
    career_end_in_future already reports the date. A value whose year is
    unclear counts as given."""
    career_end = latest_career_end_range(ctx.get("karriereende"))
    if career_end and _is_in_future(ctx, career_end):
        return False
    return bool(ctx.get("karriereende"))


def check_career_end_despite_active(ctx: Context) -> list[Finding]:
    """Flags a career end given while status is 'a' (active), unless it's
    in the future; see the comment below for the other codes."""
    if _status_code(ctx) == "a" and _has_career_end_to_date(ctx):
        return [
            Finding(
                "career_end_despite_active",
                HIGH,
                f"Career end date is given, but status='{ctx.get('status')}' (active).",
                params=["karriereende", "status"],
            )
        ]
    return []


# How each status code relates to a given career end (karriereende) that
# isn't in the future (see _has_career_end_to_date):
# * 'a' (active) contradicts it outright -> check_career_end_despite_active.
# * 'u' (unknown) and 'p' (paused) don't fit a known career end -> the two
#   low-severity checks below; usually just a status nobody updated.
# * 'z' (retired), 'v' (deceased) and 'g' (suspended) are fine: a doping
#   suspension can end a career too (e.g. Rose Jepkemboi Chesire, status=g).
# * 'n' (not active) is fine as well: it says the athlete no longer
#   competes, which is exactly what a career end means.
# * Empty status is missing data, not a contradiction; invalid codes are
#   already reported by check_invalid_status_code.


def _final_status_hint(ctx: Context) -> str:
    """The status a finished career most likely should have: 'v' when a
    death date is given, so the hint doesn't contradict
    check_death_date_with_non_deceased_status, otherwise 'z'."""
    if ctx.get("sterbedatum"):
        return "'v' (deceased)"
    return "'z' (retired)"


def check_career_end_with_unknown_status(ctx: Context) -> list[Finding]:
    """Flags a career end given while status is 'u' (unknown), spelled-out
    "unbekannt" included; see the comment above for the other codes."""
    if _status_code(ctx) == "u" and _has_career_end_to_date(ctx):
        return [
            Finding(
                "career_end_with_unknown_status",
                LOW,
                f"Career end date is given, but status='{ctx.get('status')}' "
                "(unknown).",
                params=["karriereende", "status"],
                note=(
                    "Since the career end is known, the status could likely "
                    f"be updated to {_final_status_hint(ctx)}."
                ),
            )
        ]
    return []


def check_career_end_despite_paused(ctx: Context) -> list[Finding]:
    """Flags a career end given while status is 'p' (paused), spelled-out
    "pausierend" included: a pause implies a planned return, which a
    career end rules out. See the comment above for the other codes."""
    if _status_code(ctx) == "p" and _has_career_end_to_date(ctx):
        return [
            Finding(
                "career_end_despite_paused",
                LOW,
                f"Career end date is given, but status='{ctx.get('status')}' (paused).",
                params=["karriereende", "status"],
                note=(
                    "If the career really ended, the status could likely be "
                    f"updated to {_final_status_hint(ctx)}; otherwise the "
                    "career end may have been entered prematurely."
                ),
            )
        ]
    return []


def check_career_end_before_national_squad(ctx: Context) -> list[Finding]:
    """Flags a career end in an earlier year than the national squad
    start (see _national_squad_start). A squad start in the future is
    skipped: every past career end is before it, so this would only
    repeat national_squad_in_future. A career end naming several years
    (a season "2004/05", a comeback) counts by its latest year (see
    latest_career_end_year). Years are compared, not dates, so a
    same-year career end is never flagged."""
    squad = _national_squad_start(ctx.get("nationalkader"))
    career_end = latest_career_end_year(ctx.get("karriereende"))
    if not squad or career_end is None or career_end >= squad[0].year:
        return []
    if _is_in_future(ctx, squad):
        return []
    return [
        Finding(
            "career_end_before_national_squad",
            HIGH,
            f"Career end ({ctx.get('karriereende')}) is before the national "
            f"squad start ({ctx.get('nationalkader')}).",
            params=["nationalkader", "karriereende"],
        )
    ]


def check_implausible_age_at_death(ctx):
    birth = date_range(parse_date(ctx.get("geburtstag")))
    death = date_range(parse_date(ctx.get("sterbedatum")))
    if not (birth and death):
        return []
    min_age = (death[0] - birth[1]).days / 365.25
    max_age = (death[1] - birth[0]).days / 365.25
    if max_age < 0:
        return []  # already reported by check_dates_before_birth
    if min_age > 115 or max_age < 10:
        return [
            Finding(
                "implausible_age_at_death",
                HIGH,
                f"Computed age at death is implausible "
                f"(between {min_age:.0f} and {max_age:.0f} years).",
                params=["geburtstag", "sterbedatum"],
            )
        ]
    return []


def _starts_on(call: AgeCall, birth: DateParts) -> bool:
    """Whether an {{Alter}} call counts from the birth date, as far as that
    is known: for an unknown month or day, the call needs a stand-in, usually
    0 or 1."""
    return all(
        known is None or used == known
        for used, known in zip(call.start, birth, strict=True)
    )


def check_age_contradicts_birth_date(ctx: Context) -> list[Finding]:
    """Flags an {{Alter}} next to the birth date that counts from another
    date. The message doesn't say which one is right: usually it's the
    birth date, since the call is easily forgotten when copying or
    correcting it, but not always."""
    text, calls = split_age_calls(ctx.get("geburtstag"))
    birth = certain_date(text)
    if birth is None or all(_starts_on(call, birth) for call in calls):
        return []
    return [
        Finding(
            "age_contradicts_birth_date",
            HIGH,
            f"geburtstag='{ctx.get('geburtstag')}' computes the age from another "
            "date than the birth date shown.",
            params=["geburtstag"],
            note="Either the birth date or the date in {{Alter}} is wrong.",
        )
    ]


def check_current_age_despite_death_date(ctx: Context) -> list[Finding]:
    """Flags an {{Alter}} without a second date in the infobox of someone
    who has died: it keeps counting up to today."""
    if parse_date(ctx.get("sterbedatum")) is None:
        return []
    for field_name in ("geburtstag", "sterbedatum"):
        _, calls = split_age_calls(ctx.get(field_name))
        if any(call.is_current for call in calls):
            return [
                Finding(
                    "current_age_despite_death_date",
                    HIGH,
                    f"{field_name}='{ctx.get(field_name)}' shows today's age, not "
                    "the age at death, although a death date (sterbedatum) is given.",
                    params=["geburtstag", "sterbedatum"],
                    note=(
                        "Remove {{Alter}}, or add the death date to it as the "
                        "second date."
                    ),
                )
            ]
    return []


def check_national_squad_before_birth(ctx):
    birth = date_range(parse_date(ctx.get("geburtstag")))
    squad = _national_squad_start(ctx.get("nationalkader"))
    if not (birth and squad):
        return []
    if squad[1] < birth[0]:
        return [
            Finding(
                "national_squad_before_birth",
                VERY_HIGH,
                f"National squad year ({ctx.get('nationalkader')}) is "
                f"before the birth year ({ctx.get('geburtstag')}).",
                params=["geburtstag", "nationalkader"],
            )
        ]
    age_at_squad = (squad[0] - birth[1]).days / 365.25
    if 0 <= age_at_squad < 10:
        return [
            Finding(
                "national_squad_implausibly_young",
                LOW,
                f"National squad membership starting at approx. age "
                f"{age_at_squad:.0f} seems implausibly young.",
                params=["geburtstag", "nationalkader"],
            )
        ]
    return []


# ---------------------------------------------------------------------
# Plausibility of numeric values
# ---------------------------------------------------------------------


def _metres_as_centimetres(text: str) -> int | None:
    """The whole centimetres of a height that starts like one in metres
    ("1.79", "1.8 m" -> 179, 180), None for anything else. Built from the
    digits, since 1.57 * 100 isn't exactly 157 as a float. A height with
    millimetres ("1.795") is None: it has no exact whole number to suggest."""
    if not (m := re.match(r"\s*([12])\.(\d{1,2})0*(?!\.?\d)", text)):
        return None
    return int(m[1] + m[2].ljust(2, "0"))


def check_height_weight_plausibility(ctx: Context) -> list[Finding]:
    """Checks groesse/gewicht as a plain number in a plausible range.
    The comma check reads the value without <ref>s, footnote templates
    and comments (parse.text_without_refs): a citation appended to a fine
    number ("185<ref>... abgerufen am 3. Mai 2019</ref>") often has a
    comma, which is no decimal comma in the value."""
    findings = []
    for field_name, label, unit, lo, hi in (
        ("groesse", "height", "cm", 100, 250),
        ("gewicht", "weight", "kg", 30, 250),
    ):
        raw = ctx.get(field_name)
        if not raw:
            continue
        text = text_without_refs(raw)
        if "," in text:
            findings.append(
                Finding(
                    f"{label}_comma_format",
                    VERY_HIGH,
                    f"{field_name}='{raw}' contains a comma -- per "
                    "documentation, numbers should be given without a comma.",
                    params=[field_name],
                )
            )
            continue
        # Only take the leading run of digits (e.g. "166<ref>...</ref>"
        # -> 166). Stripping all non-digits from the whole string would
        # also pick up unrelated digits from trailing markup, such as a
        # citation URL, and silently produce a nonsense number.
        m = re.match(r"\s*(\d+)", raw)
        if not m:
            findings.append(
                Finding(
                    f"{label}_not_numeric",
                    LOW,
                    f"{field_name}='{raw}' is not recognizable as a plain number.",
                    params=[field_name],
                )
            )
            continue
        digits = m.group(1)
        try:
            value = int(digits)
        except ValueError:
            # Python 3.11+ refuses int() on digit runs beyond a fixed
            # length (sys.get_int_max_str_digits()) to guard against
            # denial-of-service via huge numbers. A groesse/gewicht
            # value with that many digits is bogus wikitext either way,
            # so report it as unparseable instead of crashing.
            findings.append(
                Finding(
                    f"{label}_not_numeric",
                    LOW,
                    f"{field_name} contains {len(digits)} digits, too many "
                    "to parse as a plain number.",
                    params=[field_name],
                )
            )
            continue
        if not lo <= value <= hi:
            # value has lost any decimal part ("1.79" -> 1), so such a
            # number is quoted as written instead.
            if (
                field_name == "groesse"
                and (cm := _metres_as_centimetres(text)) is not None
                and lo <= cm <= hi
            ):
                message = (
                    f"{field_name}='{raw}' looks like a height in metres -- it "
                    f"should be given in whole centimetres ({cm})."
                )
            else:
                has_decimals = re.match(r"\s*\d+\.\d", text)
                shown = f"'{raw}'" if has_decimals else f"{value} {unit}"
                message = (
                    f"{field_name}={shown} is outside the plausible "
                    f"range ({lo}-{hi} {unit})."
                )
            findings.append(
                Finding(
                    f"{label}_implausible",
                    HIGH,
                    message,
                    params=[field_name],
                )
            )
    return findings


def check_infobox_braces(ctx: Context) -> list[Finding]:
    """Flags an infobox whose "{{" and "}}" don't balance. If it is never
    closed, there are no parameters (see parse.Infobox.unclosed), so this
    is the page's only finding. The finding names no parameters either:
    its suppression depends on the excerpt in the message instead."""
    if ctx.infobox is None or ctx.infobox.broken_excerpt is None:
        return []
    excerpt = " ".join(ctx.infobox.broken_excerpt.split())
    if ctx.infobox.unclosed:
        message = (
            "The infobox is never closed: a '}}' is missing, either at its end "
            f"or in a template inside it. It starts with: '{excerpt}'"
        )
        note = (
            "Wikipedia doesn't show the infobox at all, only its wikitext. The "
            "other rules can't check it until this is fixed."
        )
    else:
        message = f"An extra '}}}}' ends the infobox too early, near: '{excerpt}'"
        note = (
            "Any parameters after it are lost and appear as text in the "
            "article, which can cause further findings here."
        )
    return [Finding("infobox_braces_unbalanced", VERY_HIGH, message, note=note)]


def check_multiple_infoboxes(ctx: Context) -> list[Finding]:
    """Flags a page with more than one Infobox Leichtathlet, once however
    many there are. If one of them is never closed, parse.Infobox has no
    calls at all, so only check_infobox_braces reports the page. The
    finding names no parameters: its suppression depends on the number of
    infoboxes in the message instead."""
    if ctx.infobox is None or (count := len(ctx.infobox.calls)) < 2:
        return []
    return [
        Finding(
            "infobox_multiple",
            MEDIUM,
            f"The article contains {count} Infobox Leichtathlet templates instead "
            "of one.",
            note="All other rules only check the first one.",
        )
    ]


# The 24 parameters in the TemplateData of Vorlage:Infobox Leichtathlet
# (December 2026), in its exact letter case, plus "ß": the template reads
# that one too (a display switch for Swiss articles), but TemplateData
# doesn't list it.
KNOWN_PARAMETERS = frozenset(
    {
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
    }
)
_KNOWN_PARAMETERS_BY_LOWERCASE = {name.lower(): name for name in KNOWN_PARAMETERS}

# The documented names spell umlauts out ("groesse"), so "größe" is only
# recognizable as a near miss once it's spelled out too.
_SPELL_OUT_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

# Strict enough to suggest only likely typos ("medallien"), not a known
# name that merely shares a word ("karrierebeginn", "sterbetag").
_SIMILAR_NAME_CUTOFF = 0.8

# The number a value without a name gets as its name ("| foo" is the same
# as "| 1 = foo"). At most two digits, so a year isn't mistaken for one.
_UNNAMED_VALUE_RE = re.compile(r"[1-9][0-9]?")

_MAX_QUOTED_VALUE_LENGTH = 60


def _similar_parameter(name: str) -> str | None:
    """The known parameter `name` is most likely a typo of, if any."""
    close = difflib.get_close_matches(
        name.lower().translate(_SPELL_OUT_UMLAUTS),
        _KNOWN_PARAMETERS_BY_LOWERCASE,
        n=1,
        cutoff=_SIMILAR_NAME_CUTOFF,
    )
    return _KNOWN_PARAMETERS_BY_LOWERCASE[close[0]] if close else None


def _shortened(value: str) -> str:
    """`value` on one line, cut off if long: a stray value can be
    anything, up to a whole medal table."""
    text = " ".join(value.split())
    if len(text) <= _MAX_QUOTED_VALUE_LENGTH:
        return text
    return text[:_MAX_QUOTED_VALUE_LENGTH].rstrip() + "..."


def check_parameter_names(ctx: Context) -> list[Finding]:
    """Flags parameters the template doesn't know. It silently ignores
    them, so the value never shows up in the infobox, and no other rule
    looks at it either. Names are case-sensitive: "Status" is a different,
    unknown parameter, but the intended one is certain, so it gets its own,
    more severe finding instead of parameter_unknown. Empty parameters are
    ignored, since they'd show nothing anyway."""
    findings = []
    for name in ctx.params:
        if name in KNOWN_PARAMETERS or not ctx.get(name):
            continue
        if correct_name := _KNOWN_PARAMETERS_BY_LOWERCASE.get(name.lower()):
            findings.append(
                Finding(
                    "parameter_wrong_case",
                    HIGH,
                    f"The parameter name '{name}' is in the wrong letter case: "
                    f"it must be written '{correct_name}'.",
                    params=[name],
                    note=(
                        "Parameter names are case-sensitive, so the infobox "
                        "ignores this value."
                    ),
                )
            )
            continue
        if _UNNAMED_VALUE_RE.fullmatch(name):
            message = (
                f"The value '{_shortened(ctx.get(name))}' is given without a "
                "parameter name (expected '| name = value')."
            )
        else:
            message = f"The infobox has no parameter named '{name}'."
            if similar := _similar_parameter(name):
                message += f" Did you mean '{similar}'?"
        findings.append(
            Finding(
                "parameter_unknown",
                MEDIUM,
                message,
                params=[name],
                note="The infobox ignores this value.",
            )
        )
    return findings


def check_duplicated_parameters(ctx: Context) -> list[Finding]:
    """Flags parameters set more than once if that loses a value:
    MediaWiki only uses the last one, even if it is empty. Repeating the
    same value or an empty parameter is harmless. Needs ctx.infobox, since
    ctx.params only holds the last values."""
    if ctx.infobox is None:
        return []
    values_by_name: dict[str, list[str]] = {}
    for name, value in ctx.infobox.ordered_params:
        values_by_name.setdefault(name, []).append(value)
    findings = []
    for name, (*earlier, last) in values_by_name.items():
        # dict.fromkeys: each lost value once, in the order written.
        lost = tuple(dict.fromkeys(v for v in earlier if v and v != last))
        if not lost:
            continue
        used = f"'{_shortened(last)}'" if last else "which is empty"
        quoted = ", ".join(f"'{_shortened(value)}'" for value in lost)
        note = None
        if _UNNAMED_VALUE_RE.fullmatch(name):
            note = (
                "Values without a parameter name ('| value') are numbered "
                "'1', '2', ... and can collide with a parameter of that name."
            )
        findings.append(
            Finding(
                "parameter_duplicated",
                MEDIUM,
                f"The parameter '{name}' is set more than once with different "
                f"values. Only the last one counts, {used}; lost: {quoted}.",
                params=[name],
                note=note,
                extra_values=lost,
            )
        )
    return findings


# All-lowercase codes ("ger") count too: the infobox looks them up just
# the same and they render wrong, so they belong to the wrong-case check
# rather than to the plain-text format hint -- but only if the uppercase
# template exists, since short words ("ohne") match as well (see
# _is_lowercase_plain_text). Mixed case ("Peru") never counts, since that
# is how country names written as plain text look.
_BARE_NATION_CODE_RE = re.compile(r"^([A-Z]{2,4}|[a-z]{2,4})(-\d{3,4})?$")


def _is_parser_function(template_name: str) -> bool:
    """Whether a {{...}} name is a parser function or magic word
    ("lc:GER", "#if:x") rather than a template. Those render fine but
    have no Vorlage: page, so looking one up would report a working
    value as an unknown nation code."""
    return template_name.startswith("#") or ":" in template_name


def _nation_template_names(nation: str) -> list[str]:
    """The {{...}} calls in a 'nation' value, without those in a <ref> or
    a footnote/citation template ("{{GER}}<ref>{{Internetquelle|...}}
    </ref>" -> ["GER"]; see parse.text_without_refs): a citation's
    templates are no nation codes."""
    return extract_template_names(text_without_refs(nation))


def _footnoted_nation_code(nation: str) -> str | None:
    """The bare code in a value like "KEN<ref>...</ref>", else None. The
    infobox can't look it up because of the footnote, unlike
    "{{KEN}}<ref>...</ref>", which renders fine."""
    code = text_before_footnote(nation)
    return code if code and _BARE_NATION_CODE_RE.match(code) else None


def nation_codes_to_check(nation):
    """Returns the template-name candidates worth existence-checking for
    a raw 'nation' field value: extracted {{XXX}} calls (minus parser
    functions and magic words, and templates in footnotes, see
    _nation_template_names), or the value itself if it looks like a
    bare ISO-3166-1-style code, without a footnote after it (which decides
    whether the footnote is to blame, see check_nation_code). Shared
    between check_nation_code and the scan/check drivers, which need the
    same list to pre-fetch Vorlage: existence via the API (see
    nation_template_titles)."""
    if not nation:
        return []
    if template_names := _nation_template_names(nation):
        return [name for name in template_names if not _is_parser_function(name)]
    if _BARE_NATION_CODE_RE.match(nation):
        return [nation]
    if code := _footnoted_nation_code(nation):
        return [code]
    return []


# Rule IDs that need the Vorlage: existence lookup for nation codes; the
# drivers skip that (costly) lookup only if all of them are skipped.
NATION_EXISTENCE_RULE_IDS = frozenset({"nation_code_unknown", "nation_code_wrong_case"})


def nation_template_titles(codes: list[str]) -> list[str]:
    """Returns the Vorlage: titles to existence-check for the given
    nation codes: each code as written, plus its all-uppercase spelling
    when that differs, so check_nation_code can tell a wrong-case code
    ('{{ger}}', whose 'Vorlage:Ger' doesn't exist while 'Vorlage:GER'
    does) apart from a truly unknown one."""
    titles = []
    for code in codes:
        titles.append(f"Vorlage:{code}")
        if (upper_code := code.upper()) != code:
            titles.append(f"Vorlage:{upper_code}")
    return titles


def _is_lowercase_plain_text(
    nation: str, codes: list[str], nation_exists: dict | None
) -> bool:
    """Whether a bare all-lowercase value is plain text after all. Short
    lowercase words ("ohne", "frei") match the bare-code pattern too, so
    such a value only counts as a (wrongly cased) code if its uppercase
    template is known to exist; otherwise -- including when the lookup
    was skipped -- it's treated as plain text, not as an unknown code.
    A value whose template exists as written ("usa" -> 'Vorlage:Usa')
    renders fine and is a code either way."""
    if codes != [nation] or not nation.islower():
        return False
    if nation_exists is None:
        return True
    if nation_exists.get(f"Vorlage:{nation}") is True:
        return False
    return nation_exists.get(f"Vorlage:{nation.upper()}") is not True


def check_nation_code(ctx):
    """The 'nation' field is documented as a bare ISO-3166-1 alpha-3
    code (e.g. "ETH"), which the template auto-wraps into a flag
    template call via {{#ifexist:Vorlage:{{{nation}}}|{{{{{nation}}}}}|
    ...}}. In practice it is just as often written as an already-
    expanded flag template call directly, like "{{JAM}}" -- sometimes
    several, for athletes who changed nationality
    ("{{GDR}}<br />{{GER}}"). Both forms are valid and checked for
    existence; only values that are neither (plain text / a wikilink,
    e.g. "Philippinen" or "[[NS-Staat|Deutsches Reich]]") deviate from
    the documented convention, even though they still render fine.

    Template names are case-sensitive except for their first letter, so
    "{{ger}}" calls the nonexistent 'Vorlage:Ger'. A code that only
    exists in all-uppercase gets its own, more actionable finding naming
    the correct spelling instead of nation_code_unknown.

    A bare code with a footnote is plain text to the template. If the code
    is known to exist, the finding names the footnote as the cause."""
    nation = ctx.get("nation")
    if not nation:
        return []

    codes = nation_codes_to_check(nation)
    if not codes and _nation_template_names(nation):
        # Only parser functions/magic words ("{{lc:GER}}"): a {{...}}
        # call like any other, but nothing to look up.
        return []
    footnoted_code = _footnoted_nation_code(nation)
    if footnoted_code and (ctx.nation_exists or {}).get(f"Vorlage:{footnoted_code}"):
        return [
            Finding(
                "nation_nonstandard_format",
                LOW,
                f"nation='{nation}' -- '{footnoted_code}' is a valid code, but the "
                "footnote after it keeps the infobox from recognizing it: move "
                "the footnote out of the field.",
                params=["nation"],
                note=(
                    "The infobox looks up the whole field, footnote included, "
                    "and will likely display the raw code instead of a "
                    "flag/country name."
                ),
            )
        ]
    if (
        not codes
        or footnoted_code
        or _is_lowercase_plain_text(nation, codes, ctx.nation_exists)
    ):
        return [
            Finding(
                "nation_nonstandard_format",
                LOW,
                f"nation='{nation}' is neither a {{{{XXX}}}} flag "
                "template call nor a bare ISO-3166-1 alpha-3 code as "
                "documented -- it's plain text or a wikilink.",
                params=["nation"],
            )
        ]

    if ctx.nation_exists is None:
        return []
    findings = []
    for code in codes:
        if ctx.nation_exists.get(f"Vorlage:{code}") is not False:
            continue
        upper_code = code.upper()
        if upper_code != code and ctx.nation_exists.get(f"Vorlage:{upper_code}"):
            # Name only the code to change, not a full replacement: a call
            # may carry arguments ("{{ger|1990}}") a rewrite would drop.
            findings.append(
                Finding(
                    "nation_code_wrong_case",
                    HIGH,
                    f"nation='{nation}' -- the code '{code}' is in the wrong "
                    f"letter case: change '{code}' to '{upper_code}' "
                    f"('Vorlage:{upper_code}' exists, 'Vorlage:{code}' "
                    "does not).",
                    params=["nation"],
                    note=(
                        "Template names are case-sensitive after the first "
                        "letter, so the infobox will likely display the raw "
                        "code instead of a flag/country name."
                    ),
                )
            )
        else:
            findings.append(
                Finding(
                    "nation_code_unknown",
                    HIGH,
                    f"nation='{nation}' -- 'Vorlage:{code}' does not exist.",
                    params=["nation"],
                    note=(
                        "The infobox will likely display the raw code instead "
                        "of a flag/country name."
                    ),
                )
            )
    return findings


def discipline_candidate(disziplin: str) -> str | None:
    """Returns disziplin itself if it's a bare, unlinked value worth an
    existence check, else None. A footnote after it is left out: no title
    can contain one, so the API would reject the lookup as invalid. The
    template only auto-links 'disziplin' via
    {{#ifexist:{{{disziplin}}}|[[{{{disziplin}}}]]|
    {{{disziplin}}}}} when the value is a single bare title (no
    wikilink already in it) -- most articles with multiple disciplines
    already hand-write their own wikilinks (e.g.
    "[[100-Meter-Lauf|100 m]], [[200-Meter-Lauf|200 m]]"), for which
    this auto-link mechanism is irrelevant and shouldn't be checked."""
    if title := text_before_footnote(disziplin):
        return title
    if disziplin and "[[" not in disziplin:
        return disziplin
    return None


def check_discipline_link(ctx: Context) -> list[Finding]:
    """Flags a bare 'disziplin' value whose article doesn't exist. A
    lowercase first letter ("weitsprung") is fine, since Wikipedia
    ignores that letter's case and the lookup resolves it the same way.
    Any other case difference ("100-meter-Lauf") is a different, usually
    missing page and reported as unknown: unlike nation codes, there's
    no single obvious correct spelling to suggest. An existing article
    with a footnote after it isn't linked either, since the infobox looks
    up the footnote as part of the title."""
    disziplin = ctx.get("disziplin")
    title = discipline_candidate(disziplin)
    if not title or ctx.discipline_exists is None:
        return []
    exists = ctx.discipline_exists.get(title)
    if exists and title != disziplin:
        return [
            Finding(
                "discipline_link_unknown",
                MEDIUM,
                f"disziplin='{disziplin}' -- the article '{title}' exists, but the "
                "footnote after it keeps the infobox from linking it: move the "
                "footnote out of the field.",
                params=["disziplin"],
                note=(
                    "The infobox looks up the whole field, footnote included, "
                    "and will show it as plain unlinked text."
                ),
            )
        ]
    if exists is False:
        return [
            Finding(
                "discipline_link_unknown",
                MEDIUM,
                f"disziplin='{disziplin}' does not match an existing "
                "article, the infobox will show it as plain unlinked text.",
                params=["disziplin"],
                note="Possibly a typo.",
            )
        ]
    return []


_MEDAL_COLORS = ("gold", "silber", "bronze")


def check_medal_count_mismatch(ctx):
    """Cross-checks the individual medal entries in 'medaillen' against
    the declared totals in 'Medaillenspiegel', competition by
    competition (e.g. "Olympische Spiele", "Weltmeisterschaften"), by
    matching each side's category label via
    parse.normalize_competition_name -- see there for why the two
    fields need normalizing before they're comparable at all (different
    abbreviations, a "Leichtathletik-" prefix on one side only, ...).

    Only competitions present on BOTH sides are compared. It is common,
    and not a data error, for a competition to appear on only one side:
    'Medaillenspiegel' is conventionally restricted to senior top-tier
    competitions, while 'medaillen' may additionally list junior/youth/
    indoor/university-level results that were never meant to be
    reflected in the summary table (e.g. Usain Bolt's Commonwealth
    Games and Youth World Championships golds are listed in 'medaillen'
    but not counted in his Medaillenspiegel totals). Those competitions
    are simply not cross-checked, rather than reported as missing.

    Once a competition is confirmed present on both sides, a per-color
    count mismatch is a much stronger signal than the old grand-total
    check (it can no longer be explained away by differing competition
    tiers), so this is kept at high rather than medium confidence. A
    declared total that isn't a number is left out of the comparison
    (medal_total_not_a_number reports it instead), so a placeholder like
    "{{?}}" never poses as a declared 0 (issue #27)."""
    medaillen = ctx.get("medaillen")
    spiegel = ctx.get("Medaillenspiegel")
    if not medaillen or not spiegel:
        return []
    actual = medal_counts_by_category(medaillen)
    declared = medal_totals_by_category(spiegel)
    findings = []
    for key in sorted(set(actual) & set(declared)):
        actual_entry = actual[key]
        declared_entry = declared[key]
        diffs = [
            f"{color} {actual_entry[color]} vs. {declared_entry[color]}"
            for color in _MEDAL_COLORS
            if isinstance(declared_entry[color], int)
            and actual_entry[color] != declared_entry[color]
        ]
        if not diffs:
            continue
        findings.append(
            Finding(
                "medal_count_mismatch",
                HIGH,
                f"'{declared_entry['label']}': medal count mismatch between "
                f"'medaillen' and 'Medaillenspiegel' ({', '.join(diffs)}, "
                "individual medals listed vs. declared total).",
                params=["medaillen", "Medaillenspiegel"],
            )
        )
    return findings


def check_medal_total_not_a_number(ctx: Context) -> list[Finding]:
    """Flags a Gold/Silber/Bronze total in 'Medaillenspiegel' that isn't
    a number, e.g. "viele" or a placeholder like "{{?}}" (see
    parse._declared_total for what still counts as a number or as 0).
    Low, since it's usually a deliberate "unknown" rather than a
    contradiction; medal_count_mismatch skips that color. One finding
    per total, for every competition, whether 'medaillen' lists it or
    not."""
    findings = []
    for entry in medal_totals_by_category(ctx.get("Medaillenspiegel")).values():
        for color in _MEDAL_COLORS:
            total = entry[color]
            if not isinstance(total, str):
                continue
            findings.append(
                Finding(
                    "medal_total_not_a_number",
                    LOW,
                    f"{color.capitalize()} total '{total}' in "
                    f"'{entry['label']}' is not a number.",
                    params=["Medaillenspiegel"],
                    note="It is left out of the medal count cross-check.",
                )
            )
    return findings


def check_medal_year_implausible(ctx: Context) -> list[Finding]:
    """Flags medal entries whose year can't be real (e.g. 2105, 1799):
    almost certainly a typo, which the rules comparing medal years with
    other dates skip rather than reason about. Medium, since the year is
    wrong but nothing else in the infobox contradicts it. Only 4-digit
    years count (see parse._medal_year_candidate)."""
    years = extract_implausible_medal_years(ctx.get("medaillen"))
    if not years:
        return []
    shown = ", ".join(str(year) for year in years)
    subject = (
        f"Medal entry year {shown} is not a plausible year"
        if len(years) == 1
        else f"Medal entry years {shown} are not plausible years"
    )
    return [
        Finding(
            "medal_year_implausible",
            MEDIUM,
            f"{subject} (expected {MEDAL_YEAR_MIN}-{MEDAL_YEAR_MAX}).",
            params=["medaillen"],
            note="Likely a typo in the year of the medal entry.",
        )
    ]


def check_medal_link_year_mismatch(ctx: Context) -> list[Finding]:
    """Flags medal entries that show one year but link to the event of
    another, typically copied from another medal with only the label
    edited. Medium, since either year may be the wrong one. One finding
    per article, like medal_year_implausible."""
    mismatches = extract_medal_link_mismatches(ctx.get("medaillen"))
    if not mismatches:
        return []
    descriptions = "; ".join(
        f"'{m.entry}' shows {m.shown_year} but links to '{m.target}' ({m.target_year})"
        for m in mismatches
    )
    subject = (
        f"Medal entry {descriptions}"
        if len(mismatches) == 1
        else f"{len(mismatches)} medal entries link to another year than they "
        f"show: {descriptions}"
    )
    return [
        Finding(
            "medal_link_year_mismatch",
            MEDIUM,
            f"{subject}.",
            params=["medaillen"],
            note="Either the shown year or the link is likely wrong.",
        )
    ]


_MEDAL_ENTRY_PARTS = ("color", "year/place", "discipline")


def _describe_incomplete_medal_entry(entry: tuple[str, str, str]) -> str:
    """E.g. "'Gold | Rom 1987' has no discipline". Shows link display
    text only, since a link target's own "|" would read like a separator
    between the entry's values."""
    given = " | ".join(" ".join(visible_text(text).split()) for text in entry if text)
    missing = " and no ".join(
        part for part, text in zip(_MEDAL_ENTRY_PARTS, entry, strict=True) if not text
    )
    return f"'{given}' has no {missing}"


def check_medal_entry_incomplete(ctx: Context) -> list[Finding]:
    """Flags {{Medaillen Sommersport}} entries with only some of their
    three values (color, year/place, discipline), e.g. a truncated last
    entry. Before, such an entry was silently dropped, so neither this
    nor the other medal rules saw it (issue #25). Medium, since the
    entry is clearly broken but nothing else in the infobox contradicts
    it. One finding per article, like medal_year_implausible."""
    entries = extract_incomplete_medal_entries(ctx.get("medaillen"))
    if not entries:
        return []
    descriptions = "; ".join(_describe_incomplete_medal_entry(e) for e in entries)
    subject = (
        f"Medal entry {descriptions}"
        if len(entries) == 1
        else f"{len(entries)} medal entries are incomplete: {descriptions}"
    )
    return [
        Finding(
            "medal_entry_incomplete",
            MEDIUM,
            f"{subject} (expected {', '.join(_MEDAL_ENTRY_PARTS)}).",
            params=["medaillen"],
            note="Likely a value was deleted or never filled in.",
        )
    ]


def check_medal_event_link_without_logo(ctx: Context) -> list[Finding]:
    """Flags a "Wo=" value that links a competition the template knows by
    its plain name and would show with a logo: written as a link, the value
    isn't recognized, so the logo is missing. Only if the link's target is
    such a name and the text shown stays the same, so there is always a safe
    fix: "[[Olympische Spiele|Olympische Zwischenspiele]]" is left alone,
    as the plain name would lose the distinction. Some names are known in a
    linked form too ("[[Olympische Spiele]]"), which is fine as it is. Low,
    since only the display suffers. One finding per article, like
    medal_year_implausible."""
    aliases = ctx.medal_aliases
    if aliases is None:
        return []
    events = [
        event
        for event in extract_linked_medal_events(ctx.get("medaillen"))
        if aliases.get(event.target) == event.shown and event.value not in aliases
    ]
    if not events:
        return []
    fixes = "; ".join(f"'Wo={e.value}' -> 'Wo={e.target}'" for e in events)
    subject = (
        "A competition is shown without its logo because its name is linked"
        if len(events) == 1
        else f"{len(events)} competitions are shown without their logo because "
        "their names are linked"
    )
    return [
        Finding(
            "medal_event_link_without_logo",
            LOW,
            f"{subject}. Use the plain name instead: {fixes}.",
            params=["medaillen"],
            note=(
                "The template then adds the logo and the link itself; the text "
                "shown stays the same."
            ),
        )
    ]


def _split_medal_years(ctx: Context) -> tuple[list[int], list[int]]:
    """The plausible medal years up to today and those in the future, so
    that rules comparing medal years with other dates never reason about
    a year check_medal_year_in_future already reports as wrong."""
    past: list[int] = []
    future: list[int] = []
    for year in extract_medal_years(ctx.get("medaillen")):
        in_future = _is_in_future(ctx, (date(year, 1, 1), date(year, 12, 31)))
        (future if in_future else past).append(year)
    return past, future


def check_medal_year_in_future(ctx: Context) -> list[Finding]:
    """Flags medal entries from a year that hasn't begun yet. Years
    after MEDAL_YEAR_MAX are left to check_medal_year_implausible. One
    finding per article, like that rule."""
    _, future_years = _split_medal_years(ctx)
    if not future_years:
        return []
    years = sorted(set(future_years))
    shown = ", ".join(str(year) for year in years)
    subject = (
        f"Medal entry year {shown} is"
        if len(years) == 1
        else f"Medal entry years {shown} are"
    )
    return [
        Finding(
            "medal_year_in_future",
            HIGH,
            f"{subject} in the future.",
            params=["medaillen"],
            note="Likely a typo in the year of the medal entry.",
        )
    ]


def check_medal_year_before_birth(ctx):
    birth = date_range(parse_date(ctx.get("geburtstag")))
    if not birth:
        return []
    years, _ = _split_medal_years(ctx)
    if not years:
        return []
    earliest_medal = min(years)
    age_at_first_medal = earliest_medal - birth[1].year
    if age_at_first_medal < 0:
        return [
            Finding(
                "medal_before_birth",
                HIGH,
                f"Earliest year found in the medals section "
                f"({earliest_medal}) is before the birth year.",
                params=["geburtstag", "medaillen"],
            )
        ]
    if age_at_first_medal < 10:
        return [
            Finding(
                "medal_implausibly_young",
                LOW,
                f"Earliest year found in the medals section "
                f"({earliest_medal}) implies an age of only about "
                f"{age_at_first_medal} years.",
                params=["geburtstag", "medaillen"],
            )
        ]
    return []


def check_career_end_before_medal(ctx: Context) -> list[Finding]:
    """Flags a career end (karriereende) that lies entirely before the
    year of the most recent medal. Medal entries only carry a year, so a
    medal in the career end's own year is never flagged, and a value
    naming several years (a season "2004/05", a comeback) counts by its
    latest year (see latest_career_end_year). Medium rather than high: a
    comeback after a declared retirement is rare but real."""
    career_end = latest_career_end_year(ctx.get("karriereende"))
    years, _ = _split_medal_years(ctx)
    if career_end is None or not years:
        return []
    latest_medal = max(years)
    if career_end >= latest_medal:
        return []
    return [
        Finding(
            "career_end_before_medal",
            MEDIUM,
            f"Career end ({ctx.get('karriereende')}) is before the most recent "
            f"year found in the medals section ({latest_medal}).",
            params=["karriereende", "medaillen"],
            note=(
                "Either the career end or the medal year is likely wrong, "
                "unless the athlete made a comeback after retiring or the "
                "medal is from a masters/senior event."
            ),
        )
    ]


# ---------------------------------------------------------------------
# Image
# ---------------------------------------------------------------------


def check_image_missing(ctx: Context) -> list[Finding]:
    """Flags an image (bild) whose file exists neither on German Wikipedia
    nor on Wikimedia Commons, e.g. after a deletion or due to a typo."""
    if ctx.image_exists is None:
        return []
    return [
        Finding(
            "image_missing",
            HIGH,
            f"The image file '{title}' (bild) does not exist on German "
            "Wikipedia or Wikimedia Commons.",
            params=["bild"],
            note=(
                "The infobox shows a red link or the plain file name instead "
                "of an image. The file name may be misspelled, or the file "
                "was renamed or deleted."
            ),
        )
        for title in image_file_titles(ctx.get("bild"))
        if ctx.image_exists.get(title) is False
    ]


def check_caption_without_image(ctx: Context) -> list[Finding]:
    """Flags a caption (bildbeschreibung) given without an image (bild):
    the template only renders the caption together with an image, so
    on its own it is dead content that never shows up."""
    if ctx.get("bildbeschreibung") and not ctx.get("bild"):
        return [
            Finding(
                "caption_without_image",
                LOW,
                "Image caption (bildbeschreibung) is given, but no image (bild).",
                params=["bildbeschreibung", "bild"],
                note="The infobox only shows the caption together with an image.",
            )
        ]
    return []


# ---------------------------------------------------------------------
# Recency (low priority)
# ---------------------------------------------------------------------


def check_outdated_update_while_active(ctx: Context) -> list[Finding]:
    update = date_range(parse_date(ctx.get("update")))
    if _status_code(ctx) == "a" and update:
        age_years = (_today(ctx) - update[1]).days / 365.25
        if age_years > 5:
            # Cut off, not rounded: 6.9 years aren't "more than 7".
            return [
                Finding(
                    "update_outdated",
                    LOW,
                    f"status='{ctx.get('status')}' (active), but the last update "
                    f"({ctx.get('update')}) is more than {int(age_years)} "
                    "years old.",
                    params=["status", "update"],
                )
            ]
    return []


# Every check function, mapped to the rule IDs it can emit. Needed to
# skip a check entirely when all of its IDs are disabled/suppressed
# (users only ever name rule IDs, and one function can emit several).
CHECK_RULE_IDS: dict[Callable[[Context], list[Finding]], frozenset[str]] = {
    check_death_date_with_non_deceased_status: frozenset(
        {"death_date_with_non_deceased_status"}
    ),
    check_status_deceased_without_death_date: frozenset(
        {"status_deceased_without_death_date"}
    ),
    check_invalid_status_code: frozenset(
        {
            "status_code_spelled_out",
            "invalid_status_code",
            "status_code_wrong_case",
        }
    ),
    check_deceased_but_living_person_category: frozenset(
        {"deceased_but_living_person_category"}
    ),
    check_dates_before_birth: frozenset(row[0] for row in _DATE_BEFORE_BIRTH_CHECKS),
    check_dates_in_future: frozenset(row[0] for row in _FUTURE_DATE_CHECKS),
    check_date_values: frozenset({"date_impossible", "date_unparseable"}),
    check_career_end_despite_active: frozenset({"career_end_despite_active"}),
    check_career_end_with_unknown_status: frozenset({"career_end_with_unknown_status"}),
    check_career_end_despite_paused: frozenset({"career_end_despite_paused"}),
    check_career_end_before_national_squad: frozenset(
        {"career_end_before_national_squad"}
    ),
    check_implausible_age_at_death: frozenset({"implausible_age_at_death"}),
    check_age_contradicts_birth_date: frozenset({"age_contradicts_birth_date"}),
    check_current_age_despite_death_date: frozenset({"current_age_despite_death_date"}),
    check_national_squad_before_birth: frozenset(
        {"national_squad_before_birth", "national_squad_implausibly_young"}
    ),
    check_height_weight_plausibility: frozenset(
        f"{label}_{kind}"
        for label in ("height", "weight")
        for kind in ("comma_format", "not_numeric", "implausible")
    ),
    check_infobox_braces: frozenset({"infobox_braces_unbalanced"}),
    check_multiple_infoboxes: frozenset({"infobox_multiple"}),
    check_parameter_names: frozenset({"parameter_unknown", "parameter_wrong_case"}),
    check_duplicated_parameters: frozenset({"parameter_duplicated"}),
    check_nation_code: frozenset(
        {"nation_nonstandard_format", *NATION_EXISTENCE_RULE_IDS}
    ),
    check_discipline_link: frozenset({"discipline_link_unknown"}),
    check_medal_count_mismatch: frozenset({"medal_count_mismatch"}),
    check_medal_total_not_a_number: frozenset({"medal_total_not_a_number"}),
    check_medal_year_implausible: frozenset({"medal_year_implausible"}),
    check_medal_link_year_mismatch: frozenset({"medal_link_year_mismatch"}),
    check_medal_entry_incomplete: frozenset({"medal_entry_incomplete"}),
    check_medal_event_link_without_logo: frozenset({"medal_event_link_without_logo"}),
    check_medal_year_in_future: frozenset({"medal_year_in_future"}),
    check_medal_year_before_birth: frozenset(
        {"medal_before_birth", "medal_implausibly_young"}
    ),
    check_career_end_before_medal: frozenset({"career_end_before_medal"}),
    check_image_missing: frozenset({"image_missing"}),
    check_caption_without_image: frozenset({"caption_without_image"}),
    check_outdated_update_while_active: frozenset({"update_outdated"}),
}

ALL_RULES = list(CHECK_RULE_IDS)


def run_all_checks(
    params,
    categories=None,
    today=None,
    nation_exists=None,
    discipline_exists=None,
    image_exists=None,
    skip_rules: frozenset[str] = frozenset(),
):
    """Shorthand for run_checks that builds the Context itself, for
    callers that only have the parsed params."""
    ctx = Context(
        params=params,
        categories=categories or [],
        today=today,
        nation_exists=nation_exists,
        discipline_exists=discipline_exists,
        image_exists=image_exists,
    )
    return run_checks(ctx, skip_rules)


def run_checks(ctx: Context, skip_rules: frozenset[str] = frozenset()) -> list[Finding]:
    """Runs every rule in ALL_RULES against the given context and
    returns all findings, sorted from most to least severe. A check
    function is skipped entirely if every rule ID it can emit is in
    `skip_rules` (disabled or suppressed); one that only partly is
    still runs, but its findings for skipped IDs are dropped here, so a
    skipped ID behaves the same whether or not it shares a function
    with other IDs."""
    findings: list[Finding] = []
    for rule, rule_ids in CHECK_RULE_IDS.items():
        if rule_ids <= skip_rules:
            continue
        findings.extend(f for f in rule(ctx) if f.rule_id not in skip_rules)
    findings.sort(key=lambda f: SEVERITY_ORDER[f.severity])
    return findings
