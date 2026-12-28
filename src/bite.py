"""Bite-icon template detector."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .config import Config


def imread_unicode(path: str | Path) -> np.ndarray:
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise FileNotFoundError(path)
    return img


@dataclass
class Bite:
    x: int
    y: int
    w: int
    h: int
    score: float


class BiteDetector:
    def __init__(self, cfg: Config):
        raw = imread_unicode(cfg.template(cfg.get("bite.template")))
        if raw.ndim == 3 and raw.shape[2] == 4:
            self.template = raw[:, :, :3]
            self.mask: np.ndarray | None = raw[:, :, 3]
        else:
            self.template = raw if raw.ndim == 3 else cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
            self.mask = None
        self.threshold = float(cfg.get("bite.threshold", 0.72))
        self.scales = [float(s) for s in cfg.get("bite.scales", [0.75])]

    def detect(self, frame: np.ndarray) -> Bite | None:
        target_w = 960
        factor = target_w / frame.shape[1]
        small = cv2.resize(
            frame, (target_w, int(round(frame.shape[0] * factor))), interpolation=cv2.INTER_AREA
        )
        best: tuple[float, tuple[int, int], int, int] | None = None
        for scale in self.scales:
            tpl = cv2.resize(self.template, None, fx=scale * factor, fy=scale * factor)
            if tpl.shape[0] >= small.shape[0] or tpl.shape[1] >= small.shape[1]:
                continue
            if self.mask is None:
                result = cv2.matchTemplate(small, tpl, cv2.TM_CCOEFF_NORMED)
            else:
                mask = cv2.resize(
                    self.mask, (tpl.shape[1], tpl.shape[0]), interpolation=cv2.INTER_NEAREST
                )
                result = cv2.matchTemplate(small, tpl, cv2.TM_CCOEFF_NORMED, mask=mask)
                result = np.nan_to_num(result, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            if best is None or max_val > best[0]:
                best = (float(max_val), max_loc, tpl.shape[1], tpl.shape[0])
        if best is None or best[0] < self.threshold:
            return None
        score, (x, y), tw, th = best
        inv = 1.0 / factor
        return Bite(
            int(round(x * inv)),
            int(round(y * inv)),
            int(round(tw * inv)),
            int(round(th * inv)),
            score,
        )
