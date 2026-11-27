# 对接说明（给 Orca）

这套卡片模板从 `render.py` 读取 JSON 出图。下面是把 `main.py` 抓取结果喂进来的对接方式。

## 1. 字段映射（关键）

| 模板字段 | Orca / main.py 字段 | 说明 |
|---|---|---|
| `repo` | `full_name` | 仓库全名，同时当大标题 |
| `stars` | `stargazers_count` | 转千分位字符串，如 `66,822` |
| `delta` | `stars_gained` | 带正负号，如 `+668` |
| `language` | `language` | 可拼上 `· 开源免费` |
| `url` | 由 `full_name` 拼 | `https://github.com/{full_name}` |
| `intro` | 模型生成 | 80–110 字中文，说清解决什么问题 |
| `tags` | `topics` 转 chip | 取前 2–3 个，拼成 HTML |
| `logo` | 由 owner 推 | 2 行以内，`<br>` 换行 |

## 2. 调用方式

在模板目录同级跑：

```bash
python3 templates/render.py cards.json
```

或在模板目录内：

```bash
cd templates
python3 render.py ../cards.json
```

`cards.json` 是数组，每个元素一个项目：

```json
[
  {
    "repo": "HKUDS/CLI-Anything",
    "logo": "Open<br>DataScience",
    "language": "Python · 开源免费",
    "stars": "66,822",
    "delta": "+668",
    "url": "https://github.com/HKUDS/CLI-Anything",
    "tags": "<span class=\"chip\">#AI Agent</span><span class=\"chip\">#CLI</span>",
    "intro": "让所有软件都能被 Agent 直接调用……"
  }
]
```

输出到 `templates/out/01-xxx.png`，尺寸 1080×1400。

## 3. 转换示例（main.py 侧）

```python
def to_card(item: dict, intro: str, tags: list[str], logo: str) -> dict:
    full = item["full_name"]
    stars = item.get("stargazers_count", 0)
    gained = item.get("stars_gained", 0)
    return {
        "repo": full,
        "logo": logo,
        "language": f'{item.get("language") or "未知"} · 开源免费',
        "stars": f"{stars:,}",
        "delta": f"{gained:+d}",
        "url": f"https://github.com/{full}",
        "tags": "".join(f'<span class="chip">#{t}</span>' for t in tags[:3]),
        "intro": intro,
    }
```

## 4. 注意事项

- **`intro` 必须控制在 80–110 字**，超过 4 行会挤压底部反应条、导致溢出。
- `repo` 过长会自动换行（`HKUDS/CLI-` + `Anything`），属正常。
- `logo` 和 `tags` 按 HTML 片段处理；其余字段自动转义，安全。
- 依赖：无。脚本调用系统 Edge/Chrome 无头模式，不需要 pip install。
- 浏览器路径找不到时，改 `render.py` 顶部 `BROWSERS` 列表。
- **底部反应按钮是静态展示**，图片上的按钮点不动。要真互动用 Telegram 原生 Message Reactions——注意 🤌 不在 Telegram 反应白名单（会自动降级为 👌），❤️ 要写成 ❤。

## 5. 每天 10 个

模板本身不限制数量，`cards.json` 里放 10 个对象就是 10 张卡，输出 `01-xxx.png` … `10-xxx.png`。
