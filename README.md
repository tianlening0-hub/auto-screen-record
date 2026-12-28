# AI 自动精装录屏工具 (`auto-screen-record`)

Screen Studio 级开源 AI 自动录屏 Skill：AI 自动操控网页、本地 HTML 或 Mac 桌面软件并录制，自动生成丝滑镜头聚焦放大、4x 超采样大号拟真光标与点击水波纹、4:3 演播室圆角卡片底板、以及高精度拟真机械键盘/鼠标点击音效。

## 一键安装（macOS）

```bash
git clone https://github.com/tianlening0-hub/auto-screen-record.git
cd auto-screen-record
bash install.sh
```

---

以后剪视频需要展示**网站、工具、代码或电脑软件操作**时，AI 直接调用这个文件夹里的工具，自动完成：

1. **AI 自己操控网页/软件**（自然曲线滑鼠标、点击、中英文逐字打字、平滑滚屏）；
2. **丝滑自动放大聚焦**（点哪儿、打字在哪儿，镜头自动平滑推近，手机小屏一眼看清，相邻操作自动平滑摇镜不眩晕）；
3. **高辨识度大号鼠标光标 + 点击水波纹**（2x Retina 超清采集，放大依然锐利不糊）；
4. **自带明亮编辑风 4:3 演播室圆角卡片底板**（也支持 16:9 / 9:16 和浅蓝/深蓝/暗黑风格）；
5. **精准贴合动作的机械键盘 + 鼠标咔哒音效**（想换自己喜欢的真录音效，直接把 WAV 文件同名丢进 `sfx/` 目录覆盖即可）。

## 平时怎么用？
- **给 AI 用**：把 `SKILL.md` 软链已自动装进 `~/.agents/skills/auto-screen-record`，并且在你的剪辑提示词第 2 条里指明调用 `~/.agents/skills/auto-screen-record` 即可，不用你手动敲命令。
- **自己手动试跑示范视频**：
  ```bash
  python3 "$HOME/.agents/skills/auto-screen-record/record.py" web \
    --script "$HOME/.agents/skills/auto-screen-record/examples/demo_web.json" \
    --out "$HOME/.agents/skills/auto-screen-record/output/demo_4x3.mp4"
  ```
- **想给已有录屏换个底板或比例（不重录）**：
  ```bash
  python3 "$HOME/.agents/skills/auto-screen-record/record.py" polish \
    --input 原始录屏.mp4 \
    --events 原始录屏.events.json \
    --out "$HOME/.agents/skills/auto-screen-record/output/新版.mp4" \
    --aspect 4:3 --theme clean_blue
  ```
