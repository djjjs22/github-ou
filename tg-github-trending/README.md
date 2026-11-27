# GitHub Trending → Telegram 频道机器人

每天定时抓 GitHub 热门项目，去重后推送到你的 Telegram 频道。
**不需要服务器，不需要付费，跑在 GitHub Actions 上。**

零依赖：只有 Python 标准库，不用 `pip install`。

---

## 推出来长这样

> **elementalsouls/Claude-BugHunter**
> *Python · ⭐ 25,542 · 今日 +1,615*
>
> A Claude Code skill bundle for bug hunting and external red-team work…

一条一个项目，标题可点，简介会自动截断到合适长度。

---

## 5 步开通

### 1. 建机器人

在 Telegram 里找 **@BotFather** → 发 `/newbot` → 起名字 → 拿到 token（形如 `8123456789:AAH...`）。

### 2. 建频道

公开频道（有 `@用户名`）或私有频道都可以。

### 3. 把机器人设成管理员 ⚠️ 最容易漏的一步

频道 → 管理员 → 添加管理员 → 搜索你的机器人 → 勾上**发送消息**。

不设这一步，后面会报 `chat_write_forbidden`。机器人只是个普通成员是发不了言的。

### 4. 拿到 chat_id

- **公开频道**：直接填 `@你的频道用户名`
- **私有频道**：把机器人加进频道后，**在频道里随便发一条消息**，然后浏览器打开
  ```
  https://api.telegram.org/bot你的TOKEN/getUpdates
  ```
  在返回的 JSON 里找 `"chat":{"id":-1001234567890}`，这个负数就是 chat_id。

### 5. 本地跑通再上线

```bash
cp .env.example .env      # 填入上面两个值
python3 main.py --check   # 自检：token、频道、发一条测试消息
python3 main.py --dry-run # 只打印，不发送，看格式对不对
python3 main.py           # 真发
```

`--check` 会明确告诉你卡在哪一步，不用猜。

> **如果你在中国大陆**：本机直连 `api.telegram.org` 会报「连不上 Telegram」（连接被重置），这是网络问题不是代码问题。开代理后重试，或把 `TELEGRAM_API_BASE` 设成你自己的反代地址。GitHub Actions 跑在海外，线上不受影响。

---

## 放到 GitHub 自动跑

1. 把仓库推到 GitHub。workflow 已经在**仓库根目录** `.github/workflows/trending-telegram.yml`——GitHub 只认根目录下的 workflow，别把它挪进子文件夹，否则不会触发。
2. 仓库 **Settings → Secrets and variables → Actions → New repository secret**，加两个：

   | Name | Value |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | 第 1 步的 token |
   | `TELEGRAM_CHAT_ID` | 第 4 步的 chat_id |

3. 进 **Actions** 标签页 → 允许 workflow → 点 **Run workflow** 手动跑一次，确认能发出来
4. 之后每天自动跑（默认北京时间 09:00，改 `trending-telegram.yml` 里的 `cron`）

> `cron` 用的是 **UTC**。北京时间 09:00 = UTC 01:00。

> 想把这个机器人单独放一个仓库？把 `tg-github-trending/` 整个目录拷出去，再把根目录的 workflow 放到新仓库的 `.github/workflows/` 下，去掉里面的 `working-directory` 和 `cd "$GITHUB_WORKSPACE"` 两行即可。

去重靠仓库里的 `state.json`：每次发完自动提交回来，下次就不会重复推同一个项目。**别把它加进 `.gitignore`。**

---

## 可调参数

改 `.env`（本地）或 `trending-telegram.yml` 的 `env:`（线上）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `LIMIT` | `5` | 每天最多发几条 |
| `MIN_STARS_GAINED` | `0` | 本周期新增 star 低于此值的不发，用来过滤小项目（旧名 `MIN_STARS_TODAY` 仍可用） |
| `DEDUP_DAYS` | `3` | 同一个项目多少天内不重复推。设 `0` 关闭去重 |
| `TRENDING_SINCE` | `daily` | `daily` / `weekly` / `monthly` |
| `SEND_HEADER` | `false` | 是否先发一条「今日热门 · 11/27」的标题 |
| `TELEGRAM_API_BASE` | 官方地址 | 需要走反代时填自己的地址 |
| `AI_API_KEY` | 空 | 填了就用 AI 写一句中文简介；不填直接用仓库原文描述 |
| `AI_BASE_URL` | OpenAI | 任何 OpenAI 兼容接口都行（DeepSeek 等） |
| `AI_MODEL` | `gpt-4o-mini` | 配合上面一起改 |

---

## 常见报错对照

| 报错 | 原因 | 怎么办 |
|---|---|---|
| `401 Unauthorized` | token 错 | 重新从 BotFather 复制，注意别带上空格 |
| `400 chat not found` | chat_id 错 / 机器人不在频道里 | 私有频道要用 `-100...` 那个数字 |
| `403 not enough rights` | 机器人不是管理员 | 第 3 步没做，或者没勾「发送消息」 |
| `429 Too Many Requests` | 发太快 | 脚本会自动等，一般不用管 |
| `没有解析到任何项目` | GitHub 改版，HTML 结构变了 | 更新 `main.py` 里的正则（见下） |
| `连不上 Telegram` | 网络问题 | 本地需要代理；Actions 上一般不会 |

---

## 已知限制（先说清楚，免得踩坑）

- **GitHub 官方没有 Trending API。** 这里解析的是 `github.com/trending` 的网页 HTML。GitHub 哪天改版，正则就要跟着改——所以脚本在解析到 0 条时会直接报错，而不是静默发空消息。
- **Actions 定时不准。** 高峰期可能延迟几分钟到几十分钟，不保证 09:00 整。
- **频道限速**约 20 条/分钟。脚本按 3 秒一条发，`LIMIT` 开到 20 也没问题。
- **Telegram 在中国大陆不可直连**，本地调试需要代理；GitHub Actions 在海外，不受影响。
- 公共仓库的 Actions 免费，私有仓库会消耗额度（每天 1 次跑不了多少）。

---

## 想再加点什么

- 按语言过滤（只要 Python / Rust）：在 `main()` 的筛选循环里加一句 `if repo.language != "Python": continue`
- 只要「真新」的项目：把 `fetch_trending` 换成 GitHub Search API
  `https://api.github.com/search/repositories?q=created:>2026-11-20+stars:>100&sort=stars`
- 发到多个频道：把 `TELEGRAM_CHAT_ID` 改成逗号分隔，循环发
