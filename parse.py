"""Extracts the parameters of an Infobox Leichtathlet embedding from
wikitext, and provides a small helper to parse (possibly incomplete)
date values."""

import calendar
import re
from collections import namedtuple
from datetime import date
from typing import Any

import mwparserfromhell

# Real (German) template name, lowercased -- do not translate.
TEMPLATE_NAMES = {"infobox leichtathlet"}

# German month names, as they appear in the infobox's date fields.
# Includes Austrian German variants ("Jänner"/"Feber" for
# January/February) -- both spellings are in active real-world use for
# Austrian athletes' birth/death dates (found live on German Wikipedia,
# e.g. Herma Bauma's "23. Jänner 1915"), and treating them as
# unrecognized silently disables every date-based rule for that field.
MONTHS = {
    "januar": 1,
    "jänner": 1,
    "jaenner": 1,
    "februar": 2,
    "feber": 2,
    "märz": 3,
    "maerz": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "dezember": 12,
}

# Year is required, month/day may be unknown (None).
DateParts = namedtuple("DateParts", ["year", "month", "day"])


_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _normalize_template_name(name):
    text = _COMMENT_RE.sub("", str(name))
    return text.strip().replace("_", " ").lower()


def _positional_params(tmpl: Any) -> list[Any]:
    """Returns tmpl's numbered positional params (those whose name is a
    plain digit string, e.g. "1", "2", ...), sorted by that number.
    A param name that's a digit string too long for int() to parse
    (Python 3.11+'s sys.get_int_max_str_digits(), 4300 by default) is
    bogus wikitext either way, so it's excluded rather than crashing
    the whole parse."""
    indexed = []
    for p in tmpl.params:
        name = str(p.name).strip()
        if not name.isdigit():
            continue
        try:
            index = int(name)
        except ValueError:
            continue
        indexed.append((index, p))
    indexed.sort(key=lambda pair: pair[0])
    return [p for _, p in indexed]


def find_infobox(wikitext):
    """Returns the first mwparserfromhell template object for Infobox
    Leichtathlet in wikitext, or None."""
    code = mwparserfromhell.parse(wikitext)
    for template in code.filter_templates():
        if _normalize_template_name(template.name) in TEMPLATE_NAMES:
            return template
    return None


def extract_params(template):
    """Converts a template object into a dict {param_name: value_string}.
    Values are returned as raw text (including any wiki links/templates
    they contain), with HTML comments and surrounding whitespace
    stripped. Comments are common right after an empty field (e.g.
    "| karriereende = <!-- Medaillen -->" as a section divider) and
    must not be mistaken for an actual value."""
    params = {}
    for param in template.params:
        name = str(param.name).strip()
        value = _COMMENT_RE.sub("", str(param.value)).strip()
        if value:
            params[name] = value
    return params


def parse_infobox_params(wikitext):
    """Combines find_infobox + extract_params. Returns None if the
    template wasn't found."""
    template = find_infobox(wikitext)
    if template is None:
        return None
    return extract_params(template)


def extract_template_names(value):
    """Returns the names of all top-level {{...}} template calls found
    in a raw field value, e.g. "{{GDR}}<br />{{GER}}" -> ["GDR", "GER"].
    Real-world 'nation' values are almost always a flag template call
    like this rather than a bare ISO-3166 code, despite what the
    template documentation's copy-paste example suggests."""
    if not value:
        return []
    code = mwparserfromhell.parse(value)
    return [str(t.name).strip() for t in code.filter_templates()]


def _iter_medal_entries(value):
    """Yields (color_param, year_place_param, discipline_param) triples
    for every entry across all {{Medaillen Sommersport|...}} calls in a
    'medaillen' field value, per the template's documented copy-paste
    pattern (positional args repeat in groups of 3, after a named
    "Wo=" argument that is excluded here since it isn't positional)."""
    if not value:
        return
    code = mwparserfromhell.parse(value)
    for tmpl in code.filter_templates(recursive=True):
        if _normalize_template_name(tmpl.name) != "medaillen sommersport":
            continue
        positional = _positional_params(tmpl)
        for i in range(0, len(positional) - 2, 3):
            yield positional[i], positional[i + 1], positional[i + 2]


