"""Tests for parse.py.

Real fixtures (tests/fixtures/*.wikitext, see conftest.py) exercise the
parser against actual messy real-world formatting: a template name
followed by an HTML comment before the first "|", trailing
{{Alter|...}} annotations after a date, a bare ISO-3166 nation code
next to templated ones, multiple nation flag templates for an athlete
who changed national teams, and year-only dates. Synthetic values are
used where real articles are (correctly) too well-formed to exercise
an edge case, or where deliberately wrong data is needed."""

from datetime import date

import pytest

import parse
from parse import DateParts

# ---------------------------------------------------------------------
# find_infoboxes / extract_params / parse_infobox_params
# ---------------------------------------------------------------------


def test_find_infoboxes_amid_surrounding_article_text(bolt_wikitext):
    wikitext = (
        "'''Usain Bolt''' (* 21. August 1986) ist ein ehemaliger "
        "jamaikanischer Sprinter.\n\n== Karriere ==\n"
        + bolt_wikitext
        + "\n\n== Weblinks ==\n* [https://iaaf.org Profil]\n"
        "[[Kategorie:Leichtathlet (Jamaika)]]\n"
    )
    assert [str(t) for t in parse.find_infoboxes(wikitext)] == [bolt_wikitext.strip()]


def test_find_infoboxes_strips_comment_right_after_template_name(bolt_wikitext):
    # bolt_wikitext itself has "{{Infobox Leichtathlet\n<!-- ... -->\n| ..."
    # -- the comment is part of the raw template name until the first
    # "|", so this is a real-world regression test for comment
    # stripping in _normalize_template_name.
    assert "<!--" in bolt_wikitext.split("|", 1)[0]
    assert len(parse.find_infoboxes(bolt_wikitext)) == 1


def test_find_infoboxes_returns_nothing_when_absent():
    wikitext = "'''Foo Bar''' war ein Politiker.\n{{Infobox Politiker|name=Foo}}"
    assert parse.find_infoboxes(wikitext) == []


def test_find_infoboxes_case_and_underscore_insensitive():
    wikitext = "{{infobox_leichtathlet|kurzname=Foo}}"
    assert len(parse.find_infoboxes(wikitext)) == 1


def test_extract_params_real_bolt_values(bolt_params):
    assert bolt_params["kurzname"] == "Usain Bolt"
    assert bolt_params["nation"] == "{{JAM}}"
    assert bolt_params["status"] == "z"
    assert bolt_params["groesse"] == "195"
    assert bolt_params["gewicht"] == "94"
    assert bolt_params["karriereende"] == "12. August 2017"


def test_extract_params_drops_empty_fields(bolt_params):
    # sterbedatum/sterbeort/sterbeland are present but empty in the raw
    # wikitext (Bolt is alive) -- must not show up as empty strings.
    assert "sterbedatum" not in bolt_params
    assert "sterbeort" not in bolt_params
    assert "sterbeland" not in bolt_params


def test_extract_params_comment_only_value_is_not_a_real_value():
    wikitext = "{{Infobox Leichtathlet|karriereende = <!-- Medaillen -->|status=a}}"
    params = parse.parse_infobox_params(wikitext)
    assert params is not None
    assert "karriereende" not in params
    assert params["status"] == "a"


def test_extract_params_bare_nation_code_real_mihambo(mihambo_params):
    assert mihambo_params["nation"] == "DEU"


def test_extract_params_multi_template_nation_real_drechsler(drechsler_params):
    assert drechsler_params["nation"] == "{{GDR|2=DDR}}, {{DEU}}"


def test_extract_params_ignores_comments_in_parameter_names():
    wikitext = (
        "{{Infobox Leichtathlet\n| <!-- Verein -->verein<!-- aktuell --> = SC Halle\n}}"
    )
    assert parse.parse_infobox_params(wikitext) == {"verein": "SC Halle"}


@pytest.mark.parametrize(
    ("last_value", "expected"),
    [
        ("USC Mainz", {"status": "z", "verein": "USC Mainz"}),
        # MediaWiki uses the last value even if it is empty.
        ("", {"status": "z"}),
        ("<!-- unbekannt -->", {"status": "z"}),
    ],
)
def test_extract_params_last_value_of_a_repeated_parameter_wins(last_value, expected):
    wikitext = (
        "{{Infobox Leichtathlet\n| verein = SC Halle\n| status = z\n"
        f"| verein = {last_value}\n}}}}"
    )
    assert parse.parse_infobox_params(wikitext) == expected


def test_parse_infobox_params_returns_none_without_template():
    assert parse.parse_infobox_params("Just some article text.") is None


# ---------------------------------------------------------------------
# parse_infobox
# ---------------------------------------------------------------------

_ARTICLE_TEXT = (
    "\n\n'''Heike Muster''' ist eine Weitspringerin.<ref>{{Internetquelle\n"
    "|url=https://example.org\n|titel=Profil\n}}</ref>\n"
    '{| class="wikitable"\n| style="width:5em" | 1998\n|}\n'
)


def test_parse_infobox_returns_every_call_but_reads_the_first():
    first = "{{Infobox Leichtathlet\n| kurzname = Heike Muster\n}}"
    second = "{{Infobox Leichtathlet|kurzname=Jana Muster}}"
    infobox = parse.parse_infobox(first + _ARTICLE_TEXT + second)
    assert infobox.calls == (first, second)
    assert infobox.params == {"kurzname": "Heike Muster"}
    assert infobox.ordered_params == (("kurzname", "Heike Muster"),)
    assert infobox.broken_excerpt is None


def test_parse_infobox_keeps_repeated_and_empty_params_in_order():
    infobox = parse.parse_infobox(
        "{{Infobox Leichtathlet\n| verein = SC Halle <!-- bis 1990 -->\n"
        "| status = <!-- a/z -->\n| <!-- neu -->verein = USC Mainz\n}}"
    )
    assert infobox.ordered_params == (
        ("verein", "SC Halle"),
        ("status", ""),
        ("verein", "USC Mainz"),
    )


def test_parse_infobox_without_infobox_is_empty():
    assert parse.parse_infobox(_ARTICLE_TEXT) == parse.Infobox()


@pytest.mark.parametrize(
    "hidden",
    [
        "<!-- {{Infobox Leichtathlet|kurzname=Alt}} -->",
        "<nowiki>{{Infobox Leichtathlet|kurzname=Alt}}</nowiki>",
        # Openings only: these must not count as unclosed infoboxes.
        "<!-- {{Infobox Leichtathlet|kurzname=Alt -->",
        "<nowiki>{{Infobox Leichtathlet|</nowiki>",
        '<syntaxhighlight lang="text">{{Infobox Leichtathlet|</syntaxhighlight>',
    ],
)
def test_parse_infobox_ignores_openings_in_comments_and_nowiki(hidden):
    assert parse.parse_infobox(hidden + _ARTICLE_TEXT) == parse.Infobox()


@pytest.mark.parametrize(
    "wikitext",
    [
        # The infobox itself.
        "{{Infobox Leichtathlet\n| kurzname = Heike Muster\n",
        # A nested call.
        "{{Infobox Leichtathlet\n| medaillen = {{Medaillen Sommersport\n"
        "| Gold | Rom 1987 | Weitsprung\n| verein = SC Halle\n}}",
        # Two infobox openings, only the first one unclosed.
        "{{Infobox Leichtathlet\n| kurzname = A\n{{Infobox Leichtathlet|kurzname=B}}",
        # A self-closing <nowiki /> hides nothing after it.
        "<nowiki />{{Infobox Leichtathlet\n| kurzname = A\n<nowiki>*</nowiki>",
    ],
)
def test_parse_infobox_unclosed_call_gives_excerpt_from_infobox_start(wikitext):
    infobox = parse.parse_infobox("Vorspann " + wikitext + _ARTICLE_TEXT)
    assert infobox.broken_excerpt is not None
    assert infobox.unclosed
    start = wikitext.index("{{Infobox")
    assert (wikitext + _ARTICLE_TEXT)[start:].startswith(infobox.broken_excerpt)


@pytest.mark.parametrize(
    "wikitext",
    [
        "{{Infobox Leichtathlet\n| nation = {{GER\n}}",
        # mwparserfromhell takes "{{GER}" as text and still finds the
        # infobox, but MediaWiki closes the nested call with the infobox's
        # "}}" and so doesn't show an infobox.
        "{{Infobox Leichtathlet\n| nation = {{GER}\n| status = a\n}}",
    ],
)
def test_parse_infobox_unclosed_call_has_no_params(wikitext):
    assert parse.parse_infobox(wikitext) == parse.Infobox(
        broken_excerpt=wikitext, unclosed=True
    )


@pytest.mark.parametrize(
    "after_early_end",
    [
        "\n| verein = SC Halle\n}}",
        "|verein=SC Halle}}",
        " (Weitsprung)|verein=SC Halle}}",
        "\n{{Medaillen Sommersport|Gold|Rom 1987|Weitsprung}}\n| verein = SC Halle\n}}",
        "<!-- Verein -->\n| verein = [[SC Halle]]\n| nation = {{GER}}\n}}",
        # Nothing lost, but the infobox's own "}}" shows up in the article.
        "\n}}",
        "}}",
        "<!-- Ende -->\n}}",
    ],
)
def test_parse_infobox_surplus_braces_ending_it_early(after_early_end):
    call = "{{Infobox Leichtathlet\n| kurzname = A\n| nation = {{GDR}}}}"
    infobox = parse.parse_infobox(call + after_early_end + _ARTICLE_TEXT)
    assert infobox.calls == (call,)
    assert infobox.broken_excerpt is not None
    assert not infobox.unclosed
    assert infobox.broken_excerpt.startswith(call + after_early_end)


def test_parse_infobox_surplus_braces_after_template_argument():
    # "{{{1|A}}}" takes three of the five braces, the infobox two.
    infobox = parse.parse_infobox("{{Infobox Leichtathlet|kurzname={{{1|A}}}}}\n}}")
    assert infobox.broken_excerpt is not None


@pytest.mark.parametrize(
    "wikitext",
    [
        # Stray braces elsewhere in the article, after templates and
        # tables whose lines look like parameters.
        "{{Infobox Leichtathlet|kurzname=A}}" + _ARTICLE_TEXT + "}}",
        "}} {{Infobox Leichtathlet|kurzname=A}}" + _ARTICLE_TEXT,
        "{{Infobox Leichtathlet|kurzname=A}}" + _ARTICLE_TEXT + "{{GER",
        "{{Rahmen|{{Infobox Leichtathlet|kurzname=A}}|breite=5}}",
        "{{Infobox Leichtathlet|kurzname={{{1|A}}}|nation={{#if:x|{{GER}}}}}}",
        "{{Infobox Leichtathlet|kurzname=A<!-- }} --><nowiki>{{</nowiki>|status=a}}",
    ],
)
def test_parse_infobox_balanced_infobox_is_not_broken(wikitext):
    infobox = parse.parse_infobox(wikitext)
    assert infobox.params is not None
    assert infobox.broken_excerpt is None


