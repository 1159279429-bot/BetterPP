"""Runtime FPS limiter for BetterPP.

This module is a self-contained implementation written for BetterPP.  It locates
the Unity target-frame-rate field in the game's loaded UnityPlayer module,
checks that the on-disk image and the process belong to the selected game, and
keeps writing the user's chosen limit while the game is running.  It only
touches the single 32-bit frame-rate value in the game process; game files are
never modified.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import ROOT

IS_WINDOWS = sys.platform == "win32"
GAME_EXE_NAME = "PetitPlanet.exe"
UNITY_MODULE_NAME = "unityplayer.dll"
FPS_MIN = 1
FPS_MAX = 1000
DEFAULT_FPS = 120
PRESET_FPS = (60, 90, 120, 144, 165, 240)

CONFIG_PATH = ROOT / "config" / "fps.json"
DEFAULT_CONFIG = {
    "enabled": False,
    "target_fps": DEFAULT_FPS,
    "game_path": "",
    "auto_attach": True,
    "background_enabled": False,
    "background_fps": 30,
}
LEGACY_CONFIG_KEYS = ("minimize_to_tray", "tray_enabled")


def clamp_fps(value, fallback: int | None = None) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return fallback
    if number < FPS_MIN or number > FPS_MAX:
        return fallback
    return number


class FpsConfigStore:
    """Persistent settings for the FPS feature, independent from ui.json."""

    def __init__(self, path: Path | None = None):
        self.path = Path(path or CONFIG_PATH)
        self.data: dict = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> None:
        merged = dict(DEFAULT_CONFIG)
        stale = False
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                stale = any(k in raw for k in LEGACY_CONFIG_KEYS)
                for key in merged:
                    if key in raw:
                        merged[key] = raw[key]
        except (OSError, ValueError, TypeError):
            pass
        target = clamp_fps(merged.get("target_fps"), DEFAULT_FPS) or DEFAULT_FPS
        background = clamp_fps(merged.get("background_fps"), 30) or 30
        merged["target_fps"] = target
        merged["background_fps"] = background
        for key in ("enabled", "auto_attach", "background_enabled"):
            merged[key] = bool(merged.get(key))
        merged["game_path"] = str(merged.get("game_path") or "")
        self.data = merged
        if stale:
            # 旧版 v1.3 预览配置里的托盘字段不再使用，加载时顺手清掉。
            self.save()

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def get(self, key: str, default=None):
        return self.data.get(key, default)

    def set(self, key: str, value) -> None:
        if key in ("target_fps",):
            value = clamp_fps(value, self.data.get("target_fps", DEFAULT_FPS))
            if value is None:
                return
        elif key in ("background_fps",):
            value = clamp_fps(value, self.data.get("background_fps", 30))
            if value is None:
                return
        elif key in ("enabled", "auto_attach", "background_enabled"):
            value = bool(value)
        elif key == "game_path":
            value = str(value or "")
        self.data[key] = value
        self.save()

    def resolve_game_path(self) -> str:
        saved = str(self.data.get("game_path") or "").strip().strip('"')
        if saved and Path(saved).is_file():
            return saved
        detected = auto_detect_game_path()
        if detected:
            self.data["game_path"] = detected
            self.save()
            return detected
        return saved


def auto_detect_game_path() -> str:
    """Look for the game executable from a running process or usual folders."""
    running = find_game_process()
    if running:
        try:
            path = get_process_path(running[0])
            if path and Path(path).is_file():
                return path
        except Exception:
            pass
    suffix = Path("mihoyo") / "miHoYo Launcher" / "games" / "PetitPlanet Game" / GAME_EXE_NAME
    candidates: list[Path] = []
    for env_key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_key)
        if base:
            candidates.append(Path(base) / suffix)
            candidates.append(Path(base) / "miHoYo Launcher" / "games" / "PetitPlanet Game" / GAME_EXE_NAME)
    if sys.platform == "win32":
        try:
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZAB":
                root = Path(f"{letter}:\\")
                if not root.exists():
                    continue
                candidates.append(root / "program files" / suffix)
                candidates.append(root / "Program Files" / suffix)
                candidates.append(root / "mihoyo" / suffix)
        except OSError:
            pass
    seen: set[str] = set()
    for candidate in candidates:
        text = str(candidate)
        if text.lower() in seen:
            continue
        seen.add(text.lower())
        try:
            if candidate.is_file():
                return text
        except OSError:
            continue
    return ""


# ---------------------------------------------------------------------------
# Windows process / memory helpers


if IS_WINDOWS:
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32 = ctypes.WinDLL("user32", use_last_error=True)

    TH32CS_SNAPPROCESS = 0x00000002
    TH32CS_SNAPMODULE = 0x00000008
    TH32CS_SNAPMODULE32 = 0x00000010
    PROCESS_VM_OPERATION = 0x0008
    PROCESS_VM_READ = 0x0010
    PROCESS_VM_WRITE = 0x0020
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_QUERY_INFORMATION = 0x0400
    STILL_ACTIVE = 259
    ERROR_INSUFFICIENT_BUFFER = 122
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    class MODULEENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("th32ModuleID", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("GlblcntUsage", wt.DWORD),
            ("ProccntUsage", wt.DWORD),
            ("modBaseAddr", ctypes.c_void_p),
            ("modBaseSize", wt.DWORD),
            ("hModule", wt.HMODULE),
            ("szModule", wt.WCHAR * 256),
            ("szExePath", wt.WCHAR * 260),
        ]

    _k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    _k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32FirstW.restype = wt.BOOL
    _k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    _k32.Process32NextW.restype = wt.BOOL
    _k32.Module32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    _k32.Module32FirstW.restype = wt.BOOL
    _k32.Module32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
    _k32.Module32NextW.restype = wt.BOOL
    _k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    _k32.OpenProcess.restype = wt.HANDLE
    _k32.CloseHandle.argtypes = [wt.HANDLE]
    _k32.CloseHandle.restype = wt.BOOL
    _k32.ReadProcessMemory.argtypes = [
        wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _k32.ReadProcessMemory.restype = wt.BOOL
    _k32.WriteProcessMemory.argtypes = [
        wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    _k32.WriteProcessMemory.restype = wt.BOOL
    _k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    _k32.GetExitCodeProcess.restype = wt.BOOL
    _k32.QueryFullProcessImageNameW.argtypes = [
        wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD),
    ]
    _k32.QueryFullProcessImageNameW.restype = wt.BOOL
    _k32.IsWow64Process.argtypes = [wt.HANDLE, ctypes.POINTER(wt.BOOL)]
    _k32.IsWow64Process.restype = wt.BOOL

    _u32.EnumWindows.argtypes = [ctypes.c_void_p, wt.LPARAM]
    _u32.EnumWindows.restype = wt.BOOL
    _u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wt.DWORD
    _u32.IsWindowVisible.argtypes = [wt.HWND]
    _u32.IsWindowVisible.restype = wt.BOOL
    _u32.IsIconic.argtypes = [wt.HWND]
    _u32.IsIconic.restype = wt.BOOL
    _u32.GetForegroundWindow.restype = wt.HWND
    _u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    _u32.GetWindowRect.restype = wt.BOOL
    _u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    _u32.GetClassNameW.restype = ctypes.c_int
    _u32.GetWindowTextLengthW.argtypes = [wt.HWND]
    _u32.GetWindowTextLengthW.restype = ctypes.c_int

    _ENUM_PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def _last_error_text() -> str:
    code = ctypes.get_last_error() if IS_WINDOWS else 0
    if code == 5:
        return "访问被拒绝（请确认 BetterPP 以管理员身份运行）"
    if code:
        return f"Windows 错误 {code}"
    return "未知错误"


def _snapshot() -> int | None:
    if not IS_WINDOWS:
        return None
    handle = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not handle or handle == INVALID_HANDLE_VALUE:
        return None
    return handle


def find_game_process() -> tuple[int, str] | None:
    """Return (pid, exe_name) for a running PetitPlanet process."""
    if not IS_WINDOWS:
        return None
    handle = _snapshot()
    if handle is None:
        return None
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _k32.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == GAME_EXE_NAME.lower():
                return int(entry.th32ProcessID), entry.szExeFile
            ok = _k32.Process32NextW(handle, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(handle)
    return None


def get_process_path(pid: int) -> str:
    if not IS_WINDOWS:
        return ""
    handle = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(len(buf))
        if _k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        _k32.CloseHandle(handle)
    return ""


def find_module(pid: int, name: str) -> tuple[int, int, str] | None:
    """Return (base_address, image_size, path) for a module loaded by pid."""
    if not IS_WINDOWS:
        return None
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, int(pid))
    if not snap or snap == INVALID_HANDLE_VALUE:
        return None
    try:
        entry = MODULEENTRY32W()
        entry.dwSize = ctypes.sizeof(MODULEENTRY32W)
        ok = _k32.Module32FirstW(snap, ctypes.byref(entry))
        target = name.lower()
        while ok:
            if entry.szModule.lower() == target or Path(entry.szExePath).name.lower() == target:
                base = int(entry.modBaseAddr or 0)
                return base, int(entry.modBaseSize), entry.szExePath
            ok = _k32.Module32NextW(snap, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snap)
    return None


def _process_alive(handle: int | None) -> bool:
    if not IS_WINDOWS or not handle:
        return False
    code = wt.DWORD(0)
    if not _k32.GetExitCodeProcess(handle, ctypes.byref(code)):
        return False
    return code.value == STILL_ACTIVE


def _read_int32(handle: int, address: int) -> int | None:
    buf = ctypes.c_int32(0)
    got = ctypes.c_size_t(0)
    if not _k32.ReadProcessMemory(
        handle, ctypes.c_void_p(address), ctypes.byref(buf), 4, ctypes.byref(got)
    ):
        return None
    if got.value != 4:
        return None
    return int(buf.value)


def _write_int32(handle: int, address: int, value: int) -> bool:
    buf = ctypes.c_int32(int(value))
    wrote = ctypes.c_size_t(0)
    ok = _k32.WriteProcessMemory(
        handle, ctypes.c_void_p(address), ctypes.byref(buf), 4, ctypes.byref(wrote)
    )
    return bool(ok and wrote.value == 4)


def _game_window(pid: int) -> tuple[int, bool, bool]:
    """Return (hwnd, minimized, foreground) for the game's main window."""
    if not IS_WINDOWS:
        return 0, True, False
    found: list[tuple[int, int]] = []

    @_ENUM_PROC
    def _callback(hwnd, _lparam):
        owner = wt.DWORD(0)
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid or not _u32.IsWindowVisible(hwnd):
            return True
        rect = wt.RECT()
        if not _u32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        width = max(0, rect.right - rect.left)
        height = max(0, rect.bottom - rect.top)
        if width < 64 or height < 64:
            return True
        cls = ctypes.create_unicode_buffer(128)
        _u32.GetClassNameW(hwnd, cls, 128)
        score = width * height
        if cls.value.lower() == "unitywndclass":
            score += 10**12
        found.append((score, int(hwnd)))
        return True

    try:
        _u32.EnumWindows(_callback, 0)
    except Exception:
        return 0, True, False
    if not found:
        return 0, True, False
    hwnd = max(found)[1]
    minimized = bool(_u32.IsIconic(hwnd))
    foreground = int(_u32.GetForegroundWindow() or 0) == hwnd
    return hwnd, minimized, foreground


