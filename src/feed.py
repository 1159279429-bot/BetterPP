"""Auto-feed (自动投喂): eat only when stamina is completely empty.

The stamina bar is located by matching the Z key badge under the food icon,
so no fixed screen coordinates are used.  Two independent checks must both
pass before Z is pressed:

1. the stamina arc to the upper-left of the badge has no bright fill;
2. the number left of the arc matches the "0" glyph template.

After zero is confirmed, wait ``first_delay`` seconds before the first Z tap,
then keep tapping every ``interval`` seconds while both checks still pass.
A fresh frame is grabbed and re-checked immediately before every key press.
"""
from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from .config import Config

# Fallbacks keep older config files (without a ``feed`` section) usable.
_DEFAULTS: dict[str, object] = {
    "badge_template": "templates/feed/z_badge.png",
    "zero_template": "templates/feed/zero_glyph.png",
    "min_score": 0.85,
    "scale_min": 0.60,
    "scale_max": 2.00,
    "scale_step": 0.05,
    "refine_step": 0.01,
    "verify_score": 0.75,
    "bright_v": 120.0,
    "empty_ratio": 0.006,
    "arc_center_dx": -0.82,
    "arc_center_dy": -1.46,
    "arc_r_min": 1.02,
    "arc_r_max": 1.62,
    "arc_min_abs_angle": 112.0,
    "number_enabled": True,
    "number_min_score": 0.76,
    "digit_scale_factor_min": 0.85,
    "digit_scale_factor_max": 1.15,
    "digit_scale_factor_step": 0.03,
    "digit_roi_dx_min": -4.2,
    "digit_roi_dx_max": -1.9,
    "digit_roi_dy_min": -1.9,
    "digit_roi_dy_max": 0.2,
    "key": "z",
    "key_hold": 0.06,
    "first_delay": 1.5,
    "interval": 5.0,
    "scan_interval": 0.5,
    "confirm_frames": 2,
    "relocate_seconds": 2.0,
    "require_foreground": True,
}

# 任意两次实际点按 Z 的最短间隔（秒）；配置写得再小也按这个下限执行。
MIN_PRESS_INTERVAL = 5.0


def imread_unicode(path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"读不到图片：{path}")
    return img


@dataclass
class FeedAnchor:
    x: int
    y: int
    w: int
    h: int
    score: float
    scale: float


@dataclass
class FeedObservation:
    zero: bool
    arc_empty: bool
    ratio: float
    bright_pixels: int
    number_zero: bool
    number_score: float | None
    number_box: tuple[int, int, int, int] | None


