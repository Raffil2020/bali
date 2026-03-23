#!/usr/bin/env python3
"""
Scrape Bali retreat listings from BookRetreats.com using Firecrawl API.
Maps scraped data to the 92-field schema (source data fields only).
"""

import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
FIRECRAWL_API_KEY = os.environ.get("FIRECRAWL_API_KEY", "")
FIRECRAWL_BASE = "https://api.firecrawl.dev/v1"
BASE_LISTING_URL = (
    "https://bookretreats.com/s/yoga-retreats/affordable-yoga-retreats/bali"
    "?pageNumber={page}"
)
OUTPUT_CSV = "bali_retreats_source.csv"
NOW_ISO = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

# All 92 CSV columns in order (from CSV_Headers sheet)
ALL_COLUMNS = [
    "source_site", "source_listing_page", "source_url", "canonical_url",
    "source_lang", "source_last_checked_at", "slug", "meta_keywords",
    "parent_category_slug", "listing_category", "source_status",
    "country", "region", "city", "neighborhood", "location_full",
    "retreat_type_primary", "retreat_type_secondary", "yoga_style_tags",
    "audience_tags", "intent_tags", "badges",
    "free_cancellation", "eco_friendly", "staff_pick", "gold_host", "popular",
    "duration_days", "duration_nights", "duration_bucket",
    "price_from_usd", "deposit_usd", "currency", "price_bucket",
    "room_type", "room_privacy", "accommodation_style",
    "meals_included", "meal_style",
    "airport_transfer", "wifi", "pool", "spa", "surfing", "meditation",
    "host_name", "rating", "reviews_count", "interest_count",
    "primary_image_url", "primary_image_alt",
    "primary_image_caption_generated",
    "all_image_urls", "all_image_alts", "image_count",
    "image_source_status", "image_uniqueness_note",
    "source_title", "source_meta_description",
    "source_summary_raw", "source_included_items_raw",
    "source_highlights_raw", "source_location_raw",
    "source_accommodation_raw", "source_meals_raw",
    "seo_title", "seo_h1", "seo_meta_description",
    "excerpt_card", "excerpt_category",
    "body_intro", "body_main", "body_best_for", "body_why_this_retreat",
    "body_value_summary", "body_location_blurb",
    "body_accommodation_blurb", "body_meals_blurb",
    "body_room_type_blurb", "body_cta_soft",
    "faq_1_q", "faq_1_a", "faq_2_q", "faq_2_a",
    "internal_link_anchor_primary", "internal_link_anchor_secondary",
    "uniqueness_angle", "duplicate_cluster_key",
    "prohibited_claims_check", "editorial_status",
    "last_generated_at", "notes",
]

# Fields we intentionally leave empty (generated later)
SKIP_GROUPS = {
    "Generated SEO", "Generated Content", "Generated FAQ",
    "Internal Linking",
}
SKIP_FIELDS = {
    "seo_title", "seo_h1", "seo_meta_description",
    "excerpt_card", "excerpt_category",
    "body_intro", "body_main", "body_best_for", "body_why_this_retreat",
    "body_value_summary", "body_location_blurb",
    "body_accommodation_blurb", "body_meals_blurb",
    "body_room_type_blurb", "body_cta_soft",
    "faq_1_q", "faq_1_a", "faq_2_q", "faq_2_a",
    "internal_link_anchor_primary", "internal_link_anchor_secondary",
    "primary_image_caption_generated",
    "prohibited_claims_check", "editorial_status",
    "last_generated_at", "notes",
}

# ---------------------------------------------------------------------------
# Firecrawl helpers
# ---------------------------------------------------------------------------

