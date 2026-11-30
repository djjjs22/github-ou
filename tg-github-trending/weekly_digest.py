#!/usr/bin/env python3
"""
每周可收藏资产：Top 10 清单 + AI 工具专题 + 开源项目资源包。

数据来自 state.json 里的发送明细（最近 7 天），所以第一次跑之前
需要先有几天正常推送积累。

用法：
    python3 weekly_digest.py --dry-run    # 只打印不发送
    python3 weekly_digest.py              # 真正发到频道
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import main as bot

ROOT = Path(__file__).resolve().parent

AI_KEYWORDS = (
    "ai", "llm", "gpt", "agent", "rag", "mcp", "diffusion", "transformer",
    "machine-learning", "deep-learning", "neural", "prompt", "chatbot",
    "openai", "claude", "gemini", "llama", "embedding", "vision",
)

WEEKLY_WINDOW_DAYS = 7


def load_recent_history(days: int = WEEKLY_WINDOW_DAYS) -> list[tuple[str, dict]]:
    """取最近 N 天发过的项目，按 star 增量倒序。"""
    history, _ = bot.load_state_extra()
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    rows: list[tuple[str, dict]] = []
    for name, item in history.items():
        try:
            at = datetime.fromisoformat(str(item.get("at", "")))
        except ValueError:
            continue
        if at >= cutoff:
            rows.append((name, item))
    rows.sort(key=lambda kv: (int(kv[1].get("gained") or 0), int(kv[1].get("total") or 0)), reverse=True)
    return rows


def looks_like_ai(name: str, item: dict) -> bool:
    blob = " ".join(
        [name, str(item.get("language") or "")]
        + list(item.get("topics") or [])
        + [str(item.get("intro") or "")]
    ).lower()
    return any(k in blob for k in AI_KEYWORDS)


def format_top_list(rows: list[tuple[str, dict]], limit: int, label: str) -> str:
    """带 emoji 徽章和热度条的清单，一屏能扫完。"""
    peak = max((int(i.get("gained") or 0) for _, i in rows), default=0)
    lines = [f"<b>{label}</b>", ""]
    for i, (name, item) in enumerate(rows[:limit], 1):
        gained = int(item.get("gained") or 0)
        total = int(item.get("total") or 0)
        lang = item.get("language") or "未知"
        topics = item.get("topics") or []
        badge = bot.lang_badge(lang)
        bar = bot.heat_bar(gained, peak)
        head = f"{i}. <a href=\"{item.get('url', '')}\"><b>{bot.esc(name)}</b></a>"
        if bar:
            head += f"　{bar}"
        lines.append(head)
        meta = f"　　{badge} {bot.esc(lang)} · ⭐ {total:,}"
        if gained:
            meta += f" · <b>+{gained:,}</b>"
        lines.append(meta)
        if topics:
            chips = "　".join(
                f'<a href="https://github.com/topics/{bot.esc(t)}">#{bot.esc(t)}</a>'
                for t in topics[:3]
            )
            lines.append(f"　　🏷 {chips}")
        intro = str(item.get("intro") or "").strip()
        if intro:
            lines.append(f"　　📖 {bot.esc(bot.shorten_text(intro, 46))}")
        lines.append("")
    return "\n".join(lines).rstrip()


def build_resource_pack(rows: list[tuple[str, dict]]) -> str:
    """生成可下载的 Markdown 资源包。"""
    today = datetime.now().strftime("%Y-%m-%d")
    out = [
        f"# GitHub 每周精选 · {today}",
        "",
        f"> 本周共 {len(rows)} 个开源项目，按 star 增量排序。收藏这一份，够看一周。",
        "",
    ]
    by_lang: dict[str, list[tuple[str, dict]]] = {}
    for name, item in rows:
        by_lang.setdefault(item.get("language") or "其他", []).append((name, item))
    for lang in sorted(by_lang, key=lambda k: -len(by_lang[k])):
        out.append(f"## {lang}")
        out.append("")
        for name, item in by_lang[lang]:
            gained = int(item.get("gained") or 0)
            total = int(item.get("total") or 0)
            topics = item.get("topics") or []
            out.append(f"- **[{name}]({item.get('url', '')})** — ⭐ {total:,}" + (f"，近期 +{gained:,}" if gained else ""))
            if topics:
                out.append(f"  - 标签：{'、'.join('#' + t for t in topics)}")
            intro = str(item.get("intro") or "").strip()
            if intro:
                out.append(f"  - {intro}")
        out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GitHub 每周清单 / AI 专题 / 资源包")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不发送")
    parser.add_argument("--top", type=int, default=None, help="Top 清单条数")
    parser.add_argument("--ai-top", type=int, default=None, help="AI 专题条数")
    args = parser.parse_args(argv)

    bot.load_dotenv(ROOT / ".env")
    cfg = bot.Config.from_env()
    cfg.dry_run = args.dry_run or cfg.dry_run
    top_n = args.top if args.top is not None else cfg.weekly_top
    ai_n = args.ai_top if args.ai_top is not None else cfg.weekly_ai_top

    if not cfg.dry_run and not (cfg.bot_token and cfg.chat_id):
        print("缺少 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID", file=sys.stderr)
        return 2

    rows = load_recent_history()
    if not rows:
        print("最近 7 天没有可汇总的推送记录，跳过周报", file=sys.stderr)
        return 0

    ai_rows = [(n, i) for n, i in rows if looks_like_ai(n, i)]
    top_text = format_top_list(rows, top_n, f"本周 Top {min(top_n, len(rows))}")
    ai_text = (
        format_top_list(ai_rows, ai_n, f"🤖 AI 工具专题 · {min(ai_n, len(ai_rows))} 个")
        if ai_rows
        else "<b>🤖 AI 工具专题</b>\n\n本周推送里没有明显的 AI 项目，专题这周先空着。"
    )
    pack = build_resource_pack(rows)

    print(f"本周记录 {len(rows)} 条，AI 相关 {len(ai_rows)} 条", file=sys.stderr)

    if cfg.dry_run:
        print("\n" + "═" * 60)
        print(top_text)
        print("\n" + "═" * 60)
        print(ai_text)
        print("\n" + "═" * 60)
        print(pack[:2000], "……")
        return 0

    posted = bot.load_state()
    history, pins = bot.load_state_extra()

    weekly_buttons = [
        [
            {"text": "📊 GitHub 周榜", "url": "https://github.com/trending?since=weekly"},
            {"text": "📖 频道手册", "url": cfg.manual_link} if cfg.manual_link else {"text": "📊 GitHub 周榜", "url": "https://github.com/trending?since=weekly"},
        ],
        [{"text": "⭐ 订阅频道", "url": f"https://t.me/{cfg.handle.lstrip('@')}"}],
    ]

    try:
        res = bot.send_telegram(cfg, top_text, weekly_buttons)
        top_id = res.get("message_id")
        print("✅ Top 清单已发送", file=sys.stderr)
        time.sleep(2)
        bot.send_telegram(cfg, ai_text, weekly_buttons)
        print("✅ AI 专题已发送", file=sys.stderr)
        time.sleep(2)
        bot.tg_send_document(
            cfg,
            f"github-weekly-{datetime.now().strftime('%Y%m%d')}.md",
            pack.encode("utf-8"),
            caption="📦 <b>本周开源项目资源包</b>　收藏慢慢看",
        )
        print("✅ 资源包已发送", file=sys.stderr)
    except RuntimeError as exc:
        print(f"❌ 周报发送失败：{exc}", file=sys.stderr)
        return 1

    # 置顶本周清单，方便回看
    if top_id:
        try:
            bot.tg_pin(cfg, top_id)
            pins["weekly"] = top_id
            print("📌 本周清单已置顶", file=sys.stderr)
        except RuntimeError as exc:
            print(f"[warn] 置顶失败：{exc}", file=sys.stderr)

    bot.save_state(posted, history, pins)
    return 0


if __name__ == "__main__":
    sys.exit(main())
