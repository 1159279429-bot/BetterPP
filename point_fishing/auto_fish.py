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

运行环境：由 BetterPP 首次运行时自动检测/安装，也可用 --python 指定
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
        "imgsz": 1280,
        "night_imgsz": 1536,
        "conf": 0.35,
        "night_conf": 0.30,
        "iou": 0.5,
        "device": "0",
        "max_det": 30,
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
        "hold_left_seconds": 4.0,
        "after_cast": 0.4,
        "after_catch": 1.2,
        "timeout_reel_click": True,
        "timeout_reel_hold": 0.12,
        "timeout_reel_wait": 1.0,
        "stall_limit": 4,
    },
    "bite": {
        "template": "bite_hook.png",
        "threshold": 0.80,
        "scales": [0.72, 0.75, 0.78],
    },
    "scan": {
        "direction": 1,
        "mouse_dx": 100,
        "full_turn_px": 5040,
        "fine_mouse_dx": 25,
        "fine_zone_px": 260,
        "duration": 0.0,
        "settle": 0.12,
    },
    "blacklist": {"seconds": 12.0, "radius_px": 110},
    "input": {"mouse_steps": 1, "move_duration": 0.0},
    "runtime": {
        "default_minutes": 0,
        "minimize_console": True,
        "focus_retries": 3,
    },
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


