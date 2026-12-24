"""Tests for fetch.py: the local disk cache (load_cache/save_cache) --
corruption recovery on load and atomic, non-interleaving writes on save
(see https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/7)
-- fetch_pages_content_and_categories's per-batch progress output
(see https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/9)
-- and cache age detection plus fetch_all_with_cache's overwrite_cache
option (see https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/20)
-- and request pacing plus maxlag handling (see
https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/17)."""

import datetime
import email.utils
import glob
import json
import os
import re
import time
import types

import pytest
import requests

import fetch
import version


@pytest.fixture
def cache_file(tmp_path, monkeypatch):
    """Points fetch.CACHE_FILE at a throwaway path for the duration of
    the test, so tests don't touch the real cache.json."""
    path = os.path.join(tmp_path, "cache.json")
    monkeypatch.setattr(fetch, "CACHE_FILE", path)
    return path


def test_session_user_agent_carries_contact_url():
    # Without contact info Wikimedia rate-limits the tool to 10
    # requests/minute (issue #126), so the URL must reach every request.
    # Checks the whole "<client>/<version> (<contact>; ...) <library>/<version>"
    # shape Wikimedia's User-Agent policy asks for, not just that the URL
    # appears somewhere.
    user_agent = fetch.get_session().headers["User-Agent"]
    pattern = (
        rf"WikipediaInfoboxConsistencyChecker/{re.escape(version.__version__)} "
        rf"\({re.escape(fetch.PROJECT_URL)}; [^)]*\) python-requests/\S+"
    )
    assert re.fullmatch(pattern, user_agent), user_agent


def test_load_cache_returns_empty_dict_when_file_absent(cache_file):
    assert fetch.load_cache() == {}


def test_save_then_load_round_trips(cache_file):
    data = {"Usain Bolt": {"wikitext": "...", "categories": ["Leichtathlet"]}}
    fetch.save_cache(data)
    assert fetch.load_cache() == data


def test_load_cache_recovers_from_corrupted_json(cache_file, capsys):
    """A cache.json left interleaved by two concurrent writers (or
    otherwise truncated/malformed) must not crash every future run --
    it should be treated as an empty cache, with a warning on stderr."""
    with open(cache_file, "w", encoding="utf-8") as f:
        f.write('{"Usain Bolt": {"wikitext": "a"}}\n{"Jesse Owens":')

    assert fetch.load_cache() == {}
    assert "corrupted" in capsys.readouterr().err.lower()


def test_save_cache_does_not_leave_temp_files_behind(cache_file):
    fetch.save_cache({"a": 1})
    leftovers = glob.glob(cache_file + ".*.tmp")
    assert leftovers == []


def _fake_api_query_echoing_titles(session, params, stop_when=None):
    """Stand-in for fetch._api_query: returns one 'pages' entry per
    requested title, with placeholder content/categories, so batching
    can be exercised without a real MediaWiki API call."""
    titles = params["titles"].split("|")
    return {
        "pages": {
            title: {
                "revisions": [
                    {"slots": {"main": {"content": f"wikitext for {title}"}}}
                ],
                "categories": [],
            }
            for title in titles
        }
    }


def test_fetch_pages_prints_progress_once_per_batch(monkeypatch, capsys):
    """See https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/9:
    one "{done}/{total} articles fetched" line after each batch, not
    per article and not only at the end."""
    monkeypatch.setattr(fetch, "BATCH_SIZE", 2)
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_echoing_titles)

    titles = ["A", "B", "C", "D", "E"]
    result = fetch.fetch_pages_content_and_categories(object(), titles)

    assert set(result) == set(titles)
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "2/5 articles fetched",
        "4/5 articles fetched",
        "5/5 articles fetched",
    ]


def test_fetch_pages_progress_reflects_batch_size_not_successful_fetches(
    monkeypatch, capsys
):
    """'done' counts titles processed in the batch, not just the ones
    that came back with content -- a batch containing a missing/deleted
    page must not shrink the progress count or total."""
    monkeypatch.setattr(fetch, "BATCH_SIZE", 3)
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: None)

    def fake_api_query(session, params, stop_when=None):
        titles = params["titles"].split("|")
        pages: dict[str, object] = {}
        for title in titles:
            if title == "Missing":
                pages[title] = {"missing": True}
            else:
                pages[title] = {
                    "revisions": [
                        {"slots": {"main": {"content": f"wikitext for {title}"}}}
                    ],
                    "categories": [],
                }
        return {"pages": pages}

    monkeypatch.setattr(fetch, "_api_query", fake_api_query)

    titles = ["A", "Missing", "B"]
    result = fetch.fetch_pages_content_and_categories(object(), titles)

    assert set(result) == {"A", "B"}
    out = capsys.readouterr().out.splitlines()
    assert out == ["3/3 articles fetched"]