def extract_medal_years(value):
    """Extracts years specifically from the "Jahr Ort" argument of each
    medal entry. Ignores the discipline/event text and link targets
    entirely, which can otherwise contain unrelated numbers that merely
    look like years (e.g. a typo such as "1950 m Staffel", or a link
    target like "...von 1951 bis 1990...").

    Matches any 4-digit run rather than restricting to a "plausible"
    range like 1800-2099: since the surrounding scan already isolates
    the "Jahr Ort" argument specifically, a 4-digit number there is a
    year, however implausible (e.g. a typo like "1023" for "2023").
    Excluding such years here would silently disable
    rules.check_medal_year_before_birth for exactly the typo'd values
    it exists to catch -- the same bug as issue #23's date_range
    window, applied to medal years instead of birth/death dates.

    Takes only the first year of each entry, after dropping <ref>s and
    comments: a citation's access date ("abgerufen am 2. März 2015") or a
    later number in the place name would otherwise pose as an extra,
    later medal. The first rather than a strictly leading year, since
    some entries put the place first ("Leipzig 1986")."""
    years: list[int] = []
    for _color, year_place, _discipline in _iter_medal_entries(value):
        if match := re.search(r"\d{4}", _text_without_refs(year_place.value)):
            years.append(int(match.group(0)))
    return years


def _text_without_refs(value: Any) -> str:
    """The visible text of a value (e.g. a medal entry's "Jahr Ort"
    argument), without <ref>...</ref> footnotes and HTML comments."""
    code = mwparserfromhell.parse(str(value))
    for node in list(code.filter_tags(recursive=False)):
        if str(node.tag).strip().lower() == "ref":
            code.remove(node)
    for comment in list(code.filter_comments(recursive=False)):
        code.remove(comment)
    return visible_text(str(code))


_LEICHTATHLETIK_PREFIX_RE = re.compile(r"(?i)leichtathletik[-\s]*")
_WM_EM_RE = re.compile(r"\b(wm|em)\b")
_WM_EM_EXPANSION = {"wm": "weltmeisterschaften", "em": "europameisterschaften"}

# Real-world synonyms that generic normalization (below) can't derive:
# either a genuine rename of the same competition series over time, or
# an abbreviation with a separator (a dot, or none at all) that the
# generic "Leichtathletik-"-stripping / WM|EM-expansion doesn't reach.
_MANUAL_COMPETITION_ALIASES = {
    "olympia": "olympischespiele",
    "olympischesommerspiele": "olympischespiele",
    "olympzwischenspiele": "olympischezwischenspiele",
    "panamerikspiele": "panamerikanischespiele",
    "sommeruniversiade": "universiade",
    # World Athletics renamed the "Junior" age-group championships (EM
    # and WM) to "U20" in 2019; both names denote the same series
    # across an athlete's whole career.
    "junioreneuropameisterschaften": "u20europameisterschaften",
    "juniorenweltmeisterschaften": "u20weltmeisterschaften",
}


def normalize_competition_name(label):
    """Canonicalizes a competition/category label from either
    'Medaillenspiegel' (e.g. "Europameisterschaften") or a medal entry's
    'Wo' value (e.g. "Leichtathletik-EM") into a comparable key, so the
    two fields' competitions can be matched up despite using different
    naming conventions for the same thing.

    Empirically, 'Wo' values are very often prefixed with
    "Leichtathletik-" (the template is shared across many sports) and/or
    abbreviate "Europameisterschaften"/"Weltmeisterschaften" as "EM"/
    "WM", while 'Medaillenspiegel' entries typically do neither -- e.g.
    "Leichtathletik-Hallen-WM" vs. "Hallenweltmeisterschaften". A
    handful of further real-world synonyms that aren't derivable by a
    generic rule (retired age-group naming, "Olympia" vs. "Olympische
    Spiele", ...) are listed explicitly in
    _MANUAL_COMPETITION_ALIASES."""
    if not label:
        return ""
    text = _LEICHTATHLETIK_PREFIX_RE.sub("", label).lower().strip()
    text = text.replace(".", "")
    text = _WM_EM_RE.sub(lambda m: _WM_EM_EXPANSION[m.group(1)], text)
    key = re.sub(r"[-\s]+", "", text)
    return _MANUAL_COMPETITION_ALIASES.get(key, key)


