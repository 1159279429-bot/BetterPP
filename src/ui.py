"""BetterPP dashboard: sidebar + start / tasks / automation / settings pages."""
from __future__ import annotations

import platform
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageDraw, ImageTk

from .catch_stats import RARITY_ORDER
from .config import ROOT
from .onboarding import (
    CREATOR_LINE,
    DISCLAIMER_TEXT,
    DISCLAIMER_TITLE,
    FREE_NOTICE_TEXT,
    FREE_NOTICE_TITLE,
)
from .widgets import RoundedBox, RoundedButton, ToggleSwitch, rounded_pil

HOLD_LABEL = "长按 F 键模式"
TAP_LABEL = "点按 F 键模式"
FONT = "Microsoft YaHei UI"

THEMES = {
    "dark": {
        "BG": "#0b0e13",
        "SIDEBAR": "#0f1218",
        "CARD": "#151a22",
        "CARD2": "#10151d",
        "BORDER": "#232c39",
        "TEXT": "#e8eef5",
        "MUTED": "#8a98a9",
        "ON_ACCENT": "#06121d",
        "SELECT_BG": "#1a2430",
        "BTN_BG": "#232b37",
        "BTN_HOVER": "#2f3948",
        "LOG_BG": "#0d1219",
        "LOG_FG": "#aab8c8",
        "SUBTLE": "#566476",
        "INPUT_BG": "#10151d",
        "DANGER_BG": "#2a1419",
        "DANGER_BORDER": "#7a3040",
        "DANGER_FG": "#ff9aac",
        "WARN_BG": "#261f12",
        "WARN_BORDER": "#735a2a",
        "WARN_FG": "#f0c36a",
        "TOGGLE_ON_KNOB": "#0b0b0b",
        "TOGGLE_OFF_TRACK": "#242b36",
        "TOGGLE_OFF_BORDER": "#465365",
        "TOGGLE_OFF_KNOB": "#c9d3df",
    },
    "light": {
        "BG": "#f5f7fb",
        "SIDEBAR": "#eef2f8",
        "CARD": "#ffffff",
        "CARD2": "#f3f6fb",
        "BORDER": "#d5dfeb",
        "TEXT": "#1a2638",
        "MUTED": "#65758a",
        "ON_ACCENT": "#ffffff",
        "SELECT_BG": "#dfeaf8",
        "BTN_BG": "#e3ebf5",
        "BTN_HOVER": "#d5e1ef",
        "LOG_BG": "#f2f5fa",
        "LOG_FG": "#2c3b4e",
        "SUBTLE": "#7a8899",
        "INPUT_BG": "#f7f9fc",
        "DANGER_BG": "#fdecef",
        "DANGER_BORDER": "#e3a9b4",
        "DANGER_FG": "#a3233c",
        "WARN_BG": "#fff6e6",
        "WARN_BORDER": "#e6c27a",
        "WARN_FG": "#9a6414",
        "TOGGLE_ON_KNOB": "#ffffff",
        "TOGGLE_OFF_TRACK": "#cfd9e6",
        "TOGGLE_OFF_BORDER": "#aebdce",
        "TOGGLE_OFF_KNOB": "#ffffff",
    },
}

# Generic colour names only (no borrowed sched scheme names).
ACCENT_CHOICES = [
    ("blue", "蓝", "#4ab3f4"),
    ("green", "青绿", "#58c98f"),
    ("orange", "橙", "#f0b35a"),
    ("pink", "粉", "#f08bb0"),
    ("purple", "紫", "#a98bf0"),
    ("red", "红", "#ef6a7c"),
]

# Mutable module-level palette (updated by apply_theme before widgets are built).
BG = "#0b0e13"
SIDEBAR = "#0f1218"
CARD = "#151a22"
CARD2 = "#10151d"
BORDER = "#232c39"
TEXT = "#e8eef5"
MUTED = "#8a98a9"
ACCENT = "#4ab3f4"
ACCENT_HOVER = "#6cc4ff"
ON_ACCENT = "#06121d"
SELECT_BG = "#1a2430"
BTN_BG = "#232b37"
BTN_HOVER = "#2f3948"
LOG_BG = "#0d1219"
LOG_FG = "#aab8c8"
SUBTLE = "#566476"
INPUT_BG = "#10151d"
DANGER_BG = "#2a1419"
DANGER_BORDER = "#7a3040"
DANGER_FG = "#ff9aac"
WARN_BG = "#261f12"
WARN_BORDER = "#735a2a"
WARN_FG = "#f0c36a"
TOGGLE_ON_KNOB = "#0b0b0b"
TOGGLE_OFF_TRACK = "#242b36"
TOGGLE_OFF_BORDER = "#465365"
TOGGLE_OFF_KNOB = "#c9d3df"


def fnt(size: int, bold: bool = False):
    return (FONT, size, "bold") if bold else (FONT, size)


def accent_color(accent_id: str) -> str:
    for key, _name, hexv in ACCENT_CHOICES:
        if key == accent_id:
            return hexv
    return ACCENT_CHOICES[0][2]


def apply_theme(theme: str = "dark", accent: str = "blue") -> None:
    global ACCENT, ACCENT_HOVER
    pal = dict(THEMES.get(theme, THEMES["dark"]))
    acc = accent_color(accent)
    pal["ACCENT"] = acc
    pal["ACCENT_HOVER"] = acc
    for key, value in pal.items():
        globals()[key] = value


def get_palette() -> dict:
    return {
        "BG": BG,
        "SIDEBAR": SIDEBAR,
        "CARD": CARD,
        "CARD2": CARD2,
        "BORDER": BORDER,
        "TEXT": TEXT,
        "MUTED": MUTED,
        "ACCENT": ACCENT,
        "ACCENT_HOVER": ACCENT_HOVER,
        "ON_ACCENT": ON_ACCENT,
        "SELECT_BG": SELECT_BG,
        "BTN_BG": BTN_BG,
        "BTN_HOVER": BTN_HOVER,
        "LOG_BG": LOG_BG,
        "LOG_FG": LOG_FG,
        "SUBTLE": SUBTLE,
        "INPUT_BG": INPUT_BG,
        "DANGER_BG": DANGER_BG,
        "DANGER_BORDER": DANGER_BORDER,
        "DANGER_FG": DANGER_FG,
        "WARN_BG": WARN_BG,
        "WARN_BORDER": WARN_BORDER,
        "WARN_FG": WARN_FG,
    }


def _dir_size_text(path: Path) -> str:
    total = 0
    count = 0
    try:
        if path.exists():
            for item in path.rglob("*"):
                if item.is_file():
                    total += item.stat().st_size
                    count += 1
    except Exception:
        pass
    if total < 1024:
        size = f"{total} B"
    elif total < 1024 * 1024:
        size = f"{total / 1024:.1f} KB"
    else:
        size = f"{total / (1024 * 1024):.1f} MB"
    return f"{size}（{count} 个文件）"


