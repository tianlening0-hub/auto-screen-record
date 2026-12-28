from __future__ import annotations

import os
import wave
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
from scipy.signal import butter, filtfilt, lfilter

SAMPLE_RATE = 48000


def _bandpass(sig: np.ndarray, low: float, high: float, sr: int = SAMPLE_RATE, order: int = 2) -> np.ndarray:
    nyq = 0.5 * sr
    b, a = butter(order, [max(low / nyq, 0.001), min(high / nyq, 0.99)], btype="band")
    return lfilter(b, a, sig)


def _lowpass(sig: np.ndarray, cutoff: float, sr: int = SAMPLE_RATE, order: int = 2) -> np.ndarray:
    nyq = 0.5 * sr
    b, a = butter(order, min(cutoff / nyq, 0.99), btype="low")
    return lfilter(b, a, sig)


def _highpass(sig: np.ndarray, cutoff: float, sr: int = SAMPLE_RATE, order: int = 2) -> np.ndarray:
    nyq = 0.5 * sr
    b, a = butter(order, max(cutoff / nyq, 0.001), btype="high")
    return lfilter(b, a, sig)


def _save_wav(path: Path, mono_or_stereo: np.ndarray, sr: int = SAMPLE_RATE) -> None:
    arr = np.clip(mono_or_stereo, -0.98, 0.98)
    pcm = (arr * 32767.0).astype(np.int16)
    n_channels = 1 if pcm.ndim == 1 else pcm.shape[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(n_channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _load_wav(path: Path, target_sr: int = SAMPLE_RATE) -> Optional[np.ndarray]:
    if not path.exists():
        return None
    with wave.open(str(path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sw != 2:
        return None
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    if sr != target_sr and len(data) > 0:
        new_len = max(1, int(round(len(data) * target_sr / sr)))
        x_old = np.linspace(0, 1, len(data), endpoint=False)
        x_new = np.linspace(0, 1, new_len, endpoint=False)
        data = np.interp(x_new, x_old, data).astype(np.float32)
    return data


def _synth_mouse_click(rng: np.random.Generator, pitch_scale: float = 1.0) -> np.ndarray:
    """合成真实微动鼠标按下 + 55ms后回弹声，清脆不刺耳。"""
    sr = SAMPLE_RATE
    total_len = int(0.11 * sr)
    out = np.zeros(total_len, dtype=np.float32)

    # 1) 按下微动：3ms 脆响 + 10ms 塑料壳体微共鸣
    n_down = int(0.028 * sr)
    t = np.arange(n_down) / sr
    noise = rng.standard_normal(n_down).astype(np.float32)
    snap = _bandpass(noise, 1800 * pitch_scale, 5200 * pitch_scale, sr, order=2)
    snap *= np.exp(-t / 0.0022)
    body = np.sin(2 * np.pi * (980 * pitch_scale) * t) * np.exp(-t / 0.0045)
    low = np.sin(2 * np.pi * (320 * pitch_scale) * t) * np.exp(-t / 0.006)
    down = (snap * 1.15 + body * 0.28 + low * 0.16)
    down = _highpass(down, 140, sr)
    out[:n_down] += down

    # 2) 回弹微动：55ms 后略高略轻
    offset = int((0.052 + rng.uniform(-0.005, 0.006)) * sr)
    n_up = int(0.022 * sr)
    t2 = np.arange(n_up) / sr
    noise2 = rng.standard_normal(n_up).astype(np.float32)
    snap2 = _bandpass(noise2, 2400 * pitch_scale, 6000 * pitch_scale, sr, order=2)
    snap2 *= np.exp(-t2 / 0.0018)
    body2 = np.sin(2 * np.pi * (1280 * pitch_scale) * t2) * np.exp(-t2 / 0.0032)
    up = (snap2 * 0.65 + body2 * 0.16)
    end = min(total_len, offset + n_up)
    out[offset:end] += up[: end - offset]

    peak = float(np.max(np.abs(out)) + 1e-6)
    return (out / peak * 0.72).astype(np.float32)


def _synth_keystroke(rng: np.random.Generator, variant: str = "normal", pitch_scale: float = 1.0) -> np.ndarray:
    """合成温润 PBT 机械键盘 Thock 敲击声（支持普通键 / 空格键 / 回车键差异化）。"""
    sr = SAMPLE_RATE
    n = int(0.065 * sr)
    t = np.arange(n) / sr
    noise = rng.standard_normal(n).astype(np.float32)

    if variant == "space":
        f_thock, f_mid, decay_thock, gain = 235.0, 1150.0, 0.015, 0.82
    elif variant == "enter":
        f_thock, f_mid, decay_thock, gain = 275.0, 1450.0, 0.013, 0.85
    else:
        f_thock, f_mid, decay_thock, gain = 360.0, 1850.0, 0.010, 0.68

    # 触底高瞬态（短促清晰）
    tick = _bandpass(noise, 1400 * pitch_scale, 4200 * pitch_scale, sr, order=2)
    tick *= np.exp(-t / 0.0024)

    # 键帽腔体“麻将音”共鸣（低频不轰耳）
    thock_noise = _bandpass(noise, f_thock * 0.65 * pitch_scale, f_thock * 1.9 * pitch_scale, sr, order=2)
    thock_noise *= np.exp(-t / decay_thock)
    thock_tone = np.sin(2 * np.pi * (f_thock * pitch_scale) * t * (1.0 - 0.18 * np.minimum(t / 0.015, 1.0)))
    thock_tone *= np.exp(-t / (decay_thock * 0.85))

    # 中频塑料撞击感
    mid = _bandpass(noise, f_mid * 0.7 * pitch_scale, f_mid * 1.4 * pitch_scale, sr, order=2)
    mid *= np.exp(-t / 0.0045)

    sig = tick * 0.70 + thock_noise * 1.15 + thock_tone * 0.36 + mid * 0.45
    sig = _highpass(sig, 110, sr)
    sig = _lowpass(sig, 6800, sr)

    peak = float(np.max(np.abs(sig)) + 1e-6)
    return (sig / peak * gain).astype(np.float32)


def _synth_whoosh(rng: np.random.Generator, direction: str = "in", duration: float = 0.28) -> np.ndarray:
    """极轻柔的镜头推近/拉远空气微动声，绝不抢人声。"""
    sr = SAMPLE_RATE
    n = int(duration * sr)
    t = np.linspace(0.0, 1.0, n, dtype=np.float32)
    noise = rng.standard_normal(n).astype(np.float32)
    # 丝滑钟形包络
    env = np.sin(np.pi * t) ** 2.0
    if direction == "in":
        base = _bandpass(noise, 260, 1250, sr, order=2)
        air = _bandpass(noise, 700, 2200, sr, order=2) * (t ** 1.2)
    else:
        base = _bandpass(noise, 220, 1050, sr, order=2)
        air = _bandpass(noise, 600, 1800, sr, order=2) * ((1.0 - t) ** 1.2)
    sig = (base * 0.7 + air * 0.5) * env
    peak = float(np.max(np.abs(sig)) + 1e-6)
    return (sig / peak * 0.16).astype(np.float32)


def _synth_scroll_tick(rng: np.random.Generator) -> np.ndarray:
    """极轻滚轮刻度声。"""
    sr = SAMPLE_RATE
    n = int(0.02 * sr)
    t = np.arange(n) / sr
    noise = rng.standard_normal(n).astype(np.float32)
    sig = _bandpass(noise, 800, 2200, sr, order=2) * np.exp(-t / 0.0025)
    peak = float(np.max(np.abs(sig)) + 1e-6)
    return (sig / peak * 0.22).astype(np.float32)


def ensure_default_sfx_pack(sfx_dir: Path) -> None:
    """若 sfx/ 目录下还没有预设音效 WAV，则生成一套高品质拟真样本。用户可随时替换同名 WAV。"""
    sfx_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20261228)
    presets = {
        "mouse_click.wav": lambda: _synth_mouse_click(rng, 1.0),
        "key_1.wav": lambda: _synth_keystroke(rng, "normal", 0.96),
        "key_2.wav": lambda: _synth_keystroke(rng, "normal", 1.00),
        "key_3.wav": lambda: _synth_keystroke(rng, "normal", 1.05),
        "key_space.wav": lambda: _synth_keystroke(rng, "space", 0.98),
        "key_enter.wav": lambda: _synth_keystroke(rng, "enter", 1.00),
        "zoom_in.wav": lambda: _synth_whoosh(rng, "in", 0.28),
        "zoom_out.wav": lambda: _synth_whoosh(rng, "out", 0.30),
        "scroll_tick.wav": lambda: _synth_scroll_tick(rng),
    }
    for name, fn in presets.items():
        p = sfx_dir / name
        if not p.exists():
            _save_wav(p, fn())


def _pitch_shift_fast(sig: np.ndarray, factor: float) -> np.ndarray:
    if abs(factor - 1.0) < 0.005 or len(sig) < 8:
        return sig
    new_len = max(4, int(round(len(sig) / factor)))
    x_old = np.linspace(0.0, 1.0, len(sig), endpoint=False)
    x_new = np.linspace(0.0, 1.0, new_len, endpoint=False)
    return np.interp(x_new, x_old, sig).astype(np.float32)


def render_sfx_track(
    events: List[Dict],
    zoom_segments: List[Dict],
    total_duration: float,
    output_wav: Path,
    sfx_dir: Path,
    volume: float = 0.85,
    enable_whoosh: bool = True,
) -> Path:
    """根据事件时间线与缩放区间，渲染立体声高精度音效轨道（48kHz 16-bit WAV）。"""
    ensure_default_sfx_pack(sfx_dir)
    rng = np.random.default_rng(42)

    sr = SAMPLE_RATE
    total_samples = max(sr, int(round((total_duration + 0.2) * sr)))
    stereo = np.zeros((total_samples, 2), dtype=np.float32)

    # 加载样本（支持用户放自己的真实 WAV 覆盖）
    click_wav = _load_wav(sfx_dir / "mouse_click.wav")
    key_wavs = [
        w
        for w in [
            _load_wav(sfx_dir / "key_1.wav"),
            _load_wav(sfx_dir / "key_2.wav"),
            _load_wav(sfx_dir / "key_3.wav"),
        ]
        if w is not None
    ]
    space_wav = _load_wav(sfx_dir / "key_space.wav")
    enter_wav = _load_wav(sfx_dir / "key_enter.wav")
    zoom_in_wav = _load_wav(sfx_dir / "zoom_in.wav")
    zoom_out_wav = _load_wav(sfx_dir / "zoom_out.wav")
    scroll_wav = _load_wav(sfx_dir / "scroll_tick.wav")

    def mix_at(t_sec: float, sig: Optional[np.ndarray], gain: float = 1.0, pan: float = 0.0) -> None:
        if sig is None or t_sec < 0 or t_sec >= total_duration:
            return
        idx = int(round(t_sec * sr))
        end = min(total_samples, idx + len(sig))
        if end <= idx:
            return
        chunk = sig[: end - idx] * gain * volume
        # 温和立体声声像（pan in [-0.35, 0.35]）
        p = float(np.clip(pan, -0.4, 0.4))
        left_g = np.sqrt(0.5 * (1.0 - p)) * 1.414
        right_g = np.sqrt(0.5 * (1.0 + p)) * 1.414
        stereo[idx:end, 0] += chunk * left_g
        stereo[idx:end, 1] += chunk * right_g

    last_scroll_t = -1.0
    for ev in events:
        etype = ev.get("type")
        t = float(ev.get("t", -1))
        x_norm = float(ev.get("x", 0.5))
        pan = (x_norm - 0.5) * 0.45  # 跟随画面左右轻微声像

        if etype in ("click", "dblclick"):
            if click_wav is not None:
                s = _pitch_shift_fast(click_wav, float(rng.uniform(0.96, 1.05)))
                mix_at(t, s, gain=float(rng.uniform(0.85, 1.0)), pan=pan)
                if etype == "dblclick":
                    s2 = _pitch_shift_fast(click_wav, float(rng.uniform(1.00, 1.08)))
                    mix_at(t + 0.11, s2, gain=0.9, pan=pan)
        elif etype == "key":
            ch = str(ev.get("key", ""))
            if ch in (" ", "Space"):
                base = space_wav if space_wav is not None else (key_wavs[0] if key_wavs else None)
                gain = float(rng.uniform(0.72, 0.85))
            elif ch in ("\n", "Enter", "Return"):
                base = enter_wav if enter_wav is not None else (key_wavs[0] if key_wavs else None)
                gain = float(rng.uniform(0.82, 0.96))
            else:
                base = key_wavs[int(rng.integers(0, len(key_wavs)))] if key_wavs else None
                gain = float(rng.uniform(0.58, 0.78))
            if base is not None:
                s = _pitch_shift_fast(base, float(rng.uniform(0.94, 1.07)))
                mix_at(t, s, gain=gain, pan=pan * 0.5)
        elif etype == "scroll":
            if t - last_scroll_t > 0.11 and scroll_wav is not None:
                s = _pitch_shift_fast(scroll_wav, float(rng.uniform(0.92, 1.08)))
                mix_at(t, s, gain=0.32, pan=pan * 0.3)
                last_scroll_t = t

    if enable_whoosh:
        for seg in zoom_segments:
            t_in = float(seg.get("t_start", 0))
            t_out = float(seg.get("t_end", 0))
            scale = float(seg.get("scale", 1.0))
            if scale >= 1.25:
                mix_at(max(0.0, t_in - 0.05), zoom_in_wav, gain=0.55, pan=0.0)
                if t_out < total_duration - 0.15:
                    mix_at(max(0.0, t_out - 0.08), zoom_out_wav, gain=0.45, pan=0.0)

    # 软限幅防爆音（严守温和听感，不压扁动态）
    peak = float(np.max(np.abs(stereo)))
    if peak > 0.88:
        stereo = np.tanh(stereo / peak * 1.15) * 0.85

    _save_wav(output_wav, stereo, sr=sr)
    return output_wav
