"""Access to the German Wikipedia via the MediaWiki API.

Fetches the list of articles that embed "Vorlage:Infobox Leichtathlet"
(the athlete infobox template) plus their wikitext and categories.
Results are cached locally in a JSON file so a repeated scan doesn't
have to reload every article each time.
"""

import datetime
import email.utils
import json
import os
import sys
import tempfile
import time
import unicodedata
from collections.abc import Iterable
from typing import Any

import requests

import throttle
from version import __version__

API_URL = "https://de.wikipedia.org/w/api.php"

PROJECT_URL = "https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker"

# Wikipedia's policy requires a descriptive User-Agent with a way to
# contact the maintainer. The URL is not decoration: Wikimedia's API rate
# limits put clients without contact info into the "unidentified" tier
# (10 requests/minute instead of 200), which stalls every scan on HTTP 429
# -- see https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits.
USER_AGENT = (
    f"WikipediaInfoboxConsistencyChecker/{__version__} ({PROJECT_URL}; local "
    f"consistency checker, no bot flag) python-requests/{requests.__version__}"
)

# Real page titles on German Wikipedia -- do not translate.
TEMPLATE_NAME = "Vorlage:Infobox Leichtathlet"
MEDAL_TEMPLATE_NAME = "Vorlage:Medaillen Sommersport"

CACHE_FILE = os.path.join(os.path.dirname(__file__), "cache.json")

# Age at which cache.json is considered stale enough to warn about (see
# cache_age_days()).
CACHE_STALE_AGE_DAYS = 30

# Images known to exist, as {file title: epoch time of the lookup}; see
# files_exist_with_cache().
IMAGE_CACHE_FILE = os.path.join(os.path.dirname(__file__), "image_cache.json")

# How long an entry in image_cache.json is trusted.
IMAGE_CACHE_MAX_AGE_DAYS = 30

# Titles per API call when fetching wikitext/categories.
BATCH_SIZE = 50

MAX_RETRIES = 5

# Sent as the "maxlag" parameter with every request: when Wikipedia's
# database replicas lag more than this many seconds behind (i.e. the
# servers are under load), the API refuses the request with a "maxlag"
# error instead of serving it, and we back off. 5 is the value
# MediaWiki recommends for non-interactive tools:
# https://www.mediawiki.org/wiki/Manual:Maxlag_parameter
MAXLAG_SECONDS = 5


def get_session():
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _is_maxlag_error(data: dict[str, Any]) -> bool:
    error = data.get("error")
    return isinstance(error, dict) and error.get("code") == "maxlag"


def _retry_after_seconds(retry_after: str, fallback: float) -> float:
    """Converts a Retry-After header value into seconds to wait. RFC 9110
    allows either a number of seconds or an HTTP date; a date is turned
    into the time remaining from now (0 if already past). A value in
    neither form is a server quirk, not a reason to abort a long scan, so
    it falls back to `fallback` with a warning instead of raising.

    The seconds form is matched as plain ASCII digits (RFC 9110's
    delay-seconds) rather than via float(), which would also accept
    "nan", "inf", "-5" or "1_0" and turn them into a nonsensical wait."""
    if retry_after.isascii() and retry_after.isdigit():
        return float(retry_after)
    try:
        retry_at = email.utils.parsedate_to_datetime(retry_after)
    except (TypeError, ValueError):
        print(
            f"Warning: could not understand Wikipedia's Retry-After value "
            f"{retry_after!r} -- waiting {fallback:g} seconds instead.",
            file=sys.stderr,
        )
        return fallback
    if retry_at.tzinfo is None:
        # HTTP dates are always GMT; a "-0000" offset parses as naive.
        retry_at = retry_at.replace(tzinfo=datetime.UTC)
    return max(0.0, (retry_at - datetime.datetime.now(datetime.UTC)).total_seconds())


def _get_with_retry(session, params) -> dict[str, Any]:
    """GET and parse the JSON response, with backoff on 429 (Too Many
    Requests), 5xx errors, and MediaWiki "maxlag" errors -- the latter
    arrive as HTTP 200 with an error body, so the response has to be
    parsed before deciding whether to retry. Every request -- including
    retries -- waits for its turn in the machine-wide pacing shared
    with other runs of this tool, and a backoff delays those other runs
    as well (see throttle.py)."""
    delay = 2.0
    for attempt in range(MAX_RETRIES):
        throttle.wait_for_turn()
        response = session.get(API_URL, params=params, timeout=30)
        last_attempt = attempt == MAX_RETRIES - 1
        if response.status_code == 429 or response.status_code >= 500:
            if last_attempt:
                response.raise_for_status()
        else:
            response.raise_for_status()
            data = response.json()
            if not _is_maxlag_error(data):
                return data
            if last_attempt:
                raise RuntimeError(
                    "Wikipedia's servers are currently overloaded (maxlag) "
                    "-- please try again in a few minutes."
                )
        # The exponential delay is a floor even when Retry-After is given:
        # a date that is already past (or a "0") must not turn into an
        # immediate retry storm. throttle.back_off() caps the upper end.
        retry_after = response.headers.get("Retry-After")
        wait = _retry_after_seconds(retry_after, delay) if retry_after else delay
        throttle.back_off(max(wait, delay))
        delay *= 2
    raise AssertionError("unreachable: the last attempt always returns or raises")


