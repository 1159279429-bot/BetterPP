"""First-run notice and contextual feature guides for BetterPP."""
from __future__ import annotations

import tkinter as tk

from .widgets import RoundedBox, RoundedButton

CREATOR_LINE = "BetterPP 创作者：B站 UP 主 @善恶潮汐"

FREE_NOTICE_TITLE = "免费开源防骗声明"
FREE_NOTICE_TEXT = (
    "BetterPP完全免费、开源。作者从未在闲鱼、淘宝、拼多多、抖音等任何平台出售本软件，"
    "也不会以“会员”“卡密”“激活码”“付费群”等名义收费。\n"
    "若你是付费购买或付费解锁的，请立即申请退款并向平台举报商家；遇到倒卖或要求付费激活的情况，请勿付款。\n"
    "BetterPP为非官方工具，与《星布谷地》游戏开发商及运营方没有任何关系。\n"
    + CREATOR_LINE
)
DISCLAIMER_TITLE = "免责声明"
DISCLAIMER_TEXT = (
    "BetterPP 的任务功能通过屏幕截图和模拟键鼠操作《星布谷地》，不会修改游戏文件；"
    "帧率设置会读取并写入游戏运行时的内存变量，但不会注入 DLL，也不会修改游戏文件或存档。\n"
    "第三方辅助工具仍可能违反游戏用户协议或相关规则，使用本工具的风险由使用者自行承担；"
    "请遵守游戏规则及当地法律法规，理性使用。"
)

