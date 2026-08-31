# -*- coding: utf-8 -*-
"""QM9790 风格的数值判定标准配置窗口。"""

from __future__ import annotations

import copy
import tkinter as tk
from tkinter import messagebox, ttk

from result_analysis import DEFAULT_STANDARDS


class StandardSettingsDialog(tk.Toplevel):
    def __init__(self, parent, standards: dict, on_save):
        super().__init__(parent)
        self.title("标准设置")
        self.geometry("720x560")
        self.minsize(650, 500)
        self.transient(parent)
        self.grab_set()
        self.on_save = on_save
        self.values = copy.deepcopy(DEFAULT_STANDARDS)
        for key, value in standards.items():
            if key in self.values and isinstance(value, dict):
                self.values[key].update(value)
        self.variables = {}
        self._build()

    def _build(self):
        ttk.Label(self, text="数值判定标准设置", font=("Arial", 16, "bold")).pack(pady=(20, 12))
        notebook = ttk.Notebook(self)
        notebook.pack(fill=tk.BOTH, expand=True, padx=30, pady=10)
        self._range_tab(notebook, "温度", "temperature", "温度范围设置", "℃")
        self._range_tab(notebook, "电压", "voltage", "电压范围设置", "mV")
        self._maximum_tab(notebook, "Raw BER", "raw_ber", "Raw BER 上限")
        self._maximum_tab(notebook, "BER Per Lane", "ber_per_lane", "每 Lane BER 上限")
        self._fec_tab(notebook)

        buttons = ttk.Frame(self)
        buttons.pack(fill=tk.X, padx=30, pady=18)
        ttk.Button(buttons, text="保存", command=self._save).pack(side=tk.LEFT, expand=True, padx=8)
        ttk.Button(buttons, text="恢复默认", command=self._reset).pack(side=tk.LEFT, expand=True, padx=8)
        ttk.Button(buttons, text="关闭", command=self.destroy).pack(side=tk.LEFT, expand=True, padx=8)

    def _range_tab(self, notebook, title, key, heading, unit):
        tab = ttk.Frame(notebook, padding=30)
        notebook.add(tab, text=title)
        tab.columnconfigure(1, weight=1)
        data = self.values[key]
        enabled = tk.BooleanVar(value=data["enabled"])
        minimum = tk.StringVar(value=str(data["min"]))
        maximum = tk.StringVar(value=str(data["max"]))
        self.variables[key] = {"enabled": enabled, "min": minimum, "max": maximum}
        ttk.Label(tab, text=heading, font=("Arial", 13, "bold")).grid(row=0, column=0, columnspan=2, pady=(15, 30))
        ttk.Label(tab, text=f"最小值 ({unit})：").grid(row=1, column=0, sticky="e", padx=8, pady=10)
        ttk.Entry(tab, textvariable=minimum).grid(row=1, column=1, sticky="ew", pady=10)
        ttk.Label(tab, text=f"最大值 ({unit})：").grid(row=2, column=0, sticky="e", padx=8, pady=10)
        ttk.Entry(tab, textvariable=maximum).grid(row=2, column=1, sticky="ew", pady=10)
        ttk.Checkbutton(tab, text=f"启用{title}判定", variable=enabled).grid(row=3, column=0, columnspan=2, pady=16)

    def _maximum_tab(self, notebook, title, key, heading):
        tab = ttk.Frame(notebook, padding=30)
        notebook.add(tab, text=title)
        tab.columnconfigure(1, weight=1)
        data = self.values[key]
        enabled = tk.BooleanVar(value=data["enabled"])
        maximum = tk.StringVar(value=str(data["max"]))
        self.variables[key] = {"enabled": enabled, "max": maximum}
        ttk.Label(tab, text=heading, font=("Arial", 13, "bold")).grid(row=0, column=0, columnspan=2, pady=(15, 30))
        ttk.Label(tab, text="最大值：").grid(row=1, column=0, sticky="e", padx=8, pady=10)
        ttk.Entry(tab, textvariable=maximum).grid(row=1, column=1, sticky="ew", pady=10)
        ttk.Checkbutton(tab, text=f"启用 {title} 判定", variable=enabled).grid(row=2, column=0, columnspan=2, pady=16)

    def _fec_tab(self, notebook):
        tab = ttk.Frame(notebook, padding=30)
        notebook.add(tab, text="FEC Margin")
        tab.columnconfigure(1, weight=1)
        data = self.values["fec_margin"]
        enabled = tk.BooleanVar(value=data["enabled"])
        bin7 = tk.StringVar(value=str(data["bin7_min"]))
        bin15 = tk.StringVar(value=str(data["bin15_min"]))
        self.variables["fec_margin"] = {"enabled": enabled, "bin7_min": bin7, "bin15_min": bin15}
        ttk.Label(tab, text="FEC Margin 最小值", font=("Arial", 13, "bold")).grid(row=0, column=0, columnspan=2, pady=(15, 30))
        ttk.Label(tab, text="7-bin FEC：").grid(row=1, column=0, sticky="e", padx=8, pady=10)
        ttk.Entry(tab, textvariable=bin7).grid(row=1, column=1, sticky="ew", pady=10)
        ttk.Label(tab, text="15-bin RS-FEC (544,514)：").grid(row=2, column=0, sticky="e", padx=8, pady=10)
        ttk.Entry(tab, textvariable=bin15).grid(row=2, column=1, sticky="ew", pady=10)
        ttk.Checkbutton(tab, text="启用 FEC Margin 判定", variable=enabled).grid(row=3, column=0, columnspan=2, pady=16)

    def _collect(self):
        result = {}
        for key, variables in self.variables.items():
            result[key] = {"enabled": bool(variables["enabled"].get())}
            for field, variable in variables.items():
                if field == "enabled":
                    continue
                value = variable.get().strip()
                if key in ("temperature", "voltage"):
                    result[key][field] = float(value)
                elif key == "fec_margin":
                    result[key][field] = int(value)
                else:
                    float(value)
                    result[key][field] = value
        for key in ("temperature", "voltage"):
            if result[key]["min"] > result[key]["max"]:
                raise ValueError(f"{key} 最小值不能大于最大值")
        return result

    def _save(self):
        try:
            values = self._collect()
        except ValueError as exc:
            messagebox.showerror("输入错误", str(exc), parent=self)
            return
        self.on_save(values)
        self.destroy()

    def _reset(self):
        for key, defaults in DEFAULT_STANDARDS.items():
            for field, value in defaults.items():
                self.variables[key][field].set(value)

