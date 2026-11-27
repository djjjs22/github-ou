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
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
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

# 已发过的项目保留多久（天）。超过就从 state 里清掉，避免文件无限增长。
STATE_TTL_DAYS = 90


# --------------------------------------------------------------------------
# 配置
# --------------------------------------------------------------------------


@dataclass
class Config:
    bot_token: str = ""
    chat_id: str = ""
    api_base: str = "https://api.telegram.org"
    since: str = "daily"  # daily | weekly | monthly
    limit: int = 5
    min_stars_today: int = 0
    dedup_days: int = 3
    send_header: bool = False
    dry_run: bool = False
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
            return env(name).lower() in ("1", "true", "yes", "on")

        return cls(
            bot_token=env("TELEGRAM_BOT_TOKEN"),
            chat_id=env("TELEGRAM_CHAT_ID"),
            api_base=env("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/"),
            since=env("TRENDING_SINCE", "daily") or "daily",
            limit=env_int("LIMIT", 5),
            # 保留旧名 MIN_STARS_TODAY 作为别名，避免已部署的人升级后悄悄失效
            min_stars_today=env_int("MIN_STARS_GAINED", env_int("MIN_STARS_TODAY", 0)),
            dedup_days=env_int("DEDUP_DAYS", 3),
            send_header=env_bool("SEND_HEADER", False),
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


def fetch_trending(since: str) -> list[Repo]:
    page = http_get(TRENDING_URL.format(since=urllib.parse.quote(since)))
    repos = parse_trending(page)
    if not repos:
        # 解析到 0 条，几乎一定是 GitHub 改了页面结构
        raise RuntimeError(
            "没有从 https://github.com/trending 解析到任何项目。"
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


def save_state(posted: dict[str, str]) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(days=STATE_TTL_DAYS)
    kept: dict[str, str] = {}
    for key, stamp in posted.items():
        try:
            if datetime.fromisoformat(stamp) >= cutoff:
                kept[key] = stamp
        except ValueError:
            continue
    STATE_FILE.write_text(
        json.dumps({"posted": kept}, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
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


def ai_summary(repo: Repo, cfg: Config) -> str | None:
    """生成一句话中文简介。任何失败都返回 None，由调用方回退到原描述。"""
    if not cfg.ai_api_key:
        return None
    prompt = (
        "下面是一个 GitHub 项目。用一句中文说明它是做什么的，不超过 40 个字。\n"
        "要求：不要营销词，不要「这是一个」，不要加书名号，直接给内容。\n"
        "如果信息不足以下判断，只输出：信息不足\n"
        f"<repo>{repo.full_name}</repo>\n"
        f"<description>{repo.description}</description>\n"
        f"<language>{repo.language}</language>"
    )
    payload = json.dumps(
        {
            "model": cfg.ai_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 120,
            "temperature": 0.3,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{cfg.ai_base_url}/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {cfg.ai_api_key}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data["choices"][0]["message"]["content"] or "").strip()
    except Exception as exc:
        print(f"[warn] AI 简介生成失败，回退原文：{exc}", file=sys.stderr)
        return None
    if not text or text == "信息不足" or len(text) > 80:
        return None
    return text


# --------------------------------------------------------------------------
# 消息组装
# --------------------------------------------------------------------------


def esc(text: str) -> str:
    """Telegram HTML parse_mode 要求转义这三个字符。"""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def summarize(repo: Repo, cfg: Config) -> str:
    text = ai_summary(repo, cfg)
    if text:
        return text
    desc = repo.description or "作者没有写描述。"
    return desc if len(desc) <= 120 else desc[:117] + "…"


def format_message(repo: Repo, cfg: Config) -> str:
    parts = [f'<b><a href="{repo.url}">{esc(repo.full_name)}</a></b>']

    meta = []
    if repo.language:
        meta.append(esc(repo.language))
    meta.append(f"⭐ {repo.stars_total:,}")
    if repo.stars_gained:
        label = {"daily": "今日", "weekly": "本周", "monthly": "本月"}.get(cfg.since, "新增")
        meta.append(f"{label} +{repo.stars_gained:,}")
    parts.append("<i>" + " · ".join(meta) + "</i>")

    parts.append(esc(summarize(repo, cfg)))

    # Telegram 单条上限 4096，留足余量
    msg = "\n".join(parts)
    return msg if len(msg) <= 3800 else msg[:3797] + "…"


def format_header(cfg: Config, count: int) -> str:
    label = {"daily": "今日", "weekly": "本周", "monthly": "本月"}.get(cfg.since, "")
    today = datetime.now().strftime("%m/%d")
    return f"<b>GitHub {label}热门 · {today}</b>\n共 {count} 个项目"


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
    """调用 Telegram Bot API，返回 result 字段。失败抛出带中文提示的 RuntimeError。"""
    url = f"{cfg.api_base}/bot{cfg.bot_token}/{method}"
    data = urllib.parse.urlencode(params or {}).encode("utf-8")

    for attempt in range(3):
        req = urllib.request.Request(url, data=data)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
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


def send_telegram(cfg: Config, text: str) -> None:
    tg_api(
        cfg,
        "sendMessage",
        {
            "chat_id": cfg.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        },
    )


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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GitHub Trending → Telegram")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不发送，也不写 state")
    parser.add_argument("--check", action="store_true", help="自检 token 与频道权限，并发一条测试消息")
    parser.add_argument("--limit", type=int, default=None, help="本次最多发几条")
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

    print(f"抓取 https://github.com/trending?since={cfg.since} ...", file=sys.stderr)
    try:
        repos = fetch_trending(cfg.since)
    except RuntimeError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    print(f"共解析到 {len(repos)} 个项目", file=sys.stderr)

    posted = load_state()
    picked: list[Repo] = []
    skipped_dup = 0
    skipped_filter = 0
    for repo in repos:
        if len(picked) >= cfg.limit:
            break
        if repo.stars_gained < cfg.min_stars_today:
            skipped_filter += 1
            continue
        if cfg.dedup_days > 0 and recently_posted(posted, repo.full_name, cfg.dedup_days):
            skipped_dup += 1
            continue
        picked.append(repo)

    if skipped_dup or skipped_filter:
        print(
            f"跳过：{skipped_dup} 条近期已发过，{skipped_filter} 条今日 star 不足 {cfg.min_stars_today}",
            file=sys.stderr,
        )

    if not picked:
        print("本次没有新项目可发（都被去重或过滤掉了）", file=sys.stderr)
        return 0

    sent = 0
    failed = 0
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    if not cfg.dry_run and cfg.send_header:
        try:
            send_telegram(cfg, format_header(cfg, len(picked)))
            time.sleep(1)
        except RuntimeError as exc:
            print(f"⚠️ 标题发送失败，继续发正文：{exc}", file=sys.stderr)

    for repo in picked:
        message = format_message(repo, cfg)
        if cfg.dry_run:
            print("\n" + "─" * 50)
            print(message)
            posted[repo.full_name] = now
            sent += 1
            continue
        try:
            send_telegram(cfg, message)
            posted[repo.full_name] = now
            sent += 1
            print(f"✅ {repo.full_name}", file=sys.stderr)
        except RuntimeError as exc:
            failed += 1
            print(f"❌ {repo.full_name}：{exc}", file=sys.stderr)
        time.sleep(3)  # 频道约 20 条/分钟，3 秒一条安全

    if not cfg.dry_run:
        save_state(posted)

    print(f"\n完成：成功 {sent} 条，失败 {failed} 条", file=sys.stderr)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
