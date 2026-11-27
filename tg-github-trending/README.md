# GitHub Trending → Telegram 频道机器人

每天定时抓 GitHub 热门项目，**一个项目一条图文卡**，推送到你的 Telegram 频道。
零 Python 依赖（只用标准库），跑在 GitHub Actions 上，不需要服务器。

卡片由 `templates/` 里的 HTML 模板 + 系统 Chrome 无头模式渲染，1080×1400。

---

## 推出来长这样

```
01 / 10　elementalsouls/Claude-BugHunter      ← 点名字进仓库

Python · ★ 25,722 · 今日 +1,615                ← ★ 点进 stargazers

┃ 面向 Claude Code 的漏洞挖掘技能包，内置 85 个技能……   ← 引用块，可整段选中

#ai-security  #anthropic  #application-security   ← 点标签看同类项目

┌──────────────┬────────────┐
│ 📦 打开仓库   │ ⭐ Star    │                    ← 真按钮
├──────────────┼────────────┤
│ 📊 今日榜单   │ 📖 频道手册 │
└──────────────┴────────────┘
👍 1                                            ← 预置表情，读者可接力
```

**每条消息本身就是可点的**：项目名、star 数、标签全是链接，底部两条按钮，再预置一个 `👍`。

设计上的取舍：

- **不用图片**。图片里的按钮点不动、链接点不了，再好看也只是张海报。富文本的每个元素都能点，还能被搜索、被转发时保留链接。
- **简介用引用块**。Telegram 的 `<blockquote>` 自带左侧竖线，等于一个免费的卡片容器，比纯段落更像「栏目」。
- **仍然保留卡片模式**。设 `WITH_IMAGE=true` 就切回 `templates/` 那套 1080×1400 出图，两套共用同一份数据和简介。

---

## 网页版（可交互）

每条卡片下面挂一个 `🌐 打开交互版` 按钮，点开是同一张卡的可交互网页：

| 卡片上的内容 | 在网页里的行为 |
|---|---|
| 标签 | 可点，直达 GitHub 该主题页 |
| 热度 | 打开页面时从 GitHub API 拉实时 star，右上角出现「· 实时」 |
| 简介 | 超过 4 行自动折叠，可展开/收起 |
| 项目链接 | 可点 |
| 底部 | 打开仓库 / 去频道点赞 / 复制链接 |

生成在仓库根目录 `docs/`，由 GitHub Pages 托管：

```
https://<用户名>.github.io/<仓库名>/<日期>/<仓库名>.html
```

配置项：`SITE_BASE_URL`（例如 `https://djjjs22.github.io/github-ou`）。不填就不生成网页，只发图。

> 这是普通链接页，点开在 Telegram 内置浏览器里打开。要做成原生 Mini App（底部弹出、和频道更一体），还需要在 @BotFather 里用 `/setdomain` 绑定域名，那一步只能账号本人操作。


## 5 步开通

### 1. 建机器人

Telegram 里找 **@BotFather** → `/newbot` → 拿到 token。

### 2. 建频道

公开频道（有 `@用户名`）或私有频道都行。

### 3. 把机器人设成管理员 ⚠️ 最容易漏

频道 → 管理员 → 添加 → 搜你的机器人 → 勾上**发送消息**。

### 4. 拿到 chat_id

- 公开频道：直接填 `@你的频道用户名`
- 私有频道：机器人进频道后发一条消息，打开
  `https://api.telegram.org/bot你的TOKEN/getUpdates`
  找 `"chat":{"id":-1001234567890}`

### 5. 本地跑通

```bash
cp .env.example .env      # 填 token 和 chat_id
python3 main.py --check   # 自检 token / 频道 / 权限
python3 main.py --dry-run # 只打印消息，不发送
python3 main.py           # 真发
python3 main.py --post-manual  # 发并置顶频道手册（只做一次）
```

> 渲染需要本机有 **Chrome / Edge / Chromium**。找不到就设 `CHROME_PATH` 指向它。
> **中国大陆**：本机直连会报「连不上 Telegram」，开代理或设 `TELEGRAM_API_BASE`。

---

## 放到 GitHub 自动跑

1. 推到 GitHub。workflow 在**仓库根目录** `.github/workflows/trending-telegram.yml`——GitHub 只认根目录
2. workflow 会自动装 Chrome 和 `fonts-noto-cjk`（没有中文字体，卡片全是方框）
3. Settings → Secrets，加 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`
4. Actions → Run workflow 手动跑一次验证
5. 之后每天自动跑（默认北京时间 09:00，`cron` 用的是 UTC）

去重靠仓库里的 `state.json`，每次发完自动提交回来。**别加进 `.gitignore`。**

---

## 简介：两种补法

优先级：`content/curated.json` > AI（`AI_API_KEY`）> README 原文兜底

**手工**（质量最稳）

```json
{
  "firecrawl/firecrawl": "把网页变成 Agent 能直接使用的结构化数据……（80–110 字）"
}
```

**自动**（无人值守推荐）

配 `AI_API_KEY` + `AI_BASE_URL` + `AI_MODEL`，任何 OpenAI 兼容接口都行（DeepSeek 也可以）。
提示词在 `main.py` 的 `ai_intro()`，与 `templates/PROMPTS.md` 一致。

---

## 可调参数

| 变量 | 默认 | 说明 |
|---|---|---|
| `LIMIT` | `10` | 每天最多发几条 |
| `MIN_STARS_GAINED` | `0` | 本周期新增 star 低于此值不发 |
| `DEDUP_DAYS` | `3` | 同一项目多少天内不重复。`0` 关闭 |
| `TRENDING_SINCE` | `daily` | `daily` / `weekly` / `monthly` |
| `WITH_IMAGE` | `false` | `true` 则改用 `templates/` 渲染 1080×1400 卡片 |
| `CHROME_PATH` | 自动探测 | 渲染卡片用的浏览器路径（仅 `WITH_IMAGE=true` 需要） |
| `MANUAL_LINK` | 空 | 「频道手册」按钮指向的消息链接 |
| `SITE_BASE_URL` | 空 | 网页版站点地址，空则不发网页链接 |
| `AI_API_KEY` | 空 | 填了才自动生成中文简介 |

---

## 目录

```
main.py                  抓取 / 去重 / 组装 / 发送
templates/card.template.html   卡片版式（改这里换皮肤）
templates/render.py            批量渲染，调 Chrome 无头模式
content/curated.json           手写中文简介
state.json                     已推送记录（要提交）
```

---

## 常见报错

| 报错 | 原因 | 怎么办 |
|---|---|---|
| `401 Unauthorized` | token 错 | 重新复制，注意别带空格 |
| `400 chat not found` | chat_id 错 / 机器人不在频道 | 私有频道要用 `-100...` |
| `403 not enough rights` | 机器人不是管理员 | 第 3 步没做 |
| `没有解析到任何项目` | GitHub 改版，HTML 变了 | 更新 `main.py` 里的正则 |
| `找不到 Edge / Chrome` | 没装浏览器 | 装一个，或设 `CHROME_PATH` |
| 卡片文字变方框 | 缺中文字体 | 装 `fonts-noto-cjk` |

---

## 已知限制

- **GitHub 没有 Trending API**，解析的是网页 HTML，改版会失效（解析到 0 条会直接报错而不是静默发空）。
- **Actions 定时不准**，高峰期可能延迟几十分钟。
- **频道限速**约 20 条/分钟，脚本按 3 秒一条发，10 条约 30 秒。
- 公共仓库的 Actions 免费；私有仓库会消耗额度。