def _api_query(session, params, stop_when=None):
    """Runs an API query and automatically follows MediaWiki
    continuation. Returns the merged 'query' object.

    stop_when(merged) -> bool can be passed to abort continuation early
    (e.g. once enough titles have been collected)."""
    params = dict(params)
    params["format"] = "json"
    params["formatversion"] = "2"
    params["maxlag"] = MAXLAG_SECONDS

    merged: dict[str, Any] = {}
    while True:
        data = _get_with_retry(session, params)

        if "error" in data:
            raise RuntimeError(f"MediaWiki API error: {data['error']}")

        _merge_query(merged, data.get("query", {}))

        if stop_when and stop_when(merged):
            break

        if "continue" in data:
            params.update(data["continue"])
        else:
            break

    return merged


def _merge_page(existing, page):
    """Merges one 'pages' entry from a continuation batch into the
    already-collected entry for the same title: list-valued fields
    (e.g. 'categories') are extended, everything else is overwritten."""
    for pkey, pval in page.items():
        if isinstance(pval, list):
            existing.setdefault(pkey, [])
            existing[pkey].extend(pval)
        else:
            existing[pkey] = pval


def _merge_query(merged, query):
    for key, value in query.items():
        if key != "pages":
            # e.g. 'embeddedin': extend the list
            merged.setdefault(key, [])
            merged[key].extend(value)
            continue

        merged.setdefault("pages", {})
        for page in value:
            title = page.get("title")
            existing = merged["pages"].setdefault(title, page)
            if existing is not page:
                _merge_page(existing, page)


def list_pages_using_template(session, template_name=TEMPLATE_NAME, limit=None):
    """Returns all article titles (namespace 0) that embed the template."""
    params = {
        "action": "query",
        "list": "embeddedin",
        "eititle": template_name,
        "einamespace": 0,
        "eilimit": "max" if not limit else min(limit, 500),
    }
    stop_when = (
        (lambda merged: len(merged.get("embeddedin", [])) >= limit) if limit else None
    )
    query = _api_query(session, params, stop_when=stop_when)
    titles = [p["title"] for p in query.get("embeddedin", [])]
    if limit:
        titles = titles[:limit]
    return titles


def fetch_pages_content_and_categories(session, titles):
    """Fetches the current wikitext and categories for a list of titles.
    Prints one progress line per batch ("{done}/{total} articles
    fetched") so a large --scan run shows visible activity instead of
    appearing to hang during its several-minutes-long, deliberately
    throttled fetch loop. Returns {title: {"wikitext": str,
    "categories": [str]}}, keyed by the titles exactly as requested.

    The API answers under the page's normalized title (first letter
    uppercased, underscores turned into spaces, surrounding whitespace
    trimmed, ...), so a requested "usain Bolt" comes back as "Usain
    Bolt". Rather than re-implementing MediaWiki's normalization rules,
    each requested title is resolved through the API's own 'normalized'
    (from -> to) mapping. The one exception is Unicode NFC normalization
    (a decomposed "u" + combining diaeresis becoming "ü", as some macOS
    input produces): the API applies it silently, without a 'normalized'
    entry, so titles are NFC-normalized here before being sent. When the
    page's real title differs from the requested one, the entry also
    carries it as "title" -- callers should use
    entry.get("title", requested_title). Titles that are already
    canonical (every --scan title) get no "title" key, so cache.json
    entries look exactly as before. Redirects are not followed (no
    'redirects' parameter), so a redirect page resolves to itself."""
    result = {}
    total = len(titles)
    done = 0
    for i in range(0, len(titles), BATCH_SIZE):
        batch = titles[i : i + BATCH_SIZE]
        nfc_titles = {title: unicodedata.normalize("NFC", title) for title in batch}
        params = {
            "action": "query",
            "titles": "|".join(nfc_titles[title] for title in batch),
            "prop": "revisions|categories",
            "rvprop": "content",
            "rvslots": "main",
            "cllimit": "max",
        }
        query = _api_query(session, params)
        pages = query.get("pages", {})
        normalized = {n["from"]: n["to"] for n in query.get("normalized", [])}
        for title in batch:
            nfc_title = nfc_titles[title]
            real_title = normalized.get(nfc_title, nfc_title)
            page = pages.get(real_title)
            if page is None or page.get("missing"):
                continue
            revisions = page.get("revisions", [])
            if not revisions:
                continue
            wikitext = revisions[0]["slots"]["main"]["content"]
            categories = [c["title"] for c in page.get("categories", [])]
            entry = {"wikitext": wikitext, "categories": categories}
            if real_title != title:
                entry["title"] = real_title
            result[title] = entry
        done += len(batch)
        print(f"{done}/{total} articles fetched")
    return result


