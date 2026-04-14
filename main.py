from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from dataclasses import dataclass, field
from html import unescape
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup, Tag

try:
    from openai import OpenAI
except ImportError:  # pragma: no cover - optional dependency at runtime
    OpenAI = None


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/135.0.0.0 Safari/537.36"
)
REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "en-US,en;q=0.9",
}
SUPPORTED_SITES = {"amazon.com", "amazon.ca"}
SUPPORTED_PAGE_TYPES = {"search", "best_sellers", "product_detail"}
DEFAULT_LLM_MODEL = "gpt-5.4-nano"

PRICE_RE = re.compile(
    r"(?P<symbol>CDN\$|CAD|CA\$|US\$|\$)\s*(?P<amount>\d[\d,]*(?:\.\d{2})?)",
    re.IGNORECASE,
)
PRICE_RANGE_RE = re.compile(
    r"(?:CDN\$|CAD|CA\$|US\$|\$)\s*\d[\d,]*(?:\.\d{2})?\s*"
    r"(?:-|to)\s*"
    r"(?:CDN\$|CAD|CA\$|US\$|\$)?\s*\d[\d,]*(?:\.\d{2})?",
    re.IGNORECASE,
)
RATING_RE = re.compile(r"(\d+(?:\.\d+)?)\s+out of 5 stars", re.IGNORECASE)
PURCHASE_HISTORY_RE = re.compile(
    r"\b[\d.,KM+]+\s+bought in past month\b", re.IGNORECASE
)
ASIN_RE = re.compile(r"/dp/([A-Z0-9]{10})(?:[/?]|$)", re.IGNORECASE)
REVIEW_COUNT_RE = re.compile(r"\(([\d.,KM+]+)\)")
ROBOT_MARKERS = (
    "enter the characters you see below",
    "sorry, we just need to make sure you're not a robot",
    "type the characters you see in this image",
    "<title>robot check</title>",
    "captcha",
)


@dataclass
class FetchResult:
    html: str
    final_url: str
    mode: str
    status_code: int | None = None
    errors: list[str] = field(default_factory=list)


def normalize_space(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.replace("\xa0", " ").replace("\u2009", " ").split())
    return cleaned or None


def canonical_site_from_url(url: str) -> str | None:
    hostname = (urlparse(url).hostname or "").lower()
    if hostname.startswith("www."):
        hostname = hostname[4:]
    return hostname if hostname in SUPPORTED_SITES else None


def make_absolute_url(site: str, href: str | None) -> str | None:
    if not href:
        return None
    return urljoin(f"https://www.{site}", href)


def extract_asin_from_text(value: str | None) -> str | None:
    if not value:
        return None
    match = ASIN_RE.search(value)
    if match:
        return match.group(1).upper()
    return None


def parse_rating(value: str | None) -> float | None:
    if not value:
        return None
    match = RATING_RE.search(value)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def parse_compact_number(value: str | None) -> int | None:
    if not value:
        return None
    cleaned = normalize_space(value)
    if not cleaned:
        return None
    cleaned = cleaned.strip().strip("()")
    cleaned = cleaned.replace(",", "")
    cleaned = cleaned.replace("ratings", "").replace("rating", "").strip()
    match = re.search(r"(\d+(?:\.\d+)?)([KMB]?)\+?$", cleaned, re.IGNORECASE)
    if not match:
        return None
    amount = float(match.group(1))
    suffix = match.group(2).upper()
    multiplier = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[suffix]
    return int(amount * multiplier)


def is_explicit_current_price_text(value: str | None) -> bool:
    if not value:
        return False
    lowered = normalize_space(value).lower()
    return not any(
        marker in lowered
        for marker in (
            "see options",
            "member price",
            "prime exclusive",
            "coupon",
            "with coupon",
            "when you",
            "/count",
            "/oz",
            "/ounce",
            "/lb",
            "/item",
            "from ",
            "offers from",
            "starting at",
            "price range",
            "save ",
        )
    )


