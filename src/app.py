"""Better Petit Planet (BetterPP) assistant UI and workers."""
from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from pathlib import Path

from pynput import keyboard

from .bite import BiteDetector
from .capture import CaptureError, GameCapture
from .catch_stats import (
    CATEGORY_LABELS,
    CATEGORY_ORDER,
    CATEGORY_UNKNOWN_NAMES,
    CatchDetector,
    CatchMonitor,
    CatchStatsStore,
)
from .config import ROOT, Config
from .controller import GameController
from .feed import SCAN_INTERVAL, AutoFeedTask, DEFAULT_HUD_HINT, FeedDetector
from .fps_unlock import (
    DEFAULT_FPS,
    FpsConfigStore,
    FpsEngine,
    PRESET_FPS,
    auto_detect_game_path,
    clamp_fps,
    find_game_process,
)
from .pickup import PickupDetector, PickupHit
from .recipe import RecipeDetector, RecipeHintTask
from .recipe_overlay import RecipeOverlay
from .widgets import ToggleSwitch

DEFAULT_UI_SETTINGS = {
    "theme": "dark",
    "accent": "blue",
    "remember_tasks": True,
    "confirm_exit_running": True,
    "stop_hotkey": "F12",
    "start_hotkey": "无",
    "minimize_panel": True,
}
FEATURE_GUIDE_ORDER = (
    "bite",
    "pickup",
    "feed",
    "recipe",
    "catch_fish",
    "catch_coast",
    "catch_insect",
)
CATCH_TASK_KEYS = {
    "fish": "catch_fish",
    "coast": "catch_coast",
    "insect": "catch_insect",
}
CATCH_TASK_LOOKUP = {value: key for key, value in CATCH_TASK_KEYS.items()}
HOTKEY_STOP_CHOICES = ("F12", "F11", "F10", "F9")
HOTKEY_START_CHOICES = ("无", "F9", "F10", "F11")
HOTKEY_KEYS = {
    "F9": keyboard.Key.f9,
    "F10": keyboard.Key.f10,
    "F11": keyboard.Key.f11,
    "F12": keyboard.Key.f12,
}


class BiteApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("BetterPP · Better Petit Planet")
        self.root.geometry("1920x1200")
        self.root.minsize(1500, 1000)
        self.root.configure(bg="#0b0e13")
        self.cfg = Config.load()
        self.capture = GameCapture(self.cfg)
        self.controller = GameController(self.cfg, self.capture)
        self.bite_detector = BiteDetector(self.cfg)
        self.pickup_detector = PickupDetector(self.cfg)
        self.feed_detector: FeedDetector | None = None
        self._feed_error = ""
        try:
            self.feed_detector = FeedDetector(self.cfg)
        except Exception as exc:
            self._feed_error = f"{type(exc).__name__}: {exc}"
        self.recipe_detector: RecipeDetector | None = None
        self._recipe_error = ""
        try:
            self.recipe_detector = RecipeDetector(self.cfg)
        except Exception as exc:
            self._recipe_error = f"{type(exc).__name__}: {exc}"
        self.catch_detectors: dict[str, CatchDetector | None] = {}
        self._catch_errors: dict[str, str] = {}
        for category in CATEGORY_ORDER:
            try:
                self.catch_detectors[category] = CatchDetector(self.cfg, category)
            except Exception as exc:
                self.catch_detectors[category] = None
                self._catch_errors[category] = f"{type(exc).__name__}: {exc}"
        self.catch_detector = self.catch_detectors.get("fish")
        self._catch_error = self._catch_errors.get("fish", "")
        self._last_pickup: tuple[float, int, int] | None = None
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.feed_worker: threading.Thread | None = None
        self._feed_run_id = 0
        self._feed_op_lock = threading.Lock()
        self.recipe_worker: threading.Thread | None = None
        self._recipe_run_id = 0
        self._recipe_queue: queue.Queue = queue.Queue()
        self._recipe_enabled = False
        self.catch_worker: threading.Thread | None = None
        self._catch_run_id = 0
        self._catch_queue: queue.Queue = queue.Queue()
        self._catch_fish_enabled = False
        self._catch_coast_enabled = False
        self._catch_insect_enabled = False
        self.catch_monitors: dict[str, CatchMonitor | None] = {}
        self.catch_monitor: CatchMonitor | None = None
        self.catch_stores: dict[str, CatchStatsStore] = {}
        self._catch_category = "fish"
        self.running = False
        self._panel_minimized = False
        self.log_queue: queue.Queue = queue.Queue()
        self.status_queue: queue.Queue = queue.Queue()
        self.fps_events: queue.Queue = queue.Queue()
        self.fps_config = FpsConfigStore()
        self.fps_engine = FpsEngine(self.fps_config, self.fps_events.put, self._log)
        if bool(self.fps_config.get("enabled", False)):
            if bool(self.fps_config.get("auto_attach", True)):
                fps_detail = "已开启：等待游戏运行或手动接管"
            else:
                fps_detail = "已开启：点击「接管已运行」或「启动游戏并解锁」开始"
            fps_state = "waiting"
        else:
            fps_detail = "未开启：打开上方「启用帧率设置」开关后才会接管游戏并写入帧率"
            fps_state = "disabled"
        self._fps_snapshot: dict = {
            "state": fps_state,
            "detail": fps_detail,
            "pid": "",
            "effective": "",
            "rva": "",
        }
        self._last_icon: tuple[float, int, int] | None = None
        self._ui_data = self._read_ui_data()
        for category in CATEGORY_ORDER:
            raw_cat = self.cfg.get(f"catch.categories.{category}", {})
            cat_cfg = raw_cat if isinstance(raw_cat, dict) else {}
            if category == "fish":
                data_value = str(
                    cat_cfg.get("data")
                    or self.cfg.get("catch.data", "data/catch_stats.json")
                )
            else:
                data_value = str(
                    cat_cfg.get("data") or f"data/{category}_stats.json"
                )
            data_path = Path(data_value)
            if not data_path.is_absolute():
                data_path = ROOT / data_path
            detector = self.catch_detectors.get(category)
            store = CatchStatsStore(
                data_path,
                self._log,
                detector.rarity_by_name if detector is not None else None,
                label=CATEGORY_LABELS.get(category, category),
                unknown_name=CATEGORY_UNKNOWN_NAMES.get(category, "未识别物种"),
            )
            self.catch_stores[category] = store
        self.catch_store = self.catch_stores["fish"]
        self._settings = self._load_settings()
        self._settings_tab = "appearance"
        self._saved_tasks = self._load_task_states()
        self._bite_enabled = self._saved_tasks["bite"]
        self._pickup_enabled = self._saved_tasks["pickup"]
        self._feed_enabled = self._saved_tasks["feed"]
        self._recipe_enabled = self._saved_tasks["recipe"]
        self._catch_fish_enabled = self._saved_tasks["catch_fish"]
        self._catch_coast_enabled = self._saved_tasks["catch_coast"]
        self._catch_insect_enabled = self._saved_tasks["catch_insect"]
        self._pending_minimize = False
        self._pickup_mode = self._load_pickup_mode()
        self._docs_win: tk.Toplevel | None = None
        self._build_ui()
        self.recipe_task = (
            RecipeHintTask(self.cfg, self.recipe_detector, self._log)
            if self.recipe_detector is not None
            else None
        )
        self.recipe_overlay = RecipeOverlay(self.root)
        for category in CATEGORY_ORDER:
            detector = self.catch_detectors.get(category)
            self.catch_monitors[category] = (
                CatchMonitor(detector, self.cfg, self._log)
                if detector is not None
                else None
            )
        self.catch_monitor = self.catch_monitors.get("fish")
        self.feed_task = (
            AutoFeedTask(
                self.cfg,
                self.feed_detector,
                self.capture,
                self.controller,
                self._log,
                self._set_status,
            )
            if self.feed_detector is not None
            else None
        )
        self.feed_sampler = None
        if self.feed_task is not None and bool(self.cfg.get("feed.debug_sampling", False)):
            try:
                from .feed_debug import FeedSampler

                self.feed_sampler = FeedSampler(self.cfg, ROOT, self._log)
            except Exception as exc:
                self._log(f"自动投喂调试采样初始化失败：{type(exc).__name__}: {exc}")
        self._start_hotkey()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.fps_engine.start()
        self.root.after(100, self._tick)
        self.root.after(350, self._maybe_show_first_run)
        self._log("Better Petit Planet v1.3 已启动。任务可独立开关；帧率设置默认关闭，可在帧率设置页开启。")
        if self._feed_error:
            self._log(f"自动投喂初始化失败：{self._feed_error}")
        if self._recipe_error:
            self._log(f"菜谱提示初始化失败：{self._recipe_error}")
        for category in CATEGORY_ORDER:
            error = self._catch_errors.get(category, "")
            if error:
                self._log(
                    f"{CATEGORY_LABELS.get(category, category)}初始化失败：{error}"
                )
        if self.capture.window is not None and hasattr(self, "window_label"):
            self.window_label.configure(text=f"游戏窗口：{self.capture.window.title}")

    def _build_ui(self) -> None:
        from .ui import build_ui
        build_ui(self)

    def _open_docs(self) -> None:
        if self._docs_win is not None and self._docs_win.winfo_exists():
            self._docs_win.lift()
            return
        win = tk.Toplevel(self.root)
        self._docs_win = win
        win.title("BetterPP · 文档与教程")
        try:
            from .ui import get_palette

            pal = get_palette()
        except Exception:
            pal = {
                "BG": "#0b0e13", "CARD": "#151a22", "CARD2": "#10151d",
                "BORDER": "#232c39", "TEXT": "#e8eef5", "LOG_BG": "#0d1219",
                "LOG_FG": "#aab8c8", "BTN_BG": "#232b37", "BTN_HOVER": "#2f3948",
            }
        win.configure(bg=pal["BG"])
        win.geometry("820x650")
        win.minsize(680, 520)
        header = tk.Frame(win, bg=pal["BG"])
        header.pack(fill=tk.X, padx=22, pady=(16, 8))
        tk.Label(
            header, text="文档与教程", bg=pal["BG"], fg=pal["TEXT"],
            font=("Microsoft YaHei UI", 17, "bold"),
        ).pack(side=tk.LEFT)
        tk.Button(
            header, text="关闭", command=win.destroy, bg=pal["BTN_BG"], fg=pal["TEXT"],
            activebackground=pal["BTN_HOVER"], activeforeground=pal["TEXT"],
            relief=tk.FLAT, bd=0, padx=14, pady=4, cursor="hand2",
        ).pack(side=tk.RIGHT)
        body = tk.Frame(win, bg=pal["LOG_BG"])
        body.pack(fill=tk.BOTH, expand=True, padx=22, pady=(0, 18))
        text = tk.Text(
            body, wrap=tk.WORD, bg=pal["LOG_BG"], fg=pal["LOG_FG"], insertbackground=pal["LOG_FG"],
            relief=tk.FLAT, bd=0, font=("Microsoft YaHei UI", 11), padx=14, pady=12,
        )
        scroll = tk.Scrollbar(body, command=text.yview, bg=pal["CARD"], troughcolor=pal["LOG_BG"])
        text.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        chunks = []
        for name in ("README.md", "使用说明.txt"):
            try:
                chunks.append((ROOT / name).read_text(encoding="utf-8"))
            except OSError:
                pass
        text.insert(tk.END, "\n\n".join(chunks) if chunks else "文档文件缺失。")
        text.configure(state=tk.DISABLED)
        win.protocol("WM_DELETE_WINDOW", win.destroy)

    def _log(self, message: str) -> None:
        self.log_queue.put(time.strftime("%H:%M:%S ") + message)
        try:
            from .config import ROOT

            path = ROOT / "logs" / f"betterpp_{time.strftime('%Y%m%d')}.log"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
        except OSError:
            pass

    def _set_status(self, text: str) -> None:
        self.status_queue.put(text)

    def _flush(self) -> None:
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, line + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        while True:
            try:
                status = self.status_queue.get_nowait()
            except queue.Empty:
                break
            self.status_var.set(status)

    def _read_ui_data(self) -> dict:
        try:
            data = json.loads((ROOT / "config" / "ui.json").read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _write_ui_data(self, data: dict) -> None:
        path = ROOT / "config" / "ui.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        self._ui_data = data

    def _load_settings(self) -> dict:
        settings = dict(DEFAULT_UI_SETTINGS)
        saved = self._ui_data.get("settings")
        if isinstance(saved, dict):
            for key in settings:
                if key in saved:
                    settings[key] = saved[key]
        if settings.get("theme") not in ("dark", "light"):
            settings["theme"] = "dark"
        if settings.get("accent") not in ("blue", "green", "orange", "pink", "purple", "red"):
            settings["accent"] = "blue"
        for key in ("remember_tasks", "confirm_exit_running", "minimize_panel"):
            settings[key] = bool(settings.get(key, True))
        if settings.get("stop_hotkey") not in HOTKEY_STOP_CHOICES:
            settings["stop_hotkey"] = "F12"
        if settings.get("start_hotkey") not in HOTKEY_START_CHOICES:
            settings["start_hotkey"] = "无"
        if settings["start_hotkey"] == settings["stop_hotkey"]:
            settings["start_hotkey"] = "无"
        saved_raw = self._ui_data.get("settings")
        if isinstance(saved_raw, dict) and (
            "background_image" in saved_raw or "background_opacity" in saved_raw
        ):
            try:
                data = self._read_ui_data()
                raw = data.get("settings")
                if isinstance(raw, dict):
                    raw.pop("background_image", None)
                    raw.pop("background_opacity", None)
                    self._write_ui_data(data)
            except Exception:
                pass
        return settings

    def _save_settings(self) -> None:
        try:
            data = self._read_ui_data()
            data["settings"] = dict(self._settings)
            self._write_ui_data(data)
        except Exception as exc:
            self._log(f"保存设置失败：{exc}")

    def _change_setting(self, key: str, value, refresh_tab: str | None = None) -> None:
        if key == "stop_hotkey":
            if value not in HOTKEY_STOP_CHOICES:
                return
            self._settings["stop_hotkey"] = value
            if self._settings.get("start_hotkey") == value:
                self._settings["start_hotkey"] = "无"
            self._save_settings()
            self._log(f"停止任务快捷键已设为 {value}")
            if hasattr(self, "stop_btn"):
                self.stop_btn.configure(text=f"停止（{value}）")
            if hasattr(self, "sidebar_hotkey_label"):
                self.sidebar_hotkey_label.configure(text=f"{value} 随时停止\nv1.3 · 外部识别")
            if hasattr(self, "start_hint_label"):
                self.start_hint_label.configure(text=f"{value} 可在任何时候停止")
            if refresh_tab and hasattr(self, "_show_settings_tab"):
                self._show_settings_tab(refresh_tab)
            return
        if key == "start_hotkey":
            if value not in HOTKEY_START_CHOICES:
                return
            if value != "无" and value == self._settings.get("stop_hotkey"):
                messagebox.showinfo(
                    "快捷键冲突",
                    f"开始任务快捷键不能与停止任务快捷键（{value}）相同。",
                )
                if refresh_tab and hasattr(self, "_show_settings_tab"):
                    self._show_settings_tab(refresh_tab)
                return
            self._settings["start_hotkey"] = value
            self._save_settings()
            self._log(f"开始任务快捷键已设为 {value}")
            if refresh_tab and hasattr(self, "_show_settings_tab"):
                self._show_settings_tab(refresh_tab)
            return
        if key in ("theme", "accent"):
            self._settings[key] = value
            self._save_settings()
            self._log(("切换主题：" if key == "theme" else "切换界面主色：") + str(value))
            self.root.after(30, lambda: self._rebuild_ui(page="settings", tab="appearance"))
            return
        if key in ("remember_tasks", "confirm_exit_running", "minimize_panel"):
            self._settings[key] = bool(value)
            self._save_settings()
            if key == "minimize_panel" and hasattr(self, "minimize_var"):
                self.minimize_var.set(bool(value))
            return
        self._settings[key] = value
        self._save_settings()

    def _rebuild_ui(self, page: str | None = None, tab: str | None = None) -> None:
        """Rebuild the main UI in-place so theme/accent changes apply immediately."""
        page = page or getattr(self, "_page", "start")
        tab = tab or getattr(self, "_settings_tab", "appearance")
        vals = {}
        for key in (
            "bite",
            "pickup",
            "feed",
            "recipe",
            "catch_fish",
            "catch_coast",
            "catch_insect",
            "minimize",
        ):
            var = getattr(self, f"{key}_var", None)
            if var is not None:
                vals[key] = bool(var.get())
        pickup_text = self.pickup_mode_var.get() if hasattr(self, "pickup_mode_var") else None
        status_text = self.status_var.get() if hasattr(self, "status_var") else "待机"
        log_content = ""
        if hasattr(self, "log_text"):
            try:
                log_content = self.log_text.get("1.0", "end-1c")
            except Exception:
                pass
        for child in list(self.root.winfo_children()):
            child.destroy()
        self._build_ui()
        for key, val in vals.items():
            var = getattr(self, f"{key}_var", None)
            if var is not None:
                var.set(val)
        if pickup_text is not None and hasattr(self, "pickup_mode_var"):
            self.pickup_mode_var.set(pickup_text)
        if hasattr(self, "status_var"):
            self.status_var.set(status_text)
        if log_content and hasattr(self, "log_text"):
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert("1.0", log_content)
            self.log_text.configure(state=tk.DISABLED)
        if hasattr(self, "_show_page"):
            self._show_page(page)
        if page == "settings" and hasattr(self, "_show_settings_tab"):
            self._show_settings_tab(tab)
        if self.capture.window is not None and hasattr(self, "window_label"):
            try:
                self.window_label.configure(text=f"游戏窗口：{self.capture.window.title}")
            except Exception:
                pass
        if self.running:
            self.start_btn.configure(state=tk.DISABLED)
            self.stop_btn.configure(state=tk.NORMAL)

    def _first_run_done(self) -> bool:
        # New declaration-only notice uses its own key so users upgrading from
        # the old 6-step onboarding still see the updated notice once.
        return bool(self._ui_data.get("notice_ack", False)) or bool(
            self._read_ui_data().get("notice_ack", False)
        )

    def _mark_first_run_done(self) -> None:
        try:
            data = self._read_ui_data()
            data["notice_ack"] = True
            data["first_run_done"] = True
            self._write_ui_data(data)
        except Exception:
            pass

    def _maybe_show_first_run(self) -> None:
        if self._first_run_done():
            return
        from .onboarding import show_notice

        ok = show_notice(self, first_run=True)
        if ok:
            self._mark_first_run_done()
        else:
            self.root.after(50, lambda: self._on_close(force_exit=True))

    def _show_notice_again(self) -> None:
        from .onboarding import show_notice

        show_notice(self, first_run=False)

    def _guide_seen(self, key: str) -> bool:
        data = self._read_ui_data()
        seen = data.get("guides_seen")
        return bool(isinstance(seen, dict) and seen.get(key))

    def _legacy_guide_seen(self, key: str) -> bool:
        """Migrate the old single \"catch\" guide state to 渔获统计."""
        if key != "catch_fish":
            return False
        data = self._read_ui_data()
        seen = data.get("guides_seen")
        return bool(isinstance(seen, dict) and seen.get("catch"))

    def _mark_guide_seen(self, key: str) -> None:
        try:
            data = self._read_ui_data()
            seen = data.get("guides_seen")
            if not isinstance(seen, dict):
                seen = {}
            seen[key] = True
            data["guides_seen"] = seen
            self._write_ui_data(data)
        except Exception:
            pass

    def _maybe_feature_guide(self, key: str) -> None:
        if key not in FEATURE_GUIDE_ORDER or self._guide_seen(key) or self._legacy_guide_seen(key):
            return
        # Mark first to avoid re-entrant prompts from rapid switch clicks.
        self._mark_guide_seen(key)
        try:
            from .onboarding import show_feature_guide

            show_feature_guide(self, key)
        except Exception as exc:
            self._log(f"显示功能引导失败：{exc}")

    def _show_pending_feature_guides(self) -> None:
        enabled = {
            "bite": self._bite_enabled,
            "pickup": self._pickup_enabled,
            "feed": self._feed_enabled,
            "recipe": self._recipe_enabled,
            "catch_fish": self._catch_fish_enabled,
            "catch_coast": self._catch_coast_enabled,
            "catch_insect": self._catch_insect_enabled,
        }
        for key in FEATURE_GUIDE_ORDER:
            if enabled.get(key) and not self._guide_seen(key) and not self._legacy_guide_seen(key):
                self._maybe_feature_guide(key)

    def _reset_feature_guides(self) -> None:
        try:
            data = self._read_ui_data()
            data.pop("guides_seen", None)
            self._write_ui_data(data)
            self._log("已重置功能新手引导记录")
            messagebox.showinfo(
                "已重置功能引导",
                "下次首次开启各功能时，会再次弹出对应的新手引导。",
            )
        except Exception as exc:
            self._log(f"重置功能引导失败：{exc}")

    def _load_task_states(self) -> dict[str, bool]:
        """Load saved task switch states; first run / remember off => all off."""
        keys = (
            "bite",
            "pickup",
            "feed",
            "recipe",
            "catch_fish",
            "catch_coast",
            "catch_insect",
        )
        states = {key: False for key in keys}
        if not self._settings.get("remember_tasks", True):
            return states
        saved = self._ui_data.get("tasks")
        if isinstance(saved, dict):
            for key in keys:
                if key in saved:
                    states[key] = bool(saved[key])
            # 旧版把渔获统计保存在 "catch"；升级后迁移到渔获统计开关，
            # 赶海/捉虫保持默认关闭。
            if "catch" in saved and "catch_fish" not in saved:
                states["catch_fish"] = bool(saved["catch"])
        return states

    def _save_task_states(self) -> None:
        """Persist task switch states on exit, keeping other ui.json keys intact."""
        try:
            if not self._settings.get("remember_tasks", True):
                return
            data = self._read_ui_data()
            data["tasks"] = {
                "bite": bool(self.bite_var.get()) if hasattr(self, "bite_var") else False,
                "pickup": bool(self.pickup_var.get()) if hasattr(self, "pickup_var") else False,
                "feed": bool(self.feed_var.get()) if hasattr(self, "feed_var") else False,
                "recipe": bool(self.recipe_var.get()) if hasattr(self, "recipe_var") else False,
                "catch_fish": bool(self.catch_fish_var.get())
                if hasattr(self, "catch_fish_var")
                else False,
                "catch_coast": bool(self.catch_coast_var.get())
                if hasattr(self, "catch_coast_var")
                else False,
                "catch_insect": bool(self.catch_insect_var.get())
                if hasattr(self, "catch_insect_var")
                else False,
            }
            data["settings"] = dict(self._settings)
            self._write_ui_data(data)
        except Exception:
            pass

    def _load_pickup_mode(self) -> str:
        mode = self._ui_data.get("pickup_mode", "hold")
        return "tap" if mode == "tap" else "hold"

    def _save_pickup_mode(self) -> None:
        try:
            data = self._read_ui_data()
            data["pickup_mode"] = self._pickup_mode
            self._write_ui_data(data)
        except OSError:
            pass

    def _set_pickup_mode(self, mode: str) -> None:
        self._pickup_mode = "tap" if mode == "tap" else "hold"
        if hasattr(self, "pickup_mode_var"):
            self.pickup_mode_var.set("点按 F 键" if self._pickup_mode == "tap" else "长按 F 键")
        self._sync_toggles()
        self._save_pickup_mode()
        self._log("拾取模式：" + ("点按 F 键" if self._pickup_mode == "tap" else "长按 F 键"))
        if hasattr(self, "_show_settings_tab"):
            self._show_settings_tab("tasks")

    def _get_feed_hint(self) -> tuple[int, int]:
        hint = self._read_ui_data().get("feed_hud_hint")
        if isinstance(hint, (list, tuple)) and len(hint) == 2:
            try:
                return int(hint[0]), int(hint[1])
            except Exception:
                pass
        return DEFAULT_HUD_HINT

    def _reset_feed_hint(self) -> None:
        if not messagebox.askyesno("重置投喂位置", "将自动投喂 HUD 锚点重置为默认位置？"):
            return
        try:
            data = self._read_ui_data()
            data["feed_hud_hint"] = [int(DEFAULT_HUD_HINT[0]), int(DEFAULT_HUD_HINT[1])]
            self._write_ui_data(data)
            if self.feed_detector is not None:
                self.feed_detector.hint = DEFAULT_HUD_HINT
            self._log(f"自动投喂 HUD 锚点已重置为默认 {DEFAULT_HUD_HINT[0]},{DEFAULT_HUD_HINT[1]}")
            if hasattr(self, "_show_settings_tab"):
                self._show_settings_tab("tasks")
        except Exception as exc:
            self._log(f"重置投喂位置失败：{exc}")

    def _open_path(self, path: Path) -> None:
        try:
            os.startfile(str(path))
        except Exception as exc:
            messagebox.showerror("打开失败", f"无法打开：{path}\n{exc}")

    def _open_folder(self, rel: str) -> None:
        path = ROOT / rel if rel else ROOT
        try:
            path.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        self._open_path(path)

    def _clear_logs(self) -> None:
        if not messagebox.askyesno("清理日志文件", "确定删除 logs 目录下的所有 .log 日志文件吗？"):
            return
        logs_dir = ROOT / "logs"
        removed = 0
        failed = 0
        if logs_dir.exists():
            for item in logs_dir.glob("*.log"):
                try:
                    item.unlink()
                    removed += 1
                except Exception:
                    failed += 1
        self._log(f"已清理日志文件 {removed} 个" + (f"，{failed} 个未能删除" if failed else ""))
        if hasattr(self, "_show_settings_tab"):
            self._show_settings_tab("debug")

    def _catch_enabled_map(self) -> dict[str, bool]:
        return {
            "fish": bool(
                self.catch_fish_var.get()
                if hasattr(self, "catch_fish_var")
                else self._catch_fish_enabled
            ),
            "coast": bool(
                self.catch_coast_var.get()
                if hasattr(self, "catch_coast_var")
                else self._catch_coast_enabled
            ),
            "insect": bool(
                self.catch_insect_var.get()
                if hasattr(self, "catch_insect_var")
                else self._catch_insect_enabled
            ),
        }

    def _catch_flags_map(self) -> dict[str, bool]:
        """Plain-bool snapshot safe to read from the worker thread."""
        return {
            "fish": bool(self._catch_fish_enabled),
            "coast": bool(self._catch_coast_enabled),
            "insect": bool(self._catch_insect_enabled),
        }

    def _sync_toggles(self) -> None:
        self._bite_enabled = bool(self.bite_var.get())
        self._pickup_enabled = bool(self.pickup_var.get())
        self._feed_enabled = bool(self.feed_var.get()) if hasattr(self, "feed_var") else False
        self._recipe_enabled = (
            bool(self.recipe_var.get()) if hasattr(self, "recipe_var") else False
        )
        catch_enabled = self._catch_enabled_map()
        self._catch_fish_enabled = catch_enabled["fish"]
        self._catch_coast_enabled = catch_enabled["coast"]
        self._catch_insect_enabled = catch_enabled["insect"]
        if hasattr(self, "pickup_mode_var"):
            self._pickup_mode = (
                "tap" if "点按" in str(self.pickup_mode_var.get()) else "hold"
            )

    def _on_task_toggle(self, key: str) -> None:
        """Update task flags; every task can be toggled independently."""
        variables = {
            "bite": getattr(self, "bite_var", None),
            "pickup": getattr(self, "pickup_var", None),
            "feed": getattr(self, "feed_var", None),
            "recipe": getattr(self, "recipe_var", None),
            "catch_fish": getattr(self, "catch_fish_var", None),
            "catch_coast": getattr(self, "catch_coast_var", None),
            "catch_insect": getattr(self, "catch_insect_var", None),
        }
        var = variables.get(key)
        if var is None:
            self._sync_toggles()
            return
        enabled = bool(var.get())
        self._sync_toggles()
        if enabled and key in CATCH_TASK_LOOKUP:
            category = CATCH_TASK_LOOKUP[key]
            if getattr(self, "catch_monitors", None) and self.catch_monitors.get(category) is None:
                label = CATEGORY_LABELS.get(category, category)
                error = self._catch_errors.get(category, "未知错误")
                self._log(f"{label}不可用：{error}")
                messagebox.showerror(
                    f"{label}不可用",
                    f"{label}初始化失败：{error}\n"
                    "请确认提示模板与对应图鉴文件完整后重新打开程序。",
                )
                var.set(False)
                self._sync_toggles()
                if hasattr(self, "_refresh_catch_page"):
                    try:
                        self._refresh_catch_page()
                    except Exception:
                        pass
                return
        if self.running and enabled:
            if key == "feed":
                self._start_feed_worker()
            elif key == "recipe":
                self._start_recipe_worker()
            elif key in CATCH_TASK_LOOKUP:
                self._start_catch_worker()
        if enabled:
            self._maybe_feature_guide(key)
        if hasattr(self, "_refresh_catch_page"):
            try:
                self._refresh_catch_page()
            except Exception:
                pass

    def _on_pickup_mode_changed(self) -> None:
        self._sync_toggles()
        self._save_pickup_mode()
        self._log("拾取模式：" + ("点按 F 键" if self._pickup_mode == "tap" else "长按 F 键"))
        if hasattr(self, "_show_settings_tab"):
            self._show_settings_tab("tasks")

    def _enabled_names(self) -> list[str]:
        names: list[str] = []
        if self._bite_enabled:
            names.append("自动咬钩")
        if self._pickup_enabled:
            names.append("自动拾取")
        if self._feed_enabled:
            names.append("自动投喂")
        if self._recipe_enabled:
            names.append("菜谱提示")
        active_catch = self._enabled_catch_categories()
        if active_catch:
            detail = "、".join(CATEGORY_LABELS[cat] for cat in active_catch)
            names.append(f"生物统计（{detail}）")
        return names

    def _enabled_catch_categories(self) -> list[str]:
        enabled = self._catch_enabled_map()
        return [category for category in CATEGORY_ORDER if enabled.get(category)]

    def _start(self) -> None:
        if self.running:
            return
        self._sync_toggles()
        if not self._enabled_names():
            messagebox.showwarning("没有功能", "请至少勾选一个功能再开始。")
            return
        self._show_pending_feature_guides()
        if self._feed_enabled and self.feed_task is None:
            messagebox.showerror(
                "自动投喂不可用",
                f"自动投喂模板加载失败：{self._feed_error}\n"
                "请确认 templates/feed 文件夹与程序在同一目录。",
            )
            return
        if self._recipe_enabled and self.recipe_task is None:
            messagebox.showerror(
                "菜谱提示不可用",
                f"菜谱数据加载失败：{self._recipe_error}\n"
                "请确认 data/recipes.json 与程序在同一目录。",
            )
            return
        enabled_catch = self._enabled_catch_categories()
        for category in enabled_catch:
            monitor = self.catch_monitors.get(category)
            if monitor is None:
                label = CATEGORY_LABELS.get(category, category)
                error = self._catch_errors.get(category, "未知错误")
                messagebox.showerror(
                    f"{label}不可用",
                    f"{label}初始化失败：{error}\n"
                    "请确认 templates/catch/catch_badge.png、"
                    "data/fish_encyclopedia.json、data/coast_encyclopedia.json、"
                    "data/insect_encyclopedia.json 与程序在同一目录。",
                )
                return
        self.capture.refresh_window()
        if self.capture.window is None:
            messagebox.showerror("找不到游戏", "请先启动《星布谷地》，并保持窗口可见。")
            return
        if self.capture.window.minimized:
            messagebox.showerror("窗口最小化", "请先恢复游戏窗口。")
            return
        self.running = True
        self.stop_event.clear()
        for store in self.catch_stores.values():
            store.reset_session()
        for monitor in self.catch_monitors.values():
            if monitor is not None:
                monitor.reset()
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.status_var.set("守候中…")
        self.window_label.configure(text=f"窗口：{self.capture.window.title}")
        self._panel_minimized = bool(self.minimize_var.get())
        if self._panel_minimized:
            self.root.iconify()
        self.worker = threading.Thread(target=self._run, daemon=True)
        self.worker.start()
        # 自动投喂在独立线程中抓帧/检测，避免全屏定位模板匹配阻塞自动咬钩。
        if self._feed_enabled:
            self._start_feed_worker()
        # 菜谱提示只读取画面并叠加透明窗口，不发送任何输入，可在任意模式下运行。
        if self._recipe_enabled:
            self._start_recipe_worker()
        # 生物统计只读取画面识别提示，不发送任何输入，可与其他任务同时运行。
        if enabled_catch:
            self._start_catch_worker()
        self.root.after(200, self._poll_worker)

    def _run(self) -> None:
        self._log("开始运行：" + "、".join(self._enabled_names()))
        try:
            self.capture.focus()
        except CaptureError as exc:
            self._log(f"聚焦游戏失败：{exc}")
        next_pickup_scan = 0.0
        try:
            while not self.stop_event.is_set():
                if not (self._bite_enabled or self._pickup_enabled):
                    # 只开了自动投喂：由投喂线程单独抓帧，主循环不重复截屏。
                    self.stop_event.wait(0.2)
                    continue
                try:
                    frame, _ = self.capture.grab()
                except CaptureError as exc:
                    self._log(f"截屏失败：{exc}")
                    self.stop_event.wait(1.0)
                    continue

                now = time.monotonic()
                if self._bite_enabled:
                    bite = self.bite_detector.detect(frame)
                    if bite is not None:
                        self._handle_click(
                            bite.score,
                            bite.x + bite.w // 2,
                            bite.y + bite.h // 2,
                            "咬钩",
                        )
                        continue

                if self._pickup_enabled and now >= next_pickup_scan:
                    next_pickup_scan = now + 0.20
                    pickup_hit = self.pickup_detector.detect(frame)
                    if pickup_hit is not None:
                        self._handle_auto_pickup(pickup_hit)
                        continue

                time.sleep(float(self.cfg.get("scan_interval", 0.04)))
        except Exception as exc:
            self._log(f"运行异常：{exc}")
        finally:
            self.controller.stop_all()
            self._log("已停止。")

    def _start_feed_worker(self) -> None:
        if self.feed_task is None:
            return
        if self.feed_worker is not None and self.feed_worker.is_alive():
            return
        self._feed_run_id += 1
        run_id = self._feed_run_id
        self.feed_worker = threading.Thread(
            target=self._run_feed_only, args=(run_id,), daemon=True
        )
        self.feed_worker.start()

    def _run_feed_only(self, run_id: int) -> None:
        """Feed monitor running in its own thread."""
        if self.feed_task is None:
            return
        with self._feed_op_lock:
            self.feed_task.reset()
        active = False
        last_grab = 0.0
        try:
            while not self.stop_event.is_set() and run_id == self._feed_run_id:
                if not self._feed_enabled:
                    with self._feed_op_lock:
                        self.feed_task.reset()
                    if active:
                        self._log("自动投喂：已关闭。")
                        active = False
                    last_grab = 0.0
                    self.stop_event.wait(0.2)
                    continue
                if not active:
                    with self._feed_op_lock:
                        self.feed_task.reset()
                    self._log("自动投喂：已开启。")
                    active = True
                    last_grab = 0.0

                now = time.monotonic()
                if last_grab > 0.0 and now - last_grab < SCAN_INTERVAL:
                    self.stop_event.wait(min(0.05, SCAN_INTERVAL - (now - last_grab)))
                    continue

                try:
                    frame, _ = self.capture.grab()
                except CaptureError as exc:
                    self._log(f"自动投喂截屏失败：{exc}")
                    last_grab = time.monotonic()
                    self.stop_event.wait(1.0)
                    continue
                last_grab = time.monotonic()
                if (
                    self.stop_event.is_set()
                    or not self._feed_enabled
                    or run_id != self._feed_run_id
                ):
                    continue
                with self._feed_op_lock:
                    if (
                        self.stop_event.is_set()
                        or not self._feed_enabled
                        or run_id != self._feed_run_id
                    ):
                        continue
                    self.feed_task.step(frame, time.monotonic())
                    if self.feed_sampler is not None:
                        self.feed_sampler.capture(frame, self.feed_task)
        except Exception as exc:
            self._log(f"自动投喂运行异常：{exc}")
        finally:
            if run_id == self._feed_run_id:
                with self._feed_op_lock:
                    if run_id == self._feed_run_id:
                        self.feed_task.reset()

    def _start_recipe_worker(self) -> None:
        if self.recipe_task is None:
            return
        if self.recipe_worker is not None and self.recipe_worker.is_alive():
            return
        self._recipe_run_id += 1
        run_id = self._recipe_run_id
        self.recipe_worker = threading.Thread(
            target=self._run_recipe, args=(run_id,), daemon=True
        )
        self.recipe_worker.start()

    def _run_recipe(self, run_id: int) -> None:
        """Recipe hint monitor: read-only screen scan, never sends input."""
        if self.recipe_task is None:
            return
        self.recipe_task.reset()
        self._recipe_queue.put({"visible": False})
        active = False
        last_grab = 0.0
        last_capture_error = 0.0
        scan_interval = float(self.cfg.get("recipe.scan_interval", 0.35))
        try:
            while not self.stop_event.is_set() and run_id == self._recipe_run_id:
                if not self._recipe_enabled:
                    if active:
                        self.recipe_task.reset()
                        self._recipe_queue.put({"visible": False})
                        self._log("菜谱提示：已关闭。")
                        active = False
                    last_grab = 0.0
                    self.stop_event.wait(0.2)
                    continue
                if not active:
                    self.recipe_task.reset()
                    self._log("菜谱提示：已开启，等待进入烹饪界面。")
                    active = True
                    last_grab = 0.0

                now = time.monotonic()
                if last_grab > 0.0 and now - last_grab < scan_interval:
                    self.stop_event.wait(min(0.1, scan_interval - (now - last_grab)))
                    continue

                try:
                    frame, meta = self.capture.grab()
                except CaptureError as exc:
                    last_grab = time.monotonic()
                    if last_grab - last_capture_error >= 5.0:
                        self._log(f"菜谱提示截屏失败：{exc}")
                        last_capture_error = last_grab
                    if self.recipe_task.state != "hidden":
                        self.recipe_task.reset()
                        self._recipe_queue.put({"visible": False})
                    self.stop_event.wait(0.5)
                    continue

                last_grab = time.monotonic()
                payload = self.recipe_task.step(frame, meta, time.monotonic())
                if payload is not None:
                    self._recipe_queue.put(payload)
        except Exception as exc:
            self._log(f"菜谱提示运行异常：{exc}")
            self._recipe_queue.put({"visible": False})
        finally:
            if run_id == self._recipe_run_id:
                self.recipe_task.reset()
                self._recipe_queue.put({"visible": False})

    def _flush_recipe(self) -> None:
        latest = None
        while True:
            try:
                latest = self._recipe_queue.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            self.recipe_overlay.update(latest)
        if (
            not self.running
            or not self._recipe_enabled
            or not self.capture.is_foreground()
        ):
            self.recipe_overlay.hide()

    def _start_catch_worker(self) -> None:
        if not any(monitor is not None for monitor in self.catch_monitors.values()):
            return
        if self.catch_worker is not None and self.catch_worker.is_alive():
            return
        self._catch_run_id += 1
        run_id = self._catch_run_id
        self.catch_worker = threading.Thread(
            target=self._run_catch, args=(run_id,), daemon=True
        )
        self.catch_worker.start()

    def _run_catch(self, run_id: int) -> None:
        """Bio stats monitor: read-only screen scan, never sends input."""
        monitors = {
            category: monitor
            for category, monitor in self.catch_monitors.items()
            if monitor is not None
        }
        if not monitors:
            return
        active = {category: False for category in CATEGORY_ORDER}
        last_grab = 0.0
        last_capture_error = 0.0
        scan_interval = float(self.cfg.get("catch.scan_interval", 0.18))
        try:
            while not self.stop_event.is_set() and run_id == self._catch_run_id:
                enabled = self._catch_flags_map()
                enabled = {
                    category: bool(enabled.get(category)) and category in monitors
                    for category in CATEGORY_ORDER
                }
                for category in CATEGORY_ORDER:
                    monitor = monitors.get(category)
                    if monitor is None:
                        continue
                    label = CATEGORY_LABELS.get(category, category)
                    if enabled[category] and not active[category]:
                        monitor.reset()
                        self._log(f"{label}：已开启，等待提示。")
                        active[category] = True
                        last_grab = 0.0
                    elif not enabled[category] and active[category]:
                        monitor.reset()
                        self._log(f"{label}：已关闭。")
                        active[category] = False
                if not any(enabled.values()):
                    last_grab = 0.0
                    self.stop_event.wait(0.2)
                    continue

                now = time.monotonic()
                if last_grab > 0.0 and now - last_grab < scan_interval:
                    self.stop_event.wait(min(0.06, scan_interval - (now - last_grab)))
                    continue

                try:
                    frame, _ = self.capture.grab()
                except CaptureError as exc:
                    last_grab = time.monotonic()
                    for monitor in monitors.values():
                        monitor.reset()
                    if last_grab - last_capture_error >= 5.0:
                        self._log(f"生物统计截屏失败：{exc}")
                        last_capture_error = last_grab
                    self.stop_event.wait(0.5)
                    continue

                last_grab = time.monotonic()
                # 只在游戏窗口位于前台时统计，避免窗口失焦后停在旧画面造成误判。
                if not self.capture.is_foreground():
                    for monitor in monitors.values():
                        monitor.reset()
                    self.stop_event.wait(0.15)
                    continue

                for category in CATEGORY_ORDER:
                    if not enabled.get(category):
                        continue
                    monitor = monitors.get(category)
                    detector = self.catch_detectors.get(category)
                    store = self.catch_stores.get(category)
                    if monitor is None or detector is None or store is None:
                        continue
                    label = CATEGORY_LABELS.get(category, category)
                    try:
                        event = monitor.step(frame, time.monotonic())
                    except Exception as exc:
                        self._log(f"{label}识别异常：{exc}")
                        monitor.reset()
                        continue
                    if not event:
                        continue
                    if not self._catch_flags_map().get(category):
                        continue
                    name = event["name"]
                    raw = str(event.get("raw", "") or "")
                    known = bool(event.get("known", event.get("matched")))
                    rarity = str(event.get("rarity", "") or "")
                    try:
                        snap = store.add(name)
                    except Exception as exc:
                        self._log(f"{label}保存失败：{exc}")
                        continue
                    if known:
                        rarity_note = f"【{rarity}】" if rarity else ""
                        raw_note = (
                            f"，OCR 原文「{raw}」" if raw and raw != name else ""
                        )
                    else:
                        rarity_note = "【杂项】"
                        raw_note = f"（不在{detector.encyclopedia_label}中，按 OCR 原文记录）"
                    self._log(
                        f"{label}：+1 {name}{rarity_note}{raw_note}"
                        f"（本次运行 {snap['session_total']} · 今日 {snap['today_total']}"
                        f" · 累计 {snap['total']}）"
                    )
                    self._catch_queue.put(
                        {"event": event, "snapshot": snap, "category": category}
                    )
        except Exception as exc:
            self._log(f"生物统计运行异常：{exc}")
        finally:
            if run_id == self._catch_run_id:
                for monitor in monitors.values():
                    monitor.reset()

    def _flush_catch(self) -> None:
        changed = False
        while True:
            try:
                self._catch_queue.get_nowait()
                changed = True
            except queue.Empty:
                break
        if changed:
            self._refresh_catch_ui()

    def _refresh_catch_ui(self) -> None:
        callback = getattr(self, "_refresh_catch_page", None)
        if callable(callback):
            try:
                callback()
            except Exception:
                pass

    def _clear_catch_stats(self) -> None:
        category = getattr(self, "_catch_category", "fish")
        store = self.catch_stores.get(category)
        if store is None:
            return
        label = CATEGORY_LABELS.get(category, category)
        if not messagebox.askyesno(
            f"清空{label}",
            f"确定清空累计、今日与本次运行的全部{label}记录吗？\n此操作不可撤销。",
        ):
            return
        store.clear()
        monitor = self.catch_monitors.get(category)
        if monitor is not None:
            monitor.reset()
        self._log(f"{label}：已清空全部记录。")
        self._refresh_catch_ui()

    def _handle_click(self, score: float, cx: int, cy: int, label: str) -> None:
        now = time.monotonic()
        last = self._last_icon
        if last is not None and now - last[0] < 2.5:
            if math.hypot(cx - last[1], cy - last[2]) < 70:
                self.stop_event.wait(0.2)
                return
        self._log(f"检测到{label}（匹配度 {score:.2f}），点击左键（不移动光标）")
        if not self._ensure_foreground(label):
            return
        self.status_queue.put(
            "咬钩！点按左键…" if label == "咬钩" else f"点击{label}图标…"
        )
        self.controller.click()
        self._last_icon = (now, cx, cy)
        self.stop_event.wait(float(self.cfg.get("cooldown", 1.0)))
        self.status_queue.put("守候中…")

    def _handle_auto_pickup(self, hit: PickupHit) -> None:
        cx = hit.x + hit.w // 2
        cy = hit.y + hit.h // 2
        now = time.monotonic()
        last = self._last_pickup
        if last is not None and now - last[0] < 3.0:
            if math.hypot(cx - last[1], cy - last[2]) < 80:
                return
        key = str(self.cfg.get("pickup.key", "f"))
        hold = float(self.cfg.get("pickup.hold_seconds", 2.0))
        if self._pickup_mode == "tap":
            self._log(f"检测到拾取按钮（匹配度 {hit.score:.3f}），点按 F 键")
            if not self._ensure_foreground("拾取"):
                return
            self._last_pickup = (now, cx, cy)
            self.status_queue.put("拾取中：点按 F 键…")
            self.controller.press_key(key)
            self._log("已点按 F 键")
        else:
            self._log(f"检测到拾取按钮（匹配度 {hit.score:.3f}），按住 F 键 {hold:g} 秒")
            if not self._ensure_foreground("拾取"):
                return
            self._last_pickup = (now, cx, cy)
            self.status_queue.put(f"拾取中：按住 F 键 {hold:g} 秒…")
            ok = self.controller.hold_key(key, hold, self.stop_event)
            self._log(f"已按住 F 键 {hold:g} 秒" if ok else "拾取按键被中断")
        self.status_queue.put("守候中…")
        self.stop_event.wait(float(self.cfg.get("pickup.cooldown", 1.0)))

    def _ensure_foreground(self, what: str) -> bool:
        if self.capture.is_foreground():
            return True
        try:
            self.capture.focus()
        except CaptureError:
            pass
        self.stop_event.wait(0.1)
        if self.capture.is_foreground():
            return True
        self._log(f"游戏不在前台，跳过{what}；请保持游戏窗口在前台")
        return False

    def _test_capture(self) -> None:
        try:
            frame, meta = self.capture.grab()
        except CaptureError as exc:
            messagebox.showerror("截屏失败", str(exc))
            return
        from .config import ROOT

        out = ROOT / "debug" / f"test_{time.strftime('%H%M%S')}.jpg"
        out.parent.mkdir(parents=True, exist_ok=True)
        import cv2

        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        out.write_bytes(buf.tobytes())
        self._log(f"截屏成功：{meta.raw_width}x{meta.raw_height}，已保存 {out.name}")

    def _poll_worker(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.root.after(300, self._poll_worker)
        else:
            self._done()

    def _done(self) -> None:
        self.running = False
        self._pending_minimize = False
        self.stop_event.set()
        self.recipe_overlay.hide()
        if self.feed_worker is not None:
            try:
                self.feed_worker.join(timeout=1.5)
            except Exception:
                pass
            self.feed_worker = None
        if self.recipe_worker is not None:
            try:
                self.recipe_worker.join(timeout=2.0)
            except Exception:
                pass
            self.recipe_worker = None
        if self.catch_worker is not None:
            try:
                self.catch_worker.join(timeout=1.5)
            except Exception:
                pass
            self.catch_worker = None
        self._refresh_catch_ui()
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        self.status_var.set("已停止")
        if self._panel_minimized:
            self._panel_minimized = False
            self.root.deiconify()

    def _stop(self) -> None:
        self.stop_event.set()
        self.controller.stop_all()
        self.recipe_overlay.hide()

    # ------------------------------------------------------------------
    # FPS settings
    # ------------------------------------------------------------------
    def _fps_toggle_enabled(self) -> None:
        enabled = (
            bool(self.fps_enabled_var.get())
            if hasattr(self, "fps_enabled_var") else False
        )
        self.fps_engine.set_enabled(enabled)
        self._fps_update_controls_state()
        if enabled:
            self._log("帧率解锁：已开启帧率设置。")
        else:
            self._log("帧率解锁：已关闭帧率设置，已停止写入并恢复游戏默认值。")

    def _fps_update_controls_state(self) -> None:
        enabled = bool(self.fps_config.get("enabled", False))
        state = tk.NORMAL if enabled else tk.DISABLED
        for attr in (
            "_fps_launch_btn", "_fps_attach_btn", "_fps_pause_btn", "_fps_stop_btn",
        ):
            btn = getattr(self, attr, None)
            if btn is not None:
                try:
                    btn.configure(state=state)
                except Exception:
                    pass

    def _flush_fps_events(self) -> None:
        while True:
            try:
                event = self.fps_events.get_nowait()
            except queue.Empty:
                break
            kind = event.get("type")
            if kind == "state":
                self._fps_snapshot = {
                    "state": str(event.get("state", "stopped")),
                    "detail": str(event.get("detail", "")),
                    "pid": event.get("pid", ""),
                    "effective": event.get("effective", ""),
                    "rva": event.get("rva", ""),
                }
                self._apply_fps_snapshot()
            elif kind == "notice":
                text = str(event.get("message", ""))
                if text:
                    self._log("帧率解锁：" + text)
                    messagebox.showinfo("帧率解锁", text, parent=self.root)

    def _apply_fps_snapshot(self) -> None:
        snap = self._fps_snapshot
        labels = {
            "disabled": "未开启",
            "stopped": "未启动",
            "waiting": "等待游戏",
            "attached": "已接管 · 正在写入",
            "paused": "已暂停",
            "error": "需要处理",
        }
        if hasattr(self, "fps_state_var"):
            self.fps_state_var.set(labels.get(snap.get("state", ""), "未开启"))
        if hasattr(self, "fps_detail_var"):
            self.fps_detail_var.set(str(snap.get("detail", "")))
        if hasattr(self, "fps_pid_var"):
            pid = snap.get("pid", "")
            self.fps_pid_var.set(str(pid) if pid else "—")
        if hasattr(self, "fps_rva_var"):
            rva = snap.get("rva", "")
            self.fps_rva_var.set(hex(rva) if isinstance(rva, int) and rva else "—")
        if hasattr(self, "fps_effective_var"):
            effective = snap.get("effective", "")
            self.fps_effective_var.set(f"{effective} FPS" if effective != "" else "—")

    def _fps_apply_target(self, value=None, silent: bool = False) -> None:
        if value is None:
            raw = self.fps_target_var.get() if hasattr(self, "fps_target_var") else ""
        else:
            raw = value
        fps = clamp_fps(raw)
        if fps is None:
            if not silent:
                messagebox.showwarning(
                    "帧率无效", "请输入 1–1000 之间的整数帧率。", parent=self.root
                )
            if hasattr(self, "fps_target_var"):
                self.fps_target_var.set(str(self.fps_config.get("target_fps", DEFAULT_FPS)))
            return
        if hasattr(self, "fps_target_var"):
            self.fps_target_var.set(str(fps))
        old = int(self.fps_config.get("target_fps", DEFAULT_FPS))
        self.fps_engine.set_target_fps(fps)
        if not silent:
            self._log(f"帧率解锁：目标上限已设为 {fps} FPS（原 {old} FPS）")

    def _fps_select_preset(self, fps: int) -> None:
        if hasattr(self, "fps_target_var"):
            self.fps_target_var.set(str(fps))
        self._fps_apply_target(fps)

    def _fps_choose_game(self) -> None:
        path = filedialog.askopenfilename(
            title="选择游戏主程序 PetitPlanet.exe",
            filetypes=[("PetitPlanet.exe", "PetitPlanet.exe"), ("可执行文件", "*.exe"), ("所有文件", "*.*")],
            parent=self.root,
        )
        if not path:
            return
        path = str(Path(path))
        if Path(path).name.lower() != "petitplanet.exe":
            if not messagebox.askyesno(
                "确认路径",
                "所选文件不是 PetitPlanet.exe，仍要使用这个路径吗？",
                parent=self.root,
            ):
                return
        self.fps_config.set("game_path", path)
        if hasattr(self, "fps_game_path_var"):
            self.fps_game_path_var.set(path)
        self._log(f"帧率解锁：游戏路径已设为 {path}")

    def _fps_detect_game(self) -> None:
        path = auto_detect_game_path()
        if not path:
            messagebox.showinfo(
                "未找到游戏",
                "没有自动找到 PetitPlanet.exe，请手动选择游戏主程序路径。",
                parent=self.root,
            )
            return
        self.fps_config.set("game_path", path)
        if hasattr(self, "fps_game_path_var"):
            self.fps_game_path_var.set(path)
        self._log(f"帧率解锁：已自动识别游戏路径 {path}")

    def _fps_resolve_path(self) -> str:
        path = ""
        if hasattr(self, "fps_game_path_var"):
            path = str(self.fps_game_path_var.get() or "").strip().strip('"')
        if path and Path(path).is_file():
            return path
        path = self.fps_config.resolve_game_path()
        if path and hasattr(self, "fps_game_path_var"):
            self.fps_game_path_var.set(path)
        return path

    def _fps_launch(self) -> None:
        path = self._fps_resolve_path()
        if not path:
            messagebox.showwarning(
                "找不到游戏",
                "请先点「选择游戏」指定 PetitPlanet.exe 的路径。",
                parent=self.root,
            )
            return
        self.fps_config.set("game_path", path)
        if self.fps_engine.request_launch(path):
            self._log("帧率解锁：正在启动游戏并准备接管…")

    def _fps_attach(self) -> None:
        self.fps_engine.request_attach()

    def _fps_stop(self) -> None:
        if not self.fps_config.get("enabled", False):
            return
        self.fps_engine.stop_session()
        self._log("帧率解锁：已停止写入，并恢复游戏默认帧率变量。")

    def _fps_toggle_pause(self) -> None:
        if not self.fps_config.get("enabled", False):
            return
        self.fps_engine.toggle_pause()
        state = "暂停" if self.fps_engine.paused else "恢复"
        self._log(f"帧率解锁：已{state}。")

    def _fps_toggle_auto_attach(self) -> None:
        enabled = bool(self.fps_auto_attach_var.get()) if hasattr(self, "fps_auto_attach_var") else True
        self.fps_engine.set_auto_attach(enabled)
        self._log("帧率解锁：自动接管" + ("已开启" if enabled else "已关闭"))

    def _fps_toggle_background(self) -> None:
        enabled = (
            bool(self.fps_bg_enabled_var.get())
            if hasattr(self, "fps_bg_enabled_var") else False
        )
        self.fps_config.set("background_enabled", enabled)
        self.fps_engine.notify_config_changed()
        self._log("帧率解锁：后台降帧" + ("已开启" if enabled else "已关闭"))

    def _fps_apply_bg_fps(self) -> None:
        raw = self.fps_bg_fps_var.get() if hasattr(self, "fps_bg_fps_var") else ""
        fps = clamp_fps(raw)
        if fps is None:
            messagebox.showwarning("帧率无效", "后台帧率请输入 1–1000 之间的整数。", parent=self.root)
            if hasattr(self, "fps_bg_fps_var"):
                self.fps_bg_fps_var.set(str(self.fps_config.get("background_fps", 30)))
            return
        self.fps_config.set("background_fps", fps)
        if hasattr(self, "fps_bg_fps_var"):
            self.fps_bg_fps_var.set(str(fps))
        self.fps_engine.notify_config_changed()
        self._log(f"帧率解锁：后台帧率上限已设为 {fps} FPS")

    def _tick(self) -> None:
        self._flush()
        self._flush_recipe()
        self._flush_catch()
        self._flush_fps_events()
        if self._pending_minimize:
            self._pending_minimize = False
            if self.running and self._panel_minimized:
                try:
                    self.root.iconify()
                except Exception:
                    pass
        self.root.after(100, self._tick)

    def _hotkey_stop(self) -> None:
        if self.running:
            self._stop()

    def _hotkey_start(self) -> None:
        if not self.running:
            self._start()

    def _start_hotkey(self) -> None:
        def on_press(key):
            try:
                stop_key = HOTKEY_KEYS.get(str(self._settings.get("stop_hotkey", "F12")))
                start_key = HOTKEY_KEYS.get(str(self._settings.get("start_hotkey", "无")))
                if stop_key is not None and key == stop_key:
                    self.root.after(0, self._hotkey_stop)
                elif start_key is not None and key == start_key:
                    self.root.after(0, self._hotkey_start)
            except Exception:
                pass

        self.listener = keyboard.Listener(on_press=on_press)
        self.listener.daemon = True
        self.listener.start()

    def _on_close(self, force_exit: bool = False) -> None:
        if self.running and self._settings.get("confirm_exit_running", True):
            if not messagebox.askyesno(
                "任务正在运行",
                "当前仍有任务在运行，确定要退出 BetterPP 吗？",
            ):
                return
        self._fps_apply_target(silent=True)
        self._save_task_states()
        self._stop()
        self.controller.stop_all()
        if self.feed_worker is not None:
            try:
                self.feed_worker.join(timeout=1.5)
            except Exception:
                pass
            self.feed_worker = None
        if self.recipe_worker is not None:
            try:
                self.recipe_worker.join(timeout=2.0)
            except Exception:
                pass
            self.recipe_worker = None
        if self.catch_worker is not None:
            try:
                self.catch_worker.join(timeout=1.5)
            except Exception:
                pass
            self.catch_worker = None
        try:
            self.fps_engine.shutdown()
        except Exception:
            pass
        try:
            self.capture.close()
        except Exception:
            pass
        if self.feed_sampler is not None:
            try:
                self.feed_sampler.close()
            except Exception:
                pass
        try:
            self.recipe_overlay.close()
        except Exception:
            pass
        try:
            self.listener.stop()
        except Exception:
            pass
        self.root.destroy()
