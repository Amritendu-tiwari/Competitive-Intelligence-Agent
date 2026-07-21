<<<<<<< HEAD
# Competitive Intelligence Agent

An agent that takes a target company + a seed list of competitors and produces
a grounded competitive brief: what people actually say about each company
across public sources, where the target has visible gaps vs. competitors,
and which pain points recur across the whole product category rather than
just one vendor.

Every claim and pain point in the output is traceable to a verbatim quote
from a real source document. Nothing is invented -- see "Grounding" below.

## Quick start

### Option A: Web UI (easiest way to try it)

```bash
pip install -r requirements.txt
python app.py
```

Open `http://localhost:5000`. Type a company name (a one-line description
helps auto-discovery find better matches), leave "Known competitors" blank,
and hit **Open Investigation**. The agent searches the web for real
competitors, ingests public discussion about all of them, and streams the
step-by-step log live while it works. When it finishes you get the brief
rendered in-page (Brief / Claims / Pain Points tabs) plus download links
for `competitive_brief.md` and `evidence.json`. You can also type your own
comma-separated competitor list instead of auto-discovering.

### Option B: CLI

```bash
pip install -r requirements.txt

# Just a company name -- auto-discovers competitors via web search:
python run.py --company "Linear" --description "Issue tracking for software teams"

# Or supply your own seed list via an input JSON:
python run.py --input sample_input.json --output output/
```

This writes `output/competitive_brief.md` and `output/evidence.json`. A
sample run against `sample_input.json` (Notion vs. Obsidian/Coda/Evernote)
is already included in `output/` so you can see the shape of the output
without running anything.

Optional: set `ANTHROPIC_API_KEY` (copy `.env.example` to `.env` and export
it, or `export ANTHROPIC_API_KEY=sk-...`) to use Claude for claim extraction
*and* competitor discovery instead of the built-in heuristics. The pipeline
works fully without it -- no external API is required to run this end to end.

CLI flags:
- `--company "Name"` : target company name -- triggers auto-discovery of
  competitors via web search (use with `--description`/`--domain` for
  better discovery results)
- `--input <path>` : input JSON with a pre-supplied seed competitor list
  (see shape below) -- alternative to `--company`
- `--max-competitors <n>` : cap on auto-discovered competitors (default 5)
- `--output <dir>` : output directory (default `output/`)
- `--no-cache` : disable the on-disk fetch cache (see "Caching")
- `--no-discover` : don't auto-discover competitors even if none are supplied
- `--quiet` : suppress step-by-step console logging

### Input shape (for `--input`)

```json
{
  "target": {"name": "Notion", "domain": "notion.so", "description": "..."},
  "competitors": [
    {"name": "Obsidian", "domain": "obsidian.md", "description": "..."},
    {"name": "Coda", "domain": "coda.io", "description": "..."}
  ]
}
```

## Architecture / how each step works

```
run.py
 ├─ src/intake.py            Step 1: Competitor Intake
 ├─ src/sources/             Step 2: Multi-Platform Data Ingestion
 │   ├─ base.py                pluggable Source interface
 │   ├─ reddit_source.py       Reddit public search.json (no auth)
 │   └─ web_search_source.py   DuckDuckGo HTML search -> news/reviews/LinkedIn
 ├─ src/dedup.py              document-level de-duplication
 ├─ src/analysis/
 │   ├─ claim_extraction.py   grounded claim extraction (LLM or heuristic)
 │   ├─ clustering.py         TF-IDF clustering shared by comparison + pain points
 │   ├─ comparison.py         Step 3: Comparative Analysis
 │   └─ pain_points.py        Step 4: Pain Point & Domain Gap Extraction
 └─ src/report/generate.py    Step 5: competitive_brief.md + evidence.json
```

### Step 0 (optional) -- Competitor Auto-Discovery (`src/discovery.py`)

Runs before Step 1 whenever no seed competitor list is supplied (via
`--company` on the CLI, or leaving "Known competitors" blank in the web
UI). No seed list required -- just the target company's name (and
ideally a one-line description, which sharpens the search queries).

