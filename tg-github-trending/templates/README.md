# GitHub 每日热门 · 卡片模板

一套可直接复用的 Telegram 项目卡片模板，1080×1400 PNG 出图。

## 文件说明

| 文件 | 作用 |
|---|---|
| `card.template.html` | 卡片模板，`{{占位符}}` 是待替换字段 |
| `card.sample.json` | 单张卡数据示例 |
| `cards.json` | 批量数据（数组），每天 5 个项目往里填 |
| `render.py` | 批量出图脚本，零依赖（用系统 Edge/Chrome） |
| `out/` | 出图目录 |

## 快速开始

```bash
cd github-daily-template
python3 render.py --single        # 先用示例数据试一张
python3 render.py                 # 读 cards.json 批量出图
python3 render.py mydata.json     # 指定数据文件
```

出图在 `out/`，1080×1400，可直接发 Telegram。

## 数据字段

```json
{
  "repo": "HKUDS/CLI-Anything",        // 仓库名，同时用作大标题
  "logo": "Open<br>DataScience",       // 右上 logo 文字，<br> 换行
  "language": "Python · 开源免费",
  "stars": "66,822",
  "delta": "+668",
  "url": "https://github.com/...",
  "tags": "<span class=\"chip\">#AI Agent</span><span class=\"chip\">#CLI</span>",
  "intro": "中文一句话说清这个项目干什么……"
}
```

注：`logo` 和 `tags` 支持 HTML；其余字段会被自动转义（安全）。

## 改样式

打开 `card.template.html`，最上面的 `:root` 变量区：

- `--wall` 外层背景色
- `--card` 卡片底色（改 `#121A1C` 一类就是深色版）
- `--ink` / `--sub` 文字色
- `--link` 链接蓝
- `--up` 上涨绿
- `--pad` 左右统一内边距（**所有元素的对齐线**，改它整卡对齐一起变）

要改画布高度，同时改两处：`body{width:1080px;height:1400px}` 和 `render.py` 里的 `--window-size=1080,1400`。

## 内容要点

- `intro` 控制在 **80–110 字**，超过 4 行会挤压下方反应条
- `repo` 太长会自动换行（如 `HKUDS/CLI-` + `Anything`），属于正常表现
- `tags` 建议 2–3 个，多了会换行
