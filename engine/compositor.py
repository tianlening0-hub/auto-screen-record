from __future__ import annotations

import bisect
import math
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .sfx_engine import render_sfx_track

ASPECT_PRESETS: Dict[str, Tuple[int, int]] = {
    "4:3": (1920, 1440),
    "4:3_hd": (1600, 1200),
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1440, 1440),
}


def _smootherstep(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * x * (x * (x * 6.0 - 15.0) + 10.0)


def _make_backdrop(w: int, h: int, theme: str = "editorial") -> np.ndarray:
    """生成高级干净的演播室背景底板（BGR uint8）。"""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = xx / max(1, w - 1)
    ny = yy / max(1, h - 1)

    if theme == "editorial":
        # 明亮编辑风：温润米白纸质微渐变（适配明亮编辑风 & 光郡风格）
        c_tl = np.array([240, 245, 248], dtype=np.float32)  # BGR of #F8F5F0
        c_br = np.array([222, 232, 238], dtype=np.float32)  # BGR of #EEE8DE
        mix = 0.55 * nx + 0.45 * ny
        bg = c_tl * (1.0 - mix[..., None]) + c_br * mix[..., None]
        # 中心轻微柔和提亮
        rad = np.sqrt((nx - 0.5) ** 2 + (ny - 0.45) ** 2)
        glow = np.clip(1.0 - rad * 1.15, 0.0, 1.0)[..., None]
        bg = np.clip(bg + glow * 8.0, 0, 255)
        # 极细纸质颗粒（避免纯色塑料感）
        rng = np.random.default_rng(7)
        grain = rng.normal(0.0, 1.8, (h, w, 1)).astype(np.float32)
        bg = np.clip(bg + grain, 0, 255)
    elif theme == "clean_blue":
        # 清爽科技浅蓝
        c_tl = np.array([250, 242, 235], dtype=np.float32)  # #EBF2FA
        c_br = np.array([238, 214, 196], dtype=np.float32)  # #C4D6EE
        mix = 0.45 * nx + 0.55 * ny
        bg = c_tl * (1.0 - mix[..., None]) + c_br * mix[..., None]
    elif theme == "royal_blue":
        # 经典深蓝质感底（类似光郡 #1152C5 系）
        c_tl = np.array([197, 82, 17], dtype=np.float32)
        c_br = np.array([128, 48, 12], dtype=np.float32)
        mix = 0.5 * nx + 0.5 * ny
        bg = c_tl * (1.0 - mix[..., None]) + c_br * mix[..., None]
    elif theme == "dark_studio":
        # 深色极客演播室
        c_tl = np.array([42, 34, 28], dtype=np.float32)
        c_br = np.array([22, 18, 15], dtype=np.float32)
        mix = 0.5 * nx + 0.5 * ny
        bg = c_tl * (1.0 - mix[..., None]) + c_br * mix[..., None]
    else:
        bg = np.full((h, w, 3), 244.0, dtype=np.float32)

    return bg.astype(np.uint8)


def _create_cursor_rgba(size_px: int = 64) -> Tuple[np.ndarray, Tuple[int, int]]:
    """4x 超采样绘制 macOS 风格高辨识度大光标（带白边与柔和投影），返回 RGBA 数组和热点偏移。"""
    scale = 4
    pad = 16 * scale
    s = size_px * scale
    canvas_w = s + pad * 2
    canvas_h = s + pad * 2

    # 标准 macOS 指针多边形（归一化坐标，尖端在 (0,0)）
    pts_norm = [
        (0.00, 0.00),
        (0.00, 0.86),
        (0.21, 0.67),
        (0.36, 0.98),
        (0.49, 0.92),
        (0.34, 0.61),
        (0.60, 0.61),
    ]
    pts = [(pad + x * s, pad + y * s) for x, y in pts_norm]

    # 1) 阴影层
    shadow_img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow_img)
    s_pts = [(x + 4 * scale, y + 6 * scale) for x, y in pts]
    sd.polygon(s_pts, fill=(0, 0, 0, 120))
    shadow_img = shadow_img.filter(ImageFilter.GaussianBlur(radius=5 * scale))

    # 2) 主体（粗白外描边 + 深黑内核）
    fg_img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    fd = ImageDraw.Draw(fg_img)
    # 通过画粗折线形成圆润均匀白边
    stroke_w = int(3.8 * scale)
    fd.polygon(pts, fill=(255, 255, 255, 255))
    for i in range(len(pts)):
        p1 = pts[i]
        p2 = pts[(i + 1) % len(pts)]
        fd.line([p1, p2], fill=(255, 255, 255, 255), width=stroke_w)
        r = stroke_w // 2
        fd.ellipse([p1[0] - r, p1[1] - r, p1[0] + r, p1[1] + r], fill=(255, 255, 255, 255))

    # 黑色填充内核
    fd.polygon(pts, fill=(18, 20, 24, 255))

    combined = Image.alpha_composite(shadow_img, fg_img)
    final_w = canvas_w // scale
    final_h = canvas_h // scale
    combined = combined.resize((final_w, final_h), Image.Resampling.LANCZOS)
    hotspot = (pad // scale, pad // scale)
    return np.array(combined, dtype=np.uint8), hotspot


def _alpha_blit(dst_bgr: np.ndarray, src_rgba: np.ndarray, x: int, y: int) -> None:
    """将 RGBA 图像高效贴到 BGR 画布指定左上角 (x, y)。"""
    h, w = dst_bgr.shape[:2]
    sh, sw = src_rgba.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(w, x + sw), min(h, y + sh)
    if x0 >= x1 or y0 >= y1:
        return
    sx0, sy0 = x0 - x, y0 - y
    sx1, sy1 = sx0 + (x1 - x0), sy0 + (y1 - y0)

    patch = src_rgba[sy0:sy1, sx0:sx1]
    alpha = patch[:, :, 3:4].astype(np.float32) / 255.0
    src_bgr = patch[:, :, [2, 1, 0]].astype(np.float32)
    dst_roi = dst_bgr[y0:y1, x0:x1].astype(np.float32)
    dst_bgr[y0:y1, x0:x1] = (src_bgr * alpha + dst_roi * (1.0 - alpha)).astype(np.uint8)


def _draw_click_ripple(
    frame_bgr: np.ndarray,
    cx: float,
    cy: float,
    progress: float,
    accent_bgr: Tuple[int, int, int] = (235, 99, 37),
) -> None:
    """绘制丝滑扩散点击水波纹（0 <= progress <= 1）。"""
    if progress < 0.0 or progress > 1.0:
        return
    eased = 1.0 - (1.0 - progress) ** 3
    radius = int(round(10 + 46 * eased))
    alpha = float((1.0 - progress) ** 1.6) * 0.78
    if alpha <= 0.01:
        return
    ix, iy = int(round(cx)), int(round(cy))
    pad = radius + 8
    h, w = frame_bgr.shape[:2]
    x0, y0 = max(0, ix - pad), max(0, iy - pad)
    x1, y1 = min(w, ix + pad), min(h, iy + pad)
    if x0 >= x1 or y0 >= y1:
        return

    overlay = frame_bgr[y0:y1, x0:x1].copy()
    local_c = (ix - x0, iy - y0)
    # 柔和内填充
    fill_alpha = alpha * 0.25
    cv2.circle(overlay, local_c, max(2, int(radius * 0.72)), accent_bgr, -1, cv2.LINE_AA)
    cv2.addWeighted(overlay, fill_alpha, frame_bgr[y0:y1, x0:x1], 1.0 - fill_alpha, 0, frame_bgr[y0:y1, x0:x1])

    # 清晰外圆环
    ring = frame_bgr[y0:y1, x0:x1].copy()
    thickness = max(2, int(round(4.5 * (1.0 - 0.55 * progress))))
    cv2.circle(ring, local_c, radius, accent_bgr, thickness, cv2.LINE_AA)
    cv2.addWeighted(ring, alpha, frame_bgr[y0:y1, x0:x1], 1.0 - alpha, 0, frame_bgr[y0:y1, x0:x1])


def build_zoom_segments(
    events: List[Dict],
    total_duration: float,
    default_click_zoom: float = 1.70,
    default_type_zoom: float = 1.85,
    auto_zoom: bool = True,
) -> List[Dict]:
    """根据点击、打字和显式 zoom 事件自动生成并合并平滑缩放区间，避免频繁拉进拉出。"""
    raw_segs: List[Dict] = []

    # 1) 显式 zoom 事件优先
    for ev in events:
        if ev.get("type") == "zoom":
            raw_segs.append(
                {
                    "t_start": float(ev["t"]),
                    "t_end": float(ev.get("t_end", ev["t"] + 1.8)),
                    "cx": float(ev.get("x", 0.5)),
                    "cy": float(ev.get("y", 0.5)),
                    "scale": float(ev.get("scale", 1.75)),
                    "explicit": True,
                }
            )

    if auto_zoom:
        # 2) 连续打字聚合成一个聚焦区间
        type_ev = [e for e in events if e.get("type") == "key"]
        if type_ev:
            cluster: List[Dict] = [type_ev[0]]
            for ev in type_ev[1:]:
                if float(ev["t"]) - float(cluster[-1]["t"]) <= 0.85:
                    cluster.append(ev)
                else:
                    raw_segs.append(
                        {
                            "t_start": max(0.0, float(cluster[0]["t"]) - 0.35),
                            "t_end": min(total_duration, float(cluster[-1]["t"]) + 0.65),
                            "cx": float(cluster[0].get("x", 0.5)),
                            "cy": float(cluster[0].get("y", 0.5)),
                            "scale": default_type_zoom,
                        }
                    )
                    cluster = [ev]
            raw_segs.append(
                {
                    "t_start": max(0.0, float(cluster[0]["t"]) - 0.35),
                    "t_end": min(total_duration, float(cluster[-1]["t"]) + 0.65),
                    "cx": float(cluster[0].get("x", 0.5)),
                    "cy": float(cluster[0].get("y", 0.5)),
                    "scale": default_type_zoom,
                }
            )

        # 3) 点击触发智能聚焦
        for ev in events:
            if ev.get("type") in ("click", "dblclick") and ev.get("auto_zoom", True):
                sc = float(ev.get("zoom", default_click_zoom))
                if sc > 1.05:
                    t = float(ev["t"])
                    raw_segs.append(
                        {
                            "t_start": max(0.0, t - 0.30),
                            "t_end": min(total_duration, t + float(ev.get("zoom_hold", 1.35))),
                            "cx": float(ev.get("x", 0.5)),
                            "cy": float(ev.get("y", 0.5)),
                            "scale": sc,
                        }
                    )

    if not raw_segs:
        return []

    raw_segs.sort(key=lambda s: s["t_start"])
    # 合并间隔 < 0.75s 的缩放区间，区间内记录关键点用于平滑摇镜（pan）
    merged: List[Dict] = []
    for seg in raw_segs:
        if not merged or seg["t_start"] > merged[-1]["t_end"] + 0.75:
            merged.append(
                {
                    "t_start": seg["t_start"],
                    "t_end": seg["t_end"],
                    "scale": seg["scale"],
                    "keyframes": [
                        {
                            "t": seg["t_start"],
                            "cx": seg["cx"],
                            "cy": seg["cy"],
                            "scale": seg["scale"],
                        }
                    ],
                }
            )
        else:
            prev = merged[-1]
            prev["t_end"] = max(prev["t_end"], seg["t_end"])
            prev["scale"] = max(prev["scale"], seg["scale"])
            prev["keyframes"].append(
                {
                    "t": max(prev["keyframes"][-1]["t"] + 0.05, seg["t_start"]),
                    "cx": seg["cx"],
                    "cy": seg["cy"],
                    "scale": seg["scale"],
                }
            )

    return merged


def _eval_camera(t: float, segments: List[Dict], trans_in: float = 0.48, trans_out: float = 0.56) -> Tuple[float, float, float]:
    """计算任意时刻 t 的 (scale, cx, cy)，采用五次缓动，进出丝滑无硬折。"""
    for seg in segments:
        t0 = seg["t_start"]
        t1 = seg["t_end"]
        if t < t0 - 0.001 or t > t1 + trans_out + 0.001:
            continue

        kfs = seg["keyframes"]
        # 在区间内平滑插值目标点 (cx, cy) 与目标倍率 target_scale
        if len(kfs) == 1 or t <= kfs[0]["t"]:
            cx, cy, target_s = kfs[0]["cx"], kfs[0]["cy"], kfs[0]["scale"]
        elif t >= kfs[-1]["t"]:
            cx, cy, target_s = kfs[-1]["cx"], kfs[-1]["cy"], kfs[-1]["scale"]
        else:
            idx = 0
            for i in range(len(kfs) - 1):
                if kfs[i]["t"] <= t <= kfs[i + 1]["t"]:
                    idx = i
                    break
            k0, k1 = kfs[idx], kfs[idx + 1]
            span = max(0.05, k1["t"] - k0["t"])
            p = _smootherstep((t - k0["t"]) / span)
            cx = k0["cx"] + (k1["cx"] - k0["cx"]) * p
            cy = k0["cy"] + (k1["cy"] - k0["cy"]) * p
            target_s = k0["scale"] + (k1["scale"] - k0["scale"]) * p

        # 进场 / 稳态 / 出场包络
        if t < t0 + trans_in:
            env = _smootherstep((t - t0) / max(0.05, trans_in))
        elif t <= t1:
            env = 1.0
        else:
            env = 1.0 - _smootherstep((t - t1) / max(0.05, trans_out))

        scale = 1.0 + (target_s - 1.0) * env
        # 归位时焦点同步柔和拉回画面中心
        eff_cx = 0.5 + (cx - 0.5) * env
        eff_cy = 0.5 + (cy - 0.5) * env
        return scale, eff_cx, eff_cy

    return 1.0, 0.5, 0.5


def _eval_cursor(t: float, cursor_samples: List[Tuple[float, float, float]]) -> Optional[Tuple[float, float]]:
    if not cursor_samples:
        return None
    if t <= cursor_samples[0][0]:
        return cursor_samples[0][1], cursor_samples[0][2]
    if t >= cursor_samples[-1][0]:
        return cursor_samples[-1][1], cursor_samples[-1][2]
    times = [s[0] for s in cursor_samples]
    i = bisect.bisect_right(times, t) - 1
    i = max(0, min(i, len(cursor_samples) - 2))
    t0, x0, y0 = cursor_samples[i]
    t1, x1, y1 = cursor_samples[i + 1]
    if t1 <= t0 + 1e-6:
        return x1, y1
    p = (t - t0) / (t1 - t0)
    return x0 + (x1 - x0) * p, y0 + (y1 - y0) * p


def _prepare_card_geometry(
    out_w: int,
    out_h: int,
    src_w: int,
    src_h: int,
    padding_ratio: float = 0.045,
    show_titlebar: bool = True,
) -> Dict:
    """计算圆角窗口卡片在标准画布上的精确位置与尺寸。"""
    pad_x = int(round(out_w * padding_ratio))
    pad_y = int(round(out_h * padding_ratio))
    avail_w = out_w - pad_x * 2
    avail_h = out_h - pad_y * 2
    tb_h = 34 if show_titlebar else 0

    src_aspect = src_w / max(1, src_h)
    # 让源画面完整等比放进卡片内（绝不拉伸变形、绝不裁剪内容）
    content_h = avail_h - tb_h
    content_w = int(round(content_h * src_aspect))
    if content_w > avail_w:
        content_w = avail_w
        content_h = int(round(content_w / src_aspect))

    card_w = content_w
    card_h = content_h + tb_h
    card_x = (out_w - card_w) // 2
    card_y = (out_h - card_h) // 2
    radius = 20 if padding_ratio > 0.005 else 0

    return {
        "card_x": card_x,
        "card_y": card_y,
        "card_w": card_w,
        "card_h": card_h,
        "tb_h": tb_h,
        "content_x": card_x,
        "content_y": card_y + tb_h,
        "content_w": content_w,
        "content_h": content_h,
        "radius": radius,
    }


def _build_static_stage(
    out_w: int,
    out_h: int,
    geo: Dict,
    theme: str,
    window_title: str = "",
) -> Tuple[np.ndarray, np.ndarray]:
    """预渲染背景 + 卡片多层柔和投影 + 圆角遮罩 + macOS 极简顶栏（一次生成全片复用，渲染极快）。"""
    bg_bgr = _make_backdrop(out_w, out_h, theme)
    cx, cy, cw, ch = geo["card_x"], geo["card_y"], geo["card_w"], geo["card_h"]
    r = geo["radius"]
    tb_h = geo["tb_h"]

    # 用 PIL 绘制高质量抗锯齿投影 + 卡片边框 + macOS 标题栏
    stage_pil = Image.fromarray(cv2.cvtColor(bg_bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")

    if r > 0:
        # 双层柔和真实环境阴影
        sh1 = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        d1 = ImageDraw.Draw(sh1)
        d1.rounded_rectangle([cx, cy + 16, cx + cw, cy + ch + 16], radius=r, fill=(15, 23, 42, 62))
        sh1 = sh1.filter(ImageFilter.GaussianBlur(radius=28))

        sh2 = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        d2 = ImageDraw.Draw(sh2)
        d2.rounded_rectangle([cx, cy + 5, cx + cw, cy + ch + 5], radius=r, fill=(15, 23, 42, 34))
        sh2 = sh2.filter(ImageFilter.GaussianBlur(radius=9))

        stage_pil = Image.alpha_composite(stage_pil, sh1)
        stage_pil = Image.alpha_composite(stage_pil, sh2)

    # 顶栏（极简 macOS 窗口条）
    if tb_h > 0:
        bar_img = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        bd = ImageDraw.Draw(bar_img)
        is_dark = theme == "dark_studio"
        bar_bg = (36, 39, 46, 255) if is_dark else (246, 246, 248, 255)
        border_c = (62, 66, 76, 255) if is_dark else (222, 224, 229, 255)
        bd.rounded_rectangle([cx, cy, cx + cw, cy + ch], radius=r, fill=bar_bg)
        # 分隔线
        bd.line([(cx, cy + tb_h - 1), (cx + cw, cy + tb_h - 1)], fill=border_c, width=1)
        # 红黄绿三圆点
        dot_y = cy + tb_h // 2
        dot_colors = [(255, 95, 87, 255), (254, 188, 46, 255), (40, 200, 64, 255)]
        for idx, col in enumerate(dot_colors):
            dx = cx + 22 + idx * 20
            bd.ellipse([dx - 6, dot_y - 6, dx + 6, dot_y + 6], fill=col)
        stage_pil = Image.alpha_composite(stage_pil, bar_img)

    # 圆角内容区 Alpha 遮罩（仅在内容矩形范围内，含底部圆角或四角圆角）
    mask_pil = Image.new("L", (cw, geo["content_h"]), 0)
    md = ImageDraw.Draw(mask_pil)
    if r > 0:
        if tb_h > 0:
            # 顶部直角衔接顶栏，底部圆角
            md.rounded_rectangle([0, -r, cw - 1, geo["content_h"] - 1], radius=r, fill=255)
        else:
            md.rounded_rectangle([0, 0, cw - 1, geo["content_h"] - 1], radius=r, fill=255)
    else:
        md.rectangle([0, 0, cw - 1, geo["content_h"] - 1], fill=255)

    stage_bgr = cv2.cvtColor(np.array(stage_pil.convert("RGB")), cv2.COLOR_RGB2BGR)
    mask_alpha = np.array(mask_pil, dtype=np.float32) / 255.0
    return stage_bgr, mask_alpha


def _trim_idle_timeline(
    events: List[Dict],
    zoom_segments: List[Dict],
    total_duration: float,
    max_idle: float = 1.6,
) -> Tuple[List[Tuple[float, float]], float]:
    """检测无操作的漫长等待段，返回 [(out_t_start, src_t_start, length), ...] 映射表与裁剪后总时长。"""
    active_times = sorted(
        [float(e["t"]) for e in events if e.get("type") in ("click", "dblclick", "key", "scroll", "move_end", "zoom")]
    )
    if not active_times or total_duration <= max_idle + 1.0:
        return [(0.0, 0.0, total_duration)], total_duration

    # 收集保留区间
    keep_intervals: List[Tuple[float, float]] = [(0.0, min(total_duration, 0.55))]
    for t in active_times:
        keep_intervals.append((max(0.0, t - 0.55), min(total_duration, t + 0.75)))
    for seg in zoom_segments:
        keep_intervals.append((max(0.0, seg["t_start"] - 0.25), min(total_duration, seg["t_end"] + 0.65)))
    keep_intervals.append((max(0.0, total_duration - 0.65), total_duration))

    keep_intervals.sort()
    merged: List[List[float]] = []
    for a, b in keep_intervals:
        if not merged or a > merged[-1][1] + max_idle:
            merged.append([a, b])
        else:
            merged[-1][1] = max(merged[-1][1], b)

    mapping: List[Tuple[float, float, float]] = []
    out_cursor = 0.0
    for a, b in merged:
        dur = max(0.0, b - a)
        if dur > 0.02:
            mapping.append((out_cursor, a, dur))
            out_cursor += dur
    return mapping, out_cursor


def _remap_events_and_zooms(
    events: List[Dict],
    zoom_segments: List[Dict],
    mapping: List[Tuple[float, float, float]],
) -> Tuple[List[Dict], List[Dict]]:
    def map_t(src_t: float) -> Optional[float]:
        for out_s, src_s, dur in mapping:
            if src_s - 0.01 <= src_t <= src_s + dur + 0.01:
                return out_s + max(0.0, min(dur, src_t - src_s))
        return None

    new_events: List[Dict] = []
    for ev in events:
        nt = map_t(float(ev["t"]))
        if nt is not None:
            copy_ev = dict(ev)
            copy_ev["t"] = nt
            if "t_end" in copy_ev:
                nt2 = map_t(float(copy_ev["t_end"]))
                copy_ev["t_end"] = nt2 if nt2 is not None else nt + 1.0
            new_events.append(copy_ev)

    new_zooms: List[Dict] = []
    for seg in zoom_segments:
        nt0 = map_t(float(seg["t_start"]))
        nt1 = map_t(float(seg["t_end"]))
        if nt0 is not None and nt1 is not None and nt1 > nt0:
            nseg = dict(seg)
            nseg["t_start"] = nt0
            nseg["t_end"] = nt1
            nkfs = []
            for kf in seg["keyframes"]:
                kt = map_t(float(kf["t"]))
                if kt is not None:
                    nkf = dict(kf)
                    nkf["t"] = kt
                    nkfs.append(nkf)
            if nkfs:
                nseg["keyframes"] = nkfs
                new_zooms.append(nseg)

    return new_events, new_zooms


def compose_polished_video(
    frame_provider: Callable[[float], np.ndarray],
    src_size: Tuple[int, int],
    events: List[Dict],
    total_duration: float,
    output_mp4: Path,
    sfx_dir: Path,
    aspect: str = "4:3",
    fps: int = 30,
    theme: str = "editorial",
    padding_ratio: float = 0.045,
    show_titlebar: bool = True,
    cursor_size: int = 52,
    auto_zoom: bool = True,
    click_zoom: float = 1.70,
    type_zoom: float = 1.85,
    trim_idle: bool = True,
    enable_sfx: bool = True,
    sfx_volume: float = 0.85,
    accent_color_bgr: Tuple[int, int, int] = (235, 99, 37),
) -> Dict:
    """核心精装合成管线：单通高分辨率缩放 + 大光标 + 水波纹 + 圆角演播室底板 + 拟真键鼠音效。"""
    out_w, out_h = ASPECT_PRESETS.get(aspect, (1920, 1440))
    src_w, src_h = src_size

    # 构建缩放区间
    zoom_segments = build_zoom_segments(
        events,
        total_duration,
        default_click_zoom=click_zoom,
        default_type_zoom=type_zoom,
        auto_zoom=auto_zoom,
    )

    # 可选裁剪无意义漫长等待
    if trim_idle:
        mapping, out_duration = _trim_idle_timeline(events, zoom_segments, total_duration)
    else:
        mapping, out_duration = [(0.0, 0.0, total_duration)], total_duration

    mapped_events, mapped_zooms = _remap_events_and_zooms(events, zoom_segments, mapping)

    # 整理光标采样轨迹与点击事件
    cursor_samples: List[Tuple[float, float, float]] = sorted(
        [(float(e["t"]), float(e["x"]), float(e["y"])) for e in mapped_events if "x" in e and "y" in e],
        key=lambda item: item[0],
    )
    click_events = [e for e in mapped_events if e.get("type") in ("click", "dblclick")]

    # 预渲染静态演播室底板与圆角遮罩
    geo = _prepare_card_geometry(out_w, out_h, src_w, src_h, padding_ratio=padding_ratio, show_titlebar=show_titlebar)
    stage_bgr, card_mask = _build_static_stage(out_w, out_h, geo, theme=theme)
    mask3 = card_mask[:, :, None]

    # 预渲染高精大光标（含不同缩放尺寸缓存，防止逐帧重算）
    cursor_rgba_base, hotspot_base = _create_cursor_rgba(cursor_size)
    cursor_pressed_rgba = cv2.resize(
        cursor_rgba_base,
        (int(round(cursor_rgba_base.shape[1] * 0.86)), int(round(cursor_rgba_base.shape[0] * 0.86))),
        interpolation=cv2.INTER_AREA,
    )
    hotspot_pressed = (int(round(hotspot_base[0] * 0.86)), int(round(hotspot_base[1] * 0.86)))

    # 合成音效轨
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="auto_rec_sfx_") as tmpdir:
        wav_path = Path(tmpdir) / "sfx_mix.wav"
        if enable_sfx:
            render_sfx_track(
                mapped_events,
                mapped_zooms,
                out_duration,
                wav_path,
                sfx_dir=sfx_dir,
                volume=sfx_volume,
                enable_whoosh=True,
            )

        # 启动 FFmpeg 实时编码管道（rawvideo BGR -> H.264 High CRF 17 + AAC 192k）
        cmd = [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "rawvideo",
            "-vcodec",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{out_w}x{out_h}",
            "-r",
            str(fps),
            "-i",
            "-",
        ]
        if enable_sfx and wav_path.exists():
            cmd += ["-i", str(wav_path), "-c:a", "aac", "-b:a", "192k", "-shortest"]
        cmd += [
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]

        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        assert proc.stdin is not None

        n_frames = max(1, int(round(out_duration * fps)))
        cx0, cy0 = geo["content_x"], geo["content_y"]
        cw, ch = geo["content_w"], geo["content_h"]

        # 为避免每帧重复计算整幅背景，先构建完整卡片画布再做高清晰度缩放
        # 当 scale > 1.02 时，直接从高分辨率源图做精确 ROI 采样，保证 2x 放大依然如 Retina 般锐利！
        def out_t_to_src_t(out_t: float) -> float:
            for out_s, src_s, dur in mapping:
                if out_t <= out_s + dur + 1e-6:
                    return src_s + max(0.0, min(dur, out_t - out_s))
            return mapping[-1][1] + mapping[-1][2]

        last_src_id = -1
        cached_card_content: Optional[np.ndarray] = None
        last_src_frame: Optional[np.ndarray] = None

        for fi in range(n_frames):
            out_t = fi / fps
            src_t = out_t_to_src_t(out_t)
            src_frame = frame_provider(src_t)

            scale, focus_nx, focus_ny = _eval_camera(out_t, mapped_zooms)

            # 焦点在标准画布上的坐标
            focus_canvas_x = cx0 + focus_nx * cw
            focus_canvas_y = cy0 + focus_ny * ch

            # 虚拟相机在标准画布上的视口范围（夹紧到画布内，绝不露黑边）
            view_w = out_w / scale
            view_h = out_h / scale
            vx0 = max(0.0, min(out_w - view_w, focus_canvas_x - view_w / 2.0))
            vy0 = max(0.0, min(out_h - view_h, focus_canvas_y - view_h / 2.0))

            if scale <= 1.005:
                # 1.0x 全景：直接贴入卡片
                if id(src_frame) != last_src_id or cached_card_content is None:
                    cached_card_content = cv2.resize(src_frame, (cw, ch), interpolation=cv2.INTER_AREA)
                    last_src_id = id(src_frame)
                frame = stage_bgr.copy()
                roi = frame[cy0 : cy0 + ch, cx0 : cx0 + cw]
                frame[cy0 : cy0 + ch, cx0 : cx0 + cw] = (
                    cached_card_content.astype(np.float32) * mask3 + roi.astype(np.float32) * (1.0 - mask3)
                ).astype(np.uint8)
            else:
                # 放大状态：先裁剪背景演播室层，再直接从 2x Retina 原图精确映射内容区 -> 零二次模糊！
                # 1) 背景缩放层
                bg_x0 = int(math.floor(vx0))
                bg_y0 = int(math.floor(vy0))
                bg_x1 = min(out_w, int(math.ceil(vx0 + view_w)))
                bg_y1 = min(out_h, int(math.ceil(vy0 + view_h)))
                bg_crop = stage_bgr[bg_y0:bg_y1, bg_x0:bg_x1]
                frame = cv2.resize(bg_crop, (out_w, out_h), interpolation=cv2.INTER_LINEAR)

                # 2) 计算内容区卡片在输出画布中的可见投影矩形
                vis_cx0 = max(float(cx0), vx0)
                vis_cy0 = max(float(cy0), vy0)
                vis_cx1 = min(float(cx0 + cw), vx0 + view_w)
                vis_cy1 = min(float(cy0 + ch), vy0 + view_h)

                if vis_cx1 > vis_cx0 + 1.0 and vis_cy1 > vis_cy0 + 1.0:
                    # 对应到输出帧像素坐标
                    ox0 = max(0, int(round((vis_cx0 - vx0) * scale)))
                    oy0 = max(0, int(round((vis_cy0 - vy0) * scale)))
                    ox1 = min(out_w, int(round((vis_cx1 - vx0) * scale)))
                    oy1 = min(out_h, int(round((vis_cy1 - vy0) * scale)))

                    if ox1 > ox0 and oy1 > oy0:
                        # 直接从高分 Retina 源图切取精确子区域！
                        u0 = (vis_cx0 - cx0) / cw
                        v0 = (vis_cy0 - cy0) / ch
                        u1 = (vis_cx1 - cx0) / cw
                        v1 = (vis_cy1 - cy0) / ch

                        sx0 = max(0, int(round(u0 * src_w)))
                        sy0 = max(0, int(round(v0 * src_h)))
                        sx1 = min(src_w, max(sx0 + 1, int(round(u1 * src_w))))
                        sy1 = min(src_h, max(sy0 + 1, int(round(v1 * src_h))))

                        src_patch = src_frame[sy0:sy1, sx0:sx1]
                        interp = cv2.INTER_AREA if (sx1 - sx0) >= (ox1 - ox0) else cv2.INTER_CUBIC
                        sharp_patch = cv2.resize(src_patch, (ox1 - ox0, oy1 - oy0), interpolation=interp)

                        # 对应缩放圆角遮罩（边缘圆角同样保持抗锯齿）
                        mx0 = max(0, int(round(vis_cx0 - cx0)))
                        my0 = max(0, int(round(vis_cy0 - cy0)))
                        mx1 = min(cw, max(mx0 + 1, int(round(vis_cx1 - cx0))))
                        my1 = min(ch, max(my0 + 1, int(round(vis_cy1 - cy0))))
                        m_patch = cv2.resize(card_mask[my0:my1, mx0:mx1], (ox1 - ox0, oy1 - oy0), interpolation=cv2.INTER_LINEAR)[:, :, None]

                        dst_roi = frame[oy0:oy1, ox0:ox1]
                        frame[oy0:oy1, ox0:ox1] = (
                            sharp_patch.astype(np.float32) * m_patch + dst_roi.astype(np.float32) * (1.0 - m_patch)
                        ).astype(np.uint8)

            # 3) 绘制点击水波纹（在输出坐标空间，矢量锐利）
            is_clicking = False
            for cev in click_events:
                dt = out_t - float(cev["t"])
                if 0.0 <= dt <= 0.11:
                    is_clicking = True
                if 0.0 <= dt <= 0.42:
                    rx_canvas = cx0 + float(cev["x"]) * cw
                    ry_canvas = cy0 + float(cev["y"]) * ch
                    rx_out = (rx_canvas - vx0) * scale
                    ry_out = (ry_canvas - vy0) * scale
                    _draw_click_ripple(frame, rx_out, ry_out, dt / 0.42, accent_bgr=accent_color_bgr)
                if cev.get("type") == "dblclick":
                    dt2 = out_t - (float(cev["t"]) + 0.11)
                    if 0.0 <= dt2 <= 0.10:
                        is_clicking = True
                    if 0.0 <= dt2 <= 0.42:
                        rx_canvas = cx0 + float(cev["x"]) * cw
                        ry_canvas = cy0 + float(cev["y"]) * ch
                        rx_out = (rx_canvas - vx0) * scale
                        ry_out = (ry_canvas - vy0) * scale
                        _draw_click_ripple(frame, rx_out, ry_out, dt2 / 0.42, accent_bgr=accent_color_bgr)

            # 4) 绘制超大高精定制光标（自带点击按压回弹手感）
            cur_pos = _eval_cursor(out_t, cursor_samples)
            if cur_pos is not None:
                cur_canvas_x = cx0 + cur_pos[0] * cw
                cur_canvas_y = cy0 + cur_pos[1] * ch
                cur_out_x = int(round((cur_canvas_x - vx0) * scale))
                cur_out_y = int(round((cur_canvas_y - vy0) * scale))
                cur_img = cursor_pressed_rgba if is_clicking else cursor_rgba_base
                hs = hotspot_pressed if is_clicking else hotspot_base
                _alpha_blit(frame, cur_img, cur_out_x - hs[0], cur_out_y - hs[1])

            proc.stdin.write(frame.tobytes())

        proc.stdin.close()
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"FFmpeg 编码失败，退出码: {ret}")

    return {
        "output_mp4": str(output_mp4),
        "width": out_w,
        "height": out_h,
        "fps": fps,
        "duration_sec": round(out_duration, 2),
        "zoom_segments": len(mapped_zooms),
        "events_count": len(mapped_events),
    }


def polish_existing_video(
    raw_video_path: Path,
    events: List[Dict],
    output_mp4: Path,
    sfx_dir: Path,
    **kwargs,
) -> Dict:
    """对任意已有的原始录屏 MP4/MOV + 事件列表执行 Screen Studio 级精装渲染。"""
    cap = cv2.VideoCapture(str(raw_video_path))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开原始视频: {raw_video_path}")
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    src_fps = float(cap.get(cv2.CAP_PROP_FPS)) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    total_duration = total_frames / src_fps

    state = {"idx": -1, "frame": np.zeros((src_h, src_w, 3), dtype=np.uint8)}

    def provider(src_t: float) -> np.ndarray:
        target_idx = max(0, min(total_frames - 1, int(round(src_t * src_fps))))
        if target_idx == state["idx"]:
            return state["frame"]
        if target_idx != state["idx"] + 1:
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
        ok, frm = cap.read()
        if ok and frm is not None:
            state["idx"] = target_idx
            state["frame"] = frm
        return state["frame"]

    try:
        return compose_polished_video(
            frame_provider=provider,
            src_size=(src_w, src_h),
            events=events,
            total_duration=total_duration,
            output_mp4=output_mp4,
            sfx_dir=sfx_dir,
            **kwargs,
        )
    finally:
        cap.release()
