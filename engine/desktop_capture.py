from __future__ import annotations

import json
import math
import random
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .compositor import polish_existing_video


def _get_screen_logical_size() -> Tuple[int, int]:
    """通过 AppleScript 获取主屏幕逻辑分辨率（供 cliclick 坐标映射）。"""
    out = subprocess.check_output(
        ["osascript", "-e", 'tell application "Finder" to get bounds of window of desktop'],
        text=True,
    ).strip()
    parts = [int(p.strip()) for p in out.split(",")]
    return parts[2] - parts[0], parts[3] - parts[1]


def _cliclick(args: List[str]) -> None:
    if not shutil.which("cliclick"):
        raise RuntimeError("未找到 cliclick，请运行 brew install cliclick")
    subprocess.run(["cliclick", *args], check=True)


def _activate_app(app_name: str) -> None:
    subprocess.run(["osascript", "-e", f'tell application "{app_name}" to activate'], check=True)


def _ease_in_out_cubic(t: float) -> float:
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def run_desktop_recording(
    spec: Dict,
    output_mp4: Path,
    sfx_dir: Path,
) -> Dict:
    """macOS 本机桌面/任意软件（Finder/VS Code/终端/已登录浏览器）自动录屏 + 精装合成。"""
    sw, sh = _get_screen_logical_size()
    region = spec.get("region")  # 可选 [x, y, w, h] 逻辑坐标
    if region:
        rx, ry, rw, rh = [int(v) for v in region]
    else:
        rx, ry, rw, rh = 0, 0, sw, sh

    app_name = spec.get("app")
    if app_name:
        _activate_app(app_name)
        time.sleep(0.5)

    events: List[Dict] = []
    rng = random.Random(2026)

    with tempfile.TemporaryDirectory(prefix="auto_rec_desk_") as tmpdir:
        raw_mov = Path(tmpdir) / "raw_desktop.mov"
        # macOS 原生 screencapture -v 无压缩感高清录屏，-x 静音，-C 隐藏系统光标（由我们的精装引擎画大光标！）
        cmd = ["screencapture", "-v", "-x"]
        if region:
            cmd += ["-R", f"{rx},{ry},{rw},{rh}"]
        cmd.append(str(raw_mov))

        rec_proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        time.sleep(0.45)  # 等待录屏真正起帧
        t0 = time.time()

        cur_x, cur_y = rx + rw * 0.55, ry + rh * 0.55
        _cliclick([f"m:{int(cur_x)},{int(cur_y)}"])

        def now_t() -> float:
            return time.time() - t0

        def to_norm(px: float, py: float) -> Tuple[float, float]:
            return max(0.0, min(1.0, (px - rx) / max(1, rw))), max(0.0, min(1.0, (py - ry) / max(1, rh)))

        nx0, ny0 = to_norm(cur_x, cur_y)
        events.append({"t": 0.0, "type": "move", "x": nx0, "y": ny0})

        def move_smooth(tx: float, ty: float, duration: Optional[float] = None) -> None:
            nonlocal cur_x, cur_y
            dist = math.hypot(tx - cur_x, ty - cur_y)
            if duration is None:
                duration = max(0.28, min(0.70, 0.22 + dist / 1400.0))
            steps = max(12, int(duration * 35))
            start_real = time.time()
            sx, sy = cur_x, cur_y
            for i in range(1, steps + 1):
                eased = _ease_in_out_cubic(i / steps)
                mx = sx + (tx - sx) * eased
                my = sy + (ty - sy) * eased
                _cliclick([f"m:{int(round(mx))},{int(round(my))}"])
                nx, ny = to_norm(mx, my)
                events.append({"t": now_t(), "type": "move", "x": nx, "y": ny})
                sl = start_real + duration * (i / steps) - time.time()
                if sl > 0.001:
                    time.sleep(sl)
            cur_x, cur_y = tx, ty
            nx, ny = to_norm(cur_x, cur_y)
            events.append({"t": now_t(), "type": "move_end", "x": nx, "y": ny})

        def resolve_xy(step: Dict) -> Tuple[float, float]:
            x = float(step.get("x", 0.5))
            y = float(step.get("y", 0.5))
            if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
                return rx + x * rw, ry + y * rh
            return x, y

        try:
            for step in spec.get("actions", []):
                atype = step.get("type", "wait")
                if atype == "wait":
                    time.sleep(float(step.get("seconds", 0.8)))
                elif atype == "activate":
                    _activate_app(step["app"])
                    time.sleep(float(step.get("after_wait", 0.45)))
                elif atype == "move":
                    tx, ty = resolve_xy(step)
                    move_smooth(tx, ty, step.get("duration"))
                elif atype in ("click", "dblclick"):
                    tx, ty = resolve_xy(step)
                    move_smooth(tx, ty, step.get("duration"))
                    time.sleep(0.06)
                    nx, ny = to_norm(tx, ty)
                    events.append(
                        {
                            "t": now_t(),
                            "type": atype,
                            "x": nx,
                            "y": ny,
                            "auto_zoom": step.get("auto_zoom", True),
                            "zoom": float(step.get("zoom", spec.get("click_zoom", 1.75))),
                        }
                    )
                    prefix = "dc" if atype == "dblclick" else "c"
                    _cliclick([f"{prefix}:{int(round(tx))},{int(round(ty))}"])
                    time.sleep(float(step.get("after_wait", 0.45)))
                elif atype == "type":
                    if "x" in step and "y" in step:
                        tx, ty = resolve_xy(step)
                        move_smooth(tx, ty, step.get("duration"))
                        nx, ny = to_norm(tx, ty)
                        events.append({"t": now_t(), "type": "click", "x": nx, "y": ny, "auto_zoom": False})
                        _cliclick([f"c:{int(round(tx))},{int(round(ty))}"])
                        time.sleep(0.15)
                    text = str(step.get("text", ""))
                    nx, ny = to_norm(cur_x, cur_y)
                    delay = float(step.get("delay_ms", 75)) / 1000.0
                    for ch in text:
                        events.append({"t": now_t(), "type": "key", "key": ch, "x": nx, "y": ny})
                        if ch == "\n":
                            _cliclick(["kp:return"])
                        else:
                            escaped = ch.replace("\\", "\\\\").replace('"', '\\"')
                            subprocess.run(
                                ["osascript", "-e", f'tell application "System Events" to keystroke "{escaped}"'],
                                check=False,
                            )
                        time.sleep(max(0.03, delay * rng.uniform(0.75, 1.35)))
                    if step.get("press_enter", False):
                        events.append({"t": now_t(), "type": "key", "key": "Enter", "x": nx, "y": ny})
                        _cliclick(["kp:return"])
                    time.sleep(float(step.get("after_wait", 0.5)))
                elif atype == "hotkey":
                    # 例如 {"type": "hotkey", "keys": "command,shift,p"}
                    keys = str(step.get("keys", ""))
                    nx, ny = to_norm(cur_x, cur_y)
                    events.append({"t": now_t(), "type": "key", "key": keys, "x": nx, "y": ny})
                    parts = [k.strip() for k in keys.split(",") if k.strip()]
                    if len(parts) >= 2:
                        mods = ", ".join(f"{m} down" for m in parts[:-1])
                        subprocess.run(
                            ["osascript", "-e", f'tell application "System Events" to keystroke "{parts[-1]}" using {{{mods}}}'],
                            check=False,
                        )
                    time.sleep(float(step.get("after_wait", 0.4)))

            time.sleep(float(spec.get("tail_wait", 0.6)))
        finally:
            # 优雅停止 macOS screencapture（发送 SIGINT 写入完整 moov 头）
            rec_proc.send_signal(2)
            try:
                rec_proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                rec_proc.terminate()

        if not raw_mov.exists() or raw_mov.stat().st_size < 1024:
            raise RuntimeError(
                "桌面录屏未生成有效画面。请确认 macOS「系统设置 → 隐私与安全性 → 录屏与系统录音」以及「辅助功能」已勾选允许当前终端/工具。"
            )

        # 保存事件并执行精装渲染
        events_json = output_mp4.with_suffix(".events.json")
        events_json.parent.mkdir(parents=True, exist_ok=True)
        events_json.write_text(json.dumps({"events": events}, ensure_ascii=False, indent=2), encoding="utf-8")

        res = polish_existing_video(
            raw_video_path=raw_mov,
            events=events,
            output_mp4=output_mp4,
            sfx_dir=sfx_dir,
            aspect=str(spec.get("aspect", "4:3")),
            fps=int(spec.get("fps", 30)),
            theme=str(spec.get("theme", "editorial")),
            padding_ratio=float(spec.get("padding_ratio", 0.045)),
            show_titlebar=bool(spec.get("show_titlebar", False)),
            cursor_size=int(spec.get("cursor_size", 52)),
            auto_zoom=bool(spec.get("auto_zoom", True)),
            click_zoom=float(spec.get("click_zoom", 1.75)),
            type_zoom=float(spec.get("type_zoom", 1.90)),
            trim_idle=bool(spec.get("trim_idle", True)),
            enable_sfx=bool(spec.get("enable_sfx", True)),
            sfx_volume=float(spec.get("sfx_volume", 0.85)),
        )
        res["events_file"] = str(events_json)
        return res