@pytest.mark.parametrize(
    "fixture_name",
    ["bolt_wikitext", "owens_wikitext", "mihambo_wikitext", "drechsler_wikitext"],
)
def test_parse_infobox_real_articles_are_not_broken(fixture_name, request):
    infobox = parse.parse_infobox(request.getfixturevalue(fixture_name))
    assert len(infobox.calls) == 1
    assert infobox.broken_excerpt is None


def test_parse_infobox_excerpt_is_bounded_and_shows_the_early_end():
    filler = "| sportart = Weitsprung\n" * 100
    unclosed = parse.parse_infobox("{{Infobox Leichtathlet\n" + filler)
    early = parse.parse_infobox(
        "{{Infobox Leichtathlet\n" + filler + "| nation = {{GDR}}}}\n" + filler + "}}"
    )
    assert unclosed.broken_excerpt is not None
    assert early.broken_excerpt is not None
    assert len(unclosed.broken_excerpt) == len(early.broken_excerpt) == 150
    assert "{{GDR}}}}" in early.broken_excerpt


# ---------------------------------------------------------------------
# extract_template_names / nation field shape
# ---------------------------------------------------------------------


def test_extract_template_names_single_real_bolt(bolt_params):
    assert parse.extract_template_names(bolt_params["nation"]) == ["JAM"]


def test_extract_template_names_multiple_real_drechsler(drechsler_params):
    assert parse.extract_template_names(drechsler_params["nation"]) == ["GDR", "DEU"]


def test_extract_template_names_bare_code_returns_empty_real_mihambo(mihambo_params):
    assert parse.extract_template_names(mihambo_params["nation"]) == []


def test_extract_template_names_empty_value():
    assert parse.extract_template_names("") == []


# ---------------------------------------------------------------------
# medal parsing: extract_medal_years, medal_counts/totals_by_category,
# normalize_competition_name
# ---------------------------------------------------------------------


def test_extract_medal_years_real_bolt(bolt_params):
    years = parse.extract_medal_years(bolt_params["medaillen"])
    assert years == [
        2008,
        2008,
        2012,
        2012,
        2012,
        2016,
        2016,
        2016,
        2007,
        2007,
        2009,
        2009,
        2009,
        2011,
        2011,
        2013,
        2013,
        2013,
        2015,
        2015,
        2015,
        2017,
        2002,
        2002,
        2002,
        2003,
        2014,
        2015,
        2005,
    ]


def test_extract_medal_years_ignores_year_like_number_in_discipline_text():
    # Deliberately mimics the documented edge case (parse.py docstring):
    # a typo in the discipline text ("1950 m" instead of "4x100 m")
    # must NOT be picked up as a medal year -- only the "Jahr Ort"
    # argument (here "2019 Doha") is a legitimate source of years.
    value = "{{Medaillen Sommersport|Gold|2019 Doha|1950 m Staffel}}"
    assert parse.extract_medal_years(value) == [2019]


def test_extract_medal_years_ignores_number_in_link_target():
    # Deliberately mimics the documented edge case: a section-link
    # target containing unrelated years ("...von 1951 bis 1990...")
    # must be ignored in favor of the visible display text ("1986").
    value = (
        "{{Medaillen Sommersport|Gold|"
        "[[Sportlerkarriere#Laufbahn von 1951 bis 1990|Leipzig 1986]]|"
        "Weitsprung}}"
    )
    assert parse.extract_medal_years(value) == [1986]


def test_extract_medal_years_ignores_years_in_refs_and_comments():
    # Regression test: a citation's access date used to count as an
    # extra (later) medal year and could fake a career_end_before_medal.
    value = (
        "{{Medaillen Sommersport|"
        "Gold|2008 Peking<ref>Ergebnisse, abgerufen am 2. März 2015</ref>|100 m|"
        "Silber|<!-- 2016 -->2009 Berlin|200 m}}"
    )
    assert parse.extract_medal_years(value) == [2008, 2009]


def test_extract_medal_years_takes_only_first_year_per_entry():
    value = "{{Medaillen Sommersport|Gold|2008 Stadion 2012|100 m}}"
    assert parse.extract_medal_years(value) == [2008]


def test_extract_medal_years_flag_template_reads_shown_label():
    # Labelled flag templates hide parameter 1 as the link target, so
    # the visible year in 2= counts rather than the target's year.
    value = (
        "{{Medaillen Sommersport|Gold|"
        "{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}|100 m}}"
    )
    assert parse.extract_medal_years(value) == [1977]


def test_extract_medal_years_empty_value():
    assert parse.extract_medal_years("") == []


@pytest.mark.parametrize(
    "year_place",
    [
        "2105 Doha",
        "1799 Doha",
        "1023 Doha",
        "Doha 2105",  # place first, as in most real entries
        "[[Doha 2105]]",
    ],
)
def test_implausible_medal_year_is_reported_not_extracted(year_place):
    # Issue #24: a typo'd medal year must surface as its own finding
    # rather than be silently dropped, or be fed as a real year into the
    # rules comparing medal years with the birth date or career end.
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|Weitsprung}}}}"
    assert parse.extract_medal_years(value) == []
    assert len(parse.extract_implausible_medal_years(value)) == 1


@pytest.mark.parametrize(
    "year_place",
    ["1800 Paris", "1896 Athen", "Leipzig 1986", "2099 Doha", "1.–3. Juli 2019 Doha"],
)
def test_plausible_medal_year_is_extracted_not_reported(year_place):
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|Weitsprung}}}}"
    assert len(parse.extract_medal_years(value)) == 1
    assert parse.extract_implausible_medal_years(value) == []


@pytest.mark.parametrize(
    "year_place",
    [
        "Winnipeg",  # place only (real entry: Kellie Suttle)
        "unbekannt",
        "",
        "12-mal",  # a count, not a year
        "<ref>abgerufen 2105</ref>",  # only digits are in a ref
        "4×400 m Staffel",  # distances only
        "10.000 m Rom",
        "10 000 m Rom",
        "10&#160;000 m Rom",
        "10&#160;000 Rom",  # a thousands group isn't a year even without unit
        '<span style="width:100px">Rom</span>',  # digits only in markup
        "Rom {{0|00}}",
        "{{nowrap|Rom {{0|000}}}}",  # nested spacer
        "[[Datei:Flagge 1999.svg|100px]] Rom",  # image link
        "Rom 1000px",
        "Rom&#160;",
        # 3- and 5+-digit numbers are never reported (maintainer decision).
        "205 Doha",
        "Rom 205",
        "Doha&#160;205",
        "20190 Doha",  # not split into 2019 + 0 either
        "20191",
        "9" * 5000,  # far beyond int()'s default digit limit
        "4×400 m Staffel 205",
        "1500 Metres",
        "2000 Metern Hindernis",
        "Rom{{Webarchiv|url=x|wayback=20150302}}",
        "Rom{{FNZ|1|Ergebnisse 2105}}",
        "Rom{{Literatur|Titel=Chronik|Jahr=2105}}",
        "Rom{{#tag: ref|abgerufen am 2. März 2105}}",
    ],
)
def test_medal_entry_without_year_is_neither_extracted_nor_reported(year_place):
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|Weitsprung}}}}"
    assert parse.extract_medal_years(value) == []
    assert parse.extract_implausible_medal_years(value) == []


@pytest.mark.parametrize(
    "year_place",
    [
        "Doha&#160;2019",  # the entity's digits aren't a number "160"
        "Doha&nbsp;2019",
        "Doha&#x202F;2019",
        "1.&#8211;3. Juli 2019",
        "4×100 m Rom 2019",  # a distance before the year
        "400-m-Hürden Rom 2019",
        "1500 m Rom 2019",  # a 4-digit distance
        "3000 m Hindernis Rom 2019",
        "2000 m Hindernis Rom 2019",  # a distance that looks like a year
        "5000-m-Lauf Rom 2019",
        "10 km Rom 2019",
        "800 Meter Rom 2019",
        "10.000 m Rom 2019",  # thousands grouping
        '<span style="color:#808080">Doha</span> 2019',  # tag attributes
        "Rom {{0|00}}2019",  # invisible padding template
        "{{CAN|Olympische Sommerspiele 2019|2=2019 Montreal}}",
        "[[Leichtathletik-Weltmeisterschaften 2019|Doha 2019]]",
        "Rom 2105 2019",  # the first *plausible* year counts
        "100 mH Rom 2019",
        "10 Kilometer Rom 2019",
        "1760 yd Rom 2019",
        "1000 Meilen Rom 2019",
        "1000 Meile Rom 2019",
        "2000 Metern Hindernis Rom 2019",
        "2000 <small> m</small> Hindernis Rom 2019",  # tags become spaces
        "2000 {{nbsp}} m Hindernis Rom 2019",
        "1500 Metres Rom 2019",
        "1000 Kilometern Rom 2019",
        "1000 Miles Rom 2019",
        "1000 Yards Rom 2019",
        # Footnote/citation templates are dropped, not read.
        "Doha 2019{{#tag:ref|Ergebnisliste, abgerufen am 2. März 2015}}",
        "{{efn|Stand 2015}}Doha 2019",
        "{{Anm.|1999 annulliert}}Doha 2019",
        "{{Internetquelle|url=x|titel=Ergebnisse 2015|abruf=2020-01-01}} Doha 2019",
        # Tags and templates separate digits instead of gluing them.
        "2019<br />2012 Rom",
        "2019<br>2012 Rom",
        "Doha 2019<sup>1</sup>",
        "Doha 2019<sup>1234</sup>",  # footnote markers are dropped
        "Doha 2019{{FN|1}}",
        "<small>1</small>2019 Doha",
        "{{nowrap|Rom {{0|000}}2019}}",
        "[[Datei:Flagge 1999.svg|1800px]] Rom 2019",
    ],
)
def test_medal_year_not_confused_by_entities_or_distances(year_place):
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|Weitsprung}}}}"
    assert parse.extract_medal_years(value) == [2019]
    assert parse.extract_implausible_medal_years(value) == []


@pytest.mark.parametrize(
    ("year_place", "expected"),
    [
        ("Rom 2105", 2105),
        ("400 m Rom 2105", 2105),  # the distance is never a candidate
        ("3000 m Hindernis Rom 2105", 2105),
        ('<span style="color:#808080">Rom</span> 2105', 2105),
        ("Rom 205 2105", 2105),  # only 4-digit numbers are reported
        ("2105<br />20190", 2105),  # the tag separates the two numbers
        # The ref's 2015 must not hide the typo as a plausible year.
        ("2105 Doha{{#tag:ref|Ergebnisliste, abgerufen am 2. März 2015}}", 2105),
        ("2105 Doha{{Ref|abgerufen 2015}}", 2105),
        ("2105 Doha{{FN|2015}}", 2105),
    ],
)
def test_implausible_medal_year_candidate(year_place, expected):
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|Weitsprung}}}}"
    assert parse.extract_medal_years(value) == []
    assert parse.extract_implausible_medal_years(value) == [expected]


