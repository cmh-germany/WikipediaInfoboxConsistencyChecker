<!-- Improved compatibility of back to top link: See: https://github.com/othneildrew/Best-README-Template/pull/73 -->
<a id="readme-top"></a>

<!-- PROJECT SHIELDS -->
[![Contributors][contributors-shield]][contributors-url]
[![Forks][forks-shield]][forks-url]
[![Stargazers][stars-shield]][stars-url]
[![Issues][issues-shield]][issues-url]
[![License][license-shield]][license-url]
[![Python][python-shield]][python-url]



<!-- PROJECT LOGO -->
<br />
<div align="center">
<h3 align="center">WikipediaInfoboxConsistencyChecker</h3>

  <p align="center">
    Finds consistency errors in Wikipedia articles that use Vorlage:Infobox template (such as the
    <a href="https://de.wikipedia.org/wiki/Vorlage:Infobox_Leichtathlet"><code>Infobox Leichtathlet</code></a>)
     — e.g. a death date given despite an "active" status — and helps
    avoid such errors when drafting a new infobox.
    <br />
    <a href="https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/new?labels=bug&title=%5BBug%5D%3A+">Report Bug</a>
    &middot;
    <a href="https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues/new?labels=enhancement&title=%5BFeature%5D%3A+">Request Feature</a>
  </p>
</div>



<!-- TABLE OF CONTENTS -->
<details>
  <summary>Table of Contents</summary>
  <ol>
    <li>
      <a href="#about-the-project">About The Project</a>
      <ul>
        <li><a href="#built-with">Built With</a></li>
      </ul>
    </li>
    <li><a href="#ai-assistance-disclaimer">AI Assistance Disclaimer</a></li>
    <li>
      <a href="#getting-started">Getting Started</a>
      <ul>
        <li><a href="#prerequisites">Prerequisites</a></li>
        <li><a href="#installation">Installation</a></li>
      </ul>
    </li>
    <li>
      <a href="#usage">Usage</a>
      <ul>
        <li><a href="#exit-codes-ci-usage">Exit Codes (CI Usage)</a></li>
        <li><a href="#machine-readable-json-output">Machine-Readable JSON Output</a></li>
        <li><a href="#hiding-rules-or-low-severity-findings">Hiding Rules or Low-Severity Findings</a></li>
        <li><a href="#suppressing-false-positives">Suppressing False Positives</a></li>
        <li><a href="#running-several-scans-at-once">Running Several Scans at Once</a></li>
        <li><a href="#severity-levels">Severity Levels</a></li>
      </ul>
    </li>
    <li><a href="#running-tests">Running Tests</a></li>
    <li><a href="#troubleshooting">Troubleshooting</a></li>
    <li><a href="#project-structure">Project Structure</a></li>
    <li><a href="#known-limitations">Known Limitations</a></li>
    <li><a href="#rule-validation">Rule Validation</a></li>
    <li><a href="#contributing">Contributing</a></li>
    <li><a href="#license">License</a></li>
    <li><a href="#contact">Contact</a></li>
    <li><a href="#acknowledgments">Acknowledgments</a></li>
  </ol>
</details>



<!-- ABOUT THE PROJECT -->
## About The Project