def _category_label_text(value):
    """Renders a raw 'Wo' category value down to a plain competition
    name, for use as a matching label. Real-world 'Wo' values sometimes
    carry more than just the name: a decorative icon link (e.g.
    "[[Datei:Olympic rings ...svg|30px]] [[Olympische Sommerspiele|
    Olympische Spiele]]") or a trailing {{MedaillenLand|...}} call
    noting that some medals in that group were won for a different
    national team. Both must be stripped out, or they corrupt the
    extracted label or leave stray whitespace behind."""
    if not value:
        return ""
    code = mwparserfromhell.parse(value)
    # Non-recursive: removing a top-level template (e.g. {{MedaillenLand
    # | {{DDR}} }}) already takes any nested templates with it, and
    # asking to remove those separately afterwards raises ValueError
    # since they're no longer present in the tree.
    #
    # list(...) is required, not just stylistic: filter_templates/
    # filter_wikilinks return a lazy view over the wikicode tree, and
    # remove()/replace() below mutate that same tree while iterating --
    # without materializing the results first, nodes get skipped.
    for tmpl in list(code.filter_templates(recursive=False)):
        code.remove(tmpl)
    for link in list(code.filter_wikilinks(recursive=True)):
        title = str(link.title).strip()
        if title.lower().startswith(("datei:", "file:", "bild:", "image:")):
            code.remove(link)
            continue
        display = str(link.text).strip() if link.text else title
        code.replace(link, display)
    return " ".join(str(code).split())


def medal_counts_by_category(value):
    """Groups individual medal entries from a 'medaillen' field by
    competition, using each {{Medaillen Sommersport|Wo=...}} call's 'Wo'
    argument as the category label (in practice, a single call never
    mixes entries from different competitions). Returns
    {category_key: {"label": str, "gold": n, "silber": n, "bronze": n}},
    where category_key is normalize_competition_name(label) and "label"
    is the (cleaned) raw label, kept for display in messages."""
    result: dict[str, dict[str, Any]] = {}
    if not value:
        return result
    code = mwparserfromhell.parse(value)
    for tmpl in code.filter_templates(recursive=True):
        if _normalize_template_name(tmpl.name) != "medaillen sommersport":
            continue
        if not tmpl.has("Wo"):
            continue
        label = _category_label_text(str(tmpl.get("Wo").value))
        if not label:
            continue
        key = normalize_competition_name(label)
        positional = _positional_params(tmpl)
        entry = result.setdefault(
            key, {"label": label, "gold": 0, "silber": 0, "bronze": 0}
        )
        for i in range(0, len(positional) - 2, 3):
            color = str(positional[i].value).strip().lower()
            if color in entry:
                entry[color] += 1
    return result


def _leading_int(text: str) -> int | None:
    """Parses the leading run of digits in text as an int, or returns
    None if there isn't one. Guards against Python 3.11+'s int()
    refusing digit runs beyond a fixed length
    (sys.get_int_max_str_digits(), 4300 by default) -- a value with
    that many digits is bogus wikitext either way, so it's treated the
    same as "no digits found" rather than raising."""
    m = re.match(r"\d+", text)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


def medal_totals_by_category(value):
    """Groups the declared Gold/Silber/Bronze totals from a
    'Medaillenspiegel' field by competition, using each
    {{Medaillenspiegel|Art der Medaillen|Gold|Silber|Bronze}} call's
    first positional argument as the category label. Returns
    {category_key: {"label": str, "gold": n, "silber": n, "bronze": n}},
    same shape as medal_counts_by_category so the two can be compared
    key by key."""
    result: dict[str, dict[str, Any]] = {}
    if not value:
        return result
    code = mwparserfromhell.parse(value)
    for tmpl in code.filter_templates(recursive=True):
        if _normalize_template_name(tmpl.name) != "medaillenspiegel":
            continue
        positional = _positional_params(tmpl)
        if len(positional) < 4:
            continue
        label = str(positional[0].value).strip()
        if not label:
            continue
        key = normalize_competition_name(label)
        entry = result.setdefault(
            key, {"label": label, "gold": 0, "silber": 0, "bronze": 0}
        )
        for color, param in zip(
            ("gold", "silber", "bronze"), positional[1:4], strict=True
        ):
            n = _leading_int(str(param.value).strip())
            if n is not None:
                entry[color] += n
    return result