def test_medal_year_after_short_count_is_used():
    # Real entry (Harald Schmid): a count prefix before the years.
    value = "{{Medaillen Sommersport|Gold|12-mal:<br />1977, 1978, 1980|400 m Hürden}}"
    assert parse.extract_medal_years(value) == [1977]
    assert parse.extract_implausible_medal_years(value) == []


def test_extract_implausible_medal_years_mixed_entries():
    value = (
        "{{Medaillen Sommersport|Gold|2105 Doha|100 m|Silber|2009 Berlin|200 m"
        "|Bronze|Rom 1799|400 m|Silber|Rom 205|200 m|Gold|Winnipeg|800 m}}"
    )
    assert parse.extract_medal_years(value) == [2009]
    assert parse.extract_implausible_medal_years(value) == [2105, 1799]


def test_extract_medal_years_huge_digit_param_name_does_not_crash():
    # A template param whose *name* (not value) is a digit string is
    # treated as positional by mwparserfromhell. Python 3.11+'s int()
    # refuses digit runs beyond a fixed length
    # (sys.get_int_max_str_digits(), 4300 by default), so a hostile or
    # corrupted extra param with a huge numeric name must be ignored
    # (excluded as bogus), not crash the sort that orders positional
    # params.
    value = "{{Medaillen Sommersport|Gold|2019 Doha|100 m|" + "9" * 5000 + "=extra}}"
    assert parse.extract_medal_years(value) == [2019]


@pytest.mark.parametrize(
    ("year_place", "shown_year", "target_year"),
    [
        # real: Robert Korzeniowski
        ("[[Olympische Sommerspiele 1996/Leichtathletik|Sydney 2000]]", 2000, 1996),
        # real: Tamara Press (year first)
        ("[[Sommer-Universiade 1961|1963 Porto Alegre]]", 1963, 1961),
        # real: Katharina Molitor (refs after the link)
        (
            '[[European Throwing Cup 2018|Split 2008]]<ref name="Gruppe B/1" />'
            '<ref name="Gruppe B/2" />',
            2008,
            2018,
        ),
        # The year next to the link counts if the label has none.
        ("[[Leichtathletik-Europameisterschaften 1980|Prag]] 1978", 1978, 1980),
        ("1978 [[Leichtathletik-Europameisterschaften 1980|Prag]]", 1978, 1980),
        # An event's subpage isn't a season, nor is its distance a year.
        (
            "[[Leichtathletik-Europameisterschaften 1982/4 × 100 m der Frauen"
            "|Prag 1978]]",
            1978,
            1982,
        ),
        (
            "[[Olympische Sommerspiele 1988/2000 m Hindernis|Barcelona 1992]]",
            1992,
            1988,
        ),
        # The year counts even if an anchor follows it.
        ("[[Olympische Sommerspiele 1988#100 m Hürden|1992 Barcelona]]", 1992, 1988),
        ("{{nowrap|[[Olympische Sommerspiele 1996|Sydney 2000]]}}", 2000, 1996),
        ("<small>[[Olympische Sommerspiele 1996|Sydney 2000]]</small>", 2000, 1996),
        # A year or link in a footnote, or an image, doesn't make it ambiguous.
        (
            "[[Olympische Sommerspiele 1996|Sydney]] 2000<ref>[[IAAF]], abgerufen "
            "am 2. März 2015</ref> [[Datei:Rekord 2004.svg|20px]]",
            2000,
            1996,
        ),
        ("[[:en:1996 Summer Olympics|Sydney 2000]]", 2000, 1996),
        # A postponed event only accepts its own year held, and no other event does.
        ("[[Asienspiele 2022/Leichtathletik|Hangzhou 2021]]", 2021, 2022),
        ("[[Asienspiele 2018/Leichtathletik|Hangzhou 2023]]", 2023, 2018),
        ("[[Olympische Sommerspiele 2020/Leichtathletik|Tokio 2022]]", 2022, 2020),
        ("[[Olympische Sommerspiele 2016/Leichtathletik|Tokio 2021]]", 2021, 2016),
        ("[[Leichtathletik-Europameisterschaften 2020|Paris 2021]]", 2021, 2020),
        # real: Louise Wieland (the Games of 2025, linked to those of 2021)
        ("[[Summer World University Games 2021|2025 Rhein-Ruhr]]", 2025, 2021),
        ("[[Südostasienspiele 2023/Leichtathletik|Hanoi 2021]]", 2021, 2023),
        (
            "[[Leichtathletik-U20-Weltmeisterschaften 2018|Nairobi 2021]]",
            2021,
            2018,
        ),
        ("[[U.S. Olympic Trials 2016 (Leichtathletik)|Eugene 2021]]", 2021, 2016),
        # Labelled flag-template links (named 2=, positional 2, anchor,
        # historical code, adjacent year, wrapped in template/tag).
        ("{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}", 1977, 1976),
        ("{{CAN|Olympische Sommerspiele 1976|1977 Montreal}}", 1977, 1976),
        (
            "{{CAN|Olympische Sommerspiele 1976#Leichtathletik|2=1977 Montreal}}",
            1977,
            1976,
        ),
        (
            "{{DEU-1949|Deutsche Leichtathletik-Hallenmeisterschaften 1976"
            "|2=1977 Dortmund}}",
            1977,
            1976,
        ),
        ("{{CAN|Olympische Sommerspiele 1976|2=Montreal}} 1977", 1977, 1976),
        (
            "{{nowrap|{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}}}",
            1977,
            1976,
        ),
        (
            "<small>{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}</small>",
            1977,
            1976,
        ),
    ],
)
def test_medal_link_mismatch_is_extracted(year_place, shown_year, target_year):
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|100 m}}}}"
    mismatches = parse.extract_medal_link_mismatches(value)
    assert [(m.shown_year, m.target_year) for m in mismatches] == [
        (shown_year, target_year)
    ]


@pytest.mark.parametrize(
    "year_place",
    [
        # real: Monika Hamann
        "[[Leichtathletik-Europameisterschaften 1978/4 × 100 m der Frauen|Prag 1978]]",
        # real: Raúl Spank
        "[[Leichtathletik-Junioreneuropameisterschaften 2007|Hengelo]] 2007",
        # Postponed, but shown with the official year. real: Asienspiele entries
        "[[Asienspiele 2022/Leichtathletik|Hangzhou 2022]]",
        # The 2020 Games were held in 2021, so that year is correct too.
        "[[Olympische Sommerspiele 2020/Leichtathletik|Tokio 2021]]",
        "[[Olympische_Sommerspiele_2020|Tokio]] 2021",
        "[[Olympische Spiele 2020|2021 Tokio]]",
        "[[Sommer-Paralympics 2020/Leichtathletik|Tokio 2021]]",
        # Likewise the Asian Games of 2022, held in 2023.
        "[[Asienspiele 2022/Leichtathletik|Hangzhou 2023]]",
        # Chengdu, held in 2023. real: Shaun Maswanganyi
        "[[Summer World University Games 2021/Leichtathletik|Chengdu 2023]]",
        "[[Summer World University Games 2021|Chengdu 2021]]",
        # Nairobi, held in 2021. real: Erwan Konaté
        "[[Leichtathletik-U20-Weltmeisterschaften 2020|Nairobi 2021]]",
        # Eugene, held in 2021. real: Katie Moon
        "[[U.S. Olympic Trials 2020 (Leichtathletik)|Eugene 2021]]",
        # Hanoi, held in 2022.
        "[[Südostasienspiele 2021/Leichtathletik|Hanoi 2022]]",
        # Anchor years needn't be the event's. real: Josef Klik
        "[[Universiade#Vorläufer-Veranstaltungen vor 1959|Paris 1957]]",
        # real: Kellie Suttle (no shown year)
        "[[Panamerikanische Spiele 1999/Leichtathletik|Winnipeg]]",
        # real: Bernadette Meier-Brändle (no target year)
        "[[Tessin-Marathon#Marathon|Tenero 1997]]",
        # real: Matthias Beham (several shown years, none in the target)
        "[[Österreichischer Leichtathletik-Verband|2000]], 2002",
        # No label, so nothing is shown that could contradict the target.
        "[[Leichtathletik-Europameisterschaften 1980]] 1978",
        # Seasons and several years are ambiguous on either side.
        "[[Crosslauf-Saison 2004/05|Rom 2006]]",
        "[[Crosslauf-Saison 1999/2000|Rom 2006]]",
        "[[Crosslauf-Saison 2004–05|Rom 2006]]",
        "[[Crosslauf-Meisterschaften 2006|Rom 2004/05]]",
        "[[Crosslauf-Meisterschaften 2006|Rom]] 2004/05",
        "[[Crosslauf-Meisterschaften 2006|Rom 2004, 2005]]",
        # The year belongs to the other link.
        "[[Olympische Sommerspiele 1980|Moskau]], [[Weltcup 1981|1981]]",
        # Years outside 1800-2099 are medal_year_implausible's business.
        "[[Olympische Sommerspiele 2008|Peking 2108]]",
        # Footnotes and images don't show or link an event.
        "Sydney 2000<ref>[[Olympische Sommerspiele 1996|Bericht 2000]]</ref>",
        "Sydney 2000{{FN|[[Olympische Sommerspiele 1996|Bericht 2000]]}}",
        "[[Olympische Sommerspiele 1996|Atlanta]]<ref>abgerufen 2015</ref>",
        "[[Datei:Siegerehrung 1996.jpg|Sydney 2000]]",
        "[[:Datei:Siegerehrung 1996.jpg|Sydney 2000]]",
        # Matching real flag-template links.
        # real: Inge Helten
        "{{CAN|Olympische Sommerspiele 1976|2=1976 Montreal}}",
        # real: Ute Hedicke
        "{{DEU|Deutsche Leichtathletik-Hallenmeisterschaften 1976|2=1976 Dortmund}}",
        # Postponed event and anchor-only year in flag-template links.
        "{{CAN|Olympische Sommerspiele 2020|2=2021 Tokio}}",
        "{{CAN|Universiade#Vorläufer-Veranstaltungen vor 1959|2=1957 Paris}}",
        # Flag-template calls that don't form a labelled link.
        "{{CAN|Olympische Sommerspiele 1976}} 1977",
        "{{CAN|#|2=1977 Montreal}}",
        "{{CAN|Ziel=Olympische Sommerspiele 1976|2=1977 Montreal}}",
        "{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal"
        "|Ziel=Olympische Sommerspiele 1976}}",
        # Mixed-case helper template isn't a country flag template.
        "{{Flagicon|Olympische Sommerspiele 1976|1977 Montreal}}",
        # Flag-template links inside footnotes are ignored.
        "Montreal 1976<ref>{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}</ref>",
        "Montreal 1976{{FN|{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}}}",
        # Flag-only arguments supply neither visible years nor links.
        "{{CAN|Olympische Sommerspiele 1976|2=Montreal}} {{USA|#|2=1977}}",
        "{{USA|#|2=[[Weltcup 1976|1977]]}}",
        # Two links where the adjacent year belongs to the other link.
        "{{CAN|Olympische Sommerspiele 1976|2=Montreal}}, [[Weltcup 1977|1977]]",
        "{{CAN|Olympische Sommerspiele 1976|2=Montreal}}, {{USA|Weltcup 1977|2=1977}}",
    ],
)
def test_medal_link_without_clear_mismatch_is_not_extracted(year_place):
    value = f"{{{{Medaillen Sommersport|Gold|{year_place}|100 m}}}}"
    assert parse.extract_medal_link_mismatches(value) == []