# ---------------------------------------------------------------------------
# PE parsing and signature scan


class ScanError(RuntimeError):
    pass


@dataclass
class PeSection:
    name: str
    virtual_address: int
    virtual_size: int
    raw_pointer: int
    raw_size: int


@dataclass
class ScanResult:
    rva: int
    initial_value: int
    text_rva: int
    data_rva: int
    file_path: str


def _parse_sections(raw: bytes) -> list[PeSection]:
    if len(raw) < 0x40 or raw[:2] != b"MZ":
        raise ScanError("不是有效的 PE 文件")
    pe_offset = struct.unpack_from("<I", raw, 0x3C)[0]
    if pe_offset + 24 > len(raw) or raw[pe_offset:pe_offset + 4] != b"PE\0\0":
        raise ScanError("PE 头无效")
    coff = pe_offset + 4
    section_count = struct.unpack_from("<H", raw, coff + 2)[0]
    optional_size = struct.unpack_from("<H", raw, coff + 16)[0]
    optional = coff + 20
    magic = struct.unpack_from("<H", raw, optional)[0]
    if magic != 0x20B:
        raise ScanError("仅支持 64 位游戏程序")
    section_table = optional + optional_size
    if section_table + section_count * 40 > len(raw):
        raise ScanError("PE 节表越界")
    sections: list[PeSection] = []
    for index in range(section_count):
        offset = section_table + index * 40
        name = raw[offset:offset + 8].split(b"\0", 1)[0].decode("ascii", "ignore")
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", raw, offset + 8)
        sections.append(PeSection(name, vaddr, vsize, rptr, rsize))
    return sections


