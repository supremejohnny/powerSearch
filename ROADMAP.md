# Roadmap

## Overview

This roadmap starts from the current Amazon PriceCheck V1 and prepares the next two product directions:

1. Tavily-assisted page discovery
2. `--graph` analysis output

The goal is to expand capability without breaking the current rule-first extraction core.

## Stage 0: Current Baseline

Status: done

What exists now:

- CLI extractor for one URL
- support for `amazon.com` and `amazon.ca`
- support for search pages, Best Sellers pages, and product detail pages
- `requests` primary fetch
- `Playwright` fallback
- optional OpenAI fallback
- `--output` file export

Deliverable already achieved:

- stable structured JSON output for supported page families

## Stage 1: Internal Cleanup And Stability

Status: next

Goal:

- make the current extractor easier to extend before adding new features

Planned work:

- separate fetch, classify, extract, validate, and output code paths more clearly
- define one internal normalized product object for all page families
- add a few saved sample payloads for repeatable regression testing
- document current known Amazon edge cases in one place

Success criteria:

- future site integrations do not require rewriting the Amazon logic
- adding one new extractor path is local and predictable

## Stage 2: Tavily Discovery Layer

Status: planned

Goal:

- allow the tool to discover suitable pages from a query instead of requiring only direct URLs

Planned first version:

- add a Tavily-backed discovery mode for search queries
- use Tavily to return a ranked list of candidate URLs
- filter Tavily results to shopping/product/list pages
- score URLs by domain, snippet quality, price presence, and likely page family
- pass accepted URLs into the existing extractor pipeline

Likely CLI shape:

- `python main.py --query "amazon gaming keyboards"`
- or a separate discovery parameter such as `--discover`

Planned extraction behavior:

- Tavily finds candidate pages
- extractor fetches those pages
- extractor emits the same normalized JSON schema as URL mode

Why Tavily fits:

- the response already contains `url`, `title`, `content`, `score`, and favicon
- snippet content can be used as a pre-filter before full page fetch
- Amazon Best Sellers pages are a strong example of high-value discovery targets

Important non-goals for Stage 2:

- Tavily will not be treated as final ground truth for price
- we will not rely only on Tavily snippet text for the final structured result

Success criteria:

- given a product query, the tool can discover at least a few high-value URLs automatically
- extracted results still come from the main parsing pipeline

## Stage 3: Multi-Source Search Mode

Status: planned

Goal:

- move from "Amazon-only by URL" to "query-driven product research"

Planned work:

- support multiple candidate domains returned by Tavily
- add domain ranking preferences
- add per-domain extractor routing
- support "best effort" extraction on unsupported domains with fallback labeling

Expected output additions:

- source domain per result
- query metadata
- discovery score or selection reason

Success criteria:

- one query can yield a cross-site comparable result set

## Stage 4: Graph And Analysis Mode

Status: planned

Goal:

- turn extracted JSON into usable visual analysis

Planned first graph set:

- price histogram
- top N cheapest products bar chart
- price vs rating scatter plot
- sponsored vs non-sponsored average price comparison
- ranking position vs price chart for list pages

Likely CLI shape:

- `python main.py "<url>" --graph`
- `python main.py "<url>" --graph price_histogram`
- `python main.py "<url>" --graph scatter_price_rating --output chart.png`

Planned output behavior:

- graph generation should consume already-extracted normalized data
- graph mode should work from fresh scraping output and later from saved JSON input

Likely output formats:

- PNG for simple sharing
- HTML for interactive charts in a later phase

Success criteria:

- one command can both extract and visualize
- charts are useful for quick pricing comparisons, not just decorative

## Stage 5: Data Reuse And Historical Analysis

Status: later

Goal:

- make results reusable across runs

Planned work:

- save normalized extraction snapshots
- compare runs over time
- support historical price trend charts
- add lightweight caching for discovery and fetch stages

Value:

- turns the tool from one-shot scraper into a small analysis system

## Suggested Priority Order

Recommended order:

1. Stage 1 internal cleanup
2. Stage 2 Tavily discovery layer
3. Stage 4 graph mode for current Amazon data
4. Stage 3 multi-source search mode
5. Stage 5 historical analysis

Reasoning:

- cleanup reduces future change cost
- Tavily unlocks the "find good pages automatically" workflow
- graph mode adds visible user value quickly
- multi-source search should come after discovery and normalization are stable

## Risks To Watch

- Tavily may return pages that look relevant but are weak extraction targets
- discovery quality and extraction quality are different problems and should stay separated
- cross-site normalization will be harder than Amazon-only extraction
- graph mode can become noisy if input data quality is not validated first
- LLM fallback cost can grow if it is used too early in the pipeline

## Near-Term Next Milestones

The next practical milestones are:

- define the exact Tavily query mode and output contract
- decide the `--graph` parameter shape
- decide whether graph generation reads live scrape output, saved JSON, or both
- choose the first chart library and output format
- add sample fixtures for Tavily response handling
