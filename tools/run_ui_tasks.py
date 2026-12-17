import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tkinter as tk
from src.app import BiteApp
root = tk.Tk()
app = BiteApp(root)
root.after(250, lambda: app._show_page('tasks'))
root.mainloop()