def parse_price_blob(value: str | None) -> dict[str, Any] | None:
    if not value:
        return None
    cleaned = normalize_space(unescape(value))
    if not cleaned:
        return None
    cleaned = re.sub(r"^(Was:|List:|Price:)\s*", "", cleaned, flags=re.IGNORECASE)
    if PRICE_RANGE_RE.search(cleaned):
        return None
    match = PRICE_RE.search(cleaned)
    if not match:
        return None
    symbol = normalize_space(match.group("symbol")) or ""
    amount_text = match.group("amount").replace(",", "")
    try:
        amount = float(amount_text)
    except ValueError:
        return None
    return {
        "price_string": f"{symbol}{amount_text}" if symbol != "CAD" else f"{symbol} {amount_text}",
        "price_symbol": symbol,
        "price": amount,
    }


def extract_price_candidates_from_text(text: str | None) -> list[str]:
    if not text:
        return []
    cleaned = normalize_space(unescape(text)) or ""
    return [normalize_space(match.group(0)) for match in PRICE_RE.finditer(cleaned)]


def first_text(node: Tag | BeautifulSoup | None, selectors: Iterable[str]) -> str | None:
    if node is None:
        return None
    for selector in selectors:
        selected = node.select_one(selector)
        if selected:
            text = normalize_space(selected.get_text(" ", strip=True))
            if text:
                return text
    return None


def first_attr(
    node: Tag | BeautifulSoup | None,
    selectors: Iterable[str],
    attr_names: Iterable[str],
) -> str | None:
    if node is None:
        return None
    for selector in selectors:
        selected = node.select_one(selector)
        if not selected:
            continue
        for attr in attr_names:
            value = normalize_space(selected.get(attr))
            if value:
                return value
    return None


def extract_purchase_history_message(node: Tag | BeautifulSoup) -> str | None:
    for text in node.stripped_strings:
        normalized = normalize_space(text)
        if normalized and PURCHASE_HISTORY_RE.search(normalized):
            return normalized
    return None


def extract_review_count_from_node(node: Tag | BeautifulSoup) -> int | None:
    selectors = (
        "a[href*='customerReviews'] span",
        "a[href*='#customerReviews'] span",
        "#acrCustomerReviewText",
        ".a-size-base.s-underline-text",
        ".a-size-mini.puis-normal-weight-text.s-underline-text",
    )
    for selector in selectors:
        for element in node.select(selector):
            text = normalize_space(element.get_text(" ", strip=True))
            parsed = parse_compact_number(text)
            if parsed is not None:
                return parsed
            if text:
                match = REVIEW_COUNT_RE.search(text)
                if match:
                    parsed = parse_compact_number(match.group(1))
                    if parsed is not None:
                        return parsed
    for element in node.select(".a-size-small, .a-size-base, .a-size-mini"):
        text = normalize_space(element.get_text(" ", strip=True))
        parsed = parse_compact_number(text)
        if parsed is not None:
            return parsed
    return None


def extract_rating_from_node(node: Tag | BeautifulSoup) -> float | None:
    for element in node.select(".a-icon-alt"):
        rating = parse_rating(normalize_space(element.get_text(" ", strip=True)))
        if rating is not None:
            return rating
    return None


def detect_has_prime(node: Tag | BeautifulSoup) -> bool:
    selectors = (
        ".a-icon-prime",
        "[aria-label*='Prime']",
        "[data-cy='prime-badge']",
        "[aria-label='Prime']",
    )
    return any(node.select_one(selector) for selector in selectors)


def make_product_result(
    *,
    item_type: str,
    position: int | None,
    asin: str | None,
    name: str | None,
    image: str | None,
    has_prime: bool,
    is_best_seller: bool,
    is_amazon_choice: bool,
    is_limited_deal: bool,
    purchase_history_message: str | None,
    stars: float | None,
    total_reviews: int | None,
    url: str | None,
    current_price: dict[str, Any],
    original_price: dict[str, Any] | None,
    is_sponsored: bool,
) -> dict[str, Any]:
    return {
        "type": item_type,
        "position": position,
        "asin": asin,
        "name": name,
        "image": image,
        "has_prime": has_prime,
        "is_best_seller": is_best_seller,
        "is_amazon_choice": is_amazon_choice,
        "is_limited_deal": is_limited_deal,
        "purchase_history_message": purchase_history_message,
        "stars": stars,
        "total_reviews": total_reviews,
        "url": url,
        "spec": {},
        "price_string": current_price["price_string"],
        "price_symbol": current_price["price_symbol"],
        "price": current_price["price"],
        "original_price": original_price,
        "is_sponsored": is_sponsored,
    }