def _fake_api_query_normalizing_titles(session, params, stop_when=None):
    """Stand-in for fetch._api_query that mimics MediaWiki's title
    normalization: pages come back under the normalized title, and
    every changed title is listed in 'normalized' (from -> to). Only
    "Usain Bolt" exists."""
    normalized = []
    for title in params["titles"].split("|"):
        canonical = title.replace("_", " ").strip()
        canonical = canonical[:1].upper() + canonical[1:]
        if canonical != title:
            normalized.append({"fromencoded": False, "from": title, "to": canonical})
    pages = {
        "Usain Bolt": {
            "title": "Usain Bolt",
            "revisions": [{"slots": {"main": {"content": "bolt wikitext"}}}],
            "categories": [{"ns": 14, "title": "Kategorie:Sprinter"}],
        }
    }
    return {"normalized": normalized, "pages": pages}


@pytest.mark.parametrize("requested", ["usain Bolt", " Usain_Bolt ", "Usain Bolt"])
def test_fetch_pages_keys_result_by_requested_title(monkeypatch, requested):
    # Regression test for issue #110: the API answers under the
    # normalized title, but callers look the result up by what they
    # asked for.
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_normalizing_titles)

    result = fetch.fetch_pages_content_and_categories(object(), [requested])

    assert list(result) == [requested]
    assert result[requested]["wikitext"] == "bolt wikitext"
    assert result[requested]["categories"] == ["Kategorie:Sprinter"]


@pytest.mark.parametrize("requested", ["usain Bolt", " Usain_Bolt "])
def test_fetch_pages_reports_real_title_of_normalized_request(monkeypatch, requested):
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_normalizing_titles)

    result = fetch.fetch_pages_content_and_categories(object(), [requested])

    assert result[requested]["title"] == "Usain Bolt"


def test_fetch_pages_adds_no_title_key_for_canonical_request(monkeypatch):
    # Keeps --scan's cache.json entries exactly as before: their titles
    # come from the API and are already canonical.
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_normalizing_titles)

    result = fetch.fetch_pages_content_and_categories(object(), ["Usain Bolt"])

    assert "title" not in result["Usain Bolt"]


def test_fetch_pages_nfc_normalizes_decomposed_umlauts(monkeypatch):
    # MediaWiki NFC-normalizes titles without listing that under
    # 'normalized', so a decomposed "u" + U+0308 must be composed before
    # the request -- and the result still keyed by the original input.
    decomposed = "Jürgen Schult"
    sent = []

    def fake_api_query(session, params, stop_when=None):
        sent.append(params["titles"])
        page = {
            "title": "Jürgen Schult",
            "revisions": [{"slots": {"main": {"content": "schult wikitext"}}}],
            "categories": [],
        }
        return {"pages": {"Jürgen Schult": page}}

    monkeypatch.setattr(fetch, "_api_query", fake_api_query)

    result = fetch.fetch_pages_content_and_categories(object(), [decomposed])

    assert sent == ["Jürgen Schult"]
    assert result[decomposed]["wikitext"] == "schult wikitext"
    assert result[decomposed]["title"] == "Jürgen Schult"


def test_fetch_pages_resolves_several_spellings_of_the_same_page(monkeypatch):
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_normalizing_titles)

    result = fetch.fetch_pages_content_and_categories(
        object(), ["Usain Bolt", "usain Bolt", "Jesse Owens"]
    )

    assert set(result) == {"Usain Bolt", "usain Bolt"}
    assert result["Usain Bolt"] is not result["usain Bolt"]


def test_fetch_pages_prints_nothing_for_empty_title_list(monkeypatch, capsys):
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_echoing_titles)

    result = fetch.fetch_pages_content_and_categories(object(), [])

    assert result == {}
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------
# templates_exist (issue #117)
# ---------------------------------------------------------------------


