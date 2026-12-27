"""Extracts the parameters of an Infobox Leichtathlet embedding from
wikitext, and provides a small helper to parse (possibly incomplete)
date values."""

import calendar
import functools
import html
import re
import unicodedata
from collections import namedtuple
from collections.abc import Callable, Iterator
from dataclasses import dataclass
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


def find_infoboxes(wikitext: str) -> list[Any]:
    """The mwparserfromhell template objects of every Infobox
    Leichtathlet call in wikitext, in page order. Calls inside HTML
    comments or <nowiki> aren't templates, so they don't count."""
    code = mwparserfromhell.parse(wikitext)
    return [
        template
        for template in code.filter_templates()
        if _normalize_template_name(template.name) in TEMPLATE_NAMES
    ]


def _ordered_params(template: Any) -> tuple[tuple[str, str], ...]:
    """Every (name, value) of a template call as written, including
    repeated parameters and empty values, with HTML comments (which
    MediaWiki drops even inside a name) and surrounding whitespace
    stripped."""
    return tuple(
        (
            _COMMENT_RE.sub("", str(param.name)).strip(),
            _COMMENT_RE.sub("", str(param.value)).strip(),
        )
        for param in template.params
    )


def extract_params(template: Any) -> dict[str, str]:
    """Converts a template object into a dict {param_name: value_string}.
    Values are returned as raw text (including any wiki links/templates
    they contain), with HTML comments and surrounding whitespace
    stripped. Comments are common right after an empty field (e.g.
    "| karriereende = <!-- Medaillen -->" as a section divider) and
    must not be mistaken for an actual value.

    If a parameter is repeated, the last value wins even if it is empty,
    like in MediaWiki, so empty values are only dropped afterwards."""
    last_values = dict(_ordered_params(template))
    return {name: value for name, value in last_values.items() if value}


# What the brace scan must not look into: HTML comments, and tags whose
# content MediaWiki and mwparserfromhell both take literally. A
# self-closing "<nowiki />" has no content.
_LITERAL_RE = re.compile(
    r"<!--.*?-->|<(?P<tag>"
    + "|".join(mwparserfromhell.definitions.PARSER_BLACKLIST)
    + r")(?:\s[^<>]*)?(?<!/)>.*?</(?P=tag)\s*>",
    re.DOTALL | re.IGNORECASE,
)
_BRACE_RUN_RE = re.compile(r"\{{2,}|\}{2,}")
_CALL_NAME_RE = re.compile(r"(?<=\{\{)[^|{}]+")
# A line starting with "|name =", or the same right after the call's end.
_LOST_PARAM_RE = re.compile(r"(?:\A[^\n|]*|^[ \t]*)\|[^|=\n]*=", re.MULTILINE)
_EXCERPT_LENGTH = 150


def _mask_literals(wikitext: str) -> str:
    """wikitext with everything _LITERAL_RE matches blanked out, keeping
    all positions. Comments become spaces, since they are invisible."""
    return _LITERAL_RE.sub(
        lambda m: (" " if m.group("tag") is None else ".") * len(m.group()), wikitext
    )


def _match_braces(text: str) -> tuple[dict[int, int], list[int]]:
    """Pairs up "{{"/"}}" (and "{{{"/"}}}") the way MediaWiki does: a
    closing run always closes the innermost open one. Returns {start:
    end} of every closed pair and the positions of surplus "}}"."""
    closed: dict[int, int] = {}
    surplus: list[int] = []
    open_runs: list[tuple[int, int]] = []  # (position, number of "{" left)
    for run in _BRACE_RUN_RE.finditer(text):
        position, left = run.start(), len(run.group())
        if text[position] == "{":
            open_runs.append((position, left))
            continue
        while left >= 2 and open_runs:
            start, count = open_runs.pop()
            size = min(left, count, 3)
            position += size
            left -= size
            count -= size
            closed[start + count] = position
            if count >= 2:
                open_runs.append((start, count))
        if left >= 2:
            surplus.append(position)
    return closed, surplus


def _without_calls(text: str, start: int, end: int, closed: dict[int, int]) -> str:
    """text[start:end] without the {{...}} calls in it."""
    parts = []
    while (opening := text.find("{{", start, end)) != -1:
        parts.append(text[start:opening])
        start = closed.get(opening, opening + 2)
    parts.append(text[start:end])
    return "".join(parts)


