from __future__ import annotations

import base64
import bisect
import json
import math
import random
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from playwright.sync_api import Page, sync_playwright

from .compositor import compose_polished_video

HIDE_CURSOR_CSS = "* { cursor: none !important; }"


def _bezier_point(
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float],
    p3: Tuple[float, float],
    t: float,
) -> Tuple[float, float]:
    u = 1.0 - t
    x = u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]
    y = u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]
    return x, y


def _ease_in_out_cubic(t: float) -> float:
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def _resolve_target(page: Page, step: Dict, vw: int, vh: int, default_ox: float = 0.5, default_oy: float = 0.5) -> Tuple[float, float]:
    """解析目标位置：支持 CSS/文本选择器、归一化坐标 (0~1) 或像素坐标。"""
    if "selector" in step and step["selector"]:
        loc = page.locator(step["selector"]).first
        loc.scroll_into_view_if_needed(timeout=8000)
        page.wait_for_timeout(120)
        box = loc.bounding_box(timeout=8000)
        if not box:
            raise RuntimeError(f"找不到可见元素: {step['selector']}")
        ox = float(step.get("offset_x", default_ox))
        oy = float(step.get("offset_y", default_oy))
        return box["x"] + box["width"] * ox, box["y"] + box["height"] * oy

    x = float(step.get("x", 0.5))
    y = float(step.get("y", 0.5))
    if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
        return x * vw, y * vh
    return x, y


