"""Auto-feed (自动投喂): eat only when stamina is completely empty.

The stamina HUD in the bottom-right corner is recognised with a small local
"Z badge" template search that follows the HUD's breathing scale animation
(about 0.60x - 1.05x).  No full-screen fallback scan is performed while the
HUD is hidden: when fishing/menus hide the HUD the monitor simply pauses
until the badge is visible again.

Two checks must agree before a Z tap is allowed:

1. the HUD is visible (the Z badge is actually on screen);
2. the number left of the arc is exactly one "0" glyph in shape, recognised
   with three complementary segmentation masks (orange chroma, bright
   top-hat, dark black-hat) plus contour/template shape checks: one closed
   hole, centred hole, right proportions, horizontal/vertical symmetry and
   template shape IoU above threshold.  The digit strip must contain only
   this single glyph, so multi-digit values such as 10/20/30 are rejected
   even if their last digit is 0.  Bright / orange / textured scene patches
   behind the translucent HUD are rejected by shape + symmetry checks.

The stamina arc is still measured for logs/diagnostics only and does not gate
the trigger (its brightness/fill is affected by transparency and scene colors).

Timing / retry rules:
* after the first confirmed zero reading, wait ``first_delay`` (3 s);
* after the first Z tap, if stamina is still zero after ``retry_delay``
  (0.6 s), send the second Z tap immediately (no fixed 5 s lock between the
  pair);
* after the second tap, enter a verification window (``recovery_timeout``,
  7 s) and do NOT tap again while waiting for the HUD to recover.  This is
  what prevents repeated eating when the first tap actually worked but the
  eating animation delays the HUD update;
* if either tap is acknowledged (stamina becomes non-zero), latch the meal
  and stop tapping; a short post-meal lock ignores single-frame zero flicker;
* if both taps still leave stamina at zero after the verification window
  (e.g. food exhausted / game unresponsive), back off ``failed_backoff``
  seconds before trying another pair;
* a fresh frame is grabbed and re-checked immediately before every press.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from .config import ROOT, Config

# Fallbacks keep older config files (without a ``feed`` section) usable.
_DEFAULTS: dict[str, object] = {
    "badge_template": "templates/feed/z_badge.png",
    "zero_template": "templates/feed/zero_glyph.png",
    "key": "z",
    "key_hold": 0.06,
    "first_delay": 3.0,
    "retry_delay": 0.6,
    "recovery_timeout": 7.0,
    "failed_backoff": 6.0,
    "post_meal_lock": 2.0,
    "confirm_frames": 2,
    "require_foreground": True,
}

# 固定扫描间隔（秒）：5 Hz。局部 HUD 匹配约 2–5 ms/次，整线程平均 CPU 占用
# 低于 1% 单核，同时把检测延迟控制在 0.2 秒内。
SCAN_INTERVAL = 0.2

# --- HUD 检测参数（由离线回放 345 张真实采样图校准） -------------------------
# 参考帧 1920x1200 下 Z 徽章（HUD 大形态）的左上角大致位置。
DEFAULT_HUD_HINT = (1623, 1008)
# 徽章会随 HUD 呼吸动画缩放：大形态约 1.0x，小形态约 0.65–0.75x。
BADGE_SCALES = tuple(round(0.60 + 0.03 * i, 2) for i in range(16))  # 0.60..1.05
HUD_VISIBLE_SCORE = 0.80
# 平时只在上次锚点附近的小窗内多尺度匹配（约 88x95 像素）。
HINT_OFFSETS = (-35, -40, 55, 55)
# 若布局意外变化，每 5 秒才在右下角较大区域做一次低速兜底搜索。
WIDE_ROI = (1450, 850, 1850, 1150)
WIDE_SCALES = (0.60, 0.66, 0.72, 0.78, 0.84, 0.90, 0.96, 1.02)
WIDE_INTERVAL = 5.0
WIDE_VISIBLE_SCORE = 0.78

# 弧线几何（仅保留作日志诊断，不参与归零触发）
ARC_CENTER_DX = -0.82
ARC_CENTER_DY = -1.46
ARC_R_MIN = 1.02
ARC_R_MAX = 1.62
ARC_MIN_ABS_ANGLE = 112.0
BRIGHT_V = 120.0
EMPTY_RATIO = 0.006

# 数字区几何与形状判据（相对徽章尺寸）。数字识别不依赖单一颜色或单一亮度阈值：
# 同时生成橙色色度、亮顶帽、暗黑帽三张候选掩码，分别做字形轮廓筛选，取最优候选。
DIGIT_ROI_DX_MIN = -4.70
DIGIT_ROI_DX_MAX = -1.90
DIGIT_ROI_DY_MIN = -2.20
DIGIT_ROI_DY_MAX = -0.55
DIGIT_EXPECTED_DX = -3.00
DIGIT_EXPECTED_DY = -1.45
DIGIT_POS_X_TOL = 0.42
DIGIT_POS_Y_TOL = 0.48
DIGIT_CAND_WREL_RANGE = (0.10, 0.86)
DIGIT_CAND_HREL_RANGE = (0.55, 1.05)
DIGIT_CAND_MIN_AREA_RATIO = 0.045
ZERO_WREL_RANGE = (0.34, 0.80)
ZERO_HREL_RANGE = (0.58, 1.05)
ZERO_MIN_AREA_RATIO = 0.06
ZERO_HOLE_COUNT = 1
ZERO_HOLE_RATIO_RANGE = (0.12, 0.55)
ZERO_HOLE_CENTER_TOL = 0.20
ZERO_TEMPLATE_IOU_MIN = 0.58
ZERO_SOFT_COVER_MIN = 0.68
ZERO_OUTER_IOU_MIN = 0.76
ZERO_LR_SYM_MIN = 0.48
ZERO_TB_SYM_MIN = 0.62
# 候选掩码参数
ORANGE_HSV_LOW = (3, 50, 80)
ORANGE_HSV_HIGH = (34, 255, 255)
TOPHAT_THRESHOLD = 14
BLACKHAT_THRESHOLD = 10


def imread_unicode(path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"读不到图片：{path}")
    return img


def _template_glyph_mask(template: np.ndarray) -> np.ndarray:
    """从自带的 0 模板图提取二值字形，仅用于 IoU 形状比对。

    这里处理的是模板文件本身，不是运行时的游戏画面；运行时数字分割会同时
    使用橙色色度、亮局部对比和暗局部对比，不依赖单一颜色。
    """
    hsv = cv2.cvtColor(template, cv2.COLOR_BGR2HSV)
    h = hsv[:, :, 0]
    s = hsv[:, :, 1]
    v = hsv[:, :, 2]
    return ((h >= 5) & (h <= 25) & (s >= 80) & (v >= 110)).astype(np.uint8)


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
    anchor: FeedAnchor | None = None
    hud_visible: bool = True
    hud_score: float = 0.0


class FeedDetector:
    """Local HUD state detector.

    State is deliberately stateless with respect to zero timing: every call to
    :meth:`evaluate` analyses the supplied frame and returns an observation.
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        root = ROOT
        self.badge_template = self._load_template(
            root / str(cfg.get("feed.badge_template", _DEFAULTS["badge_template"]))
        )
        self.zero_template = self._load_template(
            root / str(cfg.get("feed.zero_template", _DEFAULTS["zero_template"]))
        )
        self.badge_gray = cv2.cvtColor(self.badge_template, cv2.COLOR_BGR2GRAY)
        self.zero_mask = _template_glyph_mask(self.zero_template)
        self._prepare_zero_template()
        # 预缩放模板，运行时不再反复 resize。
        self._scaled_templates: dict[float, np.ndarray] = {}
        for s in BADGE_SCALES:
            self._scaled_templates[s] = self._resize_template(self.badge_gray, s)
        self._wide_templates: dict[float, np.ndarray] = {}
        for s in WIDE_SCALES:
            self._wide_templates[s] = self._resize_template(self.badge_gray, s)
        self._morph_kernels: dict[int, np.ndarray] = {}
        self.hint: tuple[int, int] = self._load_hint(root)
        self.anchor: FeedAnchor | None = None
        self._last_wide_attempt = 0.0
        self._located_once = False

    def _prepare_zero_template(self) -> None:
        tpl = self.zero_mask.astype(np.uint8)
        self.tpl_h, self.tpl_w = tpl.shape[:2]
        cnts, hier = cv2.findContours(
            tpl * 255, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
        )
        outer = np.zeros_like(tpl)
        if hier is not None:
            for i, c in enumerate(cnts):
                if hier[0][i][3] == -1:
                    cv2.drawContours(outer, [c], -1, 255, -1)
        self.tpl_outer = (outer > 0).astype(np.uint8)
        self._tpl_dil = cv2.dilate(tpl, np.ones((3, 3), np.uint8))
        self._tout_dil = cv2.dilate(self.tpl_outer, np.ones((3, 3), np.uint8))
        self._k3 = np.ones((3, 3), np.uint8)
        self._k2 = np.ones((2, 2), np.uint8)

    def _tophat_kernel(self, aw: int) -> np.ndarray:
        k = max(9, int(round(aw * 0.42)))
        if k % 2 == 0:
            k += 1
        kernel = self._morph_kernels.get(k)
        if kernel is None:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
            self._morph_kernels[k] = kernel
        return kernel

    @staticmethod
    def _load_template(path) -> np.ndarray:
        try:
            return imread_unicode(path)
        except FileNotFoundError:
            raise FileNotFoundError(f"自动投喂模板缺失：{path}") from None

    @staticmethod
    def _resize_template(gray: np.ndarray, scale: float) -> np.ndarray:
        tw = max(8, int(round(gray.shape[1] * scale)))
        th = max(8, int(round(gray.shape[0] * scale)))
        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        return cv2.resize(gray, (tw, th), interpolation=interp)

    @staticmethod
    def _load_hint(root) -> tuple[int, int]:
        try:
            import json

            data = json.loads((root / "config" / "ui.json").read_text(encoding="utf-8"))
            hint = data.get("feed_hud_hint")
            if (
                isinstance(hint, (list, tuple))
                and len(hint) == 2
                and 0 <= int(hint[0]) < 1920
                and 0 <= int(hint[1]) < 1200
            ):
                return int(hint[0]), int(hint[1])
        except Exception:
            pass
        return DEFAULT_HUD_HINT

    def _save_hint(self) -> None:
        try:
            import json
            from .config import ROOT

            path = ROOT / "config" / "ui.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                pass
            data["feed_hud_hint"] = [int(self.hint[0]), int(self.hint[1])]
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    @property
    def has_anchor(self) -> bool:
        return self.anchor is not None

    def reset(self) -> None:
        # 不清空 hint：下次 HUD 一出现，局部搜索立刻能在原位置找到徽章。
        self.anchor = None

    # ------------------------------------------------------------------ 匹配
    def _best_match(
        self,
        patch: np.ndarray,
        templates: dict[float, np.ndarray],
        origin: tuple[int, int],
    ) -> tuple[float, int, int, int, int, float]:
        best_score, bx, by, bw, bh, bs = -1.0, 0, 0, 0, 0, 1.0
        ph, pw = patch.shape[:2]
        for s, tpl in templates.items():
            th, tw = tpl.shape[:2]
            if tw > pw or th > ph:
                continue
            res = cv2.matchTemplate(patch, tpl, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(res)
            if mx > best_score:
                best_score = float(mx)
                bx, by = origin[0] + loc[0], origin[1] + loc[1]
                bw, bh, bs = tw, th, s
        return best_score, bx, by, bw, bh, bs

    def _match_local(
        self, frame: np.ndarray, hint: tuple[int, int]
    ) -> tuple[float, int, int, int, int, float]:
        fh, fw = frame.shape[:2]
        dx0, dy0, dx1, dy1 = HINT_OFFSETS
        x0 = max(0, min(fw - 1, hint[0] + dx0))
        y0 = max(0, min(fh - 1, hint[1] + dy0))
        x1 = max(x0 + 1, min(fw, hint[0] + dx1))
        y1 = max(y0 + 1, min(fh, hint[1] + dy1))
        roi = frame[y0:y1, x0:x1]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        return self._best_match(gray, self._scaled_templates, (x0, y0))

    def _match_wide(
        self, frame: np.ndarray
    ) -> tuple[float, int, int, int, int, float]:
        fh, fw = frame.shape[:2]
        x0, y0, x1, y1 = WIDE_ROI
        x0, y0 = max(0, min(fw - 1, x0)), max(0, min(fh - 1, y0))
        x1, y1 = max(x0 + 1, min(fw, x1)), max(y0 + 1, min(fh, y1))
        roi = frame[y0:y1, x0:x1]
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY) if roi.ndim == 3 else roi
        return self._best_match(gray, self._wide_templates, (x0, y0))

    def verify(self, frame: np.ndarray) -> float:
        """Return the local Z-badge match score (debug/diagnostics helper)."""
        score, *_ = self._match_local(frame, self.hint)
        return score

    # ------------------------------------------------------------------ 检测
    def evaluate(self, frame: np.ndarray) -> FeedObservation:
        score, ax, ay, aw, ah, scale = self._match_local(frame, self.hint)
        if score < HUD_VISIBLE_SCORE:
            # 本地小窗没找到：可能是 HUD 隐藏（钓鱼/菜单），也可能布局变了。
            # 兜底大窗搜索限频执行，避免 HUD 隐藏时吃满 CPU。
            now = time.monotonic()
            if now - self._last_wide_attempt >= WIDE_INTERVAL:
                self._last_wide_attempt = now
                w_score, wx, wy, ww, wh, wscale = self._match_wide(frame)
                if w_score >= WIDE_VISIBLE_SCORE:
                    score, ax, ay, aw, ah, scale = w_score, wx, wy, ww, wh, wscale
                else:
                    self.anchor = None
                    return FeedObservation(
                        False, False, 0.0, 0, False, None, None,
                        anchor=None, hud_visible=False, hud_score=score,
                    )
            else:
                self.anchor = None
                return FeedObservation(
                    False, False, 0.0, 0, False, None, None,
                    anchor=None, hud_visible=False, hud_score=score,
                )

        anchor = FeedAnchor(ax, ay, aw, ah, round(float(score), 4), round(float(scale), 2))
        self.anchor = anchor
        # 跟踪徽章位置：呼吸动画只会造成约 10 px 的上下偏移，下一次局部小窗仍能覆盖。
        if not self._located_once or abs(ax - self.hint[0]) > 18 or abs(ay - self.hint[1]) > 18:
            self.hint = (ax, ay)
            if not self._located_once:
                self._located_once = True
                self._save_hint()
        return self._evaluate_visible(frame, anchor)

    def _evaluate_visible(self, frame: np.ndarray, anchor: FeedAnchor) -> FeedObservation:
        fh, fw = frame.shape[:2]
        aw, ah = anchor.w, anchor.h
        bcx = anchor.x + aw / 2.0
        bcy = anchor.y + ah / 2.0

        # 1) 体力弧线：环带内高亮像素占比（仅记录日志诊断，不参与归零判定）
        cx = bcx + ARC_CENTER_DX * aw
        cy = bcy + ARC_CENTER_DY * ah
        r_max = ARC_R_MAX * aw
        x0 = max(0, int(np.floor(cx - r_max)))
        x1 = min(fw, int(np.ceil(cx + r_max)) + 1)
        y0 = max(0, int(np.floor(cy - r_max)))
        y1 = min(fh, int(np.ceil(cy + r_max)) + 1)
        if x1 <= x0 or y1 <= y0:
            return FeedObservation(
                False, False, 0.0, 0, False, None, None,
                anchor=anchor, hud_visible=True, hud_score=anchor.score,
            )
        arc_hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
        v = arc_hsv[:, :, 2]
        yy, xx = np.mgrid[y0:y1, x0:x1]
        rr = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
        ang = np.degrees(np.arctan2(yy - cy, xx - cx))
        mask = (
            (rr >= ARC_R_MIN * aw)
            & (rr <= r_max)
            & (np.abs(ang) >= ARC_MIN_ABS_ANGLE)
        )
        mask_count = int(mask.sum())
        bright = int(((v >= BRIGHT_V) & mask).sum()) if mask_count else 0
        ratio = bright / mask_count if mask_count else 0.0
        arc_empty = ratio < EMPTY_RATIO

        # 2) 数字区：多掩码候选 + 字形/对称性判据，必须恰好是一个 "0" 字形
        dx0 = max(0, int(round(bcx + DIGIT_ROI_DX_MIN * aw)))
        dx1 = min(fw, int(round(bcx + DIGIT_ROI_DX_MAX * aw)))
        dy0 = max(0, int(round(bcy + DIGIT_ROI_DY_MIN * ah)))
        dy1 = min(fh, int(round(bcy + DIGIT_ROI_DY_MAX * ah)))
        number_zero = False
        number_score: float | None = None
        number_box: tuple[int, int, int, int] | None = None
        if dx1 > dx0 and dy1 > dy0:
            strip_bgr = frame[dy0:dy1, dx0:dx1]
            exp_cx = bcx + DIGIT_EXPECTED_DX * aw
            exp_cy = bcy + DIGIT_EXPECTED_DY * ah
            number_zero, number_score, number_box = self._detect_zero(
                strip_bgr, aw, ah, dx0, dy0, exp_cx, exp_cy
            )

        # 弧线不参与触发：HUD 可见 + 数字区恰好是一位 0 即为归零。
        zero = bool(number_zero)
        return FeedObservation(
            zero=zero,
            arc_empty=arc_empty,
            ratio=ratio,
            bright_pixels=bright,
            number_zero=number_zero,
            number_score=number_score,
            number_box=number_box,
            anchor=anchor,
            hud_visible=True,
            hud_score=anchor.score,
        )

    def _candidate_masks(self, strip_bgr: np.ndarray, aw: int) -> list[tuple[str, np.ndarray]]:
        """Return complementary foreground masks for the digit strip.

        * orange: catches the orange "0" even on bright white/green/blue scenes;
        * bright: local bright top-hat catches white/orange digits on darker or
          gradually varying backgrounds without turning large bright areas into
          foreground;
        * dark: local black-hat catches the orange "0" when it is darker than a
          bright orange/white background.
        """
        hsv = cv2.cvtColor(strip_bgr, cv2.COLOR_BGR2HSV)
        orange = cv2.inRange(
            hsv, np.array(ORANGE_HSV_LOW, np.uint8), np.array(ORANGE_HSV_HIGH, np.uint8)
        )
        gray = strip_bgr.max(axis=2)
        kernel = self._tophat_kernel(aw)
        bright = (
            cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel) >= TOPHAT_THRESHOLD
        ).astype(np.uint8) * 255
        dark = (
            cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel) >= BLACKHAT_THRESHOLD
        ).astype(np.uint8) * 255
        masks: list[tuple[str, np.ndarray]] = []
        for name, m in (("orange", orange), ("bright", bright), ("dark", dark)):
            m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, self._k3)
            m = cv2.morphologyEx(m, cv2.MORPH_OPEN, self._k2)
            masks.append((name, m))
        return masks

    def _detect_zero(
        self,
        strip_bgr: np.ndarray,
        aw: int,
        ah: int,
        ox: int,
        oy: int,
        exp_cx: float,
        exp_cy: float,
    ) -> tuple[bool, float | None, tuple[int, int, int, int] | None]:
        all_cands: list[dict] = []
        for name, mask in self._candidate_masks(strip_bgr, aw):
            cands = self._glyphs(
                mask, aw, ah, ox, oy, exp_cx, exp_cy, mask_name=name
            )
            all_cands.extend(cands)
        if not all_cands:
            return False, None, None
        all_cands.sort(key=lambda c: c["score"], reverse=True)
        best_any = all_cands[0]
        accepted = [
            c for c in all_cands
            if (
                c["iou"] >= ZERO_TEMPLATE_IOU_MIN
                and c["iou_soft"] >= ZERO_SOFT_COVER_MIN
                and c["outer_iou"] >= ZERO_OUTER_IOU_MIN
                and c["lr_sym"] >= ZERO_LR_SYM_MIN
                and c["tb_sym"] >= ZERO_TB_SYM_MIN
            )
        ]
        if accepted:
            best = accepted[0]
            box = (best["x"], best["y"], best["w"], best["h"])
            return True, round(float(best["score"]), 4), box
        box_any = (best_any["x"], best_any["y"], best_any["w"], best_any["h"])
        return False, round(float(best_any["iou"]), 4), box_any

    def _glyphs(
        self,
        mask: np.ndarray,
        aw: int,
        ah: int,
        ox: int,
        oy: int,
        exp_cx: float,
        exp_cy: float,
        mask_name: str = "",
    ) -> list[dict]:
        """Extract zero-like glyph candidates from one binary mask.

        Background fragments elsewhere in the strip are ignored; a candidate is
        rejected only when another digit-sized component sits in the adjacent
        tens-digit slot, which is the signature of multi-digit values (10/20/30...).
        """
        cnts, hier = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        if hier is None:
            return []
        glyphs: list[dict] = []
        others: list[dict] = []
        cand_min_area = max(20.0, DIGIT_CAND_MIN_AREA_RATIO * aw * ah)
        zero_min_area = max(25.0, ZERO_MIN_AREA_RATIO * aw * ah)
        for i, c in enumerate(cnts):
            if hier[0][i][3] != -1:
                continue
            gx, gy, gw, gh = cv2.boundingRect(c)
            area = float(cv2.contourArea(c))
            if gw <= 2 or gh <= 2:
                continue
            if (
                DIGIT_CAND_WREL_RANGE[0] * aw <= gw <= DIGIT_CAND_WREL_RANGE[1] * aw
                and DIGIT_CAND_HREL_RANGE[0] * ah <= gh <= DIGIT_CAND_HREL_RANGE[1] * ah
                and area >= cand_min_area
            ):
                others.append(
                    {"x": gx, "y": gy, "w": gw, "h": gh, "area": area, "idx": i}
                )
            if not (
                ZERO_WREL_RANGE[0] * aw <= gw <= ZERO_WREL_RANGE[1] * aw
                and ZERO_HREL_RANGE[0] * ah <= gh <= ZERO_HREL_RANGE[1] * ah
                and area >= zero_min_area
            ):
                continue
            holes: list[tuple[float, float, float]] = []
            child = hier[0][i][2]
            while child != -1:
                ch = cnts[child]
                hx, hy, hw, hh = cv2.boundingRect(ch)
                holes.append(
                    (
                        float(cv2.contourArea(ch)) / max(area, 1.0),
                        (hx + hw / 2.0) - (gx + gw / 2.0),
                        (hy + hh / 2.0) - (gy + gh / 2.0),
                    )
                )
                child = hier[0][child][0]
            if len(holes) != ZERO_HOLE_COUNT:
                continue
            hole_ratio, hdcx, hdcy = holes[0]
            if not (
                ZERO_HOLE_RATIO_RANGE[0] <= hole_ratio <= ZERO_HOLE_RATIO_RANGE[1]
                and abs(hdcx) <= ZERO_HOLE_CENTER_TOL * gw
                and abs(hdcy) <= ZERO_HOLE_CENTER_TOL * gh
            ):
                continue
            # absolute position must be in the units-digit slot (not tens digit)
            cx = gx + gw / 2.0 + ox
            cy = gy + gh / 2.0 + oy
            if (
                abs(cx - exp_cx) > DIGIT_POS_X_TOL * aw
                or abs(cy - exp_cy) > DIGIT_POS_Y_TOL * ah
            ):
                continue
            patch = (mask[gy:gy + gh, gx:gx + gw] > 0).astype(np.uint8)
            res = cv2.resize(
                patch, (self.tpl_w, self.tpl_h), interpolation=cv2.INTER_NEAREST
            )
            tpl = self.zero_mask.astype(np.uint8)
            iou = float((res & tpl).sum() / max(int((res | tpl).sum()), 1))
            rdl = cv2.dilate(res, np.ones((3, 3), np.uint8))
            cov_res = float((res & self._tpl_dil).sum() / max(int(res.sum()), 1))
            cov_tpl = float((tpl & rdl).sum() / max(int(tpl.sum()), 1))
            iou_soft = min(cov_res, cov_tpl)
            outer = np.zeros((gh, gw), np.uint8)
            cv2.drawContours(outer, [c], -1, 255, -1, offset=(-gx, -gy))
            outer = (outer > 0).astype(np.uint8)
            ores = cv2.resize(
                outer, (self.tpl_w, self.tpl_h), interpolation=cv2.INTER_NEAREST
            )
            outer_iou = float(
                (ores & self.tpl_outer).sum()
                / max(int((ores | self.tpl_outer).sum()), 1)
            )
            lr_sym = float(
                (res & res[:, ::-1]).sum() / max(int((res | res[:, ::-1]).sum()), 1)
            )
            tb_sym = float(
                (res & res[::-1, :]).sum() / max(int((res | res[::-1, :]).sum()), 1)
            )
            score = (
                0.50 * iou
                + 0.25 * outer_iou
                + 0.15 * iou_soft
                + 0.10 * min(lr_sym, tb_sym)
            )
            glyphs.append(
                {
                    "x": gx + ox,
                    "y": gy + oy,
                    "w": gw,
                    "h": gh,
                    "area": area,
                    "holes": [h[0] for h in holes],
                    "iou": round(float(iou), 4),
                    "iou_soft": round(float(iou_soft), 4),
                    "outer_iou": round(float(outer_iou), 4),
                    "lr_sym": round(float(lr_sym), 4),
                    "tb_sym": round(float(tb_sym), 4),
                    "score": round(float(score), 4),
                    "mask": mask_name,
                    "idx": i,
                    "_gx": gx,
                    "_gy": gy,
                }
            )
        # Reject candidates that have another digit-like glyph in the tens slot.
        valid: list[dict] = []
        for g in glyphs:
            gx1 = g["_gx"]
            gx2 = gx1 + g["w"]
            gcy = g["_gy"] + g["h"] / 2.0
            neighbor = False
            for o in others:
                if o["idx"] == g["idx"]:
                    continue
                o_right = o["x"] + o["w"]
                o_cx = o["x"] + o["w"] / 2.0
                o_cy = o["y"] + o["h"] / 2.0
                if (
                    o_right <= gx2 - 0.15 * g["w"]
                    and o_cx >= gx1 - 1.05 * aw
                    and abs(o_cy - gcy) <= 0.45 * ah
                ):
                    neighbor = True
                    break
            if not neighbor:
                g.pop("_gx", None)
                g.pop("_gy", None)
                valid.append(g)
        return valid


