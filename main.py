# -*- coding: utf-8 -*-

import tkinter as tk
from tkinter import messagebox


def main() -> None:
    root = tk.Tk()
    try:
        from gui import JointTesterGUI

        JointTesterGUI(root)
        root.mainloop()
    except Exception as exc:
        root.withdraw()
        messagebox.showerror("启动失败", f"{type(exc).__name__}: {exc}")
        raise


if __name__ == "__main__":
    main()