def find_anchor(
    frame: np.ndarray,
    template_gray: np.ndarray,
    *,
    min_score: float,
    scale_min: float,
    scale_max: float,
    scale_step: float,
    refine_step: float,
) -> tuple[FeedAnchor | None, float]:
    """Multi-scale template match for the Z badge. Returns (anchor, best_score).

    On a full 1920x1200 reference frame a half-resolution coarse scan finds a
    few candidate areas cheaply, then each candidate is refined at full
    resolution around its position and scale.  Small frames (e.g. offline
    screenshot checks) use the direct full-resolution scan.
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    fh, fw = gray.shape[:2]
    th0, tw0 = template_gray.shape[:2]

    def scan(source: np.ndarray, s: float, factor: float = 1.0):
        tw = max(8, int(round(tw0 * s * factor)))
        th = max(6, int(round(th0 * s * factor)))
        if tw >= source.shape[1] or th >= source.shape[0]:
            return -1.0, (0, 0), (tw, th)
        interp = cv2.INTER_AREA if s * factor < 1.0 else cv2.INTER_CUBIC
        t = cv2.resize(template_gray, (tw, th), interpolation=interp)
        res = cv2.matchTemplate(source, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        return float(mx), loc, (tw, th)

    rs = max(0.001, refine_step)

    def full_scan():
        best_score, best_loc, best_size, best_scale = -1.0, (0, 0), (tw0, th0), 1.0
        s = scale_min
        while s <= scale_max + 1e-9:
            sc, loc, size = scan(gray, s)
            if sc > best_score:
                best_score, best_loc, best_size, best_scale = sc, loc, size, s
            s += scale_step
        if best_score > 0:
            fine_from = max(scale_min, best_scale - scale_step)
            fine_to = min(scale_max, best_scale + scale_step)
            s = fine_from
            while s <= fine_to + 1e-9:
                sc, loc, size = scan(gray, s)
                if sc > best_score:
                    best_score, best_loc, best_size, best_scale = sc, loc, size, s
                s += rs
        return best_score, best_loc, best_size, best_scale

    if fw < 640 or fh < 480:
        best_score, best_loc, best_size, best_scale = full_scan()
        if best_score < min_score:
            return None, best_score
        x, y = best_loc
        w, h = best_size
        return FeedAnchor(x, y, w, h, best_score, best_scale), best_score

    # Coarse pass at half resolution: ~16x faster than full-resolution scans.
    c = 0.5
    sw = max(1, int(round(fw * c)))
    sh = max(1, int(round(fh * c)))
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA)
    candidates: list[tuple[float, int, int, float]] = []
    s = scale_min
    while s <= scale_max + 1e-9:
        sc, loc, _size = scan(small, s, c)
        if sc >= 0:
            candidates.append((sc, int(loc[0]), int(loc[1]), s))
        s += scale_step
    if not candidates:
        return None, -1.0
    candidates.sort(key=lambda item: item[0], reverse=True)

    picked: list[tuple[float, int, int, float]] = []
    for item in candidates:
        _, cx, cy, cs = item
        dup = False
        for _, px, py, ps in picked:
            near_x = max(6, int(round(tw0 * ps * c * 0.5)))
            near_y = max(6, int(round(th0 * ps * c * 0.5)))
            if abs(cx - px) <= near_x and abs(cy - py) <= near_y:
                dup = True
                break
        if not dup:
            picked.append(item)
            if len(picked) >= 4:
                break

    best_score, best_loc, best_size, best_scale = -1.0, (0, 0), (tw0, th0), 1.0
    margin = 16
    for _cscore, cx, cy, cs in picked:
        est_x = cx / c
        est_y = cy / c
        est_w = tw0 * cs
        est_h = th0 * cs
        x0 = max(0, int(math.floor(est_x)) - margin)
        y0 = max(0, int(math.floor(est_y)) - margin)
        x1 = min(fw, int(math.ceil(est_x + est_w)) + margin)
        y1 = min(fh, int(math.ceil(est_y + est_h)) + margin)
        patch = gray[y0:y1, x0:x1]
        if patch.size == 0:
            continue
        fine_from = max(scale_min, cs - scale_step)
        fine_to = min(scale_max, cs + scale_step)
        s = fine_from
        while s <= fine_to + 1e-9:
            tw = max(8, int(round(tw0 * s)))
            th = max(6, int(round(th0 * s)))
            if tw <= patch.shape[1] and th <= patch.shape[0]:
                interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_CUBIC
                t = cv2.resize(template_gray, (tw, th), interpolation=interp)
                res = cv2.matchTemplate(patch, t, cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(res)
                if float(mx) > best_score:
                    best_score = float(mx)
                    best_loc = (x0 + int(loc[0]), y0 + int(loc[1]))
                    best_size = (tw, th)
                    best_scale = s
            s += rs

    if best_score < max(min_score, 0.92):
        # 半分辨率粗匹配在复杂游戏场景里可能被其他纹理抢占候选位置，
        # 或找到分数不够高的相似图标；此时退回全分辨率完整搜索，
        # 确认全画面真正的最高分，避免锁定错误锚点。
        best_score, best_loc, best_size, best_scale = full_scan()

    if best_score < min_score:
        return None, best_score
    x, y = best_loc
    w, h = best_size
    return FeedAnchor(x, y, w, h, best_score, best_scale), best_score


def verify_anchor(
    frame: np.ndarray, anchor: FeedAnchor, template_gray: np.ndarray, search: int = 6
) -> float:
    """Small local match around the known badge to tell if the HUD is still visible."""
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    fh, fw = gray.shape[:2]
    x0 = max(0, anchor.x - search)
    y0 = max(0, anchor.y - search)
    x1 = min(fw, anchor.x + anchor.w + search)
    y1 = min(fh, anchor.y + anchor.h + search)
    patch = gray[y0:y1, x0:x1]
    if patch.shape[0] < anchor.h or patch.shape[1] < anchor.w:
        return 0.0
    t = cv2.resize(template_gray, (anchor.w, anchor.h), interpolation=cv2.INTER_AREA)
    res = cv2.matchTemplate(patch, t, cv2.TM_CCOEFF_NORMED)
    return float(res.max())


class _StaminaMeter:
    """Bright-pixel ratio inside the arc to the left of the Z badge."""

    def __init__(self, p: dict, anchor: FeedAnchor):
        self.p = p
        self.anchor = anchor
        self.roi = (0, 0, 0, 0)
        self.mask = np.zeros((0, 0), dtype=bool)
        self.mask_area = 1
        self._build(anchor)

    def _build(self, anchor: FeedAnchor) -> None:
        p = self.p
        bw, bh = float(anchor.w), float(anchor.h)
        bcx = anchor.x + bw / 2.0
        bcy = anchor.y + bh / 2.0
        cx = bcx + float(p["arc_center_dx"]) * bw
        cy = bcy + float(p["arc_center_dy"]) * bh
        r_in = float(p["arc_r_min"]) * bw
        r_out = float(p["arc_r_max"]) * bw
        x0 = int(np.floor(cx - r_out))
        x1 = int(np.ceil(cx + r_out)) + 1
        y0 = int(np.floor(cy - r_out))
        y1 = int(np.ceil(cy + r_out)) + 1
        yy, xx = np.mgrid[y0:y1, x0:x1]
        dx = xx - cx
        dy = yy - cy
        r = np.sqrt(dx * dx + dy * dy)
        ang = np.degrees(np.arctan2(dy, dx))
        mask = (r >= r_in) & (r <= r_out) & (np.abs(ang) >= float(p["arc_min_abs_angle"]))
        self.roi = (x0, y0, x1, y1)
        self.mask = mask
        self.mask_area = max(1, int(mask.sum()))

    def measure(self, frame: np.ndarray) -> tuple[bool, float, int]:
        x0, y0, x1, y1 = self.roi
        fh, fw = frame.shape[:2]
        fx0, fy0 = max(0, x0), max(0, y0)
        fx1, fy1 = min(fw, x1), min(fh, y1)
        if fx1 <= fx0 or fy1 <= fy0:
            return False, 0.0, 0
        crop = frame[fy0:fy1, fx0:fx1]
        mask = self.mask[fy0 - y0 : fy1 - y0, fx0 - x0 : fx1 - x0]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        v = hsv[:, :, 2]
        cnt = int(((v >= float(self.p["bright_v"])) & mask).sum())
        ratio = cnt / float(self.mask_area)
        return ratio < float(self.p["empty_ratio"]), ratio, cnt


class _ZeroNumberMatcher:
    """Match the "0" glyph template in the number area left of the arc."""

    def __init__(self, p: dict, anchor: FeedAnchor, template_color: np.ndarray):
        self.p = p
        self.template = template_color
        self.anchor = anchor
        self.roi = (0, 0, 0, 0)
        bw, bh = float(anchor.w), float(anchor.h)
        bcx = anchor.x + bw / 2.0
        bcy = anchor.y + bh / 2.0
        x0 = int(round(bcx + float(p["digit_roi_dx_min"]) * bw))
        x1 = int(round(bcx + float(p["digit_roi_dx_max"]) * bw))
        y0 = int(round(bcy + float(p["digit_roi_dy_min"]) * bh))
        y1 = int(round(bcy + float(p["digit_roi_dy_max"]) * bh))
        self.roi = (x0, y0, x1, y1)

    def match(self, frame: np.ndarray) -> tuple[bool, float, tuple[int, int, int, int] | None]:
        p = self.p
        x0, y0, x1, y1 = self.roi
        fh, fw = frame.shape[:2]
        rx0, ry0 = max(0, x0), max(0, y0)
        rx1, ry1 = min(fw, x1), min(fh, y1)
        if rx1 - rx0 < 4 or ry1 - ry0 < 4:
            return False, 0.0, None
        roi = frame[ry0:ry1, rx0:rx1]
        th0, tw0 = self.template.shape[:2]
        base = float(self.anchor.scale) if self.anchor.scale > 0 else 1.0
        best_score, best_loc, best_size = -1.0, (0, 0), (0, 0)
        sf = float(p["digit_scale_factor_min"])
        sf_max = float(p["digit_scale_factor_max"])
        sf_step = max(0.005, float(p["digit_scale_factor_step"]))
        while sf <= sf_max + 1e-9:
            s = base * sf
            tw = max(6, int(round(tw0 * s)))
            th = max(6, int(round(th0 * s)))
            if tw <= roi.shape[1] and th <= roi.shape[0]:
                t = cv2.resize(
                    self.template,
                    (tw, th),
                    interpolation=cv2.INTER_AREA if s < 1.0 else cv2.INTER_CUBIC,
                )
                res = cv2.matchTemplate(roi, t, cv2.TM_CCOEFF_NORMED)
                _, mx, _, loc = cv2.minMaxLoc(res)
                if float(mx) > best_score:
                    best_score, best_loc, best_size = float(mx), loc, (tw, th)
            sf += sf_step
        if best_score < 0:
            return False, 0.0, None
        bbox = (rx0 + int(best_loc[0]), ry0 + int(best_loc[1]), best_size[0], best_size[1])
        return best_score >= float(p["number_min_score"]), best_score, bbox


class FeedDetector:
    """Vision-only detector for auto-feed (no input and no state machine)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.p: dict = {
            key: cfg.get(f"feed.{key}", default) for key, default in _DEFAULTS.items()
        }
        badge_path = cfg.template(str(self.p["badge_template"]))
        badge_bgr = imread_unicode(badge_path)
        self.badge_gray = cv2.cvtColor(badge_bgr, cv2.COLOR_BGR2GRAY)
        self.number_enabled = bool(self.p["number_enabled"])
        self.zero_bgr: np.ndarray | None = None
        if self.number_enabled:
            zero_path = cfg.template(str(self.p["zero_template"]))
            self.zero_bgr = imread_unicode(zero_path)
        self.anchor: FeedAnchor | None = None
        self._stamina: _StaminaMeter | None = None
        self._number: _ZeroNumberMatcher | None = None

    @property
    def has_anchor(self) -> bool:
        return self.anchor is not None

    def reset(self) -> None:
        self.anchor = None
        self._stamina = None
        self._number = None

    def locate(self, frame: np.ndarray) -> tuple[FeedAnchor | None, float]:
        anchor, score = find_anchor(
            frame,
            self.badge_gray,
            min_score=float(self.p["min_score"]),
            scale_min=float(self.p["scale_min"]),
            scale_max=float(self.p["scale_max"]),
            scale_step=float(self.p["scale_step"]),
            refine_step=float(self.p["refine_step"]),
        )
        if anchor is None:
            return None, score
        self.anchor = anchor
        self._stamina = _StaminaMeter(self.p, anchor)
        self._number = (
            _ZeroNumberMatcher(self.p, anchor, self.zero_bgr)
            if self.number_enabled and self.zero_bgr is not None
            else None
        )
        return anchor, score

    def verify(self, frame: np.ndarray) -> float:
        if self.anchor is None:
            return 0.0
        return verify_anchor(frame, self.anchor, self.badge_gray)

    def evaluate(self, frame: np.ndarray) -> FeedObservation:
        if self._stamina is None:
            return FeedObservation(False, False, 0.0, 0, False, None, None)
        arc_empty, ratio, cnt = self._stamina.measure(frame)
        num_zero, num_score, num_box = True, None, None
        if self._number is not None:
            num_zero, num_score, num_box = self._number.match(frame)
        return FeedObservation(
            zero=bool(arc_empty and num_zero),
            arc_empty=arc_empty,
            ratio=ratio,
            bright_pixels=cnt,
            number_zero=num_zero,
            number_score=num_score,
            number_box=num_box,
        )