def build_error_output(
    *,
    source_url: str,
    resolved_url: str,
    site: str | None,
    page_type: str,
    used_fetch_mode: str,
    used_llm_fallback: bool,
    errors: list[str],
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "source_url": source_url,
        "resolved_url": resolved_url,
        "site": site,
        "page_type": page_type,
        "used_fetch_mode": used_fetch_mode,
        "used_llm_fallback": used_llm_fallback,
        "errors": errors,
        "results": results,
    }


def fetch_with_requests(url: str) -> FetchResult:
    session = requests.Session()
    session.headers.update(REQUEST_HEADERS)
    errors: list[str] = []
    try:
        response = session.get(url, timeout=30)
        if response.status_code >= 400:
            errors.append(f"requests fetch returned HTTP {response.status_code}.")
        return FetchResult(
            html=response.text,
            final_url=response.url,
            mode="requests",
            status_code=response.status_code,
            errors=errors,
        )
    except requests.RequestException as exc:
        errors.append(f"requests fetch failed: {exc}")
        return FetchResult(html="", final_url=url, mode="requests", errors=errors)


def fetch_with_playwright(url: str) -> FetchResult:
    errors: list[str] = []
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # pragma: no cover - import error depends on environment
        errors.append(f"Playwright import failed: {exc}")
        return FetchResult(html="", final_url=url, mode="playwright", errors=errors)

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            context = browser.new_context(
                user_agent=USER_AGENT,
                locale="en-US",
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )
            page = context.new_page()
            response = page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(1_500)
            html = page.content()
            final_url = page.url
            status_code = response.status if response else None
            browser.close()
            if status_code and status_code >= 400:
                errors.append(f"Playwright fetch returned HTTP {status_code}.")
            return FetchResult(
                html=html,
                final_url=final_url,
                mode="playwright",
                status_code=status_code,
                errors=errors,
            )
    except Exception as exc:  # pragma: no cover - runtime environment dependent
        message = str(exc)
        if "Executable doesn't exist" in message:
            errors.append(
                "Playwright browser is not installed. Run `playwright install chromium` "
                "to enable browser fallback."
            )
        else:
            errors.append(f"Playwright fetch failed: {message}")
        return FetchResult(html="", final_url=url, mode="playwright", errors=errors)


def is_robot_check(html: str) -> bool:
    lowered = html.lower()
    return any(marker in lowered for marker in ROBOT_MARKERS)


def classify_page_type(soup: BeautifulSoup, resolved_url: str) -> str:
    if soup.select_one("#productTitle, #title, #titleSection, #centerCol h1"):
        return "product_detail"
    if soup.select_one("[data-component-type='s-search-result']") or soup.select_one(
        ".s-search-results"
    ):
        return "search"
    if "zgbs/" in resolved_url or soup.select_one(
        ".zg-grid-general-faceout, .zg-carousel-general-faceout, .p13n-sc-uncoverable-faceout"
    ):
        return "best_sellers"
    return "unsupported"


def count_page_candidates(soup: BeautifulSoup, page_type: str) -> int:
    if page_type == "search":
        return len(soup.select("[data-component-type='s-search-result'][data-asin]"))
    if page_type == "best_sellers":
        return len(select_best_seller_nodes(soup))
    if page_type == "product_detail":
        return 1 if soup.select_one("#productTitle, #title, #titleSection, #centerCol h1") else 0
    return 0


def select_best_seller_nodes(soup: BeautifulSoup) -> list[Tag]:
    selectors = (
        ".zg-grid-general-faceout",
        ".zg-carousel-general-faceout",
        ".p13n-sc-uncoverable-faceout",
    )
    nodes: list[Tag] = []
    seen: set[tuple[str | None, str | None, str | None]] = set()
    for selector in selectors:
        for node in soup.select(selector):
            href = first_attr(node, ("a[href*='/dp/']", "a[href]"), ("href",))
            title = extract_best_seller_title(node)
            asin = extract_asin_from_text(href)
            marker = (asin, href, title)
            if marker in seen:
                continue
            seen.add(marker)
            nodes.append(node)
    return nodes