def test_medal_link_mismatch_flag_template_entry_text():
    value = (
        "{{Medaillen Sommersport|Silber"
        "|{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}|4 × 100 m}}"
    )
    assert parse.extract_medal_link_mismatches(value) == [
        parse.MedalLinkMismatch(
            entry="Silber | 1977 Montreal | 4 × 100 m",
            shown_year=1977,
            target="Olympische Sommerspiele 1976",
            target_year=1976,
        )
    ]


def test_medal_link_mismatch_in_list_of_years():
    # Form of a real entry (Harald Schmid), with one target changed: each
    # link is compared with its own label.
    value = (
        "{{Medaillen Sommersport|Gold|12-mal:<br />"
        "[[Deutsche Leichtathletik-Meisterschaften 1977|1977]], "
        "[[Deutsche Leichtathletik-Meisterschaften 1977#Männer|1978]]"
        "<ref>Bericht</ref>|400 m Hürden}}"
    )
    assert parse.extract_medal_link_mismatches(value) == [
        parse.MedalLinkMismatch(
            entry="Gold | 12-mal: 1977, 1978 | 400 m Hürden",
            shown_year=1978,
            target="Deutsche Leichtathletik-Meisterschaften 1977",
            target_year=1977,
        )
    ]


@pytest.mark.parametrize(
    "tail,expected",
    [
        # Truncated last entry: color and year/place only (issue #25,
        # real example from Evangelina Thomas).
        ("|Bronze|Medellín 2010", ("Bronze", "Medellín 2010", "")),
        # Truncated last entry: color only.
        ("|Silber", ("Silber", "", "")),
        # Empty discipline (real example from Juri Borsakowski).
        ("|Gold|Rom 1987| ", ("Gold", "Rom 1987", "")),
        # A comment alone doesn't fill a value.
        ("|Gold|Rom 1987|<!-- Disziplin -->", ("Gold", "Rom 1987", "")),
        # Values without a color.
        ("||Rom 1987|100 m", ("", "Rom 1987", "100 m")),
    ],
)
def test_extract_incomplete_medal_entries(tail, expected):
    value = "{{Medaillen Sommersport|Wo=Olympia|Gold|2008 Peking|100 m" + tail + "}}"
    assert parse.extract_incomplete_medal_entries(value) == [expected]


@pytest.mark.parametrize(
    "value",
    [
        "",
        "{{Medaillen Sommersport|Wo=Olympia|Gold|2008 Peking|100 m}}",
        # A stray trailing "|" adds an empty group, not a medal.
        "{{Medaillen Sommersport|Wo=Olympia|Gold|2008 Peking|100 m|}}",
        "{{Medaillen Sommersport|Wo=Olympia|Gold|2008 Peking|100 m|||}}",
        # Kopf= is named, not one of the positional values.
        "{{Medaillen Sommersport|Kopf=Für {{GDR}}|Wo=Olympia|Gold|1980 Moskau|100 m}}",
        # "|" inside a link or a nested template isn't a separator.
        "{{Medaillen Sommersport|Wo=EM|Gold"
        "|[[Leichtathletik-Europameisterschaften 2010|Barcelona 2010]]"
        "|[[Leichtathletik-Europameisterschaften 2010/100 m|100 m]]}}",
        "{{Medaillen Sommersport|Wo=EM|Platz 5"
        "|{{POL|Leichtathletik-Halleneuropameisterschaften 1975|2=1975 Kattowitz}}"
        "|6,25 m}}",
        # A struck-through (stripped) medal still has all three values.
        "{{Medaillen Sommersport|Wo=Olympia|<s>Gold</s>|<s>London 2012</s>"
        "|<s>Hammerwurf</s>}}",
        # Explicitly numbered values count like unnamed ones.
        "{{Medaillen Sommersport|Wo=Olympia|1=Gold|2=2008 Peking|3=100 m}}",
        # Comments around the values.
        "{{Medaillen Sommersport|Wo=Olympia<!-- x -->\n| Gold <!-- a -->"
        "| 2008 Peking\n| 100 m <!-- b -->\n}}",
    ],
)
def test_extract_incomplete_medal_entries_legitimate_forms(value):
    assert parse.extract_incomplete_medal_entries(value) == []


def test_extract_incomplete_medal_entries_across_several_calls():
    value = (
        "{{Medaillen Sommersport|Wo=Olympia|Gold|2008 Peking|100 m|Silber}}\n"
        "{{Medaillen Sommersport|Wo=WM|Gold|2009 Berlin|100 m}}\n"
        "{{Medaillen Sommersport|Wo=EM|Bronze|Rom 1987}}"
    )
    assert parse.extract_incomplete_medal_entries(value) == [
        ("Silber", "", ""),
        ("Bronze", "Rom 1987", ""),
    ]


def test_extract_incomplete_medal_entries_real_bolt_none(bolt_params):
    assert parse.extract_incomplete_medal_entries(bolt_params["medaillen"]) == []


def test_parse_medal_aliases_real_template_excerpt(medal_template_source):
    assert parse.parse_medal_aliases(medal_template_source) == {
        "Olympische Sommerspiele": "Olympische Spiele",
        "[[Olympische Sommerspiele]]": "Olympische Spiele",
        "Olympische Spiele": "Olympische Spiele",
        "[[Olympische Spiele]]": "Olympische Spiele",
        "Olympia": "Olympische Spiele",
        "Commonwealth Games": "Commonwealth Games",
        "British Empire Games": None,
        "Leichtathletik-Europameisterschaften": "Europameisterschaften",
        "Leichtathletik-EM": "Europameisterschaften",
        "Leichtathletik-Afrikameisterschaften": "Afrikameisterschaften",
        "Leichtathletik-Asienmeisterschaften": None,
    }


@pytest.mark.parametrize(
    ("cases", "expected"),
    [
        # The first of two equal names wins, like in MediaWiki.
        ("|EM=[[Datei:EAA.svg]]&nbsp;[[EM]]|EM=[[X]]", {"EM": "EM"}),
        # Comments belong neither to a name nor to its output.
        ("|<!-- alt -->EM=[[X]]<!-- [[Datei:EAA.svg]] -->", {"EM": None}),
        # A name sharing the default output isn't a known one, and the
        # default doesn't hide the names after it.
        ("|#default={{{Wo}}}|WM=[[Datei:WA.svg]] [[X|WM]]", {"WM": "WM"}),
        # Names at the end without any output of their own.
        ("|EM=[[X]]|WM", {"EM": None}),
    ],
)
def test_parse_medal_aliases_switch_details(cases, expected):
    source = "{{medaillen|Wo={{#switch:{{{Wo|}}}" + cases + "}}}}"
    assert parse.parse_medal_aliases(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "",
        "#WEITERLEITUNG [[Vorlage:Medaillen]]",
        # A #switch over another argument isn't the competition list.
        "{{medaillen|Kopf={{#switch:{{{Kopf|}}}|DDR=[[Datei:DDR.svg]]}}}}",
    ],
)
def test_parse_medal_aliases_without_competition_list(source):
    assert parse.parse_medal_aliases(source) == {}


@pytest.mark.parametrize(
    ("wo", "target", "shown"),
    [
        # real: Haile Gebrselassie
        (
            "[[Leichtathletik-Afrikameisterschaften|Afrikameisterschaften]]",
            "Leichtathletik-Afrikameisterschaften",
            "Afrikameisterschaften",
        ),
        # real: Simone Niggli-Luder
        ("[[World Games]]", "World Games", "World Games"),
        # real: Roger Bannister
        (
            "[[Commonwealth Games | British Empire and Commonwealth Games]]",
            "Commonwealth Games",
            "British Empire and Commonwealth Games",
        ),
        ("[[Commonwealth_Games|''CWG'']]", "Commonwealth Games", "CWG"),
    ],
)
def test_extract_linked_medal_events(wo, target, shown):
    value = f"{{{{Medaillen Sommersport | Wo = {wo}<!-- x -->\n|Gold|1954|Meile}}}}"
    assert parse.extract_linked_medal_events(value) == [
        parse.LinkedMedalEvent(value=wo, target=target, shown=shown)
    ]


@pytest.mark.parametrize(
    "value",
    [
        "",
        "{{Medaillen Sommersport|Wo=Leichtathletik-EM|Gold|Rom 1987|100 m}}",
        "{{Medaillen Sommersport|Gold|[[Rom]]|100 m}}",
        # A linked heading is no competition name.
        "{{Medaillen Sommersport|Kopf=[[World Games]]|Wo=EM|Gold|Rom 1987|100 m}}",
        # Another template's Wo=.
        "{{Medaillen Wintersport|Wo=[[World Games]]|Gold|Rom 1987|100 m}}",
        # The link isn't all there is: a logo added by hand, a note on the
        # team (both real forms), a footnote.
        "{{Medaillen Sommersport|Wo=[[Datei:Flag of PASO.svg|30px]] "
        "[[Panamerikanische Spiele]]|Gold|1987 Indianapolis|100 m}}",
        "{{Medaillen Sommersport|Wo=[[Leichtathletik-Weltmeisterschaften|"
        "Weltmeisterschaften]]\n{{MedaillenLand | {{DDR}} }}|Gold|Rom 1987|100 m}}",
        "{{Medaillen Sommersport|Wo=[[World Games]]<ref>IWGA</ref>|Gold|2001|OL}}",
    ],
)
def test_extract_linked_medal_events_ignores_other_values(value):
    assert parse.extract_linked_medal_events(value) == []


