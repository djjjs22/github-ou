#!/usr/bin/env python3
"""GitHub 每日热门卡片 · 批量出图（零依赖，用系统 Edge/Chrome 无头模式）

用法：
    python3 render.py                    # 用 cards.json 里的数据出图
    python3 render.py mydata.json        # 指定数据文件
    python3 render.py --single           # 只渲染 card.sample.json 一张

数据格式见 card.sample.json；cards.json 是数组，每个元素一张卡。
输出：./out/01-仓库名.png ...
"""
import json, os, re, subprocess, sys, tempfile, html

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "card.template.html")
OUT = os.path.join(HERE, "out")

BROWSERS = [
    os.environ.get("CHROME_PATH", ""),
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    # Linux（GitHub Actions）
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]


def find_browser():
    for p in BROWSERS:
        if p and os.path.exists(p):
            return p
    raise SystemExit("找不到 Edge / Chrome / Chromium，请先安装其中之一，或设置 CHROME_PATH")


def render_one(browser, tpl, data, index, total):
    # 逐字段替换；tags 和 logo 是 HTML 片段（logo 需要 <br> 换行），其余走转义
    out = tpl
    html_fields = {"tags", "logo"}
    for k, v in data.items():
        val = str(v)
        if k not in html_fields:
            val = html.escape(val).replace("\n", "<br>")
        out = out.replace("{{%s}}" % k, val)

    # 未替换的占位符兜底清掉
    out = re.sub(r"\{\{\w+\}\}", "", out)

    tmp = tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8")
    tmp.write(out)
    tmp.close()

    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", str(data.get("repo", "card")).replace("/", "-"))[:40]
    name = f"{index:02d}-{safe}.png"
    dest = os.path.join(OUT, name)

    # 新版 Chrome 的 --headless 未必支持 --screenshot，失败就换 --headless=new 再试一次；
    # 两次都不出图就报错，由调用方回退到仓库预览图。
    base = [browser, "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
            "--force-device-scale-factor=1",
            f"--screenshot={dest}", "--window-size=1080,1400"]
    last_error = ""
    for mode in ("--headless", "--headless=new"):
        if os.path.exists(dest):
            os.unlink(dest)
        try:
            proc = subprocess.run(
                base[:1] + [mode] + base[1:] + ["file://" + tmp.name],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90,
            )
            last_error = (proc.stderr or b"").decode("utf-8", "ignore").strip()[-200:]
        except subprocess.TimeoutExpired:
            last_error = "渲染超时 90s"
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            os.unlink(tmp.name)
            return dest

    os.unlink(tmp.name)
    raise RuntimeError(f"出图失败：{name}（{last_error or '浏览器没有产出文件'}）")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    single = "--single" in sys.argv

    if single:
        path = os.path.join(HERE, "card.sample.json")
        cards = [json.load(open(path, encoding="utf-8"))]
    else:
        path = args[0] if args else os.path.join(HERE, "cards.json")
        if not os.path.exists(path):
            raise SystemExit(f"数据文件不存在: {path}")
        cards = json.load(open(path, encoding="utf-8"))
        if isinstance(cards, dict):
            cards = [cards]

    os.makedirs(OUT, exist_ok=True)
    browser = find_browser()
    tpl = open(TEMPLATE, encoding="utf-8").read()

    for i, c in enumerate(cards, 1):
        dest = render_one(browser, tpl, c, i, len(cards))
        print(f"[{i}/{len(cards)}] {dest}")

    print(f"\n完成，共 {len(cards)} 张，输出目录: {OUT}")


if __name__ == "__main__":
    main()
