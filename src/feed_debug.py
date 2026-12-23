"""Debug-only HUD crop collector for the auto-feed redesign.

This module is completely passive: when ``feed.debug_sampling`` is false (the
default) nothing is constructed or imported by the production path.  When it
is enabled, the auto-feed worker hands us frames at its normal scan cadence and
we save HUD-region crops (plus occasional full frames) for offline replay and
detector tuning.  No detection, timing or key-press behaviour is changed.
"""
from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

import cv2
import numpy as np


# Bottom-right HUD area in the 1920x1200 reference frame.  Coordinates are
# scaled if the incoming frame has a different size (should not happen in
# normal BetterPP operation, but keeps the collector safe for offline tests).
CROP_BOX_REF = (1280, 760, 1920, 1200)


class FeedSampler:
    def __init__(self, cfg, root: Path, log):
        self.enabled = bool(cfg.get("feed.debug_sampling", False))
        self.duration = max(30.0, float(cfg.get("feed.debug_sampling_seconds", 600.0)))
        self.max_bytes = int(float(cfg.get("feed.debug_sampling_max_mb", 120.0)) * 1024 * 1024)
        self.crop_interval = max(0.2, float(cfg.get("feed.debug_crop_interval", 0.5)))
        self.full_interval = max(1.0, float(cfg.get("feed.debug_full_interval", 5.0)))
        self.root = Path(root)
        self._log = log
        self._queue: queue.Queue = queue.Queue(maxsize=24)
        self._thread: threading.Thread | None = None
        self._session_dir: Path | None = None
        self._index_fh = None
        self._t0: float | None = None
        self._last_crop = 0.0
        self._last_full = 0.0
        self._bytes = 0
        self._written = 0
        self._dropped = 0
        self._finished = False
        self._writer_error = ""

    def capture(self, frame: np.ndarray, task) -> None:
        if not self.enabled or self._finished or frame is None:
            return
        now = time.monotonic()
        if self._t0 is None:
            self._start_session(now)
        if now - self._t0 >= self.duration or self._bytes >= self.max_bytes:
            self._finish("达到采样上限")
            return
        do_crop = now - self._last_crop >= self.crop_interval
        do_full = now - self._last_full >= self.full_interval
        if not (do_crop or do_full):
            return
        meta = self._snapshot_meta(frame, task)
        if do_crop:
            self._last_crop = now
            self._enqueue("crop", self._crop_hud(frame), meta)
        if do_full:
            self._last_full = now
            self._enqueue("full", frame.copy(), meta)

    def close(self) -> None:
        """Flush pending JPEG writes when the app is closing."""
        if not self.enabled or self._t0 is None:
            return
        self._finished = True
        try:
            self._queue.put(None, timeout=2.0)
        except queue.Full:
            pass
        if self._thread is not None:
            self._thread.join(timeout=5.0)

    def _start_session(self, now: float) -> None:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self._session_dir = self.root / "debug" / "feed_samples" / stamp
        (self._session_dir / "crops").mkdir(parents=True, exist_ok=True)
        (self._session_dir / "full").mkdir(parents=True, exist_ok=True)
        try:
            self._index_fh = (self._session_dir / "index.jsonl").open("a", encoding="utf-8")
        except OSError:
            self._index_fh = None
        self._t0 = now
        self._last_crop = 0.0
        self._last_full = 0.0
        self._thread = threading.Thread(target=self._writer_loop, daemon=True)
        self._thread.start()
        self._log(
            f"自动投喂调试采样：已启动（最多 {self.duration:g} 秒 / {self.max_bytes // (1024 * 1024)} MB），"
            f"保存目录 {self._session_dir}"
        )

    def _finish(self, reason: str) -> None:
        if self._finished:
            return
        self._finished = True
        try:
            self._queue.put(None, timeout=2.0)
        except queue.Full:
            pass
        elapsed = (time.monotonic() - self._t0) if self._t0 else 0.0
        self._log(
            f"自动投喂调试采样：结束（{reason}），时长 {elapsed:.0f} 秒，"
            f"已写入 {self._written} 张，约 {self._bytes / (1024 * 1024):.1f} MB，"
            f"目录 {self._session_dir}"
        )

    @staticmethod
    def _crop_hud(frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = CROP_BOX_REF
        if (w, h) != (1920, 1200):
            sx, sy = w / 1920.0, h / 1200.0
            x0, x1 = int(round(x0 * sx)), int(round(x1 * sx))
            y0, y1 = int(round(y0 * sy)), int(round(y1 * sy))
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(w, x1), min(h, y1)
        return frame[y0:y1, x0:x1].copy()

    def _enqueue(self, kind: str, image: np.ndarray, meta: dict) -> None:
        try:
            self._queue.put_nowait((kind, image, meta))
        except queue.Full:
            self._dropped += 1

    def _snapshot_meta(self, frame: np.ndarray, task) -> dict:
        now = time.monotonic()
        meta: dict = {
            "t": round(now - (self._t0 or now), 3),
            "wall": time.strftime("%Y-%m-%d %H:%M:%S"),
            "shape": list(frame.shape[:2]),
        }
        try:
            detector = getattr(task, "detector", None)
            if detector is not None:
                anchor = getattr(detector, "anchor", None)
                if anchor is not None:
                    meta["anchor"] = {
                        "x": anchor.x,
                        "y": anchor.y,
                        "w": anchor.w,
                        "h": anchor.h,
                        "score": round(float(anchor.score), 4),
                        "scale": round(float(anchor.scale), 3),
                    }
                    try:
                        meta["verify"] = round(float(detector.verify(frame)), 4)
                    except Exception:
                        pass
                    try:
                        obs = detector.evaluate(frame)
                        meta["obs"] = {
                            "zero": bool(obs.zero),
                            "arc_empty": bool(obs.arc_empty),
                            "ratio": round(float(obs.ratio), 5),
                            "bright": int(obs.bright_pixels),
                            "number_zero": bool(obs.number_zero),
                            "number_score": (
                                round(float(obs.number_score), 4)
                                if obs.number_score is not None
                                else None
                            ),
                        }
                    except Exception:
                        pass
                else:
                    meta["anchor"] = None
            meta["task"] = {
                "zero_streak": int(getattr(task, "_zero_streak", 0)),
                "press_count": int(getattr(task, "_press_count", 0)),
                "next_press": (
                    round(float(task._next_press - now), 2)
                    if getattr(task, "_next_press", None) is not None
                    else None
                ),
            }
        except Exception as exc:
            meta["meta_error"] = f"{type(exc).__name__}: {exc}"
        return meta

    def _writer_loop(self) -> None:
        seq_crop = 0
        seq_full = 0
        while True:
            item = self._queue.get()
            if item is None:
                break
            try:
                kind, image, meta = item
                if kind == "crop":
                    seq_crop += 1
                    rel = f"crops/c_{seq_crop:05d}.jpg"
                    quality = 92
                else:
                    seq_full += 1
                    rel = f"full/f_{seq_full:04d}.jpg"
                    quality = 85
                ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
                if not ok:
                    continue
                path = self._session_dir / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                data = buf.tobytes()
                path.write_bytes(data)
                self._bytes += len(data)
                self._written += 1
                if self._index_fh is not None:
                    row = dict(meta)
                    row["kind"] = kind
                    row["file"] = rel
                    try:
                        self._index_fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                        self._index_fh.flush()
                    except OSError:
                        pass
            except Exception as exc:
                self._writer_error = f"{type(exc).__name__}: {exc}"
            finally:
                self._queue.task_done()
        if self._index_fh is not None:
            try:
                self._index_fh.close()
            except OSError:
                pass
            self._index_fh = None