**WikipediaInfoboxConsistencyChecker is currently a technical proof of
concept**, built and validated against a single template so far:
German Wikipedia's [`Vorlage:Infobox Leichtathlet`](https://de.wikipedia.org/wiki/Vorlage:Infobox_Leichtathlet)
(athlete infobox). The underlying approach, however, is not specific to
that one template: parse a template's raw parameters out of the wikitext,
run a set of independent consistency rules against them, and report
whatever doesn't add up. The goal is to grow this into a tool that can be
pointed at other Wikipedia infobox templates as well, each with its own
rule set. Contributions defining rule sets for additional templates
are very welcome; see [Contributing](#contributing).

Infobox Leichtathlet was the natural first target: it's embedded in
roughly 15,000 articles, hand-edited over many years by many different
people, which makes it easy for small, silent inconsistencies to creep
in — a death date next to a status that still says "active", a medal
listed under one competition name in the medal table and a slightly
different name in the medal summary, a national-squad year that predates
the athlete's birth, and so on. None of these break the infobox's
rendering, so they're easy to miss just by looking at the page.

For this template, the tool parses its raw parameters out of the wikitext
and runs a set of independent consistency rules against them, either for
a single article/draft or for every article that embeds the template.
Results are either printed to the console or collected into a single,
sortable, self-contained HTML report, and can additionally be saved as
[machine-readable JSON](#machine-readable-json-output) for scripts and CI.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

### Built With

* [![Python][python-badge]][python-url]
* [![Requests][requests-badge]][requests-url]
* [![mwparserfromhell][mwparserfromhell-badge]][mwparserfromhell-url]
* [![MediaWiki API][mediawiki-badge]][mediawiki-url]

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- AI DISCLAIMER -->
## AI Assistance Disclaimer

Large parts of this project's code, its rule set, and this README were
written in collaboration with [Claude](https://claude.com) (Anthropic), an
AI coding assistant, under the direction and review of the maintainer.
AI-assisted rules were validated against a live sample of real Wikipedia
articles before being added (see [Rule Validation](#rule-validation)), but
the tool is not infallible — please review its findings before acting on
them, and feel free to [open an issue](https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues)
if a rule doesn't match how the template is actually used.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- GETTING STARTED -->
## Getting Started

To get a local copy up and running, follow these steps.

### Prerequisites

* **A terminal.** Every command below is typed into a command-line
  terminal, not run by double-clicking a file. On Windows, open
  "PowerShell" or "Terminal" from the Start menu; on macOS, open
  "Terminal" (in Applications > Utilities); on Linux, use your
  distribution's terminal application.
* **Python 3.11 or newer.** Check whether it's already installed, and
  which version, with:
  ```sh
  python --version
  ```
  On macOS/Linux the command is sometimes `python3` instead of `python`
  — if `python --version` fails, try that before assuming Python isn't
  installed. If it's missing or older than 3.11, install it from
  [python.org/downloads](https://www.python.org/downloads/). **On
  Windows, tick "Add python.exe to PATH"** on the first installer screen
  — this is the most common cause of a later "python is not recognized"
  error (see [Troubleshooting](#troubleshooting)).
* **pip**, Python's package manager (installed together with Python
  since version 3.4):
  ```sh
  python -m pip install --upgrade pip
  ```
* *(Optional)* [Git](https://git-scm.com/downloads), only needed for the
  `git clone` command in step 1 below. Without Git, download the code as
  a ZIP instead (see step 1) and skip straight to step 2.

No API key or authentication is required — the tool only ever calls the
public, unauthenticated German Wikipedia API.

### Installation

1. Get the code, either by cloning the repository with Git
   ```sh
   git clone https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker.git
   cd WikipediaInfoboxConsistencyChecker
   ```
   or, if Git isn't installed, via the green "Code" → "Download ZIP"
   button on the
   [GitHub project page](https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker),
   then extracting the ZIP and opening a terminal in the extracted
   folder.
2. Install the Python dependencies
   ```sh
   python -m pip install -r requirements.txt
   ```
   (`python -m pip` is used instead of a bare `pip` command so it's
   guaranteed to install into the same Python installation checked in
   the Prerequisites step — see [Troubleshooting](#troubleshooting) if
   `pip` alone doesn't work for you.)
3. *(Windows only, if needed)* If installation fails with an error like
   "Microsoft Visual C++ 14.0 or greater is required", install the
   pure-Python variant of `mwparserfromhell` instead. This can happen on a
   very new Python version that `mwparserfromhell` doesn't offer
   ready-made packages for yet (since `mwparserfromhell` 0.7.3, Python
   3.11 through 3.15 are covered): pip then tries to build its optional
   speedup extension, which needs a C compiler that most Windows PCs
   don't have. In the same PowerShell
   window, run:
   ```powershell
   $env:WITH_EXTENSION = "0"
   python -m pip install -r requirements.txt
   ```
   The setting only lasts until you close that window, which is fine,
   since it's only needed for the install. The pure-Python variant gives
   identical results and is only slightly slower. A full `--scan` spends
   most of its time waiting on Wikipedia anyway. Alternatively, use a
   slightly older Python version (3.11 through 3.15), which needs no
   workaround.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- USAGE EXAMPLES -->
## Usage

Check the installed version:

```sh
python main.py --version
```

Scan all articles that embed the template and generate an HTML report:

```sh
python main.py --scan
```

Creates `report.html` with all findings, sorted by severity by default
(click any column header to re-sort, e.g. by article or rule). Each row's
Message column states the core finding; a separate Note column holds
auxiliary context some rules add (typically what the infobox will likely
render given the bad value), so the message stays terse and both columns
can be sorted/read independently — a finding without a note shows "–"
there. Open it by double-clicking it in your file browser, or
automatically with `--open`, which also prints a console message when
it starts and finishes opening the report in your default browser.
Already fetched articles are cached
in `cache.json` so a repeated
run is faster (bypass the cache for the current run with `--no-cache`,
e.g. if articles have changed since — deleting `cache.json` has the same
effect); the console status line accordingly only mentions the cache
when it's actually in use, never while `--no-cache` is active. To
refresh outdated entries instead of skipping the cache outright, use
`--overwrite-cache`: it still fetches every scanned article fresh from
Wikipedia, like `--no-cache`, but — unlike `--no-cache` — writes the
fresh results back into `cache.json` so later runs benefit from them
too. Use only one of the two: given together, they stop the scan with
an error before anything is fetched.
Each cached article stores its own fetch timestamp, so once the
*oldest* entry still in `cache.json` is 30 or more days old, the console
prints a warning suggesting `--overwrite-cache` before the scan starts
(this is only a heads-up; a stale cache still works normally otherwise
and nothing is refreshed automatically). Staleness is tracked this way,
rather than from `cache.json`'s own file modification time, because a
single scan run that only needs to fetch a handful of newly-published
articles rewrites the whole file — which would otherwise make months-old
cached data look freshly refreshed just because the file itself was
recently touched. A `cache.json` from before this per-article tracking
existed needs no manual migration or deletion — its entries are simply
untimestamped, so the console instead warns that their age can't be
checked and suggests `--overwrite-cache`; each entry is then upgraded
in place, lazily, the next time it's actually (re)fetched. Writes to
`cache.json` are atomic, so running two scans at the same time won't
corrupt it (and they share one request budget towards Wikipedia, see
[Running Several Scans at Once](#running-several-scans-at-once)); if it's ever found corrupted anyway (e.g. an interrupted
write from an older version of this tool), it's treated as empty and
rebuilt rather than crashing the run. Images that were found to exist are
remembered in a second file, `image_cache.json`, for 30 days each, so a
repeated full scan doesn't look up thousands of them again. Missing images
are never stored but looked up in every scan, so an outdated entry can't
cause a false finding. `--no-cache` ignores this file as well, and
`--overwrite-cache` empties it and checks every image again; there is no
warning about its age, since old entries simply expire. A collapsible
list of every scanned article, with its finding count, is always included
at the bottom of the report, collapsed by default. Each severity filter
checkbox shows its finding count, e.g. "high (12)"; a severity with zero
findings still shows its label for context, e.g. "medium (0)", but without
a checkbox, since there's nothing to filter. The console output ends with
the same counts broken down by severity, e.g.
`Total findings: 12 (Very high: 2, High: 3, Medium: 5, Low: 2)`.

A full scan reads roughly 15,000 articles from the Wikipedia API and
deliberately paces its requests to avoid overloading it, so — especially
on the first run, before `cache.json` is populated — expect it to take
several minutes rather than seconds. This is normal, not a freeze; use
`--limit 50` (below) first if you just want to confirm the tool works.
While articles are being fetched (not yet cached), the console prints a
`{done}/{total} articles fetched` line after each batch (50 articles at
a time) so a long-running scan keeps showing visible progress instead of
appearing to hang.

```sh
python main.py --scan --limit 50     # only scan the first 50 articles
python main.py --scan --open         # open the report when the scan finishes
python main.py --scan --output athletes.html   # custom report file name (default: report.html)
python main.py --scan --overwrite-cache   # refresh every scanned article's cache entry
```

Check a single article or a local draft instead:

```sh
python main.py --check "Usain Bolt"
python main.py --check "https://de.wikipedia.org/wiki/Usain_Bolt"
python main.py --check my_draft.wikitext
python main.py --check my_draft.wikitext --output draft_report.html
python main.py --check "Usain Bolt" --open
```

The console first confirms which target is being checked (e.g.
`Checking 'Usain Bolt' ...`), then prints its findings, followed by the
same severity breakdown as the report (omitted when there are no
findings). A finding
with a note (see the Note column above) shows it inline as
`(Note: ...)` after the message, since there's no separate column on
the console.

Plain `--check` writes no HTML file. Give `--output PATH` to save the same
interactive HTML report as `--scan`, including severity filters and the
suppression controls; add `--open` to open it in your default browser.
With `--open` alone, the report is written to `report.html` in the working
directory (replacing an existing report of that name, just like a scan).
A local draft is identified by its file name and marked "(draft)", with
no Wikipedia article link. The report is written even if findings cause
exit code 1. Suppressions saved from an article's report work in later
checks and scans of that article; draft suppressions match the draft's
file name in later checks.

The flags that only make sense for a scan — `--limit`, `--no-cache` and
`--overwrite-cache` — have no effect with `--check`, which never uses the
caches. The console prints one warning naming the ignored flags, and
the check runs as usual. For machine-readable results, use
[`--json PATH`](#machine-readable-json-output).

The article-title form must match the spelling/capitalization of the
Wikipedia page title. Like Wikipedia itself, the tool accepts a lowercase
first letter (`usain Bolt`) and underscores instead of spaces, but any
other letter's case must match exactly (`Usain bolt` is a different page
title); if you're unsure, copying the full URL from your
browser's address bar (second example) is the safer option since it
sidesteps that matching entirely. Paste the URL exactly as your browser
copies it: percent-encoded umlauts (`J%C3%BCrgen_Schult`), a section
link (`...#Erfolge`) and a link to an old revision (`...?oldid=123` or
`/w/index.php?title=Usain_Bolt&oldid=123`) all work. The tool always
checks the article's current version, though. Only German Wikipedia
URLs are accepted (`de.wikipedia.org`, or the mobile
`de.m.wikipedia.org`); a URL from any other site, including other
language editions such as `en.wikipedia.org`, is rejected with an error.

Always put a URL in double quotes, as in the second example. Many
article URLs contain characters that PowerShell, cmd and bash treat
specially, such as `(`, `)` and `&`; unquoted, the shell mangles the URL
before the tool even sees it:

```sh
python main.py --check "https://de.wikipedia.org/wiki/Jürgen_Straub_(Leichtathlet)"
```

The last variant checks a local file containing wikitext (e.g. a new infobox
that hasn't been published yet) without any network access to the article
content. To create one: open the draft in Wikipedia's source editor
("Quelltext bearbeiten" / "Edit source"), copy the relevant text — the
whole page, or just the `{{Infobox Leichtathlet ... }}` block — and paste
it into a plain text file (e.g. with Notepad or TextEdit), saved with a
`.wikitext` or `.txt` extension. Plain text only — do not save it as a
`.docx` or similar rich-text/word-processor format.

_For the full rule set and the reasoning behind it, see [`rules.py`](rules.py)
and [Rule Validation](#rule-validation) below._

### Exit Codes (CI Usage)

Like many linters, the tool reports through its exit code whether it
found anything, so it can be used as an automated gate — e.g. in a CI
pipeline or a pre-publish check — without parsing its output. By
default, a run ends with exit code `1` if there is **any** finding.
`--fail-on SEVERITY` (in either mode) raises that bar: findings below
that [severity](#severity-levels) are hidden — from the console output,
the summary counts, and the HTML report — and the run only ends with `1`
if at least one finding is left. `SEVERITY` is one of `low` (the
default — show and fail on any finding), `medium`, `high`, `very-high`,
or `none`, which shows every finding but never fails, so a completed run
always ends with `0`:

```sh
python main.py --check my_draft.wikitext --fail-on high   # show and fail on high or very high findings
python main.py --scan --fail-on very-high                 # only logical contradictions
python main.py --scan --fail-on none                      # show everything, never fail because of findings
```

| Exit code | Meaning |
|---|---|
| `0` | Run completed; no finding is left after `--fail-on`, `--disable-rule` and [suppressions](#suppressing-false-positives) (by default: no findings at all) |
| `1` | Run completed, and at least one finding reached the `--fail-on` severity (findings of [disabled rules](#hiding-rules-or-low-severity-findings) and [suppressed findings](#suppressing-false-positives) never count, even with `--include-suppressed`) |
| `2` | The run failed (article/infobox not found, infobox never closed while [`infobox_braces_unbalanced`](#severity-levels) is switched off, `--check` URL not an article on German Wikipedia, draft file unreadable, report or [JSON file](#machine-readable-json-output) couldn't be written, `suppressions.json` invalid) or the command-line arguments were invalid (e.g. an unknown `--fail-on` severity or `--disable-rule` rule ID) |

If you're not using the tool in an automated setup, you can ignore the
exit code entirely — a `1` does **not** mean the tool crashed. The
findings are still printed in full, and any requested HTML report
is still written (and opened with `--open`) before the run ends with `1`.
When a run fails because of findings, it also prints a one-line
explanation to stderr, e.g.
`Exiting with code 1: 3 finding(s) at or above 'high' severity (--fail-on).`,
so the reason is visible in a CI log. Example GitHub Actions step:

```yaml
- name: Check infobox draft
  run: python main.py --check drafts/athlete.wikitext --fail-on high
```

### Machine-Readable JSON Output

For scripts, CI jobs and GitHub Actions that need to act on individual
findings rather than just the exit code, `--json` saves the results as
a JSON document as well, so nothing has to be scraped from the console
output or the HTML report. It works in both modes:

```sh
python main.py --scan --json                       # report.html + report.json next to it
python main.py --scan --output athletes.html --json   # athletes.html + athletes.json
python main.py --scan --json results/scan.json     # any other file name
python main.py --check my_draft.wikitext --json    # prints the JSON instead of saving it
python main.py --check my_draft.wikitext --output draft.html --json  # draft.html + draft.json
python main.py --check "Usain Bolt" --json -       # "-" always means: print the JSON
```

Without a file name, `--json` saves the JSON next to the HTML report
(same name, `.json` instead of `.html`) whenever the HTML report is written.
This includes `--check` with `--output` or `--open`. Plain `--check --json`
prints the JSON instead. `-` always prints it in either mode. Whenever the JSON
is printed, every other message (progress, findings, the
`Exiting with code 1` explanation) goes to stderr instead, so the
output can be piped straight into another program. The exit code is the
same as without `--json`:

```sh
python main.py --check my_draft.wikitext --json | python -c "import json, sys; print(json.load(sys.stdin)['summary'])"
```

```yaml
- name: Check infobox draft
  run: python main.py --check drafts/athlete.wikitext --json findings.json
- name: Keep the findings
  if: always()
  uses: actions/upload-artifact@v4
  with:
    name: infobox-findings
    path: findings.json
```

A saved file is written to a temporary file first and then moved into
place, so a script never sees a half-written file. It's UTF-8, while
printed JSON escapes non-ASCII characters (e.g. `Ž` for `Ž`), since
some Windows consoles can't display them; both decode to the same data.

The document contains:

| Field | Content |
|---|---|
| `format_version` | Version of this layout, currently `1` (see below) |
| `generator` | `name` and `version` of this tool (as shown by `--version`) |
| `generated_at` | When the run finished, in UTC (ISO 8601) |
| `template` | `name` and documentation `url` of the checked template |
| `run` | How the tool was run: `mode` (`scan`/`check`), `target` (the `--check` value), `source` (`wikipedia`, or `local_file` for a draft), `limit`, `fail_on`, `disabled_rules`, `suppressed_rules` (rules suppressed as a whole), `include_suppressed` |
| `summary` | `articles_checked`, `articles_with_findings`, `findings` (total), `by_severity` (all four [severities](#severity-levels), including zeros) and `suppressed_findings`; the same numbers as the console summary |
| `articles` | Every checked article, also those without findings: `title`, `url`, `findings` (count) |
| `findings` | The findings, most severe first (see below) |
| `suppressed_findings` | [Suppressed findings](#suppressing-false-positives), in the same format. Always listed, with or without `--include-suppressed`, but never counted in `summary` |

Each finding has:

| Field | Content |
|---|---|
| `id` | Short identifier, unique within the document, and the same in a later run as long as the finding doesn't change |
| `rule_id`, `rule_title` | The [rule](#severity-levels) that fired |
| `severity` | `very high`, `high`, `medium` or `low` |
| `message` | What's wrong, as in the console and report |
| `note` | Extra context (the report's Note column), or `null` |
| `article`, `article_url` | Where the finding is (for a local draft: its file name, and `article_url` is `null`). The URL is percent-encoded, so e.g. `?`, `%`, `&` and umlauts appear as `%3F`, `%25`, `%26` and `%C3%A4` |
| `params` | The infobox field(s) the finding is about (empty for `infobox_braces_unbalanced` and `infobox_multiple`) |
| `fingerprint` | The value `suppressions.json` uses to [suppress exactly this finding](#suppressing-false-positives) while its fields are unchanged |
| `suppression` | `null`, or (in `suppressed_findings`) `reason` and `scope` (`finding`, `article` or `rule`) of the matching suppression |

`--fail-on` and `--disable-rule` apply to the JSON just like to the
console and the report: hidden findings aren't in it, and `run` records
the filter so a filtered document isn't mistaken for a complete one.

**Versioning.** `format_version` only changes when an existing field is
renamed, removed or changes its meaning, so a script that checks it can
safely ignore fields it doesn't know about: new fields may be added
without a version change. Not included yet: a suggested fix per finding
(planned for a later version) and the Git commit the
tool was run from (the tool is often run from a ZIP download, so
`generator.version` identifies the version instead). There are
deliberately no separate `--json-stdout` or `--json-pretty` flags:
`--json -` prints the JSON, and it's always indented for readability
(JSON tools don't care either way).

### Hiding Rules or Low-Severity Findings

Two flags (usable in either mode, and together) narrow down what a run
shows and fails on, without editing any code:

* `--fail-on SEVERITY` hides every finding below that severity (see
  [Exit Codes](#exit-codes-ci-usage) above) — e.g. a CI job that should
  only ever report and fail on high or very high findings.
* `--disable-rule RULE_ID[,RULE_ID...]` doesn't run the given rule(s) at
  all for this run, e.g. a rule that's too noisy for what you're working
  on right now (to switch a rule off for good, suppress it instead, see
  [Suppressing False Positives](#suppressing-false-positives)).
  Separate several rule IDs with commas, or repeat the flag; `-` and
  `_` are interchangeable (`update-outdated` works too). The rule ID
  is shown next to each finding in `--check` output (e.g.
  `[LOW      ] update_outdated: ...`) and in the report's Rule column;
  all of them are listed under [Severity Levels](#severity-levels). An
  unknown or mistyped rule ID stops the run before it starts, with a
  suggestion if it looks like a typo.

```sh
python main.py --scan --fail-on high                                     # CI: only high and very high
python main.py --check my_draft.wikitext --disable-rule update_outdated  # ignore one rule for now
python main.py --scan --fail-on medium --disable-rule update_outdated,nation_nonstandard_format
```

Whenever something is hidden, the console prints a `Filter active: ...`
line naming the active `--fail-on`/`--disable-rule` settings, and the
HTML report repeats it in its header, so a filtered report isn't
mistaken for a cleaner corpus. Since disabled rules aren't run at all,
disabling `discipline_link_unknown`, `image_missing`,
`medal_event_link_without_logo`, or both `nation_code_unknown` and
`nation_code_wrong_case`, also skips the Wikipedia lookups those rules
need, which makes a run slightly faster.

### Suppressing False Positives

Some findings are fine on closer inspection: a real edge case, or a
known limitation of a rule. To stop seeing them in every run, suppress
them. Suppressions are stored in a file called `suppressions.json` in
the folder you run the tool from (usually the tool folder, next to
`cache.json`). The file is not tracked by Git and is never uploaded
anywhere.

**From the HTML report** (the easiest way):

1. Run a scan and open the report (`python main.py --scan --open`), or
   open a single article/draft report (`python main.py --check my_draft.wikitext --open`).
2. Tick the checkbox in the first column ("Suppress") of each false
   positive. A text box appears next to it; optionally type why, e.g.
   "Disqualification, see talk page". To switch a rule
   off for every article, open the **Suppress whole rules** section at
   the bottom of the report and tick it there.
3. Click **Save suppressions file…** in the bar at the bottom of the
   page and save the file as `suppressions.json` in the tool folder (the
   bar shows the exact path), replacing the existing file if there is
   one. In Chrome and Edge, a save dialog lets you choose the location
   directly. Other browsers save the file to your Downloads folder, so
   move it to the tool folder yourself.
4. Run the tool again. Suppressed findings are gone from the console
   output, the report's main table, the summary counts and the exit
   code.

The report lists them in a collapsed **suppressed finding(s)** section,
each with your reason. Untick one there (or untick a rule in **Suppress
whole rules**) and save again to undo a suppression. Unsaved changes are
counted in the save bar, and the browser warns you before you close the
page with unsaved changes.

**What a suppression matches.** A suppressed finding stays suppressed as
long as the infobox fields it is about keep their current values. If
someone edits one of them (e.g. corrects the `sterbedatum`), the finding
comes back, so you can check whether it's still a false positive. (An
`infobox_braces_unbalanced` or `infobox_multiple` finding isn't about
particular fields; it stays suppressed while the wikitext it quotes or the
number of infoboxes is unchanged.) Each
entry is one of three kinds:

| Entry contains | Suppresses |
|---|---|
| `rule_id` only | the whole rule, in every article. Such a rule is not even run, like with `--disable-rule` |
| `rule_id` + `article` | that rule in that one article, whatever the field values |
| `rule_id` + `article` + `fingerprint` | one specific finding, while its fields are unchanged (what the report's checkboxes create) |

`suppressions.json` is a plain text file you can also write or edit
yourself, e.g. to suppress a finding in a local draft checked with
`--check` (its "article" is the file name):

```json
{
  "version": 1,
  "suppressions": [
    {"rule_id": "nation_nonstandard_format", "reason": "Not relevant for our project", "created": "2026-11-04"},
    {"rule_id": "update_outdated", "article": "my_draft.wikitext"},
    {"rule_id": "medal_count_mismatch", "article": "Usain Bolt", "fingerprint": "3f9a0c1b2d4e",
     "message": "Olympische Spiele: 8 individual medals listed, but the summary declares 9.",
     "reason": "Disqualification, see talk page", "created": "2026-11-04"}
  ]
}
```

Only `rule_id`, `article` and `fingerprint` are used for matching.
`message` (what the finding said when it was suppressed), `reason` and
`created` are just for you. If the file can't be read (e.g. a missing
comma after hand-editing, or an unknown rule ID), the run stops with
exit code 2 and a message naming the problem, rather than silently
showing every suppressed finding again.

**Nation codes in the wrong letter case.** Codes like `{{ger}}` used to
be reported as `nation_code_unknown`; if the uppercase template exists,
they are now reported as `nation_code_wrong_case` instead. A suppression
you made for the old `nation_code_unknown` finding doesn't cover the new
one, so it shows up again: fix the code, or suppress the new finding.
Likewise, suppressing the whole `nation_code_unknown` rule no longer
skips the nation code lookup on Wikipedia; suppress
`nation_code_wrong_case` as well for that.

**Seeing suppressed findings anyway.** Add `--include-suppressed`:

```sh
python main.py --check "Usain Bolt" --include-suppressed
python main.py --scan --include-suppressed
```

With `--check`, suppressed findings are listed after the others, marked
`(Suppressed: <reason>)`. In the report, they appear greyed out in the
main table, already ticked, so they can be unsuppressed right there.
Either way they still don't count towards the totals or the exit code.
Without the flag, the console says how many suppressed findings were
hidden, and rules suppressed as a whole are named in the
`Filter active: ...` line.

### Running Several Scans at Once

The tool is a guest on Wikipedia's servers and paces itself accordingly:
it sends at most one API request every 0.5 seconds — and that limit is
shared by **every run of the tool on the same computer**, not applied
per run. Each run reserves its next request slot in a small coordination
file in your system's temp folder (`WikipediaInfoboxConsistencyChecker-api.lock`),
so if you start a second scan, or a `--check`, while another scan is
still running, both keep working but each gets correspondingly slower,
instead of together putting twice the load on Wikipedia. You don't need
to do anything for this, and it's safe to delete that file whenever no
run is active (it's recreated automatically).

The tool also follows MediaWiki's
[`maxlag` convention](https://www.mediawiki.org/wiki/Manual:Maxlag_parameter):
every request tells Wikipedia to refuse it while its servers are under
heavy load (database replication more than 5 seconds behind). When that
happens — or Wikipedia answers "429 Too Many Requests" or a server error
— the tool waits (as long as Wikipedia asks it to, otherwise with
increasing pauses) and tries again, and that pause applies to all runs
on the same computer. If the servers stay overloaded after several
attempts, the run stops with
`Wikipedia's servers are currently overloaded (maxlag) -- please try again in a few minutes.`

Every request identifies the tool with a User-Agent that includes this
project's GitHub URL as contact information. Wikimedia's
[API rate limits](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits)
allow such identified tools 200 requests per minute, but only 10 to
clients without contact information. If you run a modified copy of the
tool, set `fetch.PROJECT_URL` to your own URL (or an email address), so
Wikimedia can contact whoever actually runs it, but always keep some
contact information there.

This coordination only works between runs on the **same computer**.
Separate machines — e.g. several CI jobs running in parallel — don't
know about each other, so please don't fan a scan out across many
machines at once; a single scan (re-run with `cache.json` kept) is
enough.

### Severity Levels

| Level | Meaning |
|---|---|
| **very high** | logical contradiction, virtually always an error (e.g. death date before birth date) |
| **high** | strong indicator of an error, but theoretically explainable |
| **medium** | implausible value, but could be a genuine edge case |
| **low** | non-standard formatting or outdated data, more of a hint than an error |

Each rule has a stable, code-friendly `rule_id` (used in `--check` console
output, `--disable-rule`, and `rules.RULE_TITLES`) plus a natural-language
title shown in the HTML report, along with the infobox parameter(s) it
flagged:

| Rule ID | Severity | Title |
|---|---|---|
| `invalid_status_code` | very high | Invalid status code |
| `death_date_before_birth_date` | very high | Death date before birth date |
| `birth_date_in_future` | very high | Birth date in the future |
| `death_date_in_future` | very high | Death date in the future |
| `career_end_before_birth_date` | very high | Career end before birth date |
| `national_squad_before_birth` | very high | National squad year before birth |
| `height_comma_format` / `weight_comma_format` | very high | Height/weight uses a comma instead of a plain number |
| `infobox_braces_unbalanced` | very high | Unbalanced braces in the infobox |
| `update_date_in_future` | high | Update date in the future |
| `career_end_in_future` | high | Career end in the future |
| `national_squad_in_future` | high | National squad start in the future |
| `date_impossible` | high | Date that doesn't exist in the calendar |
| `status_deceased_without_death_date` | high | Deceased status without a death date |
| `status_code_wrong_case` | high | Status code in the wrong letter case |
| `deceased_but_living_person_category` | high | Deceased but still in the living-people category |
| `career_end_despite_active` | high | Career end given despite active status |
| `career_end_before_national_squad` | high | Career end before national squad start |
| `implausible_age_at_death` | high | Implausible age at death |
| `medal_count_mismatch` | high | Medal count mismatch |
| `medal_year_in_future` | high | Medal year in the future |
| `medal_before_birth` | high | Medal year before birth |
| `height_implausible` / `weight_implausible` | high | Implausible height/weight |
| `height_weight_combination_implausible` | high | Height and weight that are impossible together |
| `image_missing` | high | Image file that doesn't exist |
| `nation_code_unknown` | high | Unknown nation code |
| `nation_code_wrong_case` | high | Nation code in the wrong letter case |
| `parameter_wrong_case` | high | Parameter name in the wrong letter case |
| `career_end_before_medal` | medium | Career end before the most recent medal year |
| `medal_year_implausible` | medium | Implausible medal year |
| `medal_link_year_mismatch` | medium | Medal link leads to a different year |
| `medal_entry_incomplete` | medium | Incomplete medal entry |
| `discipline_link_unknown` | medium | Unknown discipline link |
| `infobox_multiple` | medium | More than one infobox in the article |
| `parameter_unknown` | medium | Unknown parameter name |
| `parameter_duplicated` | medium | Parameter set more than once |
| `death_date_with_non_deceased_status` | low | Death date given despite non-deceased status |
| `career_end_with_unknown_status` | low | Career end given despite unknown status |
| `career_end_despite_paused` | low | Career end given despite paused status |
| `national_squad_implausibly_young` | low | Implausibly young national squad start |
| `date_unparseable` | low | Date that could not be interpreted |
| `medal_implausibly_young` | low | Implausibly young age at first medal |
| `medal_total_not_a_number` | low | Medal total is not a number |
| `medal_event_link_without_logo` | low | Linked competition name hides the logo |
| `caption_without_image` | low | Image caption given without an image |
| `status_code_spelled_out` | low | Status code spelled out instead of abbreviated |
| `height_not_numeric` / `weight_not_numeric` | low | Height/weight is not a plain number |
| `nation_nonstandard_format` | low | Nation field in a non-standard format |
| `update_outdated` | low | Outdated update despite active status |

The status rules read a spelled-out status (`aktiv`, `gesperrt`, `nicht
aktiv`, `pausierend`, `unbekannt`, `verstorben`, `zurückgetreten`, in
any capitalization) exactly like its single-letter code, so e.g.
`status=verstorben` without a death date is still reported; the spelling
itself is flagged separately as `status_code_spelled_out`. The same goes
for a code in uppercase: `status=A` is read as `a` by the other rules, and
reported as `status_code_wrong_case`, because the infobox only knows the
lowercase codes and shows `A` instead of `aktiv` (unless a death date is
given, which hides the status). An uppercase letter that isn't a code in
lowercase either (`X`) is an `invalid_status_code`.

The infobox looks up `status`, a bare `nation` code and an unlinked
`disziplin` as a whole, so a footnote after the value (`a<ref>...</ref>`,
`z{{FN|1}}`, `KEN<ref>...</ref>`, `Weitsprung<ref>...</ref>`) breaks the
lookup although the value itself is right. These are reported under the
field's usual rule (`invalid_status_code`, `nation_nonstandard_format`,
`discipline_link_unknown`), but the message names the footnote as the cause
and asks to move it out of the field. A value that is wrong without the
footnote, too (`x<ref>...</ref>`), gets the usual message. A flag template
with a footnote (`{{KEN}}<ref>...</ref>`) works and isn't reported.

`height_comma_format` / `weight_comma_format` only look at the value
itself: a comma inside a `<ref>` footnote (`185<ref>... abgerufen am 3.
Mai 2019</ref>`, also a self-closing `<ref name="..." />`), a footnote
template (`{{FN|...}}`, `{{#tag:ref|...}}`, ...) or a comment is ignored,
while a decimal comma is reported with or without a footnote after it
(`1,85<ref>...</ref>`). A comma in other visible text after the number
(`185 <small>(2019, laut Verband)</small>`) still counts.

`height_weight_combination_implausible` reports a height and a weight that
are plausible on their own, but not for the same person (`192` cm and `30`
kg): their body mass index is below 12 or above 50. If one of the values is
already reported as implausible by itself, the combination isn't checked.
The limits are wide on purpose, so a less obvious typo isn't reported (see
issue #196).

`infobox_braces_unbalanced` reports an infobox whose `{{` and `}}` don't
match up. The message says which of two cases it is and quotes the place:

* The infobox, or a template inside it, is never closed. Wikipedia then
  shows the raw wikitext instead of an infobox, so there is nothing else
  to check and this is the article's only finding.
* An extra `}}` ends the infobox too early. Parameters after it are lost
  and appear as text in the article. The other rules check what is left,
  so a lost parameter can cause further findings.

If this rule is disabled or suppressed as a whole, a never-closed infobox
doesn't count as clean: `--check` says it can't be checked and ends with
exit code `2`, and `--scan` leaves the article out and names it in a
warning.

`infobox_multiple` reports an article with more than one `{{Infobox
Leichtathlet}}`, e.g. a leftover from copying or merging. There is one
finding per article, however many infoboxes it has. Infoboxes inside an
HTML comment or `<nowiki>` and other infobox templates don't count.

`parameter_unknown` and `parameter_wrong_case` report parameters the
infobox silently ignores: a name it doesn't know (`medallien`, with a "Did
you mean" hint if a known name is very similar), or a known one in the
wrong letter case (`Status` instead of `status`; only `Medaillenspiegel`
starts with a capital letter). A value without a name (`| foo`) is reported
as such, under `parameter_unknown`. Parameters without a value are ignored.
The known names are those in the template's TemplateData, plus `ß`, a
display switch for Swiss articles that the template reads as well.

`parameter_duplicated` reports a parameter that is set more than once if a
value is lost that way: Wikipedia only uses the last one, even if it is
empty (`verein=SC Halle | verein=` shows no club at all). All other rules
read the last value too. Repeating the same value or an empty parameter is
harmless and not reported.

`medal_event_link_without_logo` reports a competition in `medaillen` whose
name is written as a link, although `Vorlage:Medaillen Sommersport` would
show it with a logo under its plain name:
`Wo=[[Leichtathletik-Afrikameisterschaften|Afrikameisterschaften]]` shows
no logo, `Wo=Leichtathletik-Afrikameisterschaften` does (and still links
the article). It is only reported if the text shown stays the same. The
message names each such value of the article and the plain name to use
instead. The names the template knows are read from its source on
Wikipedia, with one request per run, and only if an article has a linked
name. If that fails, a warning is printed and only this rule is skipped.

The `..._in_future` rules only report a date that lies entirely after
today, so the current year or month is never in the future. For `update`,
`karriereende`, `nationalkader` and medal years, tomorrow's date is
tolerated too, since it may just be a time-zone difference (so on 31
December, next year is). An announced `karriereende` is reported until
it has happened. A season (`2026/27`) only counts as future once both its
years are, and a `karriereende` naming several ends counts by its latest
one. Future medal years are left out of `medal_before_birth`,
`medal_implausibly_young` and `career_end_before_medal`, and a future
squad start out of `career_end_before_national_squad`, so one typo isn't
reported twice; medal years after 2099 are `medal_year_implausible`
instead. For the same reason, a future `karriereende` isn't compared with
the status (`career_end_despite_active`, `career_end_with_unknown_status`,
`career_end_despite_paused`): until that date, the athlete may well still
be active.

The date fields (`geburtstag`, `sterbedatum`, `karriereende`,
`nationalkader`, `update`) are read as described under
[Known Limitations](#known-limitations). A non-empty value that none of
the rules can read a date from is reported as `date_unparseable`, since
every date-based rule silently skips it (e.g. `update=Karriereende`,
`19. August` without a year, or a placeholder such as `?`, `unbekannt`,
`–` or `k. A.`). This is worded cautiously, since the value may just be
in a format the tool doesn't know yet. A value containing a date that
doesn't exist (`31. Februar 1995`, `31.02.2017`, `2020-13-45 (Halle)`,
`13.01.2017 (Stand 31. Februar 2017)`) is reported as `date_impossible`
instead, even if another date in it can be read (`31.02.2017 (Stand 1.
Mai 2017)`). Some forms are fine on purpose and not reported: an
approximate date (`um 1914`, `ca.1990`, `Sommer 2012`, `nach 2010`, `vor
2010`), a decade (`1990er`, `1990er Jahre`), and a valid numeric date
(`13.01.2017`). Each may be followed by a note or punctuation
(`13.01.2017.`, `13.01.2017, Halle`, `13.01.2017 (U20)`, `um 1914 (laut
Quelle)`), but not by a second date or a placeholder (`1.1.1990 oder
2.2.1991`, `13.01.2017 (Stand 2018)`, `Sommer 2012 oder 2013`, `1990er
?`), which is reported. A note counts as a second date if it holds a
year from 1800 to 2099 that isn't a distance, or a day and month; other
numbers (`10:00 Uhr`, `Seite 123`, `800 m`) are fine. An approximate date
may also be a span (`um 1914–1918`) or a decade (`ca. 1990er Jahre`), and its note, if in parentheses, may name
years (`ca. 1990 (laut Quelle 1992)`), but still no placeholder. All
date rules, these two checks and the exemptions read the same visible
text: a date inside a `<ref>`, a footnote template (`{{FN|...}}`,
`{{#tag:ref|...}}`, ...) or a comment, also nested (e.g.
`<small><ref>...</ref></small>`), is ignored, HTML tags around the value
don't hide it, and HTML entities are decoded (`um 1914&ndash;1918`,
`13.01.2017&#160;(Stand)`). So `1990<ref>Bericht vom 31. Juni
2005</ref>` is read as 1990 by every rule and reported by none, and
`<small>1995</small>` is read as 1995. For `nationalkader`, which the infobox
shows as "seit <value>", only its leading date counts, as for every rule
reading it: anything after it (`01.05.2010 {{GER}}`, `2010 (ab 31.
Februar 2013 ...)`) is context.

The former `missing_birthplace` rule was removed in v0.4: missing data
isn't a consistency error. `--disable-rule missing_birthplace` or a
`suppressions.json` entry naming it now stops the run with an error
saying `the rule 'missing_birthplace' was removed in v0.4 (missing data
isn't a consistency error)`; just delete it from your command or file.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TESTING -->
## Running Tests

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
```

The suite (`tests/test_parse.py`, `tests/test_rules.py`,
`tests/test_main.py`, `tests/test_report.py`, `tests/test_json_report.py`,
`tests/test_fetch.py`, `tests/test_throttle.py`, `tests/test_suppress.py`) uses real Infobox Leichtathlet snapshots
captured from live articles (`tests/fixtures/`) as well as
hand-crafted edge cases, but does not make any network calls itself
(all `fetch.py` calls are mocked). It's basic coverage -- organized so
every infobox field is exercised by at least one test rather than
every individual rule, and so every CLI flag (`--scan`, `--check`,
`--limit`, `--output`, `--no-cache`, `--overwrite-cache`, `--open`,
`--fail-on`, `--disable-rule`, `--include-suppressed`, `--json`) is
exercised at least once -- rather than an exhaustive suite. The JSON
document's complete layout is pinned by a snapshot
(`tests/fixtures/json_report_snapshot.json`), so an accidental change to
it fails a test. A test also guards that
every rule ID the rules can emit is listed in `rules.RULE_TITLES`, since
`--disable-rule` only accepts IDs from there, and in
`rules.CHECK_RULE_IDS`, which decides which checks a disabled or
suppressed rule lets the tool skip. Every test runs in its own
throwaway working directory, so a real `suppressions.json` never
affects the results. The `--fail-on` and `--disable-rule` exit codes
are additionally checked end-to-end by
running the CLI in a subprocess against a local draft file (as is
`--json -` producing exactly one JSON document on stdout), which needs
no network access either, and the shared request pacing is checked by
running several worker processes against one coordination file (using a
throwaway file, never the real one in the temp folder).

The same checks run automatically on GitHub Actions
(`.github/workflows/ci.yml`) for every push to `main` and every pull
request, on Python 3.11 through 3.15: `ruff format --check`, `ruff check`,
`mypy`, and the test suite, which fails if overall coverage drops below
80%. An additional Windows job on the newest Python installs the
dependencies with `WITH_EXTENSION=0`, just like step 3 of
[Installation](#installation), and with `PIP_NO_BINARY=mwparserfromhell`
so pip builds from source as it would on a Python version without
ready-made packages. This checks that the compiler-free install
documented there keeps working.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- TROUBLESHOOTING -->
## Troubleshooting

* **`'python' is not recognized ...`** (Windows) or **`command not
  found: python`** (macOS/Linux) — Python isn't installed, or wasn't
  added to your PATH. Reinstall from
  [python.org/downloads](https://www.python.org/downloads/) and, on
  Windows, tick "Add python.exe to PATH" on the first installer screen;
  on macOS/Linux, try `python3` instead of `python` in every command.
* **`'pip' is not recognized ...`** — use `python -m pip ...` instead of
  a bare `pip ...` command everywhere in this guide.
* **`ModuleNotFoundError: No module named 'requests'`** (or
  `mwparserfromhell`) — the dependency install step was skipped or
  failed silently; re-run
  `python -m pip install -r requirements.txt` from inside the project
  folder and check its output for errors.
* **"Microsoft Visual C++ 14.0 or greater is required"** or **"Failed
  building wheel for mwparserfromhell"** during install (Windows, usually
  a very new Python version) — nothing is wrong with your setup. Run
  `$env:WITH_EXTENSION = "0"` in PowerShell, then repeat the install
  command in the same window, as described in step 3 of
  [Installation](#installation).
* **`SSLCertVerificationError` / certificate errors** — usually caused by
  a corporate proxy or firewall intercepting HTTPS traffic (common on a
  work laptop). Ask your IT department, or try again on a private
  network/device.
* **`Article '...' not found or has no retrievable wikitext revision.`**
  — double-check the title's spelling and capitalization (only the first
  letter's case doesn't matter), or use the full
  article URL instead: `python main.py --check https://de.wikipedia.org/wiki/...`.
  Redirects (e.g. an athlete's former name, or a common misspelling) are
  not followed, so such a title ends in this message or in `No Infobox
  Leichtathlet embedding found`: use the article's current title, as
  shown at the top of the article after Wikipedia forwarded you there.
* **`The term 'Leichtathlet' is not recognized as the name of a cmdlet,
  function, script file, or operable program`** (PowerShell; on a German
  Windows: „Der Begriff „Leichtathlet“ wird nicht als Name eines Cmdlets
  … erkannt“), or, in cmd or bash, an article "not found" under a
  shortened title or a stray background job — the `--check` URL wasn't
  in quotes, so the shell treated `(...)` or `&` in it as part of a
  command and the tool never got the full URL. Put the URL in double
  quotes: `python main.py --check "https://de.wikipedia.org/wiki/..."`.
* **`'...' is not a German Wikipedia address`** — the URL you passed to
  `--check` points to another site, e.g. English Wikipedia
  (`en.wikipedia.org`). The tool only checks German Wikipedia articles:
  open the article on `de.wikipedia.org` and copy that address, or pass
  just the article title.
* **`'...' doesn't name an article`** — the URL is on German Wikipedia
  but isn't an article link (e.g. the main page). Open the article itself
  and copy its address from the browser's address bar.
* **`Warning: ignoring --limit ... (--scan only)`** — `--limit`,
  `--no-cache` and `--overwrite-cache` only work with `--scan`. To save
  a single check as an HTML report, use `--output PATH` or `--open`.
  To save machine-readable results, use `--json PATH` (see
  [Machine-Readable JSON Output](#machine-readable-json-output)).
* **The scan seems to hang** — a full `--scan` run fetches roughly 15,000
  articles at a deliberately throttled pace and can take several
  minutes, especially before `cache.json` is populated; this is expected.
  Run `python main.py --scan --limit 50` first to confirm the tool works
  before committing to a full scan. It's slower still while another run
  of the tool is active on the same computer, since all runs share one
  request budget (see
  [Running Several Scans at Once](#running-several-scans-at-once)).
* **`Wikipedia's servers are currently overloaded (maxlag)`** —
  Wikipedia asked the tool to back off repeatedly because its servers
  are under heavy load. Nothing is wrong on your side; wait a few
  minutes and run the same command again (already fetched articles are
  kept in `cache.json`).
* **`The suppressions file '...' is invalid: ...`** — `suppressions.json`
  was edited by hand and has a mistake, e.g. a missing comma or quote,
  or a misspelled rule ID. The message names the problem (and, for an
  entry, its number). Fix it in a text editor, or delete the file to
  start over (this brings back every suppressed finding). See
  [Suppressing False Positives](#suppressing-false-positives).
* **A suppressed finding came back** — someone edited one of the
  infobox fields the finding is about, so the suppression no longer
  applies (see [Suppressing False Positives](#suppressing-false-positives)).
  Check whether it's still a false positive, and suppress it again if so.
* **Something else / a rule looks wrong** — please
  [open an issue](https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues)
  with the command you ran and the full error message or article title.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- PROJECT STRUCTURE -->
## Project Structure

* `fetch.py` -- access to the MediaWiki API (article list, wikitext,
  categories, existence check for nation templates, discipline links and
  images, source of `Vorlage:Medaillen Sommersport`), with local caches
  for articles (including age tracking) and existing images; honors
  MediaWiki's `maxlag`
* `throttle.py` -- paces API requests across all runs on the same
  machine via a shared lock file, see
  [Running Several Scans at Once](#running-several-scans-at-once)
* `parse.py` -- extracts the infobox parameters and raw infobox calls
  from the wikitext
  (`mwparserfromhell`) and parses (possibly incomplete) date values
* `rules.py` -- the rule set
* `suppress.py` -- loads and matches the suppressions of known false
  positives in `suppressions.json`, see
  [Suppressing False Positives](#suppressing-false-positives)
* `report.py` -- generates the self-contained HTML report, including
  its controls for adding and removing suppressions
* `json_report.py` -- builds and writes the machine-readable JSON
  output (`--json`), see
  [Machine-Readable JSON Output](#machine-readable-json-output)
* `templates/` -- HTML templates used by `report.py` (`string.Template`,
  `$placeholder` syntax)
* `main.py` -- command-line entry point
* `version.py` -- the tool's version number (`--version`, report
  metadata, User-Agent)
* `tests/` -- automated test suite (pytest), see [Running Tests](#running-tests)
* `.github/workflows/ci.yml` -- GitHub Actions workflow running lint, type
  checks, and tests on every push and pull request

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- KNOWN LIMITATIONS -->
## Known Limitations

* Date recognition covers ISO dates (`YYYY-MM-DD`), German free-text dates
  including Austrian spellings (`12. März 1995`, `23. Jänner 1915`), month
  and year without a day (`Juni 2021`, `Ende Februar 2025`, read as the
  whole month), and plain years, also narrowed down (`Ende 2019`, read as
  the whole year) or as wikilinks (`[[12. März]] [[1995]]`). A month and
  year, a plain year and an ISO date with trailing text (`2020-05-12
  (Halle)`) only count at the start of the value. Numeric dates
  (`13.01.2017`), approximate dates (`um 1914`, `Sommer 2012`, `nach
  2010`), decades (`1990er`), abbreviated month names (`Jan. 2015`) and more exotic
  `{{DATUM|...}}` calls are not recognized -- in that case the affected
  rules are skipped for that article (no false positive, but also no
  check performed). Valid numeric dates, approximate dates and decades
  are not reported as `date_unparseable` either, since they are fine on purpose; other
  unrecognized values, placeholders like `?` included, are. Dates that
  don't exist in the calendar, such as `2020-13-45`, `31. Februar 1995`,
  `29. Februar 2023` or `31.02.2017`, are not read as a (bogus) date but
  reported as `date_impossible`. Dates are read from the visible text
  only: dates in `<ref>`s, footnote templates and comments are ignored,
  so a citation's date never counts as the field's date, but a date
  that is only given in a footnote isn't read either.
* `infobox_braces_unbalanced` only looks at the infobox: unbalanced braces
  elsewhere in the article aren't reported. For an infobox that is never
  closed it quotes the infobox's start, since the wikitext doesn't tell
  where the missing `}}` belongs. `--scan` gets its articles from
  Wikipedia's list of pages embedding the template, which an article with
  a never-closed infobox usually drops out of, so that case mostly shows
  up when checking a draft with `--check`.
* Only the first `{{Infobox Leichtathlet}}` of an article is checked. An
  article with several is reported as `infobox_multiple`, but errors in the
  further ones aren't. If any of them is never closed, only
  `infobox_braces_unbalanced` is reported until that is fixed.
* `nationalkader` is rendered as "seit <value>", so only the date or year
  at its very start is read as the squad start; trailing context is
  ignored (`2002 {{SVN}}`, the end year of `1955–1972`, the date in
  `1999 (ab 1. Januar 2013 für Deutschland)`).
  `career_end_before_national_squad` only compares years, so a career
  end in the squad's start year is never flagged, and a value without a
  leading date or year (`?`, `seit 2010`) is skipped.
* The `nation` field is checked both as a bare ISO-3166-1 code (`ETH`, the
  documented form) and as one or more flag template calls (`{{JAM}}`, the
  more common real-world form, including multiple codes for athletes who
  changed nationality). Values that are neither (plain text like
  "Philippinen" or a wikilink) are flagged as low-severity format
  deviations, not as broken. Template names are case-sensitive except for
  their first letter, so a code like `ger` or `{{ger}}` looks up the
  missing `Vorlage:Ger`: if the all-uppercase `Vorlage:GER` exists, it's
  reported as `nation_code_wrong_case` with the correct spelling, otherwise
  as `nation_code_unknown`. A bare code must be all uppercase or all
  lowercase to be checked at all; mixed case (`Ger`) is treated as plain
  text. A bare all-lowercase value only counts as a code if its uppercase
  template exists, so short lowercase words like `ohne` or `frei` stay
  low-severity format deviations rather than unknown codes. Parser
  functions and magic words (`{{lc:GER}}`, `{{#if:...}}`) aren't checked
  at all, since they aren't templates with a page of their own. Templates
  inside a `<ref>` or a footnote/citation template
  (`{{GER}}<ref>{{Internetquelle|...}}</ref>`) aren't nation codes and
  aren't looked up either, so a plain-text value with such a citation
  (`Kenia<ref>{{Internetquelle|...}}</ref>`) is a format deviation like
  any other. A bare code followed by a footnote (`KEN<ref>...</ref>`)
  is a format deviation, too: the infobox looks up the whole value,
  footnote included, so it can't show a flag for it. The message only
  names the footnote as the cause if the code's template is known to
  exist, so not if both `nation_code_unknown` and `nation_code_wrong_case`
  are disabled, which skips that lookup.
* The medal-year check reads the "Jahr Ort" argument of each
  `{{Medaillen Sommersport|...}}` call specifically (not the discipline text
  or link targets), to avoid picking up unrelated numbers that merely look
  like years. Only the first year of each entry counts, after dropping
  `<ref>` footnotes and comments, so e.g. a citation's access date is
  never read as a later medal. An entry's year is its first number
  from 1800 to 2099, wherever it stands (`2008 Peking` and the more
  common `Peking 2008` alike). Distances (`3000 m Hindernis`,
  `4×400 m`, `400-m-Hürden`, `2000 Metern`, `100 mH`, `880 yd`,
  `1500 Metres`), numbers grouped in thousands (`10.000`,
  `10&#160;000`), and digits that are only markup or footnotes (tag
  attributes like `style="color:#808080"`, HTML entities like `&#160;`,
  `<sup>` footnote markers, footnote/citation templates like
  `{{#tag:ref|...}}`, `{{FN|...}}` or `{{Internetquelle|...}}`, image
  sizes like `100px`, the `{{0}}` spacer template) are never read as a
  year; tags such as
  `<br />` and templates count as separators, so `2008<br />2012` reads
  as 2008. Only if an entry has no such year does its first other
  4-digit number count, as an implausible year (a typo like `2105` or
  `1799`), which is reported as `medal_year_implausible`; the other
  medal-year rules ignore that entry instead of comparing a likely typo
  with the birth date or career end. Numbers of 3 or 5+ digits (`205`,
  `20190`) are never reported, since they're too often something other
  than a typo'd year, and an entry without a 4-digit number (a place
  only, free text) is skipped. A future year up to 2099 is reported as
  `medal_year_in_future` instead. Since the first plausible
  year wins, a typo followed by another number from 1800 to 2099 in the
  same entry (`2105 Peking, 1900 ...`) isn't reported, and that later
  number is used as the year. Template arguments are read as text even
  if the template doesn't display them (e.g. the link target in
  `{{CAN|Olympische Sommerspiele 1976|2=1977 Montreal}}`), so a year
  there can be picked up. The same applies to `Medaillenspiegel` totals:
  a formatting template's color or sort-key argument comes before the
  number (`{{Farbe|grau|3}}`), so such a total is reported as
  `medal_total_not_a_number`, or that argument is read as the count
  (`{{SortKey|99|–}}` as 99).
* `medal_link_year_mismatch` compares the year in the link target of a
  medal's "Jahr Ort" value with the year shown, e.g.
  `[[Leichtathletik-Europameisterschaften 1980|Prag 1978]]`. The shown
  year is the one in the link's label or, if the label has none, the one
  next to the link (`[[... 1980|Prag]] 1978`), provided the entry has no
  other link. Only years from 1800 to 2099 count, and anything ambiguous
  is skipped: a link without a label, a year on one side only, several
  years or a season (`2004/05`, `2004–2005`) on either side. Footnotes,
  comments and image links are ignored, and so is a section anchor in the
  target, since its year needn't be the event's (`[[Universiade#Vorläufer-Veranstaltungen
  vor 1959|Paris 1957]]`). Links made by a flag template
  (`{{CAN|Olympische Sommerspiele 1976|2=1976 Montreal}}`) aren't
  checked, and neither is whether the place fits the event. For
  events known to have been postponed, both the official year and the one
  they were held in are accepted: the Olympic and Paralympic Games of 2020
  (`Tokio 2020` or `Tokio 2021`), the U.S. Olympic Trials of 2020 (held in
  2021), the U20 World Championships of 2020 (Nairobi, 2021), the Southeast
  Asian Games of 2021 (Hanoi, 2022), the World University Games of 2021
  (Chengdu, 2023) and the Asian Games of 2022 (Hangzhou, 2023). Any other postponed event shown with the year
  it was really held in is reported; it can be suppressed (see
  `suppressions.json`) or added to `_POSTPONED_EVENTS` in `parse.py`.
* Each `{{Medaillen Sommersport|...}}` medal takes exactly three values
  (color, year/place, discipline), as its documentation requires. An
  entry with only some of them, e.g. a truncated last entry (`Gold |
  Rom 1987` with no discipline) or an empty value (`Gold | Rom 1987 | `),
  is reported as `medal_entry_incomplete`. A group that is empty
  altogether (e.g. a stray trailing `|`) isn't. The values are counted
  in order, so a value left out in the middle of a call shifts every
  later medal by one and is usually reported at the call's last entry
  instead of where it's missing. A truncated last entry is also left
  out of the other medal rules, while an entry with an empty value
  still counts for them. Only the `medaillen` field is checked.
* `medal_event_link_without_logo` only reports a `Wo=` value that is
  exactly one link to a page whose title is a name with a logo in
  `Vorlage:Medaillen Sommersport`, and only if the plain name shows the
  same text as the link. Not reported, since there is no safe fix: a link
  whose text would change (`[[Olympische Spiele|Olympische
  Zwischenspiele]]` would become "Olympische Spiele"), a link to any other
  page (also if only the letter case differs, as the names are
  case-sensitive), a name the template shows without a logo either way, a
  value without a link, and a link with anything next to it, such as a logo
  added by hand or `{{MedaillenLand|...}}`. A few linked forms, such as
  `[[Olympische Spiele]]`, are known to the template and fine.
* `career_end_before_medal` compares `karriereende` with the most recent
  medal year regardless of the competition, so a medal from a masters/
  senior/veteran event won after the elite career ended triggers it as
  well; such findings can be suppressed (see `suppressions.json`). This
  rule and `career_end_before_national_squad` read a `karriereende`
  naming more than one year as its latest year, not its first: a season
  (`2004/05`, `1999/00`) as its second year, separate indoor/outdoor
  ends (`2004 (Halle), 2006 (Freiluft)`) as the later one, and a
  comeback (`2004 (Comeback 2008, endgültig 2012)`) as the final end.
  Years in `<ref>` footnotes, footnote templates and comments are
  ignored, and a line break (`<br />`) separates ends like a comma. Any other value
  with several years (e.g. `2008 bzw. 2014`, or a comeback without a
  final end) is skipped rather than guessed.
* The medal-count cross-check compares individual `medaillen` entries
  against the declared totals in `Medaillenspiegel` per competition (e.g.
  "Olympische Spiele", "Weltmeisterschaften"), matching each side's category
  label after normalizing away naming differences like a `Leichtathletik-`
  prefix or `EM`/`WM` abbreviations (see `parse.normalize_competition_name`).
  A competition listed on only one side is *not* reported as a mismatch --
  that's expected, since `Medaillenspiegel` is conventionally restricted to
  senior top-tier competitions while `medaillen` may additionally list
  junior/youth/indoor/university-level results that were never meant to be
  in the summary table. Only competitions confirmed on both sides are
  compared, so a remaining count mismatch is a much stronger signal than
  before and is kept at high severity. Totals that leave out the junior
  medals of a competition are accepted, too, if all three colors match that
  way: a medal counts as a junior one if its discipline names the age class
  (`U23-Team`, `Einzel Junioren`), which is common for cross-country
  championships. Each medal needs an entry of its own, so one entry for
  several medals (`100 und 200 m`) is reported, and so is a color with a
  footnote (`Bronze<ref>...</ref>`), which the template can't display
  correctly. Missing counts are treated as 0:
  `{{Medaillenspiegel|Olympische Spiele|1|0}}` declares one gold, no
  silver and no bronze. A call with only a category label and no counts
  is skipped because it may be unfinished. A declared total is read from the
  text a reader sees, so a `<ref>`, comment, link, `<small>`, HTML entity
  or `{{formatnum:...}}` (at any depth) around the number doesn't matter,
  and struck-out text (`<s>2</s> 3`, also `<del>`/`<strike>`) is ignored.
  Only the whole number at the start is used; an annotation after it
  (`3 (+1)`, `3*`) is ignored. A count whose visible text is only dashes
  (any Unicode dash or `−`, e.g. `-`, `–`, `&ndash;`, `''–''`,
  `{{nowrap|–}}`, `–<!-- keine -->`, `–<ref>…</ref>`) counts as 0. So
  does a count with no visible text (empty, `&nbsp;`, the `{{0}}` spacer,
  a lone `<ref>`), as the `Medaillenspiegel` template itself shows an
  empty count as 0 -- unless it holds a known "unknown" marker outside its
  refs: a `{{?}}`, `{{k.A.}}`/`{{kA}}` or `{{unbekannt}}` template, or a
  comment saying `?` or one of the date checks' placeholder words
  (`unbekannt`, `unbek.`, `k. A.`, `n. b.`). Any other comment
  (`<!-- Stand 2019 -->`) or invisible template (`{{nbsp}}`) still leaves
  an empty count, i.e. 0. A total that doesn't start with a number -- free
  text like `viele`, or such a placeholder -- is reported as
  `medal_total_not_a_number` (low) and that color of that competition is
  left out of the `medal_count_mismatch` comparison, so a placeholder
  never causes a high finding.
* The `disziplin` link check only applies to bare, unlinked values -- most
  articles with more than one discipline already hand-write their own
  wikilinks, which the template doesn't touch. Like Wikipedia, it ignores
  the case of the first letter (`weitsprung` links to `Weitsprung`); any
  other case difference (`100-meter-Lauf`) is reported as
  `discipline_link_unknown`, without a suggested spelling. A footnote
  after the value is left out of the lookup and, if the article exists,
  reported as the reason for the missing link.
* The other status rules don't read a status with a footnote
  (`v<ref>...</ref>`) as its code; only `invalid_status_code` explains it.
* `image_missing` checks the `bild` field, given as a file name
  (`Foo.jpg`), with a namespace (`Datei:Foo.jpg`, also `File:`, `Bild:` or
  `Image:`) or as one or more image links (`[[Datei:Foo.jpg|240px]]`). Like
  Wikipedia, it accepts files from Wikimedia Commons as well as local ones,
  and follows the redirect a renamed file leaves behind. Anything else is
  skipped: templates, image links inside another tag, text without a file
  extension, web addresses, and file names Wikipedia rejects as invalid.
  `--scan` trusts an image it has found for 30 days (see `image_cache.json`
  under [Usage](#usage)), so a recently deleted image may be noticed up to
  30 days late; `--check` always looks it up.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- RULE VALIDATION -->
## Rule Validation

New or changed detection logic is spot-checked against a live sample of real
Wikipedia articles before being considered done, in addition to the unit test
suite -- this catches cases the hand-crafted tests didn't anticipate, and
confirms a rule doesn't produce a wave of false positives on the messy,
inconsistently-formatted real corpus. Method: run `python main.py --scan
--limit N` against the live template-embedding list (no synthetic data),
review the resulting findings by `rule_id` for plausibility, and, for
date-related changes, spot-check the raw wikitext of any field where
`parse.parse_date`/`date_range` silently returns `None`.

**`date_range`'s plausibility window (issue #23):** `date_range` used to
reject any year outside `[1850, 2100]` before a value ever reached a rule --
which silently disabled the future-date/comparison rules for exactly the
implausible values (e.g. a transposed-digit typo like `2233` for `2023`)
they exist to catch. Validated against a live sample of 500 articles
(`python main.py --scan --limit 500`): 102/500 articles flagged, 124
findings total (0 very high, 65 high, 5 medium, 54 low), dominated by
`missing_birthplace`, `update_outdated`, `medal_count_mismatch`, and
`death_date_with_non_deceased_status` (31 real occurrences) -- none of
which regressed after removing the window. (`missing_birthplace` has
since been removed in v0.4, see [Severity Levels](#severity-levels).) No article in this particular
sample happened to contain the specific out-of-range-year typo the issue
describes (expected: it's a rare data-entry mistake, not a common pattern),
so the fix itself is exercised directly by the regression tests in
`tests/test_parse.py`/`tests/test_rules.py` instead.

**Similar-bug audit, same live sample:** re-parsing all 500 articles' date
fields directly (bypassing the rules, to see what `parse_date` silently
gives up on) surfaced two more real, previously-silent gaps, both fixed
alongside #23:
* `extract_medal_years`'s year regex only matched years spelled
  18xx/19xx/20xx, so a typo'd medal year outside that range was never
  extracted and `check_medal_year_before_birth` could never fire for it.
  (Since issue #24, such a year is reported as `medal_year_implausible`
  instead.)
* `parse.MONTHS` didn't recognize the Austrian German month names
  "Jänner"/"Feber" (January/February) -- e.g. Herma Bauma's
  `geburtstag = 23. Jänner 1915` failed to parse at all, silently disabling
  every date-based rule for that article.

**`date_unparseable`/`date_impossible` (issue #39):** validated against
1,473 cached articles. Of their non-empty date fields, 24 couldn't be
read before month-and-year parsing was added; 11 of them were month and
year without a day (`Juni 2021`, `Ende Februar 2025`), which now parse
without any new finding from the other rules. Of the remaining 13, 7 are
reported (`?` four times, `update=Karriereende` twice, `update=19.
August` without a year). Not reported: `um 1914` (1) and valid numeric
dates like `13.01.2017` (5, all in `update`). No impossible calendar date occurred
in the sample, so `date_impossible` is covered by the tests only. The
follow-up review fixes (narrowed-down years, more approximate forms,
stricter numeric dates, leading ISO dates with trailing text) changed
neither a parsed date nor a finding in the same sample. Reading every
date from the visible text (issue #141) didn't change a parsed date or
a finding there either: apart from wikilinks, which were already
resolved, only seven date values carry markup (a trailing `<ref ...
/>`, `<small>` or `&nbsp;`), and all of them were already read
correctly.

**`career_end_in_future`/`national_squad_in_future`/`medal_year_in_future`
(issue #139):** validated against the same 1,473 cached articles (427
with a `karriereende`, 23 with a `nationalkader`, 1,237 with
`medaillen`). None is reported as of 22 December 2026, and no other
rule's findings changed. As the sample holds no real error of this kind,
the rules were also run as if on 30 December 2025: they report exactly
the 22 articles with a medal from 2026.

**`medal_link_year_mismatch` (issue #138):** validated against the same
1,473 cached articles. In their 8,226 medal entries, 6,747 links have
one clear year both in the target and in the text shown; 25 of them (in
25 articles) differ and are reported. All 25 were reviewed by hand and
are genuine mismatches, e.g. `[[Olympische Sommerspiele
1912/Leichtathletik|Stockholm 2012]]`. The review led to ignoring
section anchors (one false positive) and to not reading an event's
subpage (`... 1978/4 × 100 m der Frauen`) as a season. Postponed events
are shown with their official year in all medal entries of the sample
(`Tokio 2020`, `Hangzhou 2022`); the exceptions for `Tokio
2021` and `Hangzhou 2023` are a precaution and change none of the 25
findings. A scan of all 15,471 articles on 27 December 2026 reported 126
entries, all reviewed by hand. 21 of them were correct entries for three
more postponed events (Chengdu 2023, Nairobi 2021, Eugene 2021), which are
accepted since issue #184; the other 105 are still reported.

**`medal_entry_incomplete` (issue #25):** validated against the same
1,473 cached articles, with 3,466 `{{Medaillen Sommersport}}` calls in
their `medaillen` fields. All but one have a multiple of three values,
and no call numbers its values with gaps. Two entries are reported,
both genuinely incomplete: a truncated last entry (`Bronze | Medellín
2010`) and an empty discipline (`Gold | 2010 Bergen | `). Legitimate
forms such as `Kopf=`, a struck-through medal (`<s>Gold</s>`), a
placing instead of a color (`Platz 5`) or a `|` inside a link aren't
reported.

**Junior medals in `medal_count_mismatch` (issue #183):** validated
against all 15,471 articles on 27 December 2026. Of the 776
findings, 38 (in 38 articles) were totals that leave out the U20 and U23
medals, nearly all of cross-country championships. They are no longer
reported, and no other finding changed.

**`parameter_unknown`/`parameter_wrong_case` (issue #36):** validated
against the same 1,473 cached articles (the first ones the API lists, not
a random sample) in December 2026. No article is reported: every
parameter with a value has a known name in the right letter case. The
rules are therefore a safety net, mainly for new drafts, and are covered
by the tests only.

**`status_code_wrong_case` (issue #160):** validated against
1,476 cached articles (the first ones the API lists, not a random sample)
in December 2026. No article is reported, so this rule is a safety net,
too, and is covered by the tests only. That `A` is shown as is was checked
by rendering it with the live `Vorlage:Status Sportler`.

**Footnotes in `status`, `nation` and `disziplin` (issue #156):** validated
against 1,476 cached articles (the first ones the API lists, not a random
sample) in December 2026. None has a footnote in one of these fields, and no
finding changed, so this is covered by the tests only. That the footnote
breaks the lookup was checked by rendering all three fields with the live
template.

**`infobox_braces_unbalanced` (issue #100):** validated against the same
1,473 cached articles (the first ones the API lists, not a random sample)
in December 2026. No article is reported, so this rule is a safety net,
too, and is covered by the tests only. What Wikipedia shows in the two
cases was checked by rendering examples with the live template.

**`infobox_multiple` (issue #101):** validated against the 1,476
articles cached by then (the first ones the API lists, not a random
sample) in December 2026. Each has exactly one infobox, so no article is
reported: this rule is a safety net as well, covered by the tests only.

**`height_weight_combination_implausible` (issue #194):** validated against
all 15,471 articles on 27 December 2026. Of the 5,929
articles with a plausible height and weight, four are reported, with a body
mass index of 8, 55, 64 and 65. The others range from 13.5 to 46.9.

**`parameter_duplicated` (issue #102):** validated against the same 1,473
cached articles (the first ones the API lists, not a random sample) in
December 2026. No article is reported, so this rule is a safety net as
well, covered by the tests only.

**`medal_event_link_without_logo` (issue #31):** validated against the same
1,473 cached articles (the first ones the API lists, not a random sample)
in December 2026, with the live source of `Vorlage:Medaillen Sommersport`
(556 names, 390 of them with a logo). 126 values in 85 articles are
reported, most often links to the European (34) and World Championships
(32). Another 28 values link a name with a logo, too, but aren't reported,
since the text shown would change: mostly to the current name of a
competition (`Junioreneuropameisterschaften` to
"U20-Europameisterschaften"), sometimes to a wrong one
(`DDR-Meisterschaften` to "Deutsche Meisterschaften").

**`image_missing` (issue #38):** validated against the same 1,473 cached
articles (the first ones the API lists, not a random sample) in December
2026. 797 of them have a `bild`, naming 796 distinct files. All of them
exist, all on Wikimedia Commons, so no article is reported. This also
confirms that files on Commons aren't mistaken for missing ones, although
the API marks them as `missing` on German Wikipedia.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- CONTRIBUTING -->
## Contributing

Contributions are what make the open source community such an amazing place
to learn, inspire, and create. Any contributions you make are **greatly
appreciated**.

If you have a suggestion that would make this better, please fork the repo
and create a pull request. You can also simply open an issue with the tag
"enhancement". Each rule in [`rules.py`](rules.py) is a short, independent
function and can be extended or adjusted without affecting the others.
Don't forget to give the project a star! Thanks again!

1. Fork the Project
2. Create your Feature Branch (`git checkout -b feature/AmazingFeature`)
3. Commit your Changes (`git commit -m 'Add some AmazingFeature'`)
4. Push to the Branch (`git push origin feature/AmazingFeature`)
5. Open a Pull Request

<p align="right">(<a href="#readme-top">back to top</a>)</p>

### Top contributors:

<a href="https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=cmh-germany/WikipediaInfoboxConsistencyChecker" alt="contrib.rocks image" />
</a>



<!-- LICENSE -->
## License

Distributed under the GNU General Public License v3.0. See [`LICENSE`](LICENSE) for more information.

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- CONTACT -->
## Contact

Project Link: [https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker](https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker)

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- ACKNOWLEDGMENTS -->
## Acknowledgments

* [Best-README-Template](https://github.com/othneildrew/Best-README-Template) -- this README is based on it
* [Claude](https://claude.com) (Anthropic) -- AI coding assistant used in developing this project, see [AI Assistance Disclaimer](#ai-assistance-disclaimer)
* [MediaWiki Action API](https://www.mediawiki.org/wiki/API:Main_page)
* [mwparserfromhell](https://github.com/earwig/mwparserfromhell)
* [Vorlage:Infobox Leichtathlet](https://de.wikipedia.org/wiki/Vorlage:Infobox_Leichtathlet) documentation

<p align="right">(<a href="#readme-top">back to top</a>)</p>



<!-- MARKDOWN LINKS & IMAGES -->
[contributors-shield]: https://img.shields.io/github/contributors/cmh-germany/WikipediaInfoboxConsistencyChecker.svg?style=for-the-badge
[contributors-url]: https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/graphs/contributors
[forks-shield]: https://img.shields.io/github/forks/cmh-germany/WikipediaInfoboxConsistencyChecker.svg?style=for-the-badge
[forks-url]: https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/network/members
[stars-shield]: https://img.shields.io/github/stars/cmh-germany/WikipediaInfoboxConsistencyChecker.svg?style=for-the-badge
[stars-url]: https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/stargazers
[issues-shield]: https://img.shields.io/github/issues/cmh-germany/WikipediaInfoboxConsistencyChecker.svg?style=for-the-badge
[issues-url]: https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/issues
[license-shield]: https://img.shields.io/github/license/cmh-germany/WikipediaInfoboxConsistencyChecker.svg?style=for-the-badge
[license-url]: https://github.com/cmh-germany/WikipediaInfoboxConsistencyChecker/blob/main/LICENSE
[python-shield]: https://img.shields.io/badge/python-3.11%2B-blue.svg?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[python-badge]: https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white
[requests-badge]: https://img.shields.io/badge/Requests-000000?style=for-the-badge&logoColor=white
[requests-url]: https://requests.readthedocs.io/
[mwparserfromhell-badge]: https://img.shields.io/badge/mwparserfromhell-2E86AB?style=for-the-badge&logoColor=white
[mwparserfromhell-url]: https://github.com/earwig/mwparserfromhell
[mediawiki-badge]: https://img.shields.io/badge/MediaWiki%20API-000000?style=for-the-badge&logo=mediawiki&logoColor=white
[mediawiki-url]: https://www.mediawiki.org/wiki/API:Main_page