def extract_search_price(node: Tag) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    price_container = node.select_one(".s-price-instructions-style") or node
    current_price: dict[str, Any] | None = None
    original_price: dict[str, Any] | None = None

    for element in price_container.select(".a-price:not(.a-text-price) .a-offscreen"):
        text = normalize_space(element.get_text(" ", strip=True))
        if is_explicit_current_price_text(text):
            parsed = parse_price_blob(text)
            if parsed:
                current_price = parsed
                break

    if current_price is None:
        for element in price_container.select(".a-offscreen"):
            text = normalize_space(element.get_text(" ", strip=True))
            if not text or text.lower().startswith(("was:", "list:")):
                continue
            if not is_explicit_current_price_text(text):
                continue
            parsed = parse_price_blob(text)
            if parsed:
                current_price = parsed
                break

    for element in price_container.select(".a-price.a-text-price .a-offscreen, .a-offscreen"):
        text = normalize_space(element.get_text(" ", strip=True))
        if not text:
            continue
        parent_classes = element.parent.get("class", []) if element.parent else []
        if text.lower().startswith(("was:", "list:")) or "a-text-price" in parent_classes:
            parsed = parse_price_blob(text)
            if parsed:
                original_price = parsed
                break

    return current_price, original_price


def extract_best_seller_price(node: Tag) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    for element in node.select(".p13n-sc-price, .a-price .a-offscreen"):
        text = (
            element.get_text(" ", strip=True)
            if hasattr(element, "get_text")
            else str(element)
        )
        candidate = parse_price_blob(text)
        if candidate:
            return candidate, None

    text = normalize_space(node.get_text(" ", strip=True))
    if text:
        offer_match = re.search(
            r"(?:offers?\s+from|from)\s+((?:CDN\$|CAD|CA\$|US\$|\$)\s*\d[\d,]*(?:\.\d{2})?)",
            text,
            re.IGNORECASE,
        )
        if offer_match:
            candidate = parse_price_blob(offer_match.group(1))
            if candidate:
                return candidate, None

    return None, None


