"""Click-through, always-on-top recipe hint overlay rendered with Tk Canvas."""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
import tkinter.font as tkfont
from typing import Any

CHROMA = "#010203"
CARD_BG = "#111823"
CARD_SHADOW = "#04070b"
CARD_BORDER = "#2d4056"
TEXT = "#edf3fa"
MUTED = "#8fa1b6"
ACCENT = "#4ab3f4"
DIVIDER = "#283749"

CATEGORY_COLORS = {
    "简单菜": "#6bd49a",
    "招牌菜": "#61b8ff",
    "宴客菜": "#f0c36a",
    "秘制菜": "#c49bff",
}

# Card placement in the 1920x1200 capture reference space: directly below the
# game's cream recipe panel, over the snow area (no game buttons are covered).
CARD_X = 660
CARD_Y = 676
CARD_W = 440

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
HWND_TOPMOST = -1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SW_SHOWNOACTIVATE = 4


def _wrapper_hwnd(win: tk.Toplevel) -> int:
    if sys.platform != "win32":
        return 0
    try:
        user32 = ctypes.windll.user32
        hwnd = int(win.winfo_id())
        parent = int(user32.GetParent(hwnd) or 0)
        return parent or hwnd
    except Exception:
        return 0


def _apply_click_through(win: tk.Toplevel) -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        win.update_idletasks()
        hwnd = int(win.winfo_id())
        wrapper = int(user32.GetParent(hwnd) or 0)
        target = wrapper or hwnd
        get_style = user32.GetWindowLongPtrW
        set_style = user32.SetWindowLongPtrW
        get_style.restype = ctypes.c_longlong
        get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
        set_style.restype = ctypes.c_longlong
        set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_longlong]
        extra = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        style = get_style(target, GWL_EXSTYLE)
        set_style(target, GWL_EXSTYLE, style | extra)
    except Exception:
        pass


def _show_no_activate(win: tk.Toplevel) -> None:
    """Map an override-redirect window without activating or stealing focus."""
    if sys.platform != "win32":
        win.deiconify()
        return
    target = _wrapper_hwnd(win)
    if not target:
        win.deiconify()
        return
    user32 = ctypes.windll.user32
    user32.ShowWindow(target, SW_SHOWNOACTIVATE)
    user32.SetWindowPos(
        target,
        HWND_TOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
    )