**Heuristic mode (default, no API key)** uses a **cross-document
frequency** approach rather than parsing any single page: it runs a few
searches (`"<company> alternatives"`, `"<company> vs"`, `"<company>
competitors"`), fetches the full text of several independently-written
result pages, extracts Title-Case candidate phrases from each, and keeps
only names that show up in **2 or more separate documents**. This is
what actually filters noise -- a stray capitalized phrase from one
article's boilerplate ("Table of Contents", "Get Started") essentially
never repeats verbatim across multiple independently-written articles,
but a real competitor's product name reliably does. An earlier version of
this tried single-page regex extraction and a domain-name heuristic;
both were far noisier (see commit history / the "improvement" note below
if you're curious why cross-document corroboration won out).

**LLM mode** (`ANTHROPIC_API_KEY` set) sends the same aggregated search
snippets to Claude and asks for a clean, deduplicated JSON list instead --
generally cleaner than the heuristic, especially for less-common products.

Either way, discovered names are **not** trusted blindly -- they're fed
straight into the same `intake.validate_and_dedup()` from Step 1, so a
discovered "competitor" that turns out to be the target itself under a
different name, or a duplicate, gets caught exactly like a hand-typed
seed list would.

### Web UI (`app.py` + `templates/index.html`)

A thin Flask wrapper around `src/pipeline.py` -- the exact same pipeline
`run.py` calls, just triggered from a browser instead of a terminal, with
the step-by-step log streamed live via polling (`POST /api/run` kicks off
a background thread and returns a job id; the page polls
`GET /api/status/<job_id>` every ~900ms and appends new log lines as they
arrive, then renders the finished brief). See "Running the web UI" above.

Results render as a dashboard with six tabs, all built from data the
pipeline already computed (nothing re-derived in the browser):
- **Landscape** -- a table of every accepted competitor (name, domain,
  description, target/competitor role), from `competitors_table`.
- **Feature Matrix** -- a topic x company grid (✓ / Limited / ✕ / —),
  from `src/analysis/feature_matrix.py` (see below).
- **Breakdown** -- per-competitor Strengths / Weaknesses / Gaps / Our
  Advantages (switchable by a sub-tab per competitor), plus the pain
  point clusters with an expandable "show supporting quotes" toggle, from
  `build_competitor_breakdown()`.
- **Opportunities** -- two checklists: competitor weaknesses reframed as
  opportunities, and feature gaps reframed as action items, from
  `build_opportunity_checklist()`.
- **Full Brief** -- the same `competitive_brief.md` narrative as the CLI
  produces.
- **Raw Evidence** -- every individual claim, one card per claim, for
  anyone who wants to audit the underlying data directly.

### Feature Comparison Matrix (`src/analysis/feature_matrix.py`)

The rest of the pipeline organizes claims as `(company, dimension) ->
[claims]`, which is naturally per-company. A matrix view needs the
opposite axis: a fixed set of feature *topics* shared across companies.
Since this tool works across arbitrary company domains (not just one
hardcoded feature list), the topics are discovered from the data itself:
claims in the `features`/`ux` dimensions are clustered **across all
companies together** (same clustering approach as pain point mining),
and each resulting cluster becomes one matrix row. Each `(topic,
company)` cell is then scored:
- **✓ (yes)** -- that company has a positive or neutral claim in this topic
- **Limited** -- a hedge word (e.g. "limited", "basic", "partial") or a
  mix of positive and negative claims in this topic
- **✕ (no)** -- that company has a negative claim indicating absence/weakness
- **— (unknown)** -- no claim at all for that company in this topic
  (deliberately distinct from "no" -- absence of public discussion isn't
  evidence the feature doesn't exist)

### Step 2b (fallback) -- Model-Knowledge Fallback (`src/analysis/llm_fallback.py`)

If Step 2 comes back with **zero documents at all** (e.g. your network
blocks Reddit and DuckDuckGo outright -- see "Troubleshooting network
issues" below), the pipeline doesn't just return an empty brief. If
`ANTHROPIC_API_KEY` is set, it asks Claude directly for claims about the
target and its competitors, based on training knowledge rather than live
sources. The same fallback exists for competitor discovery
(`src/discovery.py`'s `_pure_knowledge_discover`) so a fully-blocked
network doesn't leave you with zero competitors either.

This is a deliberate last resort, not a silent substitute for real
evidence -- every claim it produces is tagged `platform="model_knowledge"`
with no `source_url`, so it's structurally distinct from grounded claims
everywhere downstream (the brief shows *"(from Claude's general
knowledge)"* instead of a quote+link; the web UI shows an amber warning
badge instead of a source link; `evidence.json` has `platform:
"model_knowledge"` and `source_url: ""` so any code consuming it can
filter these out if it only wants verified evidence). The brief also
carries a one-line note at the top explaining what happened, and the
usual "Ingestion Skips" appendix (which reads like a wall of errors) is
suppressed in favor of that single calm note -- you get a filled-in
report, not a page of failure messages, but the report is still honest
about which parts are and aren't backed by real citations.

If no API key is set, or the fallback call also fails (e.g.
`api.anthropic.com` is blocked too), this returns nothing extra and the
pipeline proceeds with a sparse/empty brief exactly as before -- it never
raises and never fabricates a workaround.

### Step 1 -- Competitor Intake (`src/intake.py`)

Given the target + a seed list, each candidate competitor is:
1. Rejected if it's the target itself -- checked three ways: exact name
   match, a "core name" match (see below), and fuzzy string similarity
   (`difflib.SequenceMatcher` > 0.95), so "Notion", "notion.so Inc", and
   "Notion Inc." all collapse to the same entity.
2. Rejected if it's a duplicate of a competitor already accepted, using
   the same core-name + fuzzy-similarity check.
3. Otherwise accepted, with `{name, domain, description}` stored as
   metadata on a `Competitor` object.

"Core name" normalization (`_core_name` in `intake.py`) tokenizes the name
and drops corporate-suffix and domain-TLD-style tokens (inc, llc, corp,
co, com, io, so, ai, ...) before comparing -- this is what catches
"notion.so Inc" as a duplicate of "Notion" even though a naive string
match wouldn't.

Rejected competitors are **kept in the output with a reason**, not
silently dropped, so the brief can show what was screened out and why
(see the "Skipped from seed list" section of `competitive_brief.md`).

### Step 2 -- Multi-Platform Data Ingestion (`src/sources/`)

Each source implements one method, `fetch(company, context_terms) -> (docs, skips)`,
and is never allowed to raise -- every failure mode becomes a `SkippedSource`
instead of an exception. This is what makes the source layer pluggable:
adding G2, Hacker News, or a company's own blog is "write a class with a
`fetch()` method," nothing else in the pipeline needs to change.

**Reddit** (`reddit_source.py`): hits `https://www.reddit.com/search.json?q=<company>`
directly -- the same JSON representation your browser gets, no API key or
OAuth needed. Handles: HTTP 403 (blocked) and 429 (rate-limited, retried
once with backoff, then skipped) as explicit skip reasons; a non-JSON
response (Reddit's block/interstitial pages) as `blocked`; and zero
results as `empty`. **In this environment, Reddit's endpoint was actually
blocked at the network/sandbox egress-policy level during development** --
which turned out to be a convenient real demonstration of this exact
failure path: see the "Ingestion Skips" appendix in the generated brief.
On a machine with normal internet access this returns real post titles +
selftext.

**Web search** (`web_search_source.py`): queries DuckDuckGo's HTML endpoint
(`html.duckduckgo.com/html/`, no key required) for `"<company> review
pricing features"`, then attempts to fetch and extract the full text of
each result page. If a page can't be fetched (blocked, 404, non-HTML,
timeout), it falls back to the search snippet DuckDuckGo already gave us
rather than dropping that result -- logged as a skip either way so it's
visible in the report.

Both sources de-duplicate their own output via `dedup_documents()`
(`src/dedup.py`): exact matches by a stable `doc_id`, plus a near-duplicate
text-similarity check (only within the same company+platform pair --
the same phrase appearing on *two different* platforms is corroborating
evidence, not a duplicate, so it's deliberately not merged at this stage).

### Step 3/4 shared input -- Grounded Claim Extraction (`src/analysis/claim_extraction.py`)

See "Grounding" below -- this is the step that turns raw text into
`Claim(company, dimension, statement, quote, source_url, platform, stance)`
objects, which both the comparison step and the pain-point step consume.

### Step 3 -- Comparative Analysis (`src/analysis/comparison.py`)

Claims are grouped by `(company, dimension)`, then near-duplicate claims
within that bucket are clustered (TF-IDF + cosine similarity,
`clustering.py`) so the same complaint said three different ways doesn't
show up three times. **Clustering is stance-aware**: positive and negative
claims about the same thing are clustered and reported separately, never
merged into one verdict (see "Conflicting opinions" below).

Gaps are surfaced in both directions per dimension: if a competitor has
claims in a dimension (say, "ux") and the target has none there, that's a
`target_gap`; if the target has claims where a competitor has none,
that's a `competitor_gap`. This is a proxy for "does X publicly discuss Y"
-- see Limitations.

### Step 4 -- Pain Point & Domain Gap Extraction (`src/analysis/pain_points.py`)

Takes every claim with `stance == "negative"` across **all** companies
(ignoring company boundaries this time) and clusters them the same way.
A cluster becomes `is_domain_wide = True` once it's tied to 2+ distinct
companies -- i.e. the same unmet need/complaint keeps coming up regardless
of which product people are talking about. A cluster tied to one company
only is reported as a company-specific weakness instead.

### Step 5 -- Report Generation (`src/report/generate.py`)

Pure formatting over the data structures already built above --
`competitive_brief.md` (sectioned: overview, landscape, comparison, gaps,
domain pain points, opportunities, ingestion-skip appendix) and
`evidence.json` (every claim and pain point with its quote, source URL,
platform, and company tag(s), machine-readable for downstream use).

## How claims and pain points are grounded in source evidence

This is the core integrity guarantee of the system, enforced two different ways
depending on mode:

- **Heuristic mode (default, no API key)**: a source document is
  sentence-split, and a sentence is kept as a claim only if it contains
  dimension keywords (pricing/features/ux/support/positioning) and, in
  most cases, mentions the company. The claim's `quote` field **is** the
  matched sentence -- there is nothing to fabricate because the claim and
  its evidence are the same string by construction.

- **LLM mode (`ANTHROPIC_API_KEY` set)**: Claude is asked to extract
  claims from a document and return `{statement, quote, dimension, stance}`
  as strict JSON, with `quote` required to be verbatim. Critically, **we do
  not trust the model's claim that a quote is verbatim** -- every returned
  quote is checked in `_verify_quote()` against the actual source text
  (whitespace-normalized substring match) before being accepted. Any
  quote that doesn't literally appear in the source is silently dropped,
  not "cleaned up" or kept anyway. This means the grounding guarantee
  holds regardless of which mode produced the claim.

Pain points inherit this guarantee for free: they're built directly from
the same `Claim` objects (filtered to negative stance), so every pain
point's `quotes` list is a list of already-verified, already-grounded
claim quotes -- nothing new is invented at the clustering stage.

## How LinkedIn's access restrictions were handled

LinkedIn aggressively blocks unauthenticated scraping and its terms of
service prohibit it -- attempting to scrape LinkedIn company pages
directly would be both fragile (guaranteed to break/get blocked) and out
of bounds. Instead, `web_search_source.py` uses the substitution the spec
explicitly allows: **search-engine results that surface LinkedIn pages**.
When a DuckDuckGo result's domain is `linkedin.com`, the pipeline:
1. Never attempts to fetch the LinkedIn page itself.
2. Uses only the public search-result snippet DuckDuckGo already returned
   (which is itself just an index of already-public LinkedIn metadata).
3. Tags that document's platform as `linkedin_via_search` rather than
   `web_search`, so it's clearly distinguishable in `evidence.json` and
   the brief -- readers can see this evidence came from a search snippet
   about a LinkedIn page, not a scraped page.

This is covered by `test_web_search_never_scrapes_linkedin_directly` in
the test suite.

## Troubleshooting network issues

Some networks (corporate firewalls, some ISPs, certain regions) silently
block outbound connections to `reddit.com` and/or `duckduckgo.com`. Every
network call in this tool (Reddit search, DuckDuckGo search, page
fetches) uses a generous 25-second timeout and **retries once with a
backoff delay** before treating a slow/failed connection as unreachable
-- so a genuinely slow connection gets a real second chance rather than
being misdiagnosed as blocked after one quick failure. Only after that
retry also fails does it get logged as a skip (and potentially trigger
the model-knowledge fallback below).

If you see `blocked`/`unreachable`/`timed out` entries in the "Ingestion
Skips" appendix (or the whole brief comes back sparse), that's the
pipeline degrading gracefully, not a code bug. A quick way to confirm:
`curl -v --connect-timeout 10 https://html.duckduckgo.com/html/?q=test`
-- if that hangs and times out rather than returning a page, it's a
network-level block on your end.

Options, roughly easiest first:
1. **A VPN** (even a free one, e.g. Cloudflare WARP) routes around most
   ISP/network-level blocks with zero code changes.
2. **A proxy**, if you have one: set it in `src/proxy_config.py` (one
   line, `PROXY_URL = "http://host:port"`) or via the `HTTPS_PROXY`/
   `HTTP_PROXY` environment variables, which `requests` picks up
   automatically with no code change at all.
3. **`ANTHROPIC_API_KEY`** enables the model-knowledge fallback (see
   "Step 2b" above) -- if Reddit/DuckDuckGo are unreachable but
   `api.anthropic.com` isn't, you still get a filled-in brief instead of
   an empty one, clearly marked as coming from general knowledge rather
   than live sources.
4. **Run it somewhere else** -- Google Colab, GitHub Codespaces, or any
   machine/network that isn't subject to the same block.

## Limitation

Gap detection (Step 3) is presence/absence over *what happened to be
publicly discussed*, not a true feature audit. If nobody happened to write
a public review mentioning Competitor X's support quality, that shows up
as "no claims for X in support" and could get surfaced as a target gap
in the wrong direction, or simply as missing signal -- it does not mean X
actually lacks that capability. The brief and `evidence.json` should be
read as "what the public conversation reveals," not a verified capability
matrix.

## Improvement with more time

Two things, in priority order:

1. Ingest actual comment threads, not just Reddit post titles/selftext.
   `search.json` only returns the top-level post; the richest disagreement
   (and best "conflicting opinions" material) usually lives in the comments.
   Given more time I'd add a second Reddit call per relevant post
   (`https://www.reddit.com/comments/<id>.json`) to pull in top comments,
   which would meaningfully increase both claim volume and the domain-wide
   pain-point signal (right now, with a small sample, most negative-claim
   clusters end up company-specific simply because there isn't enough volume
   for the same complaint to independently surface for two different
   companies).

2. Auto-discovery's heuristic mode is solid but not perfect -- occasional
   generic words still slip past the stopword list and the 2-document
   corroboration threshold (e.g. a boilerplate phrase that happens to
   appear on two similarly-templated review sites). Given more time I'd
   add a lightweight second-pass filter: check whether each candidate name
   also appears as a distinct, resolvable domain (e.g. `<name>.com`/`.io`)
   before accepting it, which would catch most of the remaining noise
   without needing an LLM call.

## Tests

```bash
pip install -r requirements.txt   # includes pytest
python -m pytest tests/ -v
```

14 tests, all offline/mocked (no real network calls, deterministic):

- `tests/test_source_resilience.py` -- **required test 1**: Reddit 403
  (blocked), empty results, connection error (unreachable), and 429
  (rate-limited-then-skipped) all degrade to a `SkippedSource` instead of
  raising; web-search empty results, page-fetch failure falling back to
  the snippet, and the LinkedIn no-direct-scrape rule.
- `tests/test_dedup.py` -- **required test 2**: document-level dedup
  (exact `doc_id` and near-duplicate text within the same platform,
  while the same text on a *different* platform is correctly kept as
  corroborating evidence); claim-level dedup merging the same complaint
  worded differently across Reddit and a review site into one cluster
  with `duplicate_evidence` populated; intake-level exact/near-duplicate
  competitor rejection.
- `tests/test_conflicting_viewpoints.py` -- **required test 3**: a
  positive and a negative claim about the same company+dimension both
  survive grouping and the comparison matrix (not collapsed into one
  verdict); pain-point extraction only pulls the negative side without
  deleting or overwriting the positive claim elsewhere in the data.

## Stretch goals implemented

- **Auto-discovery of competitors from the company name alone**
  (`src/discovery.py`): no seed list required -- see "Step 0" above.
  Works via web search in both heuristic (no API key) and LLM
  (`ANTHROPIC_API_KEY`) modes.
- **Model-knowledge fallback** (`src/analysis/llm_fallback.py`,
  `src/discovery.py`'s `_pure_knowledge_discover`): when live sources are
  completely unreachable and an API key is set, produces a filled-in
  brief from Claude's own knowledge instead of an empty one -- clearly
  tagged as such throughout, never silently passed off as grounded
  evidence. See "Step 2b" and "Troubleshooting network issues" above.
- **A simple UI** (`app.py` + `templates/index.html`): a Flask web app to
  drive the whole pipeline from a browser instead of hand-writing input
  JSON -- see "Web UI" above.
- **Caching** (`src/cache.py`): a dumb, file-based JSON cache keyed by
  source+query, with a 24h TTL. Re-running the pipeline on the same
  input won't re-hit Reddit/DuckDuckGo. Disable with `--no-cache`.
- **Pluggable source layer** (`src/sources/base.py`): every source is a
  `Source` subclass with one `fetch()` method; `run.py` just holds a list
  of instantiated sources. Adding a new one doesn't touch intake,
  analysis, or reporting code.
- **Stance tagging** (a lightweight stand-in for confidence scoring):
  every claim carries `positive` / `negative` / `neutral`, which is what
  makes the "preserve conflicting opinions" requirement possible to
  implement at all, and doubles as a coarse confidence/valence signal in
  `evidence.json`.
- **Configurable via CLI flags** (`--company`, `--input`, `--output`,
  `--max-competitors`, `--no-cache`, `--no-discover`, `--quiet`);
  clustering threshold and per-source result limits are constructor
  parameters on `WebSearchSource` / `RedditSource` / `cluster_texts()`
  for easy tuning without touching pipeline logic.

Not implemented (out of scope for this pass): a rendered
visualization/chart -- `evidence.json` and the comparison `matrix`
structure are already shaped so a chart/matrix UI could be built directly
on top of them without re-processing anything.

## Project structure

```
competitive-intel-agent/
├── run.py                  CLI entrypoint
├── app.py                   web UI entrypoint (Flask)
├── templates/
│   └── index.html            web UI page
├── sample_input.json        sample company profile (Notion vs 3 competitors)
├── requirements.txt
├── .env.example
├── output/                  sample generated output (already run once)
│   ├── competitive_brief.md
│   └── evidence.json
├── cache/                   on-disk fetch cache (created on first run)
├── src/
│   ├── pipeline.py          core pipeline shared by run.py and app.py
│   ├── models.py
│   ├── intake.py
│   ├── discovery.py          competitor auto-discovery
│   ├── dedup.py
│   ├── cache.py
│   ├── proxy_config.py       one-line proxy override for blocked networks
│   ├── sources/
│   │   ├── base.py
│   │   ├── duckduckgo.py       shared DDG search/fetch helpers
│   │   ├── reddit_source.py
│   │   └── web_search_source.py
│   ├── analysis/
│   │   ├── claim_extraction.py
│   │   ├── clustering.py
│   │   ├── comparison.py
│   │   ├── pain_points.py
│   │   ├── feature_matrix.py   feature comparison matrix builder
│   │   └── llm_fallback.py     model-knowledge fallback when sources unreachable
│   └── report/
│       └── generate.py
└── tests/
    ├── test_source_resilience.py
    ├── test_dedup.py
    ├── test_conflicting_viewpoints.py
    ├── test_llm_fallback.py
    └── test_report_views.py
```
=======
# Competitive-Intelligence-Agent
>>>>>>> 3d9ab19f9ea5a0a82773ba54cdb63613f6707593
"# Competitive-Intelligence-Agent" 