class FishDetector:
    def __init__(self, cfg: dict, logger: Logger):
        from ultralytics import YOLO

        self.cfg = cfg
        self.log = logger
        model_path = Path(cfg["model"])
        if not model_path.is_absolute():
            model_path = ROOT / model_path
        if not model_path.exists():
            raise FileNotFoundError(f"模型不存在：{model_path}")
        self.model = YOLO(str(model_path))
        self.device = str(cfg["infer"].get("device", "0"))
        try:
            import torch

            if self.device != "cpu" and not torch.cuda.is_available():
                self.log("CUDA 不可用，鱼影检测改用 CPU（会慢很多）")
                self.device = "cpu"
        except Exception:
            self.device = "cpu"
        self.log(f"已加载模型：{model_path.name}（device={self.device}）")
        self.night_detector = NightBlobDetector(cfg)
        self._last_fallback_log = 0.0

    def detect(self, frame: np.ndarray) -> list[Fish]:
        infer = self.cfg["infer"]
        night = self.night_detector.is_night(frame)
        conf = float(infer.get("conf", 0.35))
        imgsz = int(infer.get("imgsz", 1280))
        if night:
            conf = min(conf, float(infer.get("night_conf", conf)))
            imgsz = int(infer.get("night_imgsz", imgsz))
        try:
            result = self.model.predict(
                frame,
                imgsz=imgsz,
                conf=conf,
                iou=float(infer.get("iou", 0.5)),
                device=self.device,
                verbose=False,
                max_det=int(infer.get("max_det", 30)),
            )[0]
        except Exception as exc:
            self.log(f"鱼影检测异常：{type(exc).__name__}: {exc}")
            result = None
        roi = self.cfg["fish"].get("roi", [0, 0, REF_W, REF_H])
        rx0, ry0, rx1, ry1 = [int(v) for v in roi]
        min_box = float(self.cfg["fish"].get("min_box", 10))
        max_box = float(self.cfg["fish"].get("max_box", 420))
        excludes = self.cfg["fish"].get("ui_exclude", [])
        fish: list[Fish] = []
        if result is not None and result.boxes is not None and len(result.boxes) > 0:
            boxes = result.boxes.xyxy.cpu().numpy()
            confs = result.boxes.conf.cpu().numpy()
            for xyxy, conf in zip(boxes, confs):
                x1, y1, x2, y2 = [float(v) for v in xyxy]
                cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                if not (rx0 <= cx <= rx1 and ry0 <= cy <= ry1):
                    continue
                if any(x0 <= cx <= x1_ and y0 <= cy <= y1_ for x0, y0, x1_, y1_ in excludes):
                    continue
                w, h = x2 - x1, y2 - y1
                if w < min_box or h < min_box or w > max_box or h > max_box:
                    continue
                fish.append(Fish(x1, y1, x2, y2, float(conf)))
        if not fish and self.night_detector.enabled and night:
            fallback = self.night_detector.detect(frame)
            if fallback:
                fish = fallback
                now = time.monotonic()
                if now - self._last_fallback_log > 15.0:
                    self.log(
                        f"YOLO 在夜景下未检出鱼，夜间轮廓备用检测补充 {len(fallback)} 条候选"
                    )
                    self._last_fallback_log = now
        fish.sort(key=lambda f: -f.conf)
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
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white, 8)
    pts = []
    for i in range(1, n):
        if int(stats[i, 4]) >= 6:
            ys, xs = np.nonzero(labels == i)
            pts.append(np.stack([xs, ys], 1))
    white_count = int(sum(len(p) for p in pts))
    pink_count = int((pink > 0).sum())
    coverage = 0.0
    axes: tuple[float, float] | None = None
    if white_count >= 100:
        points = np.concatenate(pts).astype(np.float32)
        try:
            (ex, ey), (ew, eh), angle = cv2.fitEllipse(points)
            a, b = ew / 2.0, eh / 2.0
            if a > 5 and b > 5:
                theta = math.radians(angle)
                dx = points[:, 0] - ex
                dy = points[:, 1] - ey
                rx = dx * math.cos(theta) + dy * math.sin(theta)
                ry = -dx * math.sin(theta) + dy * math.cos(theta)
                rr = np.sqrt((rx / a) ** 2 + (ry / b) ** 2)
                sel = (rr > 0.72) & (rr < 1.28)
                if int(sel.sum()) > 20:
                    angs = np.degrees(np.arctan2(ry[sel], rx[sel])) % 360
                    bins = np.zeros(360, dtype=bool)
                    bins[angs.astype(int) % 360] = True
                    coverage = float(bins.mean())
                    axes = (float(ew), float(eh))
        except cv2.error:
            pass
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
    if pink_count >= pink_min and white_count < 300:
        state = "invalid"
    elif white_count >= min_white and coverage >= solid_cov and axes and ring_ratio_ok and max(axes) >= 100:
        state = "has_fish"
    elif white_count >= min_white and coverage >= 0.30 and axes and ring_ratio_ok and max(axes) >= 80:
        state = "valid"
    else:
        state = "none"
    return RingInfo((cx, cy), state, white_count, pink_count, coverage, axes)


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
    def __init__(self, cfg: dict):
        self.cfg = cfg
        path = Path(cfg["bite"].get("template", "bite_hook.png"))
        if not path.is_absolute():
            path = ROOT / path
        self.template = imread_unicode(path)
        self.threshold = float(cfg["bite"].get("threshold", 0.80))
        self.scales = [float(x) for x in cfg["bite"].get("scales", [0.72, 0.75, 0.78])]

    def detect(self, frame: np.ndarray) -> tuple[float, tuple[int, int, int, int]] | None:
        target_w = 960
        factor = target_w / frame.shape[1]
        small = cv2.resize(frame, (target_w, int(round(frame.shape[0] * factor))),
                           interpolation=cv2.INTER_AREA)
        best: tuple[float, tuple[int, int], int, int] | None = None
        for scale in self.scales:
            tpl = cv2.resize(self.template, None, fx=scale * factor, fy=scale * factor)
            if tpl.shape[0] >= small.shape[0] or tpl.shape[1] >= small.shape[1]:
                continue
            result = cv2.matchTemplate(small, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            if best is None or max_val > best[0]:
                best = (float(max_val), max_loc, tpl.shape[1], tpl.shape[0])
        if best is None or best[0] < self.threshold:
            return None
        score, (x, y), tw, th = best
        inv = 1.0 / factor
        return score, (int(round(x * inv)), int(round(y * inv)),
                       int(round(tw * inv)), int(round(th * inv)))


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

    def summary(self) -> str:
        elapsed = (time.monotonic() - self.started_at) / 60.0
        return (
            f"运行 {elapsed:.1f} 分钟，抛竿 {self.casts} 次，咬钩 {self.bites} 次，"
            f"上鱼 {self.catches} 次，等咬钩超时 {self.timeouts} 次，"
            f"对准/抛竿失败 {self.aim_failures} 次，转向失败 {self.turn_failures} 次，"
            f"扫描 {self.scan_rounds} 轮"
        )


class AutoFisher:
    def __init__(self, cfg: dict, args, logger: Logger):
        self.cfg = cfg
        self.args = args
        self.log = logger
        self.capture = GameCapture(cfg)
        self.controller = GameController(cfg)
        self.fish_detector = FishDetector(cfg, logger)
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

    # -- 基础 --------------------------------------------------------------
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

    def _grab(self) -> np.ndarray:
        return self.capture.grab()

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

        t = threading.Thread(target=monitor, daemon=True)
        t.start()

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
        # 人物固定在“游戏窗口客户区画面”的正中央，不是显示器屏幕中心。
        self.char_box = fixed_character(self.cfg)
        self.char_anchor = [self.char_box.cx, self.char_box.cy]
        return self.char_box

    def _char_x(self) -> float:
        return float(self.char_box.cx) if self.char_box is not None else REF_W / 2.0

    def _is_in_front(self, fish: Fish) -> bool:
        """粗略判断鱼是否在人物前方（屏幕上在人物上半身以上）。"""
        limit = float(self.cfg["character"].get("front_y_limit", REF_H * 0.58))
        return fish.cy < limit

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

    # -- 找鱼 --------------------------------------------------------------
    def _find_centered_fish(self, fish: list[Fish]) -> Fish | None:
        """始终朝同一方向旋转，直到有鱼影进入人物正前方。

        连续转满 360° 仍未发现任何鱼影时，直接停止整个定点钓鱼任务。
        360° 用鼠标水平位移量换算，可在 scan.full_turn_px 里调节。
        """
        turn = self.cfg["turn"]
        scan = self.cfg["scan"]
        tol = float(turn.get("tolerance_px", 28))
        direction = 1 if float(scan.get("direction", 1)) >= 0 else -1
        coarse = max(1, int(scan.get("mouse_dx", 100)))
        fine = max(1, int(scan.get("fine_mouse_dx", 25)))
        fine_zone = max(0.0, float(scan.get("fine_zone_px", 260)))
        full_turn = max(1.0, float(scan.get("full_turn_px", 5040)))
        settle = max(0.0, float(scan.get("settle", 0.12)))
        duration = float(scan.get("duration", 0.0))
        rotated_without_fish = 0.0
        while not self.stop_event.is_set():
            char_x = self._char_x()
            candidates = [
                f for f in fish
                if self._is_in_front(f) and not self._is_blacklisted(f)
            ]
            if candidates:
                centered = [
                    f for f in candidates
                    if abs(f.cx - char_x) <= tol
                ]
                if centered:
                    return min(centered, key=lambda f: abs(f.cx - char_x))
                # 只追“扫描方向上前方”的鱼；已经在另一侧的鱼不回头找，
                # 继续同向旋转一圈自然会再次遇到它。
                ahead = [
                    f for f in candidates
                    if (f.cx - char_x) * direction > 0
                ]
                if ahead:
                    nearest = min(ahead, key=lambda f: abs(f.cx - char_x))
                    step = fine if abs(nearest.cx - char_x) <= fine_zone else coarse
                else:
                    step = coarse
            else:
                step = coarse
            if not self._ensure_foreground("扫描视角"):
                if not self._sleep(0.2):
                    return None
                continue
            self.controller.move_rel(int(direction * step), 0, duration=duration)
            rotated_without_fish += float(step)
            if not self._sleep(settle):
                return None
            frame = self._grab()
            self._update_char(frame)
            fish = self.fish_detector.detect(frame)
            if fish:
                # 这一圈里见到过鱼影，就重新开始累计“无鱼旋转量”。
                rotated_without_fish = 0.0
                continue
            if rotated_without_fish >= full_turn:
                self.stats.scan_rounds += 1
                self.log("连续旋转 360° 未发现鱼影，停止任务")
                self.stop_event.set()
                return None
        return None

    # -- 抛竿 --------------------------------------------------------------
    def _log_cast_release(
        self, ring_center: tuple[float, float], target: Fish
    ) -> None:
        self.log(
            f"范围有鱼（实线白圈），松开抛竿（鱼钩圈 {ring_center[0]:.0f},{ring_center[1]:.0f}，"
            f"目标 {target.cx:.0f},{target.cy:.0f}）"
        )

    def _poll_solid_ring(
        self, center: tuple[float, float], timeout: float
    ) -> tuple[bool, np.ndarray | None, RingInfo | None]:
        """鼠标移动后高频轮询白圈：一旦变成实线白圈立即返回，省去引导线/图标匹配耗时。"""
        deadline = time.monotonic() + max(0.0, float(timeout))
        last_frame: np.ndarray | None = None
        while not self.stop_event.is_set():
            last_frame = self._grab()
            self._update_char(last_frame)
            info = ring_metrics(last_frame, center, self.cfg)
            if info.state == "has_fish":
                return True, last_frame, info
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if not self._sleep(min(0.01, remaining)):
                break
        return False, last_frame, None

    def _aim_and_cast(self, target: Fish, frame: np.ndarray) -> bool:
        aim = self.cfg["aim"]
        cast_cfg = self.cfg["cast"]
        tol = float(aim.get("tolerance_px", 30))
        max_steps = int(aim.get("max_steps", 18))
        step_wait = float(aim.get("step_wait", 0.11))
        max_step = float(aim.get("max_step_px", 280))
        duration = float(aim.get("mouse_duration", 0.08))
        settle_retries = int(aim.get("settle_retries", 4))
        settle_poll = float(aim.get("settle_poll", 0.12))
        release_poll = max(step_wait, float(aim.get("release_poll", 0.14)))
        stall_limit = int(cast_cfg.get("stall_limit", 4))
        if not self._ensure_foreground("抛竿"):
            return False
        self.controller.mouse_down("left")
        success = False
        last_err: float | None = None
        stall = 0
        ok_state_retries = 0
        none_waits = 0
        last_hook: tuple[float, float] | None = None
        try:
            if not self._sleep(0.10):
                return False
            cur_frame = self._grab()
            self._update_char(cur_frame)
            for step in range(max_steps):
                if self.stop_event.is_set():
                    return False
                # 低延迟快路径：先只看已知鱼钩圈附近是否已是实线白圈，命中立刻松开左键。
                if last_hook is not None:
                    quick_info = ring_metrics(cur_frame, last_hook, self.cfg)
                    if quick_info.state == "has_fish":
                        self._log_cast_release(last_hook, target)
                        success = True
                        break
                line = detect_aim_line(cur_frame, self.cfg)
                ring_info: RingInfo | None = None
                hook_pt: tuple[float, float] | None = None
                ring_center: tuple[float, float] | None = None
                hints: list[tuple[float, float]] = []
                if line is not None:
                    hints.extend([line.p1, line.p2])
                if last_hook is not None:
                    hints.append(last_hook)
                icon_match = (
                    self.icon_detector.find(cur_frame, hints)
                    if hints
                    else self.icon_detector.find(cur_frame, None)
                )
                fallback = None
                if icon_match is None and line is None:
                    fallback = find_pink_ring_center(cur_frame, self.cfg)
                    if fallback is None:
                        # 兜底用半分辨率全屏 icon 匹配，避免全尺寸多尺度匹配耗时约 1 秒。
                        icon_match = self.icon_detector.find(cur_frame, None, downscale=0.5)
                if icon_match is not None:
                    kind, score, center = icon_match
                    hook_pt = center
                    if kind == "hook":
                        last_hook = center
                    if line is not None:
                        d1 = math.hypot(line.p1[0] - center[0], line.p1[1] - center[1])
                        d2 = math.hypot(line.p2[0] - center[0], line.p2[1] - center[1])
                        char_end = line.p2 if d1 < d2 else line.p1
                        self.char_anchor = list(char_end)
                    if kind == "star":
                        ring_info = RingInfo(
                            (int(round(center[0])), int(round(center[1]))),
                            "invalid", 0, 0, 0.0,
                        )
                    else:
                        ring_info = ring_metrics(
                            cur_frame, center, self.cfg, line.mask if line is not None else None
                        )
                    if self.args.debug:
                        self.log(f"图标识别：{kind} 匹配度 {score:.2f} 中心 ({center[0]:.0f},{center[1]:.0f})")
                elif line is not None:
                    hook_pt, char_end, ring_info = choose_hook_endpoint(
                        cur_frame, line, self.char_box, self.cfg, target
                    )
                    self.char_anchor = list(char_end)
                else:
                    if fallback is None:
                        fallback = find_pink_ring_center(cur_frame, self.cfg)
                    if fallback is None:
                        # 可能还没出现鱼钩圈：等一会儿再试
                        if step < 3:
                            if not self._sleep(0.10):
                                return False
                            cur_frame = self._grab()
                            self._update_char(cur_frame)
                            continue
                        self.log("找不到鱼钩圈/引导线")
                        break
                    ring_center, ring_info = fallback
                    hook_pt = ring_center
                if ring_info is None:
                    ring_info = ring_metrics(cur_frame, hook_pt, self.cfg, line.mask if line else None)
                ring_center = hook_pt
                ex = target.cx - ring_center[0]
                ey = target.cy - ring_center[1]
                err = math.hypot(ex, ey)
                state = ring_info.state
                if self.args.debug:
                    self.log(
                        f"瞄准 step={step} 钩=({ring_center[0]:.0f},{ring_center[1]:.0f}) "
                        f"误差={err:.0f} 状态={state} 白={ring_info.white} 粉={ring_info.pink} "
                        f"覆盖={ring_info.coverage:.2f} 轴={ring_info.axes}"
                    )
                # 实线白圈（范围有鱼）就立刻松开抛竿；不需要把钩圈中心精确压在目标鱼身上。
                if state == "has_fish":
                    success = True
                    self._log_cast_release(ring_center, target)
                    break
                if state == "invalid":
                    self.log("显示无法抛钩（红圈/星形），目标太近/太远/在角度外")
                    break
                if state == "none":
                    # 圈还没出现/识别不到时不要移动鼠标，避免误把镜头拖动。
                    none_waits += 1
                    if none_waits > 8:
                        self.log("一直找不到白色鱼钩圈，放弃这一钩")
                        break
                    hit, polled_frame, _ = self._poll_solid_ring(ring_center, max(0.10, release_poll))
                    if hit:
                        self._log_cast_release(ring_center, target)
                        success = True
                        break
                    if polled_frame is not None:
                        cur_frame = polled_frame
                    else:
                        if not self._sleep(0.10):
                            return False
                        cur_frame = self._grab()
                        self._update_char(cur_frame)
                    continue
                if err <= tol:
                    # 虚线“范围无鱼”：可能鱼在游动或假目标，重新看鱼的位置
                    ok_state_retries += 1
                    if ok_state_retries <= settle_retries:
                        hit, polled_frame, _ = self._poll_solid_ring(
                            ring_center, max(settle_poll, release_poll)
                        )
                        if hit:
                            self._log_cast_release(ring_center, target)
                            success = True
                            break
                        if polled_frame is not None:
                            cur_frame = polled_frame
                        else:
                            if not self._sleep(settle_poll):
                                return False
                            cur_frame = self._grab()
                        self._update_char(cur_frame)
                        new_target = self._reacquire_fish(cur_frame, target)
                        if new_target is not None:
                            target = new_target
                        continue
                    self.log("对准后仍然是虚线（范围无鱼），放弃这一钩")
                    break
                # 还没对准：拖动鼠标，让鱼钩圈向鱼靠近
                dx = ex
                dy = ey
                scale = max(abs(dx), abs(dy)) / max_step if max(abs(dx), abs(dy)) > max_step else 1.0
                dx /= scale
                dy /= scale
                sx, sy = self.capture.ref_scale()
                move_dx = int(round(dx * sx))
                move_dy = int(round(dy * sy))
                self.controller.move_rel(move_dx, move_dy, duration=duration)
                # 预测移动后的新圈心；紧接着高频轮询，白圈一出现立即松开左键抛竿。
                predicted_center = (
                    ring_center[0] + move_dx / max(sx, 1e-6),
                    ring_center[1] + move_dy / max(sy, 1e-6),
                )
                last_hook = predicted_center
                hit, polled_frame, _ = self._poll_solid_ring(predicted_center, release_poll)
                if hit:
                    self._log_cast_release(predicted_center, target)
                    success = True
                    break
                if self.stop_event.is_set():
                    return False
                if polled_frame is not None:
                    cur_frame = polled_frame
                else:
                    if not self._sleep(step_wait):
                        return False
                    cur_frame = self._grab()
                    self._update_char(cur_frame)
                if last_err is not None and err > last_err - 2.0:
                    stall += 1
                else:
                    stall = 0
                if stall >= stall_limit:
                    self.log(f"鱼钩圈推不过去（误差 {err:.0f}px，可能超出抛竿范围），放弃")
                    break
                last_err = err
            return success
        finally:
            self.controller.mouse_up("left")

    def _reacquire_fish(self, frame: np.ndarray, target: Fish) -> Fish | None:
        fish = self.fish_detector.detect(frame)
        best = self._match_fish(fish, target, 180, 180)
        if best is not None:
            return best
        # 没找到附近的鱼就选画面中离目标最近的一条
        if not fish:
            return None
        return min(fish, key=lambda f: math.hypot(f.cx - target.cx, f.cy - target.cy))

    # -- 等待咬钩 / 收竿 ----------------------------------------------------
    def _wait_bite(self, timeout: float) -> bool:
        scan = float(self.cfg["cast"].get("bite_scan", 0.04))
        deadline = time.monotonic() + timeout
        last_log = time.monotonic()
        while time.monotonic() < deadline and not self.stop_event.is_set():
            frame = self._grab()
            bite = self.bite_detector.detect(frame)
            if bite is not None:
                self.log(f"检测到咬钩（匹配度 {bite[0]:.2f}），按住左键 "
                         f"{float(self.cfg['cast'].get('hold_left_seconds', 4.0)):.1f} 秒")
                return True
            if time.monotonic() - last_log > 10.0:
                remain = deadline - time.monotonic()
                self.log(f"等待咬钩中，还剩 {remain:.0f} 秒")
                last_log = time.monotonic()
            if not self._sleep(scan):
                return False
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
        hold = float(cast_cfg.get("hold_left_seconds", 4.0))
        ok = self.controller.hold_left(hold, self.stop_event)
        if not ok:
            return False
        self.stats.catches += 1
        self.log("按住左键收竿完成，等待结算")
        if not self._sleep(float(cast_cfg.get("after_catch", 1.2))):
            return False
        return True

    # -- 主循环 ------------------------------------------------------------
    def _run_once(self) -> bool:
        """返回 True 表示成功上鱼一次。"""
        if self.stop_event.is_set():
            return False
        try:
            frame = self._grab()
        except CaptureError as exc:
            self.log(f"截屏失败：{exc}")
            self._sleep(1.0)
            return False
        self._update_char(frame)
        fish = self.fish_detector.detect(frame)
        target = self._find_centered_fish(fish)
        if target is None:
            return False
        if self.stop_event.is_set():
            return False
        if not self._ensure_foreground("转向"):
            return False
        self.log(
            f"目标鱼 #{self.stats.casts + 1}：位置 ({target.cx:.0f},{target.cy:.0f})，"
            f"置信度 {target.conf:.2f}"
        )
        if self.args.debug and self.char_box is not None:
            self.log(
                f"人物框=({self.char_box.x},{self.char_box.y},{self.char_box.w},{self.char_box.h})"
            )
        tap_seconds = float(self.cfg["turn"].get("tap_w_seconds", 0.08))
        self.log("视角已对准，点按一下 W 键转向")
        self.controller.press_key("w", duration=tap_seconds)
        # 转向后再找一次目标（人物会小幅前移、鱼也在游）
        frame = self._grab()
        self._update_char(frame)
        fish2 = self.fish_detector.detect(frame)
        target2 = self._match_fish(fish2, target, 600, 300)
        if target2 is None:
            target2 = self._reacquire_fish(frame, target)
        if target2 is None:
            self.log("转向后目标鱼不见了，重新找")
            return False
        self.log(f"目标鱼现在位于 ({target2.cx:.0f},{target2.cy:.0f})，开始长按左键瞄准")
        if not self._aim_and_cast(target2, frame):
            self.stats.aim_failures += 1
            self._blacklist_target(target2)
            return False
        if self.stop_event.is_set():
            return False
        self.stats.casts += 1
        self.log("已抛竿，等待咬钩（最多 60 秒）")
        if not self._sleep(float(self.cfg["cast"].get("after_cast", 0.4))):
            return False
        if self._wait_bite(float(self.cfg["cast"].get("bite_timeout", 60.0))):
            self.stats.bites += 1
            if self._catch():
                self.blacklist.clear()
                return True
            return False
        if self.stop_event.is_set():
            return False
        self.stats.timeouts += 1
        self.log("60 秒内没有咬钩，重新定位")
        self._reel_timeout()
        return False

    def run(self, minutes: float, once: bool) -> None:
        if self.capture.window is None:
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
        self._ensure_foreground("启动")
        self.log("自动钓鱼已启动。请保持游戏在前台；F12 随时急停。")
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
                        self.log("--once：已成功上鱼一条，停止")
                        break
                    if not self._sleep(0.2):
                        break
        finally:
            self.controller.stop_all()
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
