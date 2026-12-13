#!/usr/bin/env python3
"""
GitHub Trending → Telegram 频道推送机器人

单文件，只用 Python 标准库，不需要 pip install。

用法：
    python3 main.py --dry-run          # 不发送，只把消息打印出来看效果
    python3 main.py                    # 真正发送（需要环境变量）

环境变量见 README.md，最少的两个是：
    TELEGRAM_BOT_TOKEN
    TELEGRAM_CHAT_ID
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

import webpage
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

TRENDING_URL = "https://github.com/trending?since={since}"
TRENDING_URL_LANG = "https://github.com/trending/{lang}?since={since}"

# 已发过的项目保留多久（天）。超过就从 state 里清掉，避免文件无限增长。
STATE_TTL_DAYS = 3650  # 长期保留发送记录，避免重复推荐同一个项目


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------


@dataclass
class Config:
    bot_token: str = ""
    chat_id: str = ""
    api_base: str = "https://api.telegram.org"
    since: str = "daily"  # daily | weekly | monthly
    trending_langs: tuple[str, ...] = ()  # 额外抓取的语言榜，如 ("python","typescript")
    limit: int = 5
    min_stars_today: int = 0
    dedup_days: int = 30  # 30 天滚动去重：同项目一个月后可再推，避免候选池被掏空
    send_header: bool = False
    dry_run: bool = False
    with_image: bool = True
    handle: str = "@github_ou"
    manual_link: str = ""
    site_base_url: str = ""
    # 运营增强项
    send_poll: bool = True      # 每天一条「今天哪个项目最香」投票
    poll_options: int = 5       # 投票选项数，太多会拉得很长
    pin_pick: bool = True       # 置顶「今日最值得看的 1 个」
    weekly_top: int = 10        # 每周 Top N 清单
    weekly_ai_top: int = 6      # AI 工具专题条数
    # 可选：用 OpenAI 兼容接口生成中文一句话简介，不填就用仓库原文描述
    ai_api_key: str = ""
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"

    @classmethod
    def from_env(cls) -> "Config":
        def env(name: str, default: str = "") -> str:
            return (os.environ.get(name) or default).strip()

        def env_int(name: str, default: int) -> int:
            raw = env(name)
            if not raw:
                return default
            try:
                return int(raw)
            except ValueError:
                print(f"[warn] {name}={raw!r} 不是整数，改用默认值 {default}", file=sys.stderr)
                return default

        def env_bool(name: str, default: bool = False) -> bool:
            raw = env(name)
            if not raw:
                return default
            return raw.lower() in ("1", "true", "yes", "on")

        return cls(
            bot_token=env("TELEGRAM_BOT_TOKEN"),
            chat_id=env("TELEGRAM_CHAT_ID"),
            api_base=env("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/"),
            since=env("TRENDING_SINCE", "daily") or "daily",
            trending_langs=tuple(
                x.strip().lower()
                for x in env("TRENDING_LANGS").split(",")
                if x.strip()
            ),
            limit=env_int("LIMIT", 5),
            # 保留旧名 MIN_STARS_TODAY 作为别名，避免已部署的人升级后悄悄失效
            min_stars_today=env_int("MIN_STARS_GAINED", env_int("MIN_STARS_TODAY", 0)),
            dedup_days=env_int("DEDUP_DAYS", 30),
            send_header=env_bool("SEND_HEADER", False),
            with_image=env_bool("WITH_IMAGE", True),
            handle=env("CHANNEL_HANDLE", "@github_ou"),
            manual_link=env("MANUAL_LINK"),
            site_base_url=env("SITE_BASE_URL"),
            send_poll=env_bool("SEND_POLL", True),
            poll_options=env_int("POLL_OPTIONS", 5),
            pin_pick=env_bool("PIN_PICK", True),
            weekly_top=env_int("WEEKLY_TOP", 10),
            weekly_ai_top=env_int("WEEKLY_AI_TOP", 6),
            ai_api_key=env("AI_API_KEY"),
            ai_base_url=env("AI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            ai_model=env("AI_MODEL", "gpt-4o-mini"),
        )


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------


def http_get(url: str, headers: dict[str, str] | None = None, retries: int = 3) -> str:
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception as exc:  # 网络抖动、超时、5xx 都重试
            last = exc
            if attempt < retries - 1:
                time.sleep(2**attempt)
    raise RuntimeError(f"请求失败：{url}（{last}）") from last


def http_get_bytes(url: str, retries: int = 2) -> tuple[bytes, str]:
    """下载二进制（图片）。返回 (data, content_type)。"""
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return resp.read(), resp.headers.get_content_type() or "image/png"
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries - 1:
                time.sleep(2)
    raise RuntimeError(f"下载失败：{url}（{last}）") from last


# --------------------------------------------------------------------------
# 抓取与解析
# --------------------------------------------------------------------------


@dataclass
class Repo:
    owner: str
    name: str
    description: str = ""
    language: str = ""
    stars_total: int = 0
    stars_gained: int = 0  # 本周期（今日/本周/本月）新增 star
    period: str = "daily"

    @property
    def period_label(self) -> str:
        return {"daily": "今日", "weekly": "本周", "monthly": "本月"}.get(self.period, "")

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.full_name}"


ARTICLE_RE = re.compile(r'<article class="Box-row">(.*?)</article>', re.S)
REPO_RE = re.compile(r'<h2[^>]*>.*?<a[^>]+href="/([^"/]+)/([^"/]+)"', re.S)
DESC_RE = re.compile(r'<p class="col-9[^"]*">(.*?)</p>', re.S)
LANG_RE = re.compile(r'itemprop="programmingLanguage">([^<]+)<')
STARS_TODAY_RE = re.compile(r"([\d,]+)\s+stars (?:today|this week|this month)")
STARGAZERS_RE = re.compile(r'href="/[^"]*/stargazers"[^>]*>(.*?)</a>', re.S)


def _to_int(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


def _clean(fragment: str) -> str:
    """去掉 HTML 标签、反转义实体、压平空白。"""
    text = re.sub(r"<[^>]+>", " ", fragment or "")
    text = htmllib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_trending(page: str) -> list[Repo]:
    repos: list[Repo] = []
    for article in ARTICLE_RE.findall(page):
        m = REPO_RE.search(article)
        if not m:
            continue  # 结构变了就跳过，不要整体崩掉
        owner, name = m.group(1), m.group(2)

        desc = ""
        if dm := DESC_RE.search(article):
            desc = _clean(dm.group(1))

        lang = ""
        if lm := LANG_RE.search(article):
            lang = _clean(lm.group(1))

        stars_gained = 0
        if sm := STARS_TODAY_RE.search(article):
            stars_gained = _to_int(sm.group(1))

        stars_total = 0
        if gm := STARGAZERS_RE.search(article):
            body = re.sub(r"<svg.*?</svg>", " ", gm.group(1), flags=re.S)
            stars_total = _to_int(_clean(body))

        repos.append(
            Repo(
                owner=owner,
                name=name,
                description=desc,
                language=lang,
                stars_total=stars_total,
                stars_gained=stars_gained,
            )
        )
    return repos


def fetch_trending(since: str, lang: str = "") -> list[Repo]:
    """抓榜单。lang 为空是总榜，否则是该语言榜（如 python）。"""
    if lang:
        url = TRENDING_URL_LANG.format(
            lang=urllib.parse.quote(lang), since=urllib.parse.quote(since)
        )
    else:
        url = TRENDING_URL.format(since=urllib.parse.quote(since))
    page = http_get(url)
    repos = parse_trending(page)
    for repo in repos:
        repo.period = since
    if not repos:
        # 解析到 0 条，几乎一定是 GitHub 改了页面结构
        raise RuntimeError(
            f"没有从 {url} 解析到任何项目。"
            "通常是 GitHub 改版导致 HTML 结构变化，需要更新 main.py 里的正则。"
        )
    return repos


# --------------------------------------------------------------------------
# 去重状态
# --------------------------------------------------------------------------


def load_state() -> dict[str, str]:
    if not STATE_FILE.exists():
        return {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        posted = data.get("posted", {})
        return posted if isinstance(posted, dict) else {}
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[warn] state.json 读取失败，按空状态处理：{exc}", file=sys.stderr)
        return {}


def load_state_extra() -> tuple[dict[str, dict], dict[str, int]]:
    """读 state.json 里的历史明细和置顶消息 id。

    history: {full_name: {at, gained, total, topics, url, language, intro}}
    pins:    {"daily": message_id, "weekly": message_id}
    """
    if not STATE_FILE.exists():
        return {}, {}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}, {}
    history = data.get("history")
    pins = data.get("pins")
    return (
        history if isinstance(history, dict) else {},
        {k: int(v) for k, v in pins.items() if isinstance(v, int)} if isinstance(pins, dict) else {},
    )


def save_state(
    posted: dict[str, str],
    history: dict[str, dict] | None = None,
    pins: dict[str, int] | None = None,
) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=STATE_TTL_DAYS)
    kept: dict[str, str] = {}
    for key, stamp in posted.items():
        try:
            if datetime.fromisoformat(stamp) >= cutoff:
                kept[key] = stamp
        except ValueError:
            continue
    payload: dict = {"posted": kept}
    if history:
        # 明细只留 30 天，够做周报即可
        hist_cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        kept_hist: dict[str, dict] = {}
        for key, item in history.items():
            try:
                at = datetime.fromisoformat(str(item.get("at", "")))
            except ValueError:
                continue
            if at >= hist_cutoff:
                kept_hist[key] = item
        payload["history"] = kept_hist
    if pins:
        payload["pins"] = pins
    STATE_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def recently_posted(posted: dict[str, str], full_name: str, days: int) -> bool:
    stamp = posted.get(full_name)
    if not stamp:
        return False
    try:
        return datetime.fromisoformat(stamp) >= datetime.now(timezone.utc) - timedelta(days=days)
    except ValueError:
        return False


# --------------------------------------------------------------------------
# 可选：AI 生成中文简介
# --------------------------------------------------------------------------


def ai_complete(prompt: str, cfg: Config, max_tokens: int = 400, temperature: float = 0.3) -> str:
    """调 OpenAI 兼容接口。失败抛异常，由调用方决定怎么兜底。"""
    payload = json.dumps(
        {
            "model": cfg.ai_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{cfg.ai_base_url}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.ai_api_key}",
            # 部分网关（如 OpenCode/Cloudflare）会拦掉默认 urllib UA
            "User-Agent": "github-daily-bot/1.0",
            # OpenCode Go 要求稳定的 session 头，否则 400 MissingSessionID
            "x-opencode-session": os.environ.get("AI_SESSION_ID", "github-daily-bot"),
        },
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choice = data["choices"][0]
    content = (choice["message"].get("content") or "").strip()
    # 推理模型（deepseek-v4.1-flash 等）会把 max_tokens 全烧在 reasoning_content 上，
    # 正文一个字都不剩，返回空字符串 + finish_reason=length。必须当成错误，让上层重试。
    if not content and choice.get("finish_reason") == "length":
        used = (data.get("usage") or {}).get("completion_tokens")
        raise RuntimeError(f"推理占满 token 预算（completion_tokens={used}），正文为空，调大 max_tokens")
    return content


def _clean_ai_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip().strip("「」“”\"'")
    # 只去掉「中文 中文」之间的空格，保留英文单词间的空格
    text = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[\u4e00-\u9fa5])", "", text)
    text = re.sub(r"(?<=[\u4e00-\u9fa5])\s+(?=[，。！？；：、])", "", text)
    text = re.sub(r"(?<=[，。！？；：、])\s+(?=[\u4e00-\u9fa5])", "", text)
    return text


def ai_translate(text: str, cfg: Config, attempts: int = 3) -> str | None:
    """把英文描述翻成中文短句，用于没有中文简介的兜底。"""
    if not cfg.ai_api_key or not text.strip():
        return None
    prompt = (
        "把下面这段 GitHub 项目描述翻译成一句中文，用于频道卡片。\n"
        "要求：\n"
        "1. 只译核心功能，40 字以内，一句话说完\n"
        "2. 不要保留英文，不要加「这是」「该项目」这类开头\n"
        "3. 不要营销腔，只输出译文本身\n"
        f"<text>{text[:300]}</text>"
    )
    for attempt in range(attempts):
        try:
            out = _clean_ai_text(ai_complete(prompt, cfg, max_tokens=1500, temperature=0.2))
        except Exception as exc:  # noqa: BLE001 - 翻译失败不该拖垮推送
            print(f"[warn] AI 翻译失败（第 {attempt + 1} 次）：{exc}", file=sys.stderr)
            time.sleep(0.8)
            continue
        if out and has_cjk(out):
            return out[:60]
        # 网关会随机返回空内容，重试一次通常就好
        print(f"[warn] AI 翻译返回空/非中文（第 {attempt + 1} 次），重试", file=sys.stderr)
        time.sleep(0.8)
    return None


def ai_intro(repo: Repo, cfg: Config, attempts: int = 5) -> str | None:
    """中文简介，目标 80–110 字。接口会随机返回空，所以必须重试 + 长度校验。"""
    if not cfg.ai_api_key:
        print(f"[warn] 没有 AI_API_KEY，{repo.full_name} 简介只能走兜底", file=sys.stderr)
        return None
    prompt = (
        "你是「GitHub 每日热门」频道的编辑。为下面这个仓库写一段中文简介，用于频道卡片。\n"
        "要求：\n"
        "1. 一句话说清「这个项目解决什么问题」，不要罗列功能清单\n"
        "2. 80–110 字，控制在 4 行以内\n"
        "3. 说人话，不复制 README 的营销腔，不堆形容词\n"
        "4. 开头先说它是什么、能干什么，再说怎么用、省了什么\n"
        "5. 不用「赋能」「一站式」「颠覆」这类词\n"
        "6. 只输出正文，不要标题、不要引号、不要换行\n"
        f"<repo>{repo.full_name}</repo>\n"
        f"<description>{(repo.description or '')[:300]}</description>\n"
        f"<language>{repo.language}</language>"
    )
    reason = "未知"
    for attempt in range(1, attempts + 1):
        try:
            text = _clean_ai_text(ai_complete(prompt, cfg, max_tokens=4000, temperature=0.4))
        except Exception as exc:  # noqa: BLE001 - 网络/额度问题都不该拖垮推送
            reason = f"请求异常 {type(exc).__name__}: {exc}"
            # 429 是网关级限流，短睡只会继续撞墙；退避到 8 秒并让出配额
            time.sleep(8 if "429" in str(exc) else min(1.2 * attempt, 4))
            continue

        if not text:
            # 这个网关（opencode.ai）会以 200 + 空 body 的形式失败，必须当失败处理
            reason = "接口返回空内容"
            time.sleep(0.6)
            continue
        if not has_cjk(text):
            reason = "返回非中文"
            continue
        if len(text) < 60:
            reason = f"过短（{len(text)} 字）"
            # 太短大概率是模型偷懒，补一句再要
            prompt += (
                f"\n补充：上一版只有 {len(text)} 字，太短。"
                "必须写满 80–110 字，补上它的使用场景和具体省了什么。"
            )
            continue

        print(f"[ai] {repo.full_name} 简介 {len(text)} 字（第 {attempt} 次）", file=sys.stderr)
        return text

    print(f"[warn] AI 简介放弃（{repo.full_name}）：{reason}", file=sys.stderr)
    return None


# --------------------------------------------------------------------------
# 消息组装
# --------------------------------------------------------------------------


def esc(text: str) -> str:
    """Telegram HTML parse_mode 要求转义这三个字符。"""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def format_header(
    cfg: Config,
    count: int,
    periods: set[str] | None = None,
    ai_count: int = 0,
    top: list[Repo] | None = None,
) -> str:
    """当天的开场条：一行标题 + 一行最热项目速览，不铺长列表。"""
    if periods is None:
        periods = {cfg.since}
    labels = {"daily": "今日", "weekly": "本周", "monthly": "本月"}
    label = labels[next(iter(periods))] if len(periods) == 1 else "近期"
    today = datetime.now().strftime("%m/%d")

    stats = f"{count} 个项目"
    if ai_count:
        stats += f" · 🤖 {ai_count} 个 AI"

    lines = [
        f"<b>GitHub {label}热门 · {today}</b>",
        f"<i>{stats}</i>",
    ]
    if top:
        chips = "　".join(
            f'<a href="{r.url}">{esc(r.name)}</a>' for r in top[:5]
        )
        lines.append(f"🔥 最热　{chips}")
    return "\n".join(lines)


def header_buttons(cfg: Config, page_url: str = "") -> list[list[dict]]:
    """开场条上的互动按钮。"""
    row1 = [
        {"text": "🎴 网页榜单", "url": page_url or "https://github.com/trending"},
        {"text": "📊 GitHub 榜单", "url": "https://github.com/trending"},
    ]
    row2: list[dict] = []
    if cfg.manual_link:
        row2.append({"text": "📖 频道手册", "url": cfg.manual_link})
    row2.append({"text": "⭐ 点个 Star", "url": "https://github.com/djjjs22/github-ou"})
    return [row1, row2]


CURATED_FILE = ROOT / "content" / "curated.json"
_curated_cache: dict[str, str] | None = None


def load_curated() -> dict[str, str]:
    """人工/AI 写的中文一句话简介，优先于 README 原文。"""
    global _curated_cache
    if _curated_cache is None:
        try:
            data = json.loads(CURATED_FILE.read_text(encoding="utf-8"))
            _curated_cache = {
                k: v.strip() for k, v in data.items() if isinstance(v, str) and v.strip()
            }
        except FileNotFoundError:
            _curated_cache = {}
        except (json.JSONDecodeError, OSError) as exc:
            print(f"[warn] curated.json 读取失败：{exc}", file=sys.stderr)
            _curated_cache = {}
    return _curated_cache


def logo_text(owner: str) -> str:
    """把 owner 压成 2 行以内的英文 logo（卡片右上角那个方块）。"""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", owner).replace("_", " ").replace("-", " ")
    parts = [p for p in spaced.split() if p] or [owner]

    if len(parts) == 1:
        word = parts[0]
        if len(word) > 8:
            mid = len(word) // 2
            return f"{word[:mid]}<br>{word[mid:]}"
        return word[:1].upper() + word[1:]

    total = len(" ".join(parts))
    line1 = line2 = ""
    for part in parts:
        if len(line1) + len(part) <= total / 2 or not line1:
            line1 = f"{line1} {part}".strip()
        else:
            line2 = f"{line2} {part}".strip()
    line1 = line1[:1].upper() + line1[1:]
    line2 = line2[:1].upper() + line2[1:]
    return f"{line1}<br>{line2}" if line2 else line1


_INTRO_CACHE: dict[str, str] = {}
_AI_RATE_LIMITED = False

INTRO_MAX = 110  # 频道规范：简介 80–110 字


def prefetch_intros(repos: list[Repo], cfg: Config) -> None:
    """整批一次性生成简介。逐条调用会把 AI 网关打到 429（12-02 事故），必须先批量。"""
    global _AI_RATE_LIMITED
    if not cfg.ai_api_key or _AI_RATE_LIMITED:
        return
    todo = [r for r in repos if r.full_name not in _INTRO_CACHE]
    if not todo:
        return
    blocks = []
    for i, r in enumerate(todo, 1):
        blocks.append(
            f"{i}. <repo>{r.full_name}</repo> "
            f"<description>{(r.description or '')[:200]}</description> "
            f"<language>{r.language or ''}</language>"
        )
    prompt = (
        "你是「GitHub 每日热门」频道的编辑。为下面每个仓库写一段中文简介，用于频道卡片。\n"
        "每条要求：80–110 字；说清它解决什么问题、怎么用、省了什么；摘取核心内容，"
        "说人话，不罗列功能，不要营销腔，不用「赋能」「一站式」「颠覆」。\n"
        '严格输出 JSON 数组，格式 [{"i":1,"intro":"..."}]，只输出 JSON，不要其它文字。\n\n'
        + "\n".join(blocks)
    )
    try:
        items = json.loads(ai_complete(prompt, cfg, max_tokens=8000, temperature=0.4))
        for item in items:
            i = int(item.get("i", 0))
            text = _clean_ai_text(str(item.get("intro", "")))
            if 1 <= i <= len(todo) and 60 <= len(text) <= 150 and has_cjk(text):
                _INTRO_CACHE[todo[i - 1].full_name] = clamp_intro(text)
        print(f"✅ 批量预生成简介：{len(_INTRO_CACHE)} 条", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 - 失败交给逐条兜底，但不能反复撞限流
        _AI_RATE_LIMITED = True
        print(f"[warn] 批量简介失败，逐条兜底请求已限流：{exc}", file=sys.stderr)


def clamp_intro(text: str, limit: int = INTRO_MAX) -> str:
    """硬性收在 110 字内，优先在句号处收尾，避免出现 120 字这种超标。"""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    idx = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"), cut.rfind("；"))
    if idx >= 60:
        return cut[: idx + 1]
    return cut.rstrip("，、；： ") + "…"


def intro_text(repo: Repo, cfg: Config) -> str:
    """卡片里的简介：手写 > AI > README 原文兜底。目标 80–110 字。"""
    if repo.full_name in _INTRO_CACHE:
        return _INTRO_CACHE[repo.full_name]
    text = clamp_intro(_intro_text_uncached(repo, cfg))
    _INTRO_CACHE[repo.full_name] = text
    return text


def _intro_text_uncached(repo: Repo, cfg: Config) -> str:
    if curated := load_curated().get(repo.full_name):
        return curated
    if text := ai_intro(repo, cfg):
        return text

    desc = re.sub(r"\s+", " ", repo.description or "").strip()
    if not desc:
        return ""

    if has_cjk(desc):
        # 中文描述直接用原文，别只截一句——截短了就成了「终身个性化辅导。」这种没信息量的碎片
        return shorten_text(desc, 110)

    # 英文描述：整段翻译，同样不要只译首句
    if translated := ai_translate(desc, cfg):
        return translated
    # 翻译也失败就不显示简介行，别用废话占位置
    return ""


def history_entry(repo: Repo, topics: list[str], cfg: Config, at: str) -> dict:
    """记一条发送明细，周报/清单要用。"""
    return {
        "at": at,
        "gained": repo.stars_gained,
        "total": repo.stars_total,
        "topics": topics[:5],
        "language": repo.language,
        "intro": intro_text(repo, cfg),
        "url": repo.url,
    }


def pick_best(picked: list[Repo]) -> Repo:
    """挑「今日最值得看的 1 个」：优先今日 star 增量，其次总 star。"""
    return max(picked, key=lambda r: (r.stars_gained, r.stars_total))


def format_daily_pick(
    repo: Repo,
    topics: list[str],
    cfg: Config,
    peak: int = 0,
) -> str:
    """置顶用的「今日最值得看的 1 个」。

    Telegram 规范：置顶位是给"一眼看完"用的，最多 3 行正文 + 按钮。
    """
    today = datetime.now().strftime("%m-%d")
    meta = f"{lang_badge(repo.language)} {esc(repo.language or '未知')}"
    if repo.stars_total:
        meta += f" · ⭐ {repo.stars_total:,}"
    if repo.stars_gained:
        meta += f" · {repo.period_label} <b>+{repo.stars_gained:,}</b>"

    lines = [
        f"<b>📌 今日最值得看的 1 个 · {today} 更新</b>",
        f'<a href="{repo.url}"><b>{esc(repo.full_name)}</b></a>',
        meta,
    ]
    if topics:
        chips = "　".join(f"#{esc(t)}" for t in topics[:3])
        lines.append(f"🏷 {chips}")
    # 置顶也要有完整简介，不能只剩一行元数据（用户 12-02 明确要求）
    if intro := intro_text(repo, cfg):
        lines += ["", "<b>📖 项目简介</b>", esc(clamp_intro(intro, 110))]
    return "\n".join(lines)


# 卡片主色按编程语言取 GitHub linguist 官方色，让同一批卡片彼此可辨
LANGUAGE_COLORS = {
    "Python": "#3572A5",
    "TypeScript": "#3178C6",
    "JavaScript": "#F1E05A",
    "Rust": "#DEA584",
    "Go": "#00ADD8",
    "C++": "#F34B7D",
    "C": "#555555",
    "C#": "#178600",
    "Java": "#B07219",
    "Ruby": "#701516",
    "PHP": "#4F5D95",
    "Swift": "#F05138",
    "Kotlin": "#A97BFF",
    "Dart": "#00B4AB",
    "HTML": "#E34C26",
    "CSS": "#563D7C",
    "Shell": "#89E051",
    "Vue": "#41B883",
    "Svelte": "#FF3E00",
    "Astro": "#FF5A03",
    "Zig": "#EC915C",
    "Lua": "#000080",
    "Jupyter Notebook": "#DA5B0B",
    "Objective-C": "#438EFF",
    "Dockerfile": "#384D54",
    "Makefile": "#427819",
    "TeX": "#3D6117",
    "Solidity": "#AA6746",
    "Elixir": "#6E4A7E",
    "Scala": "#C22D40",
    "Haskell": "#5E5086",
    "Perl": "#0298C3",
}
CARD_FALLBACK_COLOR = "#6E7681"  # 语言未知时的中性灰


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    return "#%02X%02X%02X" % tuple(max(0, min(255, round(c))) for c in rgb)


def _mix(color: str, target: tuple[int, int, int], ratio: float) -> str:
    """把 color 朝 target 混合 ratio（0~1），用于压暗/提亮。"""
    r, g, b = _hex_to_rgb(color)
    return _rgb_to_hex(
        (
            r + (target[0] - r) * ratio,
            g + (target[1] - g) * ratio,
            b + (target[2] - b) * ratio,
        )
    )


def _luminance(color: str) -> float:
    r, g, b = (c / 255 for c in _hex_to_rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def card_palette(language: str) -> tuple[str, str, str]:
    """返回 (accent, accent_deep, accent_soft)。

    accent 用于色条 / 简介竖条；accent_deep 用于序号与 logo 底色，
    保证在白底上可读（JavaScript 黄这类浅色会继续压暗到够深）；
    accent_soft 是接近白的同色，仅作卡片外壁纸。
    """
    accent = LANGUAGE_COLORS.get(language, CARD_FALLBACK_COLOR)
    deep = accent
    for ratio in (0.35, 0.5, 0.65):
        if _luminance(deep) <= 0.26:
            break
        deep = _mix(accent, (0, 0, 0), ratio)
    return accent, deep, _mix(accent, (255, 255, 255), 0.88)


def clamp_card_intro(text: str, repo_len: int) -> str:
    """卡片高度固定（1080×1400），简介按标题占的行数留预算，超出按句末截断。

    标题一行时留 180 字，超过 28 个字符的仓库名会折行，预算收到 150 字。
    图上的简介只是摘要，完整内容仍在图说和网页版里。
    """
    budget = 150 if repo_len > 28 else 180
    if len(text) <= budget:
        return text
    cut = text[:budget]
    idx = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"), cut.rfind("；"))
    if idx >= 60:
        return cut[: idx + 1]
    return cut.rstrip("，、,;； ") + "…"


def build_card(
    repo: Repo,
    topics: list[str],
    cfg: Config,
    index: int = 1,
    total: int = 1,
) -> dict:
    tags = topics[:3] or ["开源"]
    accent, accent_deep, accent_soft = card_palette(repo.language)
    site = cfg.site_base_url.replace("https://", "").replace("http://", "").rstrip("/")
    name_len = len(repo.full_name)
    title_class = "xlong" if name_len > 34 else ("long" if name_len > 26 else "")
    return {
        "title": f"{repo.full_name} · GitHub 每日热门",
        "title_class": title_class,
        "repo": repo.full_name,
        "rank": f"{index:02d}",
        "total": f"{total:02d}",
        "period": repo.period_label or "今日",
        "page": f"{index:02d} / {total:02d}",
        "logo": logo_text(repo.owner),
        "language": f"{repo.language or '未知'} · 开源免费",
        "stars": f"{repo.stars_total:,}",
        "delta": f"+{repo.stars_gained:,}",
        "url": repo.url,
        "tags": "".join(f'<span class="chip">#{t}</span>' for t in tags),
        "intro": clamp_card_intro(intro_text(repo, cfg), len(repo.full_name)),
        "hint": f"完整介绍与同类项目　{site}" if site else "",
        "accent": accent,
        "accent_deep": accent_deep,
        "accent_soft": accent_soft,
    }


RENDER_SCRIPT = ROOT / "templates" / "render.py"
RENDER_OUT = ROOT / "templates" / "out"


def render_cards(cards: list[dict]) -> dict[str, Path]:
    """调 templates/render.py 批量出图，返回 {repo: png 路径}。"""
    if not RENDER_SCRIPT.exists():
        raise RuntimeError("找不到 templates/render.py")

    RENDER_OUT.mkdir(parents=True, exist_ok=True)
    for old in RENDER_OUT.glob("*.png"):
        old.unlink()

    data_file = ROOT / "cards.json"
    data_file.write_text(json.dumps(cards, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, str(RENDER_SCRIPT), str(data_file)],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:300] or "render.py 执行失败")

    files = sorted(RENDER_OUT.glob("[0-9][0-9]-*.png"))
    if len(files) < len(cards):
        raise RuntimeError(f"只出了 {len(files)} 张图，期望 {len(cards)} 张")
    return {card["repo"]: path for card, path in zip(cards, files)}


TOPIC_GROUP_RE = re.compile(r'prc-TopicTag-TopicTagGroup[^>]*>(.*?)</div>', re.S)
TOPIC_RE = re.compile(r'href="/topics/([^"]+)"')


def parse_topics(page: str) -> list[str]:
    """只从仓库的 Topics 分组里取，避免把页脚的导航标签当成主题。"""
    block = TOPIC_GROUP_RE.search(page)
    if not block:
        return []
    seen: list[str] = []
    for topic in TOPIC_RE.findall(block.group(1)):
        if topic not in seen:
            seen.append(topic)
    return seen[:3]

def fetch_topics(repo: Repo) -> list[str]:
    """走 GitHub API 取 topics（页面 HTML 里已不含该信息）。失败返回空。"""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "github-daily-bot"}
    # 匿名调用只有 60 次/小时，扩源后很容易撞 403；workflow 里注入 GITHUB_TOKEN 后是 5000 次
    if token := os.environ.get("GITHUB_TOKEN", "").strip():
        headers["Authorization"] = f"Bearer {token}"
    try:
        raw = http_get(
            f"https://api.github.com/repos/{repo.full_name}/topics",
            headers=headers,
        )
        names = json.loads(raw).get("names") or []
        return [str(n) for n in names[:3]]
    except Exception as exc:  # noqa: BLE001 - topics 拿不到不影响发布
        print(f"[warn] {repo.full_name} topics 获取失败：{exc}", file=sys.stderr)
        return []


OG_RE = re.compile(r'<meta property="og:image" content="([^"]+)"')


def fetch_repo_meta(
    repo: Repo, with_image: bool = True
) -> tuple[bytes | None, str, list[str]]:
    """抓仓库页面，拿 topics（可选：社交预览图）。任何一步失败都不致命。"""
    try:
        page = http_get(repo.url)
    except RuntimeError as exc:
        print(f"[warn] {repo.full_name} 页面抓取失败：{exc}", file=sys.stderr)
        page = ""

    topics = fetch_topics(repo)

    if not with_image:
        return None, "image/png", topics

    image_url = ""
    if m := OG_RE.search(page):
        image_url = htmllib.unescape(m.group(1))
    # 没设自定义预览时 GitHub 会返回组织头像，那种情况下换成标准生成的卡片
    if not image_url or "avatars.githubusercontent.com" in image_url:
        image_url = f"https://opengraph.githubassets.com/1/{repo.full_name}"

    image: bytes | None = None
    content_type = "image/png"
    # 429 多半是并发太高，退避重试；再不行换标准卡片 URL 兜底
    candidates = [image_url]
    standard = f"https://opengraph.githubassets.com/1/{repo.full_name}"
    if standard not in candidates:
        candidates.append(standard)

    for attempt, url in enumerate(candidates, 1):
        try:
            image, content_type = http_get_bytes(url)
            break
        except RuntimeError as exc:
            print(f"[warn] {repo.full_name} 预览图第 {attempt} 次失败：{exc}", file=sys.stderr)
            if attempt < len(candidates):
                time.sleep(3)  # 退避，避开 429

    return image, content_type, topics


AI_HINTS = (
    "ai", "llm", "gpt", "agent", "rag", "mcp", "diffusion", "transformer",
    "machine-learning", "deep-learning", "neural", "prompt", "chatbot",
    "openai", "claude", "gemini", "llama", "embedding", "vision", "大模型",
)


def is_ai_project(repo: Repo) -> bool:
    """粗判是不是 AI 相关的项目，用于头部统计。"""
    blob = f"{repo.full_name} {repo.description or ''} {repo.language or ''}".lower()
    return any(k in blob for k in AI_HINTS)


def shorten_text(text: str, limit: int = 46) -> str:
    """按句号截断；实在没有句号就硬截并加省略号。"""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[: limit + 12]
    idx = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"), cut.rfind("."))
    if idx >= 18:
        return cut[: idx + 1]
    return text[:limit].rstrip(" ,，、") + "…"


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fa5" for ch in text)


def short_intro(repo: Repo, cfg: Config, limit: int = 40) -> str:
    """简介压缩成一句话。

    只保留中文简介：英文 README 原文对中文读者是噪音，而配图已经承载了
    仓库自己的英文描述，所以纯英文直接不显示（见 format_post 的兜底）。
    """
    text = intro_text(repo, cfg).strip()
    if not has_cjk(text):
        return ""
    return shorten_text(text, limit)


LANG_EMOJI = {
    "python": "🐍", "typescript": "🟦", "javascript": "🟨", "go": "🐹", "rust": "🦀",
    "java": "☕", "c": "🅲", "c++": "➕", "c#": "🎯", "ruby": "💎", "php": "🐘",
    "swift": "🕊", "kotlin": "🟪", "shell": "🐚", "html": "🌐", "css": "🎨",
    "vue": "💚", "svelte": "🔥", "dart": "🎪", "lua": "🌙", "r": "📊", "julia": "🔵",
    "scala": "🧗", "elixir": "💧", "zig": "⚡", "crystal": "🔷", "makefile": "🔧",
    "objective-c": "🟤", "haskell": "🟣", "jupyter notebook": "📓",
}


def lang_badge(language: str) -> str:
    """语言对应的一个 emoji，给视觉上一点区分度。"""
    return LANG_EMOJI.get((language or "").strip().lower(), "🛠")


def heat_bar(gained: int, peak: int) -> str:
    """把 star 增量画成 5 格热度条，越热格子越多。"""
    if peak <= 0 or gained <= 0:
        return ""
    filled = max(1, min(5, round(gained / peak * 5)))
    return "🔥" * filled + "·" * (5 - filled)


def format_post(repo: Repo, index: int, total: int, topics: list[str], cfg: Config) -> str:
    """标准卡片格式（以频道 151 号消息为基准）。

    结构固定：标题 / 空行 / 项目名称 / 开发语言 / 热度 / 项目链接 / 标签 /
    空行 / 项目简介。字段之间用全角空格对齐，视觉上成一列。
    """
    lines = [
        f'<a href="{repo.url}"><b>{esc(repo.full_name)}</b></a>',
        "",
        f"📦 项目名称　{esc(repo.full_name)}",
        f"💻 开发语言　{esc(repo.language or '未知')} · 开源免费",
        f'⭐ 热度　　　<a href="{repo.url}/stargazers">{repo.stars_total:,} Stars</a>'
        + (f" · {repo.period_label} <b>+{repo.stars_gained:,}</b>" if repo.stars_gained else ""),
        f'🔗 项目链接　<a href="{repo.url}">点击访问 GitHub</a>',
    ]

    if topics:
        chips = "　".join(
            f'<a href="https://github.com/topics/{esc(t)}">#{esc(t)}</a>' for t in topics
        )
        lines.append(f"🏷 标签　　　{chips}")

    if intro := intro_text(repo, cfg):
        lines += ["", "<b>📖 项目简介</b>", esc(intro)]

    return "\n".join(lines)


def format_card_caption(
    repo: Repo,
    topics: list[str],
    index: int,
    total: int,
    page_url: str,
    cfg: Config,
) -> str:
    """卡片图里已经有名称/语言/热度/链接/标签，图说只留排名、一句话和出口，避免重复。"""
    head = f'<a href="{repo.url}"><b>#{index:02d}</b> {esc(repo.full_name)}</a>'
    if repo.stars_gained:
        head += f" · {repo.period_label} <b>+{repo.stars_gained:,}</b> ★"
    lines = [head]

    intro = intro_text(repo, cfg)
    if intro:
        budget = 260  # caption 上限 1024，留足空间给链接行
        if len(intro) > budget:
            cut = intro[:budget]
            idx = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"))
            intro = cut[: idx + 1] if idx >= 80 else cut
        lines += ["", esc(intro)]

    links = [f'<a href="{repo.url}">仓库</a>']
    if page_url:
        links.append(f'<a href="{page_url}">网页版</a>')
    if topics:
        links.append(f'<a href="https://github.com/topics/{esc(topics[0])}">#{esc(topics[0])}</a>')
    lines += ["", " ｜ ".join(links)]
    return "\n".join(lines).strip()


def format_caption(repo: Repo, topics: list[str], cfg: Config) -> str:
    """图片消息图说，字段与正文一致（caption 不支持 blockquote，简介用普通行）。"""
    lines = [
        f'<a href="{repo.url}"><b>{esc(repo.full_name)}</b></a>',
        "",
        f"📦 项目名称　{esc(repo.full_name)}",
        f"💻 开发语言　{esc(repo.language or '未知')} · 开源免费",
        f'⭐ 热度　　　<a href="{repo.url}/stargazers">{repo.stars_total:,} Stars</a>'
        + (f" · {repo.period_label} <b>+{repo.stars_gained:,}</b>" if repo.stars_gained else ""),
        f'🔗 项目链接　<a href="{repo.url}">点击访问 GitHub</a>',
    ]

    if topics:
        chips = "　".join(
            f'<a href="https://github.com/topics/{esc(t)}">#{esc(t)}</a>' for t in topics
        )
        lines.append(f"🏷 标签　　　{chips}")

    intro = intro_text(repo, cfg)
    if intro:
        # caption 上限 1024，留 300 字给字段和链接
        budget = max(150, 900 - len("\n".join(lines)))
        if len(intro) > budget:
            cut = intro[:budget]
            idx = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"))
            intro = cut[: idx + 1] if idx >= 60 else cut
        lines += ["", "<b>📖 项目简介</b>", esc(intro)]

    return "\n".join(lines).strip()


def post_buttons(repo: Repo, topics: list[str], cfg: Config) -> list[list[dict]]:
    """标准 6 按钮，与 151 号消息一致。"""
    owner = repo.owner
    row1 = [
        {"text": "📦 打开仓库", "url": repo.url},
        {"text": "📈 Star 趋势", "url": f"https://star-history.com/#{repo.full_name}&Date"},
    ]

    if topics:
        row2 = [{"text": "🏷 同类项目", "url": f"https://github.com/topics/{topics[0]}"}]
    else:
        row2 = [{"text": "🔍 搜同类", "url": f"https://github.com/search?q={owner}&type=repositories"}]

    row2.append({"text": "👤 作者主页", "url": f"https://github.com/{owner}"})

    row3 = [{"text": "📊 今日榜单", "url": "https://github.com/trending"}]
    if cfg.manual_link:
        row3.append({"text": "📖 频道手册", "url": cfg.manual_link})

    return [row1, row2, row3]


def pick_buttons(repo: Repo, cfg: Config) -> list[list[dict]]:
    """置顶精选的按钮：只留能立刻动手的入口，不重复正文里的链接。"""
    row1 = [
        {"text": "📦 打开仓库", "url": repo.url},
        {"text": "📈 Star 趋势", "url": f"https://star-history.com/#{repo.full_name}&Date"},
    ]
    row2 = [
        {"text": "👤 作者主页", "url": f"https://github.com/{repo.owner}"},
        {"text": "📊 今日榜单", "url": "https://github.com/trending"},
    ]
    if cfg.manual_link:
        row2.append({"text": "📖 频道手册", "url": cfg.manual_link})
    return [row1, row2]


# --------------------------------------------------------------------------
# Telegram
# --------------------------------------------------------------------------


ERROR_HINTS = {
    "chat not found": "chat_id 不对，或者机器人还没被拉进频道",
    "not enough rights": "机器人不是管理员，或没有「发送消息」权限",
    "not a member": "机器人还没被加进这个频道",
    "bot was blocked": "机器人被用户/频道拉黑了",
    "unauthorized": "TELEGRAM_BOT_TOKEN 填错了",
    "chat_write_forbidden": "机器人没有在该频道发消息的权限，请设为管理员",
}


def tg_api(cfg: Config, method: str, params: dict[str, str] | None = None) -> dict:
    """调用 Telegram Bot API（表单），返回 result 字段。"""
    return _tg_post(
        cfg,
        method,
        urllib.parse.urlencode(params or {}).encode("utf-8"),
        "application/x-www-form-urlencoded",
    )


def _tg_post(cfg: Config, method: str, body: bytes, content_type: str) -> dict:
    url = f"{cfg.api_base}/bot{cfg.bot_token}/{method}"

    for attempt in range(3):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": content_type})
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8", "replace")).get("result", {})
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(body)
            except json.JSONDecodeError:
                detail = {"description": body[:200]}

            desc = str(detail.get("description", ""))
            retry_after = (detail.get("parameters") or {}).get("retry_after")

            # 触发频率限制：等 Telegram 指定的秒数再来
            if exc.code == 429 and retry_after:
                wait = int(retry_after) + 1
                print(f"[rate-limit] 被限流，等待 {wait}s", file=sys.stderr)
                time.sleep(wait)
                continue

            hint = next((v for k, v in ERROR_HINTS.items() if k in desc.lower()), "")
            raise RuntimeError(
                f"Telegram 返回 {exc.code}：{desc}" + (f"\n👉 提示：{hint}" if hint else "")
            ) from exc
        except urllib.error.URLError as exc:
            if attempt == 2:
                raise RuntimeError(f"连不上 Telegram：{exc.reason}") from exc
            time.sleep(2 * (attempt + 1))

    raise RuntimeError("Telegram 请求失败：重试次数用尽（可能持续被限流）")


def tg_send_photo(
    cfg: Config,
    image: bytes,
    caption: str,
    buttons: list[list[dict]] | None = None,
    content_type: str = "image/png",
) -> dict:
    """发一张图 + 图说（multipart，用标准库手搓）。返回 result（含 message_id）。"""
    boundary = "----trending" + uuid.uuid4().hex
    chunks: list[bytes] = []
    ext = "jpg" if "jpeg" in content_type else "png"

    def field(name: str, value: str) -> None:
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
            + value.encode("utf-8")
            + b"\r\n"
        )

    field("chat_id", cfg.chat_id)
    if caption:
        field("caption", caption)
        field("parse_mode", "HTML")
    if buttons:
        field("reply_markup", json.dumps({"inline_keyboard": buttons}, ensure_ascii=False))

    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="preview.{ext}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n".encode()
        + image
        + b"\r\n"
    )
    chunks.append(f"--{boundary}--\r\n".encode())

    return _tg_post(
        cfg,
        "sendPhoto",
        b"".join(chunks),
        f"multipart/form-data; boundary={boundary}",
    )


def tg_pin(cfg: Config, message_id: int) -> None:
    tg_api(
        cfg,
        "pinChatMessage",
        {"chat_id": cfg.chat_id, "message_id": str(message_id), "disable_notification": "true"},
    )


def tg_unpin(cfg: Config, message_id: int) -> None:
    """取消某条置顶。只针对我们自己钉的那一条，不动用户置顶。"""
    tg_api(
        cfg,
        "unpinChatMessage",
        {"chat_id": cfg.chat_id, "message_id": str(message_id)},
    )


POLL_ICONS = ("🔥", "🚀", "💡", "⚡", "🎯", "🧩", "🛠", "🧪", "📦", "🌟")


def poll_label(repo: Repo, index: int = 0) -> str:
    """投票选项：短名 + 一个不重复的图标。

    语言徽章在投票里会大面积重复（好几个项目都是 TypeScript），
    所以这里改用轮转图标，保证同一个投票里每个选项的图标都不一样。
    """
    label = repo.name
    if len(label) > 22:
        label = label[:21] + "…"
    icon = POLL_ICONS[index % len(POLL_ICONS)]
    return f"{icon} {label}"


def tg_send_poll(cfg: Config, question: str, options: list[str]) -> dict:
    """发一个投票（匿名、单选）。options 最多 10 个。"""
    params = {
        "chat_id": cfg.chat_id,
        "question": question,
        "options": json.dumps(options[:10], ensure_ascii=False),
        "is_anonymous": "true",
        "disable_web_page_preview": "true",
    }
    return tg_api(cfg, "sendPoll", params)


def tg_edit_text(
    cfg: Config,
    message_id: int,
    text: str,
    buttons: list[list[dict]] | None = None,
) -> dict:
    """编辑已有消息（用来每天更新同一条置顶消息，按钮也能一起换）。"""
    params = {
        "chat_id": cfg.chat_id,
        "message_id": str(message_id),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    if buttons:
        params["reply_markup"] = json.dumps({"inline_keyboard": buttons}, ensure_ascii=False)
    return tg_api(cfg, "editMessageText", params)


def tg_send_document(
    cfg: Config, filename: str, content: bytes, caption: str = ""
) -> dict:
    """发一个文档附件（multipart）。"""
    boundary = "----trendingdoc" + uuid.uuid4().hex
    chunks: list[bytes] = []

    def field(name: str, value: str) -> None:
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
            + value.encode("utf-8")
            + b"\r\n"
        )

    field("chat_id", cfg.chat_id)
    if caption:
        field("caption", caption)
        field("parse_mode", "HTML")
    chunks.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
        f'filename="{filename}"\r\nContent-Type: application/markdown\r\n\r\n'.encode()
        + content
        + b"\r\n"
    )
    chunks.append(f"--{boundary}--\r\n".encode())

    return _tg_post(
        cfg,
        "sendDocument",
        b"".join(chunks),
        f"multipart/form-data; boundary={boundary}",
    )



def send_telegram(
    cfg: Config, text: str, buttons: list[list[dict]] | None = None
) -> dict:
    params = {
        "chat_id": cfg.chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    if buttons:
        params["reply_markup"] = json.dumps({"inline_keyboard": buttons}, ensure_ascii=False)
    return tg_api(cfg, "sendMessage", params)


def tg_react(cfg: Config, message_id: int, emoji: str = "👍") -> None:
    """给刚发的消息预置一个表情，读者点一下就能接力。失败不致命。"""
    try:
        tg_api(
            cfg,
            "setMessageReaction",
            {
                "chat_id": cfg.chat_id,
                "message_id": str(message_id),
                "reaction": json.dumps([{"type": "emoji", "emoji": emoji}]),
            },
        )
    except RuntimeError as exc:
        print(f"[warn] 预置表情失败：{exc}", file=sys.stderr)



def check_setup(cfg: Config) -> int:
    """部署前自检：token 是否有效、机器人是否在频道里且有发言权限。"""
    ok = True

    try:
        me = tg_api(cfg, "getMe")
        print(f"✅ Bot Token 有效：@{me.get('username')}")
    except RuntimeError as exc:
        print(f"❌ Bot Token 有问题：{exc}")
        return 1

    try:
        chat = tg_api(cfg, "getChat", {"chat_id": cfg.chat_id})
        title = chat.get("title") or chat.get("username") or cfg.chat_id
        print(f"✅ 频道可访问：{title}（type={chat.get('type')}）")
    except RuntimeError as exc:
        print(f"❌ 频道访问失败：{exc}")
        ok = False

    if ok:
        try:
            tg_api(cfg, "sendMessage", {"chat_id": cfg.chat_id, "text": "✅ 自检通过，机器人可以在这里发消息。"})
            print("✅ 已发送一条测试消息，去频道里确认一下")
        except RuntimeError as exc:
            print(f"❌ 无法发送消息：{exc}")
            ok = False

    return 0 if ok else 1


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

MANUAL_TEXT = """👋 <b>欢迎订阅「GitHub 每日热门」</b>