def extract_detail_price_from_dom(
    soup: BeautifulSoup,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    current_selectors = (
        "#corePrice_feature_div .a-price:not(.a-text-price) .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .a-price:not(.a-text-price) .a-offscreen",
        "#desktop_unifiedPrice .a-price:not(.a-text-price) .a-offscreen",
        "#apex_desktop .a-price:not(.a-text-price) .a-offscreen",
        "#buybox .a-price:not(.a-text-price) .a-offscreen",
        "#corePrice_feature_div .a-offscreen",
        "#apex_desktop .a-offscreen",
    )
    original_selectors = (
        "#corePrice_feature_div .a-price.a-text-price .a-offscreen",
        "#corePriceDisplay_desktop_feature_div .a-price.a-text-price .a-offscreen",
        "#apex_desktop .a-price.a-text-price .a-offscreen",
        ".basisPrice .a-offscreen",
    )

    current_price: dict[str, Any] | None = None
    original_price: dict[str, Any] | None = None

    for selector in current_selectors:
        for element in soup.select(selector):
            text = normalize_space(element.get_text(" ", strip=True))
            if not text or not is_explicit_current_price_text(text):
                continue
            parsed = parse_price_blob(text)
            if parsed:
                current_price = parsed
                break
        if current_price:
            break

    for selector in original_selectors:
        for element in soup.select(selector):
            parsed = parse_price_blob(element.get_text(" ", strip=True))
            if parsed:
                original_price = parsed
                break
        if original_price:
            break

    return current_price, original_price


def extract_detail_price_from_scripts(
    soup: BeautifulSoup,
    asin: str | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    encoded_patterns = (
        re.compile(
            r"(?:formatted(?:Full)?Price|displayPrice)\W{0,40}"
            r"(?P<price>(?:CDN\$|CAD|CA\$|US\$|\$)\s*\d[\d,]*(?:\.\d{2})?)",
            re.IGNORECASE,
        ),
        re.compile(
            r"(?:currencySymbol|priceSymbol)\W{0,20}(?P<symbol>CDN\$|CAD|CA\$|US\$|\$)"
            r".{0,120}?(?:fullPrice|buyBoxPrice|priceAmount)\W{0,20}(?P<amount>\d+(?:\.\d{2})?)",
            re.IGNORECASE | re.DOTALL,
        ),
    )
    original_patterns = (
        re.compile(
            r"(?:listPrice|strikePrice|formattedListPrice)\W{0,40}"
            r"(?P<price>(?:CDN\$|CAD|CA\$|US\$|\$)\s*\d[\d,]*(?:\.\d{2})?)",
            re.IGNORECASE,
        ),
    )

    current_price: dict[str, Any] | None = None
    original_price: dict[str, Any] | None = None

    for script in soup.find_all("script"):
        raw_text = script.string or script.get_text(" ", strip=False)
        if not raw_text:
            continue
        text = normalize_space(unescape(raw_text)) or ""
        if asin and asin not in text and "currentAsin" not in text and "landingAsin" not in text:
            continue

        for pattern in encoded_patterns:
            match = pattern.search(text)
            if not match:
                continue
            if "price" in match.groupdict():
                current_price = parse_price_blob(match.group("price"))
            else:
                current_price = parse_price_blob(
                    f"{match.group('symbol')}{match.group('amount')}"
                )
            if current_price:
                break
        if current_price:
            for pattern in original_patterns:
                match = pattern.search(text)
                if not match:
                    continue
                original_price = parse_price_blob(match.group("price"))
                if original_price:
                    break
            break

    return current_price, original_price


def normalize_product_url(url: str | None) -> str | None:
    if not url:
        return None
    return url


def extract_search_title(node: Tag) -> str | None:
    h2_texts = [
        normalize_space(element.get_text(" ", strip=True))
        for element in node.select("h2 span")
        if normalize_space(element.get_text(" ", strip=True))
    ]
    if h2_texts:
        return max(h2_texts, key=len)

    image_alt = first_attr(node, ("img.s-image", "img"), ("alt",))
    if image_alt:
        image_alt = re.sub(r"^Sponsored Ad\s*[-–]\s*", "", image_alt, flags=re.IGNORECASE)
        image_alt = image_alt.rstrip(". ")
        return normalize_space(image_alt)

    return None


def extract_search_results(soup: BeautifulSoup, site: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for position, node in enumerate(
        soup.select("[data-component-type='s-search-result'][data-asin]"), start=1
    ):
        current_price, original_price = extract_search_price(node)
        if current_price is None:
            continue

        href = first_attr(
            node,
            ("h2 a[href]", "a.s-no-outline[href]", "a[href*='/dp/']"),
            ("href",),
        )
        url = normalize_product_url(make_absolute_url(site, href))
        asin = normalize_space(node.get("data-asin")) or extract_asin_from_text(href)
        title = extract_search_title(node)
        image = first_attr(
            node,
            ("img.s-image", "img"),
            ("src", "data-src", "data-old-hires"),
        )
        text_blob = " ".join(node.stripped_strings).lower()

        results.append(
            make_product_result(
                item_type="search_product",
                position=position,
                asin=asin,
                name=title,
                image=image,
                has_prime=detect_has_prime(node),
                is_best_seller=("best seller" in text_blob or "bestseller" in text_blob),
                is_amazon_choice=(
                    "amazon's choice" in text_blob or "overall pick" in text_blob
                ),
                is_limited_deal=("limited time deal" in text_blob),
                purchase_history_message=extract_purchase_history_message(node),
                stars=extract_rating_from_node(node),
                total_reviews=extract_review_count_from_node(node),
                url=url,
                current_price=current_price,
                original_price=original_price,
                is_sponsored=(
                    "sponsored" in text_blob
                    or (href or "").startswith("/sspa/")
                    or "sp_csd" in (href or "")
                ),
            )
        )
    return results


def extract_best_seller_title(node: Tag) -> str | None:
    selectors = (
        "div[class*='line-clamp-3']",
        "div[class*='line-clamp-2']",
        "a.a-link-normal.aok-block div",
        "a[href*='/dp/'] div",
    )
    title = first_text(node, selectors)
    if title:
        return title
    image = node.select_one("img")
    return normalize_space(image.get("alt")) if image else None


def extract_best_sellers_results(soup: BeautifulSoup, site: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    nodes = select_best_seller_nodes(soup)
    for position, node in enumerate(nodes, start=1):
        current_price, original_price = extract_best_seller_price(node)
        if current_price is None:
            continue

        href = first_attr(node, ("a[href*='/dp/']", "a[href]"), ("href",))
        url = normalize_product_url(make_absolute_url(site, href))
        asin = extract_asin_from_text(href)
        image = first_attr(node, ("img",), ("src", "data-src", "data-old-hires"))
        title = extract_best_seller_title(node)
        text_blob = " ".join(node.stripped_strings).lower()

        results.append(
            make_product_result(
                item_type="best_seller_product",
                position=position,
                asin=asin,
                name=title,
                image=image,
                has_prime=detect_has_prime(node),
                is_best_seller=True,
                is_amazon_choice=("amazon's choice" in text_blob),
                is_limited_deal=("limited time deal" in text_blob),
                purchase_history_message=extract_purchase_history_message(node),
                stars=extract_rating_from_node(node),
                total_reviews=extract_review_count_from_node(node),
                url=url,
                current_price=current_price,
                original_price=original_price,
                is_sponsored=False,
            )
        )
    return results


def extract_detail_result(soup: BeautifulSoup, site: str, resolved_url: str) -> list[dict[str, Any]]:
    title = first_text(soup, ("#productTitle", "#title", "#titleSection"))
    if not title:
        return []

    asin = extract_asin_from_text(resolved_url)
    if not asin:
        asin = first_attr(
            soup,
            ("input#ASIN", "[data-csa-c-asin]", "#averageCustomerReviews"),
            ("value", "data-csa-c-asin"),
        )
    image = first_attr(
        soup,
        ("#landingImage", "#imgTagWrapperId img", "#imgBlkFront"),
        ("src", "data-old-hires", "data-a-dynamic-image"),
    )
    current_price, original_price = extract_detail_price_from_dom(soup)
    if current_price is None:
        script_price, script_original = extract_detail_price_from_scripts(soup, asin)
        current_price = script_price
        original_price = original_price or script_original
    if current_price is None:
        return []

    page_text = " ".join(soup.stripped_strings).lower()
    canonical_url = first_attr(soup, ("link[rel='canonical']",), ("href",))
    url = normalize_product_url(make_absolute_url(site, canonical_url or resolved_url))

    return [
        make_product_result(
            item_type="detail_product",
            position=None,
            asin=asin,
            name=title,
            image=image,
            has_prime=detect_has_prime(soup),
            is_best_seller=("best seller" in page_text or "bestseller" in page_text),
            is_amazon_choice=("amazon's choice" in page_text),
            is_limited_deal=("limited time deal" in page_text),
            purchase_history_message=extract_purchase_history_message(soup),
            stars=extract_rating_from_node(soup),
            total_reviews=extract_review_count_from_node(soup),
            url=url,
            current_price=current_price,
            original_price=original_price,
            is_sponsored=False,
        )
    ]


def build_candidate_summaries(soup: BeautifulSoup, page_type: str, site: str) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []

    if page_type == "search":
        nodes = soup.select("[data-component-type='s-search-result'][data-asin]")[:12]
        for position, node in enumerate(nodes, start=1):
            href = first_attr(node, ("h2 a[href]", "a[href*='/dp/']"), ("href",))
            text_excerpt = normalize_space(" ".join(list(node.stripped_strings)[:40]))
            summaries.append(
                {
                    "position": position,
                    "asin": normalize_space(node.get("data-asin")) or extract_asin_from_text(href),
                    "title": first_text(node, ("h2 span",)),
                    "href": make_absolute_url(site, href),
                    "price_candidates": extract_price_candidates_from_text(text_excerpt),
                    "text_excerpt": text_excerpt,
                }
            )
    elif page_type == "best_sellers":
        nodes = select_best_seller_nodes(soup)[:12]
        for position, node in enumerate(nodes, start=1):
            href = first_attr(node, ("a[href*='/dp/']",), ("href",))
            text_excerpt = normalize_space(" ".join(list(node.stripped_strings)[:40]))
            summaries.append(
                {
                    "position": position,
                    "asin": extract_asin_from_text(href),
                    "title": extract_best_seller_title(node),
                    "href": make_absolute_url(site, href),
                    "price_candidates": extract_price_candidates_from_text(text_excerpt),
                    "text_excerpt": text_excerpt,
                }
            )
    else:
        text_excerpt = normalize_space(" ".join(list(soup.stripped_strings)[:120]))
        summaries.append(
            {
                "position": None,
                "asin": extract_asin_from_text(first_attr(soup, ("input#ASIN",), ("value",))),
                "title": first_text(soup, ("#productTitle",)),
                "href": None,
                "price_candidates": extract_price_candidates_from_text(text_excerpt),
                "text_excerpt": text_excerpt,
            }
        )

    return summaries


def llm_response_schema() -> dict[str, Any]:
    price_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "price_string": {"type": "string"},
            "price_symbol": {"type": "string"},
            "price": {"type": "number"},
        },
        "required": ["price_string", "price_symbol", "price"],
    }

    result_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "type": {
                "type": "string",
                "enum": ["search_product", "best_seller_product", "detail_product"],
            },
            "position": {"type": ["integer", "null"]},
            "asin": {"type": ["string", "null"]},
            "name": {"type": ["string", "null"]},
            "image": {"type": ["string", "null"]},
            "has_prime": {"type": "boolean"},
            "is_best_seller": {"type": "boolean"},
            "is_amazon_choice": {"type": "boolean"},
            "is_limited_deal": {"type": "boolean"},
            "purchase_history_message": {"type": ["string", "null"]},
            "stars": {"type": ["number", "null"]},
            "total_reviews": {"type": ["integer", "null"]},
            "url": {"type": ["string", "null"]},
            "spec": {
                "type": "object",
                "additionalProperties": False,
                "properties": {},
                "required": [],
            },
            "price_string": {"type": "string"},
            "price_symbol": {"type": "string"},
            "price": {"type": "number"},
            "original_price": {"anyOf": [price_schema, {"type": "null"}]},
            "is_sponsored": {"type": "boolean"},
        },
        "required": [
            "type",
            "position",
            "asin",
            "name",
            "image",
            "has_prime",
            "is_best_seller",
            "is_amazon_choice",
            "is_limited_deal",
            "purchase_history_message",
            "stars",
            "total_reviews",
            "url",
            "spec",
            "price_string",
            "price_symbol",
            "price",
            "original_price",
            "is_sponsored",
        ],
    }

    return {
        "name": "amazon_pricecheck_v1_fallback",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "page_type": {
                    "type": "string",
                    "enum": ["search", "best_sellers", "product_detail", "unsupported"],
                },
                "results": {
                    "type": "array",
                    "items": result_schema,
                },
            },
            "required": ["page_type", "results"],
        },
    }