class AutoFeedTask:
    """State machine that turns HUD-zero observations into Z taps.

    Per zero episode:
      waiting_first -> (tap 1) -> waiting_retry -> (tap 2 if still zero)
      -> verifying (no more taps for up to recovery_timeout) -> backoff if failed.

    A meal is considered successful as soon as the HUD stops reading zero after
    a tap.  ``_meal_latch_until`` then suppresses transient zero flickers and
    the phase machine never sends a third tap for the same zero episode until
    the verification window has fully elapsed.
    """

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
        self._press_count = 0
        self._meal_latch_until = 0.0
        self.reset()

    def reset(self) -> None:
        self.detector.reset()
        self._phase = "idle"  # idle | waiting_first | waiting_retry | verifying | backoff
        self._zero_streak = 0
        self._zero_box: tuple[int, int, int, int] | None = None
        self._first_zero_seen: float | None = None
        self._zero_since: float | None = None
        self._next_action_time: float | None = None
        self._retry_at: float | None = None
        self._verify_deadline: float | None = None
        self._backoff_at: float | None = None
        self._press_attempts = 0
        self._last_press_time: float | None = None
        self._last_state = "UNKNOWN"
        self._last_reject_log = 0.0
        self._last_fg_log = 0.0
        self._last_hidden_log = 0.0
        self._last_recover_log = 0.0
        self._hidden_since: float | None = None

    def _reset_zero_state(self) -> None:
        self._phase = "idle"
        self._zero_streak = 0
        self._zero_box = None
        self._first_zero_seen = None
        self._zero_since = None
        self._next_action_time = None
        self._retry_at = None
        self._verify_deadline = None
        self._backoff_at = None
        self._press_attempts = 0

    def _num_desc(self, obs: FeedObservation) -> str:
        if obs.number_score is None:
            return "数字区不是单个 0 字形"
        return f"数字0匹配度 {obs.number_score:.2f}（{'匹配' if obs.number_zero else '不匹配'}）"

    @staticmethod
    def _same_glyph_box(
        prev: tuple[int, int, int, int] | None,
        cur: tuple[int, int, int, int] | None,
        aw: int,
        ah: int,
    ) -> bool:
        if prev is None or cur is None:
            return False
        p_cx = prev[0] + prev[2] / 2.0
        p_cy = prev[1] + prev[3] / 2.0
        c_cx = cur[0] + cur[2] / 2.0
        c_cy = cur[1] + cur[3] / 2.0
        if abs(c_cx - p_cx) > 0.35 * aw or abs(c_cy - p_cy) > 0.35 * ah:
            return False
        if prev[2] > 0:
            wr = cur[2] / prev[2]
            if not (0.60 <= wr <= 1.60):
                return False
        if prev[3] > 0:
            hr = cur[3] / prev[3]
            if not (0.60 <= hr <= 1.60):
                return False
        return True

    def step(self, frame: np.ndarray, now: float) -> None:
        """Advance the state machine with the latest 1920x1200 reference frame."""
        obs = self.detector.evaluate(frame)
        key = str(self.cfg.get("feed.key", _DEFAULTS["key"]))
        key_upper = key.upper()
        first_delay = max(0.0, float(self.cfg.get("feed.first_delay", _DEFAULTS["first_delay"])))
        retry_delay = max(0.05, float(self.cfg.get("feed.retry_delay", _DEFAULTS["retry_delay"])))
        recovery_timeout = max(
            0.5, float(self.cfg.get("feed.recovery_timeout", _DEFAULTS["recovery_timeout"]))
        )
        failed_backoff = max(
            0.0, float(self.cfg.get("feed.failed_backoff", _DEFAULTS["failed_backoff"]))
        )
        post_meal_lock = max(
            0.0, float(self.cfg.get("feed.post_meal_lock", _DEFAULTS["post_meal_lock"]))
        )
        confirm_frames = max(1, int(self.cfg.get("feed.confirm_frames", _DEFAULTS["confirm_frames"])))

        if not obs.hud_visible:
            # HUD 隐藏（钓鱼/菜单/过渡）只暂停观察：不清空阶段状态和计时，
            # 但也绝不在看不见体力条时按 Z。
            if self._hidden_since is None:
                self._hidden_since = now
            if now - self._hidden_since >= 3.0 and now - self._last_hidden_log >= 30.0:
                self._log("自动投喂：体力条 HUD 暂时不可见，暂停判断（窗口恢复后继续）。")
                self._last_hidden_log = now
            self._last_state = "HIDDEN"
            return

        if self._hidden_since is not None:
            hidden_duration = now - self._hidden_since
            self._hidden_since = None
            if hidden_duration >= 3.0 and now - self._last_recover_log >= 30.0:
                self._log(f"自动投喂：体力条 HUD 已恢复（徽章匹配分 {obs.hud_score:.2f}）。")
                self._last_recover_log = now
        self._last_state = "VISIBLE"

        if not obs.zero:
            if self._press_attempts > 0 and self._phase in ("waiting_retry", "verifying", "backoff"):
                self._log(
                    f"自动投喂：体力已恢复（{self._num_desc(obs)}），"
                    f"本次共点按 {key_upper} {self._press_attempts} 次，停止点按。"
                )
                self._meal_latch_until = now + post_meal_lock
                self._status("已进食，守候中…")
            elif self._zero_since is not None or self._first_zero_seen is not None:
                self._log(
                    f"自动投喂：条件解除（{self._num_desc(obs)}），停止点按 {key_upper}。"
                )
                self._status("守候中…")
            elif obs.number_score is not None and now - self._last_reject_log >= 5.0:
                self._log(f"自动投喂：{self._num_desc(obs)}，不按 {key_upper}。")
                self._last_reject_log = now
            self._reset_zero_state()
            return

        if now < self._meal_latch_until:
            # Post-meal flicker guard: don't start a new zero episode immediately.
            self._zero_streak = 0
            self._zero_box = None
            return

        # Temporal consistency: consecutive zero frames must point at the same glyph.
        box = obs.number_box
        if self._zero_streak > 0 and obs.anchor is not None:
            if not self._same_glyph_box(self._zero_box, box, obs.anchor.w, obs.anchor.h):
                self._zero_streak = 0
                self._first_zero_seen = None
        if self._first_zero_seen is None:
            self._first_zero_seen = now
        self._zero_streak += 1
        self._zero_box = box
        if self._zero_streak < confirm_frames:
            return

        if self._phase == "idle":
            self._zero_since = self._first_zero_seen
            self._press_attempts = 0
            delay = max(first_delay, self._meal_latch_until - now, 0.0)
            self._next_action_time = now + delay
            self._phase = "waiting_first"
            self._log(
                f"自动投喂：检测到体力归零（{self._num_desc(obs)}），"
                f"{delay:.1f} 秒后点按 {key_upper} 第 1 次；若未生效将立即补按第 2 次。"
            )
            self._status("自动投喂：已检测到体力归零，等待点按 Z…")
            return

        if self._phase == "waiting_first":
            if self._next_action_time is None or now < self._next_action_time:
                return
            self._feed_now(
                now, key, key_upper,
                attempt=1,
                retry_delay=retry_delay,
                recovery_timeout=recovery_timeout,
            )
            return

        if self._phase == "waiting_retry":
            if self._retry_at is None or now < self._retry_at:
                return
            self._feed_now(
                now, key, key_upper,
                attempt=2,
                retry_delay=retry_delay,
                recovery_timeout=recovery_timeout,
            )
            return

        if self._phase == "verifying":
            if self._verify_deadline is not None and now < self._verify_deadline:
                return
            self._log(
                f"自动投喂：两次点按 {key_upper} 后 {recovery_timeout:.1f} 秒体力仍为 0"
                f"（可能食物耗尽或游戏未响应），{failed_backoff:.1f} 秒后再试。"
            )
            self._phase = "backoff"
            self._backoff_at = now + failed_backoff
            self._press_attempts = 0
            self._status("自动投喂：两次点按未恢复，退避等待…")
            return

        if self._phase == "backoff":
            if self._backoff_at is not None and now >= self._backoff_at:
                self._phase = "waiting_first"
                self._next_action_time = now
                self._press_attempts = 0
                self._log(
                    f"自动投喂：退避结束，体力仍为 0，重新尝试（先按 1 次，未生效立即补按第 2 次）。"
                )
            return

    def _feed_now(
        self,
        now: float,
        key: str,
        key_upper: str,
        attempt: int,
        retry_delay: float,
        recovery_timeout: float,
    ) -> None:
        require_fg = bool(self.cfg.get("feed.require_foreground", _DEFAULTS["require_foreground"]))
        if require_fg and not self.capture.is_foreground():
            if now - self._last_fg_log >= 3.0:
                self._log("自动投喂：游戏窗口不在前台，暂不发送按键（切回游戏后继续）。")
                self._last_fg_log = now
            if attempt == 1:
                self._next_action_time = now + 0.25
            else:
                # Keep the immediate retry pending; just wait for foreground.
                self._retry_at = now + 0.15
            return

        # Re-check with a fresh frame right before pressing so a late recovery
        # never wastes food.
        try:
            fresh, _meta = self.capture.grab()
        except Exception as exc:
            self._log(f"自动投喂：按 {key_upper} 前复检截图失败（{exc}），跳过本次按键。")
            if attempt == 1:
                self._next_action_time = now + 0.25
            else:
                self._retry_at = now + 0.15
            return
        obs2 = self.detector.evaluate(fresh)
        if not obs2.hud_visible:
            # HUD 在最后一刻消失（例如刚好切入钓鱼画面）：保留阶段状态，等 HUD 回来再复检。
            if attempt == 1:
                self._next_action_time = now + SCAN_INTERVAL
            else:
                self._retry_at = now + SCAN_INTERVAL
            return
        if not obs2.zero:
            if attempt == 2:
                self._log(
                    f"自动投喂：补按 {key_upper} 前复检发现体力已恢复"
                    f"（{self._num_desc(obs2)}），无需第 2 次点按。"
                )
                self._meal_latch_until = now + float(
                    self.cfg.get("feed.post_meal_lock", _DEFAULTS["post_meal_lock"])
                )
                self._status("已进食，守候中…")
            else:
                self._log(
                    f"自动投喂：按 {key_upper} 前复检条件不满足"
                    f"（{self._num_desc(obs2)}），取消本次按键。"
                )
            self._reset_zero_state()
            return

        hold = float(self.cfg.get("feed.key_hold", _DEFAULTS["key_hold"]))
        try:
            self.controller.press_key(key, hold)
        except Exception as exc:
            self._log(f"自动投喂：发送 {key_upper} 按键失败（{exc}），稍后重试。")
            if attempt == 1:
                self._next_action_time = now + 0.15
            else:
                self._retry_at = now + 0.15
            return

        self._press_count += 1
        self._press_attempts += 1
        press_time = now
        self._last_press_time = press_time
        if attempt == 1:
            self._log(
                f"自动投喂：复检仍为 0（{self._num_desc(obs2)}），"
                f"第 {self._press_count} 次点按 {key_upper} 吃饭（本轮第 1 次尝试）；"
                f"若 {retry_delay:.1f} 秒后仍为 0，将立即补按第 2 次。"
            )
            self._status(f"自动投喂：已点按 {key_upper}（第1次），观察是否生效…")
            self._phase = "waiting_retry"
            self._retry_at = press_time + retry_delay
        else:
            self._log(
                f"自动投喂：第 1 次点按后仍为 0，"
                f"第 {self._press_count} 次点按 {key_upper} 吃饭（本轮第 2 次尝试/立即补按）；"
                f"之后等待体力恢复，最多 {recovery_timeout:.1f} 秒，不再连按。"
            )
            self._status(f"自动投喂：已补按 {key_upper}（第2次），等待体力恢复…")
            self._phase = "verifying"
            self._verify_deadline = press_time + recovery_timeout