FEATURE_GUIDES = {
    "bite": {
        "title": "自动咬钩",
        "subtitle": "轻量检测咬钩图标并点按鼠标左键",
        "points": [
            ("作用", "检测到咬钩提示后，自动点按一次鼠标左键（仅支持河鱼）。"),
            ("使用前", "保持游戏无边框窗口且在前台；勾选「自动咬钩」后点击「开始运行」。"),
            ("停止方式", "可用停止快捷键（默认 F12）随时停止。"),
        ],
        "tip": "如果咬钩不触发，可查看日志或在 config/default.json 中把 bite.threshold 每次降低 0.03–0.05。",
    },
    "pickup": {
        "title": "自动拾取",
        "subtitle": "检测到「拾取」按钮后按 F 键",
        "points": [
            ("作用", "检测到拾取提示后按 F 键，不移动鼠标光标。"),
            ("拾取方式", "可在本页右侧或「设置 → 任务设置」切换「长按 F 键 / 点按 F 键」。"),
            ("停止方式", "可用停止快捷键（默认 F12）随时停止；与其他任务互不冲突。"),
        ],
        "tip": "若拾取不触发，可在日志确认原因，或按说明调整 pickup.threshold。",
    },
    "feed": {
        "title": "自动投喂",
        "subtitle": "体力归零时自动点按 Z 键吃饭",
        "points": [
            ("触发条件", "HUD 可见且数字区恰好是一位 0 后等待 3 秒按第 1 次 Z；0.6 秒后仍未恢复会立即补按第 2 次。"),
            ("定位方式", "自动定位并跟随右下角 Z 键徽章；HUD 隐藏时只暂停判断，不会乱按。"),
            ("组合使用", "可与自动咬钩、自动拾取、菜谱提示、渔获统计同时开启；若定位异常，可在「设置 → 任务设置」重置 HUD 锚点。"),
        ],
        "tip": "第 2 次按键后会等待体力恢复，期间不会连续按键，避免重复吃食物。",
    },
    "recipe": {
        "title": "菜谱提示",
        "subtitle": "在游戏画面直接叠加当前菜肴所需食材与厨具",
        "points": [
            ("作用", "检测到烹饪界面后识别菜名，匹配成功才在游戏画面显示食材和厨具卡片；不会发送任何按键。"),
            ("支持界面", "支持经典菜谱选择界面与「探索菜肴」食材选择界面。"),
            ("组合使用", "只读叠加任务，可与自动咬钩、自动拾取、自动投喂、渔获统计同时开启。"),
        ],
        "tip": "识别失败时不会弹出提示窗；可在日志查看 OCR 原文，或检查 config/default.json 的 recipe 参数。",
    },
    "catch_fish": {
        "title": "渔获统计",
        "subtitle": "参考鱼类图鉴统计本次运行鱼种、稀有度与杂项",
        "points": [
            ("作用", "检测钓鱼成功后左侧的渔获提示气泡，用本地模板匹配定位并 OCR 识别名称，自动识别鱼种与稀有度；只读画面，不发送任何按键。"),
            ("统计口径", "「鱼种统计」只显示每次点击开始运行后的本次运行数据；稀有度按《星布谷地鱼类图鉴》分为普通（白）、珍稀（紫）、特等（金）；识别到但不在图鉴中的名称会单独列为「杂项」。「今日」按本地日期归零，「累计」与最近记录保存在 data/catch_stats.json。"),
            ("组合使用", "可与自动咬钩、自动拾取、自动投喂、菜谱提示，以及赶海统计、捉虫统计同时开启；统计时需保持游戏窗口在前台。"),
        ],
        "tip": "若名称识别不准或漏计，可在日志查看 OCR 原文；鱼类图鉴位于 data/fish_encyclopedia.json，相关参数在 config/default.json 的 catch 段。",
    },
    "catch_coast": {
        "title": "赶海统计",
        "subtitle": "参考海岸生物图鉴统计本次运行物种与稀有度",
        "points": [
            ("作用", "检测赶海成功后的提示气泡并识别名称，自动统计海岸生物与稀有度；只读画面，不发送任何按键。"),
            ("统计口径", "只显示本次运行数据；稀有度按海岸生物图鉴分为普通（白）、珍稀（紫）、特等（金）；图鉴外名称列入「杂项」。「今日」「累计」与最近记录保存在 data/coast_stats.json。"),
            ("组合使用", "可在「独立任务 → 生物统计」中与渔获统计、捉虫统计分别开关。"),
        ],
        "tip": "海岸生物图鉴位于 data/coast_encyclopedia.json；若提示样式与鱼类不同导致漏检，可在 config/default.json 的 catch.categories.coast.template 替换专用模板。",
    },
    "catch_insect": {
        "title": "捉虫统计",
        "subtitle": "参考昆虫图鉴统计本次运行物种与稀有度",
        "points": [
            ("作用", "检测捕虫成功后的提示气泡并识别名称，自动统计昆虫与稀有度；只读画面，不发送任何按键。"),
            ("统计口径", "只显示本次运行数据；稀有度按昆虫图鉴分为普通（白）、珍稀（紫）、特等（金）；图鉴外名称列入「杂项」。「今日」「累计」与最近记录保存在 data/insect_stats.json。"),
            ("组合使用", "可在「独立任务 → 生物统计」中与渔获统计、赶海统计分别开关。"),
        ],
        "tip": "昆虫图鉴位于 data/insect_encyclopedia.json；若提示样式与鱼类不同导致漏检，可在 config/default.json 的 catch.categories.insect.template 替换专用模板。",
    },
}


def _load_palette() -> dict:
    try:
        from .ui import get_palette

        return get_palette()
    except Exception:
        return {
            "BG": "#0b0e13",
            "SIDEBAR": "#0f1218",
            "CARD": "#151a22",
            "CARD2": "#10151d",
            "BORDER": "#232c39",
            "TEXT": "#e8eef5",
            "MUTED": "#8a98a9",
            "ACCENT": "#4ab3f4",
            "ON_ACCENT": "#06121d",
            "ACCENT_HOVER": "#6cc4ff",
            "SELECT_BG": "#1a2430",
            "BTN_BG": "#232b37",
            "BTN_HOVER": "#2f3948",
            "SUBTLE": "#566476",
            "DANGER_BG": "#2a1419",
            "DANGER_BORDER": "#7a3040",
            "DANGER_FG": "#ff9aac",
            "WARN_BG": "#261f12",
            "WARN_BORDER": "#735a2a",
            "WARN_FG": "#f0c36a",
        }