def firecrawl_scrape(url: str, retries: int = 3) -> dict:
    """Call Firecrawl /scrape endpoint and return the result data."""
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {FIRECRAWL_API_KEY}",
    }
    payload = {
        "url": url,
        "formats": ["markdown", "links"],
        "onlyMainContent": False,
    }
    for attempt in range(retries):
        try:
            resp = requests.post(
                f"{FIRECRAWL_BASE}/scrape",
                headers=headers,
                json=payload,
                timeout=60,
            )
            if resp.status_code == 429:
                wait = 2 ** (attempt + 1)
                print(f"  Rate limited, waiting {wait}s...")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            if data.get("success"):
                return data.get("data", {})
            else:
                print(f"  Firecrawl error: {data}")
                return {}
        except requests.exceptions.RequestException as e:
            wait = 2 ** (attempt + 1)
            print(f"  Request error ({e}), retrying in {wait}s...")
            time.sleep(wait)
    return {}


# ---------------------------------------------------------------------------
# Step 1: Paginate listing pages → collect detail URLs
# ---------------------------------------------------------------------------

def extract_retreat_urls_from_markdown(markdown: str, links: list) -> list[str]:
    """Extract retreat detail page URLs from listing page content."""
    urls = set()
    # Links from Firecrawl links array
    for link in (links or []):
        if isinstance(link, str) and "/r/" in link and "bookretreats.com" in link:
            urls.add(link.split("?")[0])
    # Also scan markdown for /r/ links
    for match in re.finditer(r'https://(?:www\.)?bookretreats\.com/r/[^\s\)\]"]+', markdown or ""):
        url = match.group(0).split("?")[0].rstrip(")")
        urls.add(url)
    return sorted(urls)


def collect_all_detail_urls() -> list[tuple[str, str]]:
    """Paginate through listing pages and collect all retreat detail URLs.

    Returns list of (detail_url, listing_page_url) tuples.
    """
    all_entries = []
    seen = set()
    page = 1

    while True:
        listing_url = BASE_LISTING_URL.format(page=page)
        print(f"[Page {page}] Scraping listing: {listing_url}")
        data = firecrawl_scrape(listing_url)

        if not data:
            print(f"  No data returned for page {page}, stopping pagination.")
            break

        markdown = data.get("markdown", "")
        links = data.get("links", [])
        detail_urls = extract_retreat_urls_from_markdown(markdown, links)

        if not detail_urls:
            print(f"  No retreat URLs found on page {page}, stopping.")
            break

        new_count = 0
        for url in detail_urls:
            if url not in seen:
                seen.add(url)
                all_entries.append((url, listing_url))
                new_count += 1

        print(f"  Found {len(detail_urls)} URLs ({new_count} new). Total: {len(all_entries)}")

        if new_count == 0:
            print("  No new URLs, stopping pagination.")
            break

        page += 1
        time.sleep(1)  # polite delay

    return all_entries


# ---------------------------------------------------------------------------
# Step 2: Parse a detail page markdown into schema fields
# ---------------------------------------------------------------------------

def extract_between(text: str, start_marker: str, end_marker: str | None = None) -> str:
    """Extract text between markers in markdown."""
    idx = text.find(start_marker)
    if idx == -1:
        return ""
    content = text[idx + len(start_marker):]
    if end_marker:
        end_idx = content.find(end_marker)
        if end_idx != -1:
            content = content[:end_idx]
    return content.strip()


def parse_duration(text: str) -> tuple[int | None, int | None]:
    """Extract duration days and nights from text like '7 Days / 6 Nights'."""
    days = nights = None
    m = re.search(r'(\d+)\s*[Dd]ays?', text)
    if m:
        days = int(m.group(1))
    m = re.search(r'(\d+)\s*[Nn]ights?', text)
    if m:
        nights = int(m.group(1))
    if days and not nights:
        nights = days - 1
    if nights and not days:
        days = nights + 1
    return days, nights


def parse_price(text: str) -> tuple[float | None, float | None]:
    """Extract price and deposit from text."""
    price = deposit = None
    # Look for "From $XXX" or "US$XXX" or "$XXX"
    price_patterns = [
        r'[Ff]rom\s*\$\s*([\d,]+)',
        r'US\$\s*([\d,]+)',
        r'\$\s*([\d,]+)',
    ]
    for pat in price_patterns:
        m = re.search(pat, text)
        if m:
            price = float(m.group(1).replace(",", ""))
            break
    # Deposit
    m = re.search(r'[Dd]eposit[:\s]*\$?\s*([\d,]+)', text)
    if m:
        deposit = float(m.group(1).replace(",", ""))
    return price, deposit