def visible_text(value):
    """Renders wikilinks down to their visible display text, dropping
    the link target. Without this, scanning raw wikitext for e.g. year
    numbers can pick up digits that only appear in a link's target/
    anchor (such as a section link like
    "[[...#...von 1951 bis 1990...|Leipzig 1986]]"), not in what is
    actually displayed."""
    if not value:
        return ""
    code = mwparserfromhell.parse(value)
    for link in code.filter_wikilinks(recursive=True):
        display = str(link.text) if link.text else str(link.title)
        code.replace(link, display)
    return str(code)


# At the start of the value, but trailing text ("2020-05-12 (Halle)") is
# allowed, so an impossible month or day there is still recognized as one
# instead of the value falling through to its leading year.
_ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?![\d-])")
_GERMAN_DATE_RE = re.compile(r"(\d{1,2})\.\s*([A-Za-zäöüÄÖÜß]+)\s+(\d{3,4})")
# Month and year without a day ("Juni 2021"), optionally narrowed down
# within the month ("Ende Februar 2025"). Only at the very start, like a
# leading year, so that e.g. "2004 (Mai 2006 ...)" still reads as 2004.
_MONTH_YEAR_RE = re.compile(
    r"(?:(?:Anfang|Mitte|Ende)\s+)?([A-Za-zäöüÄÖÜß]+)\s+(\d{3,4})\b", re.IGNORECASE
)
# A year narrowed down the same way, without a month ("Ende 2019"); read
# as the whole year.
_PART_OF_YEAR_RE = re.compile(r"(?:Anfang|Mitte|Ende)\s+(\d{3,4})\b", re.IGNORECASE)
# Leading year only -- deliberately not anchored at the end, since
# fields like nationalkader often trail off with extra context, e.g.
# "2002 {{SVN}}" (switched national team) or "1955-1972" (start-end
# range, where the start year is what we care about).
_YEAR_ONLY_RE = re.compile(r"^(\d{3,4})\b")
_DATUM_TEMPLATE_RE = re.compile(r"\{\{\s*DATUM\s*\|([^}]*)\}\}", re.IGNORECASE)


def _calendar_date_parts(year: int, month: int, day: int) -> DateParts | None:
    """DateParts for a full date, or None if month or day don't exist
    (month 13, 31 February, 29 February outside a leap year, month or
    day 0). Such a value is treated exactly like an unrecognized format,
    i.e. "unparseable", rather than handed on as a bogus date. Only the
    month and day are checked: the year is left alone on purpose, see
    date_range."""
    if not 1 <= month <= 12:
        return None
    if not 1 <= day <= calendar.monthrange(year, month)[1]:
        return None
    return DateParts(year, month, day)


def _parse_date_unchecked(value: str) -> DateParts | None:
    """parse_date without the calendar check: a full date comes back as
    written, even if it doesn't exist (DateParts(1995, 2, 31))."""
    if not value:
        return None

    text = value.strip()

    m = _DATUM_TEMPLATE_RE.search(text)
    if m:
        inner = [p.strip() for p in m.group(1).split("|")]
        nums = [p for p in inner if re.match(r"^\d{1,4}$", p)]
        if len(nums) >= 3:
            day, month, year = (int(n) for n in nums[:3])
            return DateParts(year, month, day)
        text = re.sub(_DATUM_TEMPLATE_RE, "", text).strip()

    # Resolve wikilinks like [[12. März]] [[1995]] to plain text
    text = re.sub(r"\[\[([^\]|]*\|)?([^\]]*)\]\]", r"\2", text)
    text = text.strip()

    m = _ISO_DATE_RE.match(text)
    if m:
        year, month, day = (int(x) for x in m.groups())
        return DateParts(year, month, day)

    m = _GERMAN_DATE_RE.search(text)
    if m:
        day_str, month_str, year_str = m.groups()
        if german_month := MONTHS.get(month_str.lower()):
            return DateParts(int(year_str), german_month, int(day_str))

    m = _MONTH_YEAR_RE.match(text)
    if m:
        month_str, year_str = m.groups()
        if german_month := MONTHS.get(month_str.lower()):
            return DateParts(int(year_str), german_month, None)

    m = _PART_OF_YEAR_RE.match(text) or _YEAR_ONLY_RE.match(text)
    if m:
        return DateParts(int(m.group(1)), None, None)

    return None