def test_extract_linked_medal_events_lists_each_value_once():
    call = "{{Medaillen Sommersport|Wo=[[%s]]|Gold|2001 Akita|OL}}"
    value = "\n".join(call % name for name in ("World Games", "EM", "World Games"))
    events = parse.extract_linked_medal_events(value)
    assert [event.target for event in events] == ["World Games", "EM"]


def test_truncated_medal_entry_still_skipped_by_medal_years():
    # Unchanged since issue #25: the other medal rules still don't read
    # a truncated last entry, it's reported as incomplete instead.
    value = "{{Medaillen Sommersport|Wo=WM|Gold|2008 Peking|100 m|Silber|2012 London}}"
    assert parse.extract_medal_years(value) == [2008]
    counts = parse.medal_counts_by_category(value)["weltmeisterschaften"]
    assert (counts["gold"], counts["silber"]) == (1, 0)


@pytest.mark.parametrize(
    "label_a,label_b,expected_key",
    [
        ("Leichtathletik-EM", "Europameisterschaften", "europameisterschaften"),
        (
            "Leichtathletik-Hallen-WM",
            "Hallenweltmeisterschaften",
            "hallenweltmeisterschaften",
        ),
        ("Olympia", "Olympische Spiele", "olympischespiele"),
        (
            "Leichtathletik-Junioren-WM",
            "Juniorenweltmeisterschaften",
            "u20weltmeisterschaften",
        ),
    ],
)
def test_normalize_competition_name_matches_across_naming_conventions(
    label_a, label_b, expected_key
):
    assert parse.normalize_competition_name(label_a) == expected_key
    assert parse.normalize_competition_name(label_b) == expected_key


def test_normalize_competition_name_empty():
    assert parse.normalize_competition_name("") == ""


def test_medal_counts_by_category_real_bolt(bolt_params):
    counts = parse.medal_counts_by_category(bolt_params["medaillen"])
    assert counts["olympischespiele"] == {
        "label": "Olympia",
        "gold": 8,
        "silber": 0,
        "bronze": 0,
    }
    assert counts["weltmeisterschaften"] == {
        "label": "Leichtathletik-WM",
        "gold": 11,
        "silber": 2,
        "bronze": 1,
    }


@pytest.mark.parametrize(
    "discipline",
    [
        # real: Binnaz Uslu, Karoline Bjerkeli Grøvdal, Hugo Hay
        "U23-Einzel",
        "U20 Einzel",
        "U23-Team",
        "U18-Mannschaft",
        "Juniorinnen <small>Mannschaft</small>",
        "Team (Juniorinnen)",
        "Berglauf, Junioren",
        "8087&nbsp;m (U23)",
        "[[Crosslauf|U20-Team]]",
        "Jugend",
    ],
)
def test_medal_counts_by_category_seniors_only_leaves_out_junior_medals(discipline):
    value = (
        "{{Medaillen Sommersport|Wo=Crosslauf-Europameisterschaften"
        f"|Gold|Heringsdorf 2004|{discipline}|Silber|Albufeira 2010|Einzel}}}}"
    )
    [seniors] = parse.medal_counts_by_category(value, seniors_only=True).values()
    assert (seniors["gold"], seniors["silber"], seniors["bronze"]) == (0, 1, 0)
    [everyone] = parse.medal_counts_by_category(value).values()
    assert (everyone["gold"], everyone["silber"], everyone["bronze"]) == (1, 1, 0)


@pytest.mark.parametrize(
    "discipline",
    [
        "Einzel",
        "4 × 100 m",
        # A junior record can be set at a senior championship.
        "86,56 m [[Datei:Rekord.svg|20px|Junioreneuroparekord]]",
        "86,56 m (Juniorenweltrekord)",
        # Only the text shown names the age class, not a link's target.
        "[[Leichtathletik-U20-Weltrekorde|100 m]]",
    ],
)
def test_medal_counts_by_category_seniors_only_keeps_senior_medals(discipline):
    value = (
        "{{Medaillen Sommersport|Wo=Weltmeisterschaften"
        f"|Gold|Doha 2019|{discipline}}}}}"
    )
    [seniors] = parse.medal_counts_by_category(value, seniors_only=True).values()
    assert seniors["gold"] == 1


def test_medal_counts_by_category_huge_digit_param_name_does_not_crash():
    # Same class of bug as test_extract_medal_years_huge_digit_param_name_
    # does_not_crash, but going through medal_counts_by_category's own
    # positional-param sort instead of _iter_medal_entries's.
    value = (
        "{{Medaillen Sommersport|Wo=Weltmeisterschaften"
        "|Gold|2019 Doha|100 m|" + "9" * 5000 + "=extra}}"
    )
    counts = parse.medal_counts_by_category(value)
    assert counts["weltmeisterschaften"] == {
        "label": "Weltmeisterschaften",
        "gold": 1,
        "silber": 0,
        "bronze": 0,
    }


def test_medal_totals_by_category_real_bolt(bolt_params):
    totals = parse.medal_totals_by_category(bolt_params["Medaillenspiegel"])
    assert totals["olympischespiele"] == {
        "label": "Olympische Spiele",
        "gold": 8,
        "silber": 0,
        "bronze": 0,
    }
    assert totals["u20weltmeisterschaften"] == {
        "label": "Juniorenweltmeisterschaften",
        "gold": 1,
        "silber": 2,
        "bronze": 0,
    }


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        ("8", (8, 0, 0)),
        ("8|2", (8, 2, 0)),
        ("4=2", (0, 0, 2)),
    ],
)
def test_medal_totals_by_category_defaults_missing_counts_to_zero(
    counts: str, expected: tuple[int, int, int]
) -> None:
    value = f"{{{{Medaillenspiegel|Olympische Spiele|{counts}}}}}"
    entry = parse.medal_totals_by_category(value)["olympischespiele"]
    assert (entry["gold"], entry["silber"], entry["bronze"]) == expected


@pytest.mark.parametrize(
    "value",
    [
        # A label without counts may be unfinished.
        "{{Medaillenspiegel|Olympische Spiele}}",
        # Counts without a label (parameter 1 missing or empty) can't be
        # matched to a competition.
        "{{Medaillenspiegel|2=1}}",
        "{{Medaillenspiegel|1=|2=1}}",
    ],
)
def test_medal_totals_by_category_skips_call_without_label_or_counts(
    value: str,
) -> None:
    assert parse.medal_totals_by_category(value) == {}


def test_medal_totals_by_category_huge_digit_run_does_not_crash():
    # Python 3.11+'s int() refuses digit runs beyond a fixed length
    # (sys.get_int_max_str_digits(), 4300 by default) and raises
    # ValueError instead of converting. Medaillenspiegel counts are
    # regular wikitext, so a hostile or corrupted value like this must
    # be treated as not a number (kept as shortened raw text), not crash.
    value = "{{Medaillenspiegel|Olympische Spiele|" + "9" * 5000 + "|0|0}}"
    totals = parse.medal_totals_by_category(value)
    entry = totals["olympischespiele"]
    assert isinstance(entry["gold"], str)
    assert entry["gold"].startswith("999") and entry["gold"].endswith("…")
    assert len(entry["gold"]) < 100
    assert (entry["silber"], entry["bronze"]) == (0, 0)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3", 3),
        ("0", 0),
        (" 3 ", 3),
        ("", 0),
        ("-", 0),
        ("–", 0),
        ("—", 0),
        ("3<ref>Quelle, abgerufen am 2. März 2015</ref>", 3),
        ("3<!-- Stand 2019 -->", 3),
        ("<small>3</small>", 3),
        ("[[Liste der Weltmeister|3]]", 3),
        ("{{0}}3", 3),
        ("3&nbsp;", 3),
        ("{{0}}", 0),
        (" {{0}} ", 0),
        ("{{formatnum:3}}", 3),
        ("{{formatnum: 12 }}", 12),
        # A leading number counts; an annotation after it is ignored.
        ("3 (+1)", 3),
        ("3*", 3),
        ("3<small>(+1 Staffel)</small>", 3),
        ("viele", "viele"),
        ("?", "?"),
        ("(3)", "(3)"),
        # No visible text, but not empty either: unknown, not 0.
        ("{{?}}", "{{?}}"),
        ("{{k.A.}}", "{{k.A.}}"),
        ("<!-- unbekannt -->", "<!-- unbekannt -->"),
        ("{{?}}<ref>Quelle</ref>", "{{?}}<ref>Quelle</ref>"),
        ("<small><!-- unbekannt --></small>", "<small><!-- unbekannt --></small>"),
        # Visible dashes alone mean 0, whatever surrounds them.
        ("{{kA}}", "{{kA}}"),
        ("{{k. A.}}", "{{k. A.}}"),
        ("{{Unbekannt}}", "{{Unbekannt}}"),
        ("<!-- ? -->", "<!-- ? -->"),
        ("<!-- Anzahl unbekannt -->", "<!-- Anzahl unbekannt -->"),
        ("<!-- k. A. -->", "<!-- k. A. -->"),
        ("<!-- n.b. -->", "<!-- n.b. -->"),
        # Review 5 regressions: other comments and invisible templates
        # are no "unknown" marker, so the count stays empty, i.e. 0.
        ("<!-- Stand 2019 -->", 0),
        ("<!-- bitte aktualisieren -->", 0),
        ("{{nbsp}}", 0),
        ("{{–}}", 0),
        ("–{{?}}", 0),
        ("–<!-- keine -->", 0),
        ("{{nowrap|–}}", 0),
        ("{{center|-}}", 0),
        ("<small>-<ref>{{World Athletics|id=123}}</ref></small>", 0),
        # A nested ref (with a template in it) is still just a source.
        ("<small><ref>{{World Athletics|id=123}}</ref></small>", 0),
        ("−", 0),
        ("‒", 0),
        ("‐", 0),
        ("‑", 0),
        ("―", 0),
        ("- x", "- x"),
        # An empty value with a source is still empty.
        ("<ref>Quelle</ref>", 0),
        ("<ref>{{Internetquelle|url=x|titel=y}}</ref>", 0),
        ("<!---->", 0),
        # Review regressions: dashes and blanks in markup or entities.
        ("&ndash;", 0),
        ("&mdash;", 0),
        ("–<ref>Quelle</ref>", 0),
        ("''–''", 0),
        ("<small>-</small>", 0),
        ("&nbsp;", 0),
        ("- -", 0),
        # Review regressions: nested formatnum, struck-out old counts.
        ("<small>{{formatnum:2}}</small>", 2),
        ("'''{{formatnum:4}}'''", 4),
        ("<s>2</s> 3", 3),
        ("<del>2</del>3", 3),
        ("<strike>2</strike> 3", 3),
        ("<s>2</s>", 0),
    ],
)
def test_medal_totals_by_category_reads_count(raw, expected):
    value = f"{{{{Medaillenspiegel|Weltmeisterschaften|{raw}|0|0}}}}"
    totals = parse.medal_totals_by_category(value)
    assert totals["weltmeisterschaften"]["gold"] == expected