def run_web_recording(
    spec: Dict,
    output_mp4: Path,
    sfx_dir: Path,
    headed: bool = False,
    cdp_url: Optional[str] = None,
) -> Dict:
    """用 Playwright + 本机 Chrome 执行 2x Retina 自动录屏并直出精装成片。"""
    vw = int(spec.get("viewport", {}).get("width", 1280))
    vh = int(spec.get("viewport", {}).get("height", 960))
    dpr = int(spec.get("device_scale_factor", 2))
    aspect = str(spec.get("aspect", "4:3"))
    fps = int(spec.get("fps", 30))
    theme = str(spec.get("theme", "editorial"))

    frames_ts: List[float] = []
    frames_bytes: List[bytes] = []
    events: List[Dict] = []

    rng = random.Random(2026)

    with sync_playwright() as p:
        if cdp_url:
            browser = p.chromium.connect_over_cdp(cdp_url)
            ctx = browser.contexts[0] if browser.contexts else browser.new_context(
                viewport={"width": vw, "height": vh}, device_scale_factor=dpr
            )
            page = ctx.new_page()
            close_browser = False
        else:
            launch_args = [
                "--disable-blink-features=AutomationControlled",
                "--force-device-scale-factor=" + str(dpr),
            ]
            try:
                browser = p.chromium.launch(
                    channel="chrome",
                    headless=not headed,
                    args=launch_args,
                )
            except Exception:
                # Fallback to Playwright's bundled Chromium when Google Chrome is not installed
                browser = p.chromium.launch(
                    headless=not headed,
                    args=launch_args,
                )
            ctx = browser.new_context(
                viewport={"width": vw, "height": vh},
                device_scale_factor=dpr,
                locale="zh-CN",
            )
            page = ctx.new_page()
            close_browser = True

        # 注入隐藏原生光标样式（避免与自定义大光标重影）
        page.add_init_script(
            f"""
            (() => {{
                const style = document.createElement('style');
                style.textContent = `{HIDE_CURSOR_CSS}`;
                document.addEventListener('DOMContentLoaded', () => document.head.appendChild(style));
            }})();
            """
        )

        # 打开初始页面或本地 HTML（在开始录制之前先加载完，彻底消除白屏加载死时间）
        start_url = spec.get("url")
        html_content = spec.get("html")
        if start_url:
            if not start_url.startswith(("http://", "https://", "file://", "data:")):
                cand = Path(start_url).expanduser()
                if not cand.is_absolute():
                    cand = (Path(__file__).resolve().parent.parent / cand).resolve()
                start_url = cand.as_uri()
            page.goto(start_url, wait_until=spec.get("wait_until", "networkidle"), timeout=30000)
        elif html_content:
            page.set_content(html_content, wait_until="load")
        page.add_style_tag(content=HIDE_CURSOR_CSS)
        page.wait_for_timeout(int(spec.get("settle_ms", 450)))

        # 开启 CDP 2x Retina 毫秒级帧捕获，并锁定精确视口尺寸防止光标坐标偏移
        cdp = ctx.new_cdp_session(page)
        cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": vw, "height": vh, "deviceScaleFactor": dpr, "mobile": False},
        )
        page.wait_for_timeout(120)
        t0_box = {"t0": 0.0}

        def on_frame(params: Dict) -> None:
            meta = params.get("metadata", {})
            ts = float(meta.get("timestamp") or time.time())
            raw = base64.b64decode(params["data"])
            frames_ts.append(ts)
            frames_bytes.append(raw)
            try:
                cdp.send("Page.screencastFrameAck", {"sessionId": params["sessionId"]})
            except Exception:
                pass

        cdp.on("Page.screencastFrame", on_frame)

        # 先强制截取首帧，确保 t=0 立刻有高清 2x 画面
        first_shot = cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 95})
        t0 = time.time()
        t0_box["t0"] = t0
        frames_ts.append(t0)
        frames_bytes.append(base64.b64decode(first_shot["data"]))

        cdp.send(
            "Page.startScreencast",
            {
                "format": "jpeg",
                "quality": 93,
                "maxWidth": vw * dpr,
                "maxHeight": vh * dpr,
                "everyNthFrame": 1,
            },
        )

        # 光标初始位置（略偏右下，自然入场）
        cur_x, cur_y = vw * 0.62, vh * 0.68
        events.append({"t": 0.0, "type": "move", "x": cur_x / vw, "y": cur_y / vh})

        def now_t() -> float:
            return time.time() - t0

        def smooth_move_to(tx: float, ty: float, duration: Optional[float] = None) -> None:
            nonlocal cur_x, cur_y
            dist = math.hypot(tx - cur_x, ty - cur_y)
            if duration is None:
                duration = max(0.28, min(0.72, 0.22 + dist / 1500.0))
            # 生成自然微弧度贝塞尔控制点
            dx, dy = tx - cur_x, ty - cur_y
            perp_x, perp_y = -dy * 0.14, dx * 0.14
            sign = 1.0 if rng.random() > 0.5 else -1.0
            p0 = (cur_x, cur_y)
            p1 = (cur_x + dx * 0.30 + perp_x * sign * 0.6, cur_y + dy * 0.30 + perp_y * sign * 0.6)
            p2 = (cur_x + dx * 0.72 + perp_x * sign * 0.35, cur_y + dy * 0.72 + perp_y * sign * 0.35)
            p3 = (tx, ty)

            steps = max(14, int(duration * 60))
            start_real = time.time()
            for i in range(1, steps + 1):
                target_real = start_real + duration * (i / steps)
                eased = _ease_in_out_cubic(i / steps)
                nx, ny = _bezier_point(p0, p1, p2, p3, eased)
                page.mouse.move(nx, ny)
                events.append({"t": now_t(), "type": "move", "x": nx / vw, "y": ny / vh})
                sleep_s = target_real - time.time()
                if sleep_s > 0.001:
                    time.sleep(sleep_s)
            cur_x, cur_y = tx, ty
            events.append({"t": now_t(), "type": "move_end", "x": cur_x / vw, "y": cur_y / vh})

        def capture_sync_frame() -> None:
            try:
                shot = cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 94})
                frames_ts.append(time.time())
                frames_bytes.append(base64.b64decode(shot["data"]))
            except Exception:
                pass

        # 执行动作脚本
        actions = spec.get("actions", [])
        for step in actions:
            atype = step.get("type", "wait")

            if atype == "wait":
                sec = float(step.get("seconds", 0.8))
                time.sleep(max(0.05, sec))

            elif atype == "goto":
                url = step["url"]
                page.goto(url, wait_until=step.get("wait_until", "networkidle"), timeout=30000)
                page.add_style_tag(content=HIDE_CURSOR_CSS)
                page.wait_for_timeout(300)
                capture_sync_frame()

            elif atype in ("move", "hover"):
                tx, ty = _resolve_target(page, step, vw, vh)
                smooth_move_to(tx, ty, duration=step.get("duration"))
                if "hold" in step:
                    time.sleep(float(step["hold"]))

            elif atype in ("click", "dblclick"):
                tx, ty = _resolve_target(page, step, vw, vh)
                smooth_move_to(tx, ty, duration=step.get("duration"))
                time.sleep(0.08)
                t_click = now_t()
                events.append(
                    {
                        "t": t_click,
                        "type": atype,
                        "x": tx / vw,
                        "y": ty / vh,
                        "auto_zoom": step.get("auto_zoom", True),
                        "zoom": float(step.get("zoom", spec.get("click_zoom", 1.70))),
                        "zoom_hold": float(step.get("zoom_hold", 1.35)),
                    }
                )
                if atype == "dblclick":
                    page.mouse.dblclick(tx, ty)
                else:
                    page.mouse.click(tx, ty)
                time.sleep(float(step.get("after_wait", 0.45)))
                capture_sync_frame()

            elif atype == "type":
                text = str(step.get("text", ""))
                if step.get("selector") or ("x" in step and "y" in step):
                    # 输入框默认偏向左侧 20% 位置聚焦，确保打出来的字始终在放大视野正中
                    tx, ty = _resolve_target(page, step, vw, vh, default_ox=0.20, default_oy=0.50)
                    smooth_move_to(tx, ty, duration=step.get("duration"))
                    time.sleep(0.06)
                    events.append(
                        {
                            "t": now_t(),
                            "type": "click",
                            "x": tx / vw,
                            "y": ty / vh,
                            "auto_zoom": False,  # 交给连续打字聚类触发平滑缩放
                        }
                    )
                    page.mouse.click(tx, ty)
                    time.sleep(0.18)
                if step.get("clear", False):
                    page.keyboard.press("Meta+A")
                    page.keyboard.press("Backspace")
                    time.sleep(0.08)

                base_delay = float(step.get("delay_ms", 72)) / 1000.0
                for ch in text:
                    events.append(
                        {
                            "t": now_t(),
                            "type": "key",
                            "key": ch,
                            "x": cur_x / vw,
                            "y": cur_y / vh,
                        }
                    )
                    if ch == "\n":
                        page.keyboard.press("Enter")
                    else:
                        # 用 insert_text 保证中英文都能逐字稳定输入且触发网页事件
                        page.keyboard.insert_text(ch)
                    jitter = rng.uniform(0.72, 1.38)
                    time.sleep(max(0.025, base_delay * jitter))

                if step.get("press_enter", False):
                    time.sleep(0.12)
                    events.append({"t": now_t(), "type": "key", "key": "Enter", "x": cur_x / vw, "y": cur_y / vh})
                    page.keyboard.press("Enter")

                time.sleep(float(step.get("after_wait", 0.55)))
                capture_sync_frame()

            elif atype == "press":
                key = str(step["key"])
                events.append({"t": now_t(), "type": "key", "key": key, "x": cur_x / vw, "y": cur_y / vh})
                page.keyboard.press(key)
                time.sleep(float(step.get("after_wait", 0.35)))
                capture_sync_frame()

            elif atype == "scroll":
                dy = float(step.get("dy", 500))
                dx = float(step.get("dx", 0))
                dur = float(step.get("duration", 0.75))
                n_steps = max(12, int(dur * 45))
                prev_eased = 0.0
                start_real = time.time()
                for i in range(1, n_steps + 1):
                    eased = _ease_in_out_cubic(i / n_steps)
                    delta = eased - prev_eased
                    prev_eased = eased
                    page.mouse.wheel(dx * delta, dy * delta)
                    if i % 4 == 0:
                        events.append({"t": now_t(), "type": "scroll", "x": cur_x / vw, "y": cur_y / vh})
                    sleep_s = start_real + dur * (i / n_steps) - time.time()
                    if sleep_s > 0.001:
                        time.sleep(sleep_s)
                time.sleep(float(step.get("after_wait", 0.35)))
                capture_sync_frame()

            elif atype == "zoom":
                tx, ty = _resolve_target(page, step, vw, vh)
                hold = float(step.get("seconds", 1.8))
                t_start = now_t()
                smooth_move_to(tx, ty, duration=0.35)
                events.append(
                    {
                        "t": t_start,
                        "t_end": t_start + hold,
                        "type": "zoom",
                        "x": tx / vw,
                        "y": ty / vh,
                        "scale": float(step.get("scale", 1.85)),
                    }
                )
                time.sleep(hold)

        # 收尾留一点呼吸感
        time.sleep(float(spec.get("tail_wait", 0.65)))
        capture_sync_frame()
        total_duration = now_t()

        try:
            cdp.send("Page.stopScreencast")
        except Exception:
            pass
        if close_browser:
            browser.close()
        else:
            page.close()

    # 归一化帧时间戳（相对于 t0）
    rel_ts = [max(0.0, ts - t0) for ts in frames_ts]
    # 排序确保单调
    paired = sorted(zip(rel_ts, frames_bytes), key=lambda x: x[0])
    rel_ts = [x[0] for x in paired]
    frames_bytes = [x[1] for x in paired]

    # 解码首帧获得真实 Retina 分辨率
    first_img = cv2.imdecode(np.frombuffer(frames_bytes[0], np.uint8), cv2.IMREAD_COLOR)
    src_h, src_w = first_img.shape[:2]

    decode_cache = {"idx": 0, "img": first_img}

    def frame_provider(src_t: float) -> np.ndarray:
        idx = bisect.bisect_right(rel_ts, src_t) - 1
        idx = max(0, min(idx, len(frames_bytes) - 1))
        if idx != decode_cache["idx"]:
            img = cv2.imdecode(np.frombuffer(frames_bytes[idx], np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                decode_cache["idx"] = idx
                decode_cache["img"] = img
        return decode_cache["img"]

    # 保存事件日志（方便后续只改风格/画幅重新精装，不用重录）
    events_json = output_mp4.with_suffix(".events.json")
    events_json.parent.mkdir(parents=True, exist_ok=True)
    events_json.write_text(
        json.dumps({"src_size": [src_w, src_h], "duration": total_duration, "events": events}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    result = compose_polished_video(
        frame_provider=frame_provider,
        src_size=(src_w, src_h),
        events=events,
        total_duration=total_duration,
        output_mp4=output_mp4,
        sfx_dir=sfx_dir,
        aspect=aspect,
        fps=fps,
        theme=theme,
        padding_ratio=float(spec.get("padding_ratio", 0.045)),
        show_titlebar=bool(spec.get("show_titlebar", True)),
        cursor_size=int(spec.get("cursor_size", 52)),
        auto_zoom=bool(spec.get("auto_zoom", True)),
        click_zoom=float(spec.get("click_zoom", 1.70)),
        type_zoom=float(spec.get("type_zoom", 1.85)),
        trim_idle=bool(spec.get("trim_idle", True)),
        enable_sfx=bool(spec.get("enable_sfx", True)),
        sfx_volume=float(spec.get("sfx_volume", 0.85)),
    )
    result["captured_retina_frames"] = len(frames_bytes)
    result["src_resolution"] = f"{src_w}x{src_h}"
    result["events_file"] = str(events_json)
    return result