def parse_date(value):
    """Tries to extract a DateParts tuple from an infobox date value
    (free text, ISO date, or a {{DATUM|...}} template call), with or
    without a day ("Juni 2021") or month ("2021"). Returns None if the
    format isn't recognized or the date doesn't exist in the calendar
    (e.g. "31. Februar 1995") -- that is not an error, it just means
    "not evaluable" for date-based rules."""
    parts = _parse_date_unchecked(value)
    if parts is None or parts.day is None:
        return parts
    return _calendar_date_parts(parts.year, parts.month, parts.day)


_HTML_TAG_RE = re.compile(r"<[^<>]*>")
# A numeric German date "13.01.2017" at the start of a value. parse_date
# doesn't read it (yet), but its day and month can still be checked.
_NUMERIC_DATE_RE = re.compile(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})(?!\d)")


def plain_date_text(value: str) -> str:
    """The visible text of a date value, without <ref>s, comments, link
    targets and HTML tags ("13.01.2017 <small>(Stand)</small>" ->
    "13.01.2017 (Stand)"), for checks that match a value's whole shape
    rather than searching it for a date like parse_date does."""
    return " ".join(_HTML_TAG_RE.sub(" ", _text_without_refs(value)).split())


_PLACEHOLDER_WORD_RE = re.compile(r"unbekannt|k\.\s*A\.", re.IGNORECASE)


def is_plain_note(text: str) -> bool:
    """Whether text, following a date, is just a note or punctuation
    ("", ".", ", Halle", "(Stand)") rather than a second date or a
    placeholder ("oder 2.2.1991", "? unbekannt", "(Stand 2018)"): it
    contains no digits, no "?" and no "unbekannt"/"k. A.". A date
    followed by such a note is still just that date."""
    return re.search(r"[\d?]", text) is None and not _PLACEHOLDER_WORD_RE.search(text)


def _leading_numeric_date(text: str) -> tuple[DateParts, str] | None:
    """The numeric date at the start of text (already plain_date_text),
    as written (no calendar check), and the text after it."""
    if not (m := _NUMERIC_DATE_RE.match(text)):
        return None
    day, month, year = (int(x) for x in m.groups())
    return DateParts(year, month, day), text[m.end() :].strip()


def numeric_date(value: str, *, leading_only: bool = False) -> DateParts | None:
    """The numeric date ("13.01.2017") of value, as written (no calendar
    check), or None. It must be at the start of the visible text and
    followed by nothing but a plain note ("13.01.2017, Halle", see
    is_plain_note), so "1.1.1990 oder 2.2.1991" or "13.01.2017 ?
    unbekannt" isn't mistaken for a plain date. With leading_only (for
    nationalkader, rendered as "seit <value>"), anything after the date
    is context and ignored, like parse_leading_date does."""
    if (leading := _leading_numeric_date(plain_date_text(value))) is None:
        return None
    parts, rest = leading
    if not leading_only and not is_plain_note(rest):
        return None
    return parts


def _is_impossible(parts: DateParts | None) -> bool:
    if parts is None or parts.day is None:
        return False
    return _calendar_date_parts(parts.year, parts.month, parts.day) is None


