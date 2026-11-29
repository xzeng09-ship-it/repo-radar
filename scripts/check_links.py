#!/usr/bin/env python3
"""Check internal links in the generated static site."""

from __future__ import annotations

import argparse
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        for key in ("href", "src"):
            value = values.get(key)
            if value:
                self.links.append(value)


def resolve_link(dist: Path, link: str) -> Path | None:
    parsed = urlsplit(link)
    if parsed.scheme or parsed.netloc or link.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    path = unquote(parsed.path)
    if not path:
        return None
    if path.startswith("/"):
        target = dist / path.lstrip("/")
    else:
        target = dist / path
    if path.endswith("/"):
        target = target / "index.html"
    if not target.suffix and target.is_dir():
        target = target / "index.html"
    return target


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dist", nargs="?", default="site/dist")
    args = parser.parse_args()
    dist = Path(args.dist).resolve()
    if not dist.is_dir():
        raise SystemExit(f"dist not found: {dist}")
    failures: list[str] = []
    checked = 0
    for html in dist.rglob("*.html"):
        parser_obj = LinkParser()
        parser_obj.feed(html.read_text(encoding="utf-8", errors="replace"))
        for link in parser_obj.links:
            target = resolve_link(dist, link)
            if target is None:
                continue
            checked += 1
            if not target.exists():
                failures.append(f"{html.relative_to(dist)} -> {link} (missing {target.relative_to(dist)})")
    print(f"[links] checked={checked} broken={len(failures)}")
    for failure in failures[:20]:
        print("  " + failure)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