def test_medal_totals_by_category_non_numeric_is_not_zero():
    # Regression test for #27: a non-numeric total used to be dropped,
    # leaving the count at 0 as if the article declared 0.
    value = "{{Medaillenspiegel|Olympische Spiele|viele|1|0}}"
    entry = parse.medal_totals_by_category(value)["olympischespiele"]
    assert entry["gold"] == "viele"
    assert entry["gold"] != 0


def test_medal_totals_by_category_duplicate_category_keeps_non_numeric():
    value = (
        "{{Medaillenspiegel|Weltmeisterschaften|2|0|0}}"
        "{{Medaillenspiegel|WM|viele|1|0}}"
        "{{Medaillenspiegel|Weltmeisterschaften|1|1|0}}"
    )
    entry = parse.medal_totals_by_category(value)["weltmeisterschaften"]
    assert entry["gold"] == "viele"
    assert entry["silber"] == 2


def test_medal_totals_by_category_huge_digit_param_name_does_not_crash():
    # Same class of bug as test_extract_medal_years_huge_digit_param_name_
    # does_not_crash: an extra param with a huge numeric *name* must be
    # excluded from the positional sort, not crash it, leaving the
    # genuine positional args (label, gold, silber, bronze) intact.
    value = "{{Medaillenspiegel|Olympische Spiele|8|0|0|" + "9" * 5000 + "=extra}}"
    totals = parse.medal_totals_by_category(value)
    assert totals["olympischespiele"] == {
        "label": "Olympische Spiele",
        "gold": 8,
        "silber": 0,
        "bronze": 0,
    }


def test_medal_counts_by_category_strips_icon_link_and_medaillenland_call():
    # Real-world 'Wo' values can carry a decorative rings icon and a
    # trailing {{MedaillenLand|...}} note (per parse.py docstring) --
    # both must be stripped so the label is just the competition name.
    value = (
        "{{Medaillen Sommersport|Wo=[[Datei:Olympic rings.svg|30px]] "
        "[[Olympische Sommerspiele|Olympische Spiele]] "
        "{{MedaillenLand|{{DDR}}}}|Gold|2000 Sydney|Weitsprung}}"
    )
    counts = parse.medal_counts_by_category(value)
    assert counts["olympischespiele"] == {
        "label": "Olympische Spiele",
        "gold": 1,
        "silber": 0,
        "bronze": 0,
    }


# ---------------------------------------------------------------------
# visible_text
# ---------------------------------------------------------------------


def test_visible_text_resolves_piped_wikilink():
    text = parse.visible_text(
        "[[Olympische Sommerspiele 2008/Leichtathletik|2008 Peking]]"
    )
    assert text == "2008 Peking"


def test_visible_text_bare_wikilink_uses_title():
    assert parse.visible_text("[[Sherwood Content]]") == "Sherwood Content"


def test_visible_text_empty():
    assert parse.visible_text("") == ""


# ---------------------------------------------------------------------
# parse_date
# ---------------------------------------------------------------------


def test_parse_date_real_bolt_geburtstag_with_trailing_alter_template(bolt_params):
    # Real value: "21. August 1986 ({{Alter|1986|08|21}} Jahre)" -- the
    # trailing age-computation template must not confuse the parser.
    assert parse.parse_date(bolt_params["geburtstag"]) == DateParts(1986, 8, 21)


def test_parse_date_real_drechsler_karriereende_year_only(drechsler_params):
    assert parse.parse_date(drechsler_params["karriereende"]) == DateParts(
        2004, None, None
    )


def test_parse_date_iso():
    assert parse.parse_date("1986-08-21") == DateParts(1986, 8, 21)


def test_parse_date_datum_template():
    assert parse.parse_date("{{DATUM|21|8|1986}}") == DateParts(1986, 8, 21)


def test_parse_date_resolves_wikilinked_date():
    assert parse.parse_date("[[12. März|12. März]] [[1995]]") == DateParts(1995, 3, 12)


def test_parse_date_maerz_ascii_spelling_variant():
    assert parse.parse_date("16. Maerz 1995") == DateParts(1995, 3, 16)


def test_parse_date_austrian_jaenner_spelling_variant():
    # Real-world case found live on German Wikipedia (Herma Bauma):
    # Austrian German spells January "Jänner", not "Januar".
    assert parse.parse_date("23. Jänner 1915") == DateParts(1915, 1, 23)


def test_parse_date_austrian_feber_spelling_variant():
    assert parse.parse_date("5. Feber 1979") == DateParts(1979, 2, 5)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # Real values from the corpus (issue #39).
        ("Juni 2021", DateParts(2021, 6, None)),
        ("Jänner 2004 <small>(international)</small>", DateParts(2004, 1, None)),
        ("Mitte September 2021", DateParts(2021, 9, None)),
        ("Ende [[Februar]] [[2025]]", DateParts(2025, 2, None)),
        ("Maerz 1999", DateParts(1999, 3, None)),
        ("anfang dezember 1999", DateParts(1999, 12, None)),
        ("Mai 2015<ref>Bericht</ref>", DateParts(2015, 5, None)),
        # A full date still wins, wherever it is.
        ("Mai 2015 (offiziell 1. Juni 2016)", DateParts(2016, 6, 1)),
    ],
)
def test_parse_date_month_and_year_without_day(value, expected):
    assert parse.parse_date(value) == expected


@pytest.mark.parametrize(
    "value", ["Foo 2021", "Jan. 2021", "Junii 2021", "Juni 20215", "seit Juni 2021"]
)
def test_parse_date_month_and_year_invalid_returns_none(value):
    assert parse.parse_date(value) is None


def test_parse_date_month_and_year_only_at_the_start():
    # A leading year keeps its reading; a later month and year is context.
    assert parse.parse_date("2004 (Mai 2006 Comeback)") == DateParts(2004, None, None)


def test_date_range_of_parsed_month_and_year_spans_the_month():
    assert parse.date_range(parse.parse_date("Februar 2024")) == (
        date(2024, 2, 1),
        date(2024, 2, 29),
    )


@pytest.mark.parametrize(
    "value",
    [
        "31. Februar 1995",
        "[[31. Februar]] [[1995]]",
        "2020-13-45",
        "{{DATUM|31|2|1995}}",
        "29. Februar 2023 (Halle)",
        "31.02.2017",
        "45.13.2017",
        "31.02.2017 <small>(Stand)</small>",
        # The leading numeric date counts, not a later readable one.
        "31.02.2017 (Stand 1. Mai 2017)",
        "31.02.2017 ? unbekannt",
    ],
)
def test_is_impossible_date_true_for_nonexistent_full_date(value):
    assert parse.is_impossible_date(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "29. Februar 2024",
        "Juni 2021",
        "2021",
        "Karriereende",
        "31. Foo 1995",
        "13.01.2017",
        "29.02.2024",
    ],
)
def test_is_impossible_date_false_otherwise(value):
    assert not parse.is_impossible_date(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("13.01.2017", DateParts(2017, 1, 13)),  # real: Yusneysi Santiusti
        ("04.01.2023", DateParts(2023, 1, 4)),  # real: Jana Hartmann
        ("4. 1. 2023", DateParts(2023, 1, 4)),
        ("29.02.2024", DateParts(2024, 2, 29)),
        ("13.01.2017<ref>x</ref>", DateParts(2017, 1, 13)),
        ("13.01.2017 <small>(Stand)</small>", DateParts(2017, 1, 13)),
        ("13.01.2017&#160;(Stand)", DateParts(2017, 1, 13)),
        ("[[13.01.2017]]", DateParts(2017, 1, 13)),
        ("[[13.01.]] [[2017]]", DateParts(2017, 1, 13)),
        ("13.01.2017 [Stand]", DateParts(2017, 1, 13)),
        ("13.01.2017 ()", DateParts(2017, 1, 13)),
        ("13.01.2017.", DateParts(2017, 1, 13)),
        ("13.01.2017, Halle", DateParts(2017, 1, 13)),
        ("13.01.2017 Stand", DateParts(2017, 1, 13)),
        ("13.01.2017 (Stand) (Halle)", DateParts(2017, 1, 13)),
    ],
)
def test_parse_date_numeric_german_date(value, expected):
    assert parse.parse_date(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "Stand: 13.01.2017",
        "13.01.20171",
        # More than a plain note after a numeric date stays unparseable.
        "13.01.2017 ? unbekannt",
        "1.1.1990 oder 2.2.1991",
        "13.01.2017 (Stand 2018)",
        "13.01.2017 (unbekannt)",
        "13.01.2017 (k. A.)",
        "13.01.2017 ?",
        "13.01.2017 -",
        # Maintainer decision: trailing {{Alter|...}} after numeric date stays flagged.
        "16.12.1990 ({{Alter|1990|12|16}} Jahre)",
        # Impossible calendar dates return None.
        "31.02.2017",
        "29.02.2023",
        "29.02.1900",
    ],
)
def test_parse_date_numeric_invalid_or_ambiguous_returns_none(value):
    assert parse.parse_date(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("01.05.2010 {{GER}}", DateParts(2010, 5, 1)),
        ("01.05.2010 (bis 2014 {{GER}})", DateParts(2010, 5, 1)),
        ("13.01.2017 (ab 2018 für GER)", DateParts(2017, 1, 13)),
        ("13.01.2017 ?", DateParts(2017, 1, 13)),
    ],
)
def test_parse_leading_date_numeric_ignores_trailing_context(value, expected):
    # nationalkader: everything after the leading date is context.
    assert parse.parse_leading_date(value) == expected


@pytest.mark.parametrize(
    "value",
    ["01.05.2010 (bis 2014 {{GER}})", "13.01.2017 (ab 2018 für GER)", "13.01.2017 ?"],
)
def test_parse_date_numeric_rejects_non_plain_trailing_context(value):
    assert parse.parse_date(value) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", True),
        (".", True),
        (", Halle", True),
        ("(Stand)", True),
        ("(Stand 2018)", False),
        ("oder 2.2.1991", False),
        ("?", False),
        ("oder unbekannt", False),
        ("(k.A.)", False),
        # Review 5 of #140: more placeholder spellings, and a lone dash.
        ("/ k.A", False),
        ("(k. A)", False),
        ("(unbek.)", False),
        ("(n. b.)", False),
        ("n.b.", False),
        ("–", False),
        (" / - ", False),
        ("—", False),
        ("– Halle", True),
        (", Kapitel A", True),
        ("(Bank)", True),
        # Review 6 of #140: numbers that aren't a year are fine.
        ("(U20)", True),
        (", 10:00 Uhr", True),
        ("(Seite 3)", True),
        ("(Stand 2.3.)", False),
        # Review 7 of #140: only a plausible year that isn't a distance.
        ("(Seite 123)", True),
        ("(800 m)", True),
        ("(1500 m Halle)", True),
        ("(10000 m)", True),
        ("(1900 Meter)", True),
        ("(Stand 2018)", False),
        ("(2018-Bericht)", False),
        ("(Stand 1799)", True),
    ],
)
def test_is_plain_note(text, expected):
    assert parse.is_plain_note(text) is expected