def parse_rating_reviews(text: str) -> tuple[float | None, int | None]:
    """Extract rating and review count."""
    rating = reviews = None
    m = re.search(r'(\d+\.?\d*)\s*/?\s*5?\s*(?:\(|from|based on)?\s*(\d+)\s*reviews?', text, re.IGNORECASE)
    if m:
        rating = float(m.group(1))
        reviews = int(m.group(2))
    else:
        m = re.search(r'(\d+\.?\d*)\s*/\s*5', text)
        if m:
            rating = float(m.group(1))
        m = re.search(r'(\d+)\s*reviews?', text, re.IGNORECASE)
        if m:
            reviews = int(m.group(1))
    return rating, reviews


def compute_duration_bucket(days: int | None) -> str:
    if not days:
        return ""
    if days <= 3:
        return "1-3 days"
    if days <= 7:
        return "4-7 days"
    if days <= 14:
        return "8-14 days"
    if days <= 21:
        return "15-21 days"
    return "22+ days"


def compute_price_bucket(price: float | None) -> str:
    if price is None:
        return ""
    if price < 300:
        return "Under $300"
    if price < 700:
        return "$300-$699"
    if price < 1200:
        return "$700-$1199"
    if price < 2000:
        return "$1200-$1999"
    return "$2000+"


def compute_room_privacy(room_type: str) -> str:
    rt = room_type.lower()
    if "private" in rt:
        return "private"
    if "shared" in rt or "dorm" in rt:
        return "shared"
    if "semi" in rt:
        return "semi-private"
    return ""


def check_boolean_field(text: str, keywords: list[str]) -> str:
    """Check if any keyword appears in text, return TRUE/FALSE."""
    text_lower = text.lower()
    for kw in keywords:
        if kw.lower() in text_lower:
            return "TRUE"
    return "FALSE"


def extract_images(markdown: str) -> tuple[str, str, list[str], list[str]]:
    """Extract image URLs and alt texts from markdown."""
    pattern = r'!\[([^\]]*)\]\(([^)]+)\)'
    matches = re.findall(pattern, markdown or "")
    urls = []
    alts = []
    for alt, url in matches:
        if url and not url.endswith('.svg'):
            urls.append(url)
            alts.append(alt or "")
    primary_url = urls[0] if urls else ""
    primary_alt = alts[0] if alts else ""
    return primary_url, primary_alt, urls, alts


def extract_location(text: str) -> dict:
    """Extract location components from markdown."""
    loc = {"country": "Indonesia", "region": "Bali", "city": "", "neighborhood": ""}

    # Common Bali locations
    bali_cities = [
        "Ubud", "Seminyak", "Canggu", "Kuta", "Sanur", "Nusa Dua",
        "Uluwatu", "Jimbaran", "Lovina", "Amed", "Sidemen", "Tabanan",
        "Tegallalang", "Gianyar", "Munduk", "Candidasa", "Padangbai",
        "Denpasar", "Kintamani", "Tegalalang",
    ]
    bali_neighborhoods = [
        "Penestanan", "Nyuh Kuning", "Tegallalang", "Mas", "Berawa",
        "Batu Bolong", "Echo Beach", "Pererenan",
    ]

    text_lower = text.lower()
    for city in bali_cities:
        if city.lower() in text_lower:
            loc["city"] = city
            break
    for nb in bali_neighborhoods:
        if nb.lower() in text_lower:
            loc["neighborhood"] = nb
            break

    parts = [loc["city"], loc["region"], loc["country"]]
    loc["location_full"] = ", ".join(p for p in parts if p)
    return loc


def extract_yoga_styles(text: str) -> str:
    """Extract yoga style tags from text."""
    styles = [
        "Hatha", "Vinyasa", "Yin", "Ashtanga", "Kundalini", "Restorative",
        "Power", "Iyengar", "Bikram", "Nidra", "Pranayama", "Tantra",
        "Aerial", "Acro", "Flow",
    ]
    found = []
    text_lower = text.lower()
    for s in styles:
        if s.lower() in text_lower:
            found.append(s.lower())
    return " | ".join(found) if found else ""