_EXISTING_PAGES = {"Vorlage:GER", "Weitsprung"}


def _fake_api_query_existence(session, params, stop_when=None):
    """Stand-in for fetch._api_query answering an existence query like
    MediaWiki: the first letter after an optional namespace prefix is
    uppercased, changed titles are listed in 'normalized', and pages are
    keyed by their normalized title. Only _EXISTING_PAGES exist."""
    normalized = []
    pages: dict[str, dict[str, object]] = {}
    for title in params["titles"].split("|"):
        namespace, sep, name = title.rpartition(":")
        canonical = f"{namespace}{sep}{name[:1].upper()}{name[1:]}"
        if canonical != title:
            normalized.append({"from": title, "to": canonical})
        pages[canonical] = {"title": canonical}
        if canonical not in _EXISTING_PAGES:
            pages[canonical]["missing"] = True
    return {"normalized": normalized, "pages": pages}


def test_templates_exist_keys_result_by_requested_title(monkeypatch):
    # Regression test for issue #117: 'Vorlage:ger' comes back as
    # 'Vorlage:Ger', which used to leave the requested title unanswered.
    monkeypatch.setattr(fetch, "_api_query", _fake_api_query_existence)

    result = fetch.templates_exist(
        object(), ["Vorlage:ger", "Vorlage:GER", "weitsprung", "Blitzlauf"]
    )

    assert result == {
        "Vorlage:ger": False,
        "Vorlage:GER": True,
        "weitsprung": True,
        "Blitzlauf": False,
    }


def test_templates_exist_leaves_out_invalid_titles(monkeypatch):
    # An invalid title has no 'missing' key, so it used to be reported as
    # existing. It's unchecked instead, like any title without an answer.
    def fake_api_query(session, params, stop_when=None):
        return {
            "pages": {
                "Vorlage:#if:x": {
                    "title": "Vorlage:#if:x",
                    "invalidreason": "The requested page title contains "
                    "invalid characters",
                    "invalid": True,
                },
                "Vorlage:GER": {"title": "Vorlage:GER"},
            }
        }

    monkeypatch.setattr(fetch, "_api_query", fake_api_query)

    result = fetch.templates_exist(object(), ["Vorlage:#if:x", "Vorlage:GER"])

    assert result == {"Vorlage:GER": True}


def test_templates_exist_nfc_normalizes_titles(monkeypatch):
    sent = []

    def fake_api_query(session, params, stop_when=None):
        sent.append(params["titles"])
        return _fake_api_query_existence(session, params)

    monkeypatch.setattr(fetch, "_api_query", fake_api_query)
    decomposed = "Hürdenlauf"

    result = fetch.templates_exist(object(), [decomposed])

    assert sent == ["Hürdenlauf"]
    assert result == {decomposed: False}


# ---------------------------------------------------------------------
# fetch_page_source
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("page", "expected"),
    [
        (
            {"revisions": [{"slots": {"main": {"content": "{{medaillen}}"}}}]},
            "{{medaillen}}",
        ),
        ({"missing": True}, None),
    ],
)
def test_fetch_page_source(monkeypatch, capsys, page, expected):
    requested = []

    def fake_get_with_retry(session, params):
        requested.append((params["titles"], params["prop"], params["rvprop"]))
        title = params["titles"]
        return {"query": {"pages": [{"title": title, **page}]}}

    monkeypatch.setattr(fetch, "_get_with_retry", fake_get_with_retry)

    result = fetch.fetch_page_source(requests.Session(), fetch.MEDAL_TEMPLATE_NAME)

    assert result == expected
    assert requested == [("Vorlage:Medaillen Sommersport", "revisions", "content")]
    assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------
# files_exist / files_exist_with_cache
# ---------------------------------------------------------------------


# Shapes of real API answers (December 2026).
_COMMONS_FILE = {
    "missing": True,
    "known": True,
    "imagerepository": "shared",
    "imageinfo": [{"timestamp": "2010-03-14T17:20:20Z"}],
}
_MISSING_FILE = {"missing": True, "imagerepository": ""}


