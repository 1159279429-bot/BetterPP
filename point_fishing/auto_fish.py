#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""星布谷地 · 固定点位自动钓鱼（使用现有 fish_shadow_yolo11n 模型）

流程：
  1. 实时截取游戏窗口（1920x1200 参考分辨率，其它尺寸自动缩放）。
  2. YOLO 找鱼影；人物固定看作位于游戏窗口画面正中央（不再做人识别），
     多条鱼时按“离画面中心由近到远”排序（同距取置信度高）。
  3. 先沿同一方向转动视角，让目标鱼出现在人物正前方（屏幕上方）；视角转到位后，点按一下 W 键完成转向。
  4. 长按左键，拖动鱼钩落点，直到鱼钩圈对准鱼并显示“范围有鱼”（白色实线圈），松开抛竿。
  5. 等待咬钩最多 60 秒；咬钩后按住左键 4 秒收竿（沿用 BetterPP 的逻辑）。
  6. 找鱼时始终朝同一方向旋转；连续转满 360° 仍未发现鱼影，会自动停止任务。
  7. 重复，直到 F12 急停、转满 360° 无鱼影，或达到 --minutes/--once 限制。

运行环境：优先读取同目录 python_path.txt，否则使用 %LOCALAPPDATA%\\AutoFish\\python313\\Scripts\\python.exe
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import json
import math
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import mss
import numpy as np
import pydirectinput

ROOT = Path(__file__).resolve().parent
REF_W, REF_H = 1920, 1200

DEFAULT_CONFIG: dict = {
    "model": "fish_shadow_yolo11n.pt",
    "infer": {
        # 2.0：鱼影检测改为后台低频 ONNX 推理 + ROI 裁剪，不再在瞄准循环里反复跑 YOLO。
        "imgsz": 1280,
        "night_imgsz": 1280,
        "conf": 0.35,
        "night_conf": 0.30,
        "iou": 0.5,
        "device": "0",
        "max_det": 30,
        "interval": 0.5,
        "onnx_model": "fish_shadow_yolo11n.onnx",
        "use_onnx": True,
        "threads": 2,
    },
    "fish": {
        "roi": [150, 80, 1780, 1120],
        "ui_exclude": [
            [0, 0, 360, 220],
            [0, 1040, 330, 1200],
            [1600, 1000, 1920, 1200],
        ],
        "min_box": 10,
        "max_box": 420,
    },
    "night_fallback": {
        # YOLO（白天全屏训练）在夜景/深蓝水面可能 0 检出；
        # 仅在偏暗画面且 YOLO 没鱼时，用旧版夜景轮廓算法补充候选。
        "enabled": True,
        "probe_roi": [300, 200, 1700, 1000],
        "max_median_v": 110,
        "min_mean_hue": 72,
        "roi": [230, 170, 1690, 870],
        "sat_thresholds": [215, 225, 235, 245],
        "val_max": 150,
        "min_area": 300,
        "max_area": 9000,
        "min_aspect": 0.4,
        "max_aspect": 2.6,
        "min_fill": 0.22,
        "min_sat": 210,
        "max_mean_val": 100,
        "min_contrast": 5,
        "max_candidates": 8,
        "min_score": 80,
    },
    "character": {
        # 人物固定位于“游戏窗口客户区画面”的正中央，运行时不再做人物识别。
        # 注意：这是采集帧坐标（1920x1200），不是物理显示器的屏幕坐标。
        "fixed_w": 180,
        "fixed_h": 300,
        "front_y_limit": 696,
    },
    "window": {
        "keywords": ["星布谷地", "Petit Planet", "PetitPlanet"],
        "process_names": ["PetitPlanet.exe"],
    },
    "capture": {
        # 单抓帧线程：只保留一个最新帧槽位，瞄准/白圈/咬钩都读同一份最新帧。
        "fps": 30,
        "use_wgc": True,
    },
    "turn": {
        "tolerance_px": 28,
        "tap_w_seconds": 0.08,
    },
    "aim": {
        "tolerance_px": 30,
        "max_steps": 18,
        "step_wait": 0.11,
        "release_poll": 0.14,
        "max_step_px": 280,
        "mouse_duration": 0.08,
        "window_half": 160,
        "solid_coverage": 0.82,
        "ring_ratio_min": 0.35,
        "ring_ratio_max": 2.0,
        "ring_band_frac_min": 0.35,
        "ring_inner_fill_max": 0.30,
        "max_none_waits": 18,
        "aim_ui_zones": [
            [0, 0, 360, 220],
            [0, 1040, 330, 1200],
            [1600, 1000, 1920, 1200],
            [600, 0, 900, 110],
            [900, 0, 1920, 140],
        ],
        "min_white": 150,
        "pink_min": 250,
        "settle_retries": 4,
        "settle_poll": 0.12,
        "fallback_ring_window": 520,
        "hook_templates": ["templates/hook_icon_a.png", "templates/hook_icon_b.png"],
        "star_template": "templates/star_icon.png",
        "hook_scales": [0.8, 0.9, 1.0, 1.1, 1.2],
        "star_scales": [0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4],
        "hook_threshold": 0.75,
        "star_threshold": 0.72,
        "icon_search_half": 140,
    },
    "cast": {
        "bite_timeout": 60.0,
        "bite_scan": 0.04,
        # 河鱼不需要红线/断线确认；原“按住左键 4 秒”改为点按左键收竿。
        "reel_mode": "tap",
        "reel_tap_hold": 0.08,
        "after_cast": 0.4,
        "after_catch": 1.2,
        "cast_verify": 0.12,
        "cast_verify_retries": 2,
        "timeout_reel_click": True,
        "timeout_reel_hold": 0.12,
        "timeout_reel_wait": 1.0,
        "stall_limit": 4,
    },
    "bite": {
        "template": "bite_hook.png",
        "threshold": 0.80,
        "scales": [0.72, 0.75, 0.78],
        "roi": [200, 80, 1720, 1120],
    },
    "scan": {
        "direction": 1,
        "mouse_dx": 100,
        "full_turn_px": 5040,
        "max_turn_px": 6300.0,
        "fine_mouse_dx": 25,
        "fine_zone_px": 260,
        "duration": 0.0,
        "settle": 0.12,
        "detect_wait": 0.85,
    },
    "blacklist": {"seconds": 12.0, "radius_px": 110},
    "input": {"mouse_steps": 1, "move_duration": 0.0},
    "runtime": {
        "default_minutes": 0,
        "minimize_console": True,
        "focus_retries": 3,
    },
    "state_file": "auto_fish_state.json",
    "log_dir": "auto_fish_logs",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: Path) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            cfg = deep_merge(cfg, json.load(fh))
    return cfg


def imread_unicode(path: str | Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"读不到图片：{path}")
    return img


def imwrite_unicode(path: str | Path, img: np.ndarray, quality: int = 90) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix or ".jpg"
    if ext.lower() in (".jpg", ".jpeg"):
        ok, buf = cv2.imencode(ext, img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    else:
        ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise RuntimeError(f"图片编码失败：{path}")
    buf.tofile(str(path))


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Logger:
    def __init__(self, log_dir: Path, filename: str):
        self.log_dir = log_dir
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.path = log_dir / filename
        self._fh = self.path.open("a", encoding="utf-8")

    def __call__(self, message: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        try:
            print(line, flush=True)
        except Exception:
            pass
        try:
            self._fh.write(f"{now_text()} {message}\n")
            self._fh.flush()
        except Exception:
            pass

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass


def _enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 窗口与截图
# ---------------------------------------------------------------------------
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
advapi32 = ctypes.windll.advapi32
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
advapi32.OpenProcessToken.restype = wintypes.BOOL
advapi32.GetTokenInformation.argtypes = [
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)
]
advapi32.GetTokenInformation.restype = wintypes.BOOL
advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)


def process_integrity_rid(pid: int) -> int | None:
    """返回进程完整性级别 RID（Medium=0x2000，High=0x3000）；查不到返回 None。"""
    handle = None
    try:
        handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        token = wintypes.HANDLE()
        try:
            if not advapi32.OpenProcessToken(handle, 8, ctypes.byref(token)):
                return None
            size = wintypes.DWORD(0)
            advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
            if size.value == 0:
                return None
            buf = ctypes.create_string_buffer(size.value)
            if not advapi32.GetTokenInformation(
                token, 25, buf, size, ctypes.byref(size)
            ):
                return None
            sid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            count = advapi32.GetSidSubAuthorityCount(ctypes.c_void_p(sid))
            if not count:
                return None
            sub = advapi32.GetSidSubAuthority(
                ctypes.c_void_p(sid), int(count.contents.value - 1)
            )
            return int(ctypes.cast(sub, ctypes.POINTER(wintypes.DWORD)).contents.value)
        finally:
            if token:
                kernel32.CloseHandle(token)
    except Exception:
        return None
    finally:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


class CaptureError(RuntimeError):
    pass


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    client_left: int
    client_top: int
    client_width: int
    client_height: int
    minimized: bool = False


def _window_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _client_rect(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    point = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(point))
    return point.x, point.y, rect.right, rect.bottom


def _process_name(hwnd: int) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == 0:
        return ""
    handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(handle)


def find_windows(keywords: list[str], process_names: list[str]) -> list[WindowInfo]:
    keys = [k.strip().lower() for k in keywords if k and k.strip()]
    procs = [p.strip().lower() for p in process_names if p and p.strip()]
    found: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        title = _window_text(hwnd)
        if not title:
            return True
        title_match = title.strip().lower() in keys
        proc_match = bool(procs) and _process_name(hwnd).lower() in procs
        if not (title_match or proc_match):
            return True
        minimized = bool(user32.IsIconic(hwnd))
        left, top, width, height = _client_rect(hwnd)
        if width <= 0 or height <= 0:
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            left, top = rect.left, rect.top
            width, height = rect.right - rect.left, rect.bottom - rect.top
        if width < 320 or height < 240:
            if not minimized:
                return True
        found.append(WindowInfo(hwnd, title, left, top, width, height, minimized))
        return True

    user32.EnumWindows(callback, 0)
    found.sort(key=lambda w: w.client_width * w.client_height, reverse=True)
    return found


