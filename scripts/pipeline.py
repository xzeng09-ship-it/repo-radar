#!/usr/bin/env python3
"""Build the public GitHub tools radar.

Small validation:
    python scripts/pipeline.py --limit 20 --mock --fixture data/fixtures/sample.json

Production:
    python scripts/pipeline.py --limit 240
"""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
import yaml

from llm_client import (
    AUDIENCE,
    SummaryClient,
    heuristic_categories,
    heuristic_summary,
    text_hash,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
SNAPSHOT_DIR = DATA_DIR / "snapshots"
MONTHLY_DIR = DATA_DIR / "monthly"
SITE_DATA_DIR = ROOT / "site" / "src" / "data"
SITE_PUBLIC_DIR = ROOT / "site" / "public"
SUMMARY_PATH = DATA_DIR / "summaries.json"
API = "https://api.github.com"
USER_AGENT = "repo-radar-site/1.0"
UTC = timezone.utc


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        value = yaml.safe_load(handle) or {}
    return value if isinstance(value, dict) else {}


def load_config() -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    site = read_yaml(CONFIG_DIR / "site.yaml")
    categories_doc = read_yaml(CONFIG_DIR / "categories.yaml")
    filters = read_yaml(CONFIG_DIR / "filters.yaml")
    categories = categories_doc.get("categories") or []
    if not isinstance(categories, list):
        raise ValueError("config/categories.yaml: categories must be a list")
    seen: set[str] = set()
    for category in categories:
        category_id = str(category.get("id") or "").strip()
        if not re.fullmatch(r"[a-z0-9-]+", category_id):
            raise ValueError(f"invalid category id: {category_id!r}")
        if category_id in seen:
            raise ValueError(f"duplicate category id: {category_id}")
        seen.add(category_id)
        if not category.get("name"):
            raise ValueError(f"category {category_id} is missing name")
    return site, categories, filters


def clean(value: Any, limit: int = 0) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit].rstrip() if limit and len(text) > limit else text


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def slug_for(full_name: str) -> str:
    return full_name.replace("/", "--")


def normalize_project(item: dict[str, Any]) -> dict[str, Any] | None:
    full_name = clean(item.get("full_name") or item.get("nameWithOwner"))
    if "/" not in full_name:
        return None
    owner, name = full_name.split("/", 1)
    topics = item.get("topics") or []
    if not isinstance(topics, list):
        topics = []
    license_value = item.get("license")
    if isinstance(license_value, dict):
        license_value = license_value.get("spdx_id") or license_value.get("name")
    avatar = item.get("avatar_url") or item.get("owner", {}).get("avatar_url") if isinstance(item.get("owner"), dict) else item.get("avatar_url")
    return {
        "full_name": full_name,
        "slug": slug_for(full_name),
        "owner": owner,
        "name": name,
        "avatar_url": avatar or f"https://github.com/{owner}.png?size=96",
        "description": clean(item.get("description") or "", 1000),
        "topics": [clean(topic, 50) for topic in topics if clean(topic)],
        "language": clean(item.get("language") or "", 40),
        "license": clean(license_value or "", 40),
        "stars": int(item.get("stargazers_count") or item.get("stars") or 0),
        "forks": int(item.get("forks_count") or item.get("forks") or 0),
        "open_issues": int(item.get("open_issues_count") or item.get("open_issues") or 0),
        "created_at": clean(item.get("created_at") or "", 40),
        "pushed_at": clean(item.get("pushed_at") or "", 40),
        "html_url": clean(item.get("html_url") or f"https://github.com/{full_name}", 300),
        "is_fork": bool(item.get("fork", False)),
        "archived": bool(item.get("archived", False)),
        "readme_excerpt": clean(item.get("readme_excerpt") or "", 4000),
        "zh": clean(item.get("zh") or item.get("summary_cn") or "", 120),
    }


def is_blocked(project: dict[str, Any], filters: dict[str, Any]) -> bool:
    text = f"{project['full_name']} {project['description']} {' '.join(project['topics'])}".lower()
    for keyword in filters.get("exclude_keywords") or []:
        value = str(keyword).strip().lower()
        if value and re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", text):
            return True
    topic_set = {str(topic).lower() for topic in project["topics"]}
    blocked_topics = {str(topic).lower() for topic in filters.get("exclude_topics") or []}
    if topic_set & blocked_topics:
        return True
    owner = project["owner"].lower()
    blocked_owners = {str(value).lower() for value in filters.get("exclude_owners") or []}
    return owner in blocked_owners