def test_files_exist_decides_by_imageinfo(monkeypatch):
    requests_sent = []

    def fake_api_query(session, params, stop_when=None):
        requests_sent.append(params)
        pages: dict[str, dict[str, object]] = {
            "Datei:Example.jpg": _COMMONS_FILE,
            "Datei:Lokal.jpg": {
                "imagerepository": "local",
                "imageinfo": [{"timestamp": "2010-03-14T17:20:20Z"}],
            },
            # A description page whose file is gone.
            "Datei:Nur Seite.jpg": {"imagerepository": ""},
            "Datei:Fehlt.jpg": _MISSING_FILE,
            "Datei:Foo%20bar.jpg": {"invalid": True, "invalidreason": "..."},
        }
        return {
            "normalized": [{"from": "Datei:fehlt.jpg", "to": "Datei:Fehlt.jpg"}],
            "pages": pages,
        }

    monkeypatch.setattr(fetch, "_api_query", fake_api_query)

    result = fetch.files_exist(
        object(),
        [
            "Datei:Example.jpg",
            "Datei:Lokal.jpg",
            "Datei:Nur Seite.jpg",
            "Datei:fehlt.jpg",
            "Datei:Foo%20bar.jpg",
        ],
    )

    assert result == {
        "Datei:Example.jpg": True,
        "Datei:Lokal.jpg": True,
        "Datei:Nur Seite.jpg": False,
        "Datei:fehlt.jpg": False,
    }
    [params] = requests_sent
    assert params["prop"] == "imageinfo"


_NOW = 1_800_000_000.0
_DAY = 86400


@pytest.fixture
def file_lookups(monkeypatch) -> list[list[str]]:
    """Freezes the clock at _NOW and answers files_exist without the
    network: every file exists unless its name contains "fehlt". Returns
    the list of lookups made, each as its sorted titles."""
    lookups: list[list[str]] = []

    def fake_files_exist(session, titles):
        lookups.append(sorted(titles))
        return {title: "fehlt" not in title for title in titles}

    monkeypatch.setattr(fetch, "files_exist", fake_files_exist)
    monkeypatch.setattr(fetch.time, "time", lambda: _NOW)
    return lookups


def test_image_cache_stores_only_existing_files(file_lookups, image_cache_file):
    titles = ["Datei:da.jpg", "Datei:fehlt.jpg"]
    expected = {"Datei:da.jpg": True, "Datei:fehlt.jpg": False}

    assert fetch.files_exist_with_cache(object(), titles) == expected
    assert json.loads(image_cache_file.read_text("utf-8")) == {"Datei:da.jpg": _NOW}
    # The missing file is looked up again, the existing one isn't.
    assert fetch.files_exist_with_cache(object(), titles) == expected
    assert file_lookups == [titles, ["Datei:fehlt.jpg"]]


def test_image_cache_entries_expire_one_by_one_after_30_days(
    file_lookups, image_cache_file
):
    fresh = _NOW - 30 * _DAY + 1
    cache = {
        "Datei:frisch.jpg": fresh,
        "Datei:alt.jpg": _NOW - 30 * _DAY,
        "Datei:alt und unbenutzt.jpg": _NOW - 31 * _DAY,
    }
    image_cache_file.write_text(json.dumps(cache), "utf-8")

    result = fetch.files_exist_with_cache(
        object(), ["Datei:frisch.jpg", "Datei:alt.jpg"]
    )

    assert result == {"Datei:frisch.jpg": True, "Datei:alt.jpg": True}
    assert file_lookups == [["Datei:alt.jpg"]]
    # A reused entry keeps its age; expired ones are renewed or dropped.
    assert json.loads(image_cache_file.read_text("utf-8")) == {
        "Datei:frisch.jpg": fresh,
        "Datei:alt.jpg": _NOW,
    }


def test_image_cache_overwrite_clears_it(file_lookups, image_cache_file):
    cache = {"Datei:da.jpg": _NOW - 1, "Datei:andere.jpg": _NOW - 1}
    image_cache_file.write_text(json.dumps(cache), "utf-8")

    fetch.files_exist_with_cache(object(), ["Datei:da.jpg"], overwrite_cache=True)

    assert file_lookups == [["Datei:da.jpg"]]
    assert json.loads(image_cache_file.read_text("utf-8")) == {"Datei:da.jpg": _NOW}