def extract_audience_tags(text: str) -> str:
    """Extract audience tags from text."""
    audiences = [
        ("solo traveler", "solo travelers"),
        ("beginner", "beginners"),
        ("couple", "couples"),
        ("women", "women"),
        ("senior", "seniors"),
        ("family", "families"),
        ("all level", "all levels"),
    ]
    found = []
    text_lower = text.lower()
    for kw, label in audiences:
        if kw in text_lower:
            found.append(label)
    return " | ".join(found) if found else ""


def extract_intent_tags(text: str) -> str:
    """Extract intent tags from text."""
    intents = [
        "relaxation", "detox", "healing", "wellness", "spiritual",
        "adventure", "culture", "meditation", "fitness", "weight loss",
        "stress relief", "transformation", "self-discovery", "mindfulness",
    ]
    found = []
    text_lower = text.lower()
    for intent in intents:
        if intent in text_lower:
            found.append(intent)
    return " | ".join(found) if found else ""


def extract_badges(text: str) -> str:
    """Extract badge-like labels from text."""
    badge_keywords = [
        "FREE Cancellation", "Free Cancellation", "Eco-friendly",
        "Staff Pick", "Gold Host", "Popular", "Best Seller",
        "Top Rated", "Bestseller",
    ]
    found = []
    for b in badge_keywords:
        if b.lower() in text.lower():
            found.append(b)
    return " | ".join(found) if found else ""


def extract_host_name(text: str) -> str:
    """Try to extract host/organizer name."""
    patterns = [
        r'[Oo]rganized by\s+([^\n|]+)',
        r'[Hh]osted by\s+([^\n|]+)',
        r'[Oo]rganizer[:\s]+([^\n|]+)',
    ]
    for pat in patterns:
        m = re.search(pat, text)
        if m:
            return m.group(1).strip().strip("*").strip()
    return ""