@pytest.mark.parametrize(
    "value",
    [
        "31. Februar 1995 (Halle)",
        "2020-13-45 (Halle)",
        "31.02.2017 (Halle)",
        "{{DATUM|31|2|1995}} bis 2010",
    ],
)
def test_is_impossible_date_leading_only_true_for_impossible_leading_date(value):
    assert parse.is_impossible_date(value, leading_only=True)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "?",
        "2010",
        "seit 2010 (ab 31. Februar 2013 für GER)",
        "1999 (ab 31. Februar 2013 für Deutschland)",
        "13.01.2017 (Stand 31. Februar 2017)",
    ],
)
def test_is_impossible_date_leading_only_ignores_later_dates(value):
    assert not parse.is_impossible_date(value, leading_only=True)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # Review of #140: a date in a <ref> is not part of the value.
        ("2004<ref>Bericht vom 31. Juni 2005</ref>", False),
        ("2004 <!-- 31. Juni 2005 -->", False),
        # Review of #140: a valid leading numeric date doesn't hide an
        # impossible one after it.
        ("13.01.2017 (Stand 31. Februar 2017)", True),
        ("13.01.2017 (Stand 1. Mai 2017)", False),
        # Review 4 of #140: every written date counts, in any format.
        ("1. Mai 2017 (Stand 31. Februar 2017)", True),
        ("13.01.2017 (Stand 31.02.2017)", True),
        ("2010 (Stand 31.02.2013)", True),
        ("2010 (Stand 2013-02-31)", True),
        ("2010 (Stand {{DATUM|31|2|2013}})", True),
        ("1. Mai 2017 (Stand 13.01.2017, 2017-05-02, {{DATUM|1|2|2017}})", False),
        # Not a numeric date: part of a longer number.
        ("Version 1.31.02.2017", False),
    ],
)
def test_is_impossible_date_on_visible_text(value, expected):
    assert parse.is_impossible_date(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("13.01.2017 <small>(Stand)</small>", "13.01.2017 (Stand)"),
        ("um 1914<ref>Bericht</ref>", "um 1914"),
        ("[[Juni]] [[2021]] <!-- x -->", "Juni 2021"),
        # Nested in other tags or in each other (review round 3 of #140).
        ("2004 <small><ref>Bericht vom 31. Juni 2005</ref></small>", "2004"),
        ("2004 <small><!-- 31. Juni 2005 --> (Halle)</small>", "2004 (Halle)"),
        ("2004 <span><ref>a<ref>b</ref></ref> x</span>", "2004 x"),
        ('2004<ref name="a">x</ref><ref name="a" />', "2004"),
        # Footnote templates (review 5 of #140), also nested.
        ("2004{{#tag:ref|Bericht vom 31. Juni 2005}}", "2004"),
        ("2004{{#tag: ref|x}} (Halle)", "2004 (Halle)"),
        ("2004{{FN|1}}", "2004"),
        ("2004 <small>{{efn|31.02.2005}}</small>", "2004"),
        # Other templates stay.
        ("2004 {{GER}}", "2004 {{GER}}"),
        # HTML entities are decoded (review 6 of #140).
        ("um 1914&ndash;1918", "um 1914–1918"),
        ("13.01.2017&#160;(Stand)", "13.01.2017 (Stand)"),
        ("13.01.2017&nbsp;(Stand)", "13.01.2017 (Stand)"),
    ],
)
def test_plain_date_text_drops_refs_comments_links_and_tags(value, expected):
    assert parse.plain_date_text(value) == expected


def test_plain_date_text_empty():
    assert parse.plain_date_text("") == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # Issue #141: the visible date counts, not one in a footnote.
        ("1990<ref>Bericht vom 31. Juni 2005</ref>", DateParts(1990, None, None)),
        ("1990<ref>Abgerufen am 1. Mai 2030.</ref>", DateParts(1990, None, None)),
        ("<ref>Abgerufen am 1. Mai 2030.</ref>1990", DateParts(1990, None, None)),
        ("2004{{FN|31. Juni 2005}}", DateParts(2004, None, None)),
        ("2004 <small><ref>1. Mai 2030</ref></small>", DateParts(2004, None, None)),
        ("1990 <!-- 1. Mai 2030 -->", DateParts(1990, None, None)),
        ("<small>1995</small>", DateParts(1995, None, None)),
        ("12.&nbsp;März 1995", DateParts(1995, 3, 12)),
        # Other templates stay, so {{DATUM}} is read as before.
        ("{{DATUM|21|8|1986}}<ref>1. Mai 2030</ref>", DateParts(1986, 8, 21)),
        ("<small>{{DATUM|21|8|1986}}</small>", DateParts(1986, 8, 21)),
    ],
)
def test_parse_date_reads_the_visible_text(value, expected):
    assert parse.parse_date(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("<small>2010</small>", DateParts(2010, None, None)),
        ("<ref>1. Mai 2013</ref>2010 {{GER}}", DateParts(2010, None, None)),
        ("2010{{FN|ab 1. Mai 2013}}", DateParts(2010, None, None)),
    ],
)
def test_parse_leading_date_reads_the_visible_text(value, expected):
    assert parse.parse_leading_date(value) == expected


def test_parse_date_impossible_date_only_in_footnote_is_not_impossible():
    value = "1990<ref>Bericht vom 31. Juni 2005</ref>"
    assert parse.parse_date(value) == DateParts(1990, None, None)
    assert not parse.is_impossible_date(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Ende 2019", DateParts(2019, None, None)),
        ("Anfang 2010", DateParts(2010, None, None)),
        ("mitte 2015 (Halle)", DateParts(2015, None, None)),
    ],
)
def test_parse_date_narrowed_down_year(value, expected):
    assert parse.parse_date(value) == expected
    assert parse.parse_leading_date(value) == expected


@pytest.mark.parametrize("value", ["Ende", "Ende 20199", "Sommer 2012", "nach 2010"])
def test_parse_date_other_year_prefixes_return_none(value):
    assert parse.parse_date(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2020-05-12 (Halle)", DateParts(2020, 5, 12)),
        ("2020-05-12<ref>x</ref>", DateParts(2020, 5, 12)),
        ("2020-05-12", DateParts(2020, 5, 12)),
    ],
)
def test_parse_date_iso_date_with_trailing_text(value, expected):
    assert parse.parse_date(value) == expected


@pytest.mark.parametrize("value", ["2020-13-45 (Halle)", "2020-13-45<ref>x</ref>"])
def test_parse_date_impossible_iso_date_with_trailing_text(value):
    # Used to fall through to the leading year 2020 (review of #137).
    assert parse.parse_date(value) is None
    assert parse.is_impossible_date(value)


def test_parse_date_iso_like_range_is_not_an_iso_date():
    assert parse.parse_date("2020-05-12-13") == DateParts(2020, None, None)


def test_parse_date_unrecognized_free_text_returns_none():
    # Deliberately not a supported format (decade text, not a year).
    assert parse.parse_date("etwa in den 1990er Jahren") is None


def test_parse_date_empty_returns_none():
    assert parse.parse_date("") is None


@pytest.mark.parametrize(
    "value",
    [
        "2020-13-45",
        "1995-02-31",
        "2023-02-29",
        "2020-00-15",
        "2020-05-00",
        "31. Februar 1995",
        "29. Februar 2023",
        "31. April 2001",
        "0. Mai 2001",
        "{{DATUM|31|2|1995}}",
        "{{DATUM|1|13|1995}}",
        "{{DATUM|0|5|1995}}",
        "[[31. Februar]] [[1995]]",
    ],
)
def test_parse_date_impossible_calendar_date_returns_none(value):
    # Regression test for issue #26: an impossible month/day used to
    # come back as a bogus DateParts (e.g. DateParts(1995, 2, 31)) that
    # only failed later inside date_range. It must be "unparseable" at
    # parse time, exactly like an unrecognized format.
    assert parse.parse_date(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("29. Februar 2024", DateParts(2024, 2, 29)),
        ("2024-02-29", DateParts(2024, 2, 29)),
        ("{{DATUM|29|2|2000}}", DateParts(2000, 2, 29)),
        ("31. Dezember 1999", DateParts(1999, 12, 31)),
        ("1. Januar 1900", DateParts(1900, 1, 1)),
    ],
)
def test_parse_date_valid_calendar_edge_dates(value, expected):
    assert parse.parse_date(value) == expected


def test_parse_date_29_february_outside_leap_century_returns_none():
    # 1900 is divisible by 100 but not 400, so not a leap year.
    assert parse.parse_date("29. Februar 1900") is None


@pytest.mark.parametrize(
    "value",
    [
        "31. Februar 1995 (Halle)",
        "2020-13-45",
        "{{DATUM|31|2|1995}} bis 2010",
        "31.02.2017 (Halle)",
        "29.02.2023 {{GER}}",
        "29.02.1900",
    ],
)
def test_parse_leading_date_impossible_calendar_date_returns_none(value):
    assert parse.parse_leading_date(value) is None


def test_single_year_date_range_impossible_calendar_date_is_none():
    assert parse.single_year_date_range("31. Februar 1995") is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2013", DateParts(2013, None, None)),
        ("2002 {{SVN}}", DateParts(2002, None, None)),
        ("1955–1972", DateParts(1955, None, None)),
        ("1999 (ab 1. Januar 2013 für Deutschland)", DateParts(1999, None, None)),
        ("12. März 2005 (Halle)", DateParts(2005, 3, 12)),
        ("[[12. März]] [[2005]]", DateParts(2005, 3, 12)),
        ("2005-03-12", DateParts(2005, 3, 12)),
        ("{{DATUM|12|3|2005}} bis 2010", DateParts(2005, 3, 12)),
        ("Mai 2010", DateParts(2010, 5, None)),
        ("[[Mai]] [[2010]] {{SVN}}", DateParts(2010, 5, None)),
    ],
)
def test_parse_leading_date_reads_only_the_start(value, expected):
    assert parse.parse_leading_date(value) == expected


@pytest.mark.parametrize(
    "value", ["", "?", "seit 2010", "ab 1. Januar 2013", "ab Mai 2010", "Foo 2010"]
)
def test_parse_leading_date_without_leading_date_returns_none(value):
    assert parse.parse_leading_date(value) is None


# ---------------------------------------------------------------------
# date_range
# ---------------------------------------------------------------------


def test_date_range_full_precision_date():
    assert parse.date_range(DateParts(1986, 8, 21)) == (
        date(1986, 8, 21),
        date(1986, 8, 21),
    )