def is_impossible_date(value: str, *, leading_only: bool = False) -> bool:
    """Whether value is written as a full date that doesn't exist in the
    calendar ("31. Februar 1995", "2020-13-45", "31.02.2017"), which
    parse_date turns into None just like an unrecognized format. Lets a
    rule tell a wrong date apart from one the tool merely can't read.

    Looks at the visible text (plain_date_text), so a date inside a
    <ref> ("2004<ref>Bericht vom 31. Juni 2005</ref>") doesn't count. A
    leading numeric date is checked first, since parse_date would read a
    later date instead ("31.02.2017 (Stand 1. Mai 2017)"); if it's valid,
    the rest is still checked ("13.01.2017 (Stand 31. Februar 2017)").
    With leading_only, only the date at the start counts, the part
    parse_leading_date reads ("seit 2010 (ab 31. Februar 2013 ...)" is
    fine)."""
    text = plain_date_text(value)
    if (leading := _leading_numeric_date(text)) is not None:
        parts, rest = leading
        if _is_impossible(parts):
            return True
        return not leading_only and is_impossible_date(rest)
    if leading_only:
        text = leading_date_text(text) or ""
    return _is_impossible(_parse_date_unchecked(text))


_WIKILINK_RE = re.compile(r"\[\[([^\]|]*\|)?([^\]]*)\]\]")
_LEADING_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\b")


def parse_leading_date(value: str) -> DateParts | None:
    """Like parse_date, but only accepts a date or year at the very
    start of the value. parse_date finds a full date anywhere in the
    text, so "1999 (ab 1. Januar 2013 für Deutschland)" would read as
    2013; for a "since ..." field like nationalkader only the leading
    date is the start, and anything else means "not evaluable"."""
    text = leading_date_text(value)
    return parse_date(text) if text is not None else None


def leading_date_text(value: str) -> str | None:
    """The text of the date or year at the very start of value (without
    wikilink markup), or None if it doesn't start with one."""
    if not value:
        return None
    text = _WIKILINK_RE.sub(r"\2", value.strip()).strip()
    for pattern in (
        _DATUM_TEMPLATE_RE,
        _GERMAN_DATE_RE,
        _MONTH_YEAR_RE,
        _LEADING_ISO_DATE_RE,
        _YEAR_ONLY_RE,
    ):
        if m := pattern.match(text):
            return m.group(0)
    return None


def date_range(parts):
    """Converts DateParts (possibly with unknown month/day) into an
    (earliest_possible_date, latest_possible_date) pair of
    datetime.date. Returns None if no year is known, or the year can't
    be turned into a real datetime.date (e.g. year 0, which Python's
    date type doesn't support).

    Deliberately does *not* reject years outside some "plausible"
    window (say, 1850-2100): an implausible year -- a transposed-digit
    typo like "2233" for "2023", or a copy-paste mistake -- is exactly
    the kind of value the comparison-based rules (birth/death order,
    future-date checks, age-at-death, ...) exist to catch. Silently
    discarding it here would disable those rules for the one case they
    were meant to catch, rather than flagging it (see issue #23)."""
    if parts is None or parts.year is None:
        return None

    month_known = parts.month is not None
    day_known = parts.day is not None and month_known

    early_month = parts.month if month_known else 1
    early_day = parts.day if day_known else 1
    late_month = parts.month if month_known else 12

    # parse_date already rejects impossible months/days, so for its
    # output this only fails on a year datetime.date can't represent
    # (year 0); it also guards DateParts built by hand.
    try:
        early = date(parts.year, early_month, early_day)
    except ValueError:
        return None

    # Last day of the (latest possible) month if the day is unknown.
    late_day = (
        parts.day if day_known else calendar.monthrange(parts.year, late_month)[1]
    )
    return (early, date(parts.year, late_month, late_day))


_YEAR_TOKEN_RE = re.compile(r"(?<!\d)\d{3,4}(?!\d)")
# A season or span like "2004/05", "2004–5" or "2004-2005" (but not the
# "2004-05" of an ISO date "2004-05-12", hence the lookahead for a
# further "-").
_SEASON_RE = re.compile(r"(?<!\d)\d{4}\s*[/–-]\s*\d{1,4}(?![\d-])")