def parse_date(value: str | None, fallback: date) -> date:
    if not value:
        return fallback
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"invalid date: {value}") from exc


# ---------------------------------------------------------------------------
# GitHub
# ---------------------------------------------------------------------------


class GitHub:
    def __init__(self, token: str | None, timeout: int = 30) -> None:
        self.session = requests.Session()
        self.timeout = timeout
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.session.headers.update(headers)
        self.token = bool(token)

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = path if path.startswith("http") else f"{API}{path}"
        for attempt in range(4):
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                if attempt == 3:
                    raise
                print(f"[github] request retry ({exc})")
                time.sleep(2 ** attempt)
                continue
            if response.status_code in (403, 429):
                wait = int(response.headers.get("Retry-After") or (2 ** attempt * 5))
                print(f"[github] rate limited; waiting {wait}s")
                time.sleep(min(wait, 60))
                continue
            if response.status_code == 404:
                return None
            if response.status_code >= 500:
                if attempt == 3:
                    response.raise_for_status()
                time.sleep(2 ** attempt)
                continue
            response.raise_for_status()
            return response.json()
        return None

    def search(self, query: str, per_page: int) -> list[dict[str, Any]]:
        payload = self._get(
            "/search/repositories",
            {"q": query, "sort": "stars", "order": "desc", "per_page": per_page, "page": 1},
        )
        if not isinstance(payload, dict):
            return []
        items = payload.get("items")
        return items if isinstance(items, list) else []

    def readme(self, full_name: str, max_chars: int) -> str:
        payload = self._get(f"/repos/{full_name}/readme")
        if not isinstance(payload, dict):
            return ""
        content = payload.get("content")
        if not content:
            return ""
        try:
            raw = base64.b64decode(content).decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            return ""
        return clean(raw, max_chars)


def fetch_candidates(
    github: GitHub,
    site_config: dict[str, Any],
    data_config: dict[str, Any],
    filters: dict[str, Any],
    limit: int,
    data_date: date,
) -> list[dict[str, Any]]:
    per_page = int(data_config.get("per_page") or 100)
    ranges = site_config.get("search_ranges") or []
    top_target = max(1, int(limit * 0.8))
    new_target = max(1, limit - top_target)
    collected: dict[str, dict[str, Any]] = {}

    def add_items(items: list[dict[str, Any]]) -> None:
        for raw in items:
            project = normalize_project(raw)
            if not project:
                continue
            if project["is_fork"] or project["archived"]:
                continue
            if project["stars"] < int(filters.get("min_stars") or 0):
                continue
            if is_blocked(project, filters):
                continue
            collected[project["full_name"]] = project

    for query in ranges:
        full_query = f"{query} fork:false archived:false"
        print(f"[github] search {full_query}")
        try:
            add_items(github.search(full_query, per_page))
        except Exception as exc:  # one search failure must not kill the run
            print(f"[github] query failed {full_query}: {type(exc).__name__}")
        if len(collected) >= top_target * 2:
            break

    top_sorted = sorted(collected.values(), key=lambda item: item["stars"], reverse=True)
    top_sorted = top_sorted[:top_target]
    collected = {project["full_name"]: project for project in top_sorted}

    new_cutoff = data_date - timedelta(days=int(site_config.get("new_query_days") or 30))
    new_query = f"created:>={new_cutoff.isoformat()} stars:>=100 fork:false archived:false"
    print(f"[github] search {new_query}")
    try:
        add_items(github.search(new_query, per_page))
    except Exception as exc:
        print(f"[github] new query failed: {type(exc).__name__}")
    new_sorted = sorted(
        collected.values(),
        key=lambda item: (item["created_at"], item["stars"]),
        reverse=True,
    )[:new_target]
    for project in new_sorted:
        collected.setdefault(project["full_name"], project)

    result = sorted(collected.values(), key=lambda item: item["stars"], reverse=True)
    if len(result) < limit:
        # Fill with the freshest remaining search results, if any.
        for project in sorted(collected.values(), key=lambda item: item["pushed_at"], reverse=True):
            if len(result) >= limit:
                break
            if project["full_name"] not in {item["full_name"] for item in result}:
                result.append(project)
    return result[:limit]


# ---------------------------------------------------------------------------
# Snapshots and growth
# ---------------------------------------------------------------------------