def _find_broken_braces(wikitext: str) -> tuple[str | None, bool]:
    """An excerpt of at most _EXCERPT_LENGTH characters if the braces of
    an Infobox Leichtathlet call don't balance, else None, and whether
    that call is never closed. Scans the text itself, since
    mwparserfromhell gives no hint: it returns no template at all for an
    unclosed call. The two cases:

    * the infobox, or a call nested in it, is never closed: the excerpt
      starts at the infobox;
    * a surplus "}}" ends the infobox early: the excerpt is centered on
      that place. Only recognized if the infobox's own "}}" follows
      directly or after lost parameters, so a stray "}}" elsewhere in
      the article doesn't count."""
    text = _mask_literals(wikitext)
    closed, surplus = _match_braces(text)
    for name in _CALL_NAME_RE.finditer(text):
        if _normalize_template_name(name.group()) not in TEMPLATE_NAMES:
            continue
        start = name.start() - 2
        if (end := closed.get(start)) is None:
            return wikitext[start : start + _EXCERPT_LENGTH], True
        if (stray := next((pos for pos in surplus if pos >= end), None)) is None:
            continue
        rest = _without_calls(text, end, stray, closed)
        if not rest.strip() or _LOST_PARAM_RE.search(rest.partition("{|")[0]):
            start = max(start, end - _EXCERPT_LENGTH // 2)
            return wikitext[start : start + _EXCERPT_LENGTH], False
    return None, False


@dataclass(frozen=True)
class Infobox:
    """What a page's wikitext says about its Infobox Leichtathlet: the
    parsed parameters, plus the raw details parsing loses. Deliberately
    never holds the whole page, so the cache could be reduced to the
    infobox calls (#120)."""

    calls: tuple[str, ...] = ()  # raw text of every call, in page order
    params: dict[str, str] | None = None  # of the first call; None without one
    # The first call's (name, value) pairs as written, including repeated
    # parameters and empty values.
    ordered_params: tuple[tuple[str, str], ...] = ()
    # Set if the braces don't balance, see _find_broken_braces.
    broken_excerpt: str | None = None
    # Whether they don't because the infobox is never closed, rather than
    # closed too early. MediaWiki then shows no infobox at all, so there
    # are no calls and params, whatever mwparserfromhell makes of it.
    unclosed: bool = False


def parse_infobox(wikitext: str) -> Infobox:
    """Everything the rules need to know about a page's infobox. Without
    an infobox, all fields are empty."""
    broken_excerpt, unclosed = _find_broken_braces(wikitext)
    if unclosed:
        return Infobox(broken_excerpt=broken_excerpt, unclosed=True)
    templates = find_infoboxes(wikitext)
    first = templates[0] if templates else None
    return Infobox(
        calls=tuple(str(template) for template in templates),
        params=extract_params(first) if first is not None else None,
        ordered_params=_ordered_params(first) if first is not None else (),
        broken_excerpt=broken_excerpt,
    )


def parse_infobox_params(wikitext: str) -> dict[str, str] | None:
    """Only the parameters of parse_infobox: None if the template wasn't
    found or is never closed."""
    return parse_infobox(wikitext).params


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


def _medal_param_groups(value: str) -> Iterator[list[Any]]:
    """Yields the positional params of every {{Medaillen Sommersport|...}}
    call in a 'medaillen' field value, in consecutive groups of 3 (color,
    "Jahr Ort", discipline), per the template's documentation. The named
    "Wo=" and "Kopf=" arguments aren't positional and so aren't included.
    A call whose param count isn't a multiple of 3 ends in a shorter
    group, which callers must handle (see _iter_medal_entries and
    extract_incomplete_medal_entries)."""
    if not value:
        return
    code = mwparserfromhell.parse(value)
    for tmpl in code.filter_templates(recursive=True):
        if _normalize_template_name(tmpl.name) != "medaillen sommersport":
            continue
        positional = _positional_params(tmpl)
        for i in range(0, len(positional), 3):
            yield positional[i : i + 3]


def _iter_medal_entries(value):
    """Yields (color_param, year_place_param, discipline_param) triples
    for every entry across all {{Medaillen Sommersport|...}} calls in a
    'medaillen' field value. A shorter, truncated last group is skipped
    here; extract_incomplete_medal_entries reports it instead."""
    for group in _medal_param_groups(value):
        if len(group) == 3:
            yield group[0], group[1], group[2]


def extract_incomplete_medal_entries(value: str) -> list[tuple[str, str, str]]:
    """The medal entries that are only partly filled in, as (color,
    year_place, discipline) texts with comments and surrounding
    whitespace stripped; a missing or empty one is "". Per the
    documentation of Vorlage:Medaillen Sommersport, every medal takes
    exactly three values, all of them required, so a group with some but
    not all of them is broken: a truncated last entry ("Gold | Rom 1987"
    at the end of the call) or an empty one ("Gold | Rom 1987 | ").
    Groups that are empty altogether, such as a stray trailing "|", are
    not reported, since they don't hold a medal at all."""
    entries: list[tuple[str, str, str]] = []
    for group in _medal_param_groups(value):
        texts = [_COMMENT_RE.sub("", str(param.value)).strip() for param in group]
        texts += [""] * (3 - len(texts))
        if any(texts) and not all(texts):
            entries.append((texts[0], texts[1], texts[2]))
    return entries


# Medal years outside this window are typos (e.g. "2105" or "1023"),
# not real medals: the first modern Olympics were in 1896.
MEDAL_YEAR_MIN = 1800
MEDAL_YEAR_MAX = 2099
# A whole number: either digits grouped in thousands ("10.000",
# "10&#160;000", never a year) or a plain run of digits, never part of a
# longer one ("20190" is one number, not the year 2019 plus a 0).
_NUMBER_RE = re.compile(
    r"(?<![0-9])(?:(?P<grouped>[0-9]{1,3}(?:[.   ][0-9]{3})+)"
    r"|(?P<run>[0-9]+))(?![0-9])"
)
# A unit right after a number makes it a distance ("1500 m",
# "400-m-Hürden", "2000 Metern", "100 mH", "880 yd", "1500 Metres") or
# an image size ("100px"), not a year.
_UNIT_RE = re.compile(
    r"\s*-?\s*(?:m|mH|km|Kilometer[ns]?|Meter[ns]?|Metres?|Miles?|Meilen?"
    r"|Yards?|yd|px)\b"
)
_FILE_LINK_PREFIXES = ("datei:", "file:", "bild:", "image:")
# Templates whose text is a footnote or citation, not part of what the
# entry shows inline (lowercased, see _normalize_template_name), plus
# the {{0}} spacer, which only pads with invisible zeros.
_HIDDEN_TEMPLATES = frozenset(
    {
        "0",
        "#tag:ref",
        "efn",
        "anm.",
        "fn",
        "fnz",
        "ref",
        "webarchiv",
        "internetquelle",
        "literatur",
        "cite web",
        "cite news",
        "cite book",
        "cite journal",
    }
)


def _is_hidden_template(name: Any) -> bool:
    # "{{#tag: ref|...}}" is the same as "{{#tag:ref|...}}".
    return re.sub(r":\s+", ":", _normalize_template_name(name)) in _HIDDEN_TEMPLATES


def _plain_text(code: Any) -> str:
    """Renders parsed wikitext down to the text a reader sees, for
    picking out a medal year or count. Tags and templates are replaced
    by spaces around their text, so neither tag nor template boundaries glue digits
    together ("2008<br />2012", "Doha 2019{{FN|1}}"). Dropped entirely:
    refs, <sup> footnote markers, comments, tag attributes
    ('<span style="color:#808080">'), link targets, image links ("100px"),
    footnote/citation templates ("{{#tag:ref|... abgerufen 2015}}") and
    the {{0}} spacer (see _HIDDEN_TEMPLATES). Other templates keep their
    arguments' text, since some entries wrap the year in one
    ("{{CAN|...|2=1976 Montreal}}")."""
    parts: list[str] = []
    for node in code.nodes:
        match node:
            case mwparserfromhell.nodes.Text():
                parts.append(str(node))
            case mwparserfromhell.nodes.HTMLEntity():
                parts.append(node.normalize())
            case mwparserfromhell.nodes.Tag():
                tag = str(node.tag).strip().lower()
                if tag not in ("ref", "sup") and node.contents:
                    parts.append(f" {_plain_text(node.contents)} ")
                else:
                    parts.append(" ")
            case mwparserfromhell.nodes.Wikilink():
                title = str(node.title).strip()
                if not title.lower().startswith(_FILE_LINK_PREFIXES):
                    parts.append(_plain_text(node.text or node.title))
            case mwparserfromhell.nodes.Template():
                if _is_hidden_template(node.name):
                    parts.append(" ")
                else:
                    args = " ".join(_plain_text(p.value) for p in node.params)
                    parts.append(f" {args} ")
            case mwparserfromhell.nodes.ExternalLink():
                parts.append(f" {_plain_text(node.title)} " if node.title else " ")
            case _:
                parts.append(" ")  # comments, headings, ...
    return "".join(parts)


def _year_like_numbers(text: str) -> list[str]:
    """The plain numbers in a text that could be a year, i.e. without
    distances, image sizes and numbers grouped in thousands."""
    return [
        match.group("run")
        for match in _NUMBER_RE.finditer(text)
        if match.group("run") and not _UNIT_RE.match(text, match.end())
    ]


def _medal_year_candidate(text: str) -> str | None:
    """The number in a medal entry's text that stands for its year: the
    first year from MEDAL_YEAR_MIN to MEDAL_YEAR_MAX. Only if there is
    none, the first other 4-digit number, as an implausible year (a typo
    like "2105" or "1799"). Distances ("4×400 m", "3000 m Hindernis"),
    image sizes and numbers grouped in thousands ("10.000") are never a
    year. Numbers of any other length aren't reported either: they're
    counts or days ("12-mal: 1977", "1.-3. Juli 2019"), and a 3- or
    5-digit number is too often something else to call it a typo'd year."""
    runs = _year_like_numbers(text)
    if year := next((run for run in runs if _is_plausible_medal_year(run)), None):
        return year
    return next((run for run in runs if len(run) == 4), None)


def _medal_year_candidates(value: str) -> list[str]:
    """The year of each medal entry (see _medal_year_candidate), as a
    digit string. Entries without one (a place only, free text) are
    skipped.

    Ignores the discipline/event text and link targets entirely, which
    can otherwise contain unrelated numbers that merely look like years
    (e.g. a typo such as "1950 m Staffel", or a link target like
    "...von 1951 bis 1990..."). Takes only one number per entry, after
    dropping <ref>s and comments (see _plain_text): a citation's
    access date ("abgerufen am 2. März 2015") or a later number in the
    place name would otherwise pose as an extra, later medal. Not
    necessarily a leading number, since most entries put the place first
    ("Leipzig 1986")."""
    candidates: list[str] = []
    for _color, year_place, _discipline in _iter_medal_entries(value):
        text = _plain_text(year_place.value)
        if (candidate := _medal_year_candidate(text)) is not None:
            candidates.append(candidate)
    return candidates


def _is_plausible_medal_year(digits: str) -> bool:
    return len(digits) == 4 and MEDAL_YEAR_MIN <= int(digits) <= MEDAL_YEAR_MAX


def extract_medal_years(value: str) -> list[int]:
    """The plausible medal year of each medal entry (see
    _medal_year_candidates for which number counts as an entry's year).
    Implausible ones (e.g. 2105, 1799) are left out, so rules comparing
    medal years with other dates never reason about a typo;
    extract_implausible_medal_years reports them instead (issue #24)."""
    return [
        int(digits)
        for digits in _medal_year_candidates(value)
        if _is_plausible_medal_year(digits)
    ]


def extract_implausible_medal_years(value: str) -> list[int]:
    """The medal entries' 4-digit years outside
    MEDAL_YEAR_MIN-MEDAL_YEAR_MAX; the counterpart of extract_medal_years."""
    return [
        int(digits)
        for digits in _medal_year_candidates(value)
        if not _is_plausible_medal_year(digits)
    ]


@dataclass(frozen=True)
class MedalLinkMismatch:
    """A medal entry whose link leads to another year than it shows."""

    entry: str  # visible text, e.g. "Gold | Prag 1978 | 100 m"
    shown_year: int
    target: str  # linked page, without a section anchor
    target_year: int


def _visible_wikilinks(code: Any) -> Iterator[Any]:
    """The wikilinks a reader sees in the running text, i.e. in the parts
    _plain_text keeps: not those in footnotes, nor images (or links to a
    file page), whose years say nothing about the event."""
    for node in code.nodes:
        match node:
            case mwparserfromhell.nodes.Wikilink():
                title = str(node.title).strip().lstrip(":").lstrip()
                if not title.lower().startswith(_FILE_LINK_PREFIXES):
                    yield node
            case mwparserfromhell.nodes.Tag():
                tag = str(node.tag).strip().lower()
                if tag not in ("ref", "sup") and node.contents:
                    yield from _visible_wikilinks(node.contents)
            case mwparserfromhell.nodes.Template():
                if not _is_hidden_template(node.name):
                    for param in node.params:
                        yield from _visible_wikilinks(param.value)


def _is_year_span(text: str) -> bool:
    """Whether a _SEASON_RE match really is a season or span. With a
    slash it must name the following year ("2004/05"), since an event's
    subpage looks alike ("... 1978/4 × 100 m der Frauen")."""
    return "/" not in text or _season_range(text) is not None


def _only_year(text: str) -> int | None:
    """The one plausible year in a text; None if there is none, several
    different ones, or a season ("2004/05", "2004–05")."""
    if any(_is_year_span(match.group()) for match in _SEASON_RE.finditer(text)):
        return None
    years = {run for run in _year_like_numbers(text) if _is_plausible_medal_year(run)}
    return int(years.pop()) if len(years) == 1 else None


# Events held in another year than their official name says, as (start of
# the article title, lowercased) -> year held. Showing either year is
# correct.
_POSTPONED_EVENTS = {
    "olympische sommerspiele 2020": 2021,
    "olympische spiele 2020": 2021,
    "sommer-paralympics 2020": 2021,
    "asienspiele 2022": 2023,
    "südostasienspiele 2021": 2022,
    "summer world university games 2021": 2023,
    "leichtathletik-u20-weltmeisterschaften 2020": 2021,
    "u.s. olympic trials 2020": 2021,
}


def _is_postponed_event(target: str, shown_year: int) -> bool:
    """Whether a link target (or the event it is a subpage of) is a
    postponed event and shown_year the year it was really held in."""
    title = target.replace("_", " ").lower()
    return any(
        title.startswith(event) and shown_year == year_held
        for event, year_held in _POSTPONED_EVENTS.items()
    )


def extract_medal_link_mismatches(value: str) -> list[MedalLinkMismatch]:
    """The medal entries whose year/place link leads to another year than
    the entry shows ("[[Leichtathletik-Europameisterschaften 1980|Prag
    1978]]"). The shown year is the label's; if the label has none, it is
    the one next to the link ("[[... 1980|Prag]] 1978"), but only if the
    entry has no other link that year could belong to.

    Skips anything ambiguous rather than guess (see _only_year), and
    postponed events shown with the year they were held in
    ("[[Olympische Sommerspiele 2020|Tokio 2021]]"). A target's section
    anchor is ignored, since a year there needn't be the event's
    ("[[Universiade#Vorläufer-Veranstaltungen vor 1959|Paris 1957]]")."""
    mismatches: list[MedalLinkMismatch] = []
    for entry in _iter_medal_entries(value):
        year_place = entry[1].value
        links = list(_visible_wikilinks(year_place))
        for link in links:
            if not link.text:
                continue
            target = _plain_text(link.title).partition("#")[0].strip()
            target_year = _only_year(target)
            shown_year = _only_year(_plain_text(link.text))
            if shown_year is None and len(links) == 1:
                shown_year = _only_year(_plain_text(year_place))
            if target_year is None or shown_year is None:
                continue
            if shown_year == target_year or _is_postponed_event(target, shown_year):
                continue
            shown = " | ".join(
                " ".join(_plain_text(param.value).split()) for param in entry
            )
            mismatches.append(MedalLinkMismatch(shown, shown_year, target, target_year))
    return mismatches


_EVENT_SWITCH_RE = re.compile(r"\s*#switch:\s*\{\{\{\s*Wo\s*[|}]", re.IGNORECASE)


def _shown_text(code: Any) -> str:
    """_plain_text on one line, for comparing or quoting it."""
    return " ".join(_plain_text(code).split())


def parse_medal_aliases(template_source: str) -> dict[str, str | None]:
    """The competition names Vorlage:Medaillen Sommersport knows for its
    "Wo=" argument, read from the template's own wikitext: {alias: the text
    shown next to its logo, or None if it has no logo}. Empty if the source
    has no such list.

    The template maps them in one #switch, where a name without "=" shares
    the output of the next one that has it ("| Universiade
    | Sommer-Universiade = ..."). "#default" isn't a name. Like in
    MediaWiki, the first of two equal names wins."""
    code = mwparserfromhell.parse(template_source)
    switch = next(
        (
            template
            for template in code.filter_templates()
            if _EVENT_SWITCH_RE.match(str(template.name))
        ),
        None,
    )
    aliases: dict[str, str | None] = {}
    if switch is None:
        return aliases
    waiting: list[str] = []  # names whose shared output is still to come
    for param in switch.params:
        text = param.name if param.showkey else param.value
        waiting.append(_COMMENT_RE.sub("", str(text)).strip())
        if not param.showkey:
            continue
        has_logo = "[[datei:" in _COMMENT_RE.sub("", str(param.value)).lower()
        shown = _shown_text(param.value) if has_logo else None
        for name in waiting:
            if name and name != "#default":
                aliases.setdefault(name, shown)
        waiting.clear()
    return aliases


@dataclass(frozen=True)
class LinkedMedalEvent:
    """A "Wo=" value that consists of nothing but a wikilink."""

    value: str  # as written, e.g. "[[Leichtathletik-WM|WM]]"
    target: str  # linked page, e.g. "Leichtathletik-WM"
    shown: str  # what a reader sees, e.g. "WM"


def extract_linked_medal_events(value: str) -> list[LinkedMedalEvent]:
    """The distinct "Wo=" values of the {{Medaillen Sommersport|...}} calls
    in a 'medaillen' field that are exactly one wikilink. A link with
    anything next to it (a logo added by hand, a note, a footnote) is left
    out, since a plain name couldn't replace it without losing that."""
    if not value:
        return []
    events: list[LinkedMedalEvent] = []
    for tmpl in mwparserfromhell.parse(value).filter_templates(recursive=True):
        if _normalize_template_name(tmpl.name) != "medaillen sommersport":
            continue
        if not tmpl.has("Wo"):
            continue
        written = _COMMENT_RE.sub("", str(tmpl.get("Wo").value)).strip()
        code = mwparserfromhell.parse(written)
        match code.nodes:
            case [mwparserfromhell.nodes.Wikilink() as link]:
                target = " ".join(str(link.title).replace("_", " ").split())
                events.append(LinkedMedalEvent(written, target, _shown_text(code)))
    return list(dict.fromkeys(events))


def text_without_refs(value: Any) -> str:
    """A field value without <ref>...</ref> and <ref ... /> footnotes,
    footnote/citation templates ("{{#tag:ref|...}}", "{{FN|...}}", see
    _HIDDEN_TEMPLATES) and HTML comments, also nested ones
    ("<small><ref>...</ref></small>"), with links rendered down to their
    display text (see visible_text). For rules that check the value
    itself, so a citation appended to it ("185<ref>... abgerufen am 3.
    Mai 2019</ref>") can't trigger a finding. Other tags and templates
    are kept as written; plain_date_text builds on this for dates."""
    code = mwparserfromhell.parse(str(value))
    while hidden := next(
        (
            tmpl
            for tmpl in code.filter_templates(recursive=True)
            if _is_hidden_template(tmpl.name)
        ),
        None,
    ):
        code.remove(hidden)
    # One at a time, re-searching after each removal: removing a ref
    # also removes anything nested in it, which then can't be removed
    # again on its own.
    while ref := next(
        (
            tag
            for tag in code.filter_tags(recursive=True)
            if str(tag.tag).strip().lower() == "ref"
        ),
        None,
    ):
        code.remove(ref)
    while comment := next(iter(code.filter_comments(recursive=True)), None):
        code.remove(comment)
    return visible_text(str(code))


def text_before_footnote(value: str) -> str | None:
    """The text a value starts with if only footnotes follow it
    ("KEN<ref>DLV</ref>", "z{{FN|1}}"), else None. For fields the infobox
    looks up as a whole, where such a footnote breaks the lookup.
    text_without_refs alone would also turn "[[KEN]]<ref>...</ref>" into
    "KEN", although the footnote isn't the only problem there."""
    text = text_without_refs(value).strip()
    if text and text != value and value.startswith(text):
        return text
    return None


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


# The championships and games medals are compared for, as
# normalize_competition_name keys. Only these: most other names have
# several spellings that would look like different competitions.
_MAJOR_CHAMPIONSHIP_RE = re.compile(
    r"(?:hallen|crosslauf|u18|u20|u23)?"
    r"(?:welt|europa|asien|afrika|südamerika|ozeanien)meisterschaften"
    r"|olympischespiele|asienspiele|afrikaspiele|südamerikaspiele"
    r"|panamerikanischespiele|commonwealthgames|universiade|mittelmeerspiele"
    r"|südostasienspiele|zentralamerikaundkaribikspiele"
)
# Former names of the age-group championships.
_AGE_GROUP_NAMES = {"jugend": "u18", "junioren": "u20"}
_AGE_GROUP_RE = re.compile("|".join(_AGE_GROUP_NAMES))


def _major_championship(name: str) -> str | None:
    """The key of a major championship named by a heading or an article
    title ("Leichtathletik-Jugendweltmeisterschaften 2007" ->
    "u18weltmeisterschaften"), or None for any other name."""
    without_year = re.sub(r"\d{4}", "", name.replace("_", " "))
    key = _AGE_GROUP_RE.sub(
        lambda m: _AGE_GROUP_NAMES[m.group()],
        normalize_competition_name(without_year),
        count=1,
    )
    return key if _MAJOR_CHAMPIONSHIP_RE.fullmatch(key) else None


@dataclass(frozen=True)
class MedalCompetitionMismatch:
    """A medal listed under one major championship but linked to another."""

    entry: str  # "Gold | Tallinn 2015 | 800 m"
    heading: str  # the visible "Wo=" text
    target: str  # the linked article


def _linked_championships(year_place: Any) -> dict[str, str]:
    """{key: article title} of the major championships a medal links to,
    also through one of their subpages or sections."""
    linked: dict[str, str] = {}
    for link in _visible_wikilinks(year_place):
        target = re.split(r"[/#]", _plain_text(link.title))[0].strip()
        if key := _major_championship(target):
            linked.setdefault(key, target)
    return linked


def extract_medal_competition_mismatches(value: str) -> list[MedalCompetitionMismatch]:
    """The medals whose year/place links to another major championship than
    the "Wo=" of their call names.

    The medals after a nested {{Medaillen Sommersport}} are skipped: there,
    a "}}" is misplaced, so they only formally belong to the outer call.
    Readers see them under the nested call's heading."""
    mismatches: list[MedalCompetitionMismatch] = []
    if not value:
        return mismatches
    for tmpl in mwparserfromhell.parse(value).filter_templates(recursive=True):
        if not _is_medal_call(tmpl) or not tmpl.has("Wo"):
            continue
        heading = _category_label_text(str(tmpl.get("Wo").value))
        if (key := _major_championship(heading)) is None:
            continue
        positional = _positional_params(tmpl)
        for i in range(0, len(positional) - 2, 3):
            entry = positional[i : i + 3]
            linked = _linked_championships(entry[1].value)
            if linked and key not in linked:
                shown = " | ".join(_shown_medal_value(param.value) for param in entry)
                target = next(iter(linked.values()))
                mismatches.append(MedalCompetitionMismatch(shown, heading, target))
            if any(_contains_medal_call(param.value) for param in entry):
                break
    return mismatches


def _is_medal_call(tmpl: Any) -> bool:
    return _normalize_template_name(tmpl.name) == "medaillen sommersport"


def _contains_medal_call(code: Any) -> bool:
    return any(_is_medal_call(t) for t in code.filter_templates(recursive=True))


def _shown_medal_value(code: Any) -> str:
    """The text of a medal's value, up to a call nested in it by mistake."""
    before_call = str(code).partition("{{Medaillen")[0]
    return _shown_text(mwparserfromhell.parse(before_call))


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


_STRUCK_OUT_TAGS = frozenset({"s", "del", "strike"})
_MAX_SHOWN_TOTAL_LENGTH = 60


def _formatnum_number(node: Any) -> str | None:
    """N for a {{formatnum:N}} node, else None. The number is part of
    the parser function's name, not an argument, so _plain_text would
    otherwise render it to nothing."""
    if not isinstance(node, mwparserfromhell.nodes.Template):
        return None
    name, sep, number = str(node.name).partition(":")
    return number if sep and name.strip().lower() == "formatnum" else None


def _is_struck_out(node: Any) -> bool:
    return (
        isinstance(node, mwparserfromhell.nodes.Tag)
        and str(node.tag).strip().lower() in _STRUCK_OUT_TAGS
    )


def _is_ref(node: Any) -> bool:
    return (
        isinstance(node, mwparserfromhell.nodes.Tag)
        and str(node.tag).strip().lower() == "ref"
    )


def _replace_each(
    code: Any, matches: Callable[[Any], bool], replacement: Callable[[Any], str]
) -> Any:
    """A copy of code with every node that matches replaced, at any
    nesting depth. One node at a time, since replacing a node also
    replaces whatever is nested in it."""
    code = mwparserfromhell.parse(str(code))
    while node := next((n for n in code.filter(recursive=True) if matches(n)), None):
        code.replace(node, replacement(node))
    return code


def _count_code(value: Any) -> Any:
    """A copy of a count's wikitext as a reader sees the number: each
    {{formatnum:N}} replaced by N and struck-out text (<s>, <del>,
    <strike>, i.e. an outdated count like "<s>2</s> 3") dropped."""
    return _replace_each(
        value,
        lambda n: _is_struck_out(n) or _formatnum_number(n) is not None,
        lambda n: _formatnum_number(n) or "",
    )


def _is_dash_only(text: str) -> bool:
    """Whether text holds at least one dash (any Unicode dash, or the
    minus sign) and otherwise only blanks (including &nbsp;): the usual
    hand-written way of saying "none"."""
    has_dash = False
    for char in text:
        if unicodedata.category(char) == "Pd" or char == "−":
            has_dash = True
        elif not char.isspace():
            return False
    return has_dash


# Templates saying "unknown" in a count with no visible text, compared
# lowercased and without spaces. Comments use the date code's
# placeholder words instead (see _is_unknown_comment).
_UNKNOWN_TEMPLATES = frozenset({"?", "k.a.", "k.a", "ka", "unbekannt"})


def _is_unknown_comment(text: str) -> bool:
    """Whether a comment says "unknown": a "?" or one of the placeholder
    words the date checks also recognize (_PLACEHOLDER_WORD_RE)."""
    return "?" in text or _PLACEHOLDER_WORD_RE.search(text) is not None


def _has_placeholder(code: Any) -> bool:
    """Whether a count without visible text says "unknown", outside its
    <ref>s: a template like {{?}} or {{k.A.}}, or a comment like
    "<!-- unbekannt -->" (see _UNKNOWN_TEMPLATES, _is_unknown_comment).
    Only these known markers count: any other comment ("<!-- Stand 2019
    -->") or invisible template ({{nbsp}}) leaves an empty count, i.e. 0,
    as does a lone <ref>, an empty count with a source."""
    code = _replace_each(code, _is_ref, lambda _node: "")
    return any(
        _normalize_template_name(tmpl.name).replace(" ", "") in _UNKNOWN_TEMPLATES
        for tmpl in code.filter_templates()
    ) or any(
        _is_unknown_comment(str(comment.contents)) for comment in code.filter_comments()
    )


def _declared_total(value: Any) -> int | str:
    """Reads one Gold/Silber/Bronze count of a {{Medaillenspiegel}} call.

    The number is read from the text a reader sees (see _plain_text and
    _count_code), so a ref, comment, link, <small>, {{formatnum:}} or an
    HTML entity around it doesn't matter. Only a whole number at the
    start counts; text after it is ignored ("3 (+1)", "3*"), as an
    annotation of that number. Visible dashes alone mean 0, whatever
    surrounds them (see _is_dash_only); so does no visible text at all,
    as the template shows it, unless the count holds a placeholder (see
    _has_placeholder). Anything else ("viele", "{{?}}", a digit run too
    long for int()) is returned as its raw wikitext, shortened, so a
    caller can say the total isn't a number instead of treating it as 0
    (issue #27)."""
    code = _count_code(value)
    text = _plain_text(code).strip()
    if (number := _leading_int(text)) is not None:
        return number
    if _is_dash_only(text) or (not text and not _has_placeholder(code)):
        return 0
    raw = str(value).strip()
    if len(raw) > _MAX_SHOWN_TOTAL_LENGTH:
        return raw[:_MAX_SHOWN_TOTAL_LENGTH] + "…"
    return raw


def medal_totals_by_category(value):
    """Groups the declared Gold/Silber/Bronze totals from a
    'Medaillenspiegel' field by competition, using each
    {{Medaillenspiegel|Art der Medaillen|Gold|Silber|Bronze}} call's
    parameter 1 (also when written as 1=...) as the category label. Returns
    {category_key: {"label": str, "gold": n, "silber": n, "bronze": n}},
    same shape as medal_counts_by_category so the two can be compared
    key by key. Missing counts contribute zero, but calls with no
    counts at all are skipped. A non-numeric count (see _declared_total)
    is kept as its raw text (a str) rather than an int, so it never
    poses as a declared 0."""
    result: dict[str, dict[str, Any]] = {}
    if not value:
        return result
    code = mwparserfromhell.parse(value)
    for tmpl in code.filter_templates(recursive=True):
        if _normalize_template_name(tmpl.name) != "medaillenspiegel":
            continue
        # Keep the parameter numbers: e.g. 4=2 declares bronze even
        # when the gold and silver counts are missing.
        counts = {
            color: tmpl.get(number).value
            for number, color in (("2", "gold"), ("3", "silber"), ("4", "bronze"))
            if tmpl.has(number)
        }
        if not counts or not tmpl.has("1"):
            continue
        label = str(tmpl.get("1").value).strip()
        if not label:
            continue
        key = normalize_competition_name(label)
        entry = result.setdefault(
            key, {"label": label, "gold": 0, "silber": 0, "bronze": 0}
        )
        for color, count in counts.items():
            total = _declared_total(count)
            # A competition listed twice adds up, unless one of its
            # counts isn't a number: then the sum isn't either.
            if isinstance(entry[color], str):
                continue
            if isinstance(total, str):
                entry[color] = total
            else:
                entry[color] += total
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


# Characters no file title can contain; "|" would also split the API's
# list of titles.
_INVALID_IN_FILE_NAME_RE = re.compile(r"[\[\]{}|<>#\n]")
# A bare value must look like a file name: with an extension and without
# ":" and "/", which only occur in web addresses and page titles there.
_BARE_FILE_NAME_RE = re.compile(r"[^:/]+\.[A-Za-z]{3,4}")


def _file_title(text: str, *, bare: bool = False) -> str | None:
    """'Datei:<name>' for the title of a file in any of its namespace
    spellings ("File:Foo.jpg"), or, if `bare`, also for a file name
    without a namespace. None for anything else."""
    text = html.unescape(text).strip()
    if text.lower().startswith(_FILE_LINK_PREFIXES):
        name = text.partition(":")[2].strip()
    elif bare and "''" not in text and _BARE_FILE_NAME_RE.fullmatch(text):
        name = text
    else:
        return None
    if not name or _INVALID_IN_FILE_NAME_RE.search(name):
        return None
    return f"Datei:{name}"


def image_file_titles(value: str) -> list[str]:
    """The titles ("Datei:Foo.jpg") of the images an infobox image field
    shows, without duplicates: either the field's only content, with or
    without a namespace ("Foo.jpg", "File:Foo.jpg"), or every image link in
    it ("[[Datei:Foo.jpg|240px]]", also several or with text around them).
    Any other content, such as a template or free text, is ignored, and so
    is an image link inside another tag or template."""
    value = _COMMENT_RE.sub("", value)
    if (title := _file_title(value, bare=True)) is not None:
        return [title]
    titles = [
        _file_title(str(node.title))
        for node in mwparserfromhell.parse(value).nodes
        if isinstance(node, mwparserfromhell.nodes.Wikilink)
    ]
    return list(dict.fromkeys(title for title in titles if title is not None))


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


def parse_date(value: str) -> DateParts | None:
    """Tries to extract a DateParts tuple from an infobox date value
    (free text, ISO date, or a {{DATUM|...}} template call), with or
    without a day ("Juni 2021") or month ("2021"). Returns None if the
    format isn't recognized or the date doesn't exist in the calendar
    (e.g. "31. Februar 1995") -- that is not an error, it just means
    "not evaluable" for date-based rules.

    Reads the visible text (plain_date_text), like every check of a
    date value, so a date in a <ref> or footnote template doesn't count
    ("1990<ref>Bericht vom 31. Juni 2005</ref>" is 1990) and markup
    around the date doesn't hide it ("<small>1995</small>")."""
    return _parse_plain_date(plain_date_text(value))


def _parse_plain_date(text: str) -> DateParts | None:
    """parse_date for text that is already plain_date_text."""
    parts = _parse_date_unchecked(text)
    if parts is None or parts.day is None:
        return parts
    return _calendar_date_parts(parts.year, parts.month, parts.day)


_HTML_TAG_RE = re.compile(r"<[^<>]*>")
# A numeric German date "13.01.2017" at the start of a value. parse_date
# doesn't read it (yet), but its day and month can still be checked.
_NUMERIC_DATE_RE = re.compile(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})(?!\d)")