def test_image_cache_is_neither_read_nor_written_with_no_cache(
    file_lookups, image_cache_file
):
    content = json.dumps({"Datei:da.jpg": _NOW - 1})
    image_cache_file.write_text(content, "utf-8")

    fetch.files_exist_with_cache(
        object(), ["Datei:da.jpg", "Datei:neu.jpg"], use_cache=False
    )

    assert file_lookups == [["Datei:da.jpg", "Datei:neu.jpg"]]
    assert image_cache_file.read_text("utf-8") == content


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b'{"Datei:da.jpg": 1', id="truncated"),
        pytest.param(b'["Datei:da.jpg"]', id="not an object"),
        pytest.param(b'{"Datei:da\xff.jpg": 1}', id="invalid UTF-8"),
    ],
)
def test_corrupted_image_cache_is_replaced(
    file_lookups, image_cache_file, capsys, content
):
    image_cache_file.write_bytes(content)

    assert fetch.files_exist_with_cache(object(), ["Datei:da.jpg"]) == {
        "Datei:da.jpg": True
    }

    assert "image_cache.json is corrupted" in capsys.readouterr().err
    assert json.loads(image_cache_file.read_text("utf-8")) == {"Datei:da.jpg": _NOW}


# ---------------------------------------------------------------------
# cache_age_days (issue #20)
# ---------------------------------------------------------------------


def test_cache_age_days_returns_none_when_file_absent(cache_file):
    assert fetch.cache_age_days() is None


def test_cache_age_days_returns_none_for_cache_without_fetched_at(cache_file):
    # A cache.json written by a version of this tool that predates the
    # "fetched_at" field -- must not crash, and there's no reliable age
    # to report for it.
    fetch.save_cache({"Old Entry": {"wikitext": "...", "categories": []}})
    assert fetch.cache_age_days() is None


def test_cache_age_days_reflects_entry_fetch_timestamp(cache_file):
    thirty_five_days_ago = time.time() - 35 * 86400
    fetch.save_cache(
        {
            "Athlete": {
                "wikitext": "...",
                "categories": [],
                "fetched_at": thirty_five_days_ago,
            }
        }
    )

    age = fetch.cache_age_days()

    assert age is not None
    assert 34.9 < age < 35.1


def test_cache_age_days_uses_oldest_entry_not_newest(cache_file):
    fetch.save_cache(
        {
            "Old Athlete": {
                "wikitext": "...",
                "categories": [],
                "fetched_at": time.time() - 35 * 86400,
            },
            "New Athlete": {
                "wikitext": "...",
                "categories": [],
                "fetched_at": time.time(),
            },
        }
    )

    age = fetch.cache_age_days()

    assert age is not None
    assert 34.9 < age < 35.1


def test_cache_age_days_ignores_file_modification_time(cache_file):
    """A cache.json touched by something unrelated to this tool (an
    editor, a git checkout, a sync client) must not look freshly
    refreshed just because its mtime changed -- age must come from the
    entries' own "fetched_at" timestamps, not the file's mtime."""
    thirty_five_days_ago = time.time() - 35 * 86400
    fetch.save_cache(
        {
            "Athlete": {
                "wikitext": "...",
                "categories": [],
                "fetched_at": thirty_five_days_ago,
            }
        }
    )
    os.utime(cache_file, None)  # bump mtime to "now" without touching content

    age = fetch.cache_age_days()

    assert age is not None
    assert 34.9 < age < 35.1


# ---------------------------------------------------------------------
# cache_has_untracked_entries (issue #20: migrating a pre-existing
# cache.json from before per-entry fetch timestamps existed)
# ---------------------------------------------------------------------


def test_cache_has_untracked_entries_false_when_cache_absent(cache_file):
    assert fetch.cache_has_untracked_entries() is False


def test_cache_has_untracked_entries_false_when_all_entries_tracked(cache_file):
    fetch.save_cache(
        {"Athlete": {"wikitext": "...", "categories": [], "fetched_at": time.time()}}
    )
    assert fetch.cache_has_untracked_entries() is False


def test_cache_has_untracked_entries_true_for_pre_migration_cache(cache_file):
    # e.g. a cache.json written by a version of this tool before
    # "fetched_at" was introduced.
    fetch.save_cache({"Athlete": {"wikitext": "...", "categories": []}})
    assert fetch.cache_has_untracked_entries() is True