def snapshot_path(day: date) -> Path:
    return SNAPSHOT_DIR / f"{day.isoformat()}.json"


def load_snapshots() -> dict[str, dict[str, dict[str, int]]]:
    snapshots: dict[str, dict[str, dict[str, int]]] = {}
    for path in sorted(SNAPSHOT_DIR.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        repos = payload.get("repos")
        if isinstance(repos, dict):
            snapshots[path.stem] = {
                str(name): {
                    "stars": int(values.get("stars") or 0),
                    "forks": int(values.get("forks") or 0),
                }
                for name, values in repos.items()
                if isinstance(values, dict)
            }
    return snapshots


def write_snapshot(projects: list[dict[str, Any]], data_date: date) -> None:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": data_date.isoformat(),
        "generated_at": now_iso(),
        "repos": {
            project["full_name"]: {
                "stars": project["stars"],
                "forks": project["forks"],
            }
            for project in projects
        },
    }
    path = snapshot_path(data_date)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prune_snapshots(keep_days: int, data_date: date) -> None:
    cutoff = data_date - timedelta(days=max(1, keep_days))
    for path in SNAPSHOT_DIR.glob("*.json"):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day >= cutoff:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        month_dir = MONTHLY_DIR
        month_dir.mkdir(parents=True, exist_ok=True)
        month_path = month_dir / f"{day.strftime('%Y-%m')}.json"
        existing: dict[str, Any] = {}
        if month_path.exists():
            try:
                existing = json.loads(month_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                existing = {}
        existing.update(
            {
                "month": day.strftime("%Y-%m"),
                "repos": {
                    **(
                        existing.get("repos", {})
                        if isinstance(existing.get("repos"), dict)
                        else {}
                    ),
                    **(payload.get("repos") or {}),
                },
            }
        )
        month_path.write_text(
            json.dumps(existing, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        path.unlink(missing_ok=True)


def growth_value(
    full_name: str,
    current_stars: int,
    current_date: date,
    snapshots: dict[str, dict[str, dict[str, int]]],
    days: int,
) -> int | None:
    if days == 0:
        target = current_date - timedelta(days=1)
        candidates = [
            (day, repos[full_name]["stars"])
            for day, repos in snapshots.items()
            if day < current_date.isoformat() and full_name in repos
        ]
        if not candidates:
            return None
        _, prior = max(candidates)
        return current_stars - prior
    target = current_date - timedelta(days=days)
    eligible = [
        (day, repos[full_name]["stars"])
        for day, repos in snapshots.items()
        if day <= target.isoformat() and full_name in repos
    ]
    if not eligible:
        return None
    _, prior = max(eligible)
    return current_stars - prior


def star_history(
    full_name: str,
    current_stars: int,
    current_date: date,
    snapshots: dict[str, dict[str, dict[str, int]]],
) -> list[dict[str, Any]]:
    points: dict[str, int] = {}
    for day, repos in snapshots.items():
        if day <= current_date.isoformat() and full_name in repos:
            points[day] = repos[full_name]["stars"]
    points[current_date.isoformat()] = current_stars
    return [
        {"date": day, "stars": stars}
        for day, stars in sorted(points.items())[-90:]
    ]


# ---------------------------------------------------------------------------
# Summaries and categories
# ---------------------------------------------------------------------------


def load_summary_cache() -> dict[str, dict[str, Any]]:
    if not SUMMARY_PATH.exists():
        return {}
    try:
        payload = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return payload if isinstance(payload, dict) else {}


def write_summary_cache(cache: dict[str, dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SUMMARY_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(SUMMARY_PATH)


def valid_cached(entry: dict[str, Any], category_ids: set[str]) -> bool:
    return bool(
        entry.get("title_cn")
        and entry.get("summary_cn")
        and entry.get("audience")
        and entry.get("difficulty")
        and entry.get("category") in category_ids
    )


def enrich_projects(
    projects: list[dict[str, Any]],
    category_defs: dict[str, dict[str, Any]],
    llm_config: dict[str, Any],
    github: GitHub,
    data_config: dict[str, Any],
    *,
    mock: bool,
) -> tuple[SummaryClient, dict[str, int]]:
    cache = load_summary_cache()
    category_ids = set(category_defs)
    need: list[dict[str, Any]] = []
    sources: dict[str, int] = {"cache": 0, "llm": 0, "fallback": 0}
    for project in projects:
        readme = project.get("readme_excerpt") or ""
        if not mock and not readme and github.token:
            try:
                readme = github.readme(
                    project["full_name"],
                    int(data_config.get("readme_chars") or 4000),
                )
                project["readme_excerpt"] = readme
            except Exception as exc:  # noqa: BLE001
                print(f"[readme] skipped {project['full_name']}: {type(exc).__name__}")
        description = project.get("description") or ""
        description_digest = text_hash(description)
        readme_digest = text_hash(readme)
        entry = cache.get(project["full_name"])
        if (
            isinstance(entry, dict)
            and entry.get("desc_hash") == description_digest
            and entry.get("readme_hash") == readme_digest
            and valid_cached(entry, category_ids)
        ):
            for key in (
                "title_cn",
                "summary_cn",
                "audience",
                "difficulty",
                "category",
                "secondary_categories",
                "low_confidence",
                "model",
            ):
                project[key] = entry.get(key)
            sources["cache"] += 1
        else:
            need.append(project)

    client = SummaryClient(llm_config, category_defs, mock=mock)
    max_summaries = max(0, int(data_config.get("max_summaries") or len(need)))
    generated = client.summaries_for(need[:max_summaries])
    for project in need:
        fields = generated.get(project["full_name"])
        if not fields:
            fields = heuristic_summary(project, category_defs)
            sources["fallback"] += 1
        else:
            sources[
                "llm" if fields.get("model") != "heuristic-fallback" else "fallback"
            ] += 1
        project.update(fields)
        if (
            not mock
            and fields.get("model") != "heuristic-fallback"
            and fields.get("model")
        ):
            cache[project["full_name"]] = {
                "desc_hash": text_hash(project.get("description") or ""),
                "readme_hash": text_hash(project.get("readme_excerpt") or ""),
                **{
                    key: fields.get(key)
                    for key in (
                        "title_cn",
                        "summary_cn",
                        "audience",
                        "difficulty",
                        "category",
                        "secondary_categories",
                        "low_confidence",
                        "model",
                    )
                },
                "updated_at": now_iso(),
            }
    if not mock:
        write_summary_cache(cache)
    return client, sources


# ---------------------------------------------------------------------------
# Site data
# ---------------------------------------------------------------------------


def matches_category(project: dict[str, Any], category_id: str) -> bool:
    return project.get("category") == category_id or category_id in (
        project.get("secondary_categories") or []
    )


def sorted_by_growth(
    projects: list[dict[str, Any]], period: str
) -> tuple[list[dict[str, Any]], bool]:
    available = [
        project
        for project in projects
        if project.get("growth", {}).get(period) is not None
    ]
    if available:
        available.sort(
            key=lambda project: (
                project["growth"][period],
                project["stars"],
                project["full_name"],
            ),
            reverse=True,
        )
        return available, False
    fallback = sorted(
        projects,
        key=lambda project: (project["stars"], project["full_name"]),
        reverse=True,
    )
    return fallback, True


def category_payload(
    category: dict[str, Any],
    projects: list[dict[str, Any]],
    data_config: dict[str, Any],
    data_date: date,
) -> dict[str, Any]:
    category_id = category["id"]
    matched = [project for project in projects if matches_category(project, category_id)]
    matched.sort(key=lambda project: project["stars"], reverse=True)
    top = matched[: int(data_config.get("category_top") or 50)]
    weekly, weekly_cold = sorted_by_growth(matched, "week")
    weekly = weekly[: int(data_config.get("weekly_top") or 10)]
    new_cutoff = data_date - timedelta(days=int(data_config.get("week_new_days") or 7))
    new = [
        project
        for project in matched
        if project.get("created_at")
        and project["created_at"][:10] >= new_cutoff.isoformat()
    ]
    new.sort(key=lambda project: (project["created_at"], project["stars"]), reverse=True)
    new = new[: int(data_config.get("new_top") or 20)]
    hot = (weekly[0] if weekly and not weekly_cold else (top[0] if top else None))
    return {
        **category,
        "count": len(matched),
        "top_ids": [project["full_name"] for project in top],
        "weekly_ids": [project["full_name"] for project in weekly],
        "new_ids": [project["full_name"] for project in new],
        "weekly_cold_start": weekly_cold,
        "new_cold_start": not new,
        "weekly_hot": hot["full_name"] if hot else None,
        "weekly_hot_name": hot["full_name"] if hot else "暂无",
    }


def build_site_data(
    projects: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    site_config: dict[str, Any],
    data_config: dict[str, Any],
    client: SummaryClient,
    data_date: date,
    llm_sources: dict[str, int],
) -> dict[str, Any]:
    # Growth and chart history are attached before boards are built.
    snapshots = load_snapshots()
    for project in projects:
        project["growth"] = {
            "today": growth_value(
                project["full_name"], project["stars"], data_date, snapshots, 0
            ),
            "week": growth_value(
                project["full_name"], project["stars"], data_date, snapshots, 7
            ),
            "month": growth_value(
                project["full_name"], project["stars"], data_date, snapshots, 30
            ),
        }
        project["star_history"] = star_history(
            project["full_name"], project["stars"], data_date, snapshots
        )
        project["is_new"] = bool(
            project.get("created_at")
            and project["created_at"][:10]
            >= (data_date - timedelta(days=int(data_config.get("new_days") or 30))).isoformat()
        )

    stars = sorted(projects, key=lambda project: (project["stars"], project["full_name"]), reverse=True)[:100]
    today, today_cold = sorted_by_growth(projects, "today")
    today = today[:50]
    weekly, weekly_cold = sorted_by_growth(projects, "week")
    weekly = weekly[:50]
    monthly, monthly_cold = sorted_by_growth(projects, "month")
    monthly = monthly[:50]
    new = [project for project in projects if project.get("is_new")]
    new.sort(key=lambda project: (project["created_at"], project["stars"]), reverse=True)
    new = new[:50]

    category_data = [
        category_payload(category, projects, data_config, data_date)
        for category in categories
    ]
    # A category with no matching projects is still shown on /categories but
    # omitted from the home grid.
    hot_category = max(
        category_data,
        key=lambda category: (
            sum(1 for project in weekly if matches_category(project, category["id"])),
            category["count"],
        ),
        default=None,
    )
    overview_context = {
        "total": len(projects),
        "hot_category": hot_category["name"] if hot_category else "多个分类",
    }
    project_lookup = {project["full_name"]: project for project in projects}
    overview_payload = [
        {
            **category,
            "top": [
                project_lookup[full_name]
                for full_name in category["top_ids"][:5]
                if full_name in project_lookup
            ],
        }
        for category in category_data
    ]
    daily_line, overviews = client.overview(overview_payload, overview_context)
    for category in category_data:
        category["overview"] = overviews.get(
            category["id"],
            f"本周{category['name']}分类收录 {category['count']} 个项目。"
            "增长数据仍在积累时，建议先看简介和适用人群，再点进仓库确认。",
        )

    project_map = {project["full_name"]: project for project in projects}
    for project in projects:
        project.pop("readme_excerpt", None)
        project.pop("zh", None)

    meta = {
        "site_name": site_config.get("name"),
        "short_name": site_config.get("short_name"),
        "description": site_config.get("description"),
        "site_url": str(site_config.get("url") or "").rstrip("/"),
        "language": site_config.get("language") or "zh-CN",
        "author": site_config.get("author") or "repo-radar",
        "og_image": site_config.get("og_image") or "/og.svg",
        "generated_at": now_iso(),
        "data_date": data_date.isoformat(),
        "ai_model": client.model if client.enabled else "heuristic-fallback",
        "cold_start": all(
            project["growth"][period] is None
            for project in projects
            for period in ("today", "week", "month")
        ),
        "llm": client.tracker.as_dict(),
        "summary_sources": llm_sources,
        "stats": {
            "projects": len(projects),
            "categories": len(category_data),
            "today": len(today),
            "weekly": len(weekly),
            "new": len(new),
        },
    }
    boards = {
        "today": {
            "title": "今日热门",
            "path": "/today",
            "items": [project["full_name"] for project in today],
            "cold_start": today_cold,
            "metric": "today",
        },
        "weekly": {
            "title": "7 日飙升",
            "path": "/weekly",
            "items": [project["full_name"] for project in weekly],
            "cold_start": weekly_cold,
            "metric": "week",
        },
        "monthly": {
            "title": "30 日趋势",
            "path": "/monthly",
            "items": [project["full_name"] for project in monthly],
            "cold_start": monthly_cold,
            "metric": "month",
        },
        "stars": {
            "title": "总榜",
            "path": "/stars",
            "items": [project["full_name"] for project in stars],
            "cold_start": False,
            "metric": "stars",
        },
        "new": {
            "title": "新项目",
            "path": "/new",
            "items": [project["full_name"] for project in new],
            "cold_start": not new,
            "metric": "stars",
        },
    }
    return {
        "meta": meta,
        "daily_line": daily_line,
        "categories": category_data,
        "projects": project_map,
        "boards": boards,
    }


def write_site_files(site_data: dict[str, Any]) -> None:
    SITE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    SITE_PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    (SITE_DATA_DIR / "site.json").write_text(
        json.dumps(site_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    categories = {category["id"]: category["name"] for category in site_data["categories"]}
    search_index = []
    for project in site_data["projects"].values():
        search_index.append(
            {
                "full_name": project["full_name"],
                "slug": project["slug"],
                "title_cn": project["title_cn"],
                "summary_cn": project["summary_cn"],
                "audience": project["audience"],
                "difficulty": project["difficulty"],
                "category": project["category"],
                "category_name": categories.get(project["category"], "实用工具"),
                "stars": project["stars"],
                "language": project["language"],
            }
        )
    (SITE_PUBLIC_DIR / "search-index.json").write_text(
        json.dumps(search_index, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="Build GitHub tools radar data and site")
    parser.add_argument("--limit", type=int, default=0, help="max candidates to process")
    parser.add_argument("--mock", action="store_true", help="never call Anthropic; use fallback summaries")
    parser.add_argument("--fixture", help="read projects from a local JSON fixture instead of GitHub")
    parser.add_argument("--date", help="snapshot date (YYYY-MM-DD); defaults to UTC today")
    args = parser.parse_args()

    load_dotenv()
    site_root, categories, filters = load_config()
    site_config = dict(site_root.get("site") or {})
    site_config["url"] = site_root.get("SITE_URL") or site_config.get("url") or ""
    data_config = site_root.get("data") or {}
    github_config = site_root.get("github") or {}
    llm_config = site_root.get("llm") or {}
    data_date = parse_date(args.date, datetime.now(UTC).date())
    limit = int(args.limit or data_config.get("max_candidates") or 240)
    token = os.getenv(str(github_config.get("token_env") or "GITHUB_TOKEN"))
    github = GitHub(token, int(github_config.get("timeout") or 30))

    if args.fixture:
        fixture_path = Path(args.fixture)
        if not fixture_path.is_absolute():
            fixture_path = ROOT / fixture_path
        raw = json.loads(fixture_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw = raw.get("projects") or raw.get("items") or []
        if not isinstance(raw, list):
            raise ValueError("fixture must be a JSON array or an object with projects/items")
        projects = [
            project
            for item in raw
            if isinstance(item, dict)
            for project in [normalize_project(item)]
            if project and not is_blocked(project, filters)
        ][:limit]
        print(f"[data] fixture projects={len(projects)}")
    else:
        if not token:
            print("[github] no GITHUB_TOKEN: anonymous limits; use a token for full runs")
        try:
            projects = fetch_candidates(
                github, github_config, data_config, filters, limit, data_date
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[github] fetch failed: {type(exc).__name__}: {exc}")
            projects = []
        print(
            f"[data] candidates={len(projects)}"
            + (f" token={'yes' if token else 'no'}" if not args.fixture else "")
        )

    if not projects:
        # Do not replace the previous site data on a failed fetch.
        print("[data] no candidates; keeping the previous site data")
        return 1

    write_snapshot(projects, data_date)
    prune_snapshots(
        int(data_config.get("snapshot_keep_days") or 90), data_date
    )

    category_defs = {
        str(category["id"]): category for category in categories
    }
    client, sources = enrich_projects(
        projects,
        category_defs,
        llm_config,
        github,
        data_config,
        mock=args.mock,
    )
    site_data = build_site_data(
        projects,
        categories,
        site_config,
        data_config,
        client,
        data_date,
        sources,
    )
    write_site_files(site_data)

    tracker = client.tracker.as_dict()
    print(
        "[llm] "
        + f"calls={tracker['calls']} input_tokens={tracker['input_tokens']} "
        + f"output_tokens={tracker['output_tokens']} est_usd=${tracker['estimated_usd']:.4f}"
    )
    print(
        "[data] "
        + f"projects={len(site_data['projects'])} "
        + f"categories={len(site_data['categories'])} "
        + f"cold_start={site_data['meta']['cold_start']} "
        + f"cache={sources['cache']} llm={sources['llm']} fallback={sources['fallback']}"
    )
    print(f"[site] {SITE_DATA_DIR / 'site.json'}")
    print(f"[site] {SITE_PUBLIC_DIR / 'search-index.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