@functools.lru_cache(maxsize=1024)
def plain_date_text(value: str) -> str:
    """The visible text of a date value, without <ref>s, footnote
    templates, comments, link targets and HTML tags ("13.01.2017
    <small>(Stand)</small>" -> "13.01.2017 (Stand)"), with HTML entities
    decoded ("&ndash;" -> "–", "&#160;" -> a space). Other templates are
    kept as written, so "{{DATUM|21|8|1986}}" stays readable. The one
    reading of a date value that every date rule and check uses
    (parse_date, parse_leading_date, latest_career_end_year, the
    date_unparseable/date_impossible checks), so they can't disagree
    about what a value says. Cached: every rule reads the same few
    values of an article."""
    if not value:
        return ""
    text = html.unescape(_HTML_TAG_RE.sub(" ", text_without_refs(value)))
    return " ".join(text.split())


# Placeholders for an unknown value: "unbekannt"/"unbek.", "k. A."/"k.A"
# (keine Angabe), "n. b." (nicht bekannt).
_PLACEHOLDER_WORD_RE = re.compile(
    r"unbekannt|unbek\.|\bk\.\s*A\b|\bn\.\s*b\.", re.IGNORECASE
)
# What makes a note a second date (see _has_second_date).
_NOTE_YEAR_RE = re.compile(r"(?<!\d)\d{4}(?!\d)")
_DAY_AND_MONTH_RE = re.compile(r"\d{1,2}\.\s*\d{1,2}\.")


