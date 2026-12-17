"""Shared pin detection + center-glyph matching for clickable icons.

The shell and butterfly icons share the same yellow pin outline.  Matching the
whole icon therefore compares mostly the shared outline and confuses shell with
butterfly.  This module first finds pin candidates, then compares only the dark
central glyph with the cleaned glyph templates.  The best matching template is
accepted by threshold alone (no top1/top2 margin), so each icon is still
identified as shell or butterfly for its own switch.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .config import Config


@dataclass
class IconHit:
    name: str
    x: int
    y: int
    w: int
    h: int
    score: float       # best glyph score
    pin_score: float


def imread_unicode(path: str | Path, flags=cv2.IMREAD_COLOR):
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, flags)
    if img is None:
        raise FileNotFoundError(path)
    return img


def glyph_mask(bgr: np.ndarray) -> np.ndarray | None:
    """Extract the dark brown glyph inside the yellow bubble."""
    h, w = bgr.shape[:2]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    brown = cv2.inRange(hsv, (5, 30, 20), (40, 255, 190))
    # Ignore brown-ish pixels at the border (game background).
    keep = np.zeros_like(brown)
    cv2.circle(keep, (w // 2, h // 2), int(min(h, w) * 0.40), 255, -1)
    brown = cv2.bitwise_and(brown, keep)
    brown = cv2.morphologyEx(brown, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(brown, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 25:
        return None
    mask = np.zeros_like(brown)
    cv2.drawContours(mask, [contour], -1, 255, -1)
    x, y, bw, bh = cv2.boundingRect(contour)
    glyph = mask[y : y + bh, x : x + bw]
    side = max(bw, bh)
    square = np.zeros((side, side), np.uint8)
    ox, oy = (side - bw) // 2, (side - bh) // 2
    square[oy : oy + bh, ox : ox + bw] = glyph
    return cv2.resize(square, (64, 64), interpolation=cv2.INTER_NEAREST)


class IconRecognizer:
    def __init__(self, cfg: Config):
        self.conf_threshold = float(cfg.get("glyph.threshold", 0.80))
        self.pin_threshold = float(cfg.get("pin.threshold", 0.55))
        self.scales = [float(s) for s in cfg.get("pin.scales", [0.65, 0.75, 0.85, 0.95])]
        self.top_k = int(cfg.get("pin.top_k", 6))

        self.templates: list[tuple[str, np.ndarray]] = []
        for name, rel in (
            ("gather", cfg.get("glyph.gather_template", "templates/clean/gather_clean.png")),
            ("bug", cfg.get("glyph.bug_template", "templates/clean/bug_clean.png")),
        ):
            rgba = imread_unicode(cfg.template(rel), cv2.IMREAD_UNCHANGED)
            glyph = glyph_mask(rgba[:, :, :3])
            if glyph is not None:
                self.templates.append((name, glyph))

        pin_rgba = imread_unicode(
            cfg.template(cfg.get("pin.template", "templates/clean/gather_clean.png")),
            cv2.IMREAD_UNCHANGED,
        )
        self.pin_gray = cv2.cvtColor(pin_rgba[:, :, :3], cv2.COLOR_BGR2GRAY)
        self.pin_mask = pin_rgba[:, :, 3]

    def _pin_candidates(self, frame: np.ndarray) -> list[tuple[float, int, int, int, int]]:
        factor = 960.0 / frame.shape[1]
        small = cv2.resize(
            frame, (960, int(round(frame.shape[0] * factor))), interpolation=cv2.INTER_AREA
        )
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        found: list[tuple[float, int, int, int, int]] = []
        for scale in self.scales:
            tw = max(12, int(round(self.pin_gray.shape[1] * scale * factor)))
            th = max(12, int(round(self.pin_gray.shape[0] * scale * factor)))
            if tw >= gray.shape[1] or th >= gray.shape[0]:
                continue
            tpl = cv2.resize(self.pin_gray, (tw, th), interpolation=cv2.INTER_AREA)
            mask = cv2.resize(self.pin_mask, (tw, th), interpolation=cv2.INTER_NEAREST)
            try:
                result = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED, mask=mask)
            except cv2.error:
                continue
            result = np.nan_to_num(result, nan=-1.0, posinf=-1.0, neginf=-1.0)
            work = result.copy()
            for _ in range(self.top_k):
                _, max_val, _, max_loc = cv2.minMaxLoc(work)
                if max_val < self.pin_threshold:
                    break
                x, y = max_loc
                found.append((float(max_val), x, y, tw, th))
                # suppress this icon and its immediate neighbours
                cv2.rectangle(
                    work,
                    (max(0, x - tw // 2), max(0, y - th // 2)),
                    (min(work.shape[1] - 1, x + tw * 3 // 2), min(work.shape[0] - 1, y + th * 3 // 2)),
                    -1,
                    -1,
                )
        # Greedy NMS across scales.
        found.sort(key=lambda item: item[0], reverse=True)
        picked: list[tuple[float, int, int, int, int]] = []
        for item in found:
            _, x, y, w, h = item
            cx, cy = x + w / 2, y + h / 2
            if any(abs(cx - (px + pw / 2)) < 30 and abs(cy - (py + ph / 2)) < 30 for _, px, py, pw, ph in picked):
                continue
            picked.append(item)
            if len(picked) >= self.top_k:
                break
        inv = 1.0 / factor
        return [
            (s, int(round(x * inv)), int(round(y * inv)), int(round(w * inv)), int(round(h * inv)))
            for s, x, y, w, h in picked
        ]

    def match_glyph(
        self, frame: np.ndarray, box: tuple[int, int, int, int]
    ) -> tuple[str, float] | None:
        x, y, w, h = box
        pad = 4
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(frame.shape[1], x + w + pad), min(frame.shape[0], y + h + pad)
        crop = frame[y0:y1, x0:x1]
        glyph = glyph_mask(crop)
        if glyph is None:
            return None
        best_score, best_name = -1.0, ""
        for name, template in self.templates:
            result = cv2.matchTemplate(glyph, template, cv2.TM_CCOEFF_NORMED)
            score = float(np.nan_to_num(result, nan=-1.0).max())
            if score > best_score:
                best_score, best_name = score, name
        if best_score < self.conf_threshold:
            return None
        return best_name, best_score

    def detect(self, frame: np.ndarray) -> list[IconHit]:
        hits: list[IconHit] = []
        for pin_score, x, y, w, h in self._pin_candidates(frame):
            matched = self.match_glyph(frame, (x, y, w, h))
            if matched is None:
                continue
            name, score = matched
            hits.append(IconHit(name, x, y, w, h, score, pin_score))
        hits.sort(key=lambda hit: (hit.score, hit.pin_score), reverse=True)
        return hits