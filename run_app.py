"""PyInstaller entry point."""
from __future__ import annotations

import ctypes
import multiprocessing
import sys
import traceback
from pathlib import Path

from src.main import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    try:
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