def extract_interest_count(text: str) -> int | None:
    """Extract interest/save count."""
    m = re.search(r'(\d+)\s*(?:people|travelers?|users?)\s*(?:interested|saved|viewed)', text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def extract_meals_info(text: str) -> tuple[str, str]:
    """Extract meals included and meal style."""
    meals_included = ""
    meal_style = ""

    # Look for meal-related sections
    meal_keywords = []
    text_lower = text.lower()
    if "breakfast" in text_lower:
        meal_keywords.append("Breakfast")
    if "lunch" in text_lower:
        meal_keywords.append("Lunch")
    if "dinner" in text_lower:
        meal_keywords.append("Dinner")
    if "all meals" in text_lower or "3 meals" in text_lower or "three meals" in text_lower:
        meal_keywords = ["Breakfast", "Lunch", "Dinner"]
    meals_included = ", ".join(meal_keywords)

    styles = []
    if "vegetarian" in text_lower:
        styles.append("vegetarian")
    if "vegan" in text_lower:
        styles.append("vegan")
    if "organic" in text_lower:
        styles.append("organic")
    if "plant-based" in text_lower:
        styles.append("plant-based")
    if "gluten-free" in text_lower or "gluten free" in text_lower:
        styles.append("gluten-free")
    meal_style = "-friendly" if not styles else ", ".join(styles) + "-friendly"
    if meal_style == "-friendly":
        meal_style = ""

    return meals_included, meal_style


def extract_room_type(text: str) -> str:
    """Extract room type from text."""
    text_lower = text.lower()
    types = [
        ("private room", "Private Room"),
        ("private villa", "Private Villa"),
        ("shared room", "Shared Room"),
        ("shared dorm", "Shared Dormitory"),
        ("dormitory", "Shared Dormitory"),
        ("double room", "Double Room"),
        ("single room", "Single Room"),
        ("twin room", "Twin Room"),
        ("deluxe room", "Deluxe Room"),
        ("bungalow", "Bungalow"),
        ("suite", "Suite"),
        ("villa", "Villa"),
    ]
    for kw, label in types:
        if kw in text_lower:
            return label
    return ""


def extract_accommodation_style(text: str) -> str:
    """Extract accommodation style from text."""
    text_lower = text.lower()
    descriptors = []
    if "eco" in text_lower:
        descriptors.append("Eco")
    if "luxury" in text_lower or "luxurious" in text_lower:
        descriptors.append("luxury")
    if "boutique" in text_lower:
        descriptors.append("boutique")
    if "jungle" in text_lower:
        descriptors.append("jungle")
    if "beachfront" in text_lower or "beach front" in text_lower:
        descriptors.append("beachfront")
    if "rice field" in text_lower or "rice paddy" in text_lower:
        descriptors.append("rice-field")
    if "villa" in text_lower:
        descriptors.append("villa")
    if "resort" in text_lower:
        descriptors.append("resort")
    if "homestay" in text_lower:
        descriptors.append("homestay")
    if descriptors:
        return " ".join(descriptors[:3]) + " retreat"
    return ""


def extract_section_text(markdown: str, heading: str) -> str:
    """Extract text under a markdown heading."""
    pattern = rf'(?:^|\n)#+\s*{re.escape(heading)}[^\n]*\n(.*?)(?=\n#+\s|\Z)'
    m = re.search(pattern, markdown, re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return ""


def extract_included_items(text: str) -> str:
    """Extract included items as pipe-separated list."""
    # Look for "What's included" or "Inclusions" section
    section = ""
    for heading in ["included", "inclusion", "what's included", "what is included", "package include"]:
        section = extract_section_text(text, heading)
        if section:
            break

    if not section:
        # Try to find bullet lists after "included" keyword
        m = re.search(r'(?:included|inclusions?)[:\s]*\n((?:\s*[-*•]\s*[^\n]+\n?)+)', text, re.IGNORECASE)
        if m:
            section = m.group(1)

    if section:
        items = re.findall(r'[-*•]\s*([^\n]+)', section)
        if items:
            return " | ".join(item.strip() for item in items[:20])
    return ""


def parse_detail_page(url: str, markdown: str, listing_page_url: str) -> dict:
    """Parse a detail page's markdown content into schema fields."""
    row = {col: "" for col in ALL_COLUMNS}

    # --- Source fields ---
    row["source_site"] = "bookretreats.com"
    row["source_listing_page"] = listing_page_url
    row["source_url"] = url
    row["canonical_url"] = url
    row["source_lang"] = "en"
    row["source_last_checked_at"] = NOW_ISO
    row["source_status"] = "active"

    # --- Slug & Identity ---
    slug_match = re.search(r'/r/(.+?)(?:\?|$)', url)
    slug = slug_match.group(1).rstrip("/") if slug_match else ""
    row["slug"] = slug
    row["meta_keywords"] = slug

    # --- Taxonomy (fixed for this listing URL) ---
    row["parent_category_slug"] = "affordable-yoga-retreats-bali"
    row["listing_category"] = "Affordable Yoga Retreats in Bali"

    # --- Source Copy fields ---
    # Title: usually first heading
    title_m = re.search(r'^#\s+(.+)', markdown, re.MULTILINE)
    if not title_m:
        title_m = re.search(r'^##\s+(.+)', markdown, re.MULTILINE)
    row["source_title"] = title_m.group(1).strip() if title_m else ""

    # Meta description from the first paragraph-ish text
    first_para = ""
    for line in markdown.split("\n"):
        line = line.strip()
        if line and not line.startswith("#") and not line.startswith("!") and not line.startswith("[") and len(line) > 40:
            first_para = line[:300]
            break
    row["source_meta_description"] = first_para

    # Summary
    for heading in ["overview", "about", "description", "summary"]:
        summary = extract_section_text(markdown, heading)
        if summary:
            row["source_summary_raw"] = summary[:2000]
            break

    if not row["source_summary_raw"] and first_para:
        row["source_summary_raw"] = first_para[:2000]

    # Included items
    row["source_included_items_raw"] = extract_included_items(markdown)

    # Highlights
    for heading in ["highlight", "what makes", "why choose", "key feature"]:
        hl = extract_section_text(markdown, heading)
        if hl:
            row["source_highlights_raw"] = hl[:1000]
            break

    # Location raw
    for heading in ["location", "where", "getting there", "venue"]:
        loc_text = extract_section_text(markdown, heading)
        if loc_text:
            row["source_location_raw"] = loc_text[:1000]
            break

    # Accommodation raw
    for heading in ["accommodation", "rooms", "stay", "lodging"]:
        acc_text = extract_section_text(markdown, heading)
        if acc_text:
            row["source_accommodation_raw"] = acc_text[:1000]
            break

    # Meals raw
    for heading in ["meal", "food", "cuisine", "dining"]:
        meals_text = extract_section_text(markdown, heading)
        if meals_text:
            row["source_meals_raw"] = meals_text[:1000]
            break

    # --- Geo ---
    loc = extract_location(markdown)
    row["country"] = loc["country"]
    row["region"] = loc["region"]
    row["city"] = loc["city"]
    row["neighborhood"] = loc["neighborhood"]
    row["location_full"] = loc["location_full"]

    # --- Taxonomy tags ---
    row["retreat_type_primary"] = "Yoga Retreat"
    # Check for secondary types
    secondary_types = [
        ("wellness", "Wellness Retreat"),
        ("meditation", "Meditation Retreat"),
        ("detox", "Detox Retreat"),
        ("surf", "Surf Retreat"),
        ("healing", "Healing Retreat"),
        ("adventure", "Adventure Retreat"),
    ]
    for kw, label in secondary_types:
        if kw in markdown.lower():
            row["retreat_type_secondary"] = label
            break

    row["yoga_style_tags"] = extract_yoga_styles(markdown)
    row["audience_tags"] = extract_audience_tags(markdown)
    row["intent_tags"] = extract_intent_tags(markdown)
    row["badges"] = extract_badges(markdown)

    # --- Boolean Attributes ---
    row["free_cancellation"] = check_boolean_field(markdown, ["free cancellation"])
    row["eco_friendly"] = check_boolean_field(markdown, ["eco-friendly", "eco friendly", "sustainable", "eco retreat"])
    row["staff_pick"] = check_boolean_field(markdown, ["staff pick"])
    row["gold_host"] = check_boolean_field(markdown, ["gold host"])
    row["popular"] = check_boolean_field(markdown, ["popular", "best seller", "bestseller"])
    row["airport_transfer"] = check_boolean_field(markdown, ["airport transfer", "airport pickup", "airport shuttle"])
    row["wifi"] = check_boolean_field(markdown, ["wi-fi", "wifi", "wireless internet"])
    row["pool"] = check_boolean_field(markdown, ["swimming pool", "pool"])
    row["spa"] = check_boolean_field(markdown, ["spa treatment", "spa service", "massage"])
    row["surfing"] = check_boolean_field(markdown, ["surfing", "surf lesson", "surf trip"])
    row["meditation"] = check_boolean_field(markdown, ["meditation", "mindfulness"])

    # --- Offer ---
    days, nights = parse_duration(markdown)
    row["duration_days"] = str(days) if days else ""
    row["duration_nights"] = str(nights) if nights else ""
    row["duration_bucket"] = compute_duration_bucket(days)

    price, deposit = parse_price(markdown)
    row["price_from_usd"] = str(int(price)) if price else ""
    row["deposit_usd"] = str(int(deposit)) if deposit else ""
    row["currency"] = "USD"
    row["price_bucket"] = compute_price_bucket(price)

    # --- Accommodation ---
    room = extract_room_type(markdown)
    row["room_type"] = room
    row["room_privacy"] = compute_room_privacy(room)
    row["accommodation_style"] = extract_accommodation_style(markdown)

    # --- Meals ---
    meals_included, meal_style = extract_meals_info(markdown)
    row["meals_included"] = meals_included
    row["meal_style"] = meal_style

    # --- Social ---
    row["host_name"] = extract_host_name(markdown)
    rating, reviews = parse_rating_reviews(markdown)
    row["rating"] = str(rating) if rating else ""
    row["reviews_count"] = str(reviews) if reviews else ""
    interest = extract_interest_count(markdown)
    row["interest_count"] = str(interest) if interest else ""

    # --- Media ---
    primary_img, primary_alt, all_imgs, all_alts = extract_images(markdown)
    row["primary_image_url"] = primary_img
    row["primary_image_alt"] = primary_alt
    row["all_image_urls"] = " | ".join(all_imgs) if all_imgs else ""
    row["all_image_alts"] = " | ".join(all_alts) if all_alts else ""
    row["image_count"] = str(len(all_imgs)) if all_imgs else "0"
    row["image_source_status"] = "detail-page-enriched" if all_imgs else "missing"
    row["image_uniqueness_note"] = (
        "Uses retreat-specific hero plus gallery images" if len(all_imgs) > 1
        else "Single image only" if len(all_imgs) == 1
        else ""
    )

    # --- Derived fields ---
    city_key = (row["city"] or "bali").lower()
    days_key = row["duration_days"] or "?"
    price_key = row["price_from_usd"] or "?"
    audience_key = (row["audience_tags"].split("|")[0].strip() if row["audience_tags"] else "general")
    row["duplicate_cluster_key"] = f"{city_key}|{days_key}|{price_key}|{audience_key}"

    # Uniqueness angle
    parts = []
    if row["audience_tags"]:
        parts.append(row["audience_tags"].split("|")[0].strip())
    if row["city"]:
        parts.append(row["city"])
    parts.append("yoga stay")
    if row["intent_tags"]:
        parts.append(f"with {row['intent_tags'].split('|')[0].strip()} angle")
    row["uniqueness_angle"] = " ".join(parts) if parts else slug.replace("-", " ")

    return row


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def main():
    if not FIRECRAWL_API_KEY:
        print("ERROR: FIRECRAWL_API_KEY environment variable is not set.")
        print("Export it before running: export FIRECRAWL_API_KEY='fc-...'")
        sys.exit(1)

    print("=" * 60)
    print("Bali Retreat Scraper — BookRetreats.com → CSV")
    print("=" * 60)

    # Step 1: Collect detail URLs from listing pages
    print("\n--- Step 1: Collecting retreat detail URLs ---")
    detail_entries = collect_all_detail_urls()
    print(f"\nTotal unique retreat URLs collected: {len(detail_entries)}")

    if not detail_entries:
        print("No retreat URLs found. Exiting.")
        sys.exit(1)

    # Save URLs for reference
    with open("retreat_urls.txt", "w") as f:
        for url, listing_url in detail_entries:
            f.write(f"{url}\t{listing_url}\n")
    print(f"URLs saved to retreat_urls.txt")

    # Step 2: Scrape each detail page
    print("\n--- Step 2: Scraping detail pages ---")
    rows = []
    for i, (url, listing_page_url) in enumerate(detail_entries, 1):
        print(f"\n[{i}/{len(detail_entries)}] Scraping: {url}")
        data = firecrawl_scrape(url)
        if not data:
            print(f"  SKIP: No data returned")
            continue

        markdown = data.get("markdown", "")
        if not markdown:
            print(f"  SKIP: Empty markdown")
            continue

        # Save raw markdown for debugging
        os.makedirs("raw_pages", exist_ok=True)
        safe_name = re.sub(r'[^\w\-]', '_', url.split("/r/")[-1] if "/r/" in url else url[-50:])
        with open(f"raw_pages/{safe_name}.md", "w") as f:
            f.write(markdown)

        row = parse_detail_page(url, markdown, listing_page_url)
        rows.append(row)
        print(f"  OK: {row['source_title'][:60]}... | {row['city']} | {row['duration_days']}d | ${row['price_from_usd']}")

        time.sleep(1)  # polite delay

    # Step 3: Write CSV
    print(f"\n--- Step 3: Writing CSV ({len(rows)} retreats) ---")
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=ALL_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    print(f"CSV written to {OUTPUT_CSV}")
    print(f"Done! {len(rows)} retreats scraped and mapped to schema.")


if __name__ == "__main__":
    main()