def _query_valid_pages(
    session, titles: Iterable[str], extra_params: dict[str, str] | None = None
) -> dict[str, dict[str, Any]]:
    """Queries the given titles in batches and returns {title: page
    entry of the API response}, for the existence lookups below.

    The result is keyed by the titles exactly as requested: like
    fetch_pages_content_and_categories, each one is NFC-normalized and
    resolved through the API's 'normalized' mapping, since the API
    answers under the normalized title ('Vorlage:ger' comes back as
    'Vorlage:Ger'). Looking up the requested title directly would miss
    and silently treat it as unchecked.

    Titles the API marks 'invalid' (e.g. 'Vorlage:#if:x') carry no
    'missing' key either, so they're left out like any other unchecked
    title rather than counted as existing."""
    unique_titles = sorted(set(titles))
    found = {}
    for i in range(0, len(unique_titles), BATCH_SIZE):
        batch = unique_titles[i : i + BATCH_SIZE]
        nfc_titles = {title: unicodedata.normalize("NFC", title) for title in batch}
        params = {
            "action": "query",
            "titles": "|".join(nfc_titles[title] for title in batch),
            **(extra_params or {}),
        }
        query = _api_query(session, params)
        pages = query.get("pages", {})
        normalized = {n["from"]: n["to"] for n in query.get("normalized", [])}
        for title in batch:
            nfc_title = nfc_titles[title]
            page = pages.get(normalized.get(nfc_title, nfc_title))
            if page is not None and not page.get("invalid", False):
                found[title] = page
    return found


def templates_exist(session, template_titles):
    """Checks, for a list of template titles (e.g. 'Vorlage:GER'), whether
    the page exists. Returns {title: bool}, without invalid titles (see
    _query_valid_pages). Mirrors the {{#ifexist:}} check that the infobox
    itself performs for the 'nation' field."""
    pages = _query_valid_pages(session, template_titles)
    return {title: not page.get("missing", False) for title, page in pages.items()}


def files_exist(session, file_titles: Iterable[str]) -> dict[str, bool]:
    """Like templates_exist, but for files (e.g. 'Datei:Usain Bolt.jpg')
    on German Wikipedia or Wikimedia Commons. Only the 'imageinfo' entry
    tells whether there is a file: 'missing' merely says that German
    Wikipedia has no description page of its own, which is the case for
    practically every Commons file, too."""
    pages = _query_valid_pages(
        session, file_titles, {"prop": "imageinfo", "iiprop": "timestamp"}
    )
    return {title: bool(page.get("imageinfo")) for title, page in pages.items()}


def files_exist_with_cache(
    session,
    file_titles: Iterable[str],
    use_cache: bool = True,
    overwrite_cache: bool = False,
) -> dict[str, bool]:
    """Like files_exist, but skips the lookup for files found within
    the last IMAGE_CACHE_MAX_AGE_DAYS days. Missing files are never
    cached, so an image uploaded or renamed in the meantime can't be
    reported because of outdated data; at worst, a deletion is noticed
    late. overwrite_cache=True starts over with an empty cache,
    use_cache=False neither reads nor writes it."""
    stored = _load_json_cache(IMAGE_CACHE_FILE) if use_cache else {}
    now = time.time()
    max_age = IMAGE_CACHE_MAX_AGE_DAYS * 86400
    known: dict[str, float] = {}
    if not overwrite_cache:
        known = {
            title: fetched_at
            for title, fetched_at in stored.items()
            if isinstance(fetched_at, int | float) and 0 <= now - fetched_at < max_age
        }

    titles = set(file_titles)
    looked_up = files_exist(session, titles - known.keys())
    exists = looked_up | dict.fromkeys(titles & known.keys(), True)
    known |= {title: now for title, found in looked_up.items() if found}
    if use_cache and known != stored:
        _save_json_cache(IMAGE_CACHE_FILE, known)
    return exists


def fetch_page_source(session: requests.Session, title: str) -> str | None:
    """The current wikitext of a single page, given its canonical title;
    None if the page doesn't exist. For a page the tool needs once per
    run, such as a template's source: never cached, and without the
    progress output of fetch_pages_content_and_categories."""
    query = _api_query(
        session,
        {
            "action": "query",
            "titles": title,
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
        },
    )
    revisions = query.get("pages", {}).get(title, {}).get("revisions")
    return revisions[0]["slots"]["main"]["content"] if revisions else None


