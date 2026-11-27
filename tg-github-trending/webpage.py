#!/usr/bin/env python3
"""把卡片生成为可交互的网页版：标签可点、star 实时、简介可展开、按钮可用。

输出到仓库根目录的 docs/ 下，由 GitHub Pages 托管。
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from pathlib import Path

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#A8C99B">
<title>__REPO__</title>
<style>
  :root{
    --wall:#A8C99B; --card:#FFFFFF; --ink:#1A1A1A; --sub:#3D3D3D;
    --link:#3B82F6; --up:#1FA85C; --chip-bg:#E8F2FE; --chip-fg:#1D5FBF;
    --pad:clamp(20px, 8vw, 96px);
  }
  *{box-sizing:border-box;margin:0;padding:0}
  html{-webkit-text-size-adjust:100%}
  body{
    background:var(--wall); min-height:100vh; padding:clamp(10px,3vw,40px);
    font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",Arial,sans-serif;
    -webkit-font-smoothing:antialiased; display:flex; justify-content:center; align-items:flex-start;
  }
  .card{
    width:min(1000px,100%); background:var(--card); border-radius:clamp(20px,3vw,36px);
    padding:clamp(22px,5vw,56px) var(--pad) 0; display:flex; flex-direction:column;
    min-height:auto;
  }
  .head{display:flex; align-items:flex-start; justify-content:space-between; gap:clamp(12px,3vw,28px)}
  .title{
    font-size:clamp(26px,6.2vw,70px); font-weight:800; line-height:1.18;
    letter-spacing:-.015em; color:var(--ink); overflow-wrap:anywhere; word-break:keep-all;
  }
  .logo{
    flex:none; width:clamp(62px,11vw,128px); aspect-ratio:1; border-radius:clamp(14px,2.4vw,26px);
    background:#1B2838; color:#fff; display:flex; align-items:center; justify-content:center;
    text-align:center; font-size:clamp(11px,1.9vw,21px); font-weight:700; line-height:1.32; padding:8px;
  }
  .fields{margin-top:clamp(20px,4vw,44px)}
  .row{display:flex; align-items:center; gap:clamp(10px,2vw,22px); margin-bottom:clamp(10px,1.8vw,20px)}
  .em{
    flex:none; width:clamp(34px,5.2vw,56px); aspect-ratio:1; border-radius:clamp(10px,1.6vw,16px);
    display:flex; align-items:center; justify-content:center; font-size:clamp(16px,2.8vw,30px);
  }
  .row:nth-child(5n+1) .em{background:#F1E3D9}
  .row:nth-child(5n+2) .em{background:#F6E7DB}
  .row:nth-child(5n+3) .em{background:#FFF4D4}
  .row:nth-child(5n+4) .em{background:#DFF2E5}
  .row:nth-child(5n+5) .em{background:#F0E5FA}
  .txt{font-size:clamp(15px,3.4vw,38px); line-height:1.45; color:var(--ink)}
  .k{font-weight:700}
  .v{color:var(--sub)}
  a{color:var(--link); text-decoration:none}
  a:hover{text-decoration:underline; text-underline-offset:3px}
  .up{color:var(--up); font-weight:800}
  .live{display:none; font-size:.62em; color:#9AA0A6; margin-left:.4em}
  .live.on{display:inline}
  .chip{
    display:inline-block; background:var(--chip-bg); color:var(--chip-fg);
    font-size:clamp(13px,2.6vw,30px); font-weight:700; padding:.18em .6em;
    border-radius:.33em; margin:0 .32em .4em 0;
    transition:transform .12s ease, background .12s ease;
  }
  .chip:hover{background:#D8E9FD; transform:translateY(-1px); text-decoration:none}
  .intro{margin-top:clamp(8px,1.4vw,14px); background:#F1F5F1; border-radius:clamp(14px,2.2vw,24px); padding:clamp(14px,2.6vw,28px) clamp(16px,3vw,32px)}
  .intro h3{font-size:clamp(15px,3.4vw,38px); font-weight:800; color:var(--ink); display:flex; align-items:center; gap:.36em; margin-bottom:.36em}
  .intro h3 .em{width:clamp(26px,4.4vw,48px); border-radius:clamp(8px,1.4vw,14px); background:#DFF2E5; display:inline-flex; align-items:center; justify-content:center; font-size:clamp(14px,2.4vw,26px)}
  .intro p{font-size:clamp(14px,3.2vw,36px); line-height:1.62; color:var(--sub)}
  .more{margin-top:.4em; font-size:clamp(12px,2.4vw,26px); color:var(--chip-fg); font-weight:700; background:none; border:0; cursor:pointer; padding:0}
  .foot{margin-top:clamp(28px,5vw,64px); border-top:clamp(1px,0.2vw,2px) solid #EEE; padding:clamp(14px,2.4vw,28px) 0 clamp(18px,3vw,40px); display:flex; gap:clamp(8px,1.4vw,16px); flex-wrap:wrap; align-items:center}
  .pill{
    display:inline-flex; align-items:center; gap:.4em; background:var(--chip-bg); color:#2E6FC4;
    border-radius:999px; padding:.42em 1em; font-size:clamp(13px,2.6vw,30px); font-weight:700;
    transition:transform .12s ease, background .12s ease;
  }
  .pill:hover{background:#D8E9FD; transform:translateY(-1px); text-decoration:none}
  .pill.primary{background:#2E6FC4; color:#fff}
  .pill.primary:hover{background:#2560AD}
  .toast{
    position:fixed; left:50%; bottom:24px; transform:translate(-50%,20px);
    background:#1A1A1A; color:#fff; padding:10px 18px; border-radius:999px;
    font-size:14px; opacity:0; pointer-events:none; transition:all .22s ease;
  }
  .toast.on{opacity:1; transform:translate(-50%,0)}
  @media (prefers-reduced-motion: reduce){ *{transition:none !important} }
  @media (max-width:520px){
    .card{min-height:auto; padding-bottom:0}
    .foot{position:sticky; bottom:0; background:#fff; border-radius:0 0 20px 20px}
  }
</style>
</head>
<body>
<article class="card">
  <header class="head">
    <h1 class="title">__TITLE__</h1>
    <div class="logo">__LOGO__</div>
  </header>

  <section class="fields">
    <div class="row"><span class="em">📦</span>
      <span class="txt"><span class="k">项目名称：</span><span class="v">__REPO__</span></span></div>
    <div class="row"><span class="em">💻</span>
      <span class="txt"><span class="k">开发语言：</span><span class="v">__LANGUAGE__</span></span></div>
    <div class="row"><span class="em">⭐</span>
      <span class="txt"><span class="k">热度：</span><span class="v"><span id="stars">__STARS__</span> Stars<span class="live" id="live">· 实时</span> · </span><span class="up">今日 __DELTA__</span></span></div>
    <div class="row"><span class="em">🔗</span>
      <span class="txt"><span class="k">项目链接：</span><a href="__URL__" target="_blank" rel="noopener">点击访问 GitHub</a></span></div>
    <div class="row"><span class="em">🏷️</span>
      <span class="txt">__TAGS__</span></div>
  </section>

  <section class="intro">
    <h3><span class="em">📖</span>项目简介</h3>
    <p id="intro">__INTRO__</p>
    <button class="more" id="more" hidden>展开全文 ↓</button>
  </section>

  <footer class="foot">
    <a class="pill primary" href="__URL__" target="_blank" rel="noopener">📦 打开仓库</a>
    <a class="pill" href="__CHANNEL__" target="_blank" rel="noopener">👍 去频道点赞</a>
    <button class="pill" id="copy">🔗 复制链接</button>
  </footer>
</article>

<div class="toast" id="toast">已复制</div>

<script>
(() => {
  const OWNER_REPO = "__OWNER_REPO__";

  fetch("https://api.github.com/repos/" + OWNER_REPO)
    .then(r => r.ok ? r.json() : null)
    .then(d => {
      if (!d || typeof d.stargazers_count !== "number") return;
      document.getElementById("stars").textContent = d.stargazers_count.toLocaleString();
      document.getElementById("live").classList.add("on");
    })
    .catch(() => {});

  const intro = document.getElementById("intro");
  const more = document.getElementById("more");
  if (intro.scrollHeight > intro.clientHeight + 4) {
    intro.style.maxHeight = "6.6em";
    intro.style.overflow = "hidden";
    more.hidden = false;
    more.onclick = () => {
      const open = intro.style.maxHeight === "none";
      intro.style.maxHeight = open ? "6.6em" : "none";
      more.textContent = open ? "展开全文 ↓" : "收起 ↑";
    };
  }

  const copy = document.getElementById("copy");
  const toast = document.getElementById("toast");
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      toast.classList.add("on");
      setTimeout(() => toast.classList.remove("on"), 1400);
    } catch (e) {
      location.href = location.href;
    }
  };
})();
</script>
</body>
</html>
"""


