"""Recipe hint task: detect cooking UI, OCR the selected dish name, match local recipe data."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .config import ROOT, Config


class RecipeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Recipe:
    name: str
    category: str
    ingredients: tuple[str, ...]
    cookware: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "ingredients": list(self.ingredients),
            "cookware": self.cookware,
        }


def _normalize_name(text: str) -> str:
    """Keep CJK / latin letters / digits, drop spaces and punctuation."""
    keep = []
    for ch in str(text):
        if ch.isalnum():
            keep.append(ch.lower())
    return "".join(keep)


class RecipeBook:
    """Dish name -> ingredients / cookware, sourced from 星布谷地菜谱_精简版.xlsx."""

    def __init__(self, recipes: list[Recipe], source: str = ""):
        self.recipes = recipes
        self.source = source
        self._by_norm: dict[str, Recipe] = {}
        for item in recipes:
            self._by_norm.setdefault(_normalize_name(item.name), item)

    @classmethod
    def load(cls, path: Path) -> "RecipeBook":
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            raise RecipeError(f"菜谱数据读取失败：{exc}") from exc
        recipes: list[Recipe] = []
        for row in raw.get("recipes", []):
            name = str(row.get("name", "")).strip()
            if not name:
                continue
            ingredients = tuple(
                str(x).strip() for x in row.get("ingredients", []) if str(x).strip()
            )
            recipes.append(
                Recipe(
                    name=name,
                    category=str(row.get("category", "")).strip(),
                    ingredients=ingredients,
                    cookware=str(row.get("cookware", "")).strip(),
                )
            )
        if not recipes:
            raise RecipeError("菜谱数据为空")
        return cls(recipes, str(raw.get("source", "")))

    def match(self, text: str) -> tuple[Recipe | None, float, str]:
        """Return (best recipe, similarity score, normalized query)."""
        q = _normalize_name(text)
        if not q:
            return None, 0.0, ""
        exact = self._by_norm.get(q)
        if exact is not None:
            return exact, 1.0, q

        best: Recipe | None = None
        best_score = 0.0
        for item in self.recipes:
            n = _normalize_name(item.name)
            if not n:
                continue
            score = SequenceMatcher(None, q, n).ratio()
            # Reward true containment (e.g. OCR drops one edge character).
            if len(q) >= 3 and (q in n or n in q):
                shorter = min(len(q), len(n))
                longer = max(len(q), len(n))
                score = max(score, 0.72 + 0.28 * shorter / longer)
            if score > best_score:
                best_score = score
                best = item
        return best, float(best_score), q


class RecipeDetector:
    """Fast visual detector + OCR helper for the cooking info panel."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        ref_w, ref_h = cfg.reference_size
        self._ref_w = ref_w
        self._ref_h = ref_h
        self.panel_roi = tuple(int(v) for v in cfg.get("recipe.panel_roi", [700, 120, 1015, 660]))
        self.name_roi = tuple(int(v) for v in cfg.get("recipe.name_roi", [680, 225, 1040, 352]))
        self.panel_threshold = float(cfg.get("recipe.panel_threshold", 0.35))
        # 经典菜谱选择界面顶部橙黄色分类横幅，用来排除图鉴/物品详情等奶油色弹窗误判。
        self.classic_header_roi = tuple(
            int(v) for v in cfg.get("recipe.classic_header_roi", [0, 30, 920, 160])
        )
        self.classic_header_threshold = float(
            cfg.get("recipe.classic_header_threshold", 0.30)
        )
        # "探索菜肴"/食材选择界面：左侧米色食材面板 + 左上青色菜名横幅。
        self.cook_panel_roi = tuple(
            int(v) for v in cfg.get("recipe.cook_panel_roi", [80, 220, 560, 1100])
        )
        self.cook_header_roi = tuple(
            int(v) for v in cfg.get("recipe.cook_header_roi", [0, 0, 640, 130])
        )
        self.cook_name_roi = tuple(
            int(v) for v in cfg.get("recipe.cook_name_roi", [185, 55, 640, 115])
        )
        self.cook_panel_threshold = float(cfg.get("recipe.cook_panel_threshold", 0.35))
        self.cook_header_threshold = float(cfg.get("recipe.cook_header_threshold", 0.20))
        # 手机/平板菜单：左侧同样是米色大面板，但底部有一条深棕色圆角图标栏。
        # 只用来排除手机菜单，不影响任何正常烹饪界面。
        self.phone_dock_roi = tuple(
            int(v) for v in cfg.get("recipe.phone_dock_roi", [160, 900, 760, 1060])
        )
        self.phone_dock_threshold = float(cfg.get("recipe.phone_dock_threshold", 0.30))
        self.change_threshold = float(cfg.get("recipe.change_threshold", 3.0))
        self.match_threshold = float(cfg.get("recipe.match_threshold", 0.50))
        data_rel = str(cfg.get("recipe.data", "data/recipes.json"))
        self.data_path = cfg.template(data_rel)
        self.book = RecipeBook.load(self.data_path)
        self._ocr = None
        self._ocr_error = ""

    # -- geometry ---------------------------------------------------------
    def _scaled_roi(self, roi: tuple[int, int, int, int], frame: np.ndarray) -> tuple[int, int, int, int]:
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = roi
        sx = w / float(self._ref_w)
        sy = h / float(self._ref_h)
        return (
            max(0, min(w, int(round(x0 * sx)))),
            max(0, min(h, int(round(y0 * sy)))),
            max(0, min(w, int(round(x1 * sx)))),
            max(0, min(h, int(round(y1 * sy)))),
        )

    # -- cooking panel ----------------------------------------------------
    def panel_score(self, frame: np.ndarray) -> float:
        x0, y0, x1, y1 = self._scaled_roi(self.panel_roi, frame)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0.0
        roi = frame[y0:y1, x0:x1].astype(np.int16)
        b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        cream = (
            (r > 235)
            & (g > 225)
            & (b > 195)
            & (b < 245)
            & ((r - b) > 3)
            & ((r - b) < 50)
            & ((r - g) < 25)
        )
        return float(cream.mean())

    def is_cooking(self, frame: np.ndarray) -> bool:
        return self.detect_mode(frame) is not None

    def classic_header_score(self, frame: np.ndarray) -> float:
        """Orange/tan category banner at the top-left of the classic cooking screen."""
        x0, y0, x1, y1 = self._scaled_roi(self.classic_header_roi, frame)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0.0
        roi = frame[y0:y1, x0:x1].astype(np.int16)
        b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        orange = (
            (r > 150)
            & (g > 80)
            & (g < 210)
            & (b < 130)
            & ((r - b) > 50)
            & ((r - g) > 20)
        )
        return float(orange.mean())

    def cook_panel_score(self, frame: np.ndarray) -> float:
        """Beige ingredient-list panel on the left of the 探索菜肴 screen."""
        x0, y0, x1, y1 = self._scaled_roi(self.cook_panel_roi, frame)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0.0
        roi = frame[y0:y1, x0:x1].astype(np.int16)
        b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        beige = (
            (r > 225)
            & (g > 210)
            & (b > 170)
            & (b < 225)
            & ((r - b) > 15)
            & ((r - b) < 60)
            & ((r - g) < 25)
        )
        return float(beige.mean())

    def cook_header_score(self, frame: np.ndarray) -> float:
        """Turquoise dish-name banner at the top-left of the 探索菜肴 screen."""
        x0, y0, x1, y1 = self._scaled_roi(self.cook_header_roi, frame)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0.0
        roi = frame[y0:y1, x0:x1].astype(np.int16)
        b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        teal = (g > 150) & (b > 130) & (r < 140) & ((g - r) > 40)
        return float(teal.mean())

    def phone_dock_score(self, frame: np.ndarray) -> float:
        """Dark brown dock bar at the bottom of the in-game phone/tablet menu."""
        x0, y0, x1, y1 = self._scaled_roi(self.phone_dock_roi, frame)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0.0
        roi = frame[y0:y1, x0:x1].astype(np.int16)
        b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
        dock = (r < 110) & (g < 105) & (b < 100) & (r > g - 10) & (g > b - 10)
        return float(dock.mean())

    def detect_mode(self, frame: np.ndarray) -> str | None:
        """Return 'detail' (classic recipe panel), 'cook' (探索菜肴), or None."""
        try:
            # Check 探索菜肴 first: selecting an ingredient pops up a cream detail
            # card that also matches the classic cream-panel check, and must not
            # switch us away from the top-left dish banner.
            if (
                self.cook_panel_score(frame) >= self.cook_panel_threshold
                and self.cook_header_score(frame) >= self.cook_header_threshold
            ):
                # 手机菜单的米色面板 + 蓝天可能碰巧满足上面的条件，用底部深色
                # 图标栏单独排除；正常探索菜肴界面这里几乎为 0。
                if self.phone_dock_score(frame) >= self.phone_dock_threshold:
                    return None
                return "cook"
            if (
                self.panel_score(frame) >= self.panel_threshold
                and self.classic_header_score(frame) >= self.classic_header_threshold
            ):
                return "detail"
        except Exception:
            return None
        return None

    # -- dish name crop ---------------------------------------------------
    def _name_crop(self, frame: np.ndarray, mode: str = "detail") -> np.ndarray:
        roi = self.cook_name_roi if mode == "cook" else self.name_roi
        x0, y0, x1, y1 = self._scaled_roi(roi, frame)
        return frame[y0:y1, x0:x1]

    def name_signature(self, frame: np.ndarray, mode: str = "detail") -> np.ndarray:
        crop = self._name_crop(frame, mode)
        if crop.size == 0:
            return np.zeros((28, 90), dtype=np.float32)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (90, 28), interpolation=cv2.INTER_AREA)
        return small.astype(np.float32)

    @staticmethod
    def signature_diff(a: np.ndarray | None, b: np.ndarray | None) -> float:
        if a is None or b is None or a.shape != b.shape:
            return 999.0
        return float(np.mean(np.abs(a - b)))

    # -- OCR --------------------------------------------------------------
    def ensure_ocr(self):
        if self._ocr is not None:
            return self._ocr
        if self._ocr_error:
            raise RecipeError(self._ocr_error)
        try:
            from rapidocr_onnxruntime import RapidOCR

            self._ocr = RapidOCR(use_angle_cls=False, text_score=0.35)
            return self._ocr
        except Exception as exc:
            self._ocr_error = f"{type(exc).__name__}: {exc}"
            raise RecipeError(f"OCR 引擎不可用：{self._ocr_error}") from exc

    @staticmethod
    def _merge_fragments(results: list) -> tuple[str, float]:
        items = []
        for entry in results or []:
            if not entry or len(entry) < 3:
                continue
            box, text, score = entry[0], str(entry[1]).strip(), float(entry[2])
            if not text or score < 0.20:
                continue
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            items.append((min(ys), min(xs), text, score))
        items.sort(key=lambda it: (round(it[0] / 24.0), it[1]))
        combined = ""
        weighted = 0.0
        weight = 0.0
        for _, _, text, score in items:
            piece = text
            if combined and piece:
                # Overlapping detector boxes can repeat the shared edge characters.
                max_k = min(len(combined), len(piece))
                for k in range(max_k, 0, -1):
                    if combined.endswith(piece[:k]):
                        piece = piece[k:]
                        break
            combined += piece
            weighted += score * max(1, len(text))
            weight += max(1, len(text))
        return combined, (weighted / weight if weight else 0.0)

    def recognize(self, frame: np.ndarray, scale: float = 1.0, mode: str = "detail") -> tuple[str, float]:
        ocr = self.ensure_ocr()
        crop = self._name_crop(frame, mode)
        if crop.size == 0:
            return "", 0.0
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        if abs(scale - 1.0) > 1e-3:
            rgb = cv2.resize(
                rgb,
                None,
                fx=scale,
                fy=scale,
                interpolation=cv2.INTER_CUBIC,
            )
        try:
            results, _ = ocr(rgb, text_score=0.35)
        except Exception as exc:
            raise RecipeError(f"OCR 识别失败：{type(exc).__name__}: {exc}") from exc
        return self._merge_fragments(results or [])


