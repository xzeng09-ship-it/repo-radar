"""DeepSeek summaries and categories with loud, non-cached fallback.

The model is called through DeepSeek's OpenAI-compatible
`/chat/completions` endpoint with JSON output mode. One call returns both the
summary fields and the category ids.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

import requests

DIFFICULTIES = ("直接下载使用", "需要简单配置", "需要懂技术")
DEFAULT_PROVIDER = "github-models"
DEFAULT_BASE_URL = "https://models.github.ai/inference"
DEFAULT_MODEL = "openai/gpt-4o-mini"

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

# Used only for the deliberately visible fallback, never written to cache.
CATEGORY_RULES: dict[str, tuple[str, ...]] = {
    "collections": (
        "awesome", "awesome-list", "collection", "collections", "list of",
        "resources", "free-apis", "fonts", "icons", "cheatsheet",
    ),
    "ai-coding": (
        "agent", "agentic", "claude-code", "codex", "cursor", "mcp",
        "prompt", "skill", "coding-agent", "ai-coding",
    ),
    "ai-create": (
        "image-generation", "stable-diffusion", "comfyui", "video-generation",
        "text-to-speech", "text-to-video", "music-generation", "powerpoint",
        "ppt", "ai-video", "ai-image", "design",
    ),
    "ai-chat": (
        "chatgpt", "chatbot", "local-llm", "ollama", "assistant", "llm",
        "ai", "openai", "claude", "gemini",
    ),
    "office-tools": (
        "pdf", "ocr", "converter", "screenshot", "screen-recorder",
        "translation", "translate", "file-converter",
    ),
    "media": (
        "video", "music", "player", "downloader", "streaming", "subtitle",
        "yt-dlp", "media", "anime",
    ),
    "privacy": (
        "password", "vpn", "proxy", "adblock", "encryption", "encrypt",
        "security", "privacy", "2fa", "firewall",
    ),
    "selfhost": (
        "self-hosted", "selfhosted", "homelab", "nas", "nextcloud",
        "home-assistant", "smart-home", "photo-gallery", "immich",
    ),
    "notes": (
        "note", "notes", "markdown", "obsidian", "notion", "knowledge-base",
        "wiki", "writing",
    ),
    "productivity": (
        "workflow", "automation", "n8n", "task", "calendar", "productivity",
        "browser-automation", "rpa",
    ),
    "games": ("game", "gaming", "emulator", "mod", "minecraft", "steam"),
    "desktop": (
        "linux", "windows", "macos", "theme", "dotfiles", "launcher",
        "terminal", "input-method", "wallpaper", "file-manager",
    ),
    "learning": (
        "tutorial", "course", "roadmap", "interview", "books", "education",
        "learning", "curriculum",
    ),
    "developer": (
        "framework", "library", "database", "programming", "language", "api",
        "sdk", "devtools", "compiler", "devops",
    ),
}


class LLMError(RuntimeError):
    pass


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class CostTracker:
    max_calls: int = 80
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    succeeded_projects: int = 0
    failed_projects: int = 0
    limited_projects: int = 0
    overview_failed: bool = False

    @property
    def budget_left(self) -> bool:
        return self.calls < self.max_calls

    @property
    def attempted_projects(self) -> int:
        return self.succeeded_projects + self.failed_projects

    @property
    def failure_rate(self) -> float:
        attempted = self.attempted_projects
        return (self.failed_projects / attempted) if attempted else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "attempted_projects": self.attempted_projects,
            "succeeded_projects": self.succeeded_projects,
            "failed_projects": self.failed_projects,
            "limited_projects": self.limited_projects,
            "failure_rate": round(self.failure_rate, 4),
            "overview_failed": self.overview_failed,
            "max_calls": self.max_calls,
        }


def text_hash(value: str) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _clean_text(value: Any, limit: int = 0) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit].rstrip() if limit and len(text) > limit else text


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
    return sum(1 for word in CATEGORY_RULES.get(category_id, ()) if word in text)


def heuristic_categories(project: dict[str, Any]) -> tuple[str, list[str]]:
    text = " ".join(
        [
            str(project.get("full_name") or ""),
            str(project.get("description") or ""),
            " ".join(str(topic) for topic in (project.get("topics") or [])),
        ]
    ).lower()
    scores = {key: _category_hits(text, key) for key in CATEGORY_RULES}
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
    """Visible fallback for failed items. Never written to summaries.json."""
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
    return {
        "title_cn": _clean_text(f"{name}：{_clean_text(title_basis, 30)}", 50),
        "summary_cn": _clean_text(summary, 80),
        "audience": AUDIENCE.get(primary, "想用开源工具解决实际问题的人"),
        "difficulty": heuristic_difficulty(project, primary),
        "category": primary if primary in category_defs else "developer",
        "secondary_categories": [key for key in secondary if key in category_defs][:2],
        "low_confidence": low_confidence,
        "model": "heuristic-fallback",
        "provider": "fallback",
    }


class SummaryClient:
    def __init__(
        self,
        llm_config: dict[str, Any],
        category_defs: dict[str, dict[str, Any]],
        *,
        mock: bool = False,
        model_name: str = "",
        max_calls: int = 80,
    ) -> None:
        self.config = llm_config
        self.categories = category_defs
        self.mock = mock
        self.provider = (
            os.getenv("LLM_PROVIDER")
            or str(llm_config.get("provider") or DEFAULT_PROVIDER)
        ).strip().lower()
        self.model = (
            os.getenv("LLM_MODEL")
            or os.getenv("DEEPSEEK_MODEL")
            or model_name
            or DEFAULT_MODEL
        )
        self.fallback_model = str(llm_config.get("fallback_model") or "").strip()
        self.base_url = (
            os.getenv("LLM_BASE_URL")
            or str(llm_config.get("base_url") or DEFAULT_BASE_URL)
        ).rstrip("/")
        if self.provider == "github-models":
            self.api_key = (
                os.getenv("LLM_API_KEY", "").strip()
                or os.getenv("GITHUB_TOKEN", "").strip()
            )
        else:
            self.api_key = (
                os.getenv("LLM_API_KEY", "").strip()
                or os.getenv("DEEPSEEK_API_KEY", "").strip()
            )
        self.enabled = bool(self.api_key) and not mock
        self.max_output_tokens = int(llm_config.get("max_output_tokens") or 2500)
        self.thinking = bool(llm_config.get("thinking", False))
        self.batch_size = max(1, int(llm_config.get("batch_size") or 4))
        self.readme_prompt_chars = max(
            400, int(llm_config.get("readme_prompt_chars") or 1200)
        )
        self.request_timeout = int(llm_config.get("request_timeout") or 90)
        self.max_retries = max(1, int(llm_config.get("max_retries") or 5))
        self.retry_base = float(llm_config.get("retry_base_seconds") or 3)
        self.request_interval = float(llm_config.get("request_interval_seconds") or 0)
        self.tracker = CostTracker(max_calls=max(1, int(max_calls)))
        self.limited_names: set[str] = set()
        self.session = requests.Session()
        if self.enabled:
            self.session.headers.update(
                {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                }
            )

    def _build_payload(self, model: str, messages: list[dict[str, str]]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self.max_output_tokens,
            "stream": False,
        }
        # Only pass response_format for providers/models known to support json_object.
        if self.provider == "deepseek" or model.startswith("openai/"):
            payload["response_format"] = {"type": "json_object"}
        if self.provider == "deepseek":
            payload["thinking"] = {"type": "enabled" if self.thinking else "disabled"}
        return payload

    def _post(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        if not self.tracker.budget_left:
            raise BudgetExceeded("daily LLM call budget exhausted")
        last_error = ""
        for attempt in range(self.max_retries):
            if not self.tracker.budget_left:
                raise BudgetExceeded("daily LLM call budget exhausted")
            payload = self._build_payload(self.model, messages)
            retry_after = 0.0
            try:
                response = self.session.post(
                    f"{self.base_url}/chat/completions",
                    json=payload,
                    timeout=self.request_timeout,
                )
            except requests.RequestException as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code in (429, 500, 502, 503, 504):
                    last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                    try:
                        retry_after = float(response.headers.get("Retry-After") or 0)
                    except ValueError:
                        retry_after = 0.0
                elif response.status_code >= 400:
                    err_msg = f"HTTP {response.status_code}: {response.text[:300]}"
                    if self.fallback_model and self.model != self.fallback_model:
                        print(
                            f"[{self.provider}] model {self.model} failed ({err_msg}); "
                            f"switching to fallback_model={self.fallback_model}"
                        )
                        self.model = self.fallback_model
                        continue
                    raise LLMError(err_msg)
                else:
                    try:
                        data = response.json()
                        usage = data.get("usage") or {}
                        self.tracker.calls += 1
                        self.tracker.prompt_tokens += int(usage.get("prompt_tokens") or 0)
                        self.tracker.completion_tokens += int(
                            usage.get("completion_tokens") or 0
                        )
                        self.tracker.total_tokens += int(usage.get("total_tokens") or 0)
                        content = (
                            (data.get("choices") or [{}])[0]
                            .get("message", {})
                            .get("content", "")
                        )
                        if not content:
                            raise LLMError("empty model response")
                        return {"content": content, "usage": usage}
                    except (ValueError, KeyError, TypeError) as exc:
                        last_error = f"response parse: {exc}"
            wait = min(65.0, max(retry_after, self.retry_base * (2 ** attempt)))
            print(f"[{self.provider}] retry {attempt + 1}/{self.max_retries} in {wait:.1f}s: {last_error}")
            time.sleep(wait)
        raise LLMError(last_error or f"{self.provider} request failed")

    def _json_call(self, user_prompt: str) -> Any:
        if not self.enabled:
            return None
        system = (
            "你是中文产品编辑，面向完全不懂编程的普通人。"
            "只依据输入中的 description、topics 和 README 摘录写内容，"
            "不得编造 README 没有的功能。只输出合法 JSON，不要 Markdown。"
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_prompt},
        ]
        for attempt in range(2):
            result = self._post(messages)
            parsed = _json_from_text(str(result.get("content") or ""))
            if parsed is not None:
                return parsed
            print("[deepseek] JSON parse failed; retrying with repair instruction")
            messages = [
                {"role": "system", "content": system},
                {
                    "role": "user",
                    "content": user_prompt
                    + "\n上次输出不是合法 JSON。请只返回合法 JSON，不要解释。",
                },
            ]
        return None

    def _prompt_for_batch(self, batch: list[dict[str, Any]]) -> str:
        category_menu = [
            {"id": key, "name": value["name"], "description": value.get("description", "")}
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
                        project.get("readme_excerpt", ""), self.readme_prompt_chars
                    ),
                }
            )
        return (
            "请为每个项目写简介和分类，并返回一个 JSON 对象，"
            '格式为 {"items":[...]}。\n'
            "分类只能从下面的 id 里选：\n"
            + json.dumps(category_menu, ensure_ascii=False)
            + "\n每个 item 必须包含：full_name、title_cn、summary_cn、audience、"
            "difficulty、category、secondary_categories、low_confidence。\n"
            "title_cn 格式为“项目名：一句话定位”；"
            "summary_cn 用 1-2 句地道自然的中文大白话回答“普通人用它能做什么/解决什么问题”，避免翻译腔，"
            "不超过 80 个汉字，禁止“强大的开源项目”这类空话；"
            "awesome/清单/教程合集必须明确说这是清单或合集，并说明里面大概有什么；"
            "信息不足时保守表述并把 low_confidence 设为 true。"
            "difficulty 只能是：直接下载使用、需要简单配置、需要懂技术。"
            "category 选 1 个主分类，secondary_categories 最多 2 个。\n"
            "不得编造 README 没有的功能。只输出 JSON。\n\n项目：\n"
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
            if str(value).strip() in self.categories and str(value).strip() != category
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
            "provider": self.provider,
        }

    def summaries_for(
        self, projects: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        if not self.enabled:
            if not self.mock:
                self.tracker.failed_projects += len(projects)
            return result
        for start in range(0, len(projects), self.batch_size):
            batch = projects[start : start + self.batch_size]
            if not self.tracker.budget_left:
                self.tracker.limited_projects += len(batch)
                self.limited_names.update(project["full_name"] for project in batch)
                print(f"[deepseek] budget exhausted; {len(batch)} projects deferred")
                continue
            parsed = None
            try:
                parsed = self._json_call(self._prompt_for_batch(batch))
            except BudgetExceeded:
                self.tracker.limited_projects += len(batch)
                self.limited_names.update(project["full_name"] for project in batch)
                continue
            except LLMError as exc:
                print(f"[deepseek] batch failed: {exc}")
            items = parsed.get("items") if isinstance(parsed, dict) else parsed
            if not isinstance(items, list):
                items = []
            by_name = {
                str(item.get("full_name", "")).lower(): item
                for item in items
                if isinstance(item, dict)
            }
            missing: list[dict[str, Any]] = []
            for project in batch:
                item = by_name.get(str(project["full_name"]).lower())
                validated = self._validate_item(item, project)
                if validated:
                    result[str(project["full_name"])] = validated
                    self.tracker.succeeded_projects += 1
                else:
                    missing.append(project)
            if missing and self.tracker.budget_left:
                repair_prompt = self._prompt_for_batch(missing) + (
                    "\n上一批有项目缺失或字段不合规。请只返回这些项目，且必须全部包含。"
                )
                try:
                    repaired = self._json_call(repair_prompt)
                except (BudgetExceeded, LLMError):
                    repaired = None
                repaired_items = (
                    repaired.get("items") if isinstance(repaired, dict) else repaired
                )
                repaired_by_name = {
                    str(item.get("full_name", "")).lower(): item
                    for item in (repaired_items or [])
                    if isinstance(item, dict)
                }
                still_missing = []
                for project in missing:
                    validated = self._validate_item(
                        repaired_by_name.get(str(project["full_name"]).lower()), project
                    )
                    if validated:
                        result[str(project["full_name"])] = validated
                        self.tracker.succeeded_projects += 1
                    else:
                        still_missing.append(project)
                missing = still_missing
            for _project in missing:
                self.tracker.failed_projects += 1
            if self.request_interval:
                time.sleep(self.request_interval)
            print(
                f"[deepseek] summaries {min(start + len(batch), len(projects))}/"
                f"{len(projects)} calls={self.tracker.calls} "
                f"failed_projects={self.tracker.failed_projects}"
            )
        return result

    def overview(
        self,
        categories: list[dict[str, Any]],
        daily_context: dict[str, Any],
    ) -> tuple[str, dict[str, str]]:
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
            f"今天收录 {daily_context.get('today_count', 0)} 个今日新增项目，"
            f"{daily_context.get('hot_category', '多个分类')}有值得关注的变化。"
        )
        if not self.enabled or not self.tracker.budget_left:
            self.tracker.overview_failed = True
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
            '返回 JSON 对象 {"daily_line":"...","categories":{"id":"..."}}。\n'
            "daily_line：一句今天的一句话点评，不超过 45 个汉字，"
            "只能提到数据中真实存在的项目或分类；"
            "categories：每个分类 3-5 句本周概览，说明什么在火、趋势、"
            "并给新手一条选择建议。只能引用输入中真实存在的项目，不得编造。\n\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        try:
            parsed = self._json_call(prompt)
        except (BudgetExceeded, LLMError) as exc:
            print(f"[deepseek] overview failed: {exc}")
            parsed = None
        if not isinstance(parsed, dict):
            self.tracker.overview_failed = True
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