class AutoFeedTask:
    """State machine that turns zero-stamina observations into timed Z taps."""

    def __init__(
        self,
        cfg: Config,
        detector: FeedDetector,
        capture,
        controller,
        log: Callable[[str], None],
        set_status: Callable[[str], None],
    ):
        self.cfg = cfg
        self.detector = detector
        self.capture = capture
        self.controller = controller
        self._log = log
        self._status = set_status
        # 不随 reset 清空：保证即使开关任务，两次实际按 Z 也至少间隔 5 秒。
        self._last_press_time: float | None = None
        self.reset()

    def reset(self) -> None:
        self.detector.reset()
        self._shape: tuple[int, int] | None = None
        self._last_scan: float | None = None
        self._next_relocate = 0.0
        self._verify_fail = 0
        self._zero_streak = 0
        self._first_zero_seen: float | None = None
        self._zero_since: float | None = None
        self._next_press: float | None = None
        self._press_count = 0
        self._last_no_anchor_log = 0.0
        self._last_num_reject_log = 0.0
        self._last_fg_log = 0.0

    def _reset_zero_state(self) -> None:
        self._zero_streak = 0
        self._first_zero_seen = None
        self._zero_since = None
        self._next_press = None

    def _num_desc(self, obs: FeedObservation) -> str:
        if not self.detector.number_enabled or obs.number_score is None:
            return "数字校验未启用"
        return (
            f"数字0匹配分 {obs.number_score:.2f}"
            f"（{'匹配' if obs.number_zero else '不匹配'}）"
        )

    def step(self, frame: np.ndarray, now: float) -> None:
        """Advance the state machine with the latest 1920x1200 reference frame."""
        scan_interval = max(0.05, float(self.cfg.get("feed.scan_interval", 0.5)))
        if self._last_scan is not None and now - self._last_scan < scan_interval - 1e-9:
            return
        self._last_scan = now
        shape = frame.shape[:2]

        if self.detector.has_anchor and self._shape != shape:
            self.detector.reset()
            self._shape = None
            self._reset_zero_state()

        if not self.detector.has_anchor:
            relocate = max(0.2, float(self.cfg.get("feed.relocate_seconds", 2.0)))
            if now >= self._next_relocate:
                self._next_relocate = now + relocate
                anchor, score = self.detector.locate(frame)
                if anchor is not None:
                    self._shape = shape
                    self._log(
                        f"自动投喂：已定位体力条 Z 徽章 ({anchor.x},{anchor.y})，"
                        f"尺寸 {anchor.w}x{anchor.h}，匹配分 {anchor.score:.3f}，"
                        f"缩放 {anchor.scale:.2f}"
                    )
                    self._last_no_anchor_log = 0.0
                else:
                    # 全屏回退匹配可能耗时较长；从扫描结束时刻起再等 relocate 秒，
                    # 避免 HUD 不在画面时连续做全屏重扫描吃满 CPU。
                    self._next_relocate = time.monotonic() + relocate
                    if now - self._last_no_anchor_log >= 5.0:
                        self._log(
                            f"自动投喂：画面里没找到 Z 键徽章（最高匹配分 {score:.3f}），"
                            f"{relocate:g} 秒后重试。"
                        )
                        self._last_no_anchor_log = now
            if not self.detector.has_anchor:
                self._reset_zero_state()
                return

        verify_thr = float(self.cfg.get("feed.verify_score", 0.75))
        vscore = self.detector.verify(frame)
        if vscore < verify_thr:
            self._verify_fail += 1
            if self._verify_fail >= 2:
                self._log(
                    f"自动投喂：Z 徽章暂时消失（匹配分 {vscore:.2f}），"
                    "可能打开了菜单/加载界面，暂停检测。"
                )
                self.detector.reset()
                self._shape = None
                self._reset_zero_state()
                self._verify_fail = 0
                self._next_relocate = time.monotonic() + 0.5
            return
        self._verify_fail = 0

        obs = self.detector.evaluate(frame)
        key = str(self.cfg.get("feed.key", "z"))
        key_upper = key.upper()
        first_delay = max(0.0, float(self.cfg.get("feed.first_delay", 1.5)))
        interval = max(MIN_PRESS_INTERVAL, float(self.cfg.get("feed.interval", 5.0)))
        confirm_frames = max(1, int(self.cfg.get("feed.confirm_frames", 2)))

        if obs.arc_empty and not obs.number_zero and (now - self._last_num_reject_log >= 5.0):
            self._log(f"自动投喂：弧线已空，但{self._num_desc(obs)}，不按 {key_upper}。")
            self._last_num_reject_log = now

        if not obs.zero:
            if self._zero_since is not None:
                self._log(
                    f"自动投喂：条件解除（弧线亮像素占比 {obs.ratio * 100:.2f}%，"
                    f"{self._num_desc(obs)}），停止点按 {key_upper}。"
                )
                self._status("守候中…")
            self._reset_zero_state()
            return

        if self._first_zero_seen is None:
            self._first_zero_seen = now
        self._zero_streak += 1
        if self._zero_streak < confirm_frames:
            return

        if self._zero_since is None:
            self._zero_since = self._first_zero_seen
            self._next_press = self._zero_since + first_delay
            if self._last_press_time is not None:
                self._next_press = max(
                    self._next_press, self._last_press_time + MIN_PRESS_INTERVAL
                )
            wait_log = max(0.0, self._next_press - self._zero_since)
            self._log(
                f"自动投喂：检测到体力归零（弧线亮像素占比 {obs.ratio * 100:.2f}%，"
                f"{self._num_desc(obs)}），{wait_log:.1f} 秒后点按 {key_upper}；"
                "期间若体力恢复则取消。"
            )
            self._status("自动投喂：已检测到体力归零，等待点按 Z…")

        if self._next_press is None or now < self._next_press:
            return
        self._feed_now(now, key, key_upper, interval)

    def _feed_now(self, now: float, key: str, key_upper: str, interval: float) -> None:
        require_fg = bool(self.cfg.get("feed.require_foreground", True))
        if require_fg and not self.capture.is_foreground():
            if now - self._last_fg_log >= 3.0:
                self._log("自动投喂：游戏窗口不在前台，暂不发送按键（切回游戏后继续）。")
                self._last_fg_log = now
            self._next_press = now + 0.25
            return

        # Re-check with a fresh frame right before pressing so a late recovery
        # never wastes food.
        try:
            fresh, _meta = self.capture.grab()
        except Exception as exc:
            self._log(f"自动投喂：按 {key_upper} 前复检截图失败（{exc}），跳过本次按键。")
            self._next_press = now + 0.25
            return
        obs2 = self.detector.evaluate(fresh)
        if not obs2.zero:
            reason = (
                self._num_desc(obs2)
                if obs2.arc_empty
                else f"弧线亮像素占比 {obs2.ratio * 100:.2f}%"
            )
            self._log(f"自动投喂：按 {key_upper} 前复检条件不满足（{reason}），取消本次按键。")
            self._reset_zero_state()
            return

        hold = float(self.cfg.get("feed.key_hold", 0.06))
        self.controller.press_key(key, hold)
        self._press_count += 1
        press_time = time.monotonic()
        self._last_press_time = press_time
        self._log(
            f"自动投喂：复检仍为 0（弧线亮像素占比 {obs2.ratio * 100:.2f}%，"
            f"{self._num_desc(obs2)}），第 {self._press_count} 次点按 {key_upper} 吃饭。"
        )
        self._status(f"自动投喂：已点按 {key_upper} 吃饭")
        self._next_press = press_time + interval