def _has_second_date(note: str) -> bool:
    """Whether a note after a date names another date: a plausible year
    (MEDAL_YEAR_MIN-MEDAL_YEAR_MAX, the same window as for medals) that
    isn't a distance ("1500 m", see _UNIT_RE), or a day and month
    ("2.3."). Other numbers are fine ("U20", "10:00 Uhr", "800 m",
    "Seite 123")."""
    if _DAY_AND_MONTH_RE.search(note):
        return True
    return any(
        MEDAL_YEAR_MIN <= int(m.group(0)) <= MEDAL_YEAR_MAX
        and not _UNIT_RE.match(note, m.end())
        for m in _NOTE_YEAR_RE.finditer(note)
    )


# A note that is only a dash ("–", " / -"), the usual "no value" mark.
_DASH_ONLY_RE = re.compile(r"[\s.,;:/()\[\]]*[-–—]+[\s.,;:/()\[\]]*")


def is_plain_note(text: str) -> bool:
    """Whether text, following a date, is just a note or punctuation
    ("", ".", ", Halle", "(U20)", ", 10:00 Uhr") rather than a second
    date or a placeholder ("oder 2.2.1991", "? unbekannt", "(Stand
    2018)", "/ k.A", "–"): it contains no year or day-and-month, no "?"
    and no placeholder word, and isn't just a dash. A date followed by
    such a note is still just that date."""
    return (
        "?" not in text
        and not _has_second_date(text)
        and not _PLACEHOLDER_WORD_RE.search(text)
        and not _DASH_ONLY_RE.fullmatch(text)
    )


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

    Looks at every full date in the visible text (plain_date_text), so
    an impossible date anywhere counts ("1. Mai 2017 (Stand 31. Februar
    2017)", "2010 (Stand 31.02.2013)"), but one inside a <ref>
    ("2004<ref>Bericht vom 31. Juni 2005</ref>") doesn't. With
    leading_only, only the date at the start counts, the part
    parse_leading_date reads ("2010 (ab 31. Februar 2013 ...)" is fine)."""
    text = plain_date_text(value)
    if not leading_only:
        return any(_is_impossible(parts) for parts in _written_full_dates(text))
    if (leading := _leading_numeric_date(text)) is not None:
        return _is_impossible(leading[0])
    return _is_impossible(_parse_date_unchecked(leading_date_text(text) or ""))


# Full dates anywhere in a text, for _written_full_dates.
_ANY_ISO_DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?![\d-])")
_ANY_NUMERIC_DATE_RE = re.compile(
    r"(?<![\d.])(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})(?!\d)"
)


def _written_full_dates(text: str) -> Iterator[DateParts]:
    """Every full date (with a day) written in text, in any format
    parse_date knows or numeric ("13.01.2017"), as written, without the
    calendar check."""
    for m in _DATUM_TEMPLATE_RE.finditer(text):
        inner = [p.strip() for p in m.group(1).split("|")]
        nums = [p for p in inner if re.fullmatch(r"\d{1,4}", p)]
        if len(nums) >= 3:
            day, month, year = (int(n) for n in nums[:3])
            yield DateParts(year, month, day)
    for m in _ANY_ISO_DATE_RE.finditer(text):
        year, month, day = (int(x) for x in m.groups())
        yield DateParts(year, month, day)
    for m in _ANY_NUMERIC_DATE_RE.finditer(text):
        day, month, year = (int(x) for x in m.groups())
        yield DateParts(year, month, day)
    for m in _GERMAN_DATE_RE.finditer(text):
        day_str, month_str, year_str = m.groups()
        if german_month := MONTHS.get(month_str.lower()):
            yield DateParts(int(year_str), german_month, int(day_str))


_WIKILINK_RE = re.compile(r"\[\[([^\]|]*\|)?([^\]]*)\]\]")
_LEADING_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\b")


def parse_leading_date(value: str) -> DateParts | None:
    """Like parse_date, but only accepts a date or year at the very
    start of the value. parse_date finds a full date anywhere in the
    text, so "1999 (ab 1. Januar 2013 für Deutschland)" would read as
    2013; for a "since ..." field like nationalkader only the leading
    date is the start, and anything else means "not evaluable". Reads
    the visible text, like parse_date ("<small>2010</small>" is 2010)."""
    text = leading_date_text(plain_date_text(value))
    return _parse_plain_date(text) if text is not None else None


def leading_date_text(value: str) -> str | None:
    """The text of the date or year at the very start of value (without
    wikilink markup), or None if it doesn't start with one. Reads value
    as given, so callers pass the visible text (plain_date_text)."""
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
_PART_SEPARATOR_RE = re.compile(r"\s*[,;]\s*")
# A line break, which plain_date_text would turn into a mere space.
_LINE_BREAK_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
# One such part: a date or year followed by a label without digits.
_LABELLED_PART_RE = re.compile(r"^(?P<date>[^()]+?)\s*\(\s*[^()\d]+?\s*\)$")
_COMEBACK_RE = re.compile(
    r"^(?P<date>[^()]+?)\s*\(\s*Comeback\s*:?\s*(?P<comeback>\d{4})\s*,\s*"
    r"endgültig\s*:?\s*(?P<final>\d{4})\s*\)$",
    re.IGNORECASE,
)


def _whole_years(first: int, last: int) -> tuple[date, date] | None:
    """1 January of first to 31 December of last, or None if
    datetime.date can't represent one of them (see date_range)."""
    start = date_range(DateParts(first, None, None))
    end = date_range(DateParts(last, None, None))
    return (start[0], end[1]) if start and end else None