def _raise_no_activate(win: tk.Toplevel) -> None:
    if sys.platform != "win32":
        return
    try:
        target = _wrapper_hwnd(win)
        if target:
            ctypes.windll.user32.SetWindowPos(
                target,
                HWND_TOPMOST,
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
    except Exception:
        pass


class RecipeOverlay:
    def __init__(self, root: tk.Tk):
        self.win = tk.Toplevel(root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.configure(bg=CHROMA)
        try:
            self.win.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            self.win.attributes("-transparentcolor", CHROMA)
        except tk.TclError:
            pass
        try:
            self.win.wm_attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.canvas = tk.Canvas(
            self.win, bg=CHROMA, highlightthickness=0, bd=0, relief=tk.FLAT
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)
        self._visible = False
        self._geometry = ""
        self._render_key: tuple | None = None
        self._family = "Microsoft YaHei UI"
        _apply_click_through(self.win)

    # -- geometry / lifecycle --------------------------------------------
    def _ensure_visible(self) -> None:
        if not self._visible:
            _show_no_activate(self.win)
            self._visible = True
        _raise_no_activate(self.win)

    def hide(self) -> None:
        if self._visible:
            self.win.withdraw()
            self._visible = False
        self._render_key = None

    def close(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass

    @staticmethod
    def _payload_key(payload: dict[str, Any]) -> tuple:
        recipe = payload.get("recipe") or {}
        return (
            payload.get("state"),
            payload.get("message", ""),
            recipe.get("name", ""),
            tuple(recipe.get("ingredients", ())),
            recipe.get("cookware", ""),
            recipe.get("category", ""),
        )

    def update(self, payload: dict[str, Any]) -> None:
        if not payload or not payload.get("visible"):
            self.hide()
            return
        # Never show loading/unknown/error message cards: only matched recipes pop up.
        if payload.get("state") != "ok" or not payload.get("recipe"):
            self.hide()
            return
        meta = payload.get("meta") or {}
        try:
            x = int(meta.get("x", 0))
            y = int(meta.get("y", 0))
            w = max(1, int(meta.get("w", 0)))
            h = max(1, int(meta.get("h", 0)))
        except Exception:
            self.hide()
            return
        if w < 100 or h < 100:
            self.hide()
            return

        geometry = f"{w}x{h}+{x}+{y}"
        if geometry != self._geometry:
            self.win.geometry(geometry)
            self._geometry = geometry

        key = self._payload_key(payload)
        if key != self._render_key:
            self._render_key = key
            self.canvas.configure(width=w, height=h)
            self.canvas.delete("all")
            scale = min(w / 1920.0, h / 1200.0)
            self._draw(payload, scale)
            self.canvas.configure(scrollregion=(0, 0, w, h))
        # Let Tk commit geometry/canvas changes before mapping without activation.
        self.win.update_idletasks()
        self._ensure_visible()

    # -- drawing helpers --------------------------------------------------
    def _font(self, size: int, bold: bool = False) -> tkfont.Font:
        return tkfont.Font(
            family=self._family,
            size=-max(8, int(round(size))),
            weight="bold" if bold else "normal",
        )

    @staticmethod
    def _round_points(x1, y1, x2, y2, r):
        return [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]

    def _round_rect(self, x1, y1, x2, y2, r, fill, outline="", width=0):
        pts = self._round_points(x1, y1, x2, y2, r)
        self.canvas.create_polygon(
            pts, smooth=True, splinesteps=20, fill=fill, outline=outline, width=width
        )

    def _draw_header(self, s: float, pad: float, category: str = "") -> float:
        # small accent bar + label
        bar_w = max(2, 4 * s)
        self._round_rect(
            pad, pad + 2 * s, pad + bar_w, pad + 20 * s, bar_w / 2, ACCENT, outline=""
        )
        self.canvas.create_text(
            pad + 12 * s,
            pad + 11 * s,
            text="菜谱提示",
            anchor="w",
            fill=ACCENT,
            font=self._font(14 * s, bold=True),
        )
        if category:
            color = CATEGORY_COLORS.get(category, "#9cc9e8")
            font = self._font(11 * s, bold=True)
            tw = font.measure(category)
            pill_w = tw + 20 * s
            pill_h = 24 * s
            x2 = CARD_W * s - pad
            x1 = x2 - pill_w
            self._round_rect(
                x1, pad - 1 * s, x2, pad + pill_h - 1 * s, pill_h / 2,
                "#172638", outline="#2d4b68", width=max(1, int(round(1 * s))),
            )
            self.canvas.create_text(
                (x1 + x2) / 2, pad + 11 * s, text=category, fill=color, font=font
            )
        return pad + 30 * s

    def _fit_font(self, text: str, start: int, max_width: float, bold: bool = True) -> tkfont.Font:
        size = start
        while size > 10:
            font = self._font(size, bold=bold)
            if font.measure(text) <= max_width:
                return font
            size -= 1
        return self._font(size, bold=bold)

    def _draw(self, payload: dict[str, Any], s: float) -> None:
        state = str(payload.get("state", "loading"))
        recipe = payload.get("recipe") or {}
        pad = 20 * s
        width = CARD_W * s

        if state != "ok" or not recipe:
            message = str(payload.get("message", "正在识别当前菜名…"))
            lines = [ln for ln in message.split("\n") if ln.strip()] or ["正在识别当前菜名…"]
            height = (114 + 24 * max(0, len(lines) - 1)) * s
            self._draw_card_shell(width, height, s)
            y = self._draw_header(s, pad)
            if state == "error":
                color = "#ff9a9a"
            elif state == "unknown":
                color = "#f3c969"
            else:
                color = "#c9d8e8"
            for i, line in enumerate(lines):
                self.canvas.create_text(
                    pad + 4 * s,
                    y + (34 + i * 24) * s,
                    text=line,
                    anchor="w",
                    fill=color,
                    font=self._font(16 * s, bold=(i == 0)),
                )
            self._place_card(s)
            return

        name = str(recipe.get("name", ""))
        category = str(recipe.get("category", ""))
        ingredients = [
            str(x).strip()
            for x in recipe.get("ingredients", [])
            if str(x).strip() and str(x).strip() != "无"
        ]
        cookware = str(recipe.get("cookware", "")).strip()

        # Pre-compute height (reference units then scale).
        ing_rows = max(1, (len(ingredients) + 1) // 2)
        height_ref = 230 + ing_rows * 44
        height = height_ref * s
        self._draw_card_shell(width, height, s)

        y = self._draw_header(s, pad, category)

        # Dish name
        name_font = self._fit_font(name, 26 * s, width - pad * 2)
        self.canvas.create_text(
            pad, y + 18 * s, text=name, anchor="w", fill=TEXT, font=name_font
        )
        y += 42 * s

        # Divider
        self.canvas.create_line(
            pad, y + 8 * s, width - pad, y + 8 * s, fill=DIVIDER, width=max(1, int(round(1 * s)))
        )
        y += 22 * s

        # Ingredients
        self.canvas.create_text(
            pad, y, text="食材", anchor="w", fill=MUTED,
            font=self._font(13 * s, bold=True),
        )
        y += 22 * s
        gap = 10 * s
        col_w = (width - pad * 2 - gap) / 2
        chip_h = 36 * s
        for i, item in enumerate(ingredients):
            col = i % 2
            row = i // 2
            x1 = pad + col * (col_w + gap)
            y1 = y + row * 44 * s
            x2 = x1 + col_w
            y2 = y1 + chip_h
            if "（金）" in item:
                fill, outline, fg = "#2a2418", "#ad8638", "#ffe0a6"
            elif "（紫）" in item:
                fill, outline, fg = "#221d31", "#7d65b5", "#e4d8ff"
            else:
                fill, outline, fg = "#182431", "#354a61", "#e8eef5"
            self._round_rect(
                x1, y1, x2, y2, 8 * s, fill, outline=outline,
                width=max(1, int(round(1 * s))),
            )
            self.canvas.create_text(
                x1 + 12 * s, (y1 + y2) / 2, text=item, anchor="w", fill=fg,
                font=self._font(15.5 * s, bold=False),
            )
        y += ing_rows * 44 * s + 4 * s

        # Cookware
        self.canvas.create_text(
            pad, y, text="厨具", anchor="w", fill=MUTED,
            font=self._font(13 * s, bold=True),
        )
        y += 22 * s
        self._round_rect(
            pad, y, width - pad, y + 34 * s, 8 * s,
            "#122433", outline="#2f698f", width=max(1, int(round(1 * s))),
        )
        self.canvas.create_text(
            pad + 12 * s, y + 17 * s, text=f"◆  {cookware or '未知'}", anchor="w",
            fill="#9fdcff", font=self._font(16 * s, bold=True),
        )

        # Footer
        self.canvas.create_text(
            width - pad, height - 13 * s,
            text="数据来源：星布谷地菜谱_精简版",
            anchor="e", fill="#5d6f84", font=self._font(10 * s),
        )
        self._place_card(s)

    def _place_card(self, s: float) -> None:
        self.canvas.move("all", CARD_X * s, CARD_Y * s)

    def _draw_card_shell(self, width: float, height: float, s: float) -> None:
        r = 14 * s
        # shadow
        self._round_rect(
            4 * s, 5 * s, width + 4 * s, height + 5 * s,
            r, CARD_SHADOW, outline="",
        )
        self._round_rect(
            0, 0, width, height, r, CARD_BG,
            outline=CARD_BORDER, width=max(1, int(round(1.5 * s))),
        )