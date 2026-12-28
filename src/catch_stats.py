"""Catch statistics: detect fish toast, OCR fish name, persist counts."""
from __future__ import annotations

import json
import re
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from .config import ROOT, Config

CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
RARITY_ORDER = ("普通（白）", "珍稀（紫）", "特等（金）")
CATEGORY_ORDER = ("fish", "coast", "insect")
CATEGORY_LABELS = {
    "fish": "渔获统计",
    "coast": "赶海统计",
    "insect": "捉虫统计",
}
CATEGORY_ENCYCLOPEDIA_LABELS = {
    "fish": "鱼类图鉴",
    "coast": "海岸生物图鉴",
    "insect": "昆虫图鉴",
}
CATEGORY_UNKNOWN_NAMES = {
    "fish": "未识别鱼种",
    "coast": "未识别海岸生物",
    "insect": "未识别昆虫",
}


class CatchError(RuntimeError):
    pass


def _normalize_rarity(value: Any) -> str:
    """Normalize rarity labels from the workbook to the canonical three values."""
    text = re.sub(r"\s+", "", str(value or "")).replace("(", "（").replace(")", "）")
    if not text:
        return ""
    for canonical in RARITY_ORDER:
        short = canonical.split("（", 1)[0]
        if text == canonical or text == short or text.startswith(short):
            return canonical
    return ""


# OCR 常见误识别（来自实际游戏鱼获气泡测试）；先按别名纠正，再做模糊匹配。
ALIASES = {
    "彩虹": "彩虹鱥",
    "彩虹戴": "彩虹鱥",
    "彩石劈皱": "彩石鳑鲏",
    "彩石旁皱": "彩石鳑鲏",
    "彩石劈": "彩石鳑鲏",
    "石劈皱": "彩石鳑鲏",
    "石旁皱": "彩石鳑鲏",
    "婴鳟": "樱鳟",
    "鱼秋": "花鳅",
    "花秋": "花鳅",
    "食纹鱼": "食蚊鱼",
    "食蚊": "食蚊鱼",
    "罗飞鱼": "罗非鱼",
    "罗非": "罗非鱼",
    "草鱼": "草鱼",
}


def clean_ocr_text(text: Any) -> str:
    raw = re.sub(r"\s+", "", str(text or ""))
    parts = CJK_RE.findall(raw)
    return "".join(parts)