def maybe_run_llm_fallback(
    *,
    enable_llm: bool,
    source_url: str,
    resolved_url: str,
    site: str,
    page_type: str,
    soup: BeautifulSoup,
    current_results: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]], bool, list[str]]:
    errors: list[str] = []
    if not enable_llm:
        return page_type, current_results, False, errors
    if current_results:
        return page_type, current_results, False, errors

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        errors.append("LLM fallback skipped because OPENAI_API_KEY is not set.")
        return page_type, current_results, False, errors
    if OpenAI is None:
        errors.append("LLM fallback skipped because the OpenAI SDK is unavailable.")
        return page_type, current_results, False, errors

    candidate_summaries = build_candidate_summaries(soup, page_type, site)
    if not candidate_summaries:
        errors.append("LLM fallback skipped because no candidate summaries were available.")
        return page_type, current_results, False, errors

    client = OpenAI(api_key=api_key)
    prompt_payload = {
        "source_url": source_url,
        "resolved_url": resolved_url,
        "site": site,
        "page_type_guess": page_type,
        "rules": {
            "only_return_supported_page_types": True,
            "only_return_products_with_explicit_current_price": True,
            "ignore_coupon_member_range_unit_price": True,
            "spec_must_be_empty_object": True,
        },
        "candidates": candidate_summaries,
    }

    try:
        response = client.chat.completions.create(
            model=DEFAULT_LLM_MODEL,
            temperature=0,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are classifying Amazon pages and extracting only explicit product prices. "
                        "Use only the provided candidate summaries. Do not infer prices that are not "
                        "explicitly present. Return only products with a current single price."
                    ),
                },
                {"role": "user", "content": json.dumps(prompt_payload, ensure_ascii=False)},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": llm_response_schema(),
            },
        )
        content = response.choices[0].message.content
        if not content:
            errors.append("LLM fallback returned an empty response.")
            return page_type, current_results, False, errors
        payload = json.loads(content)
        parsed_page_type = payload.get("page_type", page_type)
        parsed_results = payload.get("results", [])
        return parsed_page_type, parsed_results, True, errors
    except Exception as exc:  # pragma: no cover - network/API dependent
        errors.append(f"LLM fallback failed: {exc}")
        return page_type, current_results, False, errors


