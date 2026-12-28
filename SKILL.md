---
name: auto-screen-record
description: Mac 精装 AI 自动录屏工具（Screen Studio 级）。AI 自动操作网页、本地 HTML 或本机软件并录制，自动生成丝滑镜头聚焦放大、4x 超采样大号拟真光标与点击水波纹、4:3 演播室圆角卡片底板、以及高精度拟真键盘/鼠标点击音效。需要真实软件操作画面或网页演示录屏时优先调用。
---

# AI 自动精装录屏工具 (`~/.agents/skills/auto-screen-record`)

遇到需要展示**网站、工具、开源项目、命令行或桌面软件操作过程**的镜头时，调用本工具直接产出成片级精装录屏，禁止用粗糙色块假装软件界面，也不要动不动停下来找用户手动录屏。

## 快速调用命令

工具目录：`~/.agents/skills/auto-screen-record`

### 1. 网页 / 本地 HTML 自动精装录屏（首选，后台 2x Retina 静默录制）

先写一个动作脚本 JSON（如 `/tmp/rec_task.json`），再执行：

```bash
python3 "$HOME/.agents/skills/auto-screen-record/record.py" web \
  --script /tmp/rec_task.json \
  --out /path/to/shot_record.mp4 \
  --aspect 4:3 \
  --theme editorial
```

- `--aspect`：`4:3`（默认 1920×1440，适配 4:3 构图）、`16:9`（1920×1080）、`9:16`（1080×1920）、`1:1`（1440×1440）
- `--theme`：`editorial`（默认明亮编辑风暖白纸质）、`clean_blue`（清爽浅蓝）、`royal_blue`（深蓝）、`dark_studio`（暗黑极客）
- `--fps`：默认 `30`，可选 `60`
- `--cdp http://127.0.0.1:9222`：可选，直连用户已登录的本机 Chrome
- `--no-trim`：需严格卡口播时长时加此项，不自动剪除停顿
- `--no-sfx`：若后期统一单独配音效，可加此项关闭内置键鼠声

### 2. Mac 本机软件 / 终端 / Finder 自动录屏

```bash
python3 "$HOME/.agents/skills/auto-screen-record/record.py" desktop \
  --script /tmp/desk_task.json \
  --out /path/to/desk_record.mp4 \
  --aspect 4:3
```

### 3. 对已有原始录屏重新精装（换配色/画幅/放大倍数不用重录）

```bash
python3 "$HOME/.agents/skills/auto-screen-record/record.py" polish \
  --input raw.mp4 \
  --events raw.events.json \
  --out polished.mp4 \
  --aspect 4:3 \
  --theme editorial
```

## 动作脚本 JSON 格式（`web` 模式）

```json
{
  "url": "https://example.com",
  "viewport": { "width": 1280, "height": 960 },
  "aspect": "4:3",
  "theme": "editorial",
  "fps": 30,
  "auto_zoom": true,
  "click_zoom": 1.7,
  "type_zoom": 1.85,
  "trim_idle": true,
  "enable_sfx": true,
  "actions": [
    { "type": "wait", "seconds": 0.5 },
    { "type": "move", "selector": "#search-input" },
    { "type": "type", "selector": "#search-input", "text": "输入中文或英文内容", "delay_ms": 70, "press_enter": false },
    { "type": "click", "selector": "button.submit", "zoom": 1.8, "zoom_hold": 1.2 },
    { "type": "scroll", "dy": 420, "duration": 0.7 },
    { "type": "zoom", "selector": ".result-card", "scale": 1.85, "seconds": 1.6 }
  ]
}
```

### 动作类型速查
- `wait`：`seconds`
- `goto`：`url`
- `move` / `hover`：`selector`（支持 CSS 或 Playwright `text=...`）或归一化 `x, y`（`0.0~1.0`）
- `click` / `dblclick`：`selector` 或 `x, y`；可选 `zoom`、`zoom_hold`、`auto_zoom: false`
- `type`：`text`（中英文逐字输入 + 自动机械键盘声 + 自动缩放聚焦）、`selector`、`delay_ms`、`clear`、`press_enter`
- `press`：`key`（如 `Enter`、`Escape`、`Meta+K`）
- `scroll`：`dy`（向下正值、向上负值）、`duration`
- `zoom`：手动特写某个区域（`selector` 或 `x, y`、`scale`、`seconds`）

## 音效替换
默认内置拟真微动鼠标点击声、PBT 机械键盘声与轻柔缩放音，保存在 `~/.agents/skills/auto-screen-record/sfx/`。替换同名 WAV 文件即可永久换音色。
