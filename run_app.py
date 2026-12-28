"""PyInstaller entry point."""
from __future__ import annotations

import ctypes
import multiprocessing
import os
import subprocess
import sys
import traceback
from pathlib import Path


def _is_admin() -> bool:
    if sys.platform != "win32":
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return True


def _ensure_admin() -> None:
    """Request UAC elevation as a safety net if the exe manifest is asInvoker."""
    if _is_admin():
        return

    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
        cwd = str(Path(sys.executable).resolve().parent)
    else:
        exe = sys.executable
        params = subprocess.list2cmdline([os.path.abspath(sys.argv[0]), *sys.argv[1:]])
        cwd = os.getcwd()

    result = 0
    try:
        shell32 = ctypes.windll.shell32
        shell32.ShellExecuteW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        result = shell32.ShellExecuteW(None, "runas", exe, params, cwd, 1)
    except Exception:
        result = 0

    if result and int(result) > 32:
        raise SystemExit(0)

    try:
        ctypes.windll.user32.MessageBoxW(
            0,
            "BetterPP 需要管理员权限才能识别游戏窗口并使用帧率设置功能。\n"
            "请在 Windows 弹出的用户帐户控制（UAC）提示中点击「是」。\n"
            "如果没有出现提示，请右键 BetterPP.exe，选择「以管理员身份运行」。",
            "BetterPP",
            0x30 | 0x40000,
        )
    except Exception:
        pass
    raise SystemExit(0)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _ensure_admin()
    try:
        from src.main import main

        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        text = traceback.format_exc()
        try:
            base = Path(sys.executable).resolve().parent
            log = base / "logs" / "crash.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_text(text, encoding="utf-8")
            where = str(log)
        except Exception:
            where = "logs\\crash.log"
        try:
            ctypes.windll.user32.MessageBoxW(
                0,
                "程序启动失败，详情已写入日志：\n" + where + "\n\n" + text[-1200:],
                "BetterPP",
                0x10,
            )
        except Exception:
            pass
        raise