def _load_json_cache(path: str) -> dict[str, Any]:
    """Loads a cache file, if present. One that isn't valid JSON --
    e.g. left over from a crash mid-write on an older version of this tool,
    or from two scans that ran concurrently against the same directory --
    is treated as absent rather than raised, so a corrupted cache can't
    permanently block every future run; the next successful
    _save_json_cache() overwrites it with well-formed data."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    # ValueError covers both invalid JSON and invalid UTF-8.
    except (ValueError, OSError) as exc:
        print(
            f"Warning: {os.path.basename(path)} is corrupted ({exc}) -- "
            "ignoring it and starting with an empty cache. It will be "
            "overwritten on the next successful fetch.",
            file=sys.stderr,
        )
        return {}
    return data


def load_cache():
    """Loads cache.json, see _load_json_cache."""
    return _load_json_cache(CACHE_FILE)


def cache_age_days() -> float | None:
    """Returns how many days ago the oldest entry in the cache was
    fetched, or None if the cache is empty/absent, or none of its
    entries carry a "fetched_at" timestamp (a cache.json written by a
    version of this tool that predates this field).

    Deliberately does *not* use cache.json's filesystem modification
    time: fetch_all_with_cache() rewrites the whole file (via
    save_cache()) whenever even a single new title needs fetching, so a
    handful of newly-published articles would reset the file's mtime to
    "now" while thousands of untouched entries are still months old --
    the file would look fresh when almost none of its data is. mtime
    also isn't a signal this tool controls: a git checkout, an editor,
    or a sync client touching the file wouldn't mean the underlying
    Wikipedia data was actually refreshed. Each entry's own
    "fetched_at", stamped only when that specific title is (re)fetched,
    doesn't have either problem."""
    cache = load_cache()
    fetch_times = [
        entry["fetched_at"]
        for entry in cache.values()
        if isinstance(entry, dict) and "fetched_at" in entry
    ]
    if not fetch_times:
        return None
    return (time.time() - min(fetch_times)) / 86400


def cache_has_untracked_entries() -> bool:
    """Returns True if cache.json has at least one entry without a
    "fetched_at" timestamp -- written by a version of this tool older
    than this feature (e.g. an existing cache.json from before this
    change, which needs no manual migration or deletion: entries are
    upgraded in place, lazily, the next time each one is actually
    (re)fetched). Such an entry's real age is unknown and could be
    arbitrarily old, so its mere presence is reason enough to suggest a
    refresh -- regardless of what cache_age_days() reports for entries
    that *do* have a timestamp, which would otherwise ignore it
    entirely and never warn about it."""
    cache = load_cache()
    return any(
        not (isinstance(entry, dict) and "fetched_at" in entry)
        for entry in cache.values()
    )


def _save_json_cache(path: str, cache: dict[str, Any]) -> None:
    """Writes a cache file atomically: the new content is written to a
    temporary file in the same directory and then moved into place with
    os.replace(), which is atomic on both POSIX and Windows. This prevents
    two concurrently running scans from interleaving their writes into a
    single corrupted file -- each save fully succeeds or fully fails, and
    the last one to finish wins."""
    cache_dir = os.path.dirname(path) or "."
    fd, tmp_path = tempfile.mkstemp(
        dir=cache_dir, prefix=os.path.basename(path) + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False, indent=1)
        os.replace(tmp_path, path)
    except BaseException:
        os.remove(tmp_path)
        raise


def save_cache(cache):
    """Writes cache.json, see _save_json_cache."""
    _save_json_cache(CACHE_FILE, cache)


def fetch_all_with_cache(session, titles, use_cache=True, overwrite_cache=False):
    """Like fetch_pages_content_and_categories, but uses a local cache
    for articles already fetched before (keyed by title, without a
    revision check -- delete cache.json, or pass overwrite_cache=True, to
    force a full refresh). overwrite_cache=True re-fetches every title in
    `titles` from Wikipedia regardless of what's already cached for it,
    then writes the fresh results back into the cache -- unlike
    use_cache=False, which also skips the cache but never saves to it.
    Every freshly (re)fetched entry is stamped with a "fetched_at" epoch
    timestamp (see cache_age_days()); entries reused from the existing
    cache keep whatever timestamp they already had."""
    cache = load_cache() if use_cache else {}
    missing = list(titles) if overwrite_cache else [t for t in titles if t not in cache]

    if missing:
        fresh = fetch_pages_content_and_categories(session, missing)
        fetched_at = time.time()
        for entry in fresh.values():
            entry["fetched_at"] = fetched_at
        cache.update(fresh)
        if use_cache:
            save_cache(cache)

    return {t: cache[t] for t in titles if t in cache}