class RecipeHintTask:
    """State machine driven by the recipe worker thread.

    Returns payloads for the overlay; only transitions produce queue traffic.
    """

    def __init__(self, cfg: Config, detector: RecipeDetector, log=None):
        self.cfg = cfg
        self.detector = detector
        self.log = log or (lambda _msg: None)
        self.hide_after = float(cfg.get("recipe.hide_after", 1.0))
        self._ocr_ready_logged = False
        self._ocr_error_logged = ""
        self._reset_state()

    def _reset_state(self) -> None:
        self.state = "hidden"  # hidden / loading / ok / unknown / error
        self.last_sig: np.ndarray | None = None
        self.pending_sig: np.ndarray | None = None
        self.last_recipe: Recipe | None = None
        self.retry = 0
        self.last_panel_at = 0.0
        self.was_cooking = False
        self.mode: str | None = None
        self.last_payload: dict[str, Any] | None = None

    def reset(self) -> dict[str, Any]:
        self._reset_state()
        return {"visible": False}

    def _payload(
        self,
        state: str,
        meta: dict[str, int],
        recipe: Recipe | None = None,
        message: str = "",
    ) -> dict[str, Any]:
        payload = {
            "visible": True,
            "state": state,
            "meta": meta,
            "recipe": recipe.to_dict() if recipe is not None else None,
            "message": message,
        }
        return payload

    @staticmethod
    def _meta_dict(meta) -> dict[str, int]:
        return {
            "x": int(meta.origin_x),
            "y": int(meta.origin_y),
            "w": int(meta.raw_width),
            "h": int(meta.raw_height),
        }

    def _hidden_payload(self) -> dict[str, Any]:
        payload = {"visible": False}
        self.last_payload = payload
        return payload

    def step(self, frame: np.ndarray, meta, now: float) -> dict[str, Any] | None:
        meta_dict = self._meta_dict(meta)
        try:
            mode = self.detector.detect_mode(frame)
        except Exception as exc:
            msg = f"界面检测异常：{type(exc).__name__}: {exc}"
            if self._ocr_error_logged != msg:
                self.log(msg)
                self._ocr_error_logged = msg
            self.state = "error"
            self.last_sig = None
            self.last_recipe = None
            return self._hidden_payload()

        if not mode:
            if self.was_cooking and now - self.last_panel_at >= self.hide_after:
                self.was_cooking = False
                self.state = "hidden"
                self.last_sig = None
                self.pending_sig = None
                self.last_recipe = None
                self.mode = None
                self.log("烹饪界面已关闭，隐藏菜谱提示。")
                return self._hidden_payload()
            return None

        self.last_panel_at = now
        entered = not self.was_cooking
        sig = self.detector.name_signature(frame, mode)
        if entered:
            self.was_cooking = True
            self.state = "loading"
            self.last_sig = None
            self.pending_sig = None
            self.last_recipe = None
            self.retry = 0
            self.mode = mode
            self.log("检测到烹饪界面，正在识别菜名…")
        else:
            mode_changed = self.mode != mode
            self.mode = mode

            if self.state == "ok" and self.last_sig is not None:
                diff = self.detector.signature_diff(sig, self.last_sig)
                if not mode_changed and diff <= self.detector.change_threshold:
                    payload = self._payload("ok", meta_dict, recipe=self.last_recipe)
                    self.last_payload = payload
                    return payload
                # Dish or cooking screen changed: recognize first, update/hide later.
                self.state = "loading"
                self.last_sig = None
                self.retry = 0

            elif self.state == "unknown" and self.last_sig is not None:
                diff = self.detector.signature_diff(sig, self.last_sig)
                if not mode_changed and diff <= self.detector.change_threshold:
                    # Same unrecognized name: stay silent (no popup) and don't re-OCR.
                    return None
                self.state = "loading"
                self.last_sig = None
                self.retry = 0

            elif self.state == "error":
                # Retry OCR on a later scan, still without showing any popup.
                self.state = "loading"
                self.last_sig = None
                self.retry = 0

        # Run OCR before deciding whether to show anything. No loading popup:
        # the card is emitted only after a recipe name is matched.
        self.pending_sig = sig
        error_exc: Exception | None = None
        raw_text = ""
        ocr_score = 0.0
        recipe: Recipe | None = None
        match_score = 0.0
        normalized = ""
        accepted = False
        for attempt in range(2):
            try:
                if not self._ocr_ready_logged:
                    self.ensure_ocr_with_log()
                raw_text, ocr_score = self.detector.recognize(
                    frame, scale=1.0 if attempt == 0 else 1.35, mode=mode
                )
            except Exception as exc:
                error_exc = exc
                break
            recipe, match_score, normalized = self.detector.book.match(raw_text)
            accepted = bool(
                recipe is not None
                and match_score >= self.detector.match_threshold
                and len(normalized) >= 2
            )
            if accepted:
                break

        if error_exc is not None:
            msg = f"OCR 不可用：{error_exc}"
            if self._ocr_error_logged != msg:
                self.log(msg)
                self._ocr_error_logged = msg
            self.state = "error"
            self.last_sig = None
            self.last_recipe = None
            return self._hidden_payload()

        if accepted and recipe is not None:
            self.state = "ok"
            self.last_sig = self.pending_sig
            self.last_recipe = recipe
            self.retry = 0
            self.log(
                f"识别到菜名：{recipe.name}（OCR：{raw_text or '空'}，"
                f"OCR分 {ocr_score:.2f}，匹配分 {match_score:.2f}）"
            )
            payload = self._payload("ok", meta_dict, recipe=recipe)
            self.last_payload = payload
            return payload

        self.state = "unknown"
        self.last_sig = self.pending_sig
        self.last_recipe = None
        best_name = recipe.name if recipe is not None else "无"
        self.log(
            f"菜名识别失败：OCR：{raw_text or '空'}（OCR分 {ocr_score:.2f}），"
            f"最高候选 {best_name}（匹配分 {match_score:.2f}）"
        )
        # No match: do not pop up (and hide any old card from a previous dish).
        return self._hidden_payload()

    def ensure_ocr_with_log(self) -> None:
        self.detector.ensure_ocr()
        self._ocr_ready_logged = True
        self.log("OCR 引擎已就绪。")