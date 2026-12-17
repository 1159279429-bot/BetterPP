"""Configuration loading and project paths."""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    # PyInstaller: keep config/templates/routes next to the executable so the
    # user can edit them without rebuilding.
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ROOT / "config" / "default.json"
USER_CONFIG_PATH = ROOT / "config" / "user.json"


def deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


class Config:
    def __init__(self, data: dict):
        self.data = data

    @classmethod
    def load(cls) -> "Config":
        data = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        if USER_CONFIG_PATH.exists():
            user = json.loads(USER_CONFIG_PATH.read_text(encoding="utf-8"))
            data = deep_merge(data, user)
        return cls(data)

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, path: str, value: Any) -> None:
        node = self.data
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def save_user(self) -> None:
        USER_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        USER_CONFIG_PATH.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @property
    def reference_size(self) -> tuple[int, int]:
        return int(self.get("reference.width", 1920)), int(self.get("reference.height", 1200))

    def template(self, name: str) -> Path:
        path = Path(name)
        return path if path.is_absolute() else ROOT / path
