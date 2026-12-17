"""Entry point for the bite assistant."""
from __future__ import annotations

import tkinter as tk

from .app import BiteApp


def main() -> int:
    root = tk.Tk()
    BiteApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