def _season_range(text: str) -> tuple[date, date] | None:
    """Both years of a season, e.g. 2004 to 2005 for "2004/05", also
    across a century ("1999/00"). The second part must be the following
    year, else it's not a season (e.g. "2004/2008") and None is
    returned."""
    if not (m := _SEASON_ONLY_RE.match(text)):
        return None
    start, short = int(m.group(1)), m.group(2)
    end = start + 1
    if int(short) != end % 10 ** len(short):
        return None
    return _whole_years(start, end)


def _labelled_parts_latest_range(text: str) -> tuple[date, date] | None:
    """The latest of separately labelled ends, e.g. 2006 for "2004
    (Halle), 2006 (Freiluft)". Every part must be a single date or year
    with a digit-free label in parentheses."""
    parts = _PART_SEPARATOR_RE.split(text)
    if len(parts) < 2:
        return None
    ranges = []
    for part in parts:
        if not (m := _LABELLED_PART_RE.match(part)):
            return None
        if (span := single_year_date_range(m.group("date"))) is None:
            return None
        ranges.append(span)
    return max(ranges, key=lambda span: span[1])


def _comeback_final_range(text: str) -> tuple[date, date] | None:
    """The final end of a comeback, e.g. 2012 for "2004 (Comeback 2008,
    endgültig 2012)", but only if the three years are in chronological
    order."""
    if not (m := _COMEBACK_RE.match(text)):
        return None
    first = single_year_date_range(m.group("date"))
    comeback, final = int(m.group("comeback")), int(m.group("final"))
    if first is None or not first[1].year <= comeback <= final:
        return None
    return _whole_years(final, final)


