"""Anthropic summaries/categories with a conservative offline fallback.

The public pipeline should never fail just because the LLM is unavailable.
All generated text is validated against a small schema; invalid output falls
back to a description-derived, clearly low-confidence summary.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

try:
    from anthropic import Anthropic
except ImportError:  # pragma: no cover - dependency is in requirements.txt
    Anthropic = None  # type: ignore[assignment]

DIFFICULTIES = ("直接下载使用", "需要简单配置", "需要懂技术")

AUDIENCE = {
    "ai-chat": "想让 AI 帮自己处理日常事情的人",
    "ai-create": "想做图、视频或内容创作的人",
    "ai-coding": "想让 AI 帮自己写代码或做自动化的人",
    "productivity": "想减少重复操作、把流程自动化的人",
    "notes": "想整理笔记、知识和写作的人",
    "office-tools": "想快速处理 PDF、图片和文件的人",
    "media": "想下载、整理或播放影音的人",
    "privacy": "想保护账号、设备和数据隐私的人",
    "selfhost": "想自己搭网盘、相册或家庭服务的人",
    "learning": "想系统学习一项技能的人",
    "games": "想玩游戏或折腾游戏工具的人",
    "desktop": "想优化电脑桌面和系统的人",
    "collections": "想找资源清单和合集的人",
    "developer": "有技术基础、要搭开发环境的人",
}

# Coarse keyword matching is only a fallback/mock and a cross-check for the
# model. The model remains the primary classifier when an API key is present.
CATEGORY_RULES: dict[str, tuple[str, ...]] = {
    "collections": (
        "awesome",
        "awesome-list",
        "collection",
        "collections",
        "list of",
        "resources",
        "free-apis",
        "fonts",
        "icons",
        "cheatsheet",
    ),
    "ai-coding": (
        "agent",
        "agentic",
        "claude-code",
        "codex",
        "cursor",
        "mcp",
        "prompt",
        "skill",
        "coding-agent",
        "ai-coding",
    ),
    "ai-create": (
        "image-generation",
        "stable-diffusion",
        "comfyui",
        "video-generation",
        "text-to-speech",
        "text-to-video",
        "music-generation",
        "powerpoint",
        "ppt",
        "ai-video",
        "ai-image",
        "design",
    ),
    "ai-chat": (
        "chatgpt",
        "chatbot",
        "local-llm",
        "ollama",
        "assistant",
        "llm",
        "ai",
        "openai",
        "claude",
        "gemini",
    ),
    "office-tools": (
        "pdf",
        "ocr",
        "converter",
        "screenshot",
        "screen-recorder",
        "translation",
        "translate",
        "file-converter",
    ),
    "media": (
        "video",
        "music",
        "player",
        "downloader",
        "streaming",
        "subtitle",
        "yt-dlp",
        "media",
        "anime",
    ),
    "privacy": (
        "password",
        "vpn",
        "proxy",
        "adblock",
        "encryption",
        "encrypt",
        "security",
        "privacy",
        "2fa",
        "firewall",
    ),
    "selfhost": (
        "self-hosted",
        "selfhosted",
        "homelab",
        "nas",
        "nextcloud",
        "home-assistant",
        "smart-home",
        "photo-gallery",
        "immich",
    ),
    "notes": (
        "note",
        "notes",
        "markdown",
        "obsidian",
        "notion",
        "knowledge-base",
        "wiki",
        "writing",
    ),
    "productivity": (
        "workflow",
        "automation",
        "n8n",
        "task",
        "calendar",
        "productivity",
        "browser-automation",
        "rpa",
    ),
    "games": ("game", "gaming", "emulator", "mod", "minecraft", "steam"),
    "desktop": (
        "linux",
        "windows",
        "macos",
        "theme",
        "dotfiles",
        "launcher",
        "terminal",
        "input-method",
        "wallpaper",
        "file-manager",
    ),
    "learning": (
        "tutorial",
        "course",
        "roadmap",
        "interview",
        "books",
        "education",
        "learning",
        "curriculum",
    ),
    "developer": (
        "framework",
        "library",
        "database",
        "programming",
        "language",
        "api",
        "sdk",
        "devtools",
        "compiler",
        "devops",
    ),
}


@dataclass
class CostTracker:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_usd: float = 0.0
    max_calls: int = 24

    def add(self, usage: Any, input_price: float, output_price: float) -> None:
        self.calls += 1
        self.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        self.estimated_usd += (
            (getattr(usage, "input_tokens", 0) or 0) / 1_000_000 * input_price
            + (getattr(usage, "output_tokens", 0) or 0) / 1_000_000 * output_price
        )

    @property
    def budget_left(self) -> bool:
        return self.calls < self.max_calls

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_usd": round(self.estimated_usd, 6),
            "max_calls": self.max_calls,
        }


def text_hash(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _clean_text(value: Any, limit: int = 0) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if limit and len(text) > limit:
        return text[:limit].rstrip()
    return text


def _json_from_text(text: str) -> Any:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    starts = [pos for pos in (cleaned.find("["), cleaned.find("{")) if pos >= 0]
    if not starts:
        return None
    start = min(starts)
    end = max(cleaned.rfind("]"), cleaned.rfind("}"))
    if end <= start:
        return None
    try:
        return json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None


def _category_hits(text: str, category_id: str) -> int:
    words = CATEGORY_RULES.get(category_id, ())
    return sum(1 for word in words if word in text)


def heuristic_categories(project: dict[str, Any]) -> tuple[str, list[str]]:
    text = " ".join(
        [
            str(project.get("full_name") or ""),
            str(project.get("description") or ""),
            " ".join(str(topic) for topic in (project.get("topics") or [])),
        ]
    ).lower()
    scores = {
        category_id: _category_hits(text, category_id)
        for category_id in CATEGORY_RULES
    }
    # Resource lists should win over a generic language tag.
    if "awesome" in text or "awesome-list" in text:
        scores["collections"] += 3
    ordered = sorted(scores, key=lambda key: (scores[key], key), reverse=True)
    primary = ordered[0] if scores[ordered[0]] > 0 else "developer"
    secondary = [
        key for key in ordered[1:] if scores[key] > 0 and key != primary
    ][:2]
    return primary, secondary


def heuristic_difficulty(project: dict[str, Any], primary: str) -> str:
    if primary in {"selfhost", "developer", "desktop"}:
        return "需要懂技术"
    if primary in {"ai-coding", "privacy", "productivity", "collections"}:
        return "需要简单配置"
    if primary in {"learning", "notes", "office-tools", "media", "games"}:
        return "直接下载使用"
    return "需要简单配置"


def heuristic_summary(
    project: dict[str, Any],
    category_defs: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    primary, secondary = heuristic_categories(project)
    description = _clean_text(project.get("description") or "", 180)
    cached_zh = _clean_text(project.get("zh") or project.get("summary_cn") or "")
    name = str(project.get("name") or project.get("full_name") or "").split("/")[-1]
    category_name = category_defs.get(primary, {}).get("name", "实用工具")
    is_list = (
        "awesome" in str(project.get("full_name", "")).lower()
        or "awesome" in " ".join(project.get("topics") or []).lower()
        or "awesome" in description.lower()
    )
    if is_list:
        summary = (
            f"这是一个资源清单/合集，收录与{category_name}相关的项目；"
            "具体内容和筛选标准见仓库 README。"
        )
        low_confidence = False
    elif cached_zh:
        summary = _clean_text(cached_zh, 80)
        low_confidence = False
    elif description and re.search(r"[一-鿿]", description):
        summary = _clean_text(description, 80)
        low_confidence = False
    elif description:
        # Do not invent a Chinese translation or a feature list.
        summary = (
            f"这是一个{category_name}方向的工具，具体用途以仓库说明为准。"
            "点进详情页可以看原文和 README。"
        )
        low_confidence = True
    else:
        summary = (
            f"这是一个{category_name}方向的工具，仓库没有提供足够的功能说明；"
            "建议点进详情页查看 README。"
        )
        low_confidence = True
    if cached_zh:
        title_basis = cached_zh
    elif description and re.search(r"[一-鿿]", description):
        title_basis = description
    else:
        title_basis = f"{category_name}工具"
    title = f"{name}：{_clean_text(title_basis, 30)}"
    return {
        "title_cn": _clean_text(title, 50),
        "summary_cn": _clean_text(summary, 80),
        "audience": AUDIENCE.get(primary, "想用开源工具解决实际问题的人"),
        "difficulty": heuristic_difficulty(project, primary),
        "category": primary if primary in category_defs else "developer",
        "secondary_categories": [
            key for key in secondary if key in category_defs
        ][:2],
        "low_confidence": low_confidence,
        "model": "heuristic-fallback",
    }


class SummaryClient:
    def __init__(
        self,
        llm_config: dict[str, Any],
        category_defs: dict[str, dict[str, Any]],
        *,
        mock: bool = False,
    ) -> None:
        self.config = llm_config
        self.categories = category_defs
        self.mock = mock
        self.model = os.getenv("ANTHROPIC_MODEL") or str(
            llm_config.get("model") or "claude-haiku-5-5"
        )
        self.max_output_tokens = int(llm_config.get("max_output_tokens") or 2500)
        self.batch_size = max(1, int(llm_config.get("batch_size") or 8))
        self.tracker = CostTracker(max_calls=int(llm_config.get("max_calls") or 24))
        self.client = None
        if not mock and os.getenv("ANTHROPIC_API_KEY") and Anthropic is not None:
            self.client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self.input_price = float(llm_config.get("input_usd_per_million") or 1.0)
        self.output_price = float(llm_config.get("output_usd_per_million") or 5.0)

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def _call(self, prompt: str) -> str | None:
        if not self.client or not self.tracker.budget_left:
            return None
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_output_tokens,
                temperature=0,
                system=(
                    "你是中文产品编辑，面向完全不懂编程的普通用户。"
                    "只依据输入中的 description、topics 和 README 摘录写内容，"
                    "不得编造 README 没有的功能。输出必须严格符合要求的 JSON，"
                    "不要 Markdown 代码块，不要额外解释。"
                ),
                messages=[{"role": "user", "content": prompt}],
            )
            self.tracker.add(response.usage, self.input_price, self.output_price)
            parts = [
                str(block.text)
                for block in (response.content or [])
                if getattr(block, "type", "") == "text"
            ]
            return "\n".join(parts).strip()
        except Exception as exc:  # noqa: BLE001 - one failed batch must not stop the build
            print(f"[llm] call failed: {type(exc).__name__}: {exc}")
            return None

    def _prompt_for_batch(self, batch: list[dict[str, Any]]) -> str:
        category_menu = [
            {
                "id": key,
                "name": value["name"],
                "description": value.get("description", ""),
            }
            for key, value in self.categories.items()
        ]
        payload = []
        for project in batch:
            payload.append(
                {
                    "full_name": project.get("full_name"),
                    "description": project.get("description", ""),
                    "topics": (project.get("topics") or [])[:20],
                    "readme_excerpt": _clean_text(
                        project.get("readme_excerpt", ""), 4000
                    ),
                }
            )
        return (
            "分类只能从下面的 id 里选：\n"
            + json.dumps(category_menu, ensure_ascii=False)
            + "\n\n为每个项目输出一个对象。title_cn 格式为“项目名：一句话定位”；"
            "summary_cn 用 1-2 句中文回答“普通人用它能做什么/解决什么问题”，"
            "不超过 80 个汉字，禁止“强大的开源项目”这类空话；"
            "awesome/清单/教程合集必须明确说这是清单或合集，并说明里面大概有什么；"
            "信息不足时写保守表述，并把 low_confidence 设为 true。"
            "difficulty 只能是：直接下载使用、需要简单配置、需要懂技术。"
            "category 选 1 个主分类，secondary_categories 最多 2 个。\n"
            "只输出 JSON 数组，格式："
            '[{"full_name":"owner/repo","title_cn":"...","summary_cn":"...",'
            '"audience":"...","difficulty":"直接下载使用","category":"ai-chat",'
            '"secondary_categories":[],"low_confidence":false}]\n\n'
            "项目：\n"
            + json.dumps(payload, ensure_ascii=False)
        )

    def _validate_item(
        self, item: Any, project: dict[str, Any]
    ) -> dict[str, Any] | None:
        if not isinstance(item, dict):
            return None
        title = _clean_text(item.get("title_cn"), 60)
        summary = _clean_text(item.get("summary_cn"), 80)
        audience = _clean_text(item.get("audience"), 60)
        difficulty = str(item.get("difficulty") or "").strip()
        category = str(item.get("category") or "").strip()
        secondary = item.get("secondary_categories") or []
        if not title or not summary or not audience:
            return None
        if difficulty not in DIFFICULTIES or category not in self.categories:
            return None
        if not isinstance(secondary, list):
            secondary = []
        secondary = [
            str(value).strip()
            for value in secondary
            if str(value).strip() in self.categories
            and str(value).strip() != category
        ][:2]
        if len(summary) > 80:
            summary = summary[:78].rstrip() + "…"
        return {
            "title_cn": title,
            "summary_cn": summary,
            "audience": audience,
            "difficulty": difficulty,
            "category": category,
            "secondary_categories": secondary,
            "low_confidence": bool(item.get("low_confidence", False)),
            "model": self.model,
        }

    def summaries_for(
        self, projects: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        """Return fields keyed by full_name; missing/failed items use fallback."""
        result: dict[str, dict[str, Any]] = {}
        if not self.enabled:
            for project in projects:
                result[str(project["full_name"])] = heuristic_summary(
                    project, self.categories
                )
            return result

        for start in range(0, len(projects), self.batch_size):
            batch = projects[start : start + self.batch_size]
            if not self.tracker.budget_left:
                print("[llm] call budget exhausted; using fallback for the rest")
                for project in batch:
                    result[str(project["full_name"])] = heuristic_summary(
                        project, self.categories
                    )
                continue
            prompt = self._prompt_for_batch(batch)
            raw = self._call(prompt)
            parsed = _json_from_text(raw or "")
            items = parsed if isinstance(parsed, list) else []
            by_name = {
                str(item.get("full_name", "")).lower(): item
                for item in items
                if isinstance(item, dict)
            }
            missing: list[dict[str, Any]] = []
            for project in batch:
                validated = self._validate_item(
                    by_name.get(str(project["full_name"]).lower()), project
                )
                if validated:
                    result[str(project["full_name"])] = validated
                else:
                    missing.append(project)
            if missing:
                # One repair attempt with the failed subset, still bounded.
                if self.tracker.budget_left:
                    raw = self._call(self._prompt_for_batch(missing))
                    parsed = _json_from_text(raw or "")
                    repaired = parsed if isinstance(parsed, list) else []
                    repaired_by_name = {
                        str(item.get("full_name", "")).lower(): item
                        for item in repaired
                        if isinstance(item, dict)
                    }
                    for project in missing:
                        validated = self._validate_item(
                            repaired_by_name.get(str(project["full_name"]).lower()),
                            project,
                        )
                        if validated:
                            result[str(project["full_name"])] = validated
                for project in missing:
                    result.setdefault(
                        str(project["full_name"]),
                        heuristic_summary(project, self.categories),
                    )
            print(
                f"[llm] summaries {min(start + len(batch), len(projects))}/"
                f"{len(projects)}"
            )
        return result

    def overview(
        self,
        categories: list[dict[str, Any]],
        daily_context: dict[str, Any],
    ) -> tuple[str, dict[str, str]]:
        """Generate daily line and category overviews in one bounded call."""
        fallback_overviews = {
            category["id"]: (
                f"本周{category['name']}分类收录 {category['count']} 个项目，"
                f"最受关注的是 {category['weekly_hot_name'] or '榜单中的项目'}。"
                "建议先看本周飙升榜，再按自己的使用场景挑选；"
                "增长数据仍在积累时，先以总榜和简介作为判断依据。"
            )
            for category in categories
        }
        fallback_line = (
            f"今天收录 {daily_context.get('total', 0)} 个项目，"
            f"{daily_context.get('hot_category', '多个分类')}有值得关注的变化。"
        )
        if not self.enabled or not self.tracker.budget_left:
            return fallback_line, fallback_overviews
        payload = {
            "daily_context": daily_context,
            "categories": [
                {
                    "id": category["id"],
                    "name": category["name"],
                    "count": category["count"],
                    "top_projects": [
                        {"name": project["full_name"], "summary": project["summary_cn"]}
                        for project in category["top"][:5]
                    ],
                }
                for category in categories
            ],
        }
        prompt = (
            "根据下面的真实榜单数据写两样东西：\n"
            "1. daily_line：一句今天的一句话点评，不超过 45 个汉字，"
            "只能提到数据中真实存在的项目或分类；\n"
            "2. categories：每个分类 3-5 句“本分类本周概览”，"
            "说明本周什么在火、有什么趋势，并给新手一条选择建议。"
            "只能引用输入中真实存在的项目，不得编造项目或功能。\n"
            "只输出 JSON 对象：{\"daily_line\":\"...\",\"categories\":{\"id\":\"...\"}}。\n\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        raw = self._call(prompt)
        parsed = _json_from_text(raw or "")
        if not isinstance(parsed, dict):
            return fallback_line, fallback_overviews
        daily_line = _clean_text(parsed.get("daily_line"), 80) or fallback_line
        raw_categories = parsed.get("categories")
        overviews = dict(fallback_overviews)
        if isinstance(raw_categories, dict):
            for category in categories:
                value = _clean_text(raw_categories.get(category["id"]), 600)
                if value:
                    overviews[category["id"]] = value
        return daily_line, overviews