每天 09:00（北京时间），从 GitHub 当天趋势里挑 5 个真值得看的项目，
用一句中文说清它到底解决什么问题。

━━━━━━━━━━━━━━

<b>📌 收录标准</b>
· 只取当天 star 增速靠前的项目
· 同一个项目 3 天内不重复推
· 不收资源大全、不收刷星项目
· 简介说人话，不复制 README

<b>🧭 怎么用</b>
· 点项目名直接进仓库
· 每天一条图文，图上就是当天榜单
· 这条消息长期置顶

<b>⚠️ 说明</b>
数据来自 github.com/trending，不是 GitHub 官方榜单。
推荐不代表背书，用之前自己看一眼 LICENSE。"""


def post_manual(cfg: Config) -> int:
    result = tg_api(
        cfg,
        "sendMessage",
        {
            "chat_id": cfg.chat_id,
            "text": MANUAL_TEXT,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        },
    )
    message_id = result.get("message_id")
    print(f"✅ 手册已发送，message_id={message_id}")

    try:
        tg_pin(cfg, message_id)
        print("📌 已置顶")
    except RuntimeError as exc:
        print(f"⚠️ 置顶失败（去频道里手动置顶一下）：{exc}")

    chat = tg_api(cfg, "getChat", {"chat_id": cfg.chat_id})
    username = chat.get("username") or ""
    if username:
        print(f"🔗 https://t.me/{username}/{message_id}")
    return 0



def load_dotenv(path: Path) -> None:
    """极简 .env 读取，只用于本地调试；已存在的环境变量优先。"""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def run_extras_only(cfg: Config, window_hours: int = 24) -> int:
    """只补运营件（置顶精选 + 投票），不重复发项目。

    用于：当天项目已经发过了，想补置顶或补投票时。
    """
    posted = load_state()
    history, pins = load_state_extra()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=window_hours)

    # 最近发过的项目名
    recent: list[str] = []
    for name, stamp in posted.items():
        try:
            if datetime.fromisoformat(stamp) >= cutoff:
                recent.append(name)
        except ValueError:
            continue
    if not recent:
        print(f"最近 {window_hours} 小时没有推送记录，先跑一次常规推送", file=sys.stderr)
        return 0

    # 从各周期榜单里把增量数据补回来
    repo_map: dict[str, Repo] = {}
    for since in ("daily", "weekly", "monthly"):
        try:
            for r in fetch_trending(since):
                repo_map.setdefault(r.full_name, r)
        except RuntimeError as exc:
            print(f"[warn] {since} 榜单抓取失败：{exc}", file=sys.stderr)

    repos: list[Repo] = []
    for name in recent:
        repos.append(repo_map.get(name, Repo(*name.split("/", 1))))
    repos.sort(key=lambda r: (r.stars_gained, r.stars_total), reverse=True)

    print(f"最近推送 {len(repos)} 个项目", file=sys.stderr)

    if cfg.dry_run:
        for r in repos:
            print(f"  {r.full_name}  +{r.stars_gained}")
        return 0

    # 置顶精选
    pick = pick_best(repos)
    peak = max((r.stars_gained for r in repos), default=0)
    _, _, topics = fetch_repo_meta(pick, with_image=False)
    pick_text = format_daily_pick(pick, topics, cfg, peak)
    pick_btns = pick_buttons(pick, cfg)
    if pin_id := pins.get("daily_pick"):
        try:
            tg_edit_text(cfg, pin_id, pick_text, pick_btns)
            print("✅ 已更新置顶精选", file=sys.stderr)
        except RuntimeError:
            res = send_telegram(cfg, pick_text, pick_btns)
            new_id = res.get("message_id")
            if new_id:
                tg_pin(cfg, new_id)
                pins["daily_pick"] = new_id
            print("♻️ 置顶重建", file=sys.stderr)
    else:
        res = send_telegram(cfg, pick_text, pick_btns)
        new_id = res.get("message_id")
        if new_id:
            tg_pin(cfg, new_id)
            pins["daily_pick"] = new_id
        print("📌 已置顶今日精选", file=sys.stderr)

    # 投票
    if cfg.send_poll and len(repos) >= 2:
        try:
            tg_send_poll(
                cfg,
                "今天哪个最香？",
                [poll_label(r, i) for i, r in enumerate(repos[: max(2, cfg.poll_options)])],
            )
            print("🗳 投票已发出", file=sys.stderr)
        except RuntimeError as exc:
            print(f"[warn] 投票失败：{exc}", file=sys.stderr)

    save_state(posted, history, pins)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GitHub Trending → Telegram")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不发送，也不写 state")
    parser.add_argument("--check", action="store_true", help="自检 token 与频道权限，并发一条测试消息")
    parser.add_argument("--post-manual", action="store_true", help="发送并置顶频道手册")
    parser.add_argument("--limit", type=int, default=None, help="本次最多发几条")
    parser.add_argument("--extras-only", action="store_true", help="只补置顶精选和投票，不发新项目")
    parser.add_argument("--force", action="store_true", help="忽略「今天已发过」的限制，强制再发一批")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    cfg = Config.from_env()
    cfg.dry_run = args.dry_run or cfg.dry_run
    if args.limit is not None:
        cfg.limit = args.limit

    if not cfg.dry_run or args.check:
        required = {
            "TELEGRAM_BOT_TOKEN": cfg.bot_token,
            "TELEGRAM_CHAT_ID": cfg.chat_id,
        }
        missing = [name for name, value in required.items() if not value]
        if missing:
            print(f"缺少环境变量：{', '.join(missing)}", file=sys.stderr)
            return 2

    if args.check:
        return check_setup(cfg)

    if args.post_manual:
        return post_manual(cfg)

    if args.extras_only:
        return run_extras_only(cfg)

    posted = load_state()

    # 每天只发一批：当天已发满就不再补发，避免定时延迟 + 手动触发叠成两三批
    if not args.force and not cfg.dry_run:
        today = datetime.now(timezone.utc).date()
        today_count = 0
        for stamp in posted.values():
            try:
                if datetime.fromisoformat(stamp).date() == today:
                    today_count += 1
            except ValueError:
                continue
        if today_count >= cfg.limit:
            print(
                f"今天已经发过 {today_count} 条，跳过本次（确需补发请加 --force）",
                file=sys.stderr,
            )
            return 0
        if today_count > 0:
            # 上一次中途失败/只发了一部分：只补差额，不重发整批，也不漏发
            cfg.limit = cfg.limit - today_count
            print(
                f"今天已发 {today_count} 条，本次只补差额 {cfg.limit} 条",
                file=sys.stderr,
            )
    picked: list[Repo] = []
    picked_names: set[str] = set()
    skipped_dup = 0
    skipped_filter = 0

    # 先按主周期取；重复/不达标的直接换掉，用下一个顺位补位。
    # 主榜单不够时依次回退到更长的周期，避免当天榜单全是已发项目而空仓。
    periods = [cfg.since] + [p for p in ("daily", "weekly", "monthly") if p != cfg.since]
    langs = [""] + list(cfg.trending_langs)
    pool_raw = 0
    for since in periods:
        if len(picked) >= cfg.limit:
            break
        for lang in langs:
            if len(picked) >= cfg.limit:
                break
            label = f"{since}/{lang}" if lang else since
            url = (
                TRENDING_URL_LANG.format(lang=urllib.parse.quote(lang), since=since)
                if lang
                else TRENDING_URL.format(since=since)
            )
            print(f"抓取 {url} ...", file=sys.stderr)
            try:
                repos = fetch_trending(since, lang)
            except RuntimeError as exc:
                print(f"⚠️ {label} 抓取失败：{exc}", file=sys.stderr)
                continue
            pool_raw += len(repos)
            print(f"共解析到 {len(repos)} 个项目（{label}）", file=sys.stderr)
            for repo in repos:
                if len(picked) >= cfg.limit:
                    break
                if repo.stars_gained < cfg.min_stars_today:
                    skipped_filter += 1
                    continue
                # 重复项直接换掉，用榜单里的下一个顺位补位，保证发满 limit
                if repo.full_name in picked_names or (
                    cfg.dedup_days > 0 and recently_posted(posted, repo.full_name, cfg.dedup_days)
                ):
                    skipped_dup += 1
                    continue
                picked.append(repo)
                picked_names.add(repo.full_name)

    if pool_raw:
        print(
            f"候选池：{pool_raw} 条原始条目 | 替换 {skipped_dup} 条重复 | "
            f"过滤 {skipped_filter} 条 star 不足 {cfg.min_stars_today} | 可用 {len(picked)} 条",
            file=sys.stderr,
        )

    if not picked:
        print("本次没有新项目可发（都被去重或过滤掉了）", file=sys.stderr)
        return 0

    # ---- 质量闸门：没有合格中文简介的条目一律不发 ----
    prefetch_intros(picked, cfg)
    qualified: list[Repo] = []
    for repo in picked:
        intro = intro_text(repo, cfg)
        if len(intro) < 60:
            print(
                f"[warn] 简介不合格（{len(intro)} 字），拦下 {repo.full_name}",
                file=sys.stderr,
            )
            continue
        qualified.append(repo)
    if len(qualified) < len(picked):
        print(
            f"[warn] 简介闸门：{len(picked) - len(qualified)} 条被拦下，实际发 {len(qualified)} 条",
            file=sys.stderr,
        )
    picked = qualified
    if not picked:
        print("全部候选都因简介不合格被拦下，本次不发", file=sys.stderr)
        return 0

    sent = 0
    failed = 0
    sent_ids: list[int] = []
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    date_label = datetime.now().strftime("%Y-%m-%d")
    total = len(picked)
    history, pins = load_state_extra()

    # 第一轮：抓 topics（顺带拿到页面），拼卡片数据
    metas: list[list[str]] = []
    for repo in picked:
        _, _, topics = fetch_repo_meta(repo, with_image=False)
        metas.append(topics)

    # 卡片数据（出图和网页版都要用），带排名让每张图彼此可辨
    cards = [
        build_card(repo, topics, cfg, index=i, total=total)
        for i, (repo, topics) in enumerate(zip(picked, metas), 1)
    ]

    # 本地渲染卡片（排名 + 语言主色）；失败则退回仓库 og:image，不阻断发布
    rendered: dict[str, Path] = {}
    if cfg.with_image:
        try:
            rendered = render_cards(cards)
            print(f"✅ 卡片渲染：{len(rendered)} 张", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - 出图失败不该挡住发布
            print(f"[warn] 本地渲染失败，退回仓库预览图：{exc}", file=sys.stderr)
            rendered = {}

    # 网页版（可交互），一条卡片一个页面
    page_urls: dict[str, str] = {}
    if cfg.site_base_url:
        items = [
            {
                **card,
                # 卡片按固定高度截断过简介，网页版要放全文
                "intro": intro_text(repo, cfg),
                "topics": topics,
                "channel": f"https://t.me/{cfg.handle.lstrip('@')}",
            }
            for repo, card, topics in zip(picked, cards, metas)
        ]
        try:
            page_urls = webpage.build_pages(items, date_label, cfg.site_base_url, ROOT.parent)
            webpage.build_index(items, page_urls, date_label, ROOT.parent)
            print(f"✅ 网页版生成：{len(page_urls)} 页", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] 网页版生成失败：{exc}", file=sys.stderr)

    # 开场条放在最后发，这样才能带上网页链接和最热项目
    if not cfg.dry_run and cfg.send_header:
        try:
            ai_count = sum(1 for r in picked if is_ai_project(r))
            top = sorted(picked, key=lambda r: (r.stars_gained, r.stars_total), reverse=True)[:5]
            index_url = ""
            if cfg.site_base_url:
                index_url = f"{cfg.site_base_url.rstrip('/')}/index.html"
            send_telegram(
                cfg,
                format_header(cfg, total, {repo.period for repo in picked}, ai_count, top),
                header_buttons(cfg, index_url),
            )
            time.sleep(1)
        except RuntimeError as exc:
            print(f"⚠️ 标题发送失败，继续发正文：{exc}", file=sys.stderr)


    for index, (repo, topics) in enumerate(zip(picked, metas), 1):
        text = format_post(repo, index, total, topics, cfg)
        content_type = "image/png"
        caption = ""
        image = None
        page_url = page_urls.get(repo.full_name, "")

        if cfg.with_image:
            card_path = rendered.get(repo.full_name)
            if card_path:
                try:
                    image = card_path.read_bytes()
                    content_type = "image/png"
                    caption = format_card_caption(repo, topics, index, total, page_url, cfg)
                except OSError as exc:  # noqa: BLE001 - 读图失败退回远程预览图
                    print(f"[warn] {repo.full_name} 读渲染图失败：{exc}", file=sys.stderr)
                    image = None
            if image is None:
                try:
                    image, content_type, _ = fetch_repo_meta(repo, with_image=True)
                    caption = format_caption(repo, topics, cfg)
                except Exception as exc:  # noqa: BLE001 - 取图失败就退回纯文字
                    print(f"[warn] {repo.full_name} 预览图失败，改发纯文字：{exc}", file=sys.stderr)
                    image = None

        if cfg.dry_run:
            print("\n" + "─" * 50)
            print(caption or text)
            if image:
                print(f"[图] 有 {len(image) // 1024} KB", file=sys.stderr)
            posted[repo.full_name] = now
            history[repo.full_name] = history_entry(repo, topics, cfg, now)
            sent += 1
            continue

        try:
            buttons = post_buttons(repo, topics, cfg)

            if image:
                result = tg_send_photo(cfg, image, caption, buttons, content_type)
            else:
                result = send_telegram(cfg, text, buttons)
            posted[repo.full_name] = now
            history[repo.full_name] = history_entry(repo, topics, cfg, now)
            sent += 1
            # 逐条落盘：中途崩了也不会把已发出的记成没发，回头重复推
            save_state(posted, history, pins)
            if message_id := result.get("message_id"):
                tg_react(cfg, message_id)
                sent_ids.append(message_id)
            print(f"✅ {repo.full_name}", file=sys.stderr)
        except RuntimeError as exc:
            failed += 1
            print(f"❌ {repo.full_name}：{exc}", file=sys.stderr)
        time.sleep(3)  # 频道约 20 条/分钟，3 秒一条安全

    # ---- 运营增强：置顶「今日最值得看的 1 个」+ 投票 ----
    if not cfg.dry_run:
        # 正文已经发完，先落盘再折腾置顶/投票；这俩是锦上添花，失败不该拖垮整批
        save_state(posted, history, pins)
    if not cfg.dry_run and picked:
        peak = max((r.stars_gained for r in picked), default=0)
        if cfg.pin_pick:
            try:
                pick = pick_best(picked)
                pick_text = format_daily_pick(pick, metas[picked.index(pick)], cfg, peak)
                pick_btns = pick_buttons(pick, cfg)
                if pin_id := pins.get("daily_pick"):
                    try:
                        tg_edit_text(cfg, pin_id, pick_text, pick_btns)
                        print("✅ 已更新置顶精选", file=sys.stderr)
                    except RuntimeError:
                        # 置顶消息太旧或已被删，重新发一条并置顶
                        res = send_telegram(cfg, pick_text, pick_btns)
                        new_id = res.get("message_id")
                        if new_id:
                            tg_pin(cfg, new_id)
                            pins["daily_pick"] = new_id
                        print("♻️ 置顶重建", file=sys.stderr)
                else:
                    res = send_telegram(cfg, pick_text, pick_btns)
                    new_id = res.get("message_id")
                    if new_id:
                        tg_pin(cfg, new_id)
                        pins["daily_pick"] = new_id
                    print("📌 已置顶今日精选", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 - 置顶失败不影响已发出的正文
                print(f"[warn] 置顶精选失败：{exc}", file=sys.stderr)

        if cfg.send_poll and len(picked) >= 2:
            try:
                # Telegram 投票选项超过 5 个就会撑得很高，默认只给前几个
                options = [poll_label(r, i) for i, r in enumerate(picked[: max(2, cfg.poll_options)])]
                tg_send_poll(cfg, "今天哪个最香？", options)
                print("🗳 投票已发出", file=sys.stderr)
            except Exception as exc:  # noqa: BLE001 - 投票失败同样不该中断
                print(f"[warn] 投票失败：{exc}", file=sys.stderr)

    if not cfg.dry_run:
        save_state(posted, history, pins)

    print(f"\n完成：成功 {sent} 条，失败 {failed} 条", file=sys.stderr)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