def latest_career_end_range(value: str) -> tuple[date, date] | None:
    """The earliest and latest possible date a career ended
    (karriereende), going by the latest end where the value names
    several: separate indoor/outdoor ends ("2004 (Halle), 2006
    (Freiluft)" -> 2006) or a comeback ("2004 (Comeback 2008, endgültig
    2012)" -> 2012). A season ("2004/05") spans both its years. parse_date
    would read all of these as their first year, which makes a career
    end look earlier than it was. Reads the visible text (plain_date_text),
    so years in <ref>s, footnote templates and comments don't count; a
    line break separates ends like a comma ("2004 (Halle)<br />2006
    (Freiluft)"). Anything else naming several years ("2008 bzw. 2014", a
    comeback without a final end) or no parseable year is None, i.e. no
    finding, rather than a guess."""
    if not value:
        return None
    text = plain_date_text(_LINE_BREAK_RE.sub(", ", value))
    if not text:
        return None
    return (
        single_year_date_range(text)
        or _season_range(text)
        or _labelled_parts_latest_range(text)
        or _comeback_final_range(text)
    )


def latest_career_end_year(value: str) -> int | None:
    """The latest possible year of latest_career_end_range (a season
    "2004/05" -> 2005), for rules that only compare years."""
    span = latest_career_end_range(value)
    return span[1].year if span else None
