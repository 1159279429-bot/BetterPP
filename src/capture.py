"""Game window discovery and screen capture."""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Iterable

import cv2
import mss
import numpy as np

from .config import Config

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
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


class CaptureError(RuntimeError):
    pass


def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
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


@dataclass
class CaptureMeta:
    origin_x: int
    origin_y: int
    raw_width: int
    raw_height: int
    ref_width: int
    ref_height: int

    @property
    def scale_x(self) -> float:
        return self.raw_width / self.ref_width

    @property
    def scale_y(self) -> float:
        return self.raw_height / self.ref_height


class WgcGrabber:
    """Capture a window with Windows Graphics Capture.

    Unlike mss/GDI, WGC reads the window's own swapchain, so the control panel
    may overlap the game without corrupting the captured frame.
    """

    def __init__(self, hwnd: int, client_width: int, client_height: int, fps: int = 15):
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

    def get(self, timeout: float = 0.6) -> np.ndarray | None:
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
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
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


def find_windows(
    keywords: Iterable[str], process_names: Iterable[str] = ()
) -> list[WindowInfo]:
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
        # Ignore IME/utility/transient windows that belong to the game
        # process; only the Unity main window is large enough.
        if width < 320 or height < 240:
            if not minimized:
                return True
        found.append(WindowInfo(hwnd, title, left, top, width, height, minimized))
        return True

    user32.EnumWindows(callback, 0)
    found.sort(key=lambda w: w.client_width * w.client_height, reverse=True)
    return found


class GameCapture:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.ref_width, self.ref_height = cfg.reference_size
        self.keywords = cfg.get("window.keywords", ["星布谷地"])
        self.process_names = cfg.get("window.process_names", ["PetitPlanet.exe"])
        self.window: WindowInfo | None = None
        self.meta: CaptureMeta | None = None
        self.wgc: WgcGrabber | None = None
        self.wgc_error = ""
        self._wgc_hwnd: int | None = None
        self._grab_lock = threading.RLock()
        enable_dpi_awareness()
        self.refresh_window()

    def refresh_window(self) -> WindowInfo | None:
        with self._grab_lock:
            self._stop_wgc()
            windows = find_windows(self.keywords, self.process_names)
            self.window = windows[0] if windows else None
            if self.window is not None and not self.window.minimized:
                self._start_wgc()
            return self.window

    def _stop_wgc(self) -> None:
        if self.wgc is not None:
            self.wgc.stop()
        self.wgc = None
        self._wgc_hwnd = None

    def _start_wgc(self) -> None:
        if self.window is None or self.window.minimized:
            return
        if self._wgc_hwnd == self.window.hwnd and self.wgc is not None:
            return
        self._stop_wgc()
        try:
            left, top, width, height = _client_rect(self.window.hwnd)
            if width <= 0 or height <= 0:
                return
            grabber = WgcGrabber(
                self.window.hwnd,
                width,
                height,
                fps=int(self.cfg.get("window.capture_fps", 30)),
            )
            grabber.start()
            self.wgc = grabber
            self._wgc_hwnd = self.window.hwnd
            self.wgc_error = ""
        except Exception as exc:
            self.wgc = None
            self._wgc_hwnd = None
            self.wgc_error = f"{type(exc).__name__}: {exc}"

    def grab(self) -> tuple[np.ndarray, CaptureMeta]:
        # 自动咬钩主循环与自动投喂检测线程可能同时抓帧，串行化对 WGC/GDI 的访问。
        with self._grab_lock:
            return self._grab_unlocked()

    def _grab_unlocked(self) -> tuple[np.ndarray, CaptureMeta]:
        if self.window is None:
            self.refresh_window()
        if self.window is None:
            raise CaptureError("没有找到游戏窗口，请先启动《星布谷地》")
        if self.window.minimized:
            raise CaptureError("游戏窗口已最小化，请先恢复窗口")
        left, top, width, height = _client_rect(self.window.hwnd)
        if width <= 0 or height <= 0:
            raise CaptureError("游戏窗口尺寸为 0，请恢复窗口后重试")

        # WGC first: it captures the window's own surface even when the
        # control panel overlaps it.
        if self.wgc is None or self._wgc_hwnd != self.window.hwnd:
            self._start_wgc()
        if self.wgc is not None:
            bgr = self.wgc.get(0.6)
            if bgr is not None:
                if (bgr.shape[1], bgr.shape[0]) != (width, height):
                    self._stop_wgc()
                else:
                    if (width, height) != (self.ref_width, self.ref_height):
                        frame = cv2.resize(
                            bgr, (self.ref_width, self.ref_height), interpolation=cv2.INTER_AREA
                        )
                    else:
                        frame = bgr
                    meta = CaptureMeta(
                        left, top, width, height, self.ref_width, self.ref_height
                    )
                    self.meta = meta
                    return frame, meta

        # Fallback: GDI screen copy.  It is corrupted by overlapping windows
        # but keeps the tool usable if WGC is unavailable.
        with mss.MSS() as sct:
            shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
            raw = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, 4)
            bgr = cv2.cvtColor(raw, cv2.COLOR_BGRA2BGR)
        if (width, height) != (self.ref_width, self.ref_height):
            frame = cv2.resize(bgr, (self.ref_width, self.ref_height), interpolation=cv2.INTER_AREA)
        else:
            frame = bgr
        meta = CaptureMeta(left, top, width, height, self.ref_width, self.ref_height)
        self.meta = meta
        return frame, meta

    def close(self) -> None:
        with self._grab_lock:
            self._stop_wgc()

    def to_screen(self, x: int, y: int) -> tuple[int, int]:
        if self.meta is None:
            raise CaptureError("尚未截屏，无法换算坐标")
        sx = self.meta.origin_x + int(round(x * self.meta.scale_x))
        sy = self.meta.origin_y + int(round(y * self.meta.scale_y))
        return sx, sy

    def is_foreground(self) -> bool:
        if self.window is None:
            return False
        fg = user32.GetForegroundWindow()
        return fg == self.window.hwnd or user32.GetAncestor(fg, 2) == self.window.hwnd  # GA_ROOT=2

    def focus(self) -> None:
        if self.window is None:
            self.refresh_window()
        if self.window is None:
            raise CaptureError("没有找到游戏窗口")
        hwnd = self.window.hwnd
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            time.sleep(0.4)
        fg = user32.GetForegroundWindow()
        if fg != hwnd:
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