def _parse_roi(value: Any, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    try:
        if isinstance(value, (list, tuple)) and len(value) == 4:
            x0, y0, x1, y1 = (int(round(float(v))) for v in value)
            if x1 > x0 and y1 > y0:
                return x0, y0, x1, y1
    except Exception:
        pass
    return default


def _resolve_under_root(value: Any, default: str) -> Path:
    path = Path(str(value or default))
    return path if path.is_absolute() else ROOT / path


def load_encyclopedia(
    path: Path, encyclopedia_label: str = "图鉴"
) -> tuple[list[str], dict[str, str], list[dict[str, str]]]:
    """Load creature names and rarities from an encyclopedia file."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        raise CatchError(f"读取{encyclopedia_label}失败：{path}（{exc}）") from exc

    if isinstance(raw, dict):
        raw_entries = (
            raw.get("fish")
            or raw.get("entries")
            or raw.get("creatures")
            or raw.get("names")
            or []
        )
    elif isinstance(raw, list):
        raw_entries = raw
    else:
        raw_entries = []

    names: list[str] = []
    rarities: dict[str, str] = {}
    entries: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw_entries:
        if isinstance(item, dict):
            name = clean_ocr_text(
                item.get("name") or item.get("fish") or item.get("fish_name") or ""
            )
            rarity = _normalize_rarity(item.get("rarity") or item.get("quality") or "")
        else:
            name = clean_ocr_text(item)
            rarity = ""
        if not name or name in seen:
            continue
        seen.add(name)
        names.append(name)
        entries.append({"name": name, "rarity": rarity})
        if rarity:
            rarities[name] = rarity

    if not names:
        raise CatchError(f"{encyclopedia_label}为空或格式错误：{path}")
    return names, rarities, entries


def load_fish_reference(path: Path) -> tuple[list[str], dict[str, str], list[dict[str, str]]]:
    """Backward-compatible wrapper for loading the fish encyclopedia."""
    return load_encyclopedia(path, "鱼类图鉴")


class FishNameMatcher:
    """Match noisy OCR fish names against the full fish encyclopedia."""

    def __init__(
        self,
        names: list[str],
        aliases: dict[str, str] | None = None,
        rarities: dict[str, str] | None = None,
    ):
        cleaned: list[str] = []
        for item in names:
            name = clean_ocr_text(item)
            if name and name not in cleaned:
                cleaned.append(name)
        self.names = cleaned
        self._name_set = set(cleaned)
        self._by_length = sorted(cleaned, key=len, reverse=True)
        self.rarities: dict[str, str] = {}
        for raw, rarity in (rarities or {}).items():
            name = clean_ocr_text(raw)
            rarity_norm = _normalize_rarity(rarity)
            if name and rarity_norm:
                self.rarities[name] = rarity_norm
        self.aliases = {}
        for raw, target in (aliases or {}).items():
            raw_c = clean_ocr_text(raw)
            target_c = clean_ocr_text(target)
            if raw_c and target_c:
                self.aliases[raw_c] = target_c

    def is_known(self, name: str | None) -> bool:
        return bool(name) and clean_ocr_text(name) in self._name_set

    def rarity_of(self, name: str | None) -> str:
        if not name:
            return ""
        return self.rarities.get(clean_ocr_text(name), "")

    def match(self, raw: str, threshold: float = 0.55) -> tuple[str | None, float, bool]:
        cleaned = clean_ocr_text(raw)
        if not cleaned:
            return None, 0.0, False
        if cleaned in self.aliases:
            return self.aliases[cleaned], 1.0, True
        if cleaned in self._name_set:
            return cleaned, 1.0, True
        # OCR 偶尔会多识别一两个字：优先找完整包含的鱼名（最长优先）。
        for name in self._by_length:
            if len(name) >= 2 and name in cleaned:
                return name, 0.98, True
        # OCR 漏掉开头/结尾一个字：例如「虎鱼」→「水虎鱼」、「暗纹东方」→「暗纹东方鲀」。
        for name in self._by_length:
            if (
                len(cleaned) >= 2
                and cleaned in name
                and len(name) - len(cleaned) <= 1
            ):
                return name, 0.90, True
        # 两字残词只接受上面的包含匹配，避免把图鉴外鱼名（如「金鱼」）误判成近似鱼种。
        if len(cleaned) < 3:
            return cleaned, 0.0, False

        best_name = ""
        best_score = 0.0
        for name in self.names:
            if abs(len(cleaned) - len(name)) > 1:
                continue
            ratio = SequenceMatcher(None, cleaned, name).ratio()
            common = len(set(cleaned) & set(name))
            coverage = common / max(1, len(name))
            score = max(ratio, 0.55 * ratio + 0.45 * coverage)
            if cleaned[0] == name[0]:
                score += 0.05
            if cleaned[-1] == name[-1]:
                score += 0.07
            if score > best_score:
                best_score = score
                best_name = name
        if best_name and best_score >= threshold:
            return best_name, round(best_score, 3), True
        # 没匹配到词典时按 OCR 原文记账（至少 2 个汉字，避免单字噪声）。
        if len(cleaned) >= 2:
            return cleaned, round(best_score, 3), False
        return None, round(best_score, 3), False


class CatchDetector:
    """Template-match the toast badge and OCR the creature name text."""

    def __init__(self, cfg: Config, category: str = "fish"):
        self.cfg = cfg
        self.category = category if category in CATEGORY_ORDER else "fish"
        self.label = CATEGORY_LABELS.get(self.category, "渔获统计")
        self.encyclopedia_label = CATEGORY_ENCYCLOPEDIA_LABELS.get(
            self.category, "图鉴"
        )
        raw_category_cfg = cfg.get(f"catch.categories.{self.category}", {})
        category_cfg = raw_category_cfg if isinstance(raw_category_cfg, dict) else {}
        label_value = str(category_cfg.get("label") or self.label).strip()
        if label_value:
            self.label = label_value

        template_value = str(
            category_cfg.get("template")
            or cfg.get("catch.template", "templates/catch/catch_badge.png")
        )
        self.template_path = cfg.template(template_value)
        try:
            raw_bytes = np.fromfile(str(self.template_path), dtype=np.uint8)
            template = (
                cv2.imdecode(raw_bytes, cv2.IMREAD_GRAYSCALE)
                if raw_bytes.size
                else None
            )
        except Exception:
            template = None
        if template is None:
            raise CatchError(f"找不到{self.label}提示模板：{self.template_path}")
        self.template = template

        if category_cfg.get("encyclopedia"):
            encyclopedia_value = str(category_cfg.get("encyclopedia"))
        elif self.category == "fish":
            encyclopedia_value = str(
                cfg.get("catch.fish_encyclopedia", "data/fish_encyclopedia.json")
            )
        else:
            encyclopedia_value = f"data/{self.category}_encyclopedia.json"
        encyclopedia_path = _resolve_under_root(encyclopedia_value, encyclopedia_value)
        if not encyclopedia_path.exists():
            raise CatchError(f"找不到{self.encyclopedia_label}文件：{encyclopedia_path}")
        names, rarities, entries = load_encyclopedia(
            encyclopedia_path, self.encyclopedia_label
        )
        self.encyclopedia_path = encyclopedia_path
        self.fish_entries = entries
        self.rarity_by_name = rarities
        aliases = ALIASES if self.category == "fish" else {}
        self.matcher = FishNameMatcher(names, aliases, rarities)

        badge_default = (10, 620, 180, 750)
        text_default = (115, 660, 380, 730)
        self.badge_roi = _parse_roi(
            category_cfg.get("badge_roi")
            if category_cfg.get("badge_roi") is not None
            else cfg.get("catch.badge_roi", list(badge_default)),
            badge_default,
        )
        self.text_roi = _parse_roi(
            category_cfg.get("text_roi")
            if category_cfg.get("text_roi") is not None
            else cfg.get("catch.text_roi", list(text_default)),
            text_default,
        )
        self.threshold = float(cfg.get("catch.match_threshold", 0.52))
        self.name_threshold = float(cfg.get("catch.name_match_threshold", 0.55))
        self.ocr_scale = float(cfg.get("catch.ocr_scale", 3.0))
        self._ocr = None
        self._ocr_error = ""
        self._ocr_lock = threading.Lock()

    @staticmethod
    def _clamp_roi(
        frame: np.ndarray, roi: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int] | None:
        h, w = frame.shape[:2]
        x0, y0, x1, y1 = roi
        x0 = max(0, min(w - 1, x0))
        y0 = max(0, min(h - 1, y0))
        x1 = max(x0 + 1, min(w, x1))
        y1 = max(y0 + 1, min(h, y1))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return None
        return x0, y0, x1, y1

    def badge_score(self, frame: np.ndarray) -> float:
        if frame is None or getattr(frame, "size", 0) == 0:
            return 0.0
        roi = self._clamp_roi(frame, self.badge_roi)
        if roi is None:
            return 0.0
        x0, y0, x1, y1 = roi
        crop = frame[y0:y1, x0:x1]
        if crop.shape[0] < self.template.shape[0] or crop.shape[1] < self.template.shape[1]:
            return 0.0
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        result = cv2.matchTemplate(gray, self.template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, _ = cv2.minMaxLoc(result)
        return float(max_val)

    def _ensure_ocr(self):
        if self._ocr is not None:
            return self._ocr
        if self._ocr_error:
            raise CatchError(self._ocr_error)
        with self._ocr_lock:
            if self._ocr is not None:
                return self._ocr
            if self._ocr_error:
                raise CatchError(self._ocr_error)
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._ocr = RapidOCR(use_angle_cls=False, text_score=0.2)
                return self._ocr
            except Exception as exc:
                self._ocr_error = f"{type(exc).__name__}: {exc}"
                raise CatchError(f"OCR 引擎不可用：{self._ocr_error}") from exc

    def recognize(self, frame: np.ndarray) -> tuple[str, float]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return "", 0.0
        roi = self._clamp_roi(frame, self.text_roi)
        if roi is None:
            return "", 0.0
        x0, y0, x1, y1 = roi
        crop = frame[y0:y1, x0:x1]
        if crop.size == 0:
            return "", 0.0
        rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        if self.ocr_scale and abs(self.ocr_scale - 1.0) > 0.01:
            rgb = cv2.resize(
                rgb,
                None,
                fx=self.ocr_scale,
                fy=self.ocr_scale,
                interpolation=cv2.INTER_CUBIC,
            )
        try:
            ocr = self._ensure_ocr()
            results, _ = ocr(rgb, text_score=0.2)
        except CatchError:
            raise
        except Exception as exc:
            raise CatchError(f"OCR 识别失败：{type(exc).__name__}: {exc}") from exc

        items: list[tuple[float, str, float]] = []
        for item in results or []:
            try:
                box, text, score = item[0], item[1], float(item[2])
            except Exception:
                continue
            cleaned = clean_ocr_text(text)
            if not cleaned:
                continue
            x = 0.0
            try:
                x = min(float(point[0]) for point in box)
            except Exception:
                pass
            items.append((x, cleaned, score))
        items.sort(key=lambda it: it[0])
        combined = "".join(it[1] for it in items)
        weight = sum(max(1, len(it[1])) for it in items)
        ocr_score = (
            sum(it[2] * max(1, len(it[1])) for it in items) / weight if weight else 0.0
        )
        return combined, float(ocr_score)

    def match_name(self, raw: str) -> tuple[str | None, float, bool]:
        return self.matcher.match(raw, self.name_threshold)


class CatchMonitor:
    """State machine turning a 0.8-second toast into one catch event."""

    def __init__(
        self,
        detector: CatchDetector,
        cfg: Config,
        log: Callable[[str], None] | None = None,
    ):
        self.detector = detector
        self.log = log or (lambda message: None)
        self.confirm_seconds = float(cfg.get("catch.confirm_seconds", 0.15))
        self.max_duration = float(cfg.get("catch.max_toast_seconds", 1.6))
        self.max_attempts = max(1, int(cfg.get("catch.max_ocr_attempts", 4)))
        self.strong_match_score = float(cfg.get("catch.strong_match_score", 0.80))
        self._last_ocr_error_t = -999.0
        self._active = False
        self._committed = False
        self._first_t = 0.0
        self._last_seen_t = 0.0
        self._attempts: list[dict[str, Any]] = []
        self.last_badge_score = 0.0

    def reset(self) -> None:
        self._active = False
        self._committed = False
        self._first_t = 0.0
        self._last_seen_t = 0.0
        self._attempts = []

    @staticmethod
    def _pick_best_from(attempts: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not attempts:
            return None
        matched = [a for a in attempts if a["matched"]]
        if matched:
            return max(matched, key=lambda a: (a["match_score"], a["ocr_score"]))
        candidates = [
            a
            for a in attempts
            if len(a["name"]) >= 2 and a["ocr_score"] >= 0.25 and a["raw"] != ""
        ]
        if candidates:
            return max(candidates, key=lambda a: (len(a["name"]), a["ocr_score"]))
        return None

    def _commit(self, attempt: dict[str, Any], now: float) -> dict[str, Any]:
        self._committed = True
        name = attempt["name"]
        known = self.detector.matcher.is_known(name)
        return {
            "name": name,
            "raw": attempt["raw"],
            "matched": bool(attempt["matched"]),
            "known": known,
            "rarity": self.detector.matcher.rarity_of(name) if known else "",
            "match_score": float(attempt["match_score"]),
            "ocr_score": float(attempt["ocr_score"]),
            "at": now,
        }

    def step(self, frame: np.ndarray, now: float) -> dict[str, Any] | None:
        score = self.detector.badge_score(frame)
        self.last_badge_score = score
        present = score >= self.detector.threshold

        if not present:
            if not self._active:
                return None
            attempts = self._attempts
            committed = self._committed
            seen_long_enough = (self._last_seen_t - self._first_t) >= self.confirm_seconds
            self._active = False
            self._committed = False
            self._attempts = []
            self._first_t = 0.0
            self._last_seen_t = 0.0
            if committed or not seen_long_enough:
                return None
            best = self._pick_best_from(attempts)
            if best is None:
                return None
            return self._commit(best, now)

        if not self._active:
            self._active = True
            self._committed = False
            self._first_t = now
            self._attempts = []
        self._last_seen_t = now

        # 同一次提示未消失前不重复提交；提示消失后自动复位，下一次提示可立即记录。
        if self._committed:
            return None

        if len(self._attempts) < self.max_attempts:
            try:
                raw, ocr_score = self.detector.recognize(frame)
            except CatchError as exc:
                raw, ocr_score = "", 0.0
                if now - self._last_ocr_error_t >= 10.0:
                    self._last_ocr_error_t = now
                    self.log(f"{self.detector.label} OCR 失败：{exc}")
            if raw:
                name, match_score, matched = self.detector.match_name(raw)
                if name:
                    attempt = {
                        "name": name,
                        "raw": raw,
                        "matched": matched,
                        "match_score": match_score,
                        "ocr_score": ocr_score,
                    }
                    self._attempts.append(attempt)
                    if (
                        matched
                        and match_score >= self.strong_match_score
                        and ocr_score >= 0.25
                    ):
                        return self._commit(attempt, now)

        if now - self._first_t >= self.max_duration:
            if (now - self._first_t) >= self.confirm_seconds:
                best = self._pick_best_from(self._attempts)
                if best is not None:
                    return self._commit(best, now)
            self._committed = True
        return None


class CatchStatsStore:
    """Thread-safe persistent catch statistics with today/session/rarity views."""

    def __init__(
        self,
        path: Path,
        log: Callable[[str], None] | None = None,
        rarity_by_name: dict[str, str] | None = None,
        label: str = "渔获统计",
        unknown_name: str = "未识别物种",
    ):
        self.path = Path(path)
        self.label = str(label or "渔获统计")
        self.unknown_name = str(unknown_name or "未识别物种")
        self.log = log or (lambda message: None)
        self.rarity_by_name: dict[str, str] = {}
        for raw_name, rarity in (rarity_by_name or {}).items():
            name = clean_ocr_text(raw_name)
            rarity_norm = _normalize_rarity(rarity)
            if name and rarity_norm:
                self.rarity_by_name[name] = rarity_norm
        self._lock = threading.RLock()
        self._session_total = 0
        self._session_by_fish: dict[str, int] = {}
        self._session_started = time.time()
        self._save_error_logged = False
        self._data = self._load()

    @staticmethod
    def _empty_data() -> dict[str, Any]:
        return {
            "version": 1,
            "total": 0,
            "by_fish": {},
            "days": {},
            "recent": [],
        }

    def _normalize(self, raw: Any) -> dict[str, Any]:
        data = self._empty_data()
        if not isinstance(raw, dict):
            return data
        try:
            data["total"] = max(0, int(raw.get("total", 0)))
        except Exception:
            data["total"] = 0
        by_fish = raw.get("by_fish")
        if isinstance(by_fish, dict):
            clean: dict[str, int] = {}
            for name, count in by_fish.items():
                try:
                    value = int(count)
                except Exception:
                    continue
                if value > 0:
                    clean[str(name)] = value
            data["by_fish"] = clean
            if data["total"] == 0 and clean:
                data["total"] = sum(clean.values())
        days = raw.get("days")
        if isinstance(days, dict):
            clean_days: dict[str, dict[str, Any]] = {}
            for day, payload in days.items():
                if not isinstance(payload, dict):
                    continue
                d_by = payload.get("by_fish")
                d_clean: dict[str, int] = {}
                if isinstance(d_by, dict):
                    for name, count in d_by.items():
                        try:
                            value = int(count)
                        except Exception:
                            continue
                        if value > 0:
                            d_clean[str(name)] = value
                try:
                    d_total = max(0, int(payload.get("total", sum(d_clean.values()))))
                except Exception:
                    d_total = sum(d_clean.values())
                clean_days[str(day)] = {"total": d_total, "by_fish": d_clean}
            data["days"] = clean_days
        recent = raw.get("recent")
        if isinstance(recent, list):
            clean_recent: list[dict[str, str]] = []
            for item in recent[-100:]:
                if isinstance(item, dict) and item.get("name"):
                    clean_recent.append(
                        {"time": str(item.get("time", "")), "name": str(item["name"])}
                    )
            data["recent"] = clean_recent
        return data

    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return self._normalize(raw)
        except FileNotFoundError:
            return self._empty_data()
        except Exception as exc:
            self.log(f"读取{self.label}文件失败，使用空统计：{exc}")
            return self._empty_data()

    def _save_locked(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self.path)
            self._save_error_logged = False
        except Exception as exc:
            if not self._save_error_logged:
                self._save_error_logged = True
                self.log(f"保存{self.label}失败：{exc}")

    def reset_session(self) -> None:
        with self._lock:
            self._session_total = 0
            self._session_by_fish = {}
            self._session_started = time.time()

    def add(self, name: str, now: float | None = None) -> dict[str, Any]:
        name = str(name or "").strip() or self.unknown_name
        ts = time.time() if now is None else float(now)
        with self._lock:
            self._data["total"] = int(self._data.get("total", 0)) + 1
            by_fish = self._data.setdefault("by_fish", {})
            by_fish[name] = int(by_fish.get(name, 0)) + 1

            day = time.strftime("%Y-%m-%d", time.localtime(ts))
            days = self._data.setdefault("days", {})
            day_payload = days.get(day)
            if not isinstance(day_payload, dict):
                day_payload = {"total": 0, "by_fish": {}}
                days[day] = day_payload
            day_payload["total"] = int(day_payload.get("total", 0)) + 1
            day_by = day_payload.setdefault("by_fish", {})
            day_by[name] = int(day_by.get(name, 0)) + 1

            recent = self._data.setdefault("recent", [])
            recent.append(
                {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)), "name": name}
            )
            self._data["recent"] = recent[-100:]

            self._session_total += 1
            self._session_by_fish[name] = self._session_by_fish.get(name, 0) + 1
            self._save_locked()
            return self._snapshot_locked(ts)

    def clear(self) -> None:
        with self._lock:
            self._data = self._empty_data()
            self._session_total = 0
            self._session_by_fish = {}
            self._session_started = time.time()
            self._save_locked()

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        with self._lock:
            return self._snapshot_locked(time.time() if now is None else float(now))

    def _summarize_counts(
        self, rows: list[tuple[str, int]]
    ) -> tuple[dict[str, int], list[dict[str, Any]], list[dict[str, Any]]]:
        by_rarity = {rarity: 0 for rarity in RARITY_ORDER}
        known: list[dict[str, Any]] = []
        unknown: list[dict[str, Any]] = []
        for name, count in rows:
            if count <= 0:
                continue
            rarity = self.rarity_by_name.get(name, "")
            if rarity:
                by_rarity[rarity] += count
                known.append({"name": name, "count": count, "rarity": rarity})
            else:
                unknown.append({"name": name, "count": count})
        return by_rarity, known, unknown

    def _snapshot_locked(self, ts: float) -> dict[str, Any]:
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        days = self._data.get("days", {})
        day_payload = days.get(day) if isinstance(days, dict) else None
        if not isinstance(day_payload, dict):
            day_payload = {"total": 0, "by_fish": {}}
        today_by = day_payload.get("by_fish", {}) or {}
        all_by = self._data.get("by_fish", {}) or {}
        all_sorted = sorted(
            ((str(k), int(v)) for k, v in all_by.items() if int(v) > 0),
            key=lambda kv: (-kv[1], kv[0]),
        )
        today_sorted = sorted(
            ((str(k), int(v)) for k, v in today_by.items() if int(v) > 0),
            key=lambda kv: (-kv[1], kv[0]),
        )
        session_sorted = sorted(
            ((str(k), int(v)) for k, v in self._session_by_fish.items() if int(v) > 0),
            key=lambda kv: (-kv[1], kv[0]),
        )
        session_by_rarity, session_known, session_unknown = self._summarize_counts(
            session_sorted
        )
        today_by_rarity, _today_known, today_unknown = self._summarize_counts(today_sorted)
        total_by_rarity, total_known, total_unknown = self._summarize_counts(all_sorted)
        recent: list[dict[str, Any]] = []
        for item in reversed(self._data.get("recent", [])[-30:]):
            name = str(item.get("name", ""))
            rarity = self.rarity_by_name.get(name, "")
            recent.append(
                {
                    "time": str(item.get("time", "")),
                    "name": name,
                    "rarity": rarity,
                    "known": bool(rarity),
                }
            )
        return {
            "date": day,
            "total": int(self._data.get("total", 0)),
            "today_total": int(day_payload.get("total", 0)),
            "session_total": int(self._session_total),
            "distinct": len(total_known),
            "by_fish": all_sorted,
            "today_by_fish": today_sorted,
            "session_by_fish": session_sorted,
            "session_known_by_fish": session_known,
            "session_unknown_by_fish": session_unknown,
            "session_by_rarity": session_by_rarity,
            "today_by_rarity": today_by_rarity,
            "total_by_rarity": total_by_rarity,
            "today_unknown_by_fish": today_unknown,
            "total_unknown_by_fish": total_unknown,
            "session_known_total": sum(int(item["count"]) for item in session_known),
            "session_unknown_total": sum(int(item["count"]) for item in session_unknown),
            "today_unknown_total": sum(int(item["count"]) for item in today_unknown),
            "total_unknown_total": sum(int(item["count"]) for item in total_unknown),
            "recent": recent,
            "path": str(self.path),
        }