def _center_window(win: tk.Toplevel, app, width: int, height: int) -> None:
    win.update_idletasks()
    try:
        rx = app.root.winfo_rootx()
        ry = app.root.winfo_rooty()
        rw = max(app.root.winfo_width(), width)
        rh = max(app.root.winfo_height(), height)
        sw = win.winfo_screenwidth()
        sh = win.winfo_screenheight()
        x = rx + (rw - width) // 2
        y = ry + (rh - height) // 2
        x = max(0, min(x, max(0, sw - width)))
        y = max(0, min(y, max(0, sh - height)))
    except Exception:
        x = y = 80
    win.geometry(f"{width}x{height}+{x}+{y}")


def _sync_rounded_layout(widget) -> None:
    for child in widget.winfo_children():
        if isinstance(child, RoundedBox):
            try:
                child.update_layout()
            except Exception:
                pass
        _sync_rounded_layout(child)


def _button(parent, text, command, palette, primary=False, danger=False, state=tk.NORMAL):
    if primary:
        bg, fg, active = palette["ACCENT"], palette["ON_ACCENT"], palette["ACCENT_HOVER"]
    elif danger:
        light = palette.get("BG") == "#f5f7fb"
        bg = "#f6dce0" if light else "#3a1c24"
        fg = "#a3233c" if light else "#ff9aac"
        active = "#eec7ce" if light else "#4a222d"
    else:
        bg, fg, active = palette["BTN_BG"], palette["TEXT"], palette["BTN_HOVER"]
    try:
        canvas_bg = parent.cget("bg")
    except Exception:
        canvas_bg = palette["BG"]
    return RoundedButton(
        parent,
        text=text,
        command=command,
        state=state,
        font=("Microsoft YaHei UI", 14, "bold" if primary else "normal"),
        fill=bg,
        fg=fg,
        hover_fill=active,
        disabled_fill=palette["BTN_BG"],
        disabled_fg=palette["SUBTLE"],
        radius=10,
        padx=22,
        pady=10,
        canvas_bg=canvas_bg,
    )


def _notice_card(parent, title: str, text: str, palette: dict, kind: str) -> None:
    light = palette.get("BG") == "#f5f7fb"
    if kind == "danger":
        bg = "#fdecef" if light else palette["DANGER_BG"]
        border = "#e3a9b4" if light else palette["DANGER_BORDER"]
        title_fg = "#a3233c" if light else palette["DANGER_FG"]
    else:
        bg = "#fff6e6" if light else palette["WARN_BG"]
        border = "#e6c27a" if light else palette["WARN_BORDER"]
        title_fg = "#9a6414" if light else palette["WARN_FG"]
    box = RoundedBox(
        parent, fill=bg, outline=border, radius=14,
        bg=parent.cget("bg"), padx=6, pady=6,
    )
    box.pack(fill=tk.X, pady=(0, 12))
    card = tk.Frame(box.inner, bg=bg)
    card.pack(fill=tk.X, padx=18, pady=8)
    tk.Label(
        card, text=title, bg=bg, fg=title_fg,
        font=("Microsoft YaHei UI", 17, "bold"),
    ).pack(anchor=tk.W, pady=(0, 2))
    tk.Label(
        card, text=text, bg=bg, fg=palette["TEXT"],
        font=("Microsoft YaHei UI", 13), justify=tk.LEFT, wraplength=930,
    ).pack(anchor=tk.W, pady=(0, 0))


