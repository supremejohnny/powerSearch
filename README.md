# Amazon PriceCheck V1

`Amazon PriceCheck V1` is a CLI tool that extracts structured product data from supported Amazon pages and prints one JSON document.

## What It Does

- Supports `amazon.com` and `amazon.ca`
- Supports 3 page families:
  - Search result pages
  - Best Sellers / ranking-style list pages
  - Standard product detail pages
- Uses `requests` as the primary fetcher
- Falls back to `Playwright` automatically when the `requests` response looks blocked or incomplete
- Optionally uses OpenAI fallback with `--enable-llm`
- Returns only products with an explicit current price
- Keeps sponsored products and flags them with `is_sponsored`

## Files

- [main.py](</c:/Users/Teng Zhang/Desktop/johnny/priceCheck/main.py:1>): the CLI app
- [README.md](</c:/Users/Teng Zhang/Desktop/johnny/priceCheck/README.md:1>): usage and behavior notes

## Requirements

- Python 3.12+
- Installed Python packages:
  - `requests`
  - `beautifulsoup4`
  - `playwright`
  - `openai` if you want LLM fallback

If Playwright browsers are not installed yet:

```powershell
playwright install chromium
```

## Usage

Basic usage:

```powershell
python main.py "<amazon-url>"
```

Save output to a file:

```powershell
python main.py "<amazon-url>" --output result.json
```

Enable OpenAI fallback:

```powershell
$env:OPENAI_API_KEY="your_api_key"
python main.py "<amazon-url>" --enable-llm
```

Enable OpenAI fallback and save to file:

```powershell
python main.py "<amazon-url>" --enable-llm --output result.json
```

## Example Commands

```powershell
python main.py "https://www.amazon.com/Best-Sellers-Truck-Tonneau-Covers/zgbs/automotive/15737891"
python main.py "https://www.amazon.com/tonneau-cover/s?k=tonneau+cover" --output search.json
python main.py "https://www.amazon.ca/s?k=tonneau+cover&crid=2IKMAJ5G3UHNA&sprefix=tonn%2Caps%2C96&ref=nb_sb_ss_ts-doa-p_1_4"
python main.py "https://www.amazon.ca/LAX-2015-2025-2022-2025-Lightning-Styleside/dp/B0DPSX9TCZ/ref=sr_1_6?crid=2IKMAJ5G3UHNA&dib=eyJ2IjoiMSJ9.IKz8bwoVD5VSVBE687TxlnfHTaT3Z1qd7sO_NpEjxGPGYru5yVcIgwTp89iBHERibbigUINWo6wzOsQXIEBIpdtF14bF9onxkfhLE4j4jBr_33Xn13ZnXUcgV2uwmFCB_nH6ZVF_laYY8MRqgpnLrfjQHwJIqOsLVG_C5fjsGFSkqa_aUfKOMwNUV__xrq6NFbCCcSaYsw5X9KJwdaNVKj4txziBfI-G4YSxH5QtEZPTVVbwdkyyMABAHBC93cyhsL0DzWxxRkyneBzq3yafJ6cxzD1arDcW4oL958ooaYU.TObY5R6L9Jw1w9k-z1MwG8XYMu_F2_6raOpQLShzkK8&dib_tag=se&keywords=tonneau+cover&qid=1776143219&sprefix=tonn%2Caps%2C96&sr=8-6" --output detail.json
```

## Output Shape

The CLI prints a single JSON document like this:

```json
{
  "source_url": "...",
  "resolved_url": "...",
  "site": "amazon.com",
  "page_type": "search",
  "used_fetch_mode": "requests",
  "used_llm_fallback": false,
  "errors": [],
  "results": [
    {
      "type": "search_product",
      "position": 1,
      "asin": "B08SJ3Y3QF",
      "name": "Product name",
      "image": "https://...",
      "has_prime": false,
      "is_best_seller": false,
      "is_amazon_choice": false,
      "is_limited_deal": false,
      "purchase_history_message": null,
      "stars": 4.6,
      "total_reviews": 2087,
      "url": "https://...",
      "spec": {},
      "price_string": "$19.99",
      "price_symbol": "$",
      "price": 19.99,
      "original_price": null,
      "is_sponsored": false
    }
  ]
}
```

## Notes And Limits

- V1 only supports `amazon.com` and `amazon.ca`
- V1 only keeps rows with an explicit current price
- `spec` is reserved and always `{}` in V1
- Coupon price, member price, range price, unit price, bundle pricing, and variant-aware pricing are out of scope in V1
- Some Amazon pages may still vary by region, cookie state, or shipping destination
- If a supported page contains no products with a valid explicit price, the tool returns an empty `results` array and adds a message to `errors`

## Verification Done

The current implementation was validated against:

- `amazon.com` Best Sellers page
- `amazon.com` search results page
- `amazon.ca` search results page
- `amazon.ca` product detail page
- Forced `requests` failure to verify automatic Playwright fallback