def _slug(full_name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", full_name.lower()).strip("-")


def build_pages(items: list[dict], date_label: str, base_url: str, out_root: Path) -> dict[str, str]:
    """items 每项：repo/logo/language/stars/delta/url/tags(html)/intro/topics"""
    day = datetime.now().strftime("%Y-%m-%d")
    out_dir = out_root / "docs" / day
    out_dir.mkdir(parents=True, exist_ok=True)

    urls: dict[str, str] = {}
    for item in items:
        tags_html = "".join(
            f'<a class="chip" href="https://github.com/topics/{html.escape(t)}" '
            f'target="_blank" rel="noopener">#{html.escape(t)}</a>'
            for t in item.get("topics") or []
        ) or '<span class="chip">#开源</span>'

        page = (
            PAGE.replace("__TITLE__", html.escape(item["repo"]).replace("/", "/<wbr>"))
            .replace("__REPO__", html.escape(item["repo"]))
            .replace("__LOGO__", item["logo"])
            .replace("__LANGUAGE__", html.escape(item["language"]))
            .replace("__STARS__", html.escape(item["stars"]))
            .replace("__DELTA__", html.escape(item["delta"]))
            .replace("__URL__", html.escape(item["url"]))
            .replace("__TAGS__", tags_html)
            .replace("__INTRO__", html.escape(item["intro"]))
            .replace("__CHANNEL__", html.escape(item.get("channel", "https://t.me/github_ou")))
            .replace("__OWNER_REPO__", html.escape(item["repo"]))
        )
        path = out_dir / f"{_slug(item['repo'])}.html"
        path.write_text(page, encoding="utf-8")
        urls[item["repo"]] = f"{base_url.rstrip('/')}/{day}/{path.name}"

    return urls


def build_index(items: list[dict], urls: dict[str, str], date_label: str, out_root: Path) -> None:
    rows = "\n".join(
        f'<li><a href="{urls[i["repo"]]}">{html.escape(i["repo"])}</a>'
        f'<span>{html.escape(i["language"])} · ★{html.escape(i["stars"])}</span></li>'
        for i in items
    )
    page = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>GitHub 每日热门 · {date_label}</title>
<style>
body{{margin:0;background:#A8C99B;font-family:-apple-system,"PingFang SC",Arial,sans-serif;
padding:clamp(12px,3vw,40px);display:flex;justify-content:center}}
.wrap{{width:min(1000px,100%);background:#fff;border-radius:36px;padding:clamp(24px,5vw,56px)}}
h1{{font-size:clamp(26px,5vw,56px);margin:0 0 .2em;color:#1A1A1A}}
p.sub{{color:#6B6B6B;margin:0 0 1.4em;font-size:clamp(13px,2vw,20px)}}
ul{{list-style:none;padding:0;margin:0}}
li{{display:flex;justify-content:space-between;gap:1em;padding:.7em 0;border-bottom:1px solid #EEE;
font-size:clamp(15px,2.4vw,26px)}}
li span{{color:#8A8A8A;font-size:.75em;flex:none}}
a{{color:#1D5FBF;text-decoration:none;font-weight:700}}
a:hover{{text-decoration:underline}}
</style></head>
<body><div class="wrap">
<h1>GitHub 每日热门</h1>
<p class="sub">{date_label} · 共 {len(items)} 个项目 · <a href="https://t.me/github_ou">@github_ou</a></p>
<ul>{rows}</ul>
</div></body></html>"""
    (out_root / "docs" / "index.html").write_text(page, encoding="utf-8")