class _NoticeDialog:
    def __init__(self, app, first_run: bool = True):
        self.app = app
        self.first_run = first_run
        self.result = False
        self.p = _load_palette()
        p = self.p
        self.win = tk.Toplevel(app.root)
        self.win.title("BetterPP · 使用须知与声明")
        self.win.configure(bg=p["BG"])
        self.win.transient(app.root)
        self.win.resizable(False, False)
        self.win.protocol("WM_DELETE_WINDOW", self._on_close)

        wrap = tk.Frame(self.win, bg=p["BG"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=28, pady=(22, 20))

        banner_box = RoundedBox(
            wrap, fill=p["CARD"], outline=p["BORDER"], radius=16, bg=p["BG"],
            padx=6, pady=6,
        )
        banner_box.pack(fill=tk.X, pady=(0, 12))
        banner = tk.Frame(banner_box.inner, bg=p["CARD"])
        banner.pack(fill=tk.X, padx=18, pady=6)
        tk.Label(
            banner, text="欢迎使用 BetterPP" if first_run else "使用须知与声明",
            bg=p["CARD"], fg=p["TEXT"], font=("Microsoft YaHei UI", 24, "bold"),
        ).pack(anchor=tk.W, pady=(0, 2))
        tk.Label(
            banner, text="《星布谷地》桌面辅助与帧率设置小工具 · v1.3",
            bg=p["CARD"], fg=p["MUTED"], font=("Microsoft YaHei UI", 13),
        ).pack(anchor=tk.W, pady=(0, 2))
        tk.Label(
            banner, text=CREATOR_LINE, bg=p["CARD"], fg=p["ACCENT"],
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(anchor=tk.W)

        _notice_card(wrap, FREE_NOTICE_TITLE, FREE_NOTICE_TEXT, p, "danger")
        _notice_card(wrap, DISCLAIMER_TITLE, DISCLAIMER_TEXT, p, "warn")

        self.agree_var = tk.BooleanVar(value=not first_run)
        self.agree_check = None
        if first_run:
            self.agree_check = tk.Checkbutton(
                wrap,
                text="我已知晓本软件完全免费开源，并了解上述使用风险，继续使用",
                variable=self.agree_var,
                command=self._on_check,
                bg=p["BG"], fg=p["TEXT"], activebackground=p["BG"], activeforeground=p["TEXT"],
                selectcolor=p["CARD2"], highlightthickness=0, bd=0, cursor="hand2",
                font=("Microsoft YaHei UI", 13), anchor=tk.W, justify=tk.LEFT,
            )
            self.agree_check.pack(anchor=tk.W, pady=(0, 12))
        self.footer = tk.Frame(wrap, bg=p["BG"])
        self.footer.pack(fill=tk.X, pady=(4, 0))
        if first_run:
            _button(self.footer, "退出", self._on_close, p).pack(side=tk.LEFT)
            self.agree_btn = _button(
                self.footer, "同意并继续", self._agree, p, primary=True,
                state=tk.NORMAL if self.agree_var.get() else tk.DISABLED,
            )
            if not self.agree_var.get():
                self.agree_btn.configure(
                    fill=p["BTN_BG"], fg=p["SUBTLE"],
                    hover_fill=p["BTN_BG"], outline=p["BTN_BG"],
                )
            self.agree_btn.pack(side=tk.RIGHT)
        else:
            _button(self.footer, "关闭", self._agree, p, primary=True).pack(side=tk.RIGHT)

        _sync_rounded_layout(wrap)
        self.win.update_idletasks()
        _sync_rounded_layout(wrap)
        self.win.update_idletasks()
        dialog_h = max(680, min(1020, self.win.winfo_reqheight() + 10))
        _center_window(self.win, app, 1080, dialog_h)
        self.win.grab_set()
        try:
            self.win.focus_force()
        except Exception:
            pass

    def _on_check(self) -> None:
        if not hasattr(self, "agree_btn"):
            return
        p = self.p
        try:
            if self.agree_var.get():
                self.agree_btn.configure(
                    state=tk.NORMAL, fill=p["ACCENT"], fg=p["ON_ACCENT"],
                    hover_fill=p["ACCENT_HOVER"], outline=p["ACCENT"],
                )
            else:
                self.agree_btn.configure(
                    state=tk.DISABLED, fill=p["BTN_BG"], fg=p["SUBTLE"],
                    hover_fill=p["BTN_BG"], outline=p["BTN_BG"],
                )
        except Exception:
            pass

    def _agree(self) -> None:
        self.result = True
        self._destroy()

    def _on_close(self) -> None:
        self.result = not self.first_run
        self._destroy()

    def _destroy(self) -> None:
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass


def show_notice(app, first_run: bool = True) -> bool:
    dialog = _NoticeDialog(app, first_run=first_run)
    app.root.wait_window(dialog.win)
    return dialog.result


class _FeatureGuideDialog:
    def __init__(self, app, key: str):
        guide = FEATURE_GUIDES.get(key)
        if guide is None:
            return
        self.p = _load_palette()
        p = self.p
        self.win = tk.Toplevel(app.root)
        self.win.title(f"BetterPP · 新手引导 · {guide['title']}")
        self.win.configure(bg=p["BG"])
        self.win.transient(app.root)
        self.win.resizable(True, True)
        self.win.minsize(760, 520)
        self.win.protocol("WM_DELETE_WINDOW", self._close)

        wrap = tk.Frame(self.win, bg=p["BG"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=26, pady=(20, 18))

        tk.Label(
            wrap, text=f"新手引导 · {guide['title']}",
            bg=p["BG"], fg=p["ACCENT"], font=("Microsoft YaHei UI", 14, "bold"),
        ).pack(anchor=tk.W)

        banner_box = RoundedBox(
            wrap, fill=p["CARD"], outline=p["BORDER"], radius=16,
            bg=p["BG"], padx=6, pady=6,
        )
        banner_box.pack(fill=tk.X, pady=(8, 12))
        banner = tk.Frame(banner_box.inner, bg=p["CARD"])
        banner.pack(fill=tk.X, padx=16, pady=8)
        tk.Label(
            banner, text=guide["title"], bg=p["CARD"], fg=p["TEXT"],
            font=("Microsoft YaHei UI", 24, "bold"),
        ).pack(anchor=tk.W, pady=(0, 2))
        tk.Label(
            banner, text=guide["subtitle"], bg=p["CARD"], fg=p["MUTED"],
            font=("Microsoft YaHei UI", 14),
        ).pack(anchor=tk.W)

        for heading, desc in guide["points"]:
            card_box = RoundedBox(
                wrap, fill=p["CARD"], outline=p["BORDER"], radius=12,
                bg=p["BG"], padx=6, pady=6,
            )
            card_box.pack(fill=tk.X, pady=(0, 8))
            card = tk.Frame(card_box.inner, bg=p["CARD"])
            card.pack(fill=tk.X, padx=14, pady=6)
            tk.Label(
                card, text=heading, bg=p["CARD"], fg=p["TEXT"],
                font=("Microsoft YaHei UI", 15, "bold"),
            ).pack(anchor=tk.W, pady=(0, 1))
            tk.Label(
                card, text=desc, bg=p["CARD"], fg=p["MUTED"],
                font=("Microsoft YaHei UI", 13), justify=tk.LEFT, wraplength=860,
            ).pack(anchor=tk.W)

        if guide.get("tip"):
            tk.Label(
                wrap, text="提示：" + guide["tip"], bg=p["BG"], fg=p["MUTED"],
                font=("Microsoft YaHei UI", 12), justify=tk.LEFT, wraplength=880,
            ).pack(anchor=tk.W, pady=(2, 6))

        footer = tk.Frame(wrap, bg=p["BG"])
        footer.pack(fill=tk.X, pady=(4, 0))
        tk.Label(
            footer, text="此引导只显示一次；可在「设置 → 通用」重置功能引导。",
            bg=p["BG"], fg=p["SUBTLE"], font=("Microsoft YaHei UI", 11),
        ).pack(side=tk.LEFT)
        _button(footer, "知道了", self._close, p, primary=True).pack(side=tk.RIGHT)

        _sync_rounded_layout(wrap)
        self.win.update_idletasks()
        _sync_rounded_layout(wrap)
        self.win.update_idletasks()
        dialog_w = max(960, min(1120, self.win.winfo_reqwidth() + 8))
        dialog_h = max(650, min(1000, self.win.winfo_reqheight() + 8))
        _center_window(self.win, app, dialog_w, dialog_h)
        self.win.grab_set()
        try:
            self.win.focus_force()
        except Exception:
            pass

    def _close(self) -> None:
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass


def show_feature_guide(app, key: str) -> None:
    dialog = _FeatureGuideDialog(app, key)
    if hasattr(dialog, "win"):
        app.root.wait_window(dialog.win)