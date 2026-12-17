"""Detector for the '拾取' pickup button."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .config import Config


@dataclass
class PickupHit:
    x: int
    y: int
    w: int
    h: int
    score: float


class PickupDetector:
    def __init__(self, cfg: Config):
        data = np.fromfile(str(cfg.template(cfg.get("pickup.template"))), dtype=np.uint8)
        rgba = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
        if rgba is None:
            raise FileNotFoundError(cfg.get("pickup.template"))
        self.template = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_BGR2GRAY)
        self.mask = rgba[:, :, 3]
        self.threshold = float(cfg.get("pickup.threshold", 0.99))
        self.scales = [float(s) for s in cfg.get("pickup.scales", [0.75])]

    def detect(self, frame: np.ndarray) -> PickupHit | None:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        best: tuple[float, int, int, int, int] | None = None
        for scale in self.scales:
            tw = max(12, int(round(self.template.shape[1] * scale)))
            th = max(12, int(round(self.template.shape[0] * scale)))
            if tw >= gray.shape[1] or th >= gray.shape[0]:
                continue
            tpl = cv2.resize(self.template, (tw, th), interpolation=cv2.INTER_AREA)
            mask = cv2.resize(self.mask, (tw, th), interpolation=cv2.INTER_NEAREST)
            result = cv2.matchTemplate(gray, tpl, cv2.TM_CCOEFF_NORMED, mask=mask)
            result = np.nan_to_num(result, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            if best is None or max_val > best[0]:
                best = (float(max_val), max_loc[0], max_loc[1], tw, th)
        if best is None or best[0] < self.threshold:
            return None
        score, x, y, w, h = best
        return PickupHit(x, y, w, h, score)