def test_cache_has_untracked_entries_true_for_partially_migrated_cache(cache_file):
    # A mix of a legacy, untimestamped entry and a freshly (re)fetched
    # one -- e.g. right after upgrading, before a full --overwrite-cache
    # run has touched every title.
    fetch.save_cache(
        {
            "Legacy Athlete": {"wikitext": "...", "categories": []},
            "Fresh Athlete": {
                "wikitext": "...",
                "categories": [],
                "fetched_at": time.time(),
            },
        }
    )
    assert fetch.cache_has_untracked_entries() is True


def test_fetch_all_with_cache_migrates_legacy_entry_when_refetched(
    monkeypatch, cache_file
):
    # An untimestamped legacy entry only becomes tracked once it's
    # actually (re)fetched -- reusing it as-is from the cache (the
    # normal, non-overwrite path) must not touch it, but overwrite_cache
    # explicitly re-fetching it does.
    fetch.save_cache({"Legacy Athlete": {"wikitext": "old", "categories": []}})
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages([])
    )

    fetch.fetch_all_with_cache(
        object(), ["Legacy Athlete"], use_cache=True, overwrite_cache=True
    )

    assert "fetched_at" in fetch.load_cache()["Legacy Athlete"]
    assert fetch.cache_has_untracked_entries() is False


# ---------------------------------------------------------------------
# fetch_all_with_cache (issue #20: overwrite_cache)
# ---------------------------------------------------------------------


def _fake_fetch_pages(calls: list[list[str]]):
    """Stand-in for fetch_pages_content_and_categories: records the
    titles it was asked to fetch and returns placeholder content for
    each, so tests can assert exactly what fetch_all_with_cache decided
    was "missing" without any real network access."""

    def _fake(session, titles):
        calls.append(list(titles))
        return {
            t: {"wikitext": f"fresh wikitext for {t}", "categories": []} for t in titles
        }

    return _fake


def test_fetch_all_with_cache_only_fetches_missing_titles(monkeypatch, cache_file):
    fetch.save_cache({"Cached Athlete": {"wikitext": "old", "categories": []}})
    calls: list[list[str]] = []
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages(calls)
    )

    result = fetch.fetch_all_with_cache(
        object(), ["Cached Athlete", "New Athlete"], use_cache=True
    )

    assert calls == [["New Athlete"]]
    assert result["Cached Athlete"]["wikitext"] == "old"
    assert result["New Athlete"]["wikitext"] == "fresh wikitext for New Athlete"


def test_fetch_all_with_cache_stamps_fetched_at_on_new_entries(monkeypatch, cache_file):
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages([])
    )
    before = time.time()

    result = fetch.fetch_all_with_cache(object(), ["New Athlete"], use_cache=True)

    assert before <= result["New Athlete"]["fetched_at"] <= time.time()


def test_fetch_all_with_cache_leaves_existing_entries_fetched_at_untouched(
    monkeypatch, cache_file
):
    # A cache with an old entry and a scan that only asks for a
    # *different*, new title: adding the new title must not bump the
    # old entry's timestamp, even though save_cache() rewrites the whole
    # file -- otherwise cache_age_days() would look fresh right after a
    # scan that only ever touched brand-new articles.
    old_fetched_at = time.time() - 35 * 86400
    fetch.save_cache(
        {
            "Old Athlete": {
                "wikitext": "old",
                "categories": [],
                "fetched_at": old_fetched_at,
            }
        }
    )
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages([])
    )

    fetch.fetch_all_with_cache(object(), ["Old Athlete", "New Athlete"], use_cache=True)

    assert fetch.load_cache()["Old Athlete"]["fetched_at"] == old_fetched_at


def test_fetch_all_with_cache_overwrite_cache_refetches_everything(
    monkeypatch, cache_file
):
    fetch.save_cache({"Cached Athlete": {"wikitext": "old", "categories": []}})
    calls: list[list[str]] = []
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages(calls)
    )

    result = fetch.fetch_all_with_cache(
        object(), ["Cached Athlete"], use_cache=True, overwrite_cache=True
    )

    assert calls == [["Cached Athlete"]]
    assert result["Cached Athlete"]["wikitext"] == "fresh wikitext for Cached Athlete"


def test_fetch_all_with_cache_overwrite_cache_saves_refreshed_entries(
    monkeypatch, cache_file
):
    fetch.save_cache({"Cached Athlete": {"wikitext": "old", "categories": []}})
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages([])
    )

    fetch.fetch_all_with_cache(
        object(), ["Cached Athlete"], use_cache=True, overwrite_cache=True
    )

    assert (
        fetch.load_cache()["Cached Athlete"]["wikitext"]
        == "fresh wikitext for Cached Athlete"
    )


