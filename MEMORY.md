# Project Memory

## Project Goal

Build a price extraction app for shopping/product pages, starting from Amazon pages, with a rule-first pipeline and optional LLM assistance.

The long-term direction is:

- use deterministic parsing whenever possible
- keep LLM as a thin fallback layer
- gradually expand from "single supported site/page family" to "multi-source discovery + analysis"

## Current V1 Status

V1 is implemented as a CLI tool in [main.py](</c:/Users/Teng Zhang/Desktop/johnny/priceCheck/main.py:1>).

Current CLI behavior:

- input: one URL
- optional `--enable-llm`
- optional `--output <filename>`
- output: one JSON document to stdout, and optionally to a file

Current supported sites:

- `amazon.com`
- `amazon.ca`

Current supported page families:

- search result pages
- Best Sellers / ranking-like pages
- standard product detail pages

Current fetch pipeline:

- `requests` first
- auto fallback to `Playwright` when response looks blocked or incomplete
- optional OpenAI fallback only when rules still fail and `--enable-llm` is passed

Current fallback model choice:

- hardcoded to `gpt-5.4-nano`
- this is a default choice from planning, not dynamic model selection

## Current Output Philosophy

The extractor currently prefers precision over recall.

Important current rules:

- only keep products with an explicit current price
- keep sponsored items, but mark them with `is_sponsored`
- `spec` is reserved and currently always `{}` in V1
- ignore coupon-only, member-only, range, unit, bundle, and variant-aware pricing for now

Current output fields include:

- page metadata: `source_url`, `resolved_url`, `site`, `page_type`, `used_fetch_mode`, `used_llm_fallback`, `errors`
- product fields: `type`, `position`, `asin`, `name`, `image`, `has_prime`, `is_best_seller`, `is_amazon_choice`, `is_limited_deal`, `purchase_history_message`, `stars`, `total_reviews`, `url`, `spec`, `price_string`, `price_symbol`, `price`, `original_price`, `is_sponsored`

## What Has Been Verified

Verified working:

- `amazon.com` Best Sellers page extraction
- `amazon.com` search result extraction
- `amazon.ca` search result extraction
- `amazon.ca` product detail extraction
- forced `requests` failure leading to successful `Playwright` fallback
- `--output` writing JSON to file

## Product Direction Already Agreed

The agreed engineering direction is:

- architecture can be general
- V1 product scope should stay narrow
- generalize method, not promise range too early

This means:

- keep page classifier / extractor / validator / scorer ideas modular
- avoid claiming "any page with price" support yet
- expand page/site families step by step

## Future Direction 1: Tavily-Assisted Discovery

The next idea is to use Tavily API to discover relevant websites/pages before extraction.

Why this matters:

- Tavily can return high-signal product/list pages quickly
- its search result already includes useful snippet text containing title/rating/price fragments
- it can become the discovery layer before the extractor

Important note:

- Tavily should help find candidate pages
- Tavily should not replace final structured extraction
- the extractor should still normalize and validate data from the target page

Initial Tavily use cases we want to support later:

- find suitable product pages for a query
- identify likely list pages with price-rich snippets
- rank candidate URLs before fetching
- reduce the need for user to manually supply every page

## Future Direction 2: Graph / Analysis Mode

The second agreed direction is to add a `--graph` parameter.

Intent:

- use extracted data to generate charts for quick analysis
- move from "raw scraping output" to "decision-support output"

Likely first graph uses:

- price distribution
- top N cheapest products
- price vs rating
- sponsored vs non-sponsored comparison
- list ranking position vs price

## Open Decisions For Later

These are not implemented yet and should be decided before coding:

- exact Tavily API integration mode:
  - direct query mode
  - search-then-extract pipeline
  - hybrid pipeline with user-supplied URLs plus discovered URLs
- exact `--graph` interface:
  - `--graph` with sensible defaults
  - `--graph price_histogram`
  - `--graph scatter_price_rating`
- chart output format:
  - PNG only
  - HTML only
  - both
- whether graph mode should require `--output`
- whether Tavily results should be cached locally

## Known Constraints

- Amazon pages vary by region, shipping destination, cookies, and page experiments
- not every product card exposes a clean price
- detail pages can render different DOM variants
- LLM fallback is optional and should stay cost-aware
- plaintext API keys in repo files are not the intended long-term setup

## Principle To Keep

Rule-first, LLM-assisted.

- rules do fetching, page family detection, parsing, filtering, normalization
- external search helps discovery
- LLM helps only when deterministic parsing is not enough
