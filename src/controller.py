"""Mouse-only controller. No cursor movement at all."""
from __future__ import annotations

import threading
import time

import pydirectinput

from .capture import GameCapture
from .config import Config


class GameController:
    def __init__(self, cfg: Config, capture: GameCapture):
        self.cfg = cfg
        self.capture = capture
        pydirectinput.FAILSAFE = False
        pydirectinput.PAUSE = 0.005
        self._mouse_buttons: set[str] = set()
        self._held_keys: set[str] = set()
        self._lock = threading.Lock()

    # -- keyboard ---------------------------------------------------------
    def key_down(self, key: str) -> None:
        with self._lock:
            pydirectinput.keyDown(key)
            self._held_keys.add(key.lower())

    def key_up(self, key: str) -> None:
        with self._lock:
            try:
                pydirectinput.keyUp(key)
            finally:
                self._held_keys.discard(key.lower())

    def press_key(self, key: str, duration: float = 0.08) -> None:
        """Press and release a key once; no mouse movement."""
        self.key_down(key)
        try:
            time.sleep(duration)
        finally:
            self.key_up(key)

    def hold_key(self, key: str, seconds: float, stop_event: threading.Event | None = None) -> bool:
        """Hold a keyboard key for up to `seconds`; no mouse movement."""
        self.key_down(key)
        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                if stop_event is not None and stop_event.is_set():
                    return False
                time.sleep(0.01)
            return True
        finally:
            self.key_up(key)

    def mouse_down(self, button: str = "left") -> None:
        with self._lock:
            pydirectinput.mouseDown(button=button)
            self._mouse_buttons.add(button)

    def mouse_up(self, button: str = "left") -> None:
        with self._lock:
            try:
                pydirectinput.mouseUp(button=button)
            finally:
                self._mouse_buttons.discard(button)

    def click(self) -> None:
        """Click the left button at the current cursor position.

        Gather/bug interaction is independent of the pointer position, so no
        cursor movement or SetCursorPos is performed.
        """
        self.mouse_down("left")
        time.sleep(float(self.cfg.get("input.click_hold", 0.06)))
        self.mouse_up("left")

    def hold_left(self, seconds: float, stop_event: threading.Event | None = None) -> bool:
        """Hold LMB for up to `seconds`; returns False if interrupted."""
        self.mouse_down("left")
        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                if stop_event is not None and stop_event.is_set():
                    return False
                time.sleep(0.01)
            return True
        finally:
            self.mouse_up("left")

    def stop_all(self) -> None:
        with self._lock:
            for button in list(self._mouse_buttons):
                try:
                    pydirectinput.mouseUp(button=button)
                except Exception:
                    pass
            self._mouse_buttons.clear()
            for key in list(self._held_keys):
                try:
                    pydirectinput.keyUp(key)
                except Exception:
                    pass
            self._held_keys.clear()
