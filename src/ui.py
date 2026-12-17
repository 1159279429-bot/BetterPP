"""BetterPP dark dashboard: sidebar + start page + independent tasks page."""
from __future__ import annotations

import tkinter as tk

from PIL import Image, ImageTk

from .config import ROOT
from .widgets import ToggleSwitch

BG = "#0b0e13"
SIDEBAR = "#0f1218"
CARD = "#151a22"
CARD2 = "#10151d"
BORDER = "#232c39"
TEXT = "#e8eef5"
MUTED = "#8a98a9"
ACCENT = "#4ab3f4"

HOLD_LABEL = "长按 F 键模式"
TAP_LABEL = "点按 F 键模式"


def build_ui(app) -> None:
    root = app.root
    root.configure(bg=BG)

    def button(parent, text, command, bg, fg, active, bold=False, pady=8, anchor="center", **kw):
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=active,
            activeforeground=fg,
            disabledforeground="#586576",
            relief=tk.FLAT,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
            anchor=anchor,
            font=("Microsoft YaHei UI", 13, "bold" if bold else "normal"),
            pady=pady,
            **kw,
        )

    # -- assets -----------------------------------------------------------
    app._logo_img = None
    app._banner_img = None
    try:
        icon = Image.open(ROOT / "assets" / "app_icon_128.png").convert("RGBA")
        app._logo_img = ImageTk.PhotoImage(icon.resize((42, 42), Image.LANCZOS))
        app._window_icon = ImageTk.PhotoImage(icon.resize((64, 64), Image.LANCZOS))
        root.iconphoto(True, app._window_icon)
    except Exception:
        pass

    # -- create switches --------------------------------------------------
    app.bite_var = tk.BooleanVar(value=True)
    app.point_var = tk.BooleanVar(value=False)
    app.gather_var = tk.BooleanVar(value=False)
    app.bug_var = tk.BooleanVar(value=False)
    app.pickup_var = tk.BooleanVar(value=False)
    app.feed_var = tk.BooleanVar(value=False)
    app.minimize_var = tk.BooleanVar(value=True)
    app.pickup_mode_var = tk.StringVar(
        value=TAP_LABEL if getattr(app, "_pickup_mode", "hold") == "tap" else HOLD_LABEL
    )
    app.feed_scan_var = tk.StringVar(
        value=f"{getattr(app, '_feed_scan_interval', 0.5):.2f}"
    )

    # -- sidebar ----------------------------------------------------------
    sidebar = tk.Frame(root, bg=SIDEBAR, width=200, highlightbackground=BORDER, highlightthickness=0)
    sidebar.pack(side=tk.LEFT, fill=tk.Y)
    sidebar.pack_propagate(False)

    brand = tk.Frame(sidebar, bg=SIDEBAR)
    brand.pack(fill=tk.X, padx=18, pady=(20, 18))
    if app._logo_img is not None:
        tk.Label(brand, image=app._logo_img, bg=SIDEBAR, bd=0).pack(side=tk.LEFT, padx=(0, 10))
    brand_text = tk.Frame(brand, bg=SIDEBAR)
    brand_text.pack(side=tk.LEFT)
    tk.Label(
        brand_text, text="BetterPP", bg=SIDEBAR, fg=TEXT,
        font=("Microsoft YaHei UI", 19, "bold"),
    ).pack(anchor=tk.W)
    tk.Label(
        brand_text, text="Better Petit Planet", bg=SIDEBAR, fg=MUTED,
        font=("Microsoft YaHei UI", 10),
    ).pack(anchor=tk.W)
    tk.Frame(sidebar, bg=BORDER, height=1).pack(fill=tk.X, padx=16, pady=(0, 12))

    app._pages: dict[str, tk.Frame] = {}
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
                btn.configure(bg="#1a2430", fg=TEXT)
                bar.configure(bg=ACCENT)
            else:
                btn.configure(bg=SIDEBAR, fg=MUTED)
                bar.configure(bg=SIDEBAR)
        app._page = name

    def nav_item(label: str, key: str):
        row = tk.Frame(sidebar, bg=SIDEBAR)
        row.pack(fill=tk.X)
        bar = tk.Frame(row, width=3, bg=SIDEBAR)
        bar.pack(side=tk.LEFT, fill=tk.Y)
        btn = button(
            row, label, lambda: show_page(key), SIDEBAR, MUTED, "#1a2430",
            anchor="w", pady=11, padx=16,
        )
        btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
        app._nav[key] = (btn, bar)

    nav_item("▶   启动", "start")
    nav_item("▤   独立任务", "tasks")
    nav_item("⚙   自动化", "automation")

    tk.Label(
        sidebar, text="F12 随时停止\nv1.1 · 外部识别", bg=SIDEBAR, fg="#566476",
        font=("Microsoft YaHei UI", 10), justify=tk.LEFT,
    ).pack(side=tk.BOTTOM, anchor=tk.W, padx=18, pady=16)

    # -- pages ------------------------------------------------------------
    start = tk.Frame(main, bg=BG)
    tasks = tk.Frame(main, bg=BG)
    automation = tk.Frame(main, bg=BG)
    app._pages = {"start": start, "tasks": tasks, "automation": automation}

    # ================= start page =======================================
    s_header = tk.Frame(start, bg=BG)
    s_header.pack(fill=tk.X, padx=26, pady=(20, 10))
    tk.Label(
        s_header, text="启动", bg=BG, fg=TEXT,
        font=("Microsoft YaHei UI", 28, "bold"),
    ).pack(side=tk.LEFT)
    tk.Label(
        s_header, text="运行控制与日志", bg=BG, fg=MUTED,
        font=("Microsoft YaHei UI", 14),
    ).pack(side=tk.LEFT, padx=(16, 0), pady=(8, 0))
    app.window_label = tk.Label(
        s_header, text="游戏窗口：检测中…", bg=BG, fg="#647386",
        font=("Microsoft YaHei UI", 11), wraplength=360,
    )
    app.window_label.pack(side=tk.RIGHT, pady=(8, 0))

    try:
        banner = Image.open(ROOT / "assets" / "banner.png").convert("RGB")
        banner = banner.resize((1060, 225), Image.LANCZOS)
        app._banner_img = ImageTk.PhotoImage(banner)
        tk.Label(start, image=app._banner_img, bg=BG, bd=0).pack(fill=tk.X, padx=26)
    except Exception:
        tk.Frame(start, bg=CARD, height=160).pack(fill=tk.X, padx=26)

    s_bottom = tk.Frame(start, bg=BG)
    s_bottom.pack(fill=tk.BOTH, expand=True, padx=26, pady=(14, 18))
    s_bottom.columnconfigure(0, minsize=360)
    s_bottom.columnconfigure(1, weight=1)
    s_bottom.rowconfigure(0, weight=1)

    # run control card
    control = tk.Frame(s_bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    control.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
    ctl = tk.Frame(control, bg=CARD)
    ctl.pack(fill=tk.BOTH, expand=True, padx=20, pady=16)
    tk.Label(
        ctl, text="运行控制", bg=CARD, fg=TEXT,
        font=("Microsoft YaHei UI", 16, "bold"),
    ).pack(anchor=tk.W)
    status_row = tk.Frame(ctl, bg=CARD)
    status_row.pack(fill=tk.X, pady=(12, 12))
    dot = tk.Canvas(status_row, width=10, height=10, bg=CARD, highlightthickness=0)
    dot.create_oval(1, 1, 9, 9, fill="#5ad28a", outline="")
    dot.pack(side=tk.LEFT, padx=(0, 8))
    app.status_var = tk.StringVar(value="待机")
    tk.Label(
        status_row, textvariable=app.status_var, bg=CARD, fg="#9fe89f",
        font=("Microsoft YaHei UI", 14),
    ).pack(side=tk.LEFT)
    app.start_btn = button(
        ctl, "▶  开始运行", app._start, ACCENT, "#06121d", "#6cc4ff", bold=True, pady=9
    )
    app.start_btn.pack(fill=tk.X)
    app.stop_btn = button(
        ctl, "停止（F12）", app._stop, "#232b37", TEXT, "#2f3948", pady=7
    )
    app.stop_btn.configure(state=tk.DISABLED)
    app.stop_btn.pack(fill=tk.X, pady=(6, 12))

    min_row = tk.Frame(ctl, bg=CARD)
    min_row.pack(fill=tk.X, pady=(0, 12))
    min_switch = ToggleSwitch(min_row, app.minimize_var, bg=CARD, width=46, height=24)
    min_switch.pack(side=tk.LEFT, padx=(0, 8))
    min_label = tk.Label(
        min_row, text="运行时最小化面板", bg=CARD, fg="#b9c6d6",
        font=("Microsoft YaHei UI", 12),
    )
    min_label.pack(side=tk.LEFT)
    min_label.bind("<Button-1>", lambda _e: min_switch.toggle())

    test_btn = button(ctl, "测试截屏", app._test_capture, CARD2, "#b9c6d6", "#1c2530", pady=6)
    test_btn.pack(fill=tk.X, pady=(0, 6))
    docs_btn = button(
        ctl, "点击查看文档与教程", app._open_docs, CARD2, "#7fd1ff", "#1c2530", pady=6
    )
    docs_btn.pack(fill=tk.X)
    tk.Label(
        ctl, text="F12 可在任何时候停止", bg=CARD, fg="#5f6e80",
        font=("Microsoft YaHei UI", 11),
    ).pack(anchor=tk.W, pady=(10, 0))

    # log card
    log_card = tk.Frame(s_bottom, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    log_card.grid(row=0, column=1, sticky="nsew")
    log_inner = tk.Frame(log_card, bg=CARD)
    log_inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
    tk.Label(
        log_inner, text="运行日志", bg=CARD, fg=TEXT,
        font=("Microsoft YaHei UI", 14, "bold"),
    ).pack(anchor=tk.W)
    log_body = tk.Frame(log_inner, bg="#0d1219")
    log_body.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
    app.log_text = tk.Text(
        log_body, wrap=tk.WORD, state=tk.DISABLED, bg="#0d1219", fg="#aab8c8",
        insertbackground="#aab8c8", relief=tk.FLAT, bd=0, font=("Consolas", 12),
        padx=8, pady=6,
    )
    scroll = tk.Scrollbar(log_body, command=app.log_text.yview, bg=CARD, troughcolor="#0d1219")
    app.log_text.configure(yscrollcommand=scroll.set)
    scroll.pack(side=tk.RIGHT, fill=tk.Y)
    app.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    # ================= independent tasks page ==========================
    t_header = tk.Frame(tasks, bg=BG)
    t_header.pack(fill=tk.X, padx=26, pady=(22, 6))
    tk.Label(
        t_header, text="独立任务", bg=BG, fg=TEXT,
        font=("Microsoft YaHei UI", 28, "bold"),
    ).pack(anchor=tk.W)
    tk.Label(
        t_header,
        text="自动咬钩/赶海/捉虫/拾取/自动投喂可独立组合；定点钓鱼在「自动化」页（会关闭咬钩/赶海/捉虫/拾取，自动投喂不受影响）",
        bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 14),
    ).pack(anchor=tk.W, pady=(4, 0))

    task_list = tk.Frame(tasks, bg=BG)
    task_list.pack(fill=tk.BOTH, expand=True, padx=26, pady=18)

    def task_card(var, title, desc, key, pickup=False, scan_interval=False, parent=None):
        card = tk.Frame(parent or task_list, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.pack(fill=tk.X, pady=7)
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill=tk.X, padx=18, pady=12)
        switch = ToggleSwitch(
            inner, var, command=lambda k=key: app._on_task_toggle(k),
            bg=CARD, width=64, height=30,
        )
        switch.pack(side=tk.LEFT, padx=(0, 14))
        text_box = tk.Frame(inner, bg=CARD)
        text_box.pack(side=tk.LEFT, fill=tk.X, expand=True)
        name_label = tk.Label(
            text_box, text=title, bg=CARD, fg=TEXT,
            font=("Microsoft YaHei UI", 15, "bold"),
        )
        name_label.pack(anchor=tk.W)
        desc_label = tk.Label(
            text_box, text=desc, bg=CARD, fg=MUTED,
            font=("Microsoft YaHei UI", 13),
        )
        desc_label.pack(anchor=tk.W, pady=(2, 0))
        for lab in (name_label, desc_label):
            lab.bind("<Button-1>", lambda _e, s=switch: s.toggle())
        if pickup:
            mode_box = tk.Frame(inner, bg=CARD)
            mode_box.pack(side=tk.RIGHT, padx=(12, 0))
            tk.Label(
                mode_box, text="拾取方式", bg=CARD, fg=MUTED,
                font=("Microsoft YaHei UI", 11),
            ).pack(anchor=tk.E)
            opt = tk.OptionMenu(
                mode_box,
                app.pickup_mode_var,
                HOLD_LABEL,
                TAP_LABEL,
                command=lambda _v: app._on_pickup_mode_changed(),
            )
            opt.configure(
                bg=CARD2, fg=TEXT, activebackground="#1c2530", activeforeground=TEXT,
                relief=tk.FLAT, bd=0, highlightthickness=1, highlightbackground="#3b4a5d",
                highlightcolor=ACCENT, cursor="hand2",
                font=("Microsoft YaHei UI", 12), width=16, anchor="w",
                padx=8, pady=4,
            )
            opt["menu"].configure(
                bg=CARD2, fg=TEXT, activebackground=ACCENT, activeforeground="#06121d",
                font=("Microsoft YaHei UI", 12), tearoff=0,
            )
            opt.pack(anchor=tk.E, pady=(3, 0))
        if scan_interval:
            scan_box = tk.Frame(inner, bg=CARD)
            scan_box.pack(side=tk.RIGHT, padx=(12, 0))
            tk.Label(
                scan_box, text="扫描间隔(秒)", bg=CARD, fg=MUTED,
                font=("Microsoft YaHei UI", 11),
            ).pack(anchor=tk.E)
            spin = tk.Spinbox(
                scan_box,
                from_=0.05,
                to=10.0,
                increment=0.05,
                format="%.2f",
                width=6,
                textvariable=app.feed_scan_var,
                command=lambda: app._on_feed_scan_changed(),
                bg=CARD2,
                fg=TEXT,
                buttonbackground="#232b37",
                insertbackground=TEXT,
                selectbackground=ACCENT,
                selectforeground="#06121d",
                relief=tk.FLAT,
                bd=0,
                highlightthickness=1,
                highlightbackground="#3b4a5d",
                highlightcolor=ACCENT,
                justify=tk.CENTER,
                font=("Microsoft YaHei UI", 12),
            )
            spin.pack(anchor=tk.E, pady=(3, 0))
            spin.bind("<Return>", lambda _e: app._on_feed_scan_changed())
            spin.bind("<KP_Enter>", lambda _e: app._on_feed_scan_changed())
            spin.bind("<FocusOut>", lambda _e: app._on_feed_scan_changed())

    task_card(
        app.bite_var, "自动咬钩", "检测到咬钩后点按左键（仅支持河鱼）", "bite"
    )
    task_card(
        app.gather_var, "自动赶海", "检测到贝壳图标后点一下左键", "gather"
    )
    task_card(
        app.bug_var, "自动捉虫", "检测到蝴蝶图标后点一下左键", "bug"
    )
    task_card(
        app.pickup_var, "自动拾取", "检测到拾取按钮后按 F 键，方式由右侧选择", "pickup",
        pickup=True,
    )
    task_card(
        app.feed_var, "自动投喂",
        "归零（弧线空+数字0）后 1.5 秒按 Z，之后两次按 Z 至少隔 5 秒；可改扫描间隔，可与定点钓鱼同开",
        "feed",
        scan_interval=True,
    )

    # ================= automation page =================================
    a_header = tk.Frame(automation, bg=BG)
    a_header.pack(fill=tk.X, padx=26, pady=(22, 6))
    tk.Label(
        a_header, text="自动化", bg=BG, fg=TEXT,
        font=("Microsoft YaHei UI", 28, "bold"),
    ).pack(anchor=tk.W)
    tk.Label(
        a_header,
        text="完整自动流程：定点钓鱼会识别鱼影并控制鼠标/视角，开启时会关闭自动咬钩/赶海/捉虫/拾取；自动投喂可同时运行",
        bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 14),
    ).pack(anchor=tk.W, pady=(4, 0))

    auto_list = tk.Frame(automation, bg=BG)
    auto_list.pack(fill=tk.BOTH, expand=True, padx=26, pady=18)
    task_card(
        app.point_var, "定点钓鱼",
        "完整自动找鱼、转向、抛竿、咬钩、收竿（会关闭自动咬钩/赶海/捉虫/拾取；自动投喂可同时运行）",
        "point", parent=auto_list,
    )

    app._show_page = show_page
    show_page("start")