def test_fetch_all_with_cache_overwrite_cache_refreshes_stale_timestamp(
    monkeypatch, cache_file
):
    stale_fetched_at = time.time() - 60 * 86400
    fetch.save_cache(
        {
            "Cached Athlete": {
                "wikitext": "old",
                "categories": [],
                "fetched_at": stale_fetched_at,
            }
        }
    )
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages([])
    )

    fetch.fetch_all_with_cache(
        object(), ["Cached Athlete"], use_cache=True, overwrite_cache=True
    )

    assert fetch.load_cache()["Cached Athlete"]["fetched_at"] > stale_fetched_at


def test_fetch_all_with_cache_overwrite_cache_preserves_untouched_entries(
    monkeypatch, cache_file
):
    """A --limit run with --overwrite-cache must not drop cache entries
    for articles outside the current scan -- only the titles actually
    requested this run should be refreshed."""
    fetch.save_cache(
        {
            "Cached Athlete": {"wikitext": "old", "categories": []},
            "Untouched Athlete": {"wikitext": "keep me", "categories": []},
        }
    )
    monkeypatch.setattr(
        fetch, "fetch_pages_content_and_categories", _fake_fetch_pages([])
    )

    fetch.fetch_all_with_cache(
        object(), ["Cached Athlete"], use_cache=True, overwrite_cache=True
    )

    assert fetch.load_cache()["Untouched Athlete"]["wikitext"] == "keep me"