def scan_unity_player(file_path: str | Path) -> ScanResult:
    """Locate Unity's targetFrameRate int32 in a UnityPlayer.dll image."""
    path = Path(file_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ScanError(f"无法读取 {path.name}：{exc}") from exc
    sections = _parse_sections(raw)
    text = next((s for s in sections if s.name == ".text"), None)
    data = next((s for s in sections if s.name == ".data"), None)
    if text is None or data is None:
        raise ScanError("缺少 .text 或 .data 节")
    if text.raw_pointer + text.raw_size > len(raw):
        raise ScanError(".text 节超出文件范围")
    code = raw[text.raw_pointer:text.raw_pointer + text.raw_size]

    anchor = b"\xF3\x0F\x11\x4B\x1C"          # movss [rbx+1Ch], xmm1
    mov_eax = b"\x8B\x05"                    # mov eax, [rip+disp32]
    cvttps2dq = b"\x0F\x5B\xC9"              # cvttps2dq xmm1, xmm1
    mulss = b"\xF3\x0F\x59\x0D"              # mulss xmm1, [rip+disp32]
    addss = b"\xF3\x0F\x58\xC8"              # addss xmm1, xmm0
    after_test = b"\x85\xC0\x7E"             # test eax,eax; jle ...
    load_scalar = b"\xF3\x0F\x10\x0D"        # movss xmm1, [rip+disp32]
    scalar_to_xmm = b"\x66\x0F\x6E\xC0"      # movd xmm0, eax
    cvtdq2ps = b"\x0F\x5B\xC0"               # cvtdq2ps xmm0, xmm0
    divss = b"\xF3\x0F\x5E\xC8"              # divss xmm1, xmm0

    hits: list[tuple[int, int]] = []
    start = 0
    while True:
        pos = code.find(anchor, start)
        if pos < 0:
            break
        start = pos + 1
        if pos < 21 or pos + 28 > len(code):
            continue
        base = pos - 21
        if code[base:base + 2] != mov_eax:
            continue
        if code[base + 6:base + 9] != cvttps2dq:
            continue
        if code[base + 9:base + 13] != mulss:
            continue
        if code[base + 17:base + 21] != addss:
            continue
        if code[pos + 5:pos + 8] != after_test:
            continue
        if code[pos + 9:pos + 13] != load_scalar:
            continue
        if code[pos + 17:pos + 21] != scalar_to_xmm:
            continue
        if code[pos + 21:pos + 24] != cvtdq2ps:
            continue
        if code[pos + 24:pos + 28] != divss:
            continue
        disp = struct.unpack_from("<i", code, base + 2)[0]
        instruction_rva = text.virtual_address + base
        target_rva = instruction_rva + 6 + disp
        data_end = data.virtual_address + max(data.virtual_size, data.raw_size)
        if not (data.virtual_address <= target_rva <= data_end - 4):
            continue
        offset = target_rva - data.virtual_address
        if offset + 4 > data.raw_size or data.raw_pointer + offset + 4 > len(raw):
            continue
        initial = struct.unpack_from("<i", raw, data.raw_pointer + offset)[0]
        if initial != -1:
            continue
        if not any(item[0] == target_rva for item in hits):
            hits.append((target_rva, base))
    if not hits:
        raise ScanError("未找到帧率特征码（游戏版本可能已更新）")
    if len(hits) > 1:
        raise ScanError("帧率特征码不唯一，已停止写入以避免误改内存")
    target_rva, _base = hits[0]
    return ScanResult(target_rva, -1, text.virtual_address, data.virtual_address, str(path))


# ---------------------------------------------------------------------------
# Background engine


class FpsEngine:
    """Monitors PetitPlanet.exe and keeps its Unity FPS limit at the chosen value."""

    def __init__(self, config: FpsConfigStore, emit_event, log):
        self.config = config
        self.emit_event = emit_event
        self.log = log
        self._thread: threading.Thread | None = None
        self._stop_all = threading.Event()
        self._wake = threading.Event()
        self._io_lock = threading.Lock()
        self._session = False
        self._auto_paused = False
        self._paused = False
        self._handle: int | None = None
        self._pid = 0
        self._module_base = 0
        self._target_rva = 0
        self._last_emit: tuple = ()
        self._last_write_error = 0.0
        self._last_scan_error = 0.0
        self._last_effective = -1
        self._state = "disabled"
        self._detail = "帧率设置未开启"
        self._started = False
        if self.enabled:
            self._state = "waiting"
            self._detail = (
                "帧率设置已开启，等待游戏运行或手动接管…"
                if self.config.get("auto_attach", True)
                else "帧率设置已开启，点击「接管已运行」或「启动游戏并解锁」开始"
            )

    # -- public controls -------------------------------------------------
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._stop_all.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="BetterPP-FpsEngine")
        self._thread.start()

    def shutdown(self) -> None:
        self._stop_all.set()
        self._wake.set()
        self._session = False
        with self._io_lock:
            self._restore_default_value()
            self._close_handle()
        if self._thread is not None:
            try:
                self._thread.join(timeout=1.5)
            except Exception:
                pass
            self._thread = None
        self._started = False

    @property
    def state(self) -> str:
        return self._state

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled", False))

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def active(self) -> bool:
        return bool(self.enabled and self._session and not self._paused)

    def set_enabled(self, enabled: bool) -> None:
        """Master switch for the whole FPS feature (default off)."""
        enabled = bool(enabled)
        self.config.set("enabled", enabled)
        if not enabled:
            self._session = False
            self._paused = False
            self._auto_paused = True
            with self._io_lock:
                self._restore_default_value()
                self._close_handle()
            self._emit_state("disabled", "帧率设置已关闭，已停止写入并恢复游戏默认值")
            self._wake.set()
            return
        self._auto_paused = False
        self._paused = False
        self.start()
        self._wake.set()
        if self.config.get("auto_attach", True):
            detail = "帧率设置已开启，等待游戏运行或手动接管…"
        else:
            detail = "帧率设置已开启，点击「接管已运行」或「启动游戏并解锁」开始"
        self._emit_state("waiting", detail)

    def request_attach(self, quiet: bool = False) -> bool:
        if not self.enabled:
            self.emit_event({
                "type": "notice",
                "message": "帧率设置未开启，请先打开「启用帧率设置」总开关。",
            })
            return False
        if not quiet and not find_game_process():
            self.emit_event({
                "type": "notice",
                "message": "未检测到正在运行的《星布谷地》，请先启动游戏，或点「启动游戏并解锁」。",
            })
            return False
        self._session = True
        self._auto_paused = False
        self._paused = False
        self.start()
        self._wake.set()
        self._emit_state("waiting", "正在查找游戏进程…")
        return True

    def request_launch(self, game_path: str) -> bool:
        if not self.enabled:
            self.emit_event({
                "type": "notice",
                "message": "帧率设置未开启，请先打开「启用帧率设置」总开关。",
            })
            return False
        path = str(game_path or "").strip().strip('"')
        if not path or not Path(path).is_file():
            self.emit_event({"type": "notice", "message": "找不到游戏主程序，请先选择 PetitPlanet.exe 的路径。"})
            return False
        if find_game_process() is None:
            try:
                subprocess.Popen([path], cwd=str(Path(path).parent))
            except OSError as exc:
                self.emit_event({"type": "notice", "message": f"启动游戏失败：{exc}"})
                return False
            self.log("帧率解锁：已请求启动《星布谷地》")
        else:
            self.log("帧率解锁：游戏已在运行，直接接管")
        self.config.set("game_path", path)
        self._session = True
        self._auto_paused = False
        self._paused = False
        self.start()
        self._wake.set()
        self._emit_state("waiting", "正在等待游戏窗口与 Unity 引擎…")
        return True

    def stop_session(self) -> None:
        if not self.enabled:
            self._emit_state("disabled", "帧率设置未开启")
            return
        self._session = False
        self._auto_paused = True
        self._paused = False
        with self._io_lock:
            self._restore_default_value()
            self._close_handle()
        self._emit_state("stopped", "已停止写入，帧率上限恢复为游戏默认值")

    def toggle_pause(self) -> None:
        if not self.enabled:
            self.emit_event({
                "type": "notice",
                "message": "帧率设置未开启，请先打开「启用帧率设置」总开关。",
            })
            return
        if not self._session:
            self.request_attach(quiet=True)
            return
        self._paused = not self._paused
        if self._paused:
            with self._io_lock:
                self._restore_default_value()
            self._emit_state("paused", "已暂停写入，帧率上限恢复为游戏默认值")
        else:
            self._emit_state("waiting", "正在恢复帧率写入…")
        self._wake.set()

    def _restore_default_value(self) -> None:
        """Put Unity's initial -1 value back before releasing the process."""
        handle = self._handle
        if not handle or not self._pid or not self._target_rva:
            return
        try:
            if not _process_alive(handle):
                return
            address = self._module_base + self._target_rva
            current = _read_int32(handle, address)
            if current is not None and current != -1:
                _write_int32(handle, address, -1)
                self.log("帧率解锁：已恢复游戏默认帧率变量（-1）")
        except Exception:
            pass

    def set_target_fps(self, value) -> int | None:
        fps = clamp_fps(value)
        if fps is None:
            return None
        self.config.set("target_fps", fps)
        self._wake.set()
        if self._state == "attached":
            self._write_once(force=True)
        else:
            self._emit_state(self._state, self._detail)
        return fps

    def notify_config_changed(self) -> None:
        self._wake.set()
        if self._state == "attached":
            self._write_once(force=True)

    def set_auto_attach(self, enabled: bool) -> None:
        self.config.set("auto_attach", bool(enabled))
        if enabled:
            self._auto_paused = False
        if self.enabled and not self._session and not self._paused:
            if enabled:
                self._emit_state("waiting", "帧率设置已开启，等待游戏运行或手动接管…")
            else:
                self._emit_state(
                    "waiting",
                    "帧率设置已开启，点击「接管已运行」或「启动游戏并解锁」开始",
                )
        self._wake.set()

    # -- worker ----------------------------------------------------------
    def _emit_state(self, state: str, detail: str, extra: dict | None = None) -> None:
        self._state = state
        self._detail = detail
        payload = {"type": "state", "state": state, "detail": detail}
        if extra:
            payload.update(extra)
        key = (
            state, detail,
            int(self.config.get("target_fps", DEFAULT_FPS)),
            int(self.config.get("background_enabled", False)),
            int(self.config.get("background_fps", 30)),
            self._pid,
        )
        if key != self._last_emit:
            self._last_emit = key
            self.emit_event(payload)

    def _close_handle(self) -> None:
        handle = self._handle
        self._handle = None
        self._pid = 0
        self._module_base = 0
        self._target_rva = 0
        self._last_effective = -1
        if IS_WINDOWS and handle:
            try:
                _k32.CloseHandle(handle)
            except Exception:
                pass

    def _run(self) -> None:
        while not self._stop_all.is_set():
            try:
                if not self.enabled:
                    self._wake.wait(0.5)
                    self._wake.clear()
                    continue
                if self._paused:
                    self._wake.wait(0.25)
                    self._wake.clear()
                    continue
                if not self._session:
                    running = find_game_process()
                    if not running and self._auto_paused and self.config.get("auto_attach", True):
                        # The stopped session was tied to the previous game run;
                        # arm auto-attach again once that game has fully exited.
                        self._auto_paused = False
                    if running and self.config.get("auto_attach", True) and not self._auto_paused:
                        self._session = True
                        self._emit_state("waiting", "检测到游戏已启动，正在接管…")
                        continue
                    self._wake.wait(0.5)
                    self._wake.clear()
                    continue
                if self._handle:
                    if _process_alive(self._handle):
                        self._write_once()
                        self._wake.wait(0.25)
                        self._wake.clear()
                        continue
                    self._close_handle()
                    self._emit_state("waiting", "游戏进程已退出，等待重新启动…")
                running = find_game_process()
                if not running:
                    self._emit_state("waiting", "等待《星布谷地》启动…")
                    self._wake.wait(0.4)
                    self._wake.clear()
                    continue
                pid = running[0]
                self._try_attach(pid)
                self._wake.wait(0.35)
                self._wake.clear()
            except Exception as exc:
                self.log(f"帧率解锁线程异常：{type(exc).__name__}: {exc}")
                self._emit_state("error", f"帧率解锁异常：{exc}")
                self._wake.wait(1.0)
                self._wake.clear()

    def _try_attach(self, pid: int) -> None:
        module = find_module(pid, UNITY_MODULE_NAME)
        if module is None:
            self._emit_state("waiting", "游戏已启动，等待 Unity 引擎加载…", {"pid": pid})
            return
        base, size, module_path = module
        if not module_path or not Path(module_path).is_file():
            self._emit_state("error", "无法读取游戏引擎文件路径，已停止写入")
            return
        if base <= 0 or size <= 0:
            self._emit_state("error", "无法读取 Unity 模块地址，请确认 BetterPP 为管理员权限")
            return
        try:
            scan = scan_unity_player(module_path)
        except ScanError as exc:
            now = time.monotonic()
            if now - self._last_scan_error > 8.0:
                self._last_scan_error = now
                self.log(f"帧率解锁：{exc}")
            self._emit_state("error", str(exc))
            return
        access = (
            PROCESS_VM_OPERATION | PROCESS_VM_READ | PROCESS_VM_WRITE
            | PROCESS_QUERY_INFORMATION | PROCESS_QUERY_LIMITED_INFORMATION
        )
        handle = _k32.OpenProcess(access, False, int(pid))
        if not handle:
            self._emit_state(
                "error",
                f"无法打开游戏进程：{_last_error_text()}。请确认 BetterPP 以管理员身份运行。",
                {"pid": pid},
            )
            return
        address = base + scan.rva
        current = _read_int32(handle, address)
        if current is None:
            _k32.CloseHandle(handle)
            self._emit_state("error", f"无法读取游戏帧率变量：{_last_error_text()}")
            return
        with self._io_lock:
            if not self._session or self._stop_all.is_set() or self._paused:
                _k32.CloseHandle(handle)
                return
            self._close_handle()
            self._handle = handle
            self._pid = pid
            self._module_base = base
            self._target_rva = scan.rva
            self._last_effective = -1
        self.log(
            f"帧率解锁：已接管游戏进程 PID {pid}，目标上限 {self.config.get('target_fps', DEFAULT_FPS)} FPS"
        )
        self._write_once(force=True)

    def _current_effective_target(self) -> int:
        target = int(self.config.get("target_fps", DEFAULT_FPS))
        if self.config.get("background_enabled", False):
            bg = int(self.config.get("background_fps", 30))
            _hwnd, minimized, foreground = _game_window(self._pid)
            if minimized or not foreground:
                target = min(target, bg)
        return target

    def _write_once(self, force: bool = False) -> None:
        with self._io_lock:
            self._write_once_locked(force)

    def _write_once_locked(self, force: bool = False) -> None:
        handle = self._handle
        if not handle or not self._pid or self._paused:
            return
        effective = self._current_effective_target()
        address = self._module_base + self._target_rva
        current = _read_int32(handle, address)
        if current is None:
            self._close_handle()
            self._emit_state("waiting", "游戏进程连接已断开，等待重新连接…")
            return
        changed = current != effective
        if changed or force or self._last_effective != effective:
            if not _write_int32(handle, address, effective):
                now = time.monotonic()
                if now - self._last_write_error > 5.0:
                    self._last_write_error = now
                    self.log(f"帧率解锁：写入失败：{_last_error_text()}")
                self._emit_state("error", f"写入帧率失败：{_last_error_text()}")
                return
            verify = _read_int32(handle, address)
            if verify != effective:
                self._close_handle()
                self._session = False
                self._auto_paused = True
                self.log("帧率解锁：写入后校验不一致，已停止写入并断开连接")
                self._emit_state("error", "帧率写入后校验不一致，已停止继续写入")
                return
        if force or self._last_effective != effective:
            self._last_effective = effective
            self.log(f"帧率解锁：已应用上限 {effective} FPS（PID {self._pid}）")
        bg_note = ""
        if self.config.get("background_enabled", False):
            bg_note = f" · 后台上限 {int(self.config.get('background_fps', 30))} FPS"
        detail = f"已接管 PetitPlanet.exe（PID {self._pid}） · 当前写入上限 {effective} FPS{bg_note}"
        self._emit_state(
            "attached", detail,
            {"pid": self._pid, "effective": effective, "rva": self._target_rva},
        )