class GameCapture:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.keywords = cfg["window"].get("keywords", ["星布谷地"])
        self.process_names = cfg["window"].get("process_names", ["PetitPlanet.exe"])
        self.window: WindowInfo | None = None
        self._sct = mss.MSS()
        _enable_dpi_awareness()
        self.refresh_window()

    def refresh_window(self) -> WindowInfo | None:
        windows = find_windows(self.keywords, self.process_names)
        self.window = windows[0] if windows else None
        return self.window

    def grab(self) -> np.ndarray:
        if self.window is None:
            self.refresh_window()
        if self.window is None:
            raise CaptureError("找不到《星布谷地》窗口，请先启动游戏")
        if self.window.minimized:
            raise CaptureError("游戏窗口已最小化，请先恢复窗口")
        left, top, width, height = _client_rect(self.window.hwnd)
        if width <= 0 or height <= 0:
            raise CaptureError("游戏窗口尺寸为 0，请恢复窗口")
        shot = self._sct.grab({"left": left, "top": top, "width": width, "height": height})
        raw = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        frame = raw[:, :, :3].copy()
        if (width, height) != (REF_W, REF_H):
            frame = cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
        # 更新最新客户区，供 focus 使用
        self.window.client_left = left
        self.window.client_top = top
        self.window.client_width = width
        self.window.client_height = height
        return frame

    def is_foreground(self) -> bool:
        if self.window is None:
            return False
        fg = user32.GetForegroundWindow()
        return fg == self.window.hwnd or user32.GetAncestor(fg, 2) == self.window.hwnd

    def ref_scale(self) -> tuple[float, float]:
        """参考坐标(1920x1200) -> 游戏客户区物理像素的比例。"""
        if self.window is None:
            return 1.0, 1.0
        width, height = self.window.client_width, self.window.client_height
        if width <= 0 or height <= 0:
            return 1.0, 1.0
        return width / REF_W, height / REF_H

    def focus(self) -> None:
        if self.window is None:
            self.refresh_window()
        if self.window is None:
            raise CaptureError("找不到《星布谷地》窗口")
        hwnd = self.window.hwnd
        if user32.IsIconic(hwnd):
            # Unity 窗口用 ShowWindow 有时不生效，先发 SC_RESTORE
            user32.PostMessageW(hwnd, 0x0112, 0xF120, 0)
            time.sleep(0.6)
            user32.ShowWindow(hwnd, 9)
            time.sleep(0.2)
        if not self.is_foreground():
            fg = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg, None)
            target_tid = user32.GetWindowThreadProcessId(hwnd, None)
            attached = False
            if fg_tid and target_tid and fg_tid != target_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, target_tid, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.SetFocus(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(fg_tid, target_tid, False)
        time.sleep(0.15)
        self.refresh_window()

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass


class _WgcGrabber:
    """可选的 Windows Graphics Capture 抓帧器；环境里没有 windows_capture 时自动退回 mss。"""

    def __init__(self, hwnd: int, client_width: int, client_height: int, fps: int = 30):
        self.hwnd = hwnd
        self.client_width = client_width
        self.client_height = client_height
        self.interval = 1.0 / max(1, fps)
        self.latest: np.ndarray | None = None
        self.error = ""
        self._control = None
        self._capture = None
        self._last_copy = 0.0
        self._condition = threading.Condition()

    def start(self) -> None:
        from windows_capture import WindowsCapture

        capture = WindowsCapture(
            window_hwnd=self.hwnd,
            cursor_capture=False,
            draw_border=False,
            minimum_update_interval=16,
        )

        @capture.event
        def on_frame_arrived(frame, capture_control):
            self._control = capture_control
            now = time.monotonic()
            if now - self._last_copy < self.interval:
                return
            self._last_copy = now
            bgr = frame.convert_to_bgr().frame_buffer
            raw_h, raw_w = bgr.shape[:2]
            if raw_w < self.client_width or raw_h < self.client_height:
                self.error = f"capture too small: {raw_w}x{raw_h}"
                return
            offset_x = max(0, (raw_w - self.client_width) // 2)
            offset_y = max(0, raw_h - self.client_height)
            crop = bgr[
                offset_y : offset_y + self.client_height,
                offset_x : offset_x + self.client_width,
            ]
            if crop.shape[0] != self.client_height or crop.shape[1] != self.client_width:
                return
            self.latest = crop.copy()
            with self._condition:
                self._condition.notify_all()

        @capture.event
        def on_closed():
            self.error = "window closed"
            with self._condition:
                self._condition.notify_all()

        self._capture = capture
        self._control = capture.start_free_threaded()

    def get(self, timeout: float = 0.3) -> np.ndarray | None:
        with self._condition:
            if self.latest is None:
                self._condition.wait(timeout)
            if self.latest is None:
                return None
            return self.latest.copy()

    def stop(self) -> None:
        try:
            if self._control is not None:
                self._control.stop()
                self._control.wait()
        except Exception:
            pass
        finally:
            self._control = None
            self._capture = None


class CaptureHub:
    """单抓帧线程：把“最新一帧 + 时间戳”发布给全部消费者。

    这是 2.0 的核心：瞄准、白圈轮询、咬钩检测都从这里取同一帧，
    任何循环都不再自行 mss.grab()，也不在循环里重复全屏截图。
    """

    def __init__(self, cfg: dict, logger: Logger):
        self.cfg = cfg
        self.log = logger
        ccfg = cfg.get("capture", {})
        self.fps = max(5, min(60, int(ccfg.get("fps", 30))))
        self.use_wgc = bool(ccfg.get("use_wgc", True))
        self.keywords = cfg["window"].get("keywords", ["星布谷地"])
        self.process_names = cfg["window"].get("process_names", ["PetitPlanet.exe"])
        self.window: WindowInfo | None = None
        self._window_lock = threading.Lock()
        self._cond = threading.Condition()
        self._latest: np.ndarray | None = None
        self._ts = 0.0
        self._seq = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error = ""
        self._wgc_disabled = not self.use_wgc
        self._wgc_available: bool | None = None
        _enable_dpi_awareness()
        self.refresh_window()

    # -- window ------------------------------------------------------------
    def refresh_window(self) -> WindowInfo | None:
        windows = find_windows(self.keywords, self.process_names)
        with self._window_lock:
            self.window = windows[0] if windows else None
            return self.window

    def _current_window(self) -> WindowInfo | None:
        with self._window_lock:
            return self.window

    def is_foreground(self) -> bool:
        win = self._current_window()
        if win is None:
            return False
        fg = user32.GetForegroundWindow()
        return fg == win.hwnd or user32.GetAncestor(fg, 2) == win.hwnd

    def ref_scale(self) -> tuple[float, float]:
        win = self._current_window()
        if win is None or win.client_width <= 0 or win.client_height <= 0:
            return 1.0, 1.0
        return win.client_width / REF_W, win.client_height / REF_H

    def focus(self) -> None:
        win = self._current_window()
        if win is None:
            win = self.refresh_window()
        if win is None:
            raise CaptureError("找不到《星布谷地》窗口")
        hwnd = win.hwnd
        if user32.IsIconic(hwnd):
            user32.PostMessageW(hwnd, 0x0112, 0xF120, 0)
            time.sleep(0.6)
            user32.ShowWindow(hwnd, 9)
            time.sleep(0.2)
        if not self.is_foreground():
            fg = user32.GetForegroundWindow()
            fg_tid = user32.GetWindowThreadProcessId(fg, None)
            target_tid = user32.GetWindowThreadProcessId(hwnd, None)
            attached = False
            if fg_tid and target_tid and fg_tid != target_tid:
                attached = bool(user32.AttachThreadInput(fg_tid, target_tid, True))
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                user32.SetFocus(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(fg_tid, target_tid, False)
        time.sleep(0.15)
        self.refresh_window()

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="CaptureHub", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    # -- publish / read ----------------------------------------------------
    def _publish(self, frame: np.ndarray) -> None:
        ts = time.monotonic()
        with self._cond:
            self._latest = frame
            self._ts = ts
            self._seq += 1
            self.error = ""
            self._cond.notify_all()

    def latest(self, max_age: float | None = None) -> tuple[np.ndarray, float, int] | None:
        with self._cond:
            if self._latest is None:
                return None
            if max_age is not None and time.monotonic() - self._ts > max_age:
                return None
            return self._latest, self._ts, self._seq

    def wait_newer(
        self,
        after_seq: int | None = None,
        after_ts: float | None = None,
        timeout: float = 1.0,
    ) -> tuple[np.ndarray, float, int] | None:
        """等到比给定的 seq/ts 更新的一帧；超时返回当前最新帧（若存在）。"""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while not self._stop.is_set():
                if self._latest is not None:
                    seq_ok = after_seq is None or self._seq != after_seq
                    ts_ok = after_ts is None or self._ts > after_ts
                    # 同时给出 seq 和 ts 时优先满足 ts；只给 seq 时按 seq。
                    if after_seq is not None and after_ts is not None:
                        ready = seq_ok and ts_ok
                    elif after_seq is not None:
                        ready = seq_ok
                    else:
                        ready = ts_ok
                    if ready:
                        return self._latest, self._ts, self._seq
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self._latest is not None:
                        return self._latest, self._ts, self._seq
                    return None
                self._cond.wait(min(remaining, 0.05))
            return None

    def wait_after(self, threshold_ts: float, timeout: float = 1.0) -> tuple[np.ndarray, float, int] | None:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while not self._stop.is_set():
                if self._latest is not None and self._ts >= threshold_ts:
                    return self._latest, self._ts, self._seq
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if self._latest is not None:
                        return self._latest, self._ts, self._seq
                    return None
                self._cond.wait(min(remaining, 0.05))
            return None

    # -- capture loop ------------------------------------------------------
    def _run(self) -> None:
        sct = None
        wgc: _WgcGrabber | None = None
        wgc_hwnd: int | None = None
        last_win_check = 0.0
        try:
            if not self._wgc_disabled:
                try:
                    import windows_capture  # noqa: F401
                    self._wgc_available = True
                except Exception:
                    self._wgc_available = False
                    self._wgc_disabled = True
            while not self._stop.is_set():
                now = time.monotonic()
                win = self._current_window()
                if win is None or now - last_win_check > 1.0:
                    last_win_check = now
                    win = self.refresh_window()
                if win is None:
                    self.error = "没有找到游戏窗口，请先启动《星布谷地》"
                    self._stop.wait(0.2)
                    continue
                if user32.IsIconic(win.hwnd):
                    self.error = "游戏窗口已最小化，请先恢复窗口"
                    self._stop.wait(0.2)
                    continue
                left, top, width, height = _client_rect(win.hwnd)
                if width <= 0 or height <= 0:
                    self.error = "游戏窗口尺寸为 0，请恢复窗口"
                    self._stop.wait(0.2)
                    continue
                t0 = time.monotonic()
                frame: np.ndarray | None = None
                # 1) 可选 WGC：读取游戏自身交换链，控制台/其他窗口遮挡也不影响。
                if self.use_wgc and not self._wgc_disabled:
                    if wgc is None or wgc_hwnd != win.hwnd or (wgc.client_width, wgc.client_height) != (width, height):
                        if wgc is not None:
                            wgc.stop()
                            wgc = None
                        try:
                            wgc = _WgcGrabber(win.hwnd, width, height, self.fps)
                            wgc.start()
                            wgc_hwnd = win.hwnd
                        except Exception as exc:
                            wgc = None
                            self._wgc_disabled = True
                            self._wgc_available = False
                            self.log(f"WGC 抓帧不可用，改用 mss：{type(exc).__name__}: {exc}")
                    if wgc is not None:
                        raw = wgc.get(0.12)
                        if raw is not None and raw.shape[1] == width and raw.shape[0] == height:
                            frame = raw
                        elif wgc.error:
                            wgc.stop()
                            wgc = None
                # 2) mss 兜底
                if frame is None:
                    if sct is None:
                        sct = mss.MSS()
                    shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
                    raw = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
                    frame = raw[:, :, :3].copy()
                if (width, height) != (REF_W, REF_H):
                    frame = cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
                win.client_left, win.client_top = left, top
                win.client_width, win.client_height = width, height
                self._publish(frame)
                # 限速到目标 FPS；捕获耗时已超过间隔就不额外 sleep。
                elapsed = time.monotonic() - t0
                self._stop.wait(max(0.0, 1.0 / self.fps - elapsed))
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            if wgc is not None:
                wgc.stop()
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass


# ---------------------------------------------------------------------------
# 输入
# ---------------------------------------------------------------------------
class GameController:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        pydirectinput.FAILSAFE = False
        pydirectinput.PAUSE = 0.005
        self._held_keys: set[str] = set()
        self._buttons: set[str] = set()
        self._lock = threading.Lock()
        self.mouse_steps = max(1, int(cfg["input"].get("mouse_steps", 10)))
        self.move_duration = float(cfg["input"].get("move_duration", 0.12))

    def move_rel(self, dx: int, dy: int, duration: float | None = None) -> None:
        """单次发送相对鼠标移动（MOUSEEVENTF_MOVE）。

        BetterGI 的 MouseSimulator.MoveMouseBy 是 SendInput 的相对移动单事件，
        而不是 pydirectinput 默认的 moveRel(relative=False)（后者会读当前光标位置
        再发绝对坐标）。在游戏隐藏/锁定光标时，绝对坐标移动会让镜头原地抽搐。
        """
        dx, dy = int(dx), int(dy)
        if dx == 0 and dy == 0:
            return
        # relative=True 是关键：不要用 pydirectinput 默认的绝对坐标方式
        pydirectinput.moveRel(dx, dy, relative=True)

    def key_down(self, key: str) -> None:
        with self._lock:
            pydirectinput.keyDown(key)
            self._held_keys.add(key.lower())

    def key_up(self, key: str) -> None:
        with self._lock:
            try:
                pydirectinput.keyUp(key)
            finally:
                self._held_keys.discard(key.lower())

    def mouse_down(self, button: str = "left") -> None:
        with self._lock:
            pydirectinput.mouseDown(button=button)
            self._buttons.add(button)

    def mouse_up(self, button: str = "left") -> None:
        with self._lock:
            try:
                pydirectinput.mouseUp(button=button)
            finally:
                self._buttons.discard(button)

    def press_key(self, key: str, duration: float = 0.08) -> None:
        self.key_down(key)
        try:
            time.sleep(duration)
        finally:
            self.key_up(key)

    def hold_key(self, key: str, seconds: float, stop_event: threading.Event | None = None) -> bool:
        self.key_down(key)
        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                if stop_event is not None and stop_event.is_set():
                    return False
                time.sleep(0.01)
            return True
        finally:
            self.key_up(key)

    def hold_left(self, seconds: float, stop_event: threading.Event | None = None) -> bool:
        self.mouse_down("left")
        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                if stop_event is not None and stop_event.is_set():
                    return False
                time.sleep(0.01)
            return True
        finally:
            self.mouse_up("left")

    def click_left(self, hold: float = 0.08) -> None:
        self.mouse_down("left")
        try:
            time.sleep(hold)
        finally:
            self.mouse_up("left")

    def stop_all(self) -> None:
        with self._lock:
            for button in list(self._buttons):
                try:
                    pydirectinput.mouseUp(button=button)
                except Exception:
                    pass
            self._buttons.clear()
            for key in list(self._held_keys):
                try:
                    pydirectinput.keyUp(key)
                except Exception:
                    pass
            self._held_keys.clear()


# ---------------------------------------------------------------------------
# 鱼、人物、鱼钩线、鱼钩圈的视觉识别
# ---------------------------------------------------------------------------
@dataclass
class Fish:
    x1: float
    y1: float
    x2: float
    y2: float
    conf: float

    @property
    def cx(self) -> float:
        return (self.x1 + self.x2) / 2.0

    @property
    def cy(self) -> float:
        return (self.y1 + self.y2) / 2.0

    @property
    def w(self) -> float:
        return self.x2 - self.x1

    @property
    def h(self) -> float:
        return self.y2 - self.y1


@dataclass
class CharBox:
    x: int
    y: int
    w: int
    h: int
    area: int
    fill: float

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2


def fixed_character(cfg: dict) -> CharBox:
    """人物固定在游戏窗口采集帧的正中央；返回虚拟人物框，不再调用人物识别。

    采集帧是游戏窗口客户区缩放到 1920x1200 后的图像；这里取图像中心，
    不是整个电脑显示器的中心。
    """
    ccfg = cfg.get("character", {})
    cx, cy = REF_W // 2, REF_H // 2
    w = max(1, int(ccfg.get("fixed_w", 180)))
    h = max(1, int(ccfg.get("fixed_h", 300)))
    return CharBox(cx - w // 2, cy - h // 2, w, h, w * h, 1.0)


@dataclass
class AimLine:
    p1: tuple[float, float]
    p2: tuple[float, float]
    area: int
    length: float
    mask: np.ndarray


@dataclass
class RingInfo:
    center: tuple[int, int]
    state: str
    white: int
    pink: int
    coverage: float
    axes: tuple[float, float] | None = None


class NightBlobDetector:
    """夜景/深蓝水面的备用鱼影检测（旧版星布谷地钓鱼脚本的轮廓算法）。

    这不是新训练的模型：只有在画面偏暗、且 YOLO 一条鱼都没检出时，
    才用高饱和暗色连通域补充候选。最终是否抛竿仍由游戏内的鱼钩圈
    “范围有鱼”状态决定；误检会在瞄准阶段被淘汰。
    """

    def __init__(self, cfg: dict):
        n = cfg.get("night_fallback", {})
        self.cfg = n
        self.enabled = bool(n.get("enabled", True))
        self.probe_roi = [int(v) for v in n.get("probe_roi", [300, 200, 1700, 1000])]
        self.max_median_v = float(n.get("max_median_v", 110))
        self.min_mean_hue = float(n.get("min_mean_hue", 72))
        self.roi = [int(v) for v in n.get("roi", [230, 170, 1690, 870])]
        self.sat_thresholds = [int(v) for v in n.get("sat_thresholds", [215, 225, 235, 245])]
        self.val_max = int(n.get("val_max", 150))
        self.min_area = float(n.get("min_area", 300))
        self.max_area = float(n.get("max_area", 9000))
        self.min_aspect = float(n.get("min_aspect", 0.4))
        self.max_aspect = float(n.get("max_aspect", 2.6))
        self.min_fill = float(n.get("min_fill", 0.22))
        self.min_sat = float(n.get("min_sat", 210))
        self.max_mean_val = float(n.get("max_mean_val", 100))
        self.min_contrast = float(n.get("min_contrast", 5))
        self.max_candidates = int(n.get("max_candidates", 8))
        self.min_score = float(n.get("min_score", 80))

    def is_night(self, frame: np.ndarray) -> bool:
        try:
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
            h, w = hsv.shape[:2]
            x0, y0, x1, y1 = self.probe_roi
            x0, y0 = max(0, min(w - 1, x0)), max(0, min(h - 1, y0))
            x1, y1 = max(x0 + 1, min(w, x1)), max(y0 + 1, min(h, y1))
            roi = hsv[y0:y1, x0:x1]
            median_v = float(np.median(roi[:, :, 2]))
            mean_h = float(roi[:, :, 0].mean())
            return median_v <= self.max_median_v and mean_h >= self.min_mean_hue
        except Exception:
            return False

    def _candidates(
        self,
        mask: np.ndarray,
        hsv: np.ndarray,
        gray: np.ndarray,
        water: np.ndarray,
        source: str,
    ) -> list[tuple[int, int, int, int, float]]:
        n, labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
        h, w = gray.shape
        out: list[tuple[int, int, int, int, float]] = []
        for i in range(1, n):
            x, y, bw, bh, area = (int(v) for v in stats[i])
            if not (self.min_area <= area <= self.max_area):
                continue
            if bw < 15 or bh < 15 or bw > 240 or bh > 240:
                continue
            cx = x + bw / 2.0
            cy = y + bh / 2.0
            # 旧固定镜头下的 UI/雪地/水草排除区；夜间备用检测沿用
            if cx > 1500 and cy > 700:
                continue
            if cx < 450 and cy < 550:
                continue
            if cy > 820 or cx > 1550:
                continue
            aspect = bw / max(bh, 1)
            if not (self.min_aspect <= aspect <= self.max_aspect):
                continue
            fill = area / max(bw * bh, 1)
            if fill < self.min_fill:
                continue
            comp = labels[y:y + bh, x:x + bw] == i
            sat = float(hsv[y:y + bh, x:x + bw, 1][comp].mean())
            val = float(hsv[y:y + bh, x:x + bw, 2][comp].mean())
            if sat < self.min_sat or val > self.max_mean_val:
                continue
            pad = 12
            x0, y0 = max(0, x - pad), max(0, y - pad)
            x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
            ring_v = hsv[y0:y1, x0:x1, 2].astype(np.float32).copy()
            ry0, rx0 = y - y0, x - x0
            ring_v[ry0:ry0 + bh, rx0:rx0 + bw] = np.nan
            ring_mean = float(np.nanmean(ring_v)) if np.isfinite(ring_v).any() else val
            contrast = ring_mean - val
            if contrast < self.min_contrast:
                continue
            water_ring = water[y0:y1, x0:x1].copy()
            water_ring[ry0:ry0 + bh, rx0:rx0 + bw] = 0
            water_fraction = float((water_ring > 0).mean())
            if water_fraction < 0.2:
                continue
            shape = 1.0 / (1.0 + abs(aspect - 1.0) * 0.35)
            score = (contrast + 8.0) * np.sqrt(area) * fill * shape * (0.6 + water_fraction)
            if source == "dark":
                score *= 0.9
            if score < self.min_score:
                continue
            out.append((x, y, bw, bh, float(score)))
        return out

    def detect(self, frame: np.ndarray) -> list[Fish]:
        if not self.enabled:
            return []
        if frame.shape[1] != REF_W or frame.shape[0] != REF_H:
            frame = cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        roi = np.zeros(gray.shape, dtype=np.uint8)
        x0, y0, x1, y1 = self.roi
        roi[max(0, y0):min(REF_H, y1), max(0, x0):min(REF_W, x1)] = 255
        kernel_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        kernel_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        water = cv2.inRange(hsv, (85, 120, 30), (115, 255, 200))
        candidates: list[tuple[int, int, int, int, float]] = []
        for sat_th in self.sat_thresholds:
            mask = cv2.inRange(hsv, (95, int(sat_th), 20), (115, 255, self.val_max))
            mask = cv2.bitwise_and(mask, roi)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel_close)
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel_open)
            candidates.extend(self._candidates(mask, hsv, gray, water, "sat"))
        water_eroded = cv2.erode(water, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
        dark = ((gray < 58).astype(np.uint8) * 255) & water_eroded & roi
        dark = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, kernel_close)
        dark = cv2.morphologyEx(dark, cv2.MORPH_OPEN, kernel_open)
        candidates.extend(self._candidates(dark, hsv, gray, water, "dark"))
        if not candidates:
            return []
        candidates.sort(key=lambda d: -d[4])

        def iou(a, b):
            ax1, ay1 = a[0] + a[2], a[1] + a[3]
            bx1, by1 = b[0] + b[2], b[1] + b[3]
            ix = max(0, min(ax1, bx1) - max(a[0], b[0]))
            iy = max(0, min(ay1, by1) - max(a[1], b[1]))
            inter = ix * iy
            if inter <= 0:
                return 0.0
            return inter / max(1.0, a[2] * a[3] + b[2] * b[3] - inter)

        kept: list[tuple[int, int, int, int, float]] = []
        for det in candidates:
            if all(iou(det, other) < 0.35 for other in kept):
                kept.append(det)
            if len(kept) >= self.max_candidates:
                break
        fish: list[Fish] = []
        for x, y, w, h, score in kept:
            conf = max(0.26, min(0.60, 0.20 + score / 1000.0))
            fish.append(Fish(float(x), float(y), float(x + w), float(y + h), float(conf)))
        fish.sort(key=lambda f: -f.conf)
        return fish


class OnnxFishBackend:
    """YOLO11n 导出的动态 ONNX 鱼影检测后端（CPU 少线程，低负载）。"""

    def __init__(self, cfg: dict, logger: Logger, model_path: Path):
        import onnxruntime as ort

        self.log = logger
        infer = cfg["infer"]
        self.imgsz = int(infer.get("imgsz", 1280))
        self.conf = float(infer.get("conf", 0.35))
        self.iou = float(infer.get("iou", 0.5))
        self.max_det = int(infer.get("max_det", 30))
        threads = max(1, int(infer.get("threads", 2)))
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        so.log_severity_level = 3
        self.session = ort.InferenceSession(
            str(model_path), sess_options=so, providers=["CPUExecutionProvider"]
        )
        self.input_name = self.session.get_inputs()[0].name
        self.output_name = self.session.get_outputs()[0].name

    @staticmethod
    def _letterbox(im: np.ndarray, size: int) -> tuple[np.ndarray, float, int, int]:
        h, w = im.shape[:2]
        r = min(size / max(1, h), size / max(1, w))
        nw, nh = int(round(w * r)), int(round(h * r))
        dw, dh = (size - nw) // 2, (size - nh) // 2
        canvas = cv2.copyMakeBorder(
            cv2.resize(im, (nw, nh), interpolation=cv2.INTER_LINEAR),
            dh, size - nh - dh, dw, size - nw - dw,
            cv2.BORDER_CONSTANT, value=(114, 114, 114),
        )
        return canvas, r, dw, dh

    def detect_roi(
        self,
        frame: np.ndarray,
        roi: tuple[int, int, int, int],
        imgsz: int,
        conf: float,
    ) -> list["Fish"]:
        x0, y0, x1, y1 = roi
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(frame.shape[1], x1), min(frame.shape[0], y1)
        if x1 <= x0 or y1 <= y0:
            return []
        crop = frame[y0:y1, x0:x1]
        size = max(32, int(round(imgsz / 32.0)) * 32)
        lb, r, dw, dh = self._letterbox(crop, size)
        blob = cv2.dnn.blobFromImage(
            lb, 1.0 / 255.0, (size, size), swapRB=True, crop=False
        )
        out = self.session.run([self.output_name], {self.input_name: blob})[0]
        if out.ndim == 3:
            out = out[0]
        if out.size == 0:
            return []
        # YOLO 输出布局为 [4+nc, anchors]；本模型只有 1 类（fish_shadow）。
        if out.shape[0] > out.shape[1]:
            out = out.T
        scores = out[4]
        sel = scores >= conf
        if not np.any(sel):
            return []
        b = out[:4, sel].T
        sc = scores[sel]
        cx = (b[:, 0] - dw) / r + x0
        cy = (b[:, 1] - dh) / r + y0
        bw = b[:, 2] / r
        bh = b[:, 3] / r
        bx1 = cx - bw / 2.0
        by1 = cy - bh / 2.0
        rects = np.stack([bx1, by1, bw, bh], axis=1).astype(np.float32)
        try:
            idx = cv2.dnn.NMSBoxes(rects.tolist(), sc.tolist(), conf, self.iou)
        except Exception:
            idx = []
        if len(idx) == 0:
            return []
        idx = np.array(idx).reshape(-1)[: self.max_det]
        fish: list[Fish] = []
        for i in idx:
            fish.append(
                Fish(float(bx1[i]), float(by1[i]), float(bx1[i] + bw[i]),
                     float(by1[i] + bh[i]), float(sc[i]))
            )
        return fish


class FishDetector:
    def __init__(self, cfg: dict, logger: Logger):
        self.cfg = cfg
        self.log = logger
        self.night_detector = NightBlobDetector(cfg)
        self._last_fallback_log = 0.0
        infer = cfg["infer"]
        self._torch_model = None
        self._torch_device = "cpu"
        self._onnx: OnnxFishBackend | None = None
        self.backend = "none"

        onnx_cfg = str(infer.get("onnx_model", "") or "")
        onnx_path = Path(onnx_cfg)
        if not onnx_path.is_absolute():
            onnx_path = ROOT / onnx_path
        if bool(infer.get("use_onnx", True)) and onnx_cfg and onnx_path.exists():
            try:
                self._onnx = OnnxFishBackend(cfg, logger, onnx_path)
                self.backend = "onnx"
                self.log(
                    f"已加载 ONNX 鱼影模型：{onnx_path.name}"
                    f"（ROI 输入 {int(infer.get('imgsz', 1280))}，CPU 线程 {int(infer.get('threads', 2))}）"
                )
            except Exception as exc:
                self.log(f"ONNX 后端不可用，回退 PyTorch YOLO：{type(exc).__name__}: {exc}")
                self._onnx = None
        if self._onnx is None:
            self._init_torch()

    def _init_torch(self) -> None:
        if self._torch_model is not None:
            return
        from ultralytics import YOLO

        model_path = Path(self.cfg["model"])
        if not model_path.is_absolute():
            model_path = ROOT / model_path
        if not model_path.exists():
            raise FileNotFoundError(f"模型不存在：{model_path}")
        self._torch_model = YOLO(str(model_path))
        self._torch_device = str(self.cfg["infer"].get("device", "0"))
        try:
            import torch

            if self._torch_device != "cpu" and not torch.cuda.is_available():
                self.log("CUDA 不可用，鱼影检测改用 CPU（会慢很多）")
                self._torch_device = "cpu"
        except Exception:
            self._torch_device = "cpu"
        self.backend = "torch"
        self.log(f"已加载 PyTorch 鱼影模型：{model_path.name}（device={self._torch_device}）")

    def _filter_fish(self, fish: list[Fish]) -> list[Fish]:
        roi = self.cfg["fish"].get("roi", [0, 0, REF_W, REF_H])
        rx0, ry0, rx1, ry1 = [int(v) for v in roi]
        min_box = float(self.cfg["fish"].get("min_box", 10))
        max_box = float(self.cfg["fish"].get("max_box", 420))
        excludes = self.cfg["fish"].get("ui_exclude", [])
        out: list[Fish] = []
        for f in fish:
            cx, cy = f.cx, f.cy
            if not (rx0 <= cx <= rx1 and ry0 <= cy <= ry1):
                continue
            if any(x0 <= cx <= x1_ and y0 <= cy <= y1_ for x0, y0, x1_, y1_ in excludes):
                continue
            if f.w < min_box or f.h < min_box or f.w > max_box or f.h > max_box:
                continue
            out.append(f)
        out.sort(key=lambda f: -f.conf)
        return out

    def _detect_torch(self, frame: np.ndarray, night: bool) -> list[Fish]:
        infer = self.cfg["infer"]
        conf = float(infer.get("conf", 0.35))
        imgsz = int(infer.get("imgsz", 1280))
        if night:
            conf = min(conf, float(infer.get("night_conf", conf)))
            imgsz = int(infer.get("night_imgsz", imgsz))
        result = self._torch_model.predict(
            frame,
            imgsz=imgsz,
            conf=conf,
            iou=float(infer.get("iou", 0.5)),
            device=self._torch_device,
            verbose=False,
            max_det=int(infer.get("max_det", 30)),
        )[0]
        fish: list[Fish] = []
        if result.boxes is not None and len(result.boxes) > 0:
            boxes = result.boxes.xyxy.cpu().numpy()
            confs = result.boxes.conf.cpu().numpy()
            for xyxy, c in zip(boxes, confs):
                x1, y1, x2, y2 = [float(v) for v in xyxy]
                fish.append(Fish(x1, y1, x2, y2, float(c)))
        return self._filter_fish(fish)

    def detect(self, frame: np.ndarray) -> list[Fish]:
        if frame.shape[1] != REF_W or frame.shape[0] != REF_H:
            frame = cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
        infer = self.cfg["infer"]
        night = self.night_detector.is_night(frame)
        fish: list[Fish] = []
        if self._onnx is not None:
            try:
                imgsz = int(infer.get("night_imgsz" if night else "imgsz", infer.get("imgsz", 1280)))
                conf = float(infer.get("night_conf" if night else "conf", infer.get("conf", 0.35)))
                roi = self.cfg["fish"].get("roi", [0, 0, REF_W, REF_H])
                fish = self._filter_fish(
                    self._onnx.detect_roi(frame, tuple(int(v) for v in roi), imgsz, conf)
                )
            except Exception as exc:
                self.log(f"ONNX 鱼影检测异常，回退 PyTorch：{type(exc).__name__}: {exc}")
                self._onnx = None
                try:
                    self._init_torch()
                except Exception as exc2:
                    self.log(f"PyTorch 回退初始化失败：{exc2}")
                    return []
        if self._onnx is None and self._torch_model is not None:
            try:
                fish = self._detect_torch(frame, night)
            except Exception as exc:
                self.log(f"鱼影检测异常：{type(exc).__name__}: {exc}")
                fish = []
        if not fish and self.night_detector.enabled and night:
            fallback = self._filter_fish(self.night_detector.detect(frame))
            if fallback:
                fish = fallback
                now = time.monotonic()
                if now - self._last_fallback_log > 15.0:
                    self.log(
                        f"YOLO 在夜景下未检出鱼，夜间轮廓备用检测补充 {len(fallback)} 条候选"
                    )
                    self._last_fallback_log = now
        return fish


def detect_character(frame: np.ndarray, cfg: dict) -> CharBox | None:
    """定位人物：先用浅蓝头发/白色衣服的大色块；换装导致颜色不同时，退回肤色大色块。"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0].astype(np.int16), hsv[:, :, 1].astype(np.int16), hsv[:, :, 2].astype(np.int16)
    # 阈值故意收紧：避免把水面上的亮蓝色花丛/水花也当成人物
    hair = (h >= 90) & (h <= 108) & (s >= 35) & (s <= 155) & (v >= 160)
    white = (s < 35) & (v > 200)
    skin = (((h <= 22) | (h >= 165)) & (s >= 35) & (s <= 160) & (v >= 140))
    ccfg = cfg["character"]
    rx0, ry0, rx1, ry1 = [int(x) for x in ccfg.get("roi", [170, 100, 1750, 1100])]
    min_fill = float(ccfg.get("min_fill", 0.28))
    skin_min_fill = float(ccfg.get("skin_min_fill", 0.32))
    masks = [
        (((hair | white).astype(np.uint8)) * 255, min_fill),
        ((skin.astype(np.uint8)) * 255, skin_min_fill),
    ]
    candidates: list[tuple[float, CharBox]] = []
    for mask, fill_threshold in masks:
        m = mask.copy()
        m[:ry0, :] = 0
        m[ry1:, :] = 0
        m[:, :rx0] = 0
        m[:, rx1:] = 0
        for x0, y0, x1_, y1_ in cfg["fish"].get("ui_exclude", []):
            m[max(0, y0):min(REF_H, y1_), max(0, x0):min(REF_W, x1_)] = 0
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, labels, stats, _ = cv2.connectedComponentsWithStats(m, 8)
        for i in range(1, n):
            x, y, w, h_, area = [int(t) for t in stats[i]]
            if area < int(ccfg.get("min_area", 1500)):
                continue
            if not (int(ccfg.get("min_size", 40)) <= w <= int(ccfg.get("max_size", 450))):
                continue
            if not (int(ccfg.get("min_size", 40)) <= h_ <= int(ccfg.get("max_size", 450))):
                continue
            fill = area / max(1, w * h_)
            if fill < fill_threshold:
                continue
            if h_ / max(1, w) < float(ccfg.get("min_h_over_w", 0.55)):
                continue
            # 人物头发区域在画面上不会贴到顶部；避开顶部/底部 UI 区
            if y < 100 or y + h_ > 1120:
                continue
            cand = CharBox(x, y, w, h_, area, fill)
            # 人物通常靠近画面中间；蓝花/花丛常在两侧，且人物一般更接近方形。
            # 旧逻辑只按面积取最大，会把稍大一点但位于侧边的蓝色花丛当人物。
            cx = x + w / 2.0
            center_w = max(0.25, 1.0 - abs(cx - REF_W / 2.0) / (REF_W * 0.6))
            shape_w = max(0.2, 1.0 - abs(h_ / max(1, w) - 1.0) * 0.45)
            comp = labels[y:y + h_, x:x + w] == i
            skin_frac = float((skin[y:y + h_, x:x + w] & comp).sum()) / max(1, area)
            score = area * center_w * shape_w * (1.0 + min(skin_frac, 0.15))
            candidates.append((score, cand))
    if candidates:
        return max(candidates, key=lambda item: item[0])[1]
    return None


def detect_aim_line(frame: np.ndarray, cfg: dict) -> AimLine | None:
    """检测游戏画出的红色抛竿引导线（人物 -> 鱼钩）。"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0].astype(np.int16), hsv[:, :, 1].astype(np.int16), hsv[:, :, 2].astype(np.int16)
    # 引导线是高饱和红色；鱼钩圈是偏粉的低饱和红，用饱和度区分
    red = ((h >= 165) | (h <= 15)) & (s >= 175) & (v >= 140)
    mask = (red.astype(np.uint8)) * 255
    for x0, y0, x1, y1 in cfg["fish"].get("ui_exclude", []):
        mask[max(0, y0):min(REF_H, y1), max(0, x0):min(REF_W, x1)] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    best_i = -1
    best_metric = 0.0
    best_pts = None
    best_len = 0.0
    for i in range(1, n):
        area = int(stats[i, 4])
        if area < 120:
            continue
        ys, xs = np.nonzero(labels == i)
        if xs.size < 60:
            continue
        pts = np.stack([xs, ys], 1).astype(np.float32)
        mean = pts.mean(axis=0)
        cov = np.cov((pts - mean).T)
        vals, vecs = np.linalg.eigh(cov)
        direction = vecs[:, int(np.argmax(vals))]
        proj = (pts - mean) @ direction
        length = float(proj.max() - proj.min())
        if length < 50:
            continue
        width = area / max(length, 1.0)
        if length / max(width, 1.0) < 2.2:
            continue
        metric = area * length
        if metric > best_metric:
            best_metric = metric
            best_i = i
            best_pts = pts
            best_len = length
    if best_i < 0 or best_pts is None:
        return None
    pts = best_pts
    mean = pts.mean(axis=0)
    cov = np.cov((pts - mean).T)
    vals, vecs = np.linalg.eigh(cov)
    direction = vecs[:, int(np.argmax(vals))]
    proj = (pts - mean) @ direction
    lo = float(proj.min())
    hi = float(proj.max())
    p1 = pts[proj <= lo + 2.0].mean(axis=0)
    p2 = pts[proj >= hi - 2.0].mean(axis=0)
    line_mask = (labels == best_i).astype(np.uint8) * 255
    line_mask = cv2.dilate(line_mask, np.ones((3, 3), np.uint8))
    return AimLine(
        p1=(float(p1[0]), float(p1[1])),
        p2=(float(p2[0]), float(p2[1])),
        area=int(stats[best_i, 4]),
        length=best_len,
        mask=line_mask,
    )


def _dist_point_box(px: float, py: float, box: CharBox) -> float:
    dx = max(box.x - px, 0, px - (box.x + box.w))
    dy = max(box.y - py, 0, py - (box.y + box.h))
    return math.hypot(dx, dy)


def in_aim_ui_zone(center: tuple[float, float], cfg: dict) -> bool:
    """鱼钩圈/瞄准图标不应出现在 HUD 区域。"""
    x, y = float(center[0]), float(center[1])
    for zone in cfg.get("aim", {}).get("aim_ui_zones", []):
        if len(zone) >= 4 and zone[0] <= x <= zone[2] and zone[1] <= y <= zone[3]:
            return True
    return False


def ring_metrics(
    frame: np.ndarray,
    center: tuple[float, float],
    cfg: dict,
    line_mask: np.ndarray | None = None,
) -> RingInfo:
    """在给定中心周围判断鱼钩圈：invalid(红/粉) / valid(虚线) / has_fish(实线白圈)。"""
    aim_cfg = cfg["aim"]
    half = int(aim_cfg.get("window_half", 160))
    cx, cy = int(round(center[0])), int(round(center[1]))
    if in_aim_ui_zone((cx, cy), cfg):
        return RingInfo((cx, cy), "none", 0, 0, 0.0)
    h, w = frame.shape[:2]
    x0, y0 = max(0, cx - half), max(0, cy - half)
    x1, y1 = min(w, cx + half), min(h, cy + half)
    crop = frame[y0:y1, x0:x1]
    if crop.size == 0:
        return RingInfo((cx, cy), "none", 0, 0, 0.0)
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hs = hsv[:, :, 0].astype(np.int16)
    ss = hsv[:, :, 1].astype(np.int16)
    vs = hsv[:, :, 2].astype(np.int16)
    white = ((ss < 70) & (vs > 180)).astype(np.uint8) * 255
    # 红/粉圈：饱和度比引导线低
    pink = (((hs > 160) | (hs < 8)) & (ss > 80) & (ss <= 185) & (vs > 130)).astype(np.uint8) * 255
    if line_mask is not None:
        lm = line_mask[y0:y1, x0:x1]
        white[lm > 0] = 0
        pink[lm > 0] = 0
    # 人物固定在画面正中；亮色头发/衣服会混进鱼钩圈的椭圆拟合，先排除。
    char = fixed_character(cfg)
    lx0, ly0 = max(0, char.x - x0), max(0, char.y - y0)
    lx1, ly1 = min(crop.shape[1], char.x + char.w - x0), min(crop.shape[0], char.y + char.h - y0)
    if lx1 > lx0 and ly1 > ly0:
        white[ly0:ly1, lx0:lx1] = 0
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white, 8)
    pts = []
    for i in range(1, n):
        if int(stats[i, 4]) >= 6:
            ys, xs = np.nonzero(labels == i)
            pts.append(np.stack([xs, ys], 1))
    white_count = int(sum(len(p) for p in pts))
    pink_count = int((pink > 0).sum())
    coverage = 0.0
    ring_band_frac = 0.0
    inner_fill = 1.0
    axes: tuple[float, float] | None = None
    fitted_center: tuple[int, int] | None = None
    if white_count >= 100:
        points = np.concatenate(pts).astype(np.float32)
        ellipse_points = points
        fit_ok = False
        ex = ey = ew = eh = angle = theta = a = b = rr = None
        # 两轮拟合：第一轮剔除水面高光等离群白点，再用内点重拟合，避免真实白圈被污染。
        for pass_idx in range(2):
            try:
                (ex, ey), (ew, eh), angle = cv2.fitEllipse(ellipse_points)
            except cv2.error:
                break
            a, b = ew / 2.0, eh / 2.0
            if a <= 5 or b <= 5:
                break
            theta = math.radians(angle)
            dx = ellipse_points[:, 0] - ex
            dy = ellipse_points[:, 1] - ey
            rx = dx * math.cos(theta) + dy * math.sin(theta)
            ry = -dx * math.sin(theta) + dy * math.cos(theta)
            rr = np.sqrt((rx / a) ** 2 + (ry / b) ** 2)
            if pass_idx == 0:
                inliers = (rr > 0.55) & (rr < 1.45)
                if 30 <= int(inliers.sum()) < len(ellipse_points):
                    ellipse_points = ellipse_points[inliers]
                    continue
            fit_ok = True
            break
        if fit_ok and rr is not None and None not in (ex, ey, ew, eh, theta, a, b):
            fitted_center = (int(round(x0 + ex)), int(round(y0 + ey)))
            sel = (rr > 0.65) & (rr < 1.35)
            ring_band_frac = float(sel.mean())
            if int(sel.sum()) > 20:
                angs = np.degrees(np.arctan2(ry[sel], rx[sel])) % 360
                bins = np.zeros(360, dtype=bool)
                bins[angs.astype(int) % 360] = True
                coverage = float(bins.mean())
                axes = (float(ew), float(eh))
            # 实线白圈中心必须是空的；背景亮色/沙子/白衣会填满椭圆内部，不能算白圈。
            yy, xx = np.mgrid[0:crop.shape[0], 0:crop.shape[1]]
            ddx = xx - ex
            ddy = yy - ey
            rrx = ddx * math.cos(theta) + ddy * math.sin(theta)
            rry = -ddx * math.sin(theta) + ddy * math.cos(theta)
            rrmap = np.sqrt((rrx / a) ** 2 + (rry / b) ** 2)
            inner = rrmap < 0.45
            inner_area = int(inner.sum())
            inner_fill = float(((white > 0) & inner).sum()) / max(1, inner_area)
    min_white = int(aim_cfg.get("min_white", 150))
    pink_min = int(aim_cfg.get("pink_min", 250))
    solid_cov = float(aim_cfg.get("solid_coverage", 0.82))
    ring_ratio_ok = False
    if axes:
        ratio = min(axes) / max(1.0, max(axes))
        ring_ratio_ok = (
            float(aim_cfg.get("ring_ratio_min", 0.35))
            <= ratio
            <= float(aim_cfg.get("ring_ratio_max", 2.0))
        )
    ring_shape_ok = (
        ring_band_frac >= float(aim_cfg.get("ring_band_frac_min", 0.50))
        and inner_fill <= float(aim_cfg.get("ring_inner_fill_max", 0.16))
    )
    if pink_count >= pink_min and white_count < 300:
        state = "invalid"
    elif (
        white_count >= min_white and coverage >= solid_cov and axes
        and ring_ratio_ok and max(axes) >= 100 and ring_shape_ok
    ):
        state = "has_fish"
    elif (
        white_count >= min_white and coverage >= 0.30 and axes
        and ring_ratio_ok and max(axes) >= 80 and ring_shape_ok
    ):
        state = "valid"
    else:
        state = "none"
    return RingInfo(fitted_center or (cx, cy), state, white_count, pink_count, coverage, axes)


def find_pink_ring_center(frame: np.ndarray, cfg: dict) -> tuple[tuple[float, float], RingInfo] | None:
    """红/粉“无法抛钩”圈的备用定位（引导线识别失败时用）。"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0].astype(np.int16), hsv[:, :, 1].astype(np.int16), hsv[:, :, 2].astype(np.int16)
    pink = (((h > 160) | (h < 8)) & (s > 80) & (s <= 185) & (v > 130)).astype(np.uint8) * 255
    for x0, y0, x1, y1 in cfg["fish"].get("ui_exclude", []):
        pink[max(0, y0):min(REF_H, y1), max(0, x0):min(REF_W, x1)] = 0
    if int((pink > 0).sum()) < 300:
        return None
    win = int(cfg["aim"].get("fallback_ring_window", 520))
    win = max(80, min(win, REF_W - 1, REF_H - 1))
    density = cv2.boxFilter(pink.astype(np.float32), -1, (win, win), normalize=True)
    _, _, _, max_loc = cv2.minMaxLoc(density)
    cx, cy = int(max_loc[0]), int(max_loc[1])
    x0, y0 = max(0, cx - win // 2), max(0, cy - win // 2)
    x1, y1 = min(REF_W, x0 + win), min(REF_H, y0 + win)
    sub = pink[y0:y1, x0:x1]
    ys, xs = np.nonzero(sub)
    if xs.size == 0:
        return None
    center = (float(xs.mean() + x0), float(ys.mean() + y0))
    info = ring_metrics(frame, center, cfg)
    return center, info


def choose_hook_endpoint(
    frame: np.ndarray,
    line: AimLine,
    char_box: CharBox | None,
    cfg: dict,
    target: Fish | None,
) -> tuple[tuple[float, float], tuple[float, float], RingInfo]:
    """判断引导线两端哪端是鱼钩、哪端是人物，并读取鱼钩圈状态。"""
    p1, p2 = line.p1, line.p2
    m1 = ring_metrics(frame, p1, cfg, line.mask)
    m2 = ring_metrics(frame, p2, cfg, line.mask)
    char_end: tuple[float, float] | None = None
    if char_box is not None:
        d1 = _dist_point_box(p1[0], p1[1], char_box)
        d2 = _dist_point_box(p2[0], p2[1], char_box)
        # 人物的头发/衣服会给出一个矩形，引导线一端落在人物附近
        if abs(d1 - d2) > 8:
            char_end = p1 if d1 < d2 else p2
    if char_end is None:
        def score(info: RingInfo) -> float:
            if info.state == "invalid":
                return 2000.0 + info.pink
            if info.state == "has_fish":
                return 1000.0 + info.white * 0.5 + info.coverage * 500.0
            if info.state == "valid":
                return 500.0 + info.white * 0.5 + info.coverage * 500.0
            return info.white * 0.05

        if score(m1) >= score(m2):
            char_end = p2
        else:
            char_end = p1
    hook = p2 if char_end == p1 else p1
    info = m1 if hook == p1 else m2
    # 极少数情况下人物识别错误，改用带圈的一端当钩
    if info.state == "none" and max(m1.white, m2.white) > info.white + 150:
        if m1.white > m2.white:
            hook, char_end, info = p1, p2, m1
        else:
            hook, char_end, info = p2, p1, m2
    if target is not None and info.state == "none":
        # 圈都没识别到时，以离目标更近的一端碰碰运气
        d1 = math.hypot(p1[0] - target.cx, p1[1] - target.cy)
        d2 = math.hypot(p2[0] - target.cx, p2[1] - target.cy)
        if d2 < d1:
            hook, char_end, info = p2, p1, m2
    return hook, char_end, info


# ---------------------------------------------------------------------------
# 咬钩图标（照搬 BetterPP 的模板匹配）
# ---------------------------------------------------------------------------
class BiteDetector:
    """咬钩图标检测：只在中央 ROI 内做低频半分辨率模板匹配，模板缩放预先算好。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        path = Path(cfg["bite"].get("template", "bite_hook.png"))
        if not path.is_absolute():
            path = ROOT / path
        self.template = imread_unicode(path)
        self.threshold = float(cfg["bite"].get("threshold", 0.80))
        self.scales = [float(x) for x in cfg["bite"].get("scales", [0.72, 0.75, 0.78])]
        self.factor = 0.5
        self._small_templates: list[np.ndarray] = []
        for scale in self.scales:
            tpl = cv2.resize(
                self.template, None, fx=scale * self.factor, fy=scale * self.factor,
                interpolation=cv2.INTER_AREA,
            )
            if tpl.shape[0] >= 4 and tpl.shape[1] >= 4:
                self._small_templates.append(tpl)

    def detect(
        self, frame: np.ndarray, roi: list[int] | tuple[int, int, int, int] | None = None
    ) -> tuple[float, tuple[int, int, int, int]] | None:
        if roi is None:
            roi = self.cfg["bite"].get("roi", [0, 0, REF_W, REF_H])
        h, w = frame.shape[:2]
        x0 = max(0, min(w - 1, int(roi[0])))
        y0 = max(0, min(h - 1, int(roi[1])))
        x1 = max(x0 + 1, min(w, int(roi[2])))
        y1 = max(y0 + 1, min(h, int(roi[3])))
        crop = frame[y0:y1, x0:x1]
        small = cv2.resize(
            crop,
            (max(1, int(round((x1 - x0) * self.factor))),
             max(1, int(round((y1 - y0) * self.factor)))),
            interpolation=cv2.INTER_AREA,
        )
        best: tuple[float, tuple[int, int], int, int] | None = None
        for tpl in self._small_templates:
            if tpl.shape[0] >= small.shape[0] or tpl.shape[1] >= small.shape[1]:
                continue
            result = cv2.matchTemplate(small, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            if best is None or max_val > best[0]:
                best = (float(max_val), max_loc, tpl.shape[1], tpl.shape[0])
        if best is None or best[0] < self.threshold:
            return None
        score, (lx, ly), tw, th = best
        inv = 1.0 / self.factor
        return score, (
            int(round(x0 + lx * inv)),
            int(round(y0 + ly * inv)),
            int(round(tw * inv)),
            int(round(th * inv)),
        )


# ---------------------------------------------------------------------------
# 鱼钩图标 / 无法抛钩星形图标（模板匹配）
# ---------------------------------------------------------------------------
class AimIconDetector:
    """用模板找鱼钩图标（范围无鱼/范围有鱼）和星形图标（无法抛钩）。"""

    def __init__(self, cfg: dict, logger: Logger):
        aim = cfg["aim"]
        self.log = logger
        self.hook_templates: list[np.ndarray] = []
        for name in aim.get("hook_templates", []):
            path = Path(name)
            if not path.is_absolute():
                path = ROOT / path
            if path.exists():
                self.hook_templates.append(imread_unicode(path))
            else:
                logger(f"缺少鱼钩模板：{path}")
        star_path = Path(aim.get("star_template", ""))
        if not star_path.is_absolute():
            star_path = ROOT / star_path
        self.star_template = imread_unicode(star_path) if star_path.exists() else None
        if self.star_template is None:
            logger(f"缺少星形模板：{star_path}")
        self.hook_scales = [float(x) for x in aim.get("hook_scales", [0.8, 0.9, 1.0, 1.1, 1.2])]
        self.star_scales = [float(x) for x in aim.get(
            "star_scales", [0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4])]
        self.hook_thr = float(aim.get("hook_threshold", 0.75))
        self.star_thr = float(aim.get("star_threshold", 0.72))
        self.search_half = int(aim.get("icon_search_half", 140))

    def find(
        self,
        frame: np.ndarray,
        hints: list[tuple[float, float]] | None = None,
        downscale: float = 1.0,
    ) -> tuple[str, float, tuple[float, float]] | None:
        factor = max(0.1, min(1.0, float(downscale)))
        if factor < 0.999:
            work = cv2.resize(
                frame,
                (max(1, int(round(frame.shape[1] * factor))),
                 max(1, int(round(frame.shape[0] * factor)))),
                interpolation=cv2.INTER_AREA,
            )
        else:
            work = frame
        h, w = work.shape[:2]
        regions: list[tuple[int, int, int, int]] = []
        if hints:
            half = max(20, int(round(self.search_half * factor)))
            for cx, cy in hints:
                sx, sy = cx * factor, cy * factor
                x0 = max(0, int(sx) - half)
                y0 = max(0, int(sy) - half)
                x1 = min(w, int(sx) + half)
                y1 = min(h, int(sy) + half)
                if x1 - x0 > 20 and y1 - y0 > 20:
                    regions.append((x0, y0, x1, y1))
        if not regions:
            regions = [(0, 0, w, h)]
        best: tuple[str, float, tuple[float, float]] | None = None
        jobs: list[tuple[str, np.ndarray, list[float], float]] = []
        for tpl in self.hook_templates:
            jobs.append(("hook", tpl, self.hook_scales, self.hook_thr))
        if self.star_template is not None:
            jobs.append(("star", self.star_template, self.star_scales, self.star_thr))
        for x0, y0, x1, y1 in regions:
            crop = work[y0:y1, x0:x1]
            for kind, tpl, scales, threshold in jobs:
                for scale in scales:
                    t = cv2.resize(tpl, None, fx=scale * factor, fy=scale * factor)
                    if t.shape[0] < 2 or t.shape[1] < 2:
                        continue
                    if t.shape[0] >= crop.shape[0] or t.shape[1] >= crop.shape[1]:
                        continue
                    result = cv2.matchTemplate(crop, t, cv2.TM_CCOEFF_NORMED)
                    _, max_val, _, max_loc = cv2.minMaxLoc(result)
                    score = float(max_val)
                    if score < threshold:
                        continue
                    if best is None or score > best[1]:
                        cx = (x0 + max_loc[0] + t.shape[1] / 2.0) / factor
                        cy = (y0 + max_loc[1] + t.shape[0] / 2.0) / factor
                        best = (kind, score, (cx, cy))
        return best


# ---------------------------------------------------------------------------
# 主逻辑
# ---------------------------------------------------------------------------
@dataclass
class Stats:
    started_at: float = field(default_factory=time.monotonic)
    casts: int = 0
    bites: int = 0
    catches: int = 0
    timeouts: int = 0
    aim_failures: int = 0
    turn_failures: int = 0
    scan_rounds: int = 0
    release_latencies: list[float] = field(default_factory=list)
    bite_latencies: list[float] = field(default_factory=list)
    aim_steps: int = 0

    @staticmethod
    def _pct(values: list[float], p: float) -> float:
        if not values:
            return 0.0
        ordered = sorted(values)
        idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
        return ordered[idx]

    def summary(self) -> str:
        elapsed = (time.monotonic() - self.started_at) / 60.0
        text = (
            f"运行 {elapsed:.1f} 分钟，抛竿 {self.casts} 次，咬钩 {self.bites} 次，"
            f"收竿 {self.catches} 次，等咬钩超时 {self.timeouts} 次，"
            f"对准/抛竿失败 {self.aim_failures} 次，转向失败 {self.turn_failures} 次，"
            f"扫描 {self.scan_rounds} 轮"
        )
        if self.release_latencies:
            text += (
                f"，白圈→松手 p50={self._pct(self.release_latencies, 0.5):.0f}ms"
                f"/p95={self._pct(self.release_latencies, 0.95):.0f}ms"
            )
        if self.bite_latencies:
            text += (
                f"，咬钩识别 p50={self._pct(self.bite_latencies, 0.5):.0f}ms"
                f"/p95={self._pct(self.bite_latencies, 0.95):.0f}ms"
            )
        return text


class FishWorker:
    """后台鱼影检测线程：以 infer.interval 秒为周期检测最新帧，结果带帧时间戳发布。"""

    def __init__(self, detector: FishDetector, hub: CaptureHub, cfg: dict, logger: Logger):
        self.detector = detector
        self.hub = hub
        self.cfg = cfg
        self.log = logger
        self.interval = max(0.10, float(cfg["infer"].get("interval", 0.33)))
        self._cond = threading.Condition()
        self._result_fish: list[Fish] = []
        self._result_ts = 0.0
        self._result_seq = -1
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="FishWorker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        with self._cond:
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _run(self) -> None:
        last_seq = -1
        while not self._stop.is_set():
            info = self.hub.wait_newer(after_seq=last_seq, timeout=0.25)
            if self._stop.is_set():
                break
            if info is None:
                self._stop.wait(0.03)
                continue
            frame, ts, seq = info
            if seq == last_seq:
                self._stop.wait(0.02)
                continue
            last_seq = seq
            t0 = time.monotonic()
            try:
                fish = self.detector.detect(frame)
            except Exception as exc:
                self.log(f"后台鱼影检测异常：{type(exc).__name__}: {exc}")
                fish = []
            with self._cond:
                self._result_fish = fish
                self._result_ts = ts
                self._result_seq = seq
                self._cond.notify_all()
            elapsed = time.monotonic() - t0
            if elapsed < self.interval:
                self._stop.wait(self.interval - elapsed)

    def latest(self) -> tuple[list[Fish], float, int] | None:
        with self._cond:
            if self._result_seq < 0:
                return None
            return list(self._result_fish), self._result_ts, self._result_seq

    def wait_result(self, min_ts: float, timeout: float = 0.85) -> tuple[list[Fish], float]:
        """等到时间戳不早于 min_ts 的检测结果；超时则返回当前最新结果。"""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._cond:
            while not self._stop.is_set():
                if self._result_seq >= 0 and self._result_ts >= min_ts:
                    return list(self._result_fish), self._result_ts
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return list(self._result_fish), self._result_ts
                self._cond.wait(min(remaining, 0.05))
            return list(self._result_fish), self._result_ts


_BUSY_STATES = {
    "AIM_LOCK",
    "CAST_AIM",
    "CAST_VERIFY",
    "WAIT_BITE",
    "REEL",
    "SETTLE",
}


class StateWriter:
    """把定点钓鱼当前状态写给主程序，供自动投喂做输入仲裁。"""

    def __init__(self, path: Path, logger: Logger):
        self.path = path
        self.log = logger
        self._seq = 0
        self._last_state = "IDLE"
        self._last_busy = False
        self._lock = threading.Lock()
        self._hb_stop = threading.Event()
        self._hb_thread: threading.Thread | None = None

    def write(self, state: str, busy: bool | None = None) -> None:
        if busy is None:
            busy = state in _BUSY_STATES
        with self._lock:
            self._seq += 1
            self._last_state = state
            self._last_busy = bool(busy)
            payload = {
                "pid": os.getpid(),
                "state": state,
                "busy": bool(busy),
                "seq": self._seq,
                "updated_at": time.time(),
            }
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_name(self.path.name + ".tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.path)
            except OSError:
                pass

    def start_heartbeat(self, interval: float = 0.5) -> None:
        if self._hb_thread is not None and self._hb_thread.is_alive():
            return
        self._hb_stop.clear()

        def beat():
            while not self._hb_stop.wait(interval):
                self.write(self._last_state, self._last_busy)

        self._hb_thread = threading.Thread(target=beat, name="StateHeartbeat", daemon=True)
        self._hb_thread.start()

    def stop_heartbeat(self) -> None:
        self._hb_stop.set()
        if self._hb_thread is not None:
            self._hb_thread.join(timeout=1.0)
            self._hb_thread = None


class AutoFisher:
    def __init__(self, cfg: dict, args, logger: Logger):
        self.cfg = cfg
        self.args = args
        self.log = logger
        self.capture = CaptureHub(cfg, logger)
        self.controller = GameController(cfg)
        self.fish_detector = FishDetector(cfg, logger)
        self.fish_worker = FishWorker(self.fish_detector, self.capture, cfg, logger)
        self.bite_detector = BiteDetector(cfg)
        self.icon_detector = AimIconDetector(cfg, logger)
        self.stop_event = threading.Event()
        self.stats = Stats()
        self.char_box = fixed_character(cfg)
        self.char_anchor = [self.char_box.cx, self.char_box.cy]
        self.blacklist: list[tuple[float, float, float]] = []
        self._console_minimized = False
        self._log_path = logger.path
        stop_file = getattr(args, "stop_file", None)
        self.stop_file = Path(stop_file) if stop_file else None
        state_name = str(cfg.get("state_file", "auto_fish_state.json") or "")
        self.state_path = (ROOT / state_name) if state_name else None
        self.state_writer = StateWriter(self.state_path, logger) if self.state_path else None
        self._state = "IDLE"
        self.gain_x = 1.0
        self.gain_y = 1.0
        self.gain_samples = 0
        self._turn_since_cast = 0.0
        self._worker_started = False
        self._camera_locked = False
        self._aim_saw_ui = False
        self._aim_release_ts = 0.0

    # -- 基础 --------------------------------------------------------------
    def _set_state(self, state: str) -> None:
        self._state = state
        if self.state_writer is not None:
            self.state_writer.write(state)
        if getattr(self.args, "debug", False):
            self.log(f"[state] {state}")

    def _sleep(self, seconds: float) -> bool:
        return not self.stop_event.wait(max(0.0, seconds))

    def _ensure_foreground(self, what: str) -> bool:
        if self.capture.is_foreground():
            return True
        for _ in range(int(self.cfg["runtime"].get("focus_retries", 3))):
            try:
                self.capture.focus()
            except Exception as exc:
                self.log(f"聚焦游戏失败：{exc}")
            if self._sleep(0.2) is False:
                return False
            if self.capture.is_foreground():
                return True
        self.log(f"游戏不在前台，暂不执行{what}；请把游戏窗口切到前台")
        return False

    def _start_hotkey(self) -> None:
        def monitor():
            while not self.stop_event.is_set():
                try:
                    if ctypes.windll.user32.GetAsyncKeyState(0x7B) & 0x8000:  # F12
                        self.log("检测到 F12，准备停止……")
                        self.stop_event.set()
                        return
                except Exception:
                    return
                time.sleep(0.05)

        threading.Thread(target=monitor, daemon=True).start()

    def _start_stopfile_watch(self) -> None:
        if self.stop_file is None:
            return

        def monitor():
            while not self.stop_event.is_set():
                try:
                    if self.stop_file.exists():
                        self.log("检测到界面停止信号，准备停止……")
                        self.stop_event.set()
                        return
                except OSError:
                    pass
                time.sleep(0.08)

        threading.Thread(target=monitor, daemon=True).start()

    def _blacklist_target(self, fish: Fish) -> None:
        self.blacklist.append((time.monotonic(), fish.cx, fish.cy))
        self.blacklist = [b for b in self.blacklist if time.monotonic() - b[0] < 60.0]

    def _is_blacklisted(self, fish: Fish) -> bool:
        now = time.monotonic()
        ttl = float(self.cfg["blacklist"].get("seconds", 12.0))
        radius = float(self.cfg["blacklist"].get("radius_px", 110))
        for ts, x, y in self.blacklist:
            if now - ts <= ttl and math.hypot(fish.cx - x, fish.cy - y) <= radius:
                return True
        return False

    def _update_char(self, frame: np.ndarray | None = None) -> CharBox:
        self.char_box = fixed_character(self.cfg)
        self.char_anchor = [self.char_box.cx, self.char_box.cy]
        return self.char_box

    def _char_x(self) -> float:
        return float(self.char_box.cx) if self.char_box is not None else REF_W / 2.0

    def _is_in_front(self, fish: Fish) -> bool:
        limit = float(self.cfg["character"].get("front_y_limit", REF_H * 0.58))
        return fish.cy < limit

    # -- 增益自标定 --------------------------------------------------------
    def _update_gain(
        self,
        sent_ref_x: float,
        observed_ref_x: float | None,
        sent_ref_y: float,
        observed_ref_y: float | None,
    ) -> None:
        changed = False
        if observed_ref_x is not None and abs(sent_ref_x) >= 35.0 and abs(observed_ref_x) >= 8.0:
            if sent_ref_x * observed_ref_x > 0:
                ratio = observed_ref_x / sent_ref_x
                if 0.4 <= ratio <= 2.5:
                    new_gain = 0.55 * self.gain_x + 0.45 * ratio
                    self.gain_x = max(0.45, min(2.2, new_gain))
                    changed = True
        if observed_ref_y is not None and abs(sent_ref_y) >= 35.0 and abs(observed_ref_y) >= 8.0:
            if sent_ref_y * observed_ref_y > 0:
                ratio = observed_ref_y / sent_ref_y
                if 0.4 <= ratio <= 2.5:
                    new_gain = 0.55 * self.gain_y + 0.45 * ratio
                    self.gain_y = max(0.45, min(2.2, new_gain))
                    changed = True
        if changed:
            self.gain_samples += 1
            if self.gain_samples in (1, 5) or getattr(self.args, "debug", False):
                self.log(
                    f"瞄准增益自标定：gain_x={self.gain_x:.2f}, gain_y={self.gain_y:.2f}"
                    f"（样本 {self.gain_samples}）"
                )

    # -- 选鱼 --------------------------------------------------------------
    def _choose_target(self, fish: list[Fish], require_front: bool = True) -> Fish | None:
        candidates = [f for f in fish if not self._is_blacklisted(f)]
        if require_front:
            candidates = [f for f in candidates if self._is_in_front(f)]
        if not candidates:
            return None
        cx, cy = float(self.char_anchor[0]), float(self.char_anchor[1])
        candidates.sort(key=lambda f: (math.hypot(f.cx - cx, f.cy - cy), -f.conf))
        return candidates[0]

    @staticmethod
    def _match_fish(candidates: list[Fish], prev: Fish, max_dx: float, max_dy: float) -> Fish | None:
        best: Fish | None = None
        best_score = 1e18
        for f in candidates:
            dx = abs(f.cx - prev.cx)
            dy = abs(f.cy - prev.cy)
            if dx > max_dx or dy > max_dy:
                continue
            score = dx * dx + (dy * 2.5) ** 2
            if score < best_score:
                best_score = score
                best = f
        return best

    def _reacquire_fish(self, frame: np.ndarray, target: Fish) -> Fish | None:
        fish = self.fish_detector.detect(frame)
        best = self._match_fish(fish, target, 180, 180)
        if best is not None:
            return best
        if not fish:
            return None
        return min(fish, key=lambda f: math.hypot(f.cx - target.cx, f.cy - target.cy))

    # -- 扫描找鱼 ----------------------------------------------------------
    def _scan_for_target(self) -> Fish | None:
        if self._camera_locked:
            self.log("当前处于抛竿/等待咬钩流程，禁止转动视角")
            return None
        self._set_state("SCAN")
        turn = self.cfg["turn"]
        scan = self.cfg["scan"]
        tol = float(turn.get("tolerance_px", 28))
        direction = 1 if float(scan.get("direction", 1)) >= 0 else -1
        coarse = max(1, int(scan.get("mouse_dx", 100)))
        fine = max(1, int(scan.get("fine_mouse_dx", 25)))
        fine_zone = max(0.0, float(scan.get("fine_zone_px", 260)))
        max_turn = max(1.0, float(scan.get("max_turn_px", 6300)))
        settle = max(0.0, float(scan.get("settle", 0.12)))
        duration = float(scan.get("duration", 0.0))
        detect_wait = max(0.2, float(scan.get("detect_wait", 0.85)))

        # 取一份当前视角的检测结果
        fish, det_ts = self.fish_worker.wait_result(0.0, max(1.0, detect_wait))
        last_move_ts = 0.0
        while not self.stop_event.is_set():
            self._update_char()
            if last_move_ts > 0.0 and det_ts < last_move_ts:
                fish, det_ts = self.fish_worker.wait_result(last_move_ts, detect_wait)
                if det_ts < last_move_ts:
                    if not self._sleep(0.05):
                        return None
                    continue
            char_x = self._char_x()
            candidates = [
                f for f in fish
                if self._is_in_front(f) and not self._is_blacklisted(f)
            ]
            if candidates:
                centered = [f for f in candidates if abs(f.cx - char_x) <= tol]
                if centered:
                    return min(centered, key=lambda f: abs(f.cx - char_x))
                ahead = [f for f in candidates if (f.cx - char_x) * direction > 0]
                if ahead:
                    nearest = min(ahead, key=lambda f: abs(f.cx - char_x))
                    step = fine if abs(nearest.cx - char_x) <= fine_zone else coarse
                else:
                    step = coarse
            else:
                step = coarse
            if self._turn_since_cast + step > max_turn:
                self.stats.scan_rounds += 1
                self.log(
                    f"连续旋转超过一圈（{self._turn_since_cast + step:.0f}px）仍未成功抛竿，"
                    "停止任务"
                )
                self.stop_event.set()
                return None
            if not self._ensure_foreground("扫描视角"):
                if not self._sleep(0.2):
                    return None
                continue
            self.controller.move_rel(int(direction * step), 0, duration=duration)
            self._turn_since_cast += float(step)
            if not self._sleep(settle):
                return None
            last_move_ts = time.monotonic()
        return None

    # -- 白圈轮询 ----------------------------------------------------------
    def _poll_solid_ring(
        self,
        center: tuple[float, float],
        timeout: float,
        frame_hint: np.ndarray | None = None,
        ts_hint: float = 0.0,
        seq_hint: int = -1,
    ) -> tuple[bool, np.ndarray | None, float, int, RingInfo | None]:
        """用 CaptureHub 最新帧高频判断实线白圈；不截图、不跑 YOLO/引导线/模板。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        last_frame = frame_hint
        last_ts = ts_hint
        last_seq = seq_hint
        last_info: RingInfo | None = None
        probe_center = (float(center[0]), float(center[1]))
        while not self.stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0 and last_frame is not None:
                break
            wait_for = min(0.02, max(0.0, remaining)) if remaining > 0 else 0.0
            got = self.capture.wait_newer(after_seq=last_seq, timeout=wait_for)
            if got is None:
                if remaining <= 0:
                    break
                if not self._sleep(0.005):
                    break
                continue
            frame, ts, seq = got
            if seq != last_seq:
                last_frame, last_ts, last_seq = frame, ts, seq
                info = ring_metrics(frame, probe_center, self.cfg)
                if info.state != "none":
                    last_info = info
                    # 用拟合出的真实圆心修正下一帧的搜索中心
                    if info.axes is not None:
                        probe_center = (float(info.center[0]), float(info.center[1]))
                if info.state == "has_fish":
                    return True, frame, ts, seq, info
            if remaining <= 0:
                break
        return False, last_frame, last_ts, last_seq, last_info

    # -- 瞄准与抛竿 --------------------------------------------------------
    def _log_cast_release(self, ring_center: tuple[float, float], target: Fish) -> None:
        self.log(
            f"范围有鱼（实线白圈），松开抛竿（鱼钩圈 {ring_center[0]:.0f},{ring_center[1]:.0f}，"
            f"目标 {target.cx:.0f},{target.cy:.0f}）"
        )

    def _aim_and_cast(
        self, target: Fish, frame: np.ndarray, frame_ts: float, frame_seq: int
    ) -> tuple[bool, float]:
        aim = self.cfg["aim"]
        cast_cfg = self.cfg["cast"]
        tol = float(aim.get("tolerance_px", 30))
        max_steps = int(aim.get("max_steps", 18))
        step_wait = float(aim.get("step_wait", 0.11))
        max_step = float(aim.get("max_step_px", 280))
        settle_retries = int(aim.get("settle_retries", 4))
        settle_poll = float(aim.get("settle_poll", 0.12))
        release_poll = max(step_wait, float(aim.get("release_poll", 0.14)))
        stall_limit = int(cast_cfg.get("stall_limit", 4))
        max_none_waits = max(6, int(aim.get("max_none_waits", 18)))
        self._aim_saw_ui = False
        self._aim_release_ts = 0.0
        if not self._ensure_foreground("抛竿"):
            return False, 0.0
        self._set_state("CAST_AIM")
        self.controller.mouse_down("left")
        success = False
        release_ts = 0.0
        hit_frame_ts = 0.0
        last_err: float | None = None
        stall = 0
        ok_retries = 0
        none_waits = 0
        last_hook: tuple[float, float] | None = None
        try:
            if not self._sleep(0.08):
                return False, 0.0
            got = self.capture.wait_after(time.monotonic(), timeout=0.3)
            if got is None:
                got = self.capture.latest()
            if got is None:
                self.log("截屏失败：没有可用画面")
                return False, 0.0
            cur_frame, cur_ts, cur_seq = got
            self._update_char(cur_frame)
            for step in range(max_steps):
                if self.stop_event.is_set():
                    return False, 0.0
                # 先跟到最新帧，避免上一轮慢检测留下的旧画面参与白圈判断
                fresh = self.capture.latest()
                if fresh is not None and fresh[2] != cur_seq and fresh[1] > cur_ts:
                    cur_frame, cur_ts, cur_seq = fresh
                # 用后台慢速检测结果更新目标位置（不阻塞瞄准）
                latest = self.fish_worker.latest()
                if latest is not None and latest[1] >= cur_ts - 0.8:
                    matched = self._match_fish(latest[0], target, 260, 220)
                    if matched is not None:
                        target = matched
                ring_info: RingInfo | None = None
                ring_center: tuple[float, float] | None = None
                line: AimLine | None = None
                # 快路径：只看上一帧真实鱼钩圈附近是否已经变成实线白圈
                if last_hook is not None:
                    quick = ring_metrics(cur_frame, last_hook, self.cfg)
                    if quick.state == "has_fish":
                        ring_center = (float(quick.center[0]), float(quick.center[1]))
                        self._log_cast_release(ring_center, target)
                        release_ts = time.monotonic()
                        hit_frame_ts = cur_ts
                        success = True
                        break
                if ring_info is None:
                    line = detect_aim_line(cur_frame, self.cfg)
                    if line is not None:
                        self._aim_saw_ui = True
                    hints: list[tuple[float, float]] = []
                    if line is not None:
                        hints.extend([line.p1, line.p2])
                    if last_hook is not None:
                        hints.append(last_hook)
                    icon_match = None
                    fallback = None
                    if line is not None:
                        # 有红色引导线时先直接用它两端定位，命中白圈时不做模板匹配（省约 80ms）。
                        hook_pt, char_end, ring_info = choose_hook_endpoint(
                            cur_frame, line, self.char_box, self.cfg, target
                        )
                        if in_aim_ui_zone(hook_pt, self.cfg):
                            ring_info = None
                            ring_center = None
                            none_waits += 1
                            if none_waits > max_none_waits:
                                self.log("一直找不到鱼钩圈/引导线，放弃这一钩")
                                break
                            if not self._sleep(0.04):
                                return False, 0.0
                            continue
                        ring_center = (float(hook_pt[0]), float(hook_pt[1]))
                        last_hook = ring_center
                        self.char_anchor = list(char_end)
                        if ring_info.state == "none" and hints:
                            found = self.icon_detector.find(cur_frame, hints)
                            if found is not None and not in_aim_ui_zone(found[2], self.cfg):
                                icon_match = found
                    else:
                        if hints:
                            found = self.icon_detector.find(cur_frame, hints)
                            if found is not None and not in_aim_ui_zone(found[2], self.cfg):
                                icon_match = found
                        if icon_match is None:
                            fb = find_pink_ring_center(cur_frame, self.cfg)
                            if fb is not None and not in_aim_ui_zone(fb[0], self.cfg):
                                fallback = fb
                    if icon_match is not None:
                        kind, score, center = icon_match
                        ring_center = (float(center[0]), float(center[1]))
                        if kind == "hook":
                            last_hook = ring_center
                        if line is not None:
                            d1 = math.hypot(line.p1[0] - center[0], line.p1[1] - center[1])
                            d2 = math.hypot(line.p2[0] - center[0], line.p2[1] - center[1])
                            self.char_anchor = list(line.p2 if d1 < d2 else line.p1)
                        if kind == "star":
                            ring_info = RingInfo(
                                (int(round(center[0])), int(round(center[1]))),
                                "invalid", 0, 0, 0.0,
                            )
                        else:
                            ring_info = ring_metrics(
                                cur_frame, center, self.cfg,
                                line.mask if line is not None else None,
                            )
                        if getattr(self.args, "debug", False):
                            self.log(
                                f"图标识别：{kind} 匹配度 {score:.2f} "
                                f"中心 ({center[0]:.0f},{center[1]:.0f})"
                            )
                    elif line is None and fallback is not None:
                        ring_center, ring_info = fallback
                        ring_center = (float(ring_center[0]), float(ring_center[1]))
                        last_hook = ring_center
                    elif line is None and ring_info is None:
                        # 不对整帧做全分辨率模板搜索（耗时约 1 秒，且容易误匹配 HUD 图标）；
                        # 引导线和粉圈都还没出现时只等下一帧。
                        none_waits += 1
                        if none_waits > max_none_waits:
                            self.log("一直找不到鱼钩圈/引导线，放弃这一钩")
                            break
                        if not self._sleep(0.04):
                            return False, 0.0
                        continue
                if ring_info is None:
                    if ring_center is not None:
                        self._aim_saw_ui = True
                    ring_center = ring_center or last_hook or (target.cx, target.cy)
                    ring_info = ring_metrics(cur_frame, ring_center, self.cfg, line.mask if line else None)
                # 如果慢速检测期间画面已经更新，必须用最新帧复核白圈状态，防止拿旧帧松手。
                latest_f = self.capture.latest()
                if (
                    ring_center is not None
                    and ring_info is not None
                    and ring_info.state in ("valid", "has_fish")
                    and latest_f is not None
                    and latest_f[2] != cur_seq
                    and latest_f[1] > cur_ts + 0.02
                ):
                    cur_frame, cur_ts, cur_seq = latest_f
                    ring_info = ring_metrics(
                        cur_frame, ring_center, self.cfg,
                        line.mask if line is not None else None,
                    )
                if ring_info.state != "none":
                    none_waits = 0
                if ring_info.axes is not None and ring_info.state in ("valid", "has_fish"):
                    ring_center = (float(ring_info.center[0]), float(ring_info.center[1]))
                    last_hook = ring_center
                if ring_info.state == "has_fish":
                    self._log_cast_release(ring_center, target)
                    release_ts = time.monotonic()
                    hit_frame_ts = cur_ts
                    success = True
                    break
                if ring_info.state == "invalid":
                    self.log("显示无法抛钩（红圈/星形），目标太近/太远/在角度外")
                    break
                if ring_info.state == "none":
                    none_waits += 1
                    if none_waits > max_none_waits:
                        self.log("一直找不到白色鱼钩圈，放弃这一钩")
                        break
                    hit, f2, t2, s2, info2 = self._poll_solid_ring(
                        ring_center, max(0.10, release_poll),
                        cur_frame, cur_ts, cur_seq,
                    )
                    if hit:
                        self._log_cast_release(ring_center, target)
                        release_ts = time.monotonic()
                        hit_frame_ts = t2
                        success = True
                        break
                    if f2 is not None:
                        cur_frame, cur_ts, cur_seq = f2, t2, s2
                    continue
                ex = target.cx - ring_center[0]
                ey = target.cy - ring_center[1]
                err = math.hypot(ex, ey)
                if getattr(self.args, "debug", False):
                    self.log(
                        f"瞄准 step={step} 钩=({ring_center[0]:.0f},{ring_center[1]:.0f}) "
                        f"误差={err:.0f} 状态={ring_info.state} 白={ring_info.white} "
                        f"粉={ring_info.pink} 覆盖={ring_info.coverage:.2f} 轴={ring_info.axes}"
                    )
                if err <= tol:
                    ok_retries += 1
                    if ok_retries <= settle_retries:
                        hit, f2, t2, s2, info2 = self._poll_solid_ring(
                            ring_center, max(settle_poll, release_poll),
                            cur_frame, cur_ts, cur_seq,
                        )
                        if hit:
                            self._log_cast_release(ring_center, target)
                            release_ts = time.monotonic()
                            hit_frame_ts = t2
                            success = True
                            break
                        if f2 is not None:
                            cur_frame, cur_ts, cur_seq = f2, t2, s2
                        # 目标可能在游动：用后台结果刷新
                        latest = self.fish_worker.latest()
                        if latest is not None:
                            matched = self._match_fish(latest[0], target, 240, 200)
                            if matched is not None:
                                target = matched
                        continue
                    self.log("对准后仍然是虚线（范围无鱼），放弃这一钩")
                    break
                dx = ex
                dy = ey
                scale = max(abs(dx), abs(dy)) / max_step if max(abs(dx), abs(dy)) > max_step else 1.0
                dx /= scale
                dy /= scale
                sx, sy = self.capture.ref_scale()
                move_dx = int(round(dx * sx / max(0.45, self.gain_x)))
                move_dy = int(round(dy * sy / max(0.45, self.gain_y)))
                sent_ref_x = move_dx / max(sx, 1e-6)
                sent_ref_y = move_dy / max(sy, 1e-6)
                prev_center = (float(ring_center[0]), float(ring_center[1]))
                self.controller.move_rel(move_dx, move_dy)
                self.stats.aim_steps += 1
                predicted_center = (
                    prev_center[0] + sent_ref_x * self.gain_x,
                    prev_center[1] + sent_ref_y * self.gain_y,
                )
                last_hook = predicted_center
                hit, f2, t2, s2, info2 = self._poll_solid_ring(
                    predicted_center, release_poll, cur_frame, cur_ts, cur_seq
                )
                if hit:
                    self._log_cast_release(predicted_center, target)
                    release_ts = time.monotonic()
                    hit_frame_ts = t2
                    success = True
                    break
                if self.stop_event.is_set():
                    return False, 0.0
                if f2 is not None:
                    cur_frame, cur_ts, cur_seq = f2, t2, s2
                if info2 is not None and info2.axes is not None and info2.state in ("valid", "has_fish"):
                    obs_dx = float(info2.center[0]) - prev_center[0]
                    obs_dy = float(info2.center[1]) - prev_center[1]
                    self._update_gain(sent_ref_x, obs_dx, sent_ref_y, obs_dy)
                    last_hook = (float(info2.center[0]), float(info2.center[1]))
                if last_err is not None and err > last_err - 2.0:
                    stall += 1
                else:
                    stall = 0
                if stall >= stall_limit:
                    self.log(f"鱼钩圈推不过去（误差 {err:.0f}px，可能超出抛竿范围），放弃")
                    break
                last_err = err
            else:
                if not self.stop_event.is_set():
                    self.log(f"瞄准 {max_steps} 步仍未等到“范围有鱼”白圈，放弃这一钩")
            if success and getattr(self.args, "debug", False):
                self.log(
                    f"瞄准统计：步数={step + 1 if 'step' in locals() else 0} "
                    f"gain=({self.gain_x:.2f},{self.gain_y:.2f})"
                )
            return success, release_ts
        finally:
            self.controller.mouse_up("left")
            self._aim_release_ts = time.monotonic()
            if success and hit_frame_ts > 0:
                latency_ms = max(0.0, (release_ts - hit_frame_ts) * 1000.0)
                self.stats.release_latencies.append(latency_ms)
                self.log(f"白圈→松开左键延迟约 {latency_ms:.0f} ms")

    # -- 抛竿确认 / 等待咬钩 / 收竿 -----------------------------------------
    def _confirm_cast(self, release_ts: float) -> bool:
        cfg = self.cfg["cast"]
        wait = max(0.05, float(cfg.get("cast_verify", 0.12)))
        retries = max(1, int(cfg.get("cast_verify_retries", 2)))
        for i in range(retries):
            target_ts = release_ts + wait * (i + 1)
            got = self.capture.wait_after(target_ts, timeout=max(0.2, wait + 0.2))
            if got is None:
                continue
            frame, ts, seq = got
            line = detect_aim_line(frame, self.cfg)
            if line is None:
                if getattr(self.args, "debug", False):
                    self.log("抛竿确认：瞄准引导线已消失")
                return True
            if i < retries - 1:
                self.controller.mouse_up("left")
        self.log("抛竿确认：等待画面中仍能看到红色引导线，继续等待咬钩")
        return False

    def _left_release_casted(self, release_ts: float) -> bool:
        """瞄准失败后松开左键也可能已经实际抛竿；引导线消失说明已抛出去。"""
        if release_ts <= 0:
            return False
        cfg = self.cfg["cast"]
        wait = max(0.08, float(cfg.get("cast_verify", 0.12)))
        for i in range(3):
            target_ts = release_ts + wait * (i + 1)
            got = self.capture.wait_after(target_ts, timeout=max(0.2, wait + 0.2))
            if got is None:
                continue
            frame, _, _ = got
            if detect_aim_line(frame, self.cfg) is None:
                return True
        return False

    def _wait_bite(self, timeout: float) -> bool:
        bite_scan = max(0.01, float(self.cfg["cast"].get("bite_scan", 0.04)))
        deadline = time.monotonic() + max(0.0, timeout)
        last_log = time.monotonic()
        last_seq = -1
        last_detect = 0.0
        while time.monotonic() < deadline and not self.stop_event.is_set():
            remaining = deadline - time.monotonic()
            got = self.capture.wait_newer(
                after_seq=last_seq if last_seq >= 0 else None,
                timeout=min(0.06, max(0.01, remaining)),
            )
            if got is None:
                continue
            frame, frame_ts, seq = got
            if seq == last_seq:
                continue
            last_seq = seq
            now = time.monotonic()
            if now - last_detect < bite_scan:
                continue
            bite = self.bite_detector.detect(frame)
            last_detect = time.monotonic()
            if bite is not None:
                latency_ms = max(0.0, (last_detect - frame_ts) * 1000.0)
                self.stats.bite_latencies.append(latency_ms)
                self.log(
                    f"检测到咬钩（匹配度 {bite[0]:.2f}），点按左键收竿"
                    f"（识别耗时约 {latency_ms:.0f} ms）"
                )
                return True
            if last_detect - last_log > 10.0:
                remain = deadline - last_detect
                self.log(f"等待咬钩中，还剩 {remain:.0f} 秒")
                last_log = last_detect
        return False

    def _reel_timeout(self) -> None:
        cast_cfg = self.cfg["cast"]
        if self.stop_event.is_set():
            return
        if not bool(cast_cfg.get("timeout_reel_click", True)):
            return
        if not self._ensure_foreground("收回鱼线"):
            return
        self.log("等待咬钩超时，点一下左键收回鱼线")
        self.controller.click_left(float(cast_cfg.get("timeout_reel_hold", 0.12)))
        self._sleep(float(cast_cfg.get("timeout_reel_wait", 1.0)))

    def _catch(self) -> bool:
        cast_cfg = self.cfg["cast"]
        if not self._ensure_foreground("收竿"):
            self.log("咬钩时游戏不在前台，跳过收竿")
            return False
        self._set_state("REEL")
        mode = str(cast_cfg.get("reel_mode", "tap")).lower()
        if mode == "hold":
            hold = float(cast_cfg.get("hold_left_seconds", 4.0))
            ok = self.controller.hold_left(hold, self.stop_event)
            if not ok:
                return False
            self.log(f"按住左键 {hold:.1f} 秒收竿完成（兼容旧配置）")
        else:
            hold = float(cast_cfg.get("reel_tap_hold", 0.08))
            self.controller.click_left(hold)
            self.log("点按左键收竿完成（河鱼无需红线/断线确认）")
        self.stats.catches += 1
        self._set_state("SETTLE")
        if not self._sleep(float(cast_cfg.get("after_catch", 1.2))):
            return False
        return True

    # -- 主循环 ------------------------------------------------------------
    def _run_once(self) -> bool:
        if self.stop_event.is_set():
            return False
        self._set_state("PRECHECK")
        latest = self.capture.latest(max_age=1.5)
        if latest is None:
            self.log("截屏失败：" + (self.capture.error or "等待游戏画面超时"))
            self._sleep(0.8)
            return False
        target = self._scan_for_target()
        if target is None:
            return False
        if self.stop_event.is_set():
            return False
        # 从按 W 转向开始到收竿结束，锁住镜头，只允许瞄准/抛竿流程改鼠标。
        self._camera_locked = True
        try:
            self._set_state("AIM_LOCK")
            if not self._ensure_foreground("转向"):
                return False
            self.log(
                f"目标鱼 #{self.stats.casts + 1}：位置 ({target.cx:.0f},{target.cy:.0f})，"
                f"置信度 {target.conf:.2f}"
            )
            tap_seconds = float(self.cfg["turn"].get("tap_w_seconds", 0.08))
            self.log("视角已对准，点按一下 W 键转向")
            self.controller.press_key("w", duration=tap_seconds)
            w_ts = time.monotonic()
            got = self.capture.wait_after(w_ts, timeout=0.5)
            if got is None:
                got = self.capture.latest()
            if got is None:
                self.log("截屏失败：转向后没有画面")
                return False
            frame, frame_ts, frame_seq = got
            fish2, det_ts = self.fish_worker.wait_result(w_ts, timeout=0.8)
            if det_ts < w_ts:
                # 后台结果还没跟上 W 之后的画面：只在这一处同步重检一次
                fish2 = self.fish_detector.detect(frame)
            target2 = self._match_fish(fish2, target, 600, 300)
            if target2 is None:
                target2 = self._choose_target(fish2, require_front=True)
            if target2 is None:
                self.log("转向后目标鱼不见了，重新找")
                self.stats.turn_failures += 1
                return False
            self.log(f"目标鱼现在位于 ({target2.cx:.0f},{target2.cy:.0f})，开始长按左键瞄准")
            ok, release_ts = self._aim_and_cast(target2, frame, frame_ts, frame_seq)
            if not ok:
                if self.stop_event.is_set():
                    return False
                self.stats.aim_failures += 1
                self._blacklist_target(target2)
                # 长按左键后松开本身就会抛竿；即使没识别到白圈，也不能直接回去转视角，
                # 否则会变成“抛竿后还在转镜头、鱼咬钩也不提竿”。
                cast_after_fail = False
                if self._aim_saw_ui and self._aim_release_ts > 0:
                    cast_after_fail = self._left_release_casted(self._aim_release_ts)
                if not cast_after_fail:
                    self._set_state("RECOVER")
                    return False
                release_ts = self._aim_release_ts
                self.log("瞄准未锁定白圈，但松开左键已实际抛竿；直接等待咬钩，不再转动视角")
            if self.stop_event.is_set():
                return False
            self.stats.casts += 1
            self._turn_since_cast = 0.0
            self._set_state("CAST_VERIFY")
            self._confirm_cast(release_ts)
            if not self._sleep(float(self.cfg["cast"].get("after_cast", 0.4))):
                return False
            self._set_state("WAIT_BITE")
            timeout = float(self.cfg["cast"].get("bite_timeout", 60.0))
            self.log(f"已抛竿，等待咬钩（最多 {timeout:.0f} 秒）")
            if self._wait_bite(timeout):
                self.stats.bites += 1
                if self._catch():
                    self.blacklist.clear()
                    return True
                self._set_state("RECOVER")
                return False
            if self.stop_event.is_set():
                return False
            self.stats.timeouts += 1
            self.log(f"{timeout:.0f} 秒内没有咬钩，重新定位")
            self._set_state("RECOVER")
            self._reel_timeout()
            return False
        finally:
            self._camera_locked = False

    def run(self, minutes: float, once: bool) -> None:
        self.capture.refresh_window()
        if self.capture.window is None:
            self.log("找不到《星布谷地》窗口。请先启动游戏并进入钓鱼点位。")
            return
        if privilege_gap(self.capture, self.log):
            return
        self._start_hotkey()
        self._start_stopfile_watch()
        deadline = time.monotonic() + minutes * 60.0 if minutes and minutes > 0 else None
        if not self.args.no_minimize:
            self._minimize_console()
        self.capture.start()
        self.fish_worker.start()
        self._worker_started = True
        self._ensure_foreground("启动")
        self._set_state("SCAN")
        if self.state_writer is not None:
            self.state_writer.start_heartbeat()
        if self.fish_detector.backend == "onnx":
            self.log("定点钓鱼 2.0 已启动：单抓帧 + ONNX 后台找鱼 + 快速白圈轮询；F12 随时急停。")
        else:
            self.log("定点钓鱼 2.0 已启动：单抓帧 + PyTorch 后台找鱼 + 快速白圈轮询；F12 随时急停。")
        try:
            while not self.stop_event.is_set():
                if deadline is not None and time.monotonic() >= deadline:
                    self.log("达到设定运行时间，停止")
                    break
                try:
                    caught = self._run_once()
                except CaptureError as exc:
                    self.log(f"截屏失败：{exc}")
                    if not self._sleep(1.0):
                        break
                    continue
                except Exception as exc:
                    self.log(f"运行异常：{type(exc).__name__}: {exc}")
                    self.log(traceback.format_exc().strip().replace("\n", " | "))
                    if not self._sleep(0.8):
                        break
                    continue
                if caught:
                    if once:
                        self.log("--once：已成功收竿一次，停止")
                        break
                    if not self._sleep(0.2):
                        break
        finally:
            self.controller.stop_all()
            self._set_state("STOPPED")
            if self.state_writer is not None:
                self.state_writer.stop_heartbeat()
            if self._worker_started:
                self.fish_worker.stop()
                self._worker_started = False
            self.capture.close()
            self.log("已停止。" + self.stats.summary())
            if self._console_minimized:
                self._restore_console()

    def _minimize_console(self) -> None:
        try:
            hwnd = kernel32.GetConsoleWindow()
            if hwnd:
                user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                self._console_minimized = True
                time.sleep(0.3)
        except Exception:
            pass

    def _restore_console(self) -> None:
        try:
            hwnd = kernel32.GetConsoleWindow()
            if hwnd:
                user32.ShowWindow(hwnd, 9)
        except Exception:
            pass

    def close(self) -> None:
        self.capture.close()

# ---------------------------------------------------------------------------
# 检查/调试
# ---------------------------------------------------------------------------
def annotate(frame: np.ndarray, fish: list[Fish], char_box: CharBox | None,
             target: Fish | None = None) -> np.ndarray:
    vis = frame.copy()
    for i, f in enumerate(fish):
        color = (0, 0, 255) if f is target else (0, 255, 0)
        cv2.rectangle(vis, (int(f.x1), int(f.y1)), (int(f.x2), int(f.y2)), color, 2)
        cv2.putText(vis, f"{i}:{f.conf:.2f}", (int(f.x1), max(16, int(f.y1) - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)
    if char_box is not None:
        cv2.rectangle(vis, (char_box.x, char_box.y),
                      (char_box.x + char_box.w, char_box.y + char_box.h), (0, 255, 255), 2)
        cv2.putText(vis, "center(fixed)", (char_box.x, max(16, char_box.y - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 2, cv2.LINE_AA)
    return vis


def privilege_gap(capture: GameCapture, logger: Logger) -> bool:
    """游戏比脚本权限高时返回 True，并说明原因。"""
    if capture.window is None:
        return False
    game_rid = process_integrity_rid(window_pid(capture.window.hwnd))
    self_rid = process_integrity_rid(os.getpid())
    if game_rid is not None and self_rid is not None and game_rid > self_rid:
        logger(
            "权限不足：游戏以管理员权限运行，而脚本是普通权限。"
            "Windows 会拦截普通权限程序发往游戏的键鼠输入。"
            "请关闭这个窗口，右键“BetterPP.exe” → 以管理员身份运行。"
        )
        return True
    if game_rid is None or self_rid is None:
        logger(
            f"权限检查未完成（游戏 RID={game_rid}，脚本 RID={self_rid}）；"
            "如果无法控制游戏，请用管理员身份运行 BetterPP.exe。"
        )
    else:
        logger(f"权限检查通过（游戏 RID={game_rid}，脚本 RID={self_rid}）")
    return False


def control_test(cfg: dict, logger: Logger) -> int:
    """转一点视角，保存前后截图，确认鼠标输入确实到达游戏。"""
    capture = GameCapture(cfg)
    controller = GameController(cfg)
    if capture.window is None:
        logger("找不到《星布谷地》窗口。请先启动游戏。")
        capture.close()
        return 2
    try:
        if privilege_gap(capture, logger):
            return 3
        capture.focus()
        time.sleep(0.3)
        before = capture.grab()
        cb1 = fixed_character(cfg)
        controller.move_rel(200, 0, duration=0.15)
        time.sleep(0.5)
        after = capture.grab()
        cb2 = fixed_character(cfg)
        # 中间区域（排除顶部/底部 UI）的平均亮度差
        h, w = before.shape[:2]
        y0, y1 = int(h * 0.15), int(h * 0.85)
        x0, x1 = int(w * 0.20), int(w * 0.82)
        diff = float(
            np.abs(
                before[y0:y1, x0:x1].astype(np.int16)
                - after[y0:y1, x0:x1].astype(np.int16)
            ).mean()
        )
        logger(f"人物：固定游戏窗口画面中心 ({cb1.cx},{cb1.cy})，不再识别")
        logger(f"画面中间区域平均差值={diff:.3f}")
        out_dir = Path(cfg.get("log_dir", "auto_fish_logs"))
        if not out_dir.is_absolute():
            out_dir = ROOT / out_dir
        imwrite_unicode(out_dir / "control_before.jpg", before)
        imwrite_unicode(out_dir / "control_after.jpg", after)
        # 把视角转回去，尽量不改变用户当前画面
        controller.move_rel(-200, 0, duration=0.15)
        time.sleep(0.4)
        moved_char = False
        worked = diff > 2.0 or moved_char
        logger(
            "鼠标输入测试：" + ("已到达游戏" if worked else "可能没有生效（看 control_before/after.jpg 对比）")
        )
        return 0 if worked else 4
    except Exception as exc:
        logger(f"control-test 失败：{type(exc).__name__}: {exc}")
        return 1
    finally:
        controller.stop_all()
        capture.close()


def check_mode(cfg: dict, args, logger: Logger) -> int:
    model = FishDetector(cfg, logger)
    if args.check_image:
        frame = imread_unicode(args.check_image)
        if frame.shape[1] != REF_W or frame.shape[0] != REF_H:
            frame = cv2.resize(frame, (REF_W, REF_H), interpolation=cv2.INTER_AREA)
        capture = None
    else:
        capture = GameCapture(cfg)
        if capture.window is None:
            logger("找不到《星布谷地》窗口。请先启动游戏。")
            return 2
        try:
            capture.focus()
        except Exception as exc:
            logger(f"聚焦游戏失败：{exc}")
        try:
            frame = capture.grab()
        except Exception as exc:
            logger(f"截屏失败：{exc}")
            capture.close()
            return 2
    fish = model.detect(frame)
    char_box = fixed_character(cfg)
    vis = annotate(frame, fish, char_box)
    out = Path(cfg["log_dir"]) / f"check_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
    if not out.is_absolute():
        out = ROOT / out
    imwrite_unicode(out, vis)
    logger(f"检测到 {len(fish)} 条鱼影：")
    for i, f in enumerate(fish):
        logger(f"  #{i} center=({f.cx:.0f},{f.cy:.0f}) box=({f.x1:.0f},{f.y1:.0f},{f.x2:.0f},{f.y2:.0f}) conf={f.conf:.3f}")
    logger(f"人物：固定游戏窗口画面中心 ({char_box.cx},{char_box.cy})，不再识别人物")
    logger(f"标注图已保存：{out}")
    if capture is not None:
        capture.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="星布谷地固定点位自动钓鱼")
    parser.add_argument("--config", default="auto_fish_config.json", help="配置文件")
    parser.add_argument("--minutes", type=float, default=None, help="运行分钟数，0=一直运行")
    parser.add_argument("--once", action="store_true", help="成功上鱼一条后停止")
    parser.add_argument("--check", action="store_true", help="只看当前画面并保存标注图，不按键")
    parser.add_argument("--check-image", default=None, help="离线检查一张图片")
    parser.add_argument("--control-test", action="store_true",
                        help="测试用：转动一点视角并保存前后截图，确认键鼠输入能到达游戏")
    parser.add_argument("--stop-file", default=None,
                        help="外部停止信号文件：文件出现时自动停止（供界面使用）")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--no-minimize", action="store_true", help="运行时不最小化控制台")
    parser.add_argument("--conf", type=float, default=None, help="临时覆盖鱼影置信度阈值")
    parser.add_argument("--imgsz", type=int, default=None, help="临时覆盖推理分辨率")
    parser.add_argument("--print-config", action="store_true")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = ROOT / config_path
    cfg = load_config(config_path)
    if args.conf is not None:
        cfg["infer"]["conf"] = args.conf
    if args.imgsz is not None:
        cfg["infer"]["imgsz"] = args.imgsz
    if args.print_config:
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
        return 0
    log_dir = Path(cfg.get("log_dir", "auto_fish_logs"))
    if not log_dir.is_absolute():
        log_dir = ROOT / log_dir
    logger = Logger(log_dir, f"auto_fish_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log")
    logger(f"日志文件：{logger.path}")
    try:
        if args.check or args.check_image:
            return check_mode(cfg, args, logger)
        if args.control_test:
            return control_test(cfg, logger)
        minutes = args.minutes if args.minutes is not None else float(
            cfg["runtime"].get("default_minutes", 0)
        )
        bot = AutoFisher(cfg, args, logger)
        try:
            if bot.capture.window is None:
                logger("找不到《星布谷地》窗口。请先启动游戏并进入钓鱼点位。")
                return 2
            bot.run(minutes, args.once)
        finally:
            bot.close()
        return 0
    except KeyboardInterrupt:
        logger("收到 Ctrl+C，停止")
        return 0
    except Exception as exc:
        logger(f"启动失败：{type(exc).__name__}: {exc}")
        logger(traceback.format_exc().strip().replace("\n", " | "))
        return 1
    finally:
        logger.close()


if __name__ == "__main__":
    raise SystemExit(main())
