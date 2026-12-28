#!/usr/bin/env python3
"""
AI 自动精装录屏工具（Screen Studio 级自动录屏 + 聚焦放大 + 大光标 + 键鼠音效）

三种用法：
1) 网页/本地HTML全自动精装录屏（最常用，后台静默运行、2x Retina 超清）：
   python3 record.py web --script examples/demo_web.json --out output/demo.mp4

2) Mac 桌面任意软件自动录屏（VS Code / Finder / 终端 / 本机已登录软件）：
   python3 record.py desktop --script my_desktop.json --out output/desk.mp4

3) 对任意已有原始录屏 MP4/MOV 重新精装（换底板颜色/换 4:3 或 16:9 画幅/改放大倍数）：
   python3 record.py polish --input raw.mp4 --events raw.events.json --out output/polished.mp4 --aspect 4:3 --theme editorial
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
SFX_DIR = ROOT_DIR / "sfx"

# Auto-reexec inside local .venv if system python lacks required packages
# Compare sys.prefix (NOT sys.executable.resolve(), because macOS .venv/bin/python is a symlink to system python3!)
_VENV_DIR = ROOT_DIR / ".venv"
_VENV_PY = _VENV_DIR / "bin" / "python"
if _VENV_PY.exists() and Path(sys.prefix).resolve() != _VENV_DIR.resolve():
    try:
        import cv2, numpy, PIL, playwright, scipy  # noqa: F401
    except ImportError:
        os.execv(str(_VENV_PY), [str(_VENV_PY), *sys.argv])

from engine.compositor import polish_existing_video
from engine.desktop_capture import run_desktop_recording
from engine.web_capture import run_web_recording


def _load_json(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 自动精装录屏工具")
    sub = parser.add_subparsers(dest="mode", required=True)

    # 1) web 模式
    p_web = sub.add_parser("web", help="网页/本地HTML 全自动 2x Retina 精装录屏")
    p_web.add_argument("--script", required=True, help="动作脚本 JSON 路径")
    p_web.add_argument("--out", required=True, help="成品 MP4 输出路径")
    p_web.add_argument("--aspect", help="覆盖画幅：4:3 / 16:9 / 9:16 / 1:1")
    p_web.add_argument("--theme", help="覆盖底板风格：editorial / clean_blue / royal_blue / dark_studio")
    p_web.add_argument("--fps", type=int, help="覆盖帧率（默认 30，可选 60）")
    p_web.add_argument("--headed", action="store_true", help="显示 Chrome 窗口看着它跑")
    p_web.add_argument("--cdp", help="可选：连接已开启远程调试的 Chrome，如 http://127.0.0.1:9222")
    p_web.add_argument("--no-trim", action="store_true", help="不裁剪等待停顿，保留原始完整时长")
    p_web.add_argument("--no-sfx", action="store_true", help="关闭自动键鼠音效")

    # 2) desktop 模式
    p_desk = sub.add_parser("desktop", help="Mac 桌面/任意本机软件自动操控录屏并精装")
    p_desk.add_argument("--script", required=True, help="桌面动作脚本 JSON 路径")
    p_desk.add_argument("--out", required=True, help="成品 MP4 输出路径")
    p_desk.add_argument("--aspect", help="覆盖画幅：4:3 / 16:9 / 9:16")
    p_desk.add_argument("--theme", help="覆盖底板风格：editorial / clean_blue / royal_blue / dark_studio")
    p_desk.add_argument("--no-trim", action="store_true", help="不裁剪等待停顿")

    # 3) polish 模式
    p_pol = sub.add_parser("polish", help="对已有原始录屏 MP4/MOV 执行精装合成")
    p_pol.add_argument("--input", required=True, help="原始录屏视频路径")
    p_pol.add_argument("--events", help="事件 JSON 路径（包含光标、点击、打字、缩放时间点）")
    p_pol.add_argument("--out", required=True, help="成品 MP4 输出路径")
    p_pol.add_argument("--aspect", default="4:3", help="画幅：4:3 / 16:9 / 9:16 / 1:1")
    p_pol.add_argument("--theme", default="editorial", help="底板风格：editorial / clean_blue / royal_blue / dark_studio")
    p_pol.add_argument("--fps", type=int, default=30)
    p_pol.add_argument("--no-titlebar", action="store_true", help="不加 macOS 顶栏")
    p_pol.add_argument("--no-trim", action="store_true", help="不裁剪等待停顿")
    p_pol.add_argument("--no-sfx", action="store_true", help="关闭自动键鼠音效")

    args = parser.parse_args()

    if args.mode == "web":
        spec = _load_json(args.script)
        if args.aspect:
            spec["aspect"] = args.aspect
        if args.theme:
            spec["theme"] = args.theme
        if args.fps:
            spec["fps"] = args.fps
        if args.no_trim:
            spec["trim_idle"] = False
        if args.no_sfx:
            spec["enable_sfx"] = False
        res = run_web_recording(
            spec=spec,
            output_mp4=Path(args.out).expanduser().resolve(),
            sfx_dir=SFX_DIR,
            headed=args.headed,
            cdp_url=args.cdp or spec.get("cdp_url"),
        )
    elif args.mode == "desktop":
        spec = _load_json(args.script)
        if args.aspect:
            spec["aspect"] = args.aspect
        if args.theme:
            spec["theme"] = args.theme
        if args.no_trim:
            spec["trim_idle"] = False
        res = run_desktop_recording(
            spec=spec,
            output_mp4=Path(args.out).expanduser().resolve(),
            sfx_dir=SFX_DIR,
        )
    else:
        events = []
        if args.events:
            data = _load_json(args.events)
            events = data.get("events", data) if isinstance(data, dict) else data
        res = polish_existing_video(
            raw_video_path=Path(args.input).expanduser().resolve(),
            events=events,
            output_mp4=Path(args.out).expanduser().resolve(),
            sfx_dir=SFX_DIR,
            aspect=args.aspect,
            fps=args.fps,
            theme=args.theme,
            show_titlebar=not args.no_titlebar,
            trim_idle=not args.no_trim,
            enable_sfx=not args.no_sfx,
        )

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
