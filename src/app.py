"""Better Petit Planet (BetterPP) assistant UI and workers."""
from __future__ import annotations

import json
import math
import os
import queue
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox
from pathlib import Path

from PIL import Image, ImageTk
from pynput import keyboard

from .bite import BiteDetector
from .capture import CaptureError, GameCapture
from .config import ROOT, Config
from .controller import GameController
from .feed import AutoFeedTask, FeedDetector
from .pickup import PickupDetector, PickupHit
from .pins import IconHit, IconRecognizer
from .widgets import ToggleSwitch
from . import runtime_manager


class BiteApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("BetterPP · Better Petit Planet")
        self.root.geometry("1320x860")
        self.root.minsize(1220, 800)
        self.root.configure(bg="#0b0e13")
        self.cfg = Config.load()
        self._feed_scan_interval = self._load_feed_scan_interval()
        self.cfg.set("feed.scan_interval", self._feed_scan_interval)
        self.capture = GameCapture(self.cfg)
        self.controller = GameController(self.cfg, self.capture)
        self.bite_detector = BiteDetector(self.cfg)
        self.recognizer = IconRecognizer(self.cfg)
        self.pickup_detector = PickupDetector(self.cfg)
        self.feed_detector: FeedDetector | None = None
        self._feed_error = ""
        try:
            self.feed_detector = FeedDetector(self.cfg)
        except Exception as exc:
            self._feed_error = f"{type(exc).__name__}: {exc}"
        self.confirm_frames = max(1, int(self.cfg.get("glyph.confirm_frames", 2)))
        self._pending: tuple[str, int, int, int] | None = None
        self._last_pickup: tuple[float, int, int] | None = None
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.feed_worker: threading.Thread | None = None
        self._feed_run_id = 0
        self._feed_op_lock = threading.Lock()
        self.running = False
        self._panel_minimized = False
        self.log_queue: queue.Queue = queue.Queue()
        self.status_queue: queue.Queue = queue.Queue()
        self._last_icon: tuple[float, int, int] | None = None
        self._bite_enabled = True
        self._point_enabled = False
        self._gather_enabled = False
        self._bug_enabled = False
        self._pickup_enabled = False
        self._feed_enabled = False
        self._running_point = False
        self._point_proc: subprocess.Popen | None = None
        self._point_stop_file: Path | None = None
        self._pending_minimize = False
        self._pickup_mode = self._load_pickup_mode()
        self._docs_win: tk.Toplevel | None = None
        self._build_ui()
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
        self._start_hotkey()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._tick)
        self._log("Better Petit Planet 已启动。任务可独立开关；自动投喂可与其他任务同时运行；定点钓鱼会关闭自动咬钩/赶海/捉虫/拾取。")
        if self._feed_error:
            self._log(f"自动投喂初始化失败：{self._feed_error}")
        if self.capture.window is not None:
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
        win.configure(bg="#0b0e13")
        win.geometry("820x650")
        win.minsize(680, 520)
        header = tk.Frame(win, bg="#0b0e13")
        header.pack(fill=tk.X, padx=22, pady=(16, 8))
        tk.Label(
            header, text="文档与教程", bg="#0b0e13", fg="#e8eef5",
            font=("Microsoft YaHei UI", 17, "bold"),
        ).pack(side=tk.LEFT)
        tk.Button(
            header, text="关闭", command=win.destroy, bg="#232b37", fg="#dbe5ef",
            relief=tk.FLAT, bd=0, padx=14, pady=4, cursor="hand2",
        ).pack(side=tk.RIGHT)
        body = tk.Frame(win, bg="#0d1219")
        body.pack(fill=tk.BOTH, expand=True, padx=22, pady=(0, 18))
        text = tk.Text(
            body, wrap=tk.WORD, bg="#0d1219", fg="#b9c6d6", insertbackground="#b9c6d6",
            relief=tk.FLAT, bd=0, font=("Microsoft YaHei UI", 11), padx=14, pady=12,
        )
        scroll = tk.Scrollbar(body, command=text.yview, bg="#151a22", troughcolor="#0d1219")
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

    @staticmethod
    def _clamp_feed_scan_interval(value) -> float:
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            seconds = 0.5
        if not math.isfinite(seconds):
            seconds = 0.5
        return max(0.05, min(10.0, round(seconds, 2)))

    def _load_feed_scan_interval(self) -> float:
        try:
            data = json.loads((ROOT / "config" / "ui.json").read_text(encoding="utf-8"))
            if "feed_scan_interval" in data:
                return self._clamp_feed_scan_interval(data["feed_scan_interval"])
        except Exception:
            pass
        return self._clamp_feed_scan_interval(self.cfg.get("feed.scan_interval", 0.5))

    def _save_feed_scan_interval(self) -> None:
        try:
            path = ROOT / "config" / "ui.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
            data["feed_scan_interval"] = self._feed_scan_interval
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _on_feed_scan_changed(self, *_args, silent: bool = False) -> None:
        raw = str(self.feed_scan_var.get()).strip()
        try:
            value = float(raw)
        except ValueError:
            value = self._feed_scan_interval
        value = self._clamp_feed_scan_interval(value)
        self.feed_scan_var.set(f"{value:.2f}")
        changed = abs(value - self._feed_scan_interval) > 1e-9
        self._feed_scan_interval = value
        self.cfg.set("feed.scan_interval", value)
        self._save_feed_scan_interval()
        if changed and not silent:
            self._log(f"自动投喂扫描间隔：{value:g} 秒")

    def _load_pickup_mode(self) -> str:
        try:
            data = json.loads((ROOT / "config" / "ui.json").read_text(encoding="utf-8"))
            mode = data.get("pickup_mode", "hold")
            return "tap" if mode == "tap" else "hold"
        except Exception:
            return "hold"

    def _save_pickup_mode(self) -> None:
        try:
            path = ROOT / "config" / "ui.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
            data["pickup_mode"] = self._pickup_mode
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _sync_toggles(self) -> None:
        self._bite_enabled = bool(self.bite_var.get())
        self._point_enabled = bool(self.point_var.get()) if hasattr(self, "point_var") else False
        self._gather_enabled = bool(self.gather_var.get())
        self._bug_enabled = bool(self.bug_var.get())
        self._pickup_enabled = bool(self.pickup_var.get())
        self._feed_enabled = bool(self.feed_var.get()) if hasattr(self, "feed_var") else False
        if hasattr(self, "pickup_mode_var"):
            self._pickup_mode = (
                "tap" if "点按" in str(self.pickup_mode_var.get()) else "hold"
            )

    def _on_task_toggle(self, key: str) -> None:
        """切换任务时执行互斥规则；自动投喂可与定点钓鱼同时运行。"""
        variables = {
            "bite": self.bite_var,
            "point": self.point_var,
            "gather": self.gather_var,
            "bug": self.bug_var,
            "pickup": self.pickup_var,
            "feed": self.feed_var,
        }
        var = variables.get(key)
        if var is None:
            self._sync_toggles()
            return
        enabled = bool(var.get())

        if self.running:
            if key == "point":
                if self._running_point:
                    if not enabled:
                        var.set(True)
                        messagebox.showinfo(
                            "定点钓鱼正在运行",
                            "定点钓鱼运行时不能切换任务，请先停止运行。",
                        )
                    return
                if enabled:
                    var.set(False)
                    messagebox.showinfo(
                        "请先停止",
                        "当前正在运行其他任务，请先停止，再启用定点钓鱼。",
                    )
                return
            if self._running_point:
                if key == "feed":
                    # 自动投喂独立于定点钓鱼，可在运行中随时开关；
                    # 监控线程会根据 _feed_enabled 自动启动/暂停。
                    self._sync_toggles()
                    return
                if enabled:
                    var.set(False)
                    messagebox.showinfo(
                        "定点钓鱼正在运行",
                        "定点钓鱼会独占鼠标和视角，请先停止运行，再启用其他任务。",
                    )
                return
            # 普通任务之间仍可在运行中随时切换。
            self._sync_toggles()
            if key == "feed" and enabled:
                self._start_feed_worker()
            return

        if key == "point":
            if enabled:
                for other in ("bite", "gather", "bug", "pickup"):
                    variables[other].set(False)
        elif key == "feed":
            # 自动投喂不关闭定点钓鱼；两者可以同时勾选。
            pass
        elif enabled:
            self.point_var.set(False)
        self._sync_toggles()

    def _on_pickup_mode_changed(self) -> None:
        self._sync_toggles()
        self._save_pickup_mode()
        self._log("拾取模式：" + ("点按 F 键" if self._pickup_mode == "tap" else "长按 F 键"))

    def _enabled_names(self) -> list[str]:
        if self._point_enabled:
            if self._feed_enabled:
                return ["定点钓鱼", "自动投喂"]
            return ["定点钓鱼"]
        names = []
        if self._bite_enabled:
            names.append("自动咬钩")
        if self._gather_enabled:
            names.append("赶海")
        if self._bug_enabled:
            names.append("捉虫")
        if self._pickup_enabled:
            names.append("拾取")
        if self._feed_enabled:
            names.append("自动投喂")
        return names

    def _start(self) -> None:
        if self.running:
            return
        if hasattr(self, "feed_scan_var"):
            self._on_feed_scan_changed(silent=True)
        self._sync_toggles()
        if not self._enabled_names():
            messagebox.showwarning("没有功能", "请至少勾选一个功能再开始。")
            return
        if self._feed_enabled and self.feed_task is None:
            messagebox.showerror(
                "自动投喂不可用",
                f"自动投喂模板加载失败：{self._feed_error}\n"
                "请确认 templates/feed 文件夹与程序在同一目录。",
            )
            return
        if self._point_enabled:
            script = ROOT / "point_fishing" / "auto_fish.py"
            if not script.exists():
                messagebox.showerror(
                    "缺少文件",
                    "找不到 point_fishing/auto_fish.py。\n请保持 point_fishing 文件夹与 BetterPP.exe 在同一目录。",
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
        self._running_point = self._point_enabled
        self.stop_event.clear()
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        self.status_var.set("准备定点钓鱼…" if self._running_point else "守候中…")
        self.window_label.configure(text=f"窗口：{self.capture.window.title}")
        self._panel_minimized = bool(self.minimize_var.get())
        if self._panel_minimized and not self._running_point:
            self.root.iconify()
        target = self._run_point if self._running_point else self._run
        self.worker = threading.Thread(target=target, daemon=True)
        self.worker.start()
        # 自动投喂在独立线程中抓帧/检测，避免全屏定位模板匹配阻塞自动咬钩。
        if not self._running_point and self._feed_enabled:
            self._start_feed_worker()
        self.root.after(200, self._poll_worker)

    def _run(self) -> None:
        self._log("开始运行：" + "、".join(self._enabled_names()))
        try:
            self.capture.focus()
        except CaptureError as exc:
            self._log(f"聚焦游戏失败：{exc}")
        next_icon_scan = 0.0
        next_pickup_scan = 0.0
        try:
            while not self.stop_event.is_set():
                if not (
                    self._bite_enabled
                    or self._pickup_enabled
                    or self._gather_enabled
                    or self._bug_enabled
                ):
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

                if (
                    now >= next_icon_scan
                    and (self._gather_enabled or self._bug_enabled)
                ):
                    next_icon_scan = now + 0.18
                    hits = self.recognizer.detect(frame)
                    chosen: IconHit | None = None
                    for hit in hits:
                        if hit.name == "gather" and self._gather_enabled:
                            chosen = hit
                            break
                        if hit.name == "bug" and self._bug_enabled:
                            chosen = hit
                            break
                    if chosen is not None and self._confirm(chosen):
                        self._pending = None
                        label = "赶海" if chosen.name == "gather" else "捉虫"
                        self._handle_click(
                            chosen.score,
                            chosen.x + chosen.w // 2,
                            chosen.y + chosen.h // 2,
                            label,
                        )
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
        """Feed monitor running in its own thread (beside bite tasks or point fishing)."""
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
                    suffix = "（与定点钓鱼同时运行）。" if self._running_point else "。"
                    self._log("自动投喂：已开启" + suffix)
                    active = True
                    last_grab = 0.0

                interval = self._clamp_feed_scan_interval(
                    self.cfg.get("feed.scan_interval", 0.5)
                )
                now = time.monotonic()
                if last_grab > 0.0 and now - last_grab < interval:
                    self.stop_event.wait(min(0.05, interval - (now - last_grab)))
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
        except Exception as exc:
            self._log(f"自动投喂运行异常：{exc}")
        finally:
            if run_id == self._feed_run_id:
                with self._feed_op_lock:
                    if run_id == self._feed_run_id:
                        self.feed_task.reset()

    def _write_point_stop(self) -> None:
        if self._point_stop_file is None:
            return
        try:
            self._point_stop_file.write_text("stop", encoding="utf-8")
        except OSError:
            pass

    def _force_stop_point(self) -> None:
        proc = self._point_proc
        if proc is not None and proc.poll() is None:
            self._log("定点钓鱼未在 6 秒内退出，终止进程。")
            try:
                proc.terminate()
            except Exception:
                pass

    def _run_point(self) -> None:
        self._log("开始运行：" + "、".join(self._enabled_names()))

        def env_log(message: str) -> None:
            self._log("运行环境：" + message)

        def env_progress(stage: str, detail: str) -> None:
            self._log(f"运行环境：{stage} / {detail}")
            self.status_queue.put(f"{stage}…")

        try:
            self._log("正在检查定点钓鱼运行环境（首次使用可能需要自动安装）……")
            info = runtime_manager.ensure_runtime(ROOT, log=env_log, progress=env_progress)
            self._log(f"运行环境检查完成：{info.display}")
            if self.stop_event.is_set():
                self._log("收到停止信号，取消启动定点钓鱼。")
                return
            script = ROOT / "point_fishing" / "auto_fish.py"
            if not script.exists():
                self._log(f"找不到定点钓鱼脚本：{script}")
                return
            fd, name = tempfile.mkstemp(prefix="betterpp_point_", suffix=".flag")
            os.close(fd)
            os.unlink(name)
            self._point_stop_file = Path(name)
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            cmd = [
                str(info.python),
                "-u",
                str(script),
                "--no-minimize",
                "--stop-file",
                str(self._point_stop_file),
            ]
            self._log("定点钓鱼 Python：" + str(info.python))
            self._log("定点钓鱼脚本：" + str(script))
            self._log("正在启动定点钓鱼进程……")
            self._point_proc = subprocess.Popen(
                cmd,
                cwd=str(script.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=env,
                creationflags=flags,
            )
            self._pending_minimize = self._panel_minimized
            self.status_queue.put("定点钓鱼运行中…")
            # 自动投喂监控线程与定点钓鱼并行；未勾选自动投喂时它只空转等待。
            self._start_feed_worker()
            assert self._point_proc.stdout is not None
            for line in self._point_proc.stdout:
                text = line.rstrip()
                if text:
                    self._log("定点钓鱼：" + text)
                if self.stop_event.is_set():
                    self._write_point_stop()
            rc = self._point_proc.wait()
            self._log(f"定点钓鱼进程结束（返回码 {rc}）")
        except Exception as exc:
            self._log(f"定点钓鱼异常：{exc}")
        finally:
            self._write_point_stop()
            proc = self._point_proc
            if proc is not None and proc.poll() is None:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
            if self._point_stop_file is not None:
                try:
                    self._point_stop_file.unlink(missing_ok=True)
                except OSError:
                    pass
            self._point_stop_file = None
            self._point_proc = None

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

    def _confirm(self, hit: IconHit) -> bool:
        cx = hit.x + hit.w // 2
        cy = hit.y + hit.h // 2
        if self._pending is not None:
            name, px, py, count = self._pending
            if name == hit.name and math.hypot(cx - px, cy - py) < 70:
                count += 1
            else:
                count = 1
        else:
            count = 1
        self._pending = (hit.name, cx, cy, count)
        return count >= self.confirm_frames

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
        if not self.running:
            return
        self.stop_event.set()
        if self.feed_worker is not None:
            try:
                self.feed_worker.join(timeout=1.5)
            except Exception:
                pass
            self.feed_worker = None
        self.running = False
        self._running_point = False
        self._pending_minimize = False
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        self.status_var.set("已停止")
        if self._panel_minimized:
            self._panel_minimized = False
            self.root.deiconify()

    def _stop(self) -> None:
        self.stop_event.set()
        self.controller.stop_all()
        if self._running_point:
            self._write_point_stop()
            self.root.after(6000, self._force_stop_point)

    def _tick(self) -> None:
        self._flush()
        if self._pending_minimize:
            self._pending_minimize = False
            if self.running and self._panel_minimized:
                try:
                    self.root.iconify()
                except Exception:
                    pass
        self.root.after(100, self._tick)

    def _start_hotkey(self) -> None:
        def on_press(key):
            if key == keyboard.Key.f12:
                self.root.after(0, self._stop)

        self.listener = keyboard.Listener(on_press=on_press)
        self.listener.daemon = True
        self.listener.start()

    def _on_close(self) -> None:
        self._stop()
        self.controller.stop_all()
        if self.feed_worker is not None:
            try:
                self.feed_worker.join(timeout=1.5)
            except Exception:
                pass
            self.feed_worker = None
        if self._point_proc is not None and self._point_proc.poll() is None:
            self._write_point_stop()
            try:
                self._point_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    self._point_proc.terminate()
                except Exception:
                    pass
        try:
            self.capture.close()
        except Exception:
            pass
        try:
            self.listener.stop()
        except Exception:
            pass
        self.root.destroy()
