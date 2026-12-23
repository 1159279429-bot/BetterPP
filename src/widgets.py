"""Small custom canvas widgets used by the BetterPP control panel."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont

from PIL import Image, ImageDraw, ImageTk


def rounded_pil(
    width: int,
    height: int,
    radius: int,
    fill: str,
    outline: str | None = None,
    bg_color: str | None = None,
) -> Image.Image:
    """Render an anti-aliased rounded rectangle."""
    w = max(1, int(width))
    h = max(1, int(height))
    scale = 2
    W, H = w * scale, h * scale
    bgc = bg_color or "#000000"
    big = Image.new("RGB", (W, H), bgc)
    draw = ImageDraw.Draw(big)
    r = max(0, min(int(radius) * scale, W // 2, H // 2))
    edge = outline or fill
    width_px = max(1, int(round(scale * 1.0)))
    draw.rounded_rectangle(
        (0, 0, W - 1, H - 1),
        radius=r,
        fill=fill,
        outline=edge,
        width=width_px,
    )
    return big.resize((w, h), Image.LANCZOS)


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
        accent: str | None = None,
        on_knob: str | None = None,
        off_track: str | None = None,
        off_border: str | None = None,
        off_knob: str | None = None,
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
        self._on_track = accent or self.ON_TRACK
        self._on_knob = on_knob or self.ON_KNOB
        self._off_track = off_track or self.OFF_TRACK
        self._off_border = off_border or self.OFF_BORDER
        self._off_knob = off_knob or self.OFF_KNOB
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
        track = self._on_track if on else self._off_track
        border = self._on_track if on else self._off_border
        knob = self._on_knob if on else self._off_knob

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


class RoundedBox(tk.Canvas):
    """Canvas-backed rounded card/panel with an inner Frame for content.

    ``inner`` is the frame to put child widgets in.  When packed vertically
    with ``auto_height=True`` its requested height follows the content.
    """

    def __init__(
        self,
        master,
        *,
        fill: str,
        outline: str | None = None,
        radius: int = 14,
        bg: str | None = None,
        padx: int = 6,
        pady: int = 6,
        auto_height: bool = True,
        width: int | None = None,
        height: int = 1,
        **kw,
    ):
        self._auto_width = width is None
        if width is None:
            width = 1
        if bg is None:
            try:
                bg = master.cget("bg")
            except Exception:
                bg = "#0b0e13"
        super().__init__(
            master,
            bg=bg,
            highlightthickness=0,
            bd=0,
            width=width,
            height=height,
            **kw,
        )
        self._fill = fill
        self._outline = outline or fill
        self._radius = radius
        self._padx = padx
        self._pady = pady
        self._solid_bg = bg
        self._auto_height = auto_height
        self._bg_img = None
        self._last_render_key = None
        self._set_h = int(height)
        self._set_w = int(width)
        self._alive = True
        self.inner = tk.Frame(self, bg=fill)
        self._win_item = self.create_window(
            self._padx, self._pady, anchor="nw", window=self.inner, tags="content"
        )
        self._sync_content_size(max(1, width), max(1, height))
        self.bind("<Configure>", self._on_configure)
        self.inner.bind("<Configure>", self._on_inner_configure)
        self.bind("<Destroy>", self._on_destroy, add="+")
        if auto_height or self._auto_width:
            self.after_idle(self._autosize)
            try:
                self.after(100, self._poll_autosize)
            except Exception:
                pass

    def _on_destroy(self, _event=None) -> None:
        self._alive = False

    def _poll_autosize(self) -> None:
        if not self._alive:
            return
        try:
            if not self.winfo_exists():
                self._alive = False
                return
        except Exception:
            self._alive = False
            return
        self._autosize()
        try:
            self.after(100, self._poll_autosize)
        except Exception:
            pass

    def update_layout(self) -> None:
        """Synchronously apply auto width/height (useful before dialog sizing)."""
        self._autosize()

    def _autosize(self) -> None:
        if not self._alive:
            return
        if self._auto_width:
            try:
                req_w = self.inner.winfo_reqwidth() + 2 * self._padx
            except Exception:
                req_w = 0
            if req_w >= 4 and abs(req_w - self._set_w) > 1:
                self._set_w = req_w
                try:
                    self.configure(width=req_w)
                except Exception:
                    pass
        if not self._auto_height:
            return
        try:
            req = self.inner.winfo_reqheight() + 2 * self._pady
        except Exception:
            return
        if req < 4:
            return
        if abs(req - self._set_h) > 1:
            self._set_h = req
            try:
                self.configure(height=req)
            except Exception:
                pass

    def _sync_content_size(self, w: int, h: int) -> None:
        w = max(1, w - 2 * self._padx)
        if self._auto_height:
            self.itemconfigure(self._win_item, width=w)
        else:
            self.itemconfigure(self._win_item, width=w, height=max(1, h - 2 * self._pady))

    def _on_inner_configure(self, _event=None) -> None:
        self._autosize()

    def _on_configure(self, event=None) -> None:
        w = event.width if event is not None else self.winfo_width()
        h = event.height if event is not None else self.winfo_height()
        if w <= 2 or h <= 2:
            return
        self._sync_content_size(w, h)
        self._draw_bg(w, h)

    def _draw_bg(self, w: int, h: int) -> None:
        key = (w, h, self._radius, self._fill, self._outline, self._solid_bg)
        if key == self._last_render_key and self._bg_img is not None:
            return
        self._last_render_key = key
        try:
            img = rounded_pil(
                w, h, self._radius, self._fill, self._outline,
                bg_color=self._solid_bg,
            )
            self._bg_img = ImageTk.PhotoImage(img)
            self.delete("box")
            self.create_image(0, 0, anchor="nw", image=self._bg_img, tags="box")
            self.tag_lower("box")
        except Exception:
            pass


class RoundedButton(tk.Canvas):
    """Flat rounded button backed by a Canvas, supporting hover/disabled/text."""

    def __init__(
        self,
        master,
        text: str = "",
        command=None,
        *,
        font=("Microsoft YaHei UI", 14),
        fill: str = "#232b37",
        fg: str = "#e8eef5",
        hover_fill: str | None = None,
        disabled_fill: str | None = None,
        disabled_fg: str | None = None,
        outline: str | None = None,
        radius: int = 10,
        padx: int = 16,
        pady: int = 8,
        anchor: str = "center",
        width: int | None = None,
        height: int | None = None,
        state=tk.NORMAL,
        canvas_bg: str | None = None,
        **kw,
    ):
        if canvas_bg is None:
            try:
                canvas_bg = master.cget("bg")
            except Exception:
                canvas_bg = "#0b0e13"
        self._font = tkfont.Font(font=font)
        self._text = text
        self._command = command
        self._fill = fill
        self._fg = fg
        self._hover_fill = hover_fill or fill
        self._disabled_fill = disabled_fill or fill
        self._disabled_fg = disabled_fg or fg
        self._outline = outline or fill
        self._radius = radius
        self._padx = padx
        self._pady = pady
        self._anchor = anchor
        self._state = state
        self._hover = False
        self._pressed = False
        self._photo_cache: dict = {}
        req_w, req_h = self._measure(text)
        if width is not None:
            req_w = width
        if height is not None:
            req_h = height
        super().__init__(
            master,
            width=max(2, req_w),
            height=max(2, req_h),
            bg=canvas_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2" if state != tk.DISABLED else "",
            **kw,
        )
        self._canvas_bg = canvas_bg
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _measure(self, text: str) -> tuple[int, int]:
        text = text or " "
        lines = text.split("\n")
        tw = max(self._font.measure(line) for line in lines)
        th = self._font.metrics("linespace") * len(lines)
        return int(tw + 2 * self._padx), int(th + 2 * self._pady)

    def _on_enter(self, _e=None) -> None:
        if self._state == tk.DISABLED:
            return
        self._hover = True
        self._draw()

    def _on_leave(self, _e=None) -> None:
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _e=None) -> None:
        if self._state == tk.DISABLED:
            return
        self._pressed = True
        self._draw()

    def _on_release(self, _e=None) -> None:
        was = self._pressed
        self._pressed = False
        self._draw()
        if was and self._state != tk.DISABLED:
            self.invoke()

    def invoke(self):
        if self._state != tk.DISABLED and self._command is not None:
            return self._command()
        return None

    def _draw(self) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 2 or h <= 2:
            w = int(float(self.cget("width")))
            h = int(float(self.cget("height")))
        if w <= 2 or h <= 2:
            return
        disabled = self._state == tk.DISABLED
        if disabled:
            fill = self._disabled_fill
            fg = self._disabled_fg
        elif self._pressed or self._hover:
            fill = self._hover_fill
            fg = self._fg
        else:
            fill = self._fill
            fg = self._fg
        key = (w, h, fill, self._outline)
        photo = self._photo_cache.get(key)
        if photo is None:
            try:
                img = rounded_pil(
                    w, h, self._radius, fill, self._outline, bg_color=self._canvas_bg
                )
                photo = ImageTk.PhotoImage(img)
            except Exception:
                photo = None
            if len(self._photo_cache) > 24:
                self._photo_cache.clear()
            if photo is not None:
                self._photo_cache[key] = photo
        self.delete("all")
        if photo is not None:
            self._bg_photo = photo
            self.create_image(0, 0, anchor="nw", image=photo)
        if self._anchor == "w":
            tx, ta = self._padx, "w"
        else:
            tx, ta = w // 2, "center"
        self.create_text(
            tx, h // 2, text=self._text, fill=fg, font=self._font, anchor=ta,
        )

    def configure(self, cnf=None, **kw):
        special = {}
        if isinstance(cnf, dict):
            cnf = dict(cnf)
            for key in (
                "state", "text", "command", "fill", "fg", "hover_fill",
                "disabled_fill", "disabled_fg", "outline", "font",
            ):
                if key in cnf:
                    special[key] = cnf.pop(key)
        for key in (
            "state", "text", "command", "fill", "fg", "hover_fill",
            "disabled_fill", "disabled_fg", "outline", "font",
        ):
            if key in kw:
                special[key] = kw.pop(key)
        if special:
            resized = False
            if "font" in special:
                self._font = tkfont.Font(font=special["font"])
                resized = True
            if "text" in special:
                self._text = str(special["text"])
                resized = True
            if "command" in special:
                self._command = special["command"]
            if "state" in special:
                self._state = special["state"]
                try:
                    self.configure_cursor(cursor="hand2" if self._state != tk.DISABLED else "")
                except Exception:
                    pass
            if "fill" in special:
                self._fill = special["fill"]
            if "fg" in special:
                self._fg = special["fg"]
            if "hover_fill" in special:
                self._hover_fill = special["hover_fill"]
            if "disabled_fill" in special:
                self._disabled_fill = special["disabled_fill"]
            if "disabled_fg" in special:
                self._disabled_fg = special["disabled_fg"]
            if "outline" in special:
                self._outline = special["outline"]
            if resized:
                rw, rh = self._measure(self._text)
                self._photo_cache.clear()
                try:
                    tk.Canvas.configure(self, width=rw, height=rh)
                except Exception:
                    pass
            self._draw()
        if cnf or kw:
            return tk.Canvas.configure(self, cnf, **kw)
        return None

    config = configure

    def configure_cursor(self, cursor: str) -> None:
        tk.Canvas.configure(self, cursor=cursor)

    def cget(self, key):
        if key == "state":
            return self._state
        if key == "text":
            return self._text
        if key == "fill":
            return self._fill
        if key == "fg":
            return self._fg
        return tk.Canvas.cget(self, key)

    def __getitem__(self, key):
        return self.cget(key)