def build_ui(app) -> None:
    apply_theme(app._settings.get("theme", "dark"), app._settings.get("accent", "blue"))
    root = app.root
    root.configure(bg=BG)

    PAD = 36
    CARD_PAD_X = 26
    CARD_PAD_Y = 18

    def make_toggle(parent, var, command=None, width=64, height=32, bg=None):
        return ToggleSwitch(
            parent,
            var,
            command=command,
            width=width,
            height=height,
            bg=bg or CARD,
            accent=ACCENT,
            on_knob=TOGGLE_ON_KNOB,
            off_track=TOGGLE_OFF_TRACK,
            off_border=TOGGLE_OFF_BORDER,
            off_knob=TOGGLE_OFF_KNOB,
        )

    def button(parent, text, command, bg, fg, active, bold=False, pady=11, anchor="center",
               size=16, padx=0, radius=10, **kw):
        try:
            canvas_bg = kw.pop("canvas_bg", parent.cget("bg"))
        except Exception:
            canvas_bg = CARD
        pad_x = padx if padx else (18 if anchor == "w" else 14)
        return RoundedButton(
            parent,
            text=text,
            command=command,
            font=fnt(size, bold),
            fill=bg,
            fg=fg,
            hover_fill=active,
            disabled_fill=BTN_BG,
            disabled_fg=SUBTLE,
            outline=bg,
            radius=radius,
            padx=pad_x,
            pady=pady,
            anchor=anchor,
            canvas_bg=canvas_bg,
            **kw,
        )

    def small_button(parent, text, command, primary=False, danger=False):
        if primary:
            bg, fg, active = ACCENT, ON_ACCENT, ACCENT_HOVER
        elif danger:
            bg, fg, active = DANGER_BG, DANGER_FG, "#3a1c24" if BG == "#0b0e13" else "#f7d3d9"
        else:
            bg, fg, active = BTN_BG, TEXT, BTN_HOVER
        try:
            canvas_bg = parent.cget("bg")
        except Exception:
            canvas_bg = CARD
        return RoundedButton(
            parent,
            text=text,
            command=command,
            font=fnt(14, primary),
            fill=bg,
            fg=fg,
            hover_fill=active,
            disabled_fill=BTN_BG,
            disabled_fg=SUBTLE,
            outline=bg,
            radius=9,
            padx=17,
            pady=8,
            canvas_bg=canvas_bg,
        )

    # -- assets -----------------------------------------------------------
    app._logo_img = None
    app._banner_img = None
    banner_src = None
    try:
        icon = Image.open(ROOT / "assets" / "app_icon_128.png").convert("RGBA")
        app._logo_img = ImageTk.PhotoImage(icon.resize((54, 54), Image.LANCZOS))
        app._window_icon = ImageTk.PhotoImage(icon.resize((64, 64), Image.LANCZOS))
        root.iconphoto(True, app._window_icon)
    except Exception:
        pass
    try:
        banner_src = Image.open(ROOT / "assets" / "banner.png").convert("RGB")
    except Exception:
        banner_src = None

    # -- create switches --------------------------------------------------
    saved_tasks = getattr(app, "_saved_tasks", {}) or {}
    app.bite_var = tk.BooleanVar(value=bool(saved_tasks.get("bite", False)))
    app.point_var = tk.BooleanVar(value=bool(saved_tasks.get("point", False)))
    app.pickup_var = tk.BooleanVar(value=bool(saved_tasks.get("pickup", False)))
    app.feed_var = tk.BooleanVar(value=bool(saved_tasks.get("feed", False)))
    app.recipe_var = tk.BooleanVar(value=bool(saved_tasks.get("recipe", False)))
    app.catch_var = tk.BooleanVar(value=bool(saved_tasks.get("catch", False)))
    app.minimize_var = tk.BooleanVar(value=bool(app._settings.get("minimize_panel", True)))
    app.pickup_mode_var = tk.StringVar(
        value=TAP_LABEL if getattr(app, "_pickup_mode", "hold") == "tap" else HOLD_LABEL
    )

    # -- sidebar ----------------------------------------------------------
    sidebar = tk.Frame(root, bg=SIDEBAR, width=280, highlightbackground=BORDER, highlightthickness=0)
    sidebar.pack(side=tk.LEFT, fill=tk.Y)
    sidebar.pack_propagate(False)

    brand = tk.Frame(sidebar, bg=SIDEBAR)
    brand.pack(fill=tk.X, padx=14, pady=(28, 22))
    if app._logo_img is not None:
        tk.Label(brand, image=app._logo_img, bg=SIDEBAR, bd=0).pack(side=tk.LEFT, padx=(0, 8))
    brand_text = tk.Frame(brand, bg=SIDEBAR)
    brand_text.pack(side=tk.LEFT)
    tk.Label(
        brand_text, text="BetterPP", bg=SIDEBAR, fg=TEXT,
        font=fnt(23, True),
    ).pack(anchor=tk.W)
    tk.Label(
        brand_text, text="Better Petit Planet", bg=SIDEBAR, fg=MUTED,
        font=fnt(11),
    ).pack(anchor=tk.W)
    tk.Frame(sidebar, bg=BORDER, height=1).pack(fill=tk.X, padx=22, pady=(0, 16))

    app._pages: dict[str, tk.Canvas] = {}
    app._nav: dict[str, tuple[tk.Button, tk.Frame]] = {}

    main = tk.Frame(root, bg=BG)
    main.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    def show_page(name: str) -> None:
        for key, page in app._pages.items():
            if key == name:
                page.pack(fill=tk.BOTH, expand=True)
            else:
                page.pack_forget()
        for key, (btn, bar) in app._nav.items():
            if key == name:
                btn.configure(fill=SELECT_BG, fg=TEXT, hover_fill=SELECT_BG, outline=SELECT_BG)
                bar.configure(bg=ACCENT)
            else:
                btn.configure(fill=SIDEBAR, fg=MUTED, hover_fill=SELECT_BG, outline=SIDEBAR)
                bar.configure(bg=SIDEBAR)
        app._page = name
        if name == "catch_stats":
            app._refresh_catch_ui()

    def nav_item(label: str, key: str):
        row = tk.Frame(sidebar, bg=SIDEBAR)
        row.pack(fill=tk.X, padx=(14, 14), pady=2)
        bar = tk.Frame(row, width=4, bg=SIDEBAR)
        bar.pack(side=tk.LEFT, fill=tk.Y)
        btn = button(
            row, label, lambda: show_page(key), SIDEBAR, MUTED, SELECT_BG,
            anchor="w", pady=15, padx=18, size=18, radius=10,
        )
        btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))
        app._nav[key] = (btn, bar)

    nav_item("▶   启动", "start")
    nav_item("▤   独立任务", "tasks")
    nav_item("◉   渔获统计", "catch_stats")
    nav_item("⚙   自动化", "automation")
    nav_item("⚙   设置", "settings")

    hotkey_hint = str(app._settings.get("stop_hotkey", "F12"))
    app.sidebar_hotkey_label = tk.Label(
        sidebar, text=f"{hotkey_hint} 随时停止\nv1.2 · 外部识别", bg=SIDEBAR, fg=SUBTLE,
        font=fnt(13), justify=tk.LEFT,
    )
    app.sidebar_hotkey_label.pack(side=tk.BOTTOM, anchor=tk.W, padx=26, pady=22)

    # -- pages ------------------------------------------------------------
    start = tk.Canvas(main, bg=BG, highlightthickness=0, bd=0)
    tasks = tk.Canvas(main, bg=BG, highlightthickness=0, bd=0)
    catch_stats = tk.Canvas(main, bg=BG, highlightthickness=0, bd=0)
    automation = tk.Canvas(main, bg=BG, highlightthickness=0, bd=0)
    settings = tk.Canvas(main, bg=BG, highlightthickness=0, bd=0)
    app._pages = {
        "start": start,
        "tasks": tasks,
        "catch_stats": catch_stats,
        "automation": automation,
        "settings": settings,
    }

    # ================= start page =======================================
    s_header = tk.Frame(start, bg=BG)
    s_header.pack(fill=tk.X, padx=PAD, pady=(26, 8))
    tk.Label(
        s_header, text="启动", bg=BG, fg=TEXT,
        font=fnt(40, True),
    ).pack(side=tk.LEFT)
    tk.Label(
        s_header, text="运行控制与日志", bg=BG, fg=MUTED,
        font=fnt(19),
    ).pack(side=tk.LEFT, padx=(20, 0), pady=(14, 0))
    app.window_label = tk.Label(
        s_header, text="游戏窗口：检测中…", bg=BG, fg="#647386",
        font=fnt(14), wraplength=560,
    )
    app.window_label.pack(side=tk.RIGHT, pady=(14, 0))

    banner_item = start.create_image(0, 0, anchor="nw")
    banner_placeholder = start.create_rectangle(0, 0, 1, 1, fill=CARD, outline="")

    # run control card (placed by start layout handler)
    control = RoundedBox(
        start, fill=CARD, outline=BORDER, radius=16, bg=BG,
        padx=6, pady=6, auto_height=False,
    )
    ctl = tk.Frame(control.inner, bg=CARD)
    ctl.pack(fill=tk.BOTH, expand=True, padx=18, pady=16)
    tk.Label(
        ctl, text="运行控制", bg=CARD, fg=TEXT,
        font=fnt(21, True),
    ).pack(anchor=tk.W)
    status_row = tk.Frame(ctl, bg=CARD)
    status_row.pack(fill=tk.X, pady=(14, 6))
    dot = tk.Canvas(status_row, width=14, height=14, bg=CARD, highlightthickness=0)
    dot.create_oval(1, 1, 13, 13, fill="#5ad28a", outline="")
    dot.pack(side=tk.LEFT, padx=(0, 10))
    app.status_var = tk.StringVar(value="待机")
    tk.Label(
        status_row, textvariable=app.status_var, bg=CARD,
        fg="#2e9d5f" if BG == "#f5f7fb" else "#9fe89f",
        font=fnt(19),
    ).pack(side=tk.LEFT)
    app.start_catch_label = tk.Label(
        ctl, text="渔获统计：本次运行 0 · 今日 0 · 累计 0（点击查看）", bg=CARD, fg=ACCENT,
        font=fnt(14), anchor=tk.W, cursor="hand2",
    )
    app.start_catch_label.pack(anchor=tk.W, pady=(0, 12))
    app.start_catch_label.bind("<Button-1>", lambda _e: show_page("catch_stats"))
    app.start_btn = button(
        ctl, "▶  开始运行", app._start, ACCENT, ON_ACCENT, ACCENT_HOVER,
        bold=True, pady=13, size=19,
    )
    app.start_btn.pack(fill=tk.X)
    app.stop_btn = button(
        ctl, f"停止（{hotkey_hint}）", app._stop, BTN_BG, TEXT, BTN_HOVER, pady=10, size=16,
    )
    app.stop_btn.configure(state=tk.DISABLED)
    app.stop_btn.pack(fill=tk.X, pady=(10, 16))

    min_row = tk.Frame(ctl, bg=CARD)
    min_row.pack(fill=tk.X, pady=(0, 16))
    min_switch = make_toggle(
        min_row,
        app.minimize_var,
        command=lambda: app._change_setting("minimize_panel", bool(app.minimize_var.get())),
        bg=CARD, width=64, height=32,
    )
    min_switch.pack(side=tk.LEFT, padx=(0, 12))
    min_label = tk.Label(
        min_row, text="运行时最小化面板", bg=CARD, fg="#b9c6d6" if BG == "#0b0e13" else TEXT,
        font=fnt(15),
    )
    min_label.pack(side=tk.LEFT)
    min_label.bind("<Button-1>", lambda _e: min_switch.toggle())

    test_btn = button(
        ctl, "测试截屏", app._test_capture, CARD2,
        "#b9c6d6" if BG == "#0b0e13" else TEXT, SELECT_BG, pady=8, size=15,
    )
    test_btn.pack(fill=tk.X, pady=(0, 8))
    docs_btn = button(
        ctl, "点击查看文档与教程", app._open_docs, CARD2, ACCENT, SELECT_BG, pady=8, size=15,
    )
    docs_btn.pack(fill=tk.X)
    app.start_hint_label = tk.Label(
        ctl, text=f"{hotkey_hint} 可在任何时候停止", bg=CARD, fg=SUBTLE,
        font=fnt(13),
    )
    app.start_hint_label.pack(anchor=tk.W, pady=(12, 0))

    # log card
    log_card = RoundedBox(
        start, fill=CARD, outline=BORDER, radius=16, bg=BG,
        padx=6, pady=6, auto_height=False,
    )
    log_inner = tk.Frame(log_card.inner, bg=CARD)
    log_inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
    tk.Label(
        log_inner, text="运行日志", bg=CARD, fg=TEXT,
        font=fnt(20, True),
    ).pack(anchor=tk.W)
    log_body = RoundedBox(
        log_inner, fill=LOG_BG, outline=BORDER, radius=10, bg=CARD,
        padx=4, pady=4, auto_height=False,
    )
    log_body.pack(fill=tk.BOTH, expand=True, pady=(12, 0))
    app.log_text = tk.Text(
        log_body.inner, wrap=tk.WORD, state=tk.DISABLED, bg=LOG_BG, fg=LOG_FG,
        insertbackground=LOG_FG, relief=tk.FLAT, bd=0, font=("Consolas", 14),
        padx=12, pady=10,
    )
    scroll = tk.Scrollbar(
        log_body.inner, command=app.log_text.yview, bg=CARD, troughcolor=LOG_BG, width=16,
    )
    app.log_text.configure(yscrollcommand=scroll.set)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)
    app.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    def layout_start() -> None:
        try:
            W = start.winfo_width()
            H = start.winfo_height()
        except Exception:
            return
        if W < 60 or H < 60:
            return
        try:
            header_h = max(s_header.winfo_reqheight(), 70)
        except Exception:
            header_h = 90
        top = header_h + 8
        avail_w = max(200, W - 2 * PAD)
        max_banner_h = max(120, int(H * 0.28))
        bw = avail_w
        bh = int(bw * 476 / 2240) if banner_src is not None else 0
        if bh > max_banner_h:
            bh = max_banner_h
            bw = int(bh * 2240 / 476)
        bx = PAD + (avail_w - bw) // 2
        if banner_src is not None and bh > 10:
            try:
                scale = 2
                BW, BH = bw * scale, bh * scale
                canvas_img = Image.new("RGB", (BW, BH), BG)
                banner_big = banner_src.resize((BW, BH), Image.LANCZOS)
                mask = Image.new("L", (BW, BH), 0)
                ImageDraw.Draw(mask).rounded_rectangle(
                    (0, 0, BW - 1, BH - 1), radius=14 * scale, fill=255
                )
                canvas_img.paste(banner_big, (0, 0), mask)
                ImageDraw.Draw(canvas_img).rounded_rectangle(
                    (0, 0, BW - 1, BH - 1), radius=14 * scale,
                    outline=BORDER, width=scale,
                )
                banner_final = canvas_img.resize((bw, bh), Image.LANCZOS)
                photo = ImageTk.PhotoImage(banner_final)
                app._banner_img = photo
                start.itemconfigure(banner_item, image=photo, state="normal")
                start.coords(banner_item, bx, top)
                start.itemconfigure(banner_placeholder, state="hidden")
            except Exception:
                bh = 0
        if bh <= 10:
            bh = max(100, int(H * 0.16))
            bw = avail_w
            bx = PAD
            start.itemconfigure(banner_item, state="hidden")
            start.coords(banner_placeholder, bx, top, bx + bw, top + bh)
            start.itemconfigure(banner_placeholder, state="normal")
        bottom_y = top + bh + 22
        bottom_h = max(140, H - bottom_y - 30)
        cw = max(460, min(560, int(avail_w * 0.31)))
        control.place(x=PAD, y=bottom_y, width=cw, height=bottom_h)
        log_x = PAD + cw + 24
        log_w = max(220, W - PAD - log_x)
        log_card.place(x=log_x, y=bottom_y, width=log_w, height=bottom_h)

    def on_start_configure(event):
        if event.widget is start:
            layout_start()

    start.bind("<Configure>", on_start_configure)

    # ================= independent tasks page ==========================
    t_header = tk.Frame(tasks, bg=BG)
    t_header.pack(fill=tk.X, padx=PAD, pady=(26, 12))
    tk.Label(
        t_header, text="独立任务", bg=BG, fg=TEXT,
        font=fnt(40, True),
    ).pack(anchor=tk.W)
    tk.Label(
        t_header,
        text="自动咬钩/拾取/自动投喂/菜谱提示/渔获统计可独立组合；定点钓鱼在「自动化」页（菜谱提示与渔获统计均为只读，可随时同开）",
        bg=BG, fg=MUTED, font=fnt(18),
        wraplength=1400, justify=tk.LEFT,
    ).pack(anchor=tk.W, pady=(6, 0))

    def task_card(var, title, desc, key, pickup=False, parent=None):
        parent_canvas = parent or tasks
        card = RoundedBox(
            parent_canvas, fill=CARD, outline=BORDER, radius=14, bg=BG,
            padx=6, pady=6,
        )
        card.pack(fill=tk.X, padx=PAD, pady=10)
        inner = tk.Frame(card.inner, bg=CARD)
        inner.pack(fill=tk.X, padx=20, pady=12)
        switch = make_toggle(
            inner, var, command=lambda k=key: app._on_task_toggle(k),
            width=74, height=38, bg=CARD,
        )
        switch.pack(side=tk.LEFT, padx=(0, 20))
        text_box = tk.Frame(inner, bg=CARD)
        text_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        name_label = tk.Label(
            text_box, text=title, bg=CARD, fg=TEXT,
            font=fnt(21, True),
        )
        name_label.pack(anchor=tk.W)
        desc_label = tk.Label(
            text_box, text=desc, bg=CARD, fg=MUTED,
            font=fnt(15), justify=tk.LEFT, wraplength=1120,
        )
        desc_label.pack(anchor=tk.W, pady=(4, 0))
        for lab in (name_label, desc_label):
            lab.bind("<Button-1>", lambda _e, s=switch: s.toggle())
        if pickup:
            mode_box = tk.Frame(inner, bg=CARD)
            mode_box.pack(side=tk.RIGHT, padx=(18, 0))
            tk.Label(
                mode_box, text="拾取方式", bg=CARD, fg=MUTED,
                font=fnt(14),
            ).pack(anchor=tk.E)
            menu = tk.Menu(
                mode_box, tearoff=0, bg=CARD2, fg=TEXT,
                activebackground=ACCENT, activeforeground=ON_ACCENT, font=fnt(15),
            )

            def _update_opt_label(*_args):
                try:
                    opt.configure(text=f"{app.pickup_mode_var.get()}   ▾")
                except Exception:
                    pass

            def _choose_label(label):
                app.pickup_mode_var.set(label)
                _update_opt_label()
                app._on_pickup_mode_changed()

            for _label in (HOLD_LABEL, TAP_LABEL):
                menu.add_command(
                    label=_label, command=lambda l=_label: _choose_label(l)
                )

            def _popup():
                try:
                    menu.tk_popup(opt.winfo_rootx(), opt.winfo_rooty() + opt.winfo_height())
                finally:
                    try:
                        menu.grab_release()
                    except Exception:
                        pass

            opt = RoundedButton(
                mode_box,
                text=f"{app.pickup_mode_var.get()}   ▾",
                command=_popup,
                font=fnt(15),
                fill=CARD2,
                fg=TEXT,
                hover_fill=SELECT_BG,
                outline=BORDER,
                radius=10,
                padx=14,
                pady=8,
                anchor="w",
                width=260,
                canvas_bg=CARD,
            )
            opt.pack(anchor=tk.E, pady=(4, 0))

    task_card(
        app.bite_var, "自动咬钩", "检测到咬钩后点按左键（仅支持河鱼）", "bite"
    )
    task_card(
        app.pickup_var, "自动拾取", "检测到拾取按钮后按 F 键，方式由右侧选择", "pickup",
        pickup=True,
    )
    task_card(
        app.feed_var, "自动投喂",
        "HUD 可见且数字区恰好是一位 0 后 3 秒按 Z；未生效 0.6 秒后立即补按第 2 次，之后等待恢复不再连按；自动定位，可与定点钓鱼同开",
        "feed",
    )
    task_card(
        app.recipe_var, "菜谱提示",
        "检测到烹饪界面后自动识别菜名，在游戏画面直接叠加所需食材与厨具（只读，不发送按键）",
        "recipe",
    )
    task_card(
        app.catch_var, "渔获统计",
        "识别鱼获提示并参考《星布谷地鱼类图鉴》统计本次运行鱼种与稀有度；杂项单独列出（只读，不发送按键）",
        "catch",
    )

    # ================= catch stats page ================================
    c_header = tk.Frame(catch_stats, bg=BG)
    c_header.pack(fill=tk.X, padx=PAD, pady=(26, 4))
    tk.Label(
        c_header, text="渔获统计", bg=BG, fg=TEXT,
        font=fnt(40, True),
    ).pack(side=tk.LEFT)
    tk.Label(
        c_header, text="参考鱼类图鉴识别鱼种，统计本次运行稀有度", bg=BG, fg=MUTED,
        font=fnt(19),
    ).pack(side=tk.LEFT, padx=(20, 0), pady=(14, 0))
    app._catch_live_var = tk.StringVar(value="未运行")
    tk.Label(
        c_header, textvariable=app._catch_live_var, bg=BG, fg=SUBTLE,
        font=fnt(15),
    ).pack(side=tk.RIGHT, pady=(18, 0))

    c_toolbar = tk.Frame(catch_stats, bg=BG)
    c_toolbar.pack(fill=tk.X, padx=PAD, pady=(8, 12))
    tk.Label(
        c_toolbar,
        text="开启「独立任务 → 渔获统计」并点击开始运行后自动累计；仅在游戏窗口位于前台时识别。",
        bg=BG, fg=MUTED, font=fnt(15),
    ).pack(side=tk.LEFT, pady=(6, 0))
    small_button(
        c_toolbar, "打开数据目录", lambda: app._open_folder("data")
    ).pack(side=tk.RIGHT, padx=(10, 0))
    small_button(
        c_toolbar, "清空全部统计", app._clear_catch_stats, danger=True
    ).pack(side=tk.RIGHT, padx=(10, 0))
    app._catch_file_var = tk.StringVar(value="统计文件：data/catch_stats.json")
    tk.Label(
        c_toolbar, textvariable=app._catch_file_var, bg=BG, fg=SUBTLE,
        font=fnt(13),
    ).pack(side=tk.RIGHT, padx=(10, 0), pady=(6, 0))

    # summary tiles
    c_summary = tk.Frame(catch_stats, bg=BG)
    c_summary.pack(fill=tk.X, padx=PAD, pady=(0, 14))
    app._catch_summary_vars = {}
    summary_specs = [
        ("today", "今日渔获", "按本地日期自动归零"),
        ("session", "本次运行", "每次开始运行重新计数"),
        ("total", "累计渔获", "永久保存，除非手动清空"),
        ("distinct", "已收集鱼种", "累计已收录不同鱼种数"),
    ]
    for col, (key, title, hint) in enumerate(summary_specs):
        c_summary.columnconfigure(col, weight=1, uniform="catch_summary")
        tile = RoundedBox(
            c_summary, fill=CARD, outline=BORDER, radius=14, bg=BG,
            padx=5, pady=5,
        )
        tile.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 14, 0))
        inner = tk.Frame(tile.inner, bg=CARD)
        inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
        tk.Label(
            inner, text=title, bg=CARD, fg=MUTED, font=fnt(15),
        ).pack(anchor=tk.W)
        var = tk.StringVar(value="0")
        app._catch_summary_vars[key] = var
        tk.Label(
            inner, textvariable=var, bg=CARD, fg=ACCENT if key in ("today", "total") else TEXT,
            font=fnt(30, True),
        ).pack(anchor=tk.W, pady=(2, 0))
        tk.Label(
            inner, text=hint, bg=CARD, fg=SUBTLE, font=fnt(12),
        ).pack(anchor=tk.W)

    # rarity counts for the current run (unknown fish excluded from rarities)
    is_light = BG == "#f5f7fb"
    rarity_colors = {
        RARITY_ORDER[0]: TEXT,
        RARITY_ORDER[1]: "#6d3fd1" if is_light else "#b99cff",
        RARITY_ORDER[2]: "#a66a00" if is_light else "#f0c36a",
    }
    unknown_key = "__unknown__"
    unknown_color = TEXT

    c_rarity = tk.Frame(catch_stats, bg=BG)
    c_rarity.pack(fill=tk.X, padx=PAD, pady=(0, 14))
    app._catch_rarity_vars = {}
    rarity_specs = [
        (rarity, rarity, "本次运行捕获条数") for rarity in RARITY_ORDER
    ] + [(unknown_key, "杂项", "识别到但不在图鉴中")]
    for col, (key, title, hint) in enumerate(rarity_specs):
        c_rarity.columnconfigure(col, weight=1, uniform="catch_rarity")
        tile = RoundedBox(
            c_rarity, fill=CARD, outline=BORDER, radius=14, bg=BG,
            padx=5, pady=5,
        )
        tile.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 14, 0))
        inner = tk.Frame(tile.inner, bg=CARD)
        inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)
        color = unknown_color if key == unknown_key else rarity_colors.get(key, TEXT)
        tk.Label(
            inner, text=title, bg=CARD, fg=color, font=fnt(16, True),
        ).pack(anchor=tk.W)
        var = tk.StringVar(value="0")
        app._catch_rarity_vars[key] = var
        tk.Label(
            inner, textvariable=var, bg=CARD, fg=color, font=fnt(27, True),
        ).pack(anchor=tk.W, pady=(1, 0))
        tk.Label(
            inner, text=hint, bg=CARD, fg=SUBTLE, font=fnt(12),
        ).pack(anchor=tk.W)

    # body: known species (current run) | unknown species + recent catches
    c_body = tk.Frame(catch_stats, bg=BG)
    c_body.pack(fill=tk.BOTH, expand=True, padx=PAD, pady=(0, 12))
    c_body.rowconfigure(0, weight=1)
    c_body.columnconfigure(0, weight=3, uniform="catch_body")
    c_body.columnconfigure(1, weight=2, uniform="catch_body")

    right_col = tk.Frame(c_body, bg=BG)
    right_col.grid(row=0, column=1, sticky="nsew")
    right_col.columnconfigure(0, weight=1)
    right_col.rowconfigure(0, weight=1, uniform="catch_right")
    right_col.rowconfigure(1, weight=2, uniform="catch_right")

    def make_list_panel(parent, title, hint, row=0, column=0, padx=(0, 0), pady=(0, 0)):
        card = RoundedBox(
            parent, fill=CARD, outline=BORDER, radius=16, bg=BG,
            padx=6, pady=6, auto_height=False,
        )
        card.grid(
            row=row, column=column, sticky="nsew",
            padx=padx, pady=pady,
        )
        inner = tk.Frame(card.inner, bg=CARD)
        inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
        head = tk.Frame(inner, bg=CARD)
        head.pack(fill=tk.X, pady=(0, 8))
        tk.Label(head, text=title, bg=CARD, fg=TEXT, font=fnt(20, True)).pack(side=tk.LEFT)
        tk.Label(head, text=hint, bg=CARD, fg=SUBTLE, font=fnt(13)).pack(side=tk.RIGHT, pady=(6, 0))
        body = tk.Frame(inner, bg=LOG_BG)
        body.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(body, bg=LOG_BG, highlightthickness=0, bd=0)
        scroll = tk.Scrollbar(
            body, orient=tk.VERTICAL, command=canvas.yview,
            bg=CARD, troughcolor=LOG_BG, activebackground=BORDER,
            relief=tk.FLAT, bd=0, width=16,
        )
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        list_inner = tk.Frame(canvas, bg=LOG_BG)
        win_id = canvas.create_window((0, 0), window=list_inner, anchor="nw")
        list_inner.bind(
            "<Configure>",
            lambda _e, cv=canvas: cv.configure(scrollregion=cv.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e, cv=canvas, wid=win_id: cv.itemconfigure(wid, width=e.width),
        )

        def on_wheel(event, cv=canvas):
            try:
                cv.yview_scroll(int(-1 * (event.delta / 120)), "units")
            except Exception:
                pass

        canvas.bind("<MouseWheel>", on_wheel)
        list_inner.bind("<MouseWheel>", on_wheel)
        return list_inner, on_wheel

    app._catch_species_box, app._catch_species_wheel = make_list_panel(
        c_body, "鱼种统计", "仅本次运行的数据 · 按数量排序", row=0, column=0, padx=(0, 14)
    )
    app._catch_unknown_box, app._catch_unknown_wheel = make_list_panel(
        right_col, "杂项", "识别到但不在图鉴中 · 单独列出",
        row=0, column=0, pady=(0, 14),
    )
    app._catch_recent_box, app._catch_recent_wheel = make_list_panel(
        right_col, "最近渔获", "最新 30 条记录（历史保存）", row=1, column=0
    )

    c_footer = tk.Frame(catch_stats, bg=BG)
    c_footer.pack(fill=tk.X, padx=PAD, pady=(0, 18))
    tk.Label(
        c_footer,
        text="提示：鱼名按 data/fish_encyclopedia.json（139 种鱼及稀有度）匹配；不在图鉴中的鱼种单独列为「杂项」，不计入稀有度。",
        bg=BG, fg=SUBTLE, font=fnt(13),
    ).pack(anchor=tk.W)

    def _bind_wheel_tree(widget, handler):
        try:
            widget.bind("<MouseWheel>", handler)
        except Exception:
            pass
        for child in widget.winfo_children():
            _bind_wheel_tree(child, handler)

    def refresh_catch_page() -> None:
        try:
            snap = app.catch_store.snapshot()
        except Exception:
            return
        if hasattr(app, "_catch_summary_vars"):
            app._catch_summary_vars["today"].set(str(snap["today_total"]))
            app._catch_summary_vars["session"].set(str(snap["session_total"]))
            app._catch_summary_vars["total"].set(str(snap["total"]))
            app._catch_summary_vars["distinct"].set(str(snap["distinct"]))
        if hasattr(app, "_catch_rarity_vars"):
            rarity_map = snap.get("session_by_rarity", {})
            for rarity in RARITY_ORDER:
                if rarity in app._catch_rarity_vars:
                    app._catch_rarity_vars[rarity].set(
                        str(int(rarity_map.get(rarity, 0)))
                    )
            if unknown_key in app._catch_rarity_vars:
                app._catch_rarity_vars[unknown_key].set(
                    str(int(snap.get("session_unknown_total", 0)))
                )
        monitoring = bool(app.running and app._catch_enabled)
        if hasattr(app, "_catch_live_var"):
            app._catch_live_var.set(
                "渔获统计运行中" if monitoring else "渔获统计未运行"
            )
        if hasattr(app, "_catch_file_var"):
            try:
                rel = Path(snap.get("path", "")).relative_to(ROOT)
                app._catch_file_var.set(f"统计文件：{rel.as_posix()}")
            except Exception:
                app._catch_file_var.set(f"统计文件：{snap.get('path', '')}")
        if hasattr(app, "start_catch_label"):
            try:
                app.start_catch_label.configure(
                    text=(
                        f"渔获统计：本次运行 {snap['session_total']} · 今日 {snap['today_total']}"
                        f" · 累计 {snap['total']}（点击查看）"
                    )
                )
            except Exception:
                pass

        species_box = getattr(app, "_catch_species_box", None)
        if species_box is not None:
            try:
                if not species_box.winfo_exists():
                    return
            except Exception:
                return
            for child in list(species_box.winfo_children()):
                child.destroy()

            def add_species_row(
                parent,
                idx: int,
                name: str,
                count: int,
                max_count: int,
                rarity: str,
            ) -> None:
                row_bg = LOG_BG if idx % 2 == 0 else CARD2
                row = tk.Frame(parent, bg=row_bg)
                row.pack(fill=tk.X, padx=4, pady=2)
                tk.Label(
                    row, text=f"{idx + 1}.  {name}", bg=row_bg, fg=TEXT,
                    font=fnt(16), anchor=tk.W, width=17,
                ).pack(side=tk.LEFT, padx=(10, 4), pady=8)
                tk.Label(
                    row, text=rarity, bg=row_bg, fg=rarity_colors.get(rarity, TEXT),
                    font=fnt(13, True), anchor=tk.W, width=10,
                ).pack(side=tk.LEFT, padx=(0, 4))
                bar_w = 150
                bar = tk.Canvas(
                    row, width=bar_w, height=10, bg=row_bg,
                    highlightthickness=0, bd=0,
                )
                bar.pack(side=tk.LEFT, padx=(2, 10))
                width_px = max(6, int(bar_w * count / max_count))
                bar.create_rectangle(0, 1, width_px, 9, fill=ACCENT, outline="")
                tk.Label(
                    row, text=f"×{count}", bg=row_bg, fg=TEXT,
                    font=fnt(16, True), anchor=tk.E, width=6,
                ).pack(side=tk.RIGHT, padx=(4, 12), pady=8)

            known_rows = snap.get("session_known_by_fish", [])
            unknown_rows = snap.get("session_unknown_by_fish", [])
            if not known_rows and not unknown_rows:
                tk.Label(
                    species_box,
                    text="本次运行暂无渔获记录\n开启渔获统计并开始运行后，识别到的鱼种会显示在这里。",
                    bg=LOG_BG, fg=SUBTLE, font=fnt(15), justify=tk.LEFT, padx=18, pady=20,
                ).pack(anchor=tk.W)
            elif not known_rows:
                tk.Label(
                    species_box, text="本次运行暂无已收录鱼种",
                    bg=LOG_BG, fg=SUBTLE, font=fnt(15), justify=tk.LEFT, padx=18, pady=14,
                ).pack(anchor=tk.W)
            else:
                max_count = max(int(item["count"]) for item in known_rows) or 1
                for idx, item in enumerate(known_rows):
                    rarity = str(item.get("rarity", ""))
                    add_species_row(
                        species_box,
                        idx,
                        str(item["name"]),
                        int(item["count"]),
                        max_count,
                        rarity,
                    )

        unknown_box = getattr(app, "_catch_unknown_box", None)
        if unknown_box is not None:
            try:
                if not unknown_box.winfo_exists():
                    return
            except Exception:
                return
            for child in list(unknown_box.winfo_children()):
                child.destroy()
            unknown_rows = snap.get("session_unknown_by_fish", [])
            if not unknown_rows:
                tk.Label(
                    unknown_box, text="本次运行没有杂项",
                    bg=LOG_BG, fg=SUBTLE, font=fnt(14), justify=tk.LEFT, padx=18, pady=14,
                ).pack(anchor=tk.W)
            else:
                for idx, item in enumerate(unknown_rows):
                    row_bg = LOG_BG if idx % 2 == 0 else CARD2
                    row = tk.Frame(unknown_box, bg=row_bg)
                    row.pack(fill=tk.X, padx=4, pady=2)
                    tk.Label(
                        row, text=f"{idx + 1}.  {item['name']}", bg=row_bg, fg=TEXT,
                        font=fnt(15), anchor=tk.W,
                    ).pack(side=tk.LEFT, padx=(10, 4), pady=7)
                    tk.Label(
                        row, text=f"×{int(item['count'])}", bg=row_bg, fg=TEXT,
                        font=fnt(15, True), anchor=tk.E, width=5,
                    ).pack(side=tk.RIGHT, padx=(4, 10), pady=7)
                    tk.Label(
                        row, text="杂项", bg=row_bg, fg=TEXT,
                        font=fnt(12, True), anchor=tk.W,
                    ).pack(side=tk.RIGHT, padx=(4, 4))

        recent_box = getattr(app, "_catch_recent_box", None)
        if recent_box is not None:
            try:
                if not recent_box.winfo_exists():
                    return
            except Exception:
                return
            for child in list(recent_box.winfo_children()):
                child.destroy()
            recent = snap.get("recent", [])
            if not recent:
                tk.Label(
                    recent_box, text="暂无最近渔获记录",
                    bg=LOG_BG, fg=SUBTLE, font=fnt(15), justify=tk.LEFT, padx=18, pady=20,
                ).pack(anchor=tk.W)
            else:
                for idx, item in enumerate(recent):
                    row_bg = LOG_BG if idx % 2 == 0 else CARD2
                    row = tk.Frame(recent_box, bg=row_bg)
                    row.pack(fill=tk.X, padx=4, pady=2)
                    stamp = str(item.get("time", ""))
                    short_time = stamp[5:16] if len(stamp) >= 16 else stamp
                    tk.Label(
                        row, text=short_time, bg=row_bg, fg=MUTED,
                        font=fnt(13), width=13, anchor=tk.W,
                    ).pack(side=tk.LEFT, padx=(10, 6), pady=8)
                    tk.Label(
                        row, text=f"+1  {item.get('name', '')}", bg=row_bg, fg=TEXT,
                        font=fnt(15, True), anchor=tk.W,
                    ).pack(side=tk.LEFT)
                    item_rarity = str(item.get("rarity", "") or "")
                    if item_rarity:
                        tag_text, tag_color = item_rarity, rarity_colors.get(item_rarity, TEXT)
                    elif not item.get("known", True):
                        tag_text, tag_color = "杂项", TEXT
                    else:
                        tag_text, tag_color = "", ""
                    if tag_text:
                        tk.Label(
                            row, text=tag_text, bg=row_bg, fg=tag_color,
                            font=fnt(12, True), anchor=tk.W,
                        ).pack(side=tk.LEFT, padx=(8, 0))
        # 刷新后给列表内所有控件重新挂上滚轮事件。
        _bind_wheel_tree(species_box, app._catch_species_wheel)
        _bind_wheel_tree(unknown_box, app._catch_unknown_wheel)
        _bind_wheel_tree(recent_box, app._catch_recent_wheel)

    app._refresh_catch_page = refresh_catch_page
    refresh_catch_page()

    # ================= automation page =================================
    a_header = tk.Frame(automation, bg=BG)
    a_header.pack(fill=tk.X, padx=PAD, pady=(26, 12))
    tk.Label(
        a_header, text="自动化", bg=BG, fg=TEXT,
        font=fnt(40, True),
    ).pack(anchor=tk.W)
    tk.Label(
        a_header,
        text="完整自动流程：定点钓鱼会识别鱼影并控制鼠标/视角，开启时会关闭自动咬钩/拾取；自动投喂、菜谱提示、渔获统计可同时运行",
        bg=BG, fg=MUTED, font=fnt(18),
        wraplength=1400, justify=tk.LEFT,
    ).pack(anchor=tk.W, pady=(6, 0))
    task_card(
        app.point_var, "定点钓鱼",
        "完整自动找鱼、转向、抛竿、咬钩、收竿（会关闭自动咬钩/拾取；自动投喂、菜谱提示、渔获统计可同时运行）",
        "point", parent=automation,
    )

    # ================= settings page ===================================
    st_header = tk.Frame(settings, bg=BG)
    st_header.pack(fill=tk.X, padx=PAD, pady=(26, 14))
    tk.Label(
        st_header, text="设置", bg=BG, fg=TEXT,
        font=fnt(40, True),
    ).pack(side=tk.LEFT)
    tk.Label(
        st_header, text="所有修改自动保存", bg=BG, fg=SUBTLE,
        font=fnt(14),
    ).pack(side=tk.RIGHT, pady=(20, 0))

    st_body = RoundedBox(
        settings, fill=CARD2, outline=BORDER, radius=18, bg=BG,
        padx=6, pady=6, auto_height=False,
    )
    st_body.pack(fill=tk.BOTH, expand=True, padx=PAD, pady=(0, 34))

    st_nav = tk.Frame(st_body.inner, bg=CARD2, width=230)
    st_nav.pack(side=tk.LEFT, fill=tk.Y, padx=(10, 12), pady=10)
    st_nav.pack_propagate(False)

    st_content = tk.Frame(st_body.inner, bg=CARD2)
    st_content.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 4), pady=(10, 6))
    st_canvas = tk.Canvas(st_content, bg=CARD2, highlightthickness=0, bd=0)
    st_scroll = tk.Scrollbar(
        st_content, orient=tk.VERTICAL, command=st_canvas.yview,
        bg=CARD, troughcolor=CARD2, activebackground=BORDER, relief=tk.FLAT, bd=0, width=16,
    )
    st_canvas.configure(yscrollcommand=st_scroll.set)
    st_scroll.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
    st_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    st_inner = tk.Frame(st_canvas, bg=CARD2)
    st_win = st_canvas.create_window((0, 0), window=st_inner, anchor="nw")
    st_inner.bind("<Configure>", lambda _e: st_canvas.configure(scrollregion=st_canvas.bbox("all")))
    st_canvas.bind("<Configure>", lambda e: st_canvas.itemconfigure(st_win, width=e.width))

    SETTINGS_TABS = [
        ("appearance", "外观"),
        ("tasks", "任务设置"),
        ("general", "通用"),
        ("hotkeys", "快捷键"),
        ("about", "关于"),
        ("debug", "调试"),
    ]
    tab_buttons: dict[str, RoundedButton] = {}
    for key, label in SETTINGS_TABS:
        tb = button(
            st_nav, label, lambda k=key: show_settings_tab(k),
            CARD2, MUTED, SELECT_BG, anchor="w", pady=12, padx=18, size=16, radius=10,
        )
        tb.pack(fill=tk.X, pady=3)
        tab_buttons[key] = tb

    # ---- shared settings widgets ----
    def make_card(parent, title: str | None = None, desc: str | None = None):
        outer = RoundedBox(
            parent, fill=CARD, outline=BORDER, radius=14, bg=CARD2,
            padx=6, pady=6,
        )
        outer.pack(fill=tk.X, pady=(0, 14))
        inner = tk.Frame(outer.inner, bg=CARD)
        inner.pack(fill=tk.X, padx=18, pady=12)
        if title:
            tk.Label(
                inner, text=title, bg=CARD, fg=TEXT,
                font=fnt(20, True),
            ).pack(anchor=tk.W)
        if desc:
            desc_lab = tk.Label(
                inner, text=desc, bg=CARD, fg=MUTED,
                font=fnt(14), justify=tk.LEFT, anchor=tk.W, wraplength=680,
            )
            desc_lab.pack(anchor=tk.W, fill=tk.X, pady=(4, 10))
            inner.bind(
                "<Configure>",
                lambda e, lab=desc_lab: lab.configure(wraplength=max(240, e.width - 4)),
                add="+",
            )
        return inner

    def card_row(parent, title: str, desc: str, build_control=None):
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill=tk.X, pady=10)
        left = tk.Frame(row, bg=CARD)
        left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            left, text=title, bg=CARD, fg=TEXT,
            font=fnt(17, True),
        ).pack(anchor=tk.W)
        if desc:
            desc_lab = tk.Label(
                left, text=desc, bg=CARD, fg=MUTED,
                font=fnt(14), justify=tk.LEFT, wraplength=620,
            )
            desc_lab.pack(anchor=tk.W, pady=(3, 0))
            left.bind(
                "<Configure>",
                lambda e, lab=desc_lab: lab.configure(wraplength=max(220, e.width - 6)),
                add="+",
            )
        if build_control is not None:
            right = tk.Frame(row, bg=CARD)
            right.pack(side=tk.RIGHT, padx=(18, 0))
            build_control(right)
        return row

    def make_segmented(parent, options, current, on_pick):
        box = RoundedBox(
            parent, fill=CARD2, outline=BORDER, radius=10, bg=CARD,
            padx=3, pady=3, auto_height=True,
        )
        inner = tk.Frame(box.inner, bg=CARD2)
        inner.pack(fill=tk.X)
        for val, label in options:
            selected = val == current
            fill = ACCENT if selected else CARD2
            b = RoundedButton(
                inner,
                text=label,
                command=lambda v=val: on_pick(v),
                font=fnt(14, selected),
                fill=fill,
                fg=ON_ACCENT if selected else TEXT,
                hover_fill=ACCENT if selected else SELECT_BG,
                outline=fill,
                radius=8,
                padx=15,
                pady=7,
                canvas_bg=CARD2,
            )
            b.pack(side=tk.LEFT)
        return box

    # ---- appearance tab ----
    def build_appearance_tab(parent):
        card = make_card(parent, "主题", "切换后立即生效并自动保存，适合不同光线环境。")
        card_row(
            card,
            "界面主题",
            "深色（默认）：更低亮度，适合夜间和游戏场景。\n浅色：更明亮清晰。",
            lambda box: make_segmented(
                box,
                [("dark", "深色"), ("light", "浅色")],
                app._settings.get("theme", "dark"),
                lambda v: app._change_setting("theme", v),
            ).pack(),
        )

        card = make_card(parent, "界面主色", "用于按钮、选中项与开关高亮，立即生效。")
        grid = tk.Frame(card, bg=CARD)
        grid.pack(fill=tk.X, pady=(6, 0))
        current = app._settings.get("accent", "blue")
        for idx, (key, name, hexv) in enumerate(ACCENT_CHOICES):
            selected = key == current
            b = RoundedButton(
                grid, text="●  " + name,
                command=lambda v=key: app._change_setting("accent", v),
                font=fnt(15, selected),
                fill=SELECT_BG if selected else CARD2,
                fg=hexv,
                hover_fill=SELECT_BG,
                outline=ACCENT if selected else BORDER,
                radius=10,
                padx=16,
                pady=10,
                canvas_bg=CARD,
            )
            b.grid(row=idx // 3, column=idx % 3, sticky="ew", padx=(0, 10), pady=6)
        for col in range(3):
            grid.columnconfigure(col, weight=1)

        note = make_card(
            parent, "显示说明",
            "主题与界面主色会保存在 config/ui.json 的 settings 中，下次启动自动恢复。"
        )
        return note

    # ---- task settings tab ----
    def build_tasks_tab(parent):
        card = make_card(parent, "自动拾取")
        card_row(
            card,
            "拾取方式",
            "长按 F 键：按住 F 直到拾取完成。\n点按 F 键：只按一下 F。",
            lambda box: make_segmented(
                box,
                [("hold", "长按 F 键"), ("tap", "点按 F 键")],
                app._pickup_mode,
                lambda v: app._set_pickup_mode(v),
            ).pack(),
        )

        card = make_card(parent, "自动投喂")
        hint = app._get_feed_hint()
        card_row(
            card,
            "HUD 锚点位置",
            f"当前：{hint[0]}, {hint[1]}。自动投喂会自行跟随徽章移动；如定位异常可重置为默认 "
            f"{1623}, 1008。",
            lambda box: small_button(box, "重置默认位置", app._reset_feed_hint).pack(),
        )
        tk.Label(
            card, text="扫描间隔固定为 0.2 秒（5 Hz），无需手动设置。",
            bg=CARD, fg=SUBTLE, font=fnt(13),
        ).pack(anchor=tk.W, pady=(2, 4))

        card = make_card(parent, "定点钓鱼")
        card_row(
            card,
            "点位与模型配置",
            "打开 point_fishing/auto_fish_config.json，可调整扫描像素、抛竿/收竿延时等参数。",
            lambda box: small_button(
                box, "打开配置文件", lambda: app._open_path(ROOT / "point_fishing" / "auto_fish_config.json")
            ).pack(),
        )
        card_row(
            card,
            "运行日志",
            "查看定点钓鱼每次运行的截图与日志。",
            lambda box: small_button(
                box, "打开日志目录", lambda: app._open_folder("point_fishing/auto_fish_logs")
            ).pack(),
        )

        card = make_card(parent, "菜谱提示")
        card_row(
            card,
            "识别数据",
            "本地 RapidOCR + 菜谱模糊匹配，仅在识别到匹配菜名时显示卡片，不发送按键。",
            lambda box: small_button(
                box, "打开数据目录", lambda: app._open_folder("data")
            ).pack(),
        )

        card = make_card(parent, "渔获统计")
        card_row(
            card,
            "统计记录",
            "自动统计今日、本次运行与累计渔获，并保存最近 30 条记录；「鱼种统计」只显示本次运行的数据，杂项单独列出。数据保存在 data/catch_stats.json。",
            lambda box: small_button(
                box, "清空全部统计", app._clear_catch_stats, danger=True
            ).pack(),
        )
        card_row(
            card,
            "识别数据",
            "鱼获提示模板位于 templates/catch，鱼类图鉴（139 种鱼及稀有度）位于 data/fish_encyclopedia.json；相关阈值可在 config/default.json 的 catch 段调整。",
            lambda box: small_button(
                box, "打开数据目录", lambda: app._open_folder("data")
            ).pack(),
        )

    # ---- general tab ----
    def build_general_tab(parent):
        card = make_card(parent, "启动与运行", "控制启动后的默认行为，所有开关自动保存。")
        remember_var = tk.BooleanVar(value=bool(app._settings.get("remember_tasks", True)))
        card_row(
            card,
            "记住任务开关状态",
            "开启：退出时保存六个任务的开关，下次启动恢复（只恢复开关，不自动开始）。\n"
            "关闭：每次启动六个任务全部为关闭。",
            lambda box: make_toggle(
                box, remember_var, command=lambda: app._change_setting(
                    "remember_tasks", bool(remember_var.get())
                ), width=60, height=30
            ).pack(),
        )
        card_row(
            card,
            "开始运行后最小化面板",
            "普通任务开始运行后自动最小化主面板；与启动页开关同步。",
            lambda box: make_toggle(
                box, app.minimize_var, command=lambda: app._change_setting(
                    "minimize_panel", bool(app.minimize_var.get())
                ), width=60, height=30
            ).pack(),
        )
        confirm_var = tk.BooleanVar(value=bool(app._settings.get("confirm_exit_running", True)))
        card_row(
            card,
            "运行中退出需要确认",
            "任务正在运行时关闭窗口，先弹出确认框避免误触。",
            lambda box: make_toggle(
                box, confirm_var, command=lambda: app._change_setting(
                    "confirm_exit_running", bool(confirm_var.get())
                ), width=60, height=30
            ).pack(),
        )

        card = make_card(parent, "使用须知与功能引导")
        card_row(
            card,
            "使用须知与防骗声明",
            "查看首次使用须知、免责声明、防骗声明与创作者信息。",
            lambda box: small_button(box, "查看声明", app._show_notice_again).pack(),
        )
        card_row(
            card,
            "重置功能引导",
            "清除各功能的新手引导记录；下次首次开启对应功能时会再次弹出引导。",
            lambda box: small_button(box, "重置引导", app._reset_feature_guides).pack(),
        )
        card_row(
            card,
            "创作者",
            CREATOR_LINE,
            None,
        )

        card = make_card(parent, "目录")
        card_row(
            card,
            "配置文件目录",
            str(ROOT / "config"),
            lambda box: small_button(box, "打开配置目录", lambda: app._open_folder("config")).pack(),
        )
        card_row(
            card,
            "程序目录",
            str(ROOT),
            lambda box: small_button(box, "打开程序目录", lambda: app._open_folder("")).pack(),
        )

    # ---- hotkeys tab ----
    def build_hotkeys_tab(parent):
        card = make_card(
            parent, "全局快捷键",
            "通过系统键盘钩子监听，游戏在前台时同样生效；修改后立即生效并自动保存。",
        )
        card_row(
            card,
            "停止任务快捷键",
            "运行中按下即可停止当前任务（默认 F12）。",
            lambda box: make_segmented(
                box,
                [(k, k) for k in ("F12", "F11", "F10", "F9")],
                app._settings.get("stop_hotkey", "F12"),
                lambda v: app._change_setting("stop_hotkey", v, refresh_tab="hotkeys"),
            ).pack(),
        )
        card_row(
            card,
            "开始任务快捷键",
            "未运行时按下等同于点击「开始运行」；默认关闭（无）。",
            lambda box: make_segmented(
                box,
                [(k, k) for k in ("无", "F9", "F10", "F11")],
                app._settings.get("start_hotkey", "无"),
                lambda v: app._change_setting("start_hotkey", v, refresh_tab="hotkeys"),
            ).pack(),
        )
        card_row(
            card,
            "恢复默认快捷键",
            "停止：F12，开始：无。",
            lambda box: small_button(
                box, "恢复默认",
                lambda: (
                    app._change_setting("stop_hotkey", "F12"),
                    app._change_setting("start_hotkey", "无", refresh_tab="hotkeys"),
                ),
            ).pack(),
        )
        tk.Label(
            card,
            text="若开始快捷键与停止快捷键冲突，程序会自动把开始快捷键设为「无」。",
            bg=CARD, fg=SUBTLE, font=fnt(13),
        ).pack(anchor=tk.W, pady=(4, 0))

    # ---- about tab ----
    def build_about_tab(parent):
        head = RoundedBox(
            parent, fill=CARD, outline=BORDER, radius=14, bg=CARD2,
            padx=6, pady=6,
        )
        head.pack(fill=tk.X, pady=(0, 14))
        inner = tk.Frame(head.inner, bg=CARD)
        inner.pack(fill=tk.X, padx=18, pady=14)
        if app._logo_img is not None:
            tk.Label(inner, image=app._logo_img, bg=CARD, bd=0).pack(side=tk.LEFT, padx=(0, 18))
        title_box = tk.Frame(inner, bg=CARD)
        title_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        line = tk.Frame(title_box, bg=CARD)
        line.pack(anchor=tk.W)
        tk.Label(
            line, text="BetterPP", bg=CARD, fg=TEXT,
            font=fnt(28, True),
        ).pack(side=tk.LEFT)
        badge_box = RoundedBox(
            line, fill=SELECT_BG, outline=SELECT_BG, radius=8, bg=CARD,
            padx=1, pady=1,
        )
        badge_box.pack(side=tk.LEFT, padx=(10, 0), pady=(8, 0))
        tk.Label(
            badge_box.inner, text="v1.2", bg=SELECT_BG, fg=ACCENT,
            font=fnt(13, True), padx=7, pady=2,
        ).pack()
        tk.Label(
            title_box, text="《星布谷地》桌面自动化与辅助小助手", bg=CARD, fg=MUTED,
            font=fnt(14),
        ).pack(anchor=tk.W, pady=(4, 0))
        tk.Label(
            title_box, text=CREATOR_LINE, bg=CARD, fg=ACCENT,
            font=fnt(13, True),
        ).pack(anchor=tk.W, pady=(2, 0))
        btns = tk.Frame(inner, bg=CARD)
        btns.pack(side=tk.RIGHT)
        small_button(btns, "查看使用说明", app._open_docs).pack(side=tk.TOP, pady=(0, 8))
        small_button(btns, "打开程序目录", lambda: app._open_folder("")).pack(side=tk.TOP)

        free_box = RoundedBox(
            parent, fill=DANGER_BG, outline=DANGER_BORDER, radius=14,
            bg=CARD2, padx=6, pady=6,
        )
        free_box.pack(fill=tk.X, pady=(0, 14))
        card = tk.Frame(free_box.inner, bg=DANGER_BG)
        card.pack(fill=tk.X, padx=18, pady=10)
        tk.Label(
            card, text=FREE_NOTICE_TITLE, bg=DANGER_BG, fg=DANGER_FG,
            font=fnt(19, True),
        ).pack(anchor=tk.W, pady=(0, 4))
        notice_lab = tk.Label(
            card, text=FREE_NOTICE_TEXT, bg=DANGER_BG, fg=TEXT,
            font=fnt(14), justify=tk.LEFT, anchor=tk.W, wraplength=740,
        )
        notice_lab.pack(anchor=tk.W, fill=tk.X)
        card.bind(
            "<Configure>",
            lambda e, lab=notice_lab: lab.configure(wraplength=max(280, e.width - 4)),
            add="+",
        )

        disc_box = RoundedBox(
            parent, fill=WARN_BG, outline=WARN_BORDER, radius=14,
            bg=CARD2, padx=6, pady=6,
        )
        disc_box.pack(fill=tk.X, pady=(0, 14))
        card = tk.Frame(disc_box.inner, bg=WARN_BG)
        card.pack(fill=tk.X, padx=18, pady=10)
        tk.Label(
            card, text=DISCLAIMER_TITLE, bg=WARN_BG, fg=WARN_FG,
            font=fnt(19, True),
        ).pack(anchor=tk.W, pady=(0, 4))
        disc_lab = tk.Label(
            card, text=DISCLAIMER_TEXT, bg=WARN_BG, fg=TEXT,
            font=fnt(14), justify=tk.LEFT, anchor=tk.W, wraplength=740,
        )
        disc_lab.pack(anchor=tk.W, fill=tk.X)
        card.bind(
            "<Configure>",
            lambda e, lab=disc_lab: lab.configure(wraplength=max(280, e.width - 4)),
            add="+",
        )

        card = make_card(parent, "关于本工具")
        for key, val in [
            ("版本", "BetterPP v1.2"),
            ("创作者", "B站 UP 主 @善恶潮汐"),
            ("运行方式", "外部截图识别 + 模拟键鼠，不读取/写入游戏内存，不注入游戏进程"),
            ("菜谱数据", "本地 data/recipes.json（137 道菜，来源：星布谷地菜谱_精简版）"),
            ("渔获数据", "本地 data/catch_stats.json + data/fish_encyclopedia.json（139 种鱼及稀有度）"),
            ("使用说明", "启动页“点击查看文档与教程”，或上方“查看使用说明”按钮"),
        ]:
            row = tk.Frame(card, bg=CARD)
            row.pack(fill=tk.X, pady=5)
            tk.Label(
                row, text=key, bg=CARD, fg=MUTED, width=11, anchor=tk.W,
                font=fnt(14),
            ).pack(side=tk.LEFT)
            val_lab = tk.Label(
                row, text=val, bg=CARD, fg=TEXT, anchor=tk.W, justify=tk.LEFT,
                wraplength=700, font=fnt(14),
            )
            val_lab.pack(side=tk.LEFT, fill=tk.X, expand=True)
            row.bind(
                "<Configure>",
                lambda e, lab=val_lab: lab.configure(wraplength=max(240, e.width - 130)),
                add="+",
            )

    # ---- debug tab ----
    def build_debug_tab(parent):
        card = make_card(parent, "版本与环境信息")
        info_rows = [
            ("BetterPP", "v1.2"),
            ("创作者", "B站 UP 主 @善恶潮汐"),
            ("Python", platform.python_version()),
            ("系统", platform.platform()),
            ("程序目录", str(ROOT)),
            ("配置目录", str(ROOT / "config")),
            ("日志目录", str(ROOT / "logs")),
        ]
        for key, val in info_rows:
            row = tk.Frame(card, bg=CARD)
            row.pack(fill=tk.X, pady=4)
            tk.Label(
                row, text=key, bg=CARD, fg=MUTED, width=11, anchor=tk.W,
                font=fnt(14),
            ).pack(side=tk.LEFT)
            val_lab = tk.Label(
                row, text=val, bg=CARD, fg=TEXT, anchor=tk.W, justify=tk.LEFT,
                wraplength=700, font=fnt(14),
            )
            val_lab.pack(side=tk.LEFT, fill=tk.X, expand=True)
            row.bind(
                "<Configure>",
                lambda e, lab=val_lab: lab.configure(wraplength=max(240, e.width - 130)),
                add="+",
            )
        btn_row = tk.Frame(card, bg=CARD)
        btn_row.pack(fill=tk.X, pady=(14, 0))
        small_button(btn_row, "打开程序目录", lambda: app._open_folder("")).pack(side=tk.LEFT, padx=(0, 10))
        small_button(btn_row, "打开配置目录", lambda: app._open_folder("config")).pack(side=tk.LEFT, padx=(0, 10))
        small_button(btn_row, "打开日志目录", lambda: app._open_folder("logs")).pack(side=tk.LEFT)

        card = make_card(parent, "本地存储与日志", "可清理 logs 目录下的历史日志文件，不影响设置与菜谱数据。")
        log_size = _dir_size_text(ROOT / "logs")
        card_row(
            card,
            "日志占用",
            f"logs 目录：{log_size}",
            lambda box: small_button(box, "清理日志文件", app._clear_logs, danger=True).pack(),
        )
        card_row(
            card,
            "配置与数据",
            f"config：{_dir_size_text(ROOT / 'config')}",
            lambda box: small_button(box, "打开配置目录", lambda: app._open_folder("config")).pack(),
        )
        card = make_card(parent, "调试采样")
        tk.Label(
            card,
            text="自动投喂调试采样由 config/default.json 中 feed.debug_sampling 控制（默认关闭），修改后重启程序生效。",
            bg=CARD, fg=MUTED, font=fnt(14),
            justify=tk.LEFT, wraplength=980,
        ).pack(anchor=tk.W)

    builders = {
        "appearance": build_appearance_tab,
        "tasks": build_tasks_tab,
        "general": build_general_tab,
        "hotkeys": build_hotkeys_tab,
        "about": build_about_tab,
        "debug": build_debug_tab,
    }

    def _bind_wheel(widget):
        def on_wheel(event):
            try:
                st_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            except Exception:
                pass

        try:
            widget.bind("<MouseWheel>", on_wheel, add="+")
        except Exception:
            pass
        for child in widget.winfo_children():
            _bind_wheel(child)

    def show_settings_tab(key: str) -> None:
        if key not in builders:
            key = "appearance"
        app._settings_tab = key
        for child in st_inner.winfo_children():
            child.destroy()
        for k, btn in tab_buttons.items():
            if k == key:
                btn.configure(
                    fill=SELECT_BG, fg=ACCENT, hover_fill=SELECT_BG,
                    outline=SELECT_BG, font=fnt(16, True),
                )
            else:
                btn.configure(
                    fill=CARD2, fg=MUTED, hover_fill=SELECT_BG,
                    outline=CARD2, font=fnt(16),
                )
        builders[key](st_inner)
        st_canvas.yview_moveto(0)
        _bind_wheel(st_inner)

    app._show_settings_tab = show_settings_tab
    app._show_page = show_page
    show_page("start")
    show_settings_tab(app._settings_tab)
    root.after(80, layout_start)