def single_year_date_range(value: str) -> tuple[date, date] | None:
    """Like date_range(parse_date(value)), but only for a value naming
    exactly one year; None for anything mentioning several ("2004
    (Halle), 2006 (Freiluft)", "2004 (Comeback 2008, endgültig 2012)")
    or a season ("2004/05"). parse_date reads such values as their first
    year, which is fine for "when did it start" fields but makes
    comparisons on a career end report contradictions that aren't there.
    Any other year in the value (even one inside a <ref>) counts, so this
    errs towards None, i.e. no finding."""
    if not value or _SEASON_RE.search(value):
        return None
    if len(_YEAR_TOKEN_RE.findall(value)) != 1:
        return None
    return date_range(parse_date(value))


# A whole value that is just a season, "2004/05", "2004/5" or "2004/2005".
_SEASON_ONLY_RE = re.compile(r"^(\d{4})\s*/\s*(\d{1,4})$")
# Separators between the parts of "2004 (Halle), 2006 (Freiluft)".
_PART_SEPARATOR_RE = re.compile(r"\s*(?:[,;]|<br\s*/?>)\s*", re.IGNORECASE)
# One such part: a date or year followed by a label without digits.
_LABELLED_PART_RE = re.compile(r"^(?P<date>[^()]+?)\s*\(\s*[^()\d]+?\s*\)$")
_COMEBACK_RE = re.compile(
    r"^(?P<date>[^()]+?)\s*\(\s*Comeback\s*:?\s*(?P<comeback>\d{4})\s*,\s*"
    r"endgültig\s*:?\s*(?P<final>\d{4})\s*\)$",
    re.IGNORECASE,
)


def _single_year(text: str) -> int | None:
    span = single_year_date_range(text)
    return span[1].year if span else None


def _season_end_year(text: str) -> int | None:
    """The end year of a season, e.g. 2005 for "2004/05", also across a
    century ("1999/00" -> 2000). The second part must be the following
    year, else it's not a season (e.g. "2004/2008") and None is
    returned."""
    if not (m := _SEASON_ONLY_RE.match(text)):
        return None
    start, short = int(m.group(1)), m.group(2)
    end = start + 1
    return end if int(short) == end % 10 ** len(short) else None


def _labelled_parts_latest_year(text: str) -> int | None:
    """The latest year of separately labelled ends, e.g. 2006 for "2004
    (Halle), 2006 (Freiluft)". Every part must be a single date or year
    with a digit-free label in parentheses."""
    parts = _PART_SEPARATOR_RE.split(text)
    if len(parts) < 2:
        return None
    years = []
    for part in parts:
        if not (m := _LABELLED_PART_RE.match(part)):
            return None
        if (year := _single_year(m.group("date"))) is None:
            return None
        years.append(year)
    return max(years)


def _comeback_final_year(text: str) -> int | None:
    """The final end of a comeback, e.g. 2012 for "2004 (Comeback 2008,
    endgültig 2012)", but only if the three years are in chronological
    order."""
    if not (m := _COMEBACK_RE.match(text)):
        return None
    first = _single_year(m.group("date"))
    comeback, final = int(m.group("comeback")), int(m.group("final"))
    if first is None or not first <= comeback <= final:
        return None
    return final


def latest_career_end_year(value: str) -> int | None:
    """The year a career ended (karriereende), read as the latest year
    where the value names several: a season ("2004/05" -> 2005), separate
    indoor/outdoor ends ("2004 (Halle), 2006 (Freiluft)" -> 2006) or a
    comeback ("2004 (Comeback 2008, endgültig 2012)" -> 2012). parse_date
    would read all of these as their first year, which makes a career
    end look earlier than it was. Years in <ref>s and comments don't
    count. Anything else naming several years ("2008 bzw. 2014", a
    comeback without a final end) or no parseable year is None, i.e. no
    finding, rather than a guess."""
    if not value:
        return None
    text = _text_without_refs(value).strip()
    if not text:
        return None
    if (year := _single_year(text)) is not None:
        return year
    return (
        _season_end_year(text)
        or _labelled_parts_latest_year(text)
        or _comeback_final_year(text)
    )
