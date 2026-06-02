#!/usr/bin/env python3
"""
Fetch Luma event data (no API key required).

Usage:
    python3 luma_fetch.py <event_url_or_slug>
    python3 luma_fetch.py https://luma.com/zph1l8hh
    python3 luma_fetch.py zph1l8hh
"""

import json
import os
import re
import sys
from typing import Any

import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "accept": "application/json",
    "origin": "https://lu.ma",
}


# --------------------------------------------------------------------------- #
# Fetch
# --------------------------------------------------------------------------- #

def extract_slug(url_or_slug: str) -> str:
    url_or_slug = url_or_slug.strip().rstrip("/")
    m = re.match(r"https?://(?:lu\.ma|luma\.com)/([^/?#]+)", url_or_slug)
    return m.group(1) if m else url_or_slug


def fetch_page_data(slug: str) -> dict[str, Any]:
    """Scrape __NEXT_DATA__ from the event page to get api_id + basic info."""
    resp = requests.get(
        f"https://lu.ma/{slug}",
        headers={**HEADERS, "accept": "text/html"},
        timeout=15,
    )
    resp.raise_for_status()
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        resp.text,
        re.DOTALL,
    )
    if not m:
        raise ValueError("Could not find __NEXT_DATA__ on page")
    return json.loads(m.group(1))["props"]["pageProps"]["initialData"]["data"]


def fetch_event_detail(event_api_id: str, slug: str) -> dict[str, Any]:
    """Hit the internal /event/get endpoint to get description_mirror and more."""
    resp = requests.get(
        "https://api.lu.ma/event/get",
        params={"event_api_id": event_api_id},
        headers={**HEADERS, "referer": f"https://lu.ma/{slug}"},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()


# --------------------------------------------------------------------------- #
# description_mirror / description_json parser (ProseMirror / TipTap)
# --------------------------------------------------------------------------- #

def _marks_wrap(marks: list[dict]) -> tuple[str, str]:
    pre, suf = "", ""
    for mark in marks:
        t = mark.get("type", "")
        if t == "bold":
            pre += "**"; suf = "**" + suf
        elif t == "italic":
            pre += "_"; suf = "_" + suf
        elif t == "code":
            pre += "`"; suf = "`" + suf
        elif t == "link":
            href = mark.get("attrs", {}).get("href", "")
            pre += "["; suf = f"]({href})" + suf
    return pre, suf


def _render_node(node: dict, list_depth: int = 0) -> str:
    t = node.get("type", "")
    children = node.get("content", [])

    if t == "text":
        text = node.get("text", "")
        marks = node.get("marks", [])
        if marks:
            pre, suf = _marks_wrap(marks)
            return f"{pre}{text}{suf}"
        return text

    if t == "hard_break":
        return "\n"

    if t == "paragraph":
        return "".join(_render_node(c, list_depth) for c in children) + "\n\n"

    if t == "heading":
        level = node.get("attrs", {}).get("level", 2)
        inner = "".join(_render_node(c) for c in children)
        return "#" * level + " " + inner + "\n\n"

    if t == "bulletList":
        return "".join(_render_node(c, list_depth + 1) for c in children)

    if t == "orderedList":
        parts = []
        for i, child in enumerate(children, 1):
            inner = "".join(
                _render_node(c, list_depth) for c in child.get("content", [])
            ).strip()
            parts.append("  " * list_depth + f"{i}. " + inner)
        return "\n".join(parts) + "\n\n"

    if t == "listItem":
        inner = "".join(_render_node(c, list_depth) for c in children).strip()
        return "  " * (list_depth - 1) + "- " + inner + "\n"

    if t == "blockquote":
        inner = "".join(_render_node(c) for c in children)
        return "> " + inner.replace("\n", "\n> ").rstrip("> \n") + "\n\n"

    if t == "codeBlock":
        inner = "".join(_render_node(c) for c in children)
        return f"```\n{inner}\n```\n\n"

    if t == "image":
        attrs = node.get("attrs", {})
        return f"![{attrs.get('alt') or ''}]({attrs.get('src', '')})\n\n"

    if t == "doc":
        return "".join(_render_node(c) for c in children)

    return "".join(_render_node(c) for c in children)


def parse_description(doc: dict) -> str:
    return _render_node(doc).strip()


def extract_images(doc: dict) -> list[dict[str, Any]]:
    images = []

    def walk(node: dict):
        if node.get("type") == "image":
            attrs = node.get("attrs", {})
            images.append({
                "src": attrs.get("src"),
                "alt": attrs.get("alt"),
                "width": attrs.get("width"),
                "height": attrs.get("height"),
            })
        for child in node.get("content", []):
            walk(child)

    walk(doc)
    return images


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #

def process_event(url_or_slug: str) -> dict[str, Any]:
    slug = extract_slug(url_or_slug)

    page = fetch_page_data(slug)
    event = page.get("event", {})
    event_api_id = page.get("api_id") or event.get("api_id")

    detail = fetch_event_detail(event_api_id, slug)

    doc = detail.get("description_mirror") or detail.get("description_json")
    description_md = parse_description(doc) if doc else ""
    images = extract_images(doc) if doc else []

    # Cover image is on the event object from page data
    cover_url = event.get("cover_url") or page.get("cover_image", {}).get("url")

    return {
        "api_id": event_api_id,
        "name": event.get("name"),
        "url": event.get("url"),
        "start_at": event.get("start_at"),
        "end_at": event.get("end_at"),
        "timezone": event.get("timezone"),
        "cover_url": cover_url,
        "location": event.get("geo_address_info"),
        "hosts": [
            {"name": h.get("name"), "avatar_url": h.get("avatar_url")}
            for h in detail.get("hosts", [])
        ],
        "description_markdown": description_md,
        "description_json": doc,
        "images": images,
    }


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 luma_fetch.py <event_url_or_slug>")
        sys.exit(1)

    url_or_slug = sys.argv[1]
    print(f"Fetching: {url_or_slug}\n")

    try:
        data = process_event(url_or_slug)
    except requests.HTTPError as e:
        print(f"HTTP error: {e.response.status_code} — {e.response.text}")
        sys.exit(1)

    print(f"Event:    {data['name']}")
    print(f"ID:       {data['api_id']}")
    print(f"Start:    {data['start_at']}")
    print(f"End:      {data['end_at']}")
    print(f"Cover:    {data['cover_url']}")
    if data["location"]:
        loc = data["location"]
        print(f"Location: {loc.get('full_address') or loc.get('address', '')}")
    if data["hosts"]:
        print(f"Hosts:    {', '.join(h['name'] for h in data['hosts'] if h.get('name'))}")

    print(f"\n--- Description ---\n")
    print(data["description_markdown"])

    if data["images"]:
        print(f"\n--- Images ({len(data['images'])}) ---")
        for i, img in enumerate(data["images"], 1):
            dims = f"  {img['width']}×{img['height']}" if img.get("width") else ""
            print(f"  {i}. {img['src']}{dims}")

    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "event_output.json")
    with open(out_path, "w") as f:
        json.dump(data, f, indent=2, default=str)
    print(f"\nFull data → {out_path}")


if __name__ == "__main__":
    main()
