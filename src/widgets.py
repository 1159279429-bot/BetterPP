"""Small canvas toggle switch used by the control panel."""
from __future__ import annotations

import tkinter as tk


class ToggleSwitch(tk.Canvas):
    """A rounded pill switch: blue/right/black for on, dark/left/grey for off."""

    ON_TRACK = "#4ab3f4"
    ON_KNOB = "#0b0b0b"
    OFF_TRACK = "#242b36"
    OFF_BORDER = "#465365"
    OFF_KNOB = "#c9d3df"

    def __init__(
        self,
        master,
        variable: tk.BooleanVar,
        command=None,
        width: int = 64,
        height: int = 30,
        bg: str = "#f0f0f0",
    ):
        super().__init__(
            master,
            width=width,
            height=height,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.variable = variable
        self.command = command
        self._sw = width
        self._sh = height
        self.bind("<Button-1>", self._on_click)
        variable.trace_add("write", lambda *_: self._draw())
        self._draw()

    def _on_click(self, _event=None) -> None:
        self.toggle()

    def toggle(self) -> None:
        self.variable.set(not bool(self.variable.get()))
        if self.command is not None:
            self.command()

    @staticmethod
    def _round_points(x1, y1, x2, y2, r):
        return [
            x1 + r, y1,
            x2 - r, y1,
            x2, y1,
            x2, y1 + r,
            x2, y2 - r,
            x2, y2,
            x2 - r, y2,
            x1 + r, y2,
            x1, y2,
            x1, y2 - r,
            x1, y1 + r,
            x1, y1,
        ]

    def _draw(self) -> None:
        self.delete("all")
        w, h = self._sw, self._sh
        r = (h - 4) / 2
        on = bool(self.variable.get())
        track = self.ON_TRACK if on else self.OFF_TRACK
        border = self.ON_TRACK if on else self.OFF_BORDER
        knob = self.ON_KNOB if on else self.OFF_KNOB

        self.create_polygon(
            self._round_points(2, 3, w - 2, h - 3, r),
            smooth=True,
            splinesteps=16,
            fill=track,
            outline=border,
            width=2,
        )
        kr = r - 3
        kx = w - 2 - r - 2 if on else 2 + r + 2
        ky = h / 2
        self.create_oval(kx - kr, ky - kr, kx + kr, ky + kr, fill=knob, outline=knob)