def test_date_range_year_only_spans_whole_year():
    assert parse.date_range(DateParts(2004, None, None)) == (
        date(2004, 1, 1),
        date(2004, 12, 31),
    )


def test_date_range_year_month_spans_whole_month():
    assert parse.date_range(DateParts(1986, 2, None)) == (
        date(1986, 2, 1),
        date(1986, 2, 28),
    )


def test_date_range_year_month_leap_year_february():
    assert parse.date_range(DateParts(1988, 2, None)) == (
        date(1988, 2, 1),
        date(1988, 2, 29),
    )


def test_date_range_none_input():
    assert parse.date_range(None) is None


def test_date_range_implausible_year_is_not_filtered_out():
    # Regression test for issue #23: date_range used to silently
    # return None for years outside [1850, 2100], which disabled
    # future-date/comparison rules for exactly the typo'd values
    # (e.g. "2233" for "2023") those rules exist to catch.
    assert parse.date_range(DateParts(2233, None, None)) == (
        date(2233, 1, 1),
        date(2233, 12, 31),
    )
    assert parse.date_range(DateParts(1500, None, None)) == (
        date(1500, 1, 1),
        date(1500, 12, 31),
    )


def test_date_range_year_zero_returns_none():
    # Year 0 isn't a real datetime.date (Python's date type starts at
    # year 1) -- still guarded, just via the date() construction
    # itself rather than a hand-picked plausibility window.
    assert parse.date_range(DateParts(0, None, None)) is None


def test_date_range_hand_built_impossible_date_returns_none():
    # parse_date never produces these any more (issue #26), but
    # date_range still guards DateParts built by hand.
    assert parse.date_range(DateParts(1995, 2, 31)) is None
    assert parse.date_range(DateParts(1995, 13, None)) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2004", (date(2004, 1, 1), date(2004, 12, 31))),
        ("12. August 2017", (date(2017, 8, 12), date(2017, 8, 12))),
        ("2017-08-12", (date(2017, 8, 12), date(2017, 8, 12))),
        ("{{DATUM|12|8|2017}}", (date(2017, 8, 12), date(2017, 8, 12))),
        ("[[2004]]", (date(2004, 1, 1), date(2004, 12, 31))),
    ],
)
def test_single_year_date_range_one_year(value, expected):
    assert parse.single_year_date_range(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "2004/05",
        "2004/5",
        "2004–5",
        "1999/0",
        "2004/2005",
        "2004-05",
        "2004 (Halle), 2006 (Freiluft)",
        "2004 (Comeback 2008, endgültig 2012)",
        "1955-1972",
        "",
        "unbekannt",
    ],
)
def test_single_year_date_range_ambiguous_or_unparseable_is_none(value):
    assert parse.single_year_date_range(value) is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # Single year or date: read as before.
        ("2004", 2004),
        ("12. August 2017", 2017),
        ("2017-08-12", 2017),
        ("{{DATUM|12|8|2017}}", 2017),
        ("[[2004]]", 2004),
        ("2004 (Halle)", 2004),
        ("Mai 2015", 2015),
        ("Jänner 2004 <small>(international)</small>", 2004),
        ("Mai 2004 (Halle), 2006 (Freiluft)", 2006),
        # Season: its second year, also across a century.
        ("2004/05", 2005),
        ("2004/5", 2005),
        ("2004/2005", 2005),
        ("2004 / 05", 2005),
        ("1999/00", 2000),
        ("1999/2000", 2000),
        ("1999/0", 2000),
        # Separate indoor/outdoor ends: the later one, in either order.
        ("2004 (Halle), 2006 (Freiluft)", 2006),
        ("2006 (Freiluft), 2004 (Halle)", 2006),
        ("2004 (Halle)<br />2006 (Freiluft)", 2006),
        ("12. März 2004 (Halle); 2006 (Freiluft)", 2006),
        # Comeback with a final end.
        ("2004 (Comeback 2008, endgültig 2012)", 2012),
        ("2004 (Comeback: 2008, endgültig: 2012)", 2012),
        # Years in refs and comments don't count.
        ("2004<ref>Abgerufen am 2. März 2015.</ref>", 2004),
        ("2004/05<ref>Bericht vom 1. Mai 2010</ref>", 2005),
        ("2004 <!-- 2010? -->", 2004),
        ("2004 <small><ref>Bericht vom 1. Mai 2010</ref></small>", 2004),
        (
            "2004 (Halle), 2006 (Freiluft)<ref>Interview, 12. Mai 2016</ref>",
            2006,
        ),
        # Issue #141: footnote templates and markup, like parse_date.
        ("2004{{FN|Interview, 12. Mai 2016}}", 2004),
        ("<small>2004</small>", 2004),
        ("2004 <small>(Halle)</small>, 2006 <small>(Freiluft)</small>", 2006),
        ("2004 (Halle)<br>2006 (Freiluft)", 2006),
        ("2004/05&nbsp;<ref>x</ref>", 2005),
    ],
)
def test_latest_career_end_year(value, expected):
    assert parse.latest_career_end_year(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12. August 2017", (date(2017, 8, 12), date(2017, 8, 12))),  # real: Usain Bolt
        ("2004", (date(2004, 1, 1), date(2004, 12, 31))),
        # A season spans both its years, also across a century.
        ("2004/05", (date(2004, 1, 1), date(2005, 12, 31))),
        ("1999/00", (date(1999, 1, 1), date(2000, 12, 31))),
        # The later of two ends keeps its own precision.
        ("2004 (Halle), Mai 2006 (Freiluft)", (date(2006, 5, 1), date(2006, 5, 31))),
        ("Mai 2006 (Freiluft), 2004 (Halle)", (date(2006, 5, 1), date(2006, 5, 31))),
        (
            "13.01.2017 (Halle), 20.06.2018 (Freiluft)",
            (date(2018, 6, 20), date(2018, 6, 20)),
        ),
        (
            "2004 (Comeback 2008, endgültig 2012)",
            (date(2012, 1, 1), date(2012, 12, 31)),
        ),
        # Robustness: the season's second year is beyond datetime.date.
        ("9999/00", None),
    ],
)
def test_latest_career_end_range(value, expected):
    assert parse.latest_career_end_range(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "unbekannt",
        "?",
        "Jan. 2015",
        # Not a season: the second year isn't the following one.
        "2004/2008",
        "2004/07",
        # A dash may be a range or a year-month, not a season.
        "2004-05",
        "2004–05",
        "1955-1972",
        # Real values from the corpus whose meaning is unclear.
        "2008 bzw. 2014",
        "1993 bzw. 1999",
        # Comeback without a final end, or out of order.
        "2004 (Comeback 2008)",
        "2004 (Comeback 2012, endgültig 2008)",
        # A part without a label, or with a year in its label.
        "2004, 2006",
        "2004 (Halle), 2006",
        "2004 (Halle), 2006 (ab 2007 Trainer)",
        "unbekannt (Halle), 2006 (Freiluft)",
        # Nothing left once refs and comments are dropped.
        "<ref>Abgerufen am 2. März 2015.</ref>",
    ],
)
def test_latest_career_end_year_ambiguous_or_unparseable_is_none(value):
    assert parse.latest_career_end_year(value) is None


# ---------------------------------------------------------------------
# image_file_titles
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Rick Mitchell.jpg", ["Datei:Rick Mitchell.jpg"]),
        ("Datei:Rick Mitchell.jpg", ["Datei:Rick Mitchell.jpg"]),
        ("File:Rick Mitchell.jpg", ["Datei:Rick Mitchell.jpg"]),
        ("bild: Rick Mitchell.jpg", ["Datei:Rick Mitchell.jpg"]),
        ("IMAGE:Rick Mitchell.jpg", ["Datei:Rick Mitchell.jpg"]),
        ("Rick Mitchell.jpg<!-- 1984 -->", ["Datei:Rick Mitchell.jpg"]),
        ("Track &amp; Field.JPEG", ["Datei:Track & Field.JPEG"]),
        ("[[Datei:Foo.jpg]]", ["Datei:Foo.jpg"]),
        ("[[image:Foo.jpg|240px|Foo (''links'')]]", ["Datei:Foo.jpg"]),
        # real: Otto Peltzer
        (
            "[[Datei:Bundesarchiv Bild 102-05769, Otto Peltzer.jpg|zentriert|250px]]\n"
            "[[Datei:Signatur Dr. Otto Peltzer.png|250px|zentriert|"
            "klasse=skin-invert-image|ohne Rahmen]]",
            [
                "Datei:Bundesarchiv Bild 102-05769, Otto Peltzer.jpg",
                "Datei:Signatur Dr. Otto Peltzer.png",
            ],
        ),
        # real: Pietro Mennea
        (
            "[[Datei:Pietro Mennea 1972.jpg|240px|Pietro Mennea (1972)]]<br />"
            "<small>Pietro Mennea im Jahr 1972</small>",
            ["Datei:Pietro Mennea 1972.jpg"],
        ),
        ("[[Datei:Foo.jpg|240px]] [[File:Foo.jpg|100px]]", ["Datei:Foo.jpg"]),
    ],
)
def test_image_file_titles(value, expected):
    assert parse.image_file_titles(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "",
        "kein Bild",
        "Datei:",
        "{{Bilderwunsch}}",
        "{{PAGENAME}}.jpg",
        "[[Datei:{{PAGENAME}}.jpg|240px]]",
        "<!-- [[Datei:Foo.jpg|240px]] -->",
        "[[Usain Bolt]]",
        "[[:Datei:Foo.jpg]]",  # links to the file page, shows no image
        "https://example.com/foto.jpg",
        "''Foo.jpg''",
        "<gallery>Foo.jpg</gallery>",
        "Foo&#124;Bar.jpg",  # a decoded "|" would split the API's title list
    ],
)
def test_image_file_titles_ignores_other_content(value):
    assert parse.image_file_titles(value) == []


# ---------------------------------------------------------------------
# text_before_footnote
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("a<ref>DLV, Stand 2019</ref>", "a"),
        ("KEN <ref>DLV</ref>", "KEN"),
        ('KEN<ref name="dlv" />', "KEN"),
        ("z{{FN|1}}", "z"),
        ("Weitsprung<ref>[[DLV]]</ref>{{FN|1}}", "Weitsprung"),
        # No footnote.
        ("KEN", None),
        ("KEN (bis 2015)", None),
        # Nothing but a footnote.
        ("<ref>DLV</ref>", None),
        # The footnote isn't the only thing around the text.
        ("[[Kenia|KEN]]<ref>DLV</ref>", None),
        ("KEN<ref>DLV</ref> (bis 2015)", None),
    ],
)
def test_text_before_footnote(value, expected):
    assert parse.text_before_footnote(value) == expected