def extract_results_for_page(
    soup: BeautifulSoup,
    page_type: str,
    site: str,
    resolved_url: str,
) -> list[dict[str, Any]]:
    if page_type == "search":
        return extract_search_results(soup, site)
    if page_type == "best_sellers":
        return extract_best_sellers_results(soup, site)
    if page_type == "product_detail":
        return extract_detail_result(soup, site, resolved_url)
    return []


def should_retry_with_playwright(
    *,
    fetch_result: FetchResult,
    page_type: str,
    candidate_count: int,
    results: list[dict[str, Any]],
) -> bool:
    if is_robot_check(fetch_result.html):
        return True
    if page_type == "unsupported":
        return True
    if candidate_count == 0:
        return True
    if page_type in SUPPORTED_PAGE_TYPES and not results:
        return True
    return False


def run_pipeline(url: str, enable_llm: bool) -> dict[str, Any]:
    source_site = canonical_site_from_url(url)
    if source_site is None:
        return build_error_output(
            source_url=url,
            resolved_url=url,
            site=None,
            page_type="unsupported",
            used_fetch_mode="requests",
            used_llm_fallback=False,
            errors=["Only amazon.com and amazon.ca URLs are supported in V1."],
            results=[],
        )

    errors: list[str] = []
    fetch_result = fetch_with_requests(url)
    errors.extend(fetch_result.errors)
    used_fetch_mode = fetch_result.mode
    resolved_site = canonical_site_from_url(fetch_result.final_url) or source_site

    soup = BeautifulSoup(fetch_result.html or "", "html.parser")
    page_type = classify_page_type(soup, fetch_result.final_url)
    results = extract_results_for_page(soup, page_type, resolved_site, fetch_result.final_url)
    candidate_count = count_page_candidates(soup, page_type)

    if should_retry_with_playwright(
        fetch_result=fetch_result,
        page_type=page_type,
        candidate_count=candidate_count,
        results=results,
    ):
        playwright_result = fetch_with_playwright(url)
        errors.extend(playwright_result.errors)
        if playwright_result.html:
            fetch_result = playwright_result
            used_fetch_mode = playwright_result.mode
            resolved_site = canonical_site_from_url(playwright_result.final_url) or source_site
            soup = BeautifulSoup(playwright_result.html, "html.parser")
            page_type = classify_page_type(soup, playwright_result.final_url)
            results = extract_results_for_page(
                soup,
                page_type,
                resolved_site,
                playwright_result.final_url,
            )

    llm_used = False
    if page_type in SUPPORTED_PAGE_TYPES and not results:
        page_type, results, llm_used, llm_errors = maybe_run_llm_fallback(
            enable_llm=enable_llm,
            source_url=url,
            resolved_url=fetch_result.final_url,
            site=resolved_site,
            page_type=page_type,
            soup=soup,
            current_results=results,
        )
        errors.extend(llm_errors)

    if page_type in SUPPORTED_PAGE_TYPES and not results:
        errors.append(
            "No products with an explicit current price were found on this supported page."
        )

    return build_error_output(
        source_url=url,
        resolved_url=fetch_result.final_url,
        site=resolved_site,
        page_type=page_type,
        used_fetch_mode=used_fetch_mode,
        used_llm_fallback=llm_used,
        errors=errors,
        results=results,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Amazon PriceCheck V1")
    parser.add_argument("url", help="A single amazon.com or amazon.ca product/list URL")
    parser.add_argument(
        "--enable-llm",
        action="store_true",
        help="Enable OpenAI fallback for unresolved classification or price extraction.",
    )
    parser.add_argument(
        "--output",
        metavar="FILENAME",
        help="Write the JSON output to a file in addition to printing it to stdout.",
    )
    return parser.parse_args()


def write_output_file(filename: str, payload_text: str) -> None:
    path = Path(filename).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload_text + "\n", encoding="utf-8")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    args = parse_args()
    payload = run_pipeline(args.url, enable_llm=args.enable_llm)
    output_text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        write_output_file(args.output, output_text)
    print(output_text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
