# GitHub Trending → Telegram 频道机器人

每天定时抓 GitHub 热门项目，**一个项目一条**，图用仓库自己的社交预览图。
去重后推送到你的 Telegram 频道。零依赖（只用 Python 标准库），跑在 GitHub Actions 上，不需要服务器。

---

## 推出来长这样

> 🖼（仓库页面 `og:image` 里那张 1200×600 预览图，有自定义图的仓库会直接用作者自己做的）
>
> **01 / 05 ｜ elementalsouls/Claude-BugHunter**
>
> 85 个漏洞挖掘技能，红队可以直接抄作业
>
> `Python` · ★ 25,624 · 今日 **+1,615**
> 🏷 #security #redteam
>
> 每天 09:00 · @github_ou
>
> `[ 📦 打开仓库 ]  [ 📊 今日榜单 ]`

几条设计上的取舍：

- **图从仓库页面取，不自己画**。作者做的社交预览比通用模板强得多；没设预览的仓库，自动兜底成 GitHub 生成的标准卡片。
- **没有中文简介时不显示英文**。README 原文截断读起来像机器翻译，宁可不写。想补中文就填 `content/curated.json`，或配 `AI_API_KEY` 自动生成。
- **一条一个项目**。刷屏是缺点，但每个项目都有自己的图和位置，读者可以只看感兴趣的。

---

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
cp .env.example .env      # 填两个值
python3 main.py --check   # 自检 token / 频道 / 权限
python3 main.py --dry-run # 只打印，图存到 preview/，不发送
python3 main.py           # 真发
python3 main.py --post-manual  # 发并置顶频道手册（只需要做一次）
```

> **中国大陆**：本机直连会报「连不上 Telegram」，开代理或设 `TELEGRAM_API_BASE`。Actions 在海外，不受影响。

---

## 放到 GitHub 自动跑

1. 推到 GitHub。workflow 在**仓库根目录** `.github/workflows/trending-telegram.yml`——GitHub 只认根目录，别挪进子文件夹
2. Settings → Secrets and variables → Actions，加 `TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`
3. Actions → Run workflow 手动跑一次验证
4. 之后每天自动跑（默认北京时间 09:00，改 `cron`，它用的是 UTC）

去重靠仓库里的 `state.json`，每次发完自动提交回来。**别加进 `.gitignore`。**

---

## 中文简介：两种补法

优先级：`content/curated.json` > `AI_API_KEY` > 留空

**手工**（适合少而精）

```json
{
  "jingyaogong/minimind": "两小时从零训出 64M 小模型"
}
```

**自动**（适合每天无人值守）

配 `AI_API_KEY` + `AI_BASE_URL` + `AI_MODEL`，任何 OpenAI 兼容接口都行（DeepSeek 也可以）。生成失败会自动退回留空，不会让整条推送挂掉。

---

## 可调参数

| 变量 | 默认 | 说明 |
|---|---|---|
| `LIMIT` | `5` | 每天最多发几条 |
| `MIN_STARS_GAINED` | `0` | 本周期新增 star 低于此值不发 |
| `DEDUP_DAYS` | `3` | 同一项目多少天内不重复。`0` 关闭 |
| `TRENDING_SINCE` | `daily` | `daily` / `weekly` / `monthly` |
| `WITH_IMAGE` | `true` | 关掉则只发文字 |
| `CHANNEL_HANDLE` | `@github_ou` | 图说末尾的频道名 |
| `AI_API_KEY` | 空 | 填了才生成中文简介 |

---

## 常见报错

| 报错 | 原因 | 怎么办 |
|---|---|---|
| `401 Unauthorized` | token 错 | 重新复制，注意别带空格 |
| `400 chat not found` | chat_id 错 / 机器人不在频道 | 私有频道要用 `-100...` |
| `403 not enough rights` | 机器人不是管理员 | 第 3 步没做 |
| `没有解析到任何项目` | GitHub 改版，HTML 变了 | 更新 `main.py` 里的正则 |
| 图片没发出来 | 预览图下载失败 | 会自动退回纯文字，不影响推送 |

---

## 已知限制

- **GitHub 没有 Trending API**，这里解析的是网页 HTML。改版会失效，所以解析到 0 条会直接报错而不是静默发空。
- **Actions 定时不准**，高峰期可能延迟几十分钟。
- **频道限速**约 20 条/分钟，脚本按 3 秒一条发。
- 公共仓库的 Actions 免费；私有仓库会消耗额度。