# ---------------------------------------------------------------------
# Request pacing and maxlag (issue #17)
# ---------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code=200, data=None, headers=None):
        self.status_code = status_code
        self._data = data if data is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    """Returns the queued responses in order and records the params of
    every request, standing in for a requests.Session."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[dict] = []

    def get(self, url, params=None, timeout=None):
        self.requests.append(dict(params))
        return self.responses.pop(0)


MAXLAG_ERROR = {"error": {"code": "maxlag", "info": "Waiting for a database"}}


@pytest.fixture
def throttle_calls(monkeypatch):
    """Replaces the real pacing with recorders, so tests neither sleep
    nor depend on the lock file, and can assert every call made."""
    calls: dict[str, list] = {"wait_for_turn": [], "back_off": []}
    monkeypatch.setattr(
        fetch.throttle, "wait_for_turn", lambda: calls["wait_for_turn"].append(None)
    )
    monkeypatch.setattr(
        fetch.throttle, "back_off", lambda seconds: calls["back_off"].append(seconds)
    )
    return calls


def test_api_query_sends_maxlag(throttle_calls):
    session = FakeSession([FakeResponse(data={"query": {}})])
    fetch._api_query(session, {"action": "query"})
    assert session.requests[0]["maxlag"] == fetch.MAXLAG_SECONDS == 5


def test_maxlag_error_is_retried_with_retry_after(throttle_calls):
    session = FakeSession(
        [
            FakeResponse(data=MAXLAG_ERROR, headers={"Retry-After": "7"}),
            FakeResponse(data={"query": {"embeddedin": [{"title": "A"}]}}),
        ]
    )

    query = fetch._api_query(session, {"action": "query"})

    assert query == {"embeddedin": [{"title": "A"}]}
    assert throttle_calls["back_off"] == [7.0]


def test_maxlag_error_without_retry_after_uses_exponential_delay(throttle_calls):
    session = FakeSession(
        [
            FakeResponse(data=MAXLAG_ERROR),
            FakeResponse(data=MAXLAG_ERROR),
            FakeResponse(data={"query": {}}),
        ]
    )
    fetch._api_query(session, {"action": "query"})
    assert throttle_calls["back_off"] == [2.0, 4.0]


def test_persistent_maxlag_raises_plain_language_error(throttle_calls):
    session = FakeSession([FakeResponse(data=MAXLAG_ERROR)] * fetch.MAX_RETRIES)

    with pytest.raises(RuntimeError, match="overloaded"):
        fetch._api_query(session, {"action": "query"})

    assert len(session.requests) == fetch.MAX_RETRIES


def test_other_api_errors_are_not_retried(throttle_calls):
    session = FakeSession([FakeResponse(data={"error": {"code": "badvalue"}})])

    with pytest.raises(RuntimeError, match="MediaWiki API error"):
        fetch._api_query(session, {"action": "query"})

    assert throttle_calls["back_off"] == []


def test_too_many_requests_backs_off_via_throttle(throttle_calls):
    session = FakeSession(
        [
            FakeResponse(status_code=429, headers={"Retry-After": "3"}),
            FakeResponse(data={"query": {}}),
        ]
    )
    fetch._api_query(session, {"action": "query"})
    assert throttle_calls["back_off"] == [3.0]


FROZEN_NOW = datetime.datetime(2026, 10, 21, 7, 28, 0, tzinfo=datetime.UTC)


@pytest.fixture
def frozen_clock(monkeypatch):
    """Pins the "now" that fetch uses to turn a Retry-After date into a
    number of seconds, so date-based waits are exact and can't drift on
    a slow machine."""

    class _FrozenDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return FROZEN_NOW

    monkeypatch.setattr(
        fetch,
        "datetime",
        types.SimpleNamespace(datetime=_FrozenDatetime, UTC=datetime.UTC),
    )


def _http_date(seconds_from_now: float) -> str:
    moment = FROZEN_NOW + datetime.timedelta(seconds=seconds_from_now)
    return email.utils.format_datetime(moment, usegmt=True)


def _back_off_after_one_429(throttle_calls, retry_after: str) -> list:
    session = FakeSession(
        [
            FakeResponse(status_code=429, headers={"Retry-After": retry_after}),
            FakeResponse(data={"query": {}}),
        ]
    )
    fetch._api_query(session, {"action": "query"})
    return throttle_calls["back_off"]


def test_retry_after_http_date_backs_off_until_that_date(throttle_calls, frozen_clock):
    """See https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/83:
    RFC 9110 also allows Retry-After as an HTTP date, which used to
    crash float() with a ValueError and abort the scan."""
    assert _back_off_after_one_429(throttle_calls, _http_date(120)) == [120.0]


@pytest.mark.parametrize("retry_after", ["past date", "0"])
def test_retry_after_never_waits_less_than_exponential_delay(
    throttle_calls, frozen_clock, retry_after
):
    """A date that is already past (or "0") must not cause an immediate
    retry against a server that just said it is overloaded."""
    if retry_after == "past date":
        retry_after = _http_date(-3600)
    assert _back_off_after_one_429(throttle_calls, retry_after) == [2.0]


@pytest.mark.parametrize("retry_after", ["soon", "-5", "nan", "inf", "infinity", "1_0"])
def test_invalid_retry_after_falls_back_to_exponential_delay_with_warning(
    throttle_calls, capsys, retry_after
):
    """Values float() would accept but that aren't RFC 9110 delay-seconds
    ("-5", "nan", "inf", "1_0") are treated like any unparseable value."""
    assert _back_off_after_one_429(throttle_calls, retry_after) == [2.0]
    assert repr(retry_after) in capsys.readouterr().err


def test_persistent_server_error_raises_http_error(throttle_calls):
    session = FakeSession([FakeResponse(status_code=503)] * fetch.MAX_RETRIES)
    with pytest.raises(requests.HTTPError):
        fetch._api_query(session, {"action": "query"})


def test_every_request_waits_for_its_turn(throttle_calls):
    """Retries and continuation requests are paced too, not just the
    first request of each query."""
    session = FakeSession(
        [
            FakeResponse(status_code=429),
            FakeResponse(data={"query": {}, "continue": {"eicontinue": "x"}}),
            FakeResponse(data={"query": {}}),
        ]
    )
    fetch._api_query(session, {"action": "query"})
    assert len(throttle_calls["wait_for_turn"]) == len(session.requests) == 3


def test_save_cache_is_atomic_and_leaves_valid_json_on_repeated_writes(cache_file):
    """Simulates what two concurrently running scans do: each calls
    save_cache with its own view of the cache. Every intermediate state
    on disk must be fully valid JSON -- never a half-written or
    interleaved mix of two writes -- which os.replace() guarantees."""
    for i in range(20):
        fetch.save_cache({"key": i})
        with open(cache_file, encoding="utf-8") as f:
            # Must parse cleanly at every step; a naive open(..., "w")
            # + json.dump() would risk a reader observing a truncated
            # or interleaved file here under concurrent writers.
            assert json.load(f)["key"] == i
