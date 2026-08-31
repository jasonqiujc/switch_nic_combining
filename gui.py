# -*- coding: utf-8 -*-
"""QM9790 / NV5600 1-3 台设备联合测试界面。"""
from __future__ import annotations

import copy, json, os, queue, re, shutil, subprocess, sys, threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from tkinter import filedialog, messagebox, scrolledtext, ttk

from joint_tester import (
    BREAKOUT_COUNTS, EndpointConfig, JointTestRunner, SSHCommandClient, TestTask,
    generate_switch_ports, normalize_breakout_count, switch_port_group,
)
from result_analysis import (
    DEFAULT_STANDARDS, RESULT_COLUMNS, RESULT_VERDICT_INDEX, build_detailed_result_row,
    evaluate_result, parse_mlxlink_output,
)
from standard_settings_dialog import StandardSettingsDialog

SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", SOURCE_DIR)
APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else SOURCE_DIR
CONFIG_FILE = os.path.join(APP_DIR, "settings.json")
DEFAULT_CONFIG_FILE = os.path.join(BUNDLE_DIR, "settings.default.json")
PORT_ACTIONS = {
    "ber": "查看误码率", "enter_test": "进入跑流模式", "tuning": "进入调谐模式",
    "exit_test": "退出 PRBS 模式", "status": "查看端口状态", "fec": "查看 FEC 直方图",
    "clear_counters": "清除端口计数器",
}
SYSTEM_ACTIONS = {
    "temperature": "查看温度", "nic_fec": "查看网卡 FEC 直方图", "aggregate": "端口聚合",
    "split": "端口拆分", "split_status": "查看端口拆分情况", "connection_status": "查询连接状态",
}
ACTION_NAMES = {**PORT_ACTIONS, **SYSTEM_ACTIONS, "custom": "自定义测试"}


def _deep_merge(target, defaults):
    for key, value in defaults.items():
        if key not in target:
            target[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(target[key], dict):
            _deep_merge(target[key], value)
    return target


class MultiDeviceTesterGUI:
    SLOT_COUNT = 3

    def __init__(self, root):
        self.root = root
        root.title("NIC And Switch Joint Test Tool V3.12 Compatibility")
        root.geometry("1600x980"); root.minsize(1180, 760)
        self.settings = self._load_settings(); self.profiles = self.settings["profiles"]
        self.profile_names = list(self.profiles)
        self.runtime_secrets = [
            {
                "password": item.get("password", ""),
                "sudo_password": item.get("sudo_password", ""),
            }
            for item in self.settings["connections"]
        ]
        self.clients, self.port_buttons = {}, {}
        self.selections = {i: {"switch": set(), "nic": set()} for i in range(self.SLOT_COUNT)}
        self.events, self.result_rows = queue.Queue(), []
        self.runner = None; self.test_running = False; self.port_panel_visible = True; self.current_file_tag = "realtime"
        self.current_is_repeat = False; self.current_target_cycles = None; self.current_expected_each_round = 0
        self._styles(); self._build_menu(); self._build_ui(); self._render_ports()
        root.after(80, self._drain_events); root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._log("INFO", "程序已启动；支持 1-3 台设备，设备1默认启用")

    # 配置文件
    def _defaults(self):
        with open(DEFAULT_CONFIG_FILE, encoding="utf-8") as file: return json.load(file)

    def _load_settings(self):
        if not os.path.exists(CONFIG_FILE):
            if not os.path.exists(DEFAULT_CONFIG_FILE): raise FileNotFoundError(DEFAULT_CONFIG_FILE)
            os.makedirs(APP_DIR, exist_ok=True); shutil.copyfile(DEFAULT_CONFIG_FILE, CONFIG_FILE)
        with open(CONFIG_FILE, encoding="utf-8") as file: settings = json.load(file)
        defaults = self._defaults(); _deep_merge(settings, defaults)
        settings["config_version"] = defaults.get("config_version", "3.12")
        while len(settings["connections"]) < self.SLOT_COUNT:
            source = defaults["connections"][min(len(settings["connections"]), len(defaults["connections"]) - 1)]
            item = copy.deepcopy(source); item["name"] = f"设备{len(settings['connections']) + 1}"
            settings["connections"].append(item)
        settings["connections"] = settings["connections"][: self.SLOT_COUNT]
        for index, connection in enumerate(settings["connections"]):
            connection.setdefault("active", index == 0)
            connection.setdefault("remember_password", True)
            connection.setdefault("password", "")
            connection.setdefault("sudo_password", "")
            connection["switch_breakout"] = normalize_breakout_count(connection.get("switch_breakout", 2))
        settings["connections"][0]["active"] = True
        settings["standards"] = _deep_merge(settings.get("standards", {}), DEFAULT_STANDARDS)
        self._write_settings(settings); return settings

    @staticmethod
    def _write_settings(settings):
        temp = CONFIG_FILE + ".tmp"
        with open(temp, "w", encoding="utf-8") as file: json.dump(settings, file, ensure_ascii=False, indent=2)
        os.replace(temp, CONFIG_FILE)

    def _save_settings(self): self._write_settings(self.settings)
    def _log_dir(self): return self.settings["paths"].get("logs", "").strip() or os.path.join(APP_DIR, "test_reports")
    def _excel_dir(self): return self.settings["paths"].get("excel", "").strip() or os.path.join(APP_DIR, "excel_reports")

    # 主界面
    def _styles(self):
        style = ttk.Style(self.root)
        style.configure("Treeview", rowheight=24); style.configure("Treeview.Heading", font=("Arial", 9, "bold"))
        style.configure("Connected.TLabel", foreground="#008000"); style.configure("Disconnected.TLabel", foreground="#b00020")

    def _build_menu(self):
        menu = tk.Menu(self.root)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label="打开日志与 Excel 目录", accelerator="Ctrl+O", command=self._open_storage)
        file_menu.add_command(label="打开 settings.json", command=self._open_config_file)
        file_menu.add_command(label="导出当前 Excel", accelerator="Ctrl+E", command=self._export_excel)
        file_menu.add_separator(); file_menu.add_command(label="退出", command=self._on_close)
        menu.add_cascade(label="文件", menu=file_menu)

        device_menu = tk.Menu(menu, tearoff=False)
        device_menu.add_command(label="设备配置", accelerator="Ctrl+D", command=self._open_devices)
        device_menu.add_command(label="连接全部已添加设备", command=self._connect_all_active)
        device_menu.add_command(label="断开全部设备", command=self._disconnect_all)
        menu.add_cascade(label="设备", menu=device_menu)

        test_menu = tk.Menu(menu, tearoff=False)
        test_menu.add_command(label="FEC 直方图（立即）", accelerator="F5", command=self._run_joint)
        test_menu.add_command(label="FEC 直方图（定时）", accelerator="Shift+F5", command=self._schedule)
        test_menu.add_command(label="自定义测试", command=self._open_custom)
        test_menu.add_separator(); test_menu.add_command(label="停止当前测试", command=self._cancel)
        menu.add_cascade(label="测试", menu=test_menu)

        settings_menu = tk.Menu(menu, tearoff=False)
        settings_menu.add_command(label="命令配置", command=self._open_commands)
        settings_menu.add_command(label="判定设置", command=self._open_standards)
        settings_menu.add_command(label="路径配置", command=self._open_paths)
        menu.add_cascade(label="设置", menu=settings_menu)

        windows_menu = tk.Menu(menu, tearoff=False)
        if sys.platform.startswith("win"):
            windows_menu.add_command(label="在程序目录打开 PowerShell", command=self._open_windows_powershell)
            windows_menu.add_command(label="在程序目录打开 CMD", command=self._open_windows_cmd)
            windows_menu.add_command(label="SSH 当前设备", command=self._open_windows_ssh)
        else:
            windows_menu.add_command(label="仅 Windows 版本可用", state=tk.DISABLED)
        menu.add_cascade(label="Windows 工具", menu=windows_menu)
        self.root.configure(menu=menu)
        self.root.bind_all("<Control-o>", lambda _e: self._open_storage())
        self.root.bind_all("<Control-e>", lambda _e: self._export_excel())
        self.root.bind_all("<Control-d>", lambda _e: self._open_devices())
        self.root.bind_all("<F5>", lambda _e: self._run_joint())
        self.root.bind_all("<Shift-F5>", lambda _e: self._schedule())
        self.root.bind_all("<Escape>", lambda _e: self._cancel())

    def _build_ui(self):
        self.root.columnconfigure(0, weight=1); self.root.rowconfigure(1, weight=1)
        self._build_top(); self._build_workspace(); self._build_port_dock()

    def _build_top(self):
        frame = ttk.LabelFrame(self.root, text="设备选择与连接（最少1台，最多3台）", padding=6)
        frame.grid(row=0, column=0, sticky="ew", padx=7, pady=(5, 3)); frame.columnconfigure(0, weight=1)
        connection_area = ttk.Frame(frame); connection_area.grid(row=0, column=0, sticky="ew"); connection_area.columnconfigure(0, weight=1)
        self.slot_profile_vars, self.slot_status_vars, self.slot_status_labels, self.slot_summaries = [], [], [], []
        self.slot_detail_rows, self.slot_add_buttons = [], []
        for index in range(self.SLOT_COUNT):
            data = self.settings["connections"][index]
            holder = ttk.Frame(connection_area); holder.grid(row=index, column=0, sticky="ew", pady=2); holder.columnconfigure(0, weight=1)
            detail = ttk.Frame(holder); detail.grid(row=0, column=0, sticky="ew"); detail.columnconfigure(2, weight=1)
            ttk.Label(detail, text=f"设备 {index+1}：", width=9).grid(row=0, column=0, sticky="w")
            var = tk.StringVar(value=data["profile"]); self.slot_profile_vars.append(var)
            combo = ttk.Combobox(detail, textvariable=var, values=self.profile_names, state="readonly", width=13)
            combo.grid(row=0, column=1, sticky="w"); combo.bind("<<ComboboxSelected>>", lambda _e, i=index: self._profile_changed(i))
            summary = ttk.Label(detail, text=self._connection_summary(index), anchor="w"); summary.grid(row=0, column=2, sticky="ew", padx=8); self.slot_summaries.append(summary)
            ttk.Button(detail, text="连接", command=lambda i=index: self._connect_slots([i])).grid(row=0, column=3, padx=3)
            ttk.Button(detail, text="断开", command=lambda i=index: self._disconnect(i)).grid(row=0, column=4, padx=3)
            if index:
                ttk.Button(detail, text="移除", command=lambda i=index: self._remove_slot(i)).grid(row=0, column=5, padx=3)
            status = tk.StringVar(value="未连接"); label = ttk.Label(detail, textvariable=status, style="Disconnected.TLabel", width=10)
            label.grid(row=0, column=6, padx=4); self.slot_status_vars.append(status); self.slot_status_labels.append(label)
            add = ttk.Button(holder, text=f"＋ 添加设备 {index+1}", command=lambda i=index: self._activate_slot(i))
            add.grid(row=0, column=0, sticky="w", padx=3, pady=2)
            self.slot_detail_rows.append(detail); self.slot_add_buttons.append(add)
        self._refresh_slot_rows()

        center = ttk.LabelFrame(frame, text="配置中心", padding=4); center.grid(row=0, column=1, sticky="n", padx=(12, 0))
        buttons = [("设备配置", self._open_devices), ("命令配置", self._open_commands),
                   ("路径配置", self._open_paths), ("打开文件存放地址", self._open_storage)]
        for n, (text, command) in enumerate(buttons):
            ttk.Button(center, text=text, command=command, width=16).grid(row=n//2, column=n%2, padx=3, pady=3, sticky="ew")
        task = ttk.Frame(frame); task.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0)); task.columnconfigure(4, weight=1)
        ttk.Label(task, text="产品/SN：").grid(row=0, column=0); self.product_var = tk.StringVar(value="product")
        ttk.Entry(task, textvariable=self.product_var, width=25).grid(row=0, column=1, padx=4)
        ttk.Label(task, text="日志目录：").grid(row=0, column=2, padx=(12, 0)); self.log_path_var = tk.StringVar(value=self._log_dir())
        ttk.Label(task, textvariable=self.log_path_var, foreground="#555").grid(row=0, column=3, sticky="w", padx=4)

    def _build_workspace(self):
        pane = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL); pane.grid(row=1, column=0, sticky="nsew", padx=7, pady=3)
        left, right = ttk.PanedWindow(pane, orient=tk.VERTICAL), ttk.PanedWindow(pane, orient=tk.VERTICAL)
        pane.add(left, weight=5); pane.add(right, weight=3)
        result = ttk.LabelFrame(left, text="实时测试数据", padding=5); raw = ttk.LabelFrame(left, text="操作日志 / PowerShell 原始信息", padding=5)
        left.add(result, weight=2); left.add(raw, weight=5); self._build_results(result); self._build_raw_log(raw)
        actions = ttk.LabelFrame(right, text="测试操作", padding=5); parsed = ttk.LabelFrame(right, text="端口解析及报错 Log", padding=5)
        right.add(actions, weight=1); right.add(parsed, weight=4); self._build_actions(actions)
        parsed.rowconfigure(0, weight=1); parsed.columnconfigure(0, weight=1)
        self.parse_text = tk.Text(parsed, wrap=tk.NONE, height=10)
        parse_y = ttk.Scrollbar(parsed, orient=tk.VERTICAL, command=self.parse_text.yview)
        parse_x = ttk.Scrollbar(parsed, orient=tk.HORIZONTAL, command=self.parse_text.xview)
        self.parse_text.configure(yscrollcommand=parse_y.set, xscrollcommand=parse_x.set)
        self.parse_text.grid(row=0, column=0, sticky="nsew"); parse_y.grid(row=0, column=1, sticky="ns")
        parse_x.grid(row=1, column=0, sticky="ew")
        ttk.Button(parsed, text="清空解析日志", command=lambda: self.parse_text.delete("1.0", tk.END)).grid(row=2, column=0, columnspan=2, sticky="e", pady=3)

    def _build_results(self, parent):
        parent.rowconfigure(1, weight=1); parent.columnconfigure(0, weight=1)
        bar = ttk.Frame(parent); bar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Button(bar, text="导出 Excel", command=self._export_excel).pack(side=tk.LEFT, padx=3)
        ttk.Button(bar, text="清空当前缓存", command=self._clear_results).pack(side=tk.LEFT, padx=3)
        ttk.Button(bar, text="判定设置", command=self._open_standards).pack(side=tk.LEFT, padx=3)
        self.last_report_var = tk.StringVar(value="尚未生成统一日志"); ttk.Label(bar, textvariable=self.last_report_var, foreground="#555").pack(side=tk.LEFT, padx=10)
        columns = tuple(key for key,_head,_width in RESULT_COLUMNS)
        heads = tuple(head for _key,head,_width in RESULT_COLUMNS)
        self.result_tree = ttk.Treeview(parent, columns=columns, show="headings", height=7)
        for col, text, width in RESULT_COLUMNS:
            self.result_tree.heading(col, text=text); self.result_tree.column(col, width=width, minwidth=55, anchor=tk.CENTER)
        y = ttk.Scrollbar(parent, orient=tk.VERTICAL, command=self.result_tree.yview); x = ttk.Scrollbar(parent, orient=tk.HORIZONTAL, command=self.result_tree.xview)
        self.result_tree.configure(yscrollcommand=y.set, xscrollcommand=x.set); self.result_tree.grid(row=1, column=0, sticky="nsew"); y.grid(row=1,column=1,sticky="ns"); x.grid(row=2,column=0,sticky="ew")
        self.result_tree.bind("<Shift-MouseWheel>",lambda event:(self.result_tree.xview_scroll(-1 if event.delta>0 else 1,"units"),"break")[1])
        self.result_tree.tag_configure("pass", background="#eaf8ed"); self.result_tree.tag_configure("fail", background="#ffe5e5")

    def _build_raw_log(self, parent):
        parent.rowconfigure(1, weight=1); parent.columnconfigure(0, weight=1)
        topbar=ttk.Frame(parent);topbar.grid(row=0,column=0,columnspan=6,sticky="ew",pady=(0,4))
        ttk.Button(topbar,text="自定义测试",command=self._open_custom).pack(side=tk.LEFT,padx=3)
        self.operation_auto_var=tk.BooleanVar(value=bool(self.settings.get("autosave",{}).get("operation_log",False)));ttk.Checkbutton(topbar,text="操作日志自动保存",variable=self.operation_auto_var,command=self._toggle_operation_autosave).pack(side=tk.LEFT,padx=8)
        ttk.Label(topbar,text="定时/循环每轮生成独立Log，结束后生成汇总Log",foreground="#555").pack(side=tk.LEFT,padx=8)
        self.log_text = scrolledtext.ScrolledText(parent, wrap=tk.NONE, height=20); self.log_text.grid(row=1,column=0,columnspan=6,sticky="nsew")
        ttk.Button(parent,text="清空日志",command=lambda:self.log_text.delete("1.0",tk.END)).grid(row=2,column=0,padx=3,pady=3)
        ttk.Button(parent,text="保存到日志目录",command=self._save_ui_log).grid(row=2,column=1,padx=3,pady=3)
        ttk.Button(parent,text="停止当前测试",command=self._cancel).grid(row=2,column=2,padx=3,pady=3)
        self.operation_status_var=tk.StringVar(value="就绪"); ttk.Label(parent,textvariable=self.operation_status_var,foreground="#080").grid(row=2,column=5,sticky="e")

    def _build_actions(self, parent):
        parent.columnconfigure(0,weight=1); parent.columnconfigure(1,weight=1)
        ttk.Label(parent,text="FEC 直方图",font=("Arial",11,"bold")).grid(row=0,column=0,columnspan=2,sticky="w",padx=6,pady=(6,3))
        ttk.Button(parent,text="立即执行",command=self._run_joint).grid(row=1,column=0,sticky="ew",padx=4,pady=4)
        ttk.Button(parent,text="定时执行",command=self._schedule).grid(row=1,column=1,sticky="ew",padx=4,pady=4)
        self.shortcut_frame=ttk.LabelFrame(parent,text="快捷命令",padding=6)
        self.shortcut_frame.grid(row=2,column=0,columnspan=2,sticky="ew",padx=4,pady=(10,4));self._render_shortcuts()
        ttk.Label(parent,text="快捷命令请在“配置中心 → 命令配置”中修改。",foreground="#555",wraplength=350).grid(row=3,column=0,columnspan=2,sticky="w",padx=6,pady=4)

    # 可滚动端口面板
    def _build_port_dock(self):
        head=ttk.LabelFrame(self.root,text="交换机 / NIC 端口",padding=5);head.grid(row=2,column=0,sticky="ew",padx=7)
        top=ttk.Frame(head);top.pack(fill=tk.X);self.port_toggle=ttk.Button(top,text="▲ 隐藏端口面板",command=self._toggle_ports);self.port_toggle.pack(side=tk.LEFT,padx=3)
        ttk.Label(top,text="当前设备：").pack(side=tk.LEFT,padx=(12,2));self.port_slot_var=tk.StringVar(value="设备1")
        self.port_slot_combo=ttk.Combobox(top,textvariable=self.port_slot_var,state="readonly",width=9);self.port_slot_combo.pack(side=tk.LEFT);self.port_slot_combo.bind("<<ComboboxSelected>>",lambda _e:self._render_ports())
        self.port_role_var=tk.StringVar(value="switch")
        ttk.Radiobutton(top,text="交换机端口",variable=self.port_role_var,value="switch",command=self._render_ports).pack(side=tk.LEFT,padx=(12,2))
        ttk.Radiobutton(top,text="网卡端口",variable=self.port_role_var,value="nic",command=self._render_ports).pack(side=tk.LEFT,padx=2)
        ttk.Button(top,text="全选端口",command=self._select_all).pack(side=tk.LEFT,padx=(12,3));ttk.Button(top,text="取消当前组",command=self._select_none).pack(side=tk.LEFT,padx=3);ttk.Button(top,text="清除指定端口计数器",command=self._clear_selected_counters).pack(side=tk.LEFT,padx=3);ttk.Button(top,text="清空全部已选端口",command=self._clear_all_selections).pack(side=tk.LEFT,padx=3)
        self.port_count=tk.StringVar();ttk.Label(top,textvariable=self.port_count,foreground="#555").pack(side=tk.LEFT,padx=12)
        self.selection_summary=tk.StringVar();ttk.Label(top,textvariable=self.selection_summary,foreground="#c000a0").pack(side=tk.LEFT,padx=12)
        group=ttk.Frame(head);group.pack(fill=tk.X,pady=(5,0));ttk.Label(group,text="交换机拆分模式：").pack(side=tk.LEFT);self.breakout_var=tk.StringVar(value="2×");self.breakout_combo=ttk.Combobox(group,textvariable=self.breakout_var,values=tuple(f"{n}×" for n in BREAKOUT_COUNTS),state="readonly",width=6);self.breakout_combo.pack(side=tk.LEFT);self.breakout_combo.bind("<<ComboboxSelected>>",lambda _e:self._breakout_changed());ttk.Label(group,text="物理端口：").pack(side=tk.LEFT,padx=(15,2));self.physical_port_var=tk.StringVar(value="1");self.physical_port_combo=ttk.Combobox(group,textvariable=self.physical_port_var,state="readonly",width=7);self.physical_port_combo.pack(side=tk.LEFT);self.select_group_button=ttk.Button(group,text="选择整组",command=self._select_physical_group);self.select_group_button.pack(side=tk.LEFT,padx=4);self.clear_group_button=ttk.Button(group,text="取消整组",command=self._clear_physical_group);self.clear_group_button.pack(side=tk.LEFT,padx=4);ttk.Label(group,text="首路使用裸端口号：8× 时为 1、1/2 … 1/8",foreground="#555").pack(side=tk.LEFT,padx=12)
        self.port_body=ttk.Frame(self.root,padding=(7,3,7,6));self.port_body.grid(row=3,column=0,sticky="ew");self.port_body.columnconfigure(0,weight=1)
        self.port_canvas=tk.Canvas(self.port_body,height=225,highlightthickness=1,highlightbackground="#bbb");self.port_canvas.grid(row=0,column=0,sticky="ew")
        y=ttk.Scrollbar(self.port_body,orient=tk.VERTICAL,command=self.port_canvas.yview);y.grid(row=0,column=1,sticky="ns");x=ttk.Scrollbar(self.port_body,orient=tk.HORIZONTAL,command=self.port_canvas.xview);x.grid(row=1,column=0,sticky="ew");self.port_canvas.configure(yscrollcommand=y.set,xscrollcommand=x.set)
        self.port_inner=ttk.Frame(self.port_canvas,padding=6);self.port_window=self.port_canvas.create_window((0,0),window=self.port_inner,anchor="nw")
        self.port_inner.bind("<Configure>",lambda _e:self.port_canvas.configure(scrollregion=self.port_canvas.bbox("all")));self.port_canvas.bind("<Configure>",lambda e:self.port_canvas.itemconfigure(self.port_window,width=max(e.width,self.port_inner.winfo_reqwidth())))
        for w in (self.port_canvas,self.port_inner):w.bind("<MouseWheel>",self._scroll_y);w.bind("<Shift-MouseWheel>",self._scroll_x)

        self._refresh_slot_choices()

    def _slot(self):
        match=re.search(r"(\d+)$",self.port_slot_var.get());return max(0,int(match.group(1))-1) if match else 0
    def _profile(self, slot): return self.slot_profile_vars[slot].get() if hasattr(self,"slot_profile_vars") else self.settings["connections"][slot]["profile"]
    def _switch_port_count(self,slot):
        profile=self._profile(slot);fallback=32 if self.profiles[profile].get("switch_port_style")=="qm9790" else 64
        return int(self.profiles[profile].get("switch_port_count",fallback))
    def _switch_breakout(self,slot):return normalize_breakout_count(self.settings["connections"][slot].get("switch_breakout",2))
    def _devices(self, slot, role):
        profile=self._profile(slot)
        if role=="nic": return [f"mlx5_{i}" for i in range(int(self.profiles[profile].get("nic_count",1)))]
        return generate_switch_ports(self._switch_port_count(slot),self._switch_breakout(slot))

    def _render_ports(self):
        if not hasattr(self,"port_inner"):return
        for w in self.port_inner.winfo_children():w.destroy()
        self.port_buttons.clear();slot=self._slot();role=self.port_role_var.get();profile=self._profile(slot);devices=self._devices(slot,role);selected=self.selections[slot][role];selected.intersection_update(devices)
        switch_mode=role=="switch";state="readonly" if switch_mode else "disabled";self.breakout_combo.configure(state=state);self.physical_port_combo.configure(state=state);self.select_group_button.configure(state=tk.NORMAL if switch_mode else tk.DISABLED);self.clear_group_button.configure(state=tk.NORMAL if switch_mode else tk.DISABLED);self.breakout_var.set(f"{self._switch_breakout(slot)}×");physical_values=tuple(str(n) for n in range(1,self._switch_port_count(slot)+1)) if switch_mode else ();self.physical_port_combo.configure(values=physical_values)
        if switch_mode and self.physical_port_var.get() not in physical_values:self.physical_port_var.set("1")
        columns=12;suffix=f" · {self._switch_breakout(slot)}×拆分（首路为裸端口号）" if switch_mode else ""
        ttk.Label(self.port_inner,text=f"设备{slot+1} · {profile} · {'交换机端口' if switch_mode else '网卡端口'}{suffix}",font=("Arial",10,"bold")).grid(row=0,column=0,columnspan=columns,sticky="w",pady=(0,5))
        for i,device in enumerate(devices):
            is_selected=device in selected
            b=tk.Label(self.port_inner,text=f"✓ {device}" if is_selected else device,width=8,padx=5,pady=5,cursor="hand2",relief=tk.SUNKEN if is_selected else tk.RAISED,borderwidth=2,bg="#159447" if is_selected else "#f5f5f5",fg="#ffffff" if is_selected else "#111111",font=("Arial",9,"bold" if is_selected else "normal"),highlightthickness=2 if is_selected else 0,highlightbackground="#08752f");b.grid(row=1+i//columns,column=i%columns,padx=2,pady=2,sticky="ew");b.bind("<Button-1>",lambda _e,d=device:self._toggle_device(d));b.bind("<MouseWheel>",self._scroll_y);b.bind("<Shift-MouseWheel>",self._scroll_x);self.port_buttons[device]=b
        self.port_count.set(f"当前组共 {len(devices)} 个，已选 {len(selected)} 个");self._update_summary();self.port_canvas.configure(scrollregion=self.port_canvas.bbox("all"));self.port_canvas.yview_moveto(0)

    def _toggle_device(self,device):
        selected=self.selections[self._slot()][self.port_role_var.get()];selected.remove(device) if device in selected else selected.add(device);self._render_ports()
    def _select_all(self): self.selections[self._slot()][self.port_role_var.get()]=set(self._devices(self._slot(),self.port_role_var.get()));self._render_ports()
    def _select_none(self): self.selections[self._slot()][self.port_role_var.get()].clear();self._render_ports()
    def _clear_all_selections(self):
        if self.test_running:messagebox.showwarning("测试中","请先停止当前测试，再清空端口选择");return
        total=sum(len(groups[role]) for groups in self.selections.values() for role in ("switch","nic"))
        for groups in self.selections.values():groups["switch"].clear();groups["nic"].clear()
        self._render_ports();self._log("INFO",f"已清空全部设备的端口选择，共取消 {total} 个")
    def _clear_selected_counters(self):
        slot=self._slot();role=self.port_role_var.get();ports=sorted(self.selections[slot][role],key=self._device_key)
        if not ports:messagebox.showwarning("未选择端口","请先选择需要清除计数器的端口");return
        if not messagebox.askyesno("清除端口计数器",f"确定对设备{slot+1}已选端口执行 --pc？\n\n{', '.join(ports)}"):return
        self._run_port_action("clear_counters")
    def _breakout_changed(self):
        if self.port_role_var.get()!="switch":return
        slot=self._slot();count=normalize_breakout_count(self.breakout_var.get())
        if count==self._switch_breakout(slot):return
        self.settings["connections"][slot]["switch_breakout"]=count;self.selections[slot]["switch"].intersection_update(self._devices(slot,"switch"));self._save_settings();self._render_ports();self._log("INFO",f"设备{slot+1}交换机端口已切换为 {count}× 拆分")
    def _select_physical_group(self):
        if self.port_role_var.get()!="switch" or not self.physical_port_var.get():return
        slot=self._slot();self.selections[slot]["switch"].update(switch_port_group(int(self.physical_port_var.get()),self._switch_breakout(slot)));self._render_ports()
    def _clear_physical_group(self):
        if self.port_role_var.get()!="switch" or not self.physical_port_var.get():return
        slot=self._slot();self.selections[slot]["switch"].difference_update(switch_port_group(int(self.physical_port_var.get()),self._switch_breakout(slot)));self._render_ports()
    def _update_summary(self): self.selection_summary.set("    ".join(f"设备{i+1}: 交换机 {len(self.selections[i]['switch'])} / 网卡 {len(self.selections[i]['nic'])}" for i in self._active_slots()))
    def _scroll_y(self,e):self.port_canvas.yview_scroll(-1 if e.delta>0 else 1,"units");return "break"
    def _scroll_x(self,e):self.port_canvas.xview_scroll(-1 if e.delta>0 else 1,"units");return "break"
    def _toggle_ports(self):
        self.port_panel_visible=not self.port_panel_visible
        if self.port_panel_visible:self.port_body.grid();self.port_toggle.configure(text="▲ 隐藏端口面板")
        else:self.port_body.grid_remove();self.port_toggle.configure(text="▼ 显示端口面板")

    # 设备连接与配置中心
    def _active_slots(self):
        return [i for i, data in enumerate(self.settings["connections"]) if data.get("active", i == 0)]

    def _refresh_slot_rows(self):
        if not hasattr(self, "slot_detail_rows"): return
        for index in range(self.SLOT_COUNT):
            active = index == 0 or bool(self.settings["connections"][index].get("active"))
            if active:
                self.slot_add_buttons[index].grid_remove(); self.slot_detail_rows[index].grid()
            else:
                self.slot_detail_rows[index].grid_remove(); self.slot_add_buttons[index].grid()
        self._refresh_slot_choices()

    def _refresh_slot_choices(self):
        if not hasattr(self, "port_slot_combo"): return
        values = tuple(f"设备{i+1}" for i in self._active_slots())
        self.port_slot_combo.configure(values=values)
        if self.port_slot_var.get() not in values:
            self.port_slot_var.set(values[0])

    def _activate_slot(self, index):
        self.settings["connections"][index]["active"] = True
        self._save_settings(); self._refresh_slot_rows(); self.port_slot_var.set(f"设备{index+1}"); self._render_ports()
        self._log("INFO", f"已添加设备{index+1}，请在下拉框选择型号并完成设备配置")

    def _remove_slot(self, index):
        if index == 0: return
        self._disconnect(index, True); self.settings["connections"][index]["active"] = False
        self.selections[index] = {"switch": set(), "nic": set()}; self._save_settings(); self._refresh_slot_rows(); self._render_ports()
        self._log("INFO", f"已移除设备{index+1}")

    def _connection_summary(self,i):
        d=self.settings["connections"][i];return f"{d.get('host','')}  ·  {d.get('username','')}  ·  交换机 {normalize_breakout_count(d.get('switch_breakout',2))}×"
    def _profile_changed(self,i):
        d=self.settings["connections"][i];profile=self.slot_profile_vars[i].get();d.update(profile=profile,host=self.profiles[profile].get("host",""),username=self.profiles[profile].get("username",""),password="",sudo_password="");self.runtime_secrets[i]={"password":"","sudo_password":""};self._disconnect(i,True);self.selections[i]={"switch":set(),"nic":set()};self.slot_summaries[i].configure(text=self._connection_summary(i));self._save_settings();self._render_ports()
    def _endpoint(self,i):
        d=self.settings["connections"][i];p=self._profile(i);s=self.runtime_secrets[i]
        return EndpointConfig(f"连接{i+1}-{p}",d.get("host","").strip(),d.get("username","").strip(),s["password"],s["sudo_password"],self.profiles[p]["commands"]["switch"]["fec"])
    def _connect_slots(self,slots):
        if self.test_running:messagebox.showwarning("测试中","当前测试结束后再连接设备");return
        try:
            pairs=[(i,self._endpoint(i)) for i in slots]
            for _,c in pairs:c.validate()
        except ValueError as exc:messagebox.showerror("配置错误",str(exc));return
        self.operation_status_var.set("连接中...")
        def worker():
            def one(i,c):
                old=self.clients.pop(i,None)
                if old:old.close()
                client=SSHCommandClient(c)
                try:
                    client.connect();detail=""
                    if "QM9790" in c.label:
                        if c.username.strip().lower()!="root":
                            sudo_ok,sudo_output=client.execute("sudo -S -p '' true")
                            if not sudo_ok:raise RuntimeError("已连接SSH，但sudo权限验证失败："+(sudo_output or "请检查sudo/root密码"))
                        mst_ok,mst_output=client.execute("mst start");detail="MST初始化成功" if mst_ok else "MST初始化警告："+(mst_output or "未返回详细信息")
                    self.clients[i]=client;return i,True,detail
                except Exception as exc:client.close();return i,False,f"{type(exc).__name__}: {exc}"
            with ThreadPoolExecutor(max_workers=len(pairs)) as pool:results=[f.result() for f in [pool.submit(one,*pair) for pair in pairs]]
            self.root.after(0,lambda:self._after_connect(results))
        threading.Thread(target=worker,daemon=True).start()
    def _connect_all_active(self):
        self._connect_slots(self._active_slots())
    def _after_connect(self,results):
        for i,ok,error in results:self.slot_status_vars[i].set("已连接" if ok else "连接失败");self.slot_status_labels[i].configure(style="Connected.TLabel" if ok else "Disconnected.TLabel");self._log("INFO" if ok else "ERROR",f"连接{i+1} {'成功'+('；'+error if error else '') if ok else '失败: '+error}")
        self.operation_status_var.set("就绪")
    def _disconnect(self,i,quiet=False):
        if self.test_running and not quiet:messagebox.showwarning("测试中","请先停止当前测试");return
        client=self.clients.pop(i,None)
        if client:client.close()
        if hasattr(self,"slot_status_vars"):self.slot_status_vars[i].set("未连接");self.slot_status_labels[i].configure(style="Disconnected.TLabel")
        if not quiet:self._log("INFO",f"连接{i+1}已断开")
    def _disconnect_all(self):
        if self.test_running:messagebox.showwarning("测试中","请先停止当前测试");return
        for index in self._active_slots(): self._disconnect(index, True)
        self._log("INFO","所有已添加设备均已断开")

    def _open_devices(self):
        d=tk.Toplevel(self.root);d.title("设备配置");d.geometry("720x520");d.transient(self.root);d.grab_set();note=ttk.Notebook(d);note.pack(fill=tk.BOTH,expand=True,padx=10,pady=10);records={}
        for i in self._active_slots():
            data=self.settings["connections"][i];tab=ttk.Frame(note,padding=15);note.add(tab,text=f"设备{i+1}");tab.columnconfigure(1,weight=1);values={}
            for row,(key,label,value,secret) in enumerate((("profile","设备型号",data["profile"],False),("host","IP / Host",data.get("host",""),False),("username","用户名",data.get("username",""),False),("password","SSH 密码",self.runtime_secrets[i]["password"],True),("sudo_password","sudo 密码",self.runtime_secrets[i]["sudo_password"],True))):
                ttk.Label(tab,text=label+"：").grid(row=row,column=0,sticky="e",padx=6,pady=8);var=tk.StringVar(value=value);values[key]=var
                (ttk.Combobox(tab,textvariable=var,values=self.profile_names,state="readonly") if key=="profile" else ttk.Entry(tab,textvariable=var,show="*" if secret else "")).grid(row=row,column=1,sticky="ew",pady=8)
            breakout=tk.StringVar(value=f"{self._switch_breakout(i)}×");values["switch_breakout"]=breakout;ttk.Label(tab,text="交换机端口拆分：").grid(row=5,column=0,sticky="e",padx=6,pady=8);ttk.Combobox(tab,textvariable=breakout,values=tuple(f"{n}×" for n in BREAKOUT_COUNTS),state="readonly").grid(row=5,column=1,sticky="ew",pady=8)
            remember=tk.BooleanVar(value=bool(data.get("remember_password",True)));values["remember_password"]=remember
            ttk.Label(tab,text="首路使用裸端口号，例如8×为 1、1/2 … 1/8。",foreground="#555").grid(row=6,column=0,columnspan=2,sticky="w",pady=3)
            ttk.Checkbutton(tab,text="保存此设备及密码，下次启动自动加载",variable=remember).grid(row=7,column=0,columnspan=2,sticky="w",pady=(10,3))
            ttk.Label(tab,text="提示：启用后密码以明文写入程序目录的 settings.json，请妥善保管该文件。",foreground="#b06000").grid(row=8,column=0,columnspan=2,sticky="w",pady=3);records[i]=values
        def save():
            for i,v in records.items():
                password=v["password"].get();sudo_password=v["sudo_password"].get();remember=bool(v["remember_password"].get())
                self.settings["connections"][i].update(name=f"设备{i+1}",profile=v["profile"].get(),host=v["host"].get().strip(),username=v["username"].get().strip(),switch_breakout=normalize_breakout_count(v["switch_breakout"].get()),remember_password=remember,password=password if remember else "",sudo_password=sudo_password if remember else "");self.runtime_secrets[i]={"password":password,"sudo_password":sudo_password};self.slot_profile_vars[i].set(v["profile"].get());self.slot_summaries[i].configure(text=self._connection_summary(i));self._disconnect(i,True)
            self._save_settings();self._render_ports();self._log("INFO","设备配置已保存；勾选的设备密码会在下次启动自动加载");d.destroy()
        ttk.Button(d,text="保存配置",command=save).pack(pady=(0,12))

    def _open_commands(self):
        d=tk.Toplevel(self.root);d.title("命令配置");d.geometry("760x470");d.transient(self.root);d.grab_set();bar=ttk.Frame(d,padding=10);bar.pack(fill=tk.X)
        pv,rv,av=tk.StringVar(value=self.profile_names[0]),tk.StringVar(value="switch"),tk.StringVar(value="fec")
        for label,var,values in (("型号",pv,self.profile_names),("命令组",rv,("switch","nic","system"))):ttk.Label(bar,text=label+"：").pack(side=tk.LEFT);ttk.Combobox(bar,textvariable=var,values=values,state="readonly",width=12).pack(side=tk.LEFT,padx=4)
        ttk.Label(bar,text="操作：").pack(side=tk.LEFT);ac=ttk.Combobox(bar,textvariable=av,state="readonly",width=20);ac.pack(side=tk.LEFT,padx=4)
        text=scrolledtext.ScrolledText(d,height=13,wrap=tk.WORD);text.pack(fill=tk.BOTH,expand=True,padx=10,pady=5);ttk.Label(d,text="端口/网卡命令用 {device} 代入已选端口；系统命令可以不带 {device}。",foreground="#555").pack(anchor="w",padx=10)
        def load(*_):text.delete("1.0",tk.END);text.insert("1.0",self.profiles[pv.get()]["commands"][rv.get()].get(av.get(),""))
        def refresh(*_):
            vals=tuple(self.profiles[pv.get()]["commands"][rv.get()]);ac.configure(values=vals)
            if av.get() not in vals:av.set(vals[0])
            load()
        pv.trace_add("write",refresh);rv.trace_add("write",refresh);av.trace_add("write",load);refresh()
        def save():
            command=text.get("1.0",tk.END).strip()
            if not command or (rv.get() in ("switch","nic") and "{device}" not in command):messagebox.showerror("错误","命令不能为空；端口/网卡命令必须包含 {device}",parent=d);return
            self.profiles[pv.get()]["commands"][rv.get()][av.get()]=command;self._save_settings();self._log("INFO","命令配置已保存");d.destroy()
        footer=ttk.Frame(d);footer.pack(pady=10)
        ttk.Button(footer,text="保存当前命令",command=save).pack(side=tk.LEFT,padx=5)
        ttk.Button(footer,text="配置三个快捷命令",command=lambda:(d.destroy(),self._open_shortcuts())).pack(side=tk.LEFT,padx=5)

    def _open_paths(self):
        d=tk.Toplevel(self.root);d.title("文件路径配置");d.geometry("760x250");d.transient(self.root);d.grab_set();d.columnconfigure(1,weight=1);lv,xv=tk.StringVar(value=self._log_dir()),tk.StringVar(value=self._excel_dir())
        def choose(v):
            path=filedialog.askdirectory(parent=d,initialdir=v.get() or APP_DIR)
            if path:v.set(path)
        for row,(label,var) in enumerate((("统一日志目录",lv),("Excel 目录",xv))):ttk.Label(d,text=label+"：").grid(row=row,column=0,padx=10,pady=15);ttk.Entry(d,textvariable=var).grid(row=row,column=1,sticky="ew");ttk.Button(d,text="选择",command=lambda v=var:choose(v)).grid(row=row,column=2,padx=10)
        def save():
            self.settings["paths"]={"logs":lv.get().strip(),"excel":xv.get().strip()}
            for path in (self._log_dir(),self._excel_dir()):os.makedirs(path,exist_ok=True)
            self._save_settings();self.log_path_var.set(self._log_dir());self._log("INFO","统一日志和 Excel 目录已保存");d.destroy()
        ttk.Button(d,text="保存",command=save).grid(row=2,column=0,columnspan=3,pady=15)

    def _open_storage(self):
        try:
            for path in (self._log_dir(),self._excel_dir()):
                os.makedirs(path,exist_ok=True)
                if sys.platform.startswith("win"):os.startfile(path)
                else:subprocess.Popen(["open" if sys.platform=="darwin" else "xdg-open",path])
            self._log("INFO","已打开统一日志目录和 Excel 目录")
        except Exception as exc:messagebox.showerror("无法打开目录",str(exc))
    def _open_config_file(self):
        try:
            if sys.platform.startswith("win"): os.startfile(CONFIG_FILE)
            else: subprocess.Popen(["open" if sys.platform=="darwin" else "xdg-open",CONFIG_FILE])
        except Exception as exc: messagebox.showerror("无法打开配置文件",str(exc))
    def _open_windows_powershell(self):
        if not sys.platform.startswith("win"): return
        subprocess.Popen(["powershell.exe", "-NoExit", "-Command", "Set-Location", "-LiteralPath", APP_DIR])
    def _open_windows_cmd(self):
        if not sys.platform.startswith("win"): return
        subprocess.Popen(["cmd.exe", "/K", "cd", "/d", APP_DIR])
    def _open_windows_ssh(self):
        if not sys.platform.startswith("win"): return
        slot=self._slot();data=self.settings["connections"][slot]
        subprocess.Popen(["cmd.exe", "/K", "ssh", f"{data.get('username','')}@{data.get('host','')}"])
    def _open_standards(self):
        def save(values):self.settings["standards"]=values;self._save_settings();self._log("INFO","数值判定标准已保存")
        StandardSettingsDialog(self.root,self.settings["standards"],save)

    # 快捷命令与自定义命令
    def _render_shortcuts(self):
        for w in self.shortcut_frame.winfo_children():w.destroy()
        for i,s in enumerate(self.settings["shortcuts"][:3]):ttk.Button(self.shortcut_frame,text=s.get("name",f"快捷功能{i+1}"),command=lambda n=i:self._run_shortcut(n)).grid(row=0,column=i,sticky="ew",padx=3);self.shortcut_frame.columnconfigure(i,weight=1)
    def _open_shortcuts(self):
        d=tk.Toplevel(self.root);d.title("配置快捷命令");d.geometry("780x520");d.transient(self.root);d.grab_set();note=ttk.Notebook(d);note.pack(fill=tk.BOTH,expand=True,padx=10,pady=10);items=self.settings["shortcuts"]
        while len(items)<3:items.append({"name":f"快捷功能{len(items)+1}","role":"system","command":""})
        records=[]
        for i,s in enumerate(items[:3]):
            tab=ttk.Frame(note,padding=12);note.add(tab,text=f"快捷功能{i+1}");tab.columnconfigure(1,weight=1);tab.rowconfigure(2,weight=1);nv,rv=tk.StringVar(value=s["name"]),tk.StringVar(value=s["role"])
            ttk.Label(tab,text="按钮名称：").grid(row=0,column=0);ttk.Entry(tab,textvariable=nv).grid(row=0,column=1,sticky="ew",pady=8);ttk.Label(tab,text="作用对象：").grid(row=1,column=0);ttk.Combobox(tab,textvariable=rv,values=("switch","nic","system"),state="readonly").grid(row=1,column=1,sticky="ew",pady=8);ttk.Label(tab,text="命令：").grid(row=2,column=0,sticky="n");cmd=scrolledtext.ScrolledText(tab,height=10,wrap=tk.WORD);cmd.grid(row=2,column=1,sticky="nsew");cmd.insert("1.0",s["command"]);records.append((nv,rv,cmd))
        def save():
            values=[]
            for nv,rv,cmd in records:
                text=cmd.get("1.0",tk.END).strip()
                if not nv.get().strip() or not text or (rv.get() in ("switch","nic") and "{device}" not in text):messagebox.showerror("配置错误","名称和命令不能为空；端口/网卡命令必须包含 {device}",parent=d);return
                values.append({"name":nv.get().strip(),"role":rv.get(),"command":text})
            self.settings["shortcuts"]=values;self._save_settings();self._render_shortcuts();self._log("INFO","快捷命令已保存");d.destroy()
        ttk.Button(d,text="保存快捷命令",command=save).pack(pady=(0,12))
    def _open_custom(self):
        d=tk.Toplevel(self.root);d.title("自定义测试");d.geometry("700x450");d.transient(self.root);d.grab_set();bar=ttk.Frame(d,padding=10);bar.pack(fill=tk.X);sv,rv,nv=tk.StringVar(value=self.port_slot_var.get()),tk.StringVar(value=self.port_role_var.get()),tk.StringVar(value="自定义测试")
        for label,var,vals in (("设备",sv,tuple(f"设备{i+1}" for i in self._active_slots())),("对象",rv,("switch","nic","system"))):ttk.Label(bar,text=label+"：").pack(side=tk.LEFT);ttk.Combobox(bar,textvariable=var,values=vals,state="readonly",width=10).pack(side=tk.LEFT,padx=5)
        ttk.Label(d,text="测试名称：").pack(anchor="w",padx=10);ttk.Entry(d,textvariable=nv).pack(fill=tk.X,padx=10);ttk.Label(d,text="命令（switch/nic 使用 {device}）：").pack(anchor="w",padx=10,pady=(8,0));cmd=scrolledtext.ScrolledText(d,height=12,wrap=tk.WORD);cmd.pack(fill=tk.BOTH,expand=True,padx=10,pady=5)
        def run():
            text=cmd.get("1.0",tk.END).strip()
            if not text or (rv.get() in ("switch","nic") and "{device}" not in text):messagebox.showerror("输入错误","命令不能为空；端口/网卡命令必须包含 {device}",parent=d);return
            try:task=self._make_task(max(0,int(re.search(r"(\d+)$",sv.get()).group(1))-1),rv.get(),"custom",text,nv.get().strip() or "自定义测试")
            except (ValueError,RuntimeError) as exc:messagebox.showerror("无法开始",str(exc),parent=d);return
            d.destroy();self._run_tasks([task],"custom")
        ttk.Button(d,text="执行",command=run).pack(pady=10)

    # 测试调度
    @staticmethod
    def _device_key(value):
        m=re.match(r"(?:mlx5_)?(\d+)(?:/(\d+))?$",value);return (int(m.group(1)),int(m.group(2) or 0)) if m else (9999,value)
    def _make_task(self,slot,role,action,command=None,name=None):
        client=self.clients.get(slot)
        if not client or not client.connected:raise RuntimeError(f"设备{slot+1}未连接")
        profile=self._profile(slot);command=command or self.profiles[profile]["commands"][role][action]
        if role=="system" and "{device}" not in command:devices=("system",)
        else:
            group="nic" if role=="nic" else "switch";devices=tuple(sorted(self.selections[slot][group],key=self._device_key))
            if not devices:raise ValueError(f"请先选择设备{slot+1}的{'网卡' if group=='nic' else '交换机'}端口")
        side=f"设备{slot+1}|{profile}|{'系统' if role=='system' else ('网卡端' if role=='nic' else '交换机端')}"
        return TestTask(side,client,devices,name or action,command)
    def _run_port_action(self,action):
        try:task=self._make_task(self._slot(),self.port_role_var.get(),action)
        except (ValueError,RuntimeError) as exc:messagebox.showerror("无法开始",str(exc));return
        self._run_tasks([task],action)
    def _run_system_action(self,action):
        slot=self._slot();profile=self._profile(slot);role="nic" if action=="nic_fec" else "system"
        try:task=self._make_task(slot,role,action,self.profiles[profile]["commands"]["system"][action])
        except (ValueError,RuntimeError) as exc:messagebox.showerror("无法开始",str(exc));return
        self._run_tasks([task],action)
    def _joint_tasks(self):
        tasks=[]
        for slot in self._active_slots():
            for role in ("switch","nic"):
                if self.selections[slot][role]: tasks.append(self._make_task(slot,role,"fec"))
        if not tasks: raise ValueError("请先在已添加设备中选择至少一个交换机或 NIC 端口")
        return tasks
    def _run_joint(self):
        try:tasks=self._joint_tasks()
        except (ValueError,RuntimeError) as exc:messagebox.showerror("无法开始",str(exc));return
        self._run_tasks(tasks,"joint_fec")
    def _schedule(self):
        try:tasks=self._joint_tasks()
        except (ValueError,RuntimeError) as exc:messagebox.showerror("无法开始",str(exc));return
        d=tk.Toplevel(self.root);d.title("定时联合 FEC");d.geometry("540x360");d.transient(self.root);d.grab_set();interval=tk.StringVar(value="1");interval_unit=tk.StringVar(value="分钟");uc,cycles=tk.BooleanVar(value=True),tk.StringVar(value="10");ud,duration=tk.BooleanVar(value=False),tk.StringVar(value="60");duration_unit=tk.StringVar(value="分钟")
        ttk.Label(d,text="循环间隔：").grid(row=0,column=0,padx=12,pady=14);interval_box=ttk.Frame(d);interval_box.grid(row=0,column=1,sticky="ew");ttk.Entry(interval_box,textvariable=interval,width=15).pack(side=tk.LEFT,fill=tk.X,expand=True);ttk.Combobox(interval_box,textvariable=interval_unit,values=("分钟","秒"),state="readonly",width=7).pack(side=tk.LEFT,padx=5);ttk.Checkbutton(d,text="按循环次数停止",variable=uc).grid(row=1,column=0,sticky="w",padx=12,pady=10);ttk.Entry(d,textvariable=cycles).grid(row=1,column=1,sticky="ew");ttk.Checkbutton(d,text="按持续时间停止",variable=ud).grid(row=2,column=0,sticky="w",padx=12,pady=10);duration_box=ttk.Frame(d);duration_box.grid(row=2,column=1,sticky="ew");ttk.Entry(duration_box,textvariable=duration,width=15).pack(side=tk.LEFT,fill=tk.X,expand=True);ttk.Combobox(duration_box,textvariable=duration_unit,values=("分钟","秒"),state="readonly",width=7).pack(side=tk.LEFT,padx=5);ttk.Label(d,text="两种方式可同时启用，任一条件先达到即停止。\n循环间隔和持续时间默认单位均为分钟。",foreground="#555").grid(row=3,column=0,columnspan=2,sticky="w",padx=12,pady=12);d.columnconfigure(1,weight=1)
        def start():
            try:
                if not uc.get() and not ud.get():raise ValueError("至少启用一种停止条件")
                interval_seconds=float(interval.get())*(60 if interval_unit.get()=="分钟" else 1);duration_minutes=float(duration.get()) if duration_unit.get()=="分钟" else float(duration.get())/60;repeat={"interval_seconds":interval_seconds,"max_cycles":int(cycles.get()) if uc.get() else None,"duration_minutes":duration_minutes if ud.get() else None}
            except ValueError as exc:messagebox.showerror("输入错误",str(exc),parent=d);return
            d.destroy();self._run_tasks(tasks,"scheduled_fec",repeat)
        ttk.Button(d,text="开始定时测试",command=start).grid(row=4,column=0,columnspan=2,pady=12)
    def _run_shortcut(self,i):
        s=self.settings["shortcuts"][i]
        try:task=self._make_task(self._slot(),s["role"],"custom",s["command"],s["name"])
        except (ValueError,RuntimeError) as exc:messagebox.showerror("无法开始",str(exc));return
        self._run_tasks([task],f"shortcut_{i+1}")
    def _run_tasks(self,tasks,name,repeat=None):
        if self.test_running:messagebox.showwarning("测试中","当前已有测试在运行");return
        product=self.product_var.get().strip() or name;self.current_file_tag="scheduled" if repeat else "realtime";self.current_is_repeat=bool(repeat);self.current_target_cycles=repeat.get("max_cycles") if repeat else None;self.current_expected_each_round=sum(len(task.devices) for task in tasks);first=tasks[0].client;second=tasks[1].client if len(tasks)>1 else first;self.runner=JointTestRunner(first,second,lambda m:self._log("INFO",m));self.test_running=True;self.operation_status_var.set("测试中...");self._log("INFO",f"开始测试：{name}")
        def worker():
            try:
                if repeat:path,results,rounds=self.runner.run_repeated_tasks(tasks,self._log_dir(),product,file_tag=self.current_file_tag,autosave_round_logs=bool(self.settings.get("autosave",{}).get("operation_log",False)),**repeat)
                else:path,results=self.runner.run_tasks(tasks,self._log_dir(),product,file_tag=self.current_file_tag);rounds=1
                self.root.after(0,lambda:self._after_test(path,results,rounds))
            except Exception as exc:self.root.after(0,lambda exc=exc:self._test_error(exc))
        threading.Thread(target=worker,daemon=True).start()
    def _cancel(self):
        if self.runner and self.test_running:self.runner.cancel_event.set();self._log("WARNING","已请求停止；当前远程命令完成后结束")

    # 解析、统一日志和 Excel
    @staticmethod
    def _side_parts(side):
        p=side.split("|",2);return tuple(p+[""]*(3-len(p)))
    def _after_test(self,path,results,rounds):
        self.test_running=False;self.operation_status_var.set("就绪");verdicts=[]
        for index,item in enumerate(results):
            if self.current_is_repeat:
                round_number=index//max(1,self.current_expected_each_round)+1;total=self.current_target_cycles or rounds;cycle=f"[{round_number}/{total}]"
            else:cycle="N/A"
            verdict,reasons,parsed=self._insert_result(item,os.path.basename(path),cycle);verdicts.append(verdict);slot,profile,role=self._side_parts(item.side);self._log("INFO",f"[{slot}/{profile}/{role}/{item.device}] 命令: {item.command}\n{item.output}");detail="；".join(reasons) if reasons else "符合已启用标准";line=f"{slot} {profile} {role} {item.device} {item.test_name}: {verdict}；{detail}；解析={parsed}";self._parse_log(line)
        self.last_report_var.set(f"统一日志：{os.path.basename(path)}");passed=verdicts.count("PASS");failed=verdicts.count("FAIL");self._log("INFO",f"测试完成：判定通过 {passed} 条，未通过 {failed} 条，共 {rounds} 轮；统一日志：{path}");messagebox.showinfo("测试完成",f"判定通过 {passed}/{len(verdicts)}\n完成 {rounds} 轮\n\n统一日志：\n{path}")
    def _test_error(self,exc):self.test_running=False;self.operation_status_var.set("失败");self._log("ERROR",f"测试失败: {type(exc).__name__}: {exc}");self._parse_log(f"[ERROR] {exc}");messagebox.showerror("测试失败",str(exc))
    def _insert_result(self,item,log_name,cycle="N/A"):
        parsed=parse_mlxlink_output(item.output);verdict,reasons=evaluate_result(item.success,item.test_name,parsed,self.settings["standards"]);slot,profile,role=self._side_parts(item.side);row=build_detailed_result_row(timestamp=item.finished_at.strftime("%Y-%m-%d %H:%M:%S"),log_name=log_name,slot=slot,model=profile,role=role,port=item.device,test_name=ACTION_NAMES.get(item.test_name,item.test_name),verdict=verdict,parsed=parsed,cycle=cycle);self.result_rows.append(row);self.result_tree.insert("",tk.END,values=row,tags=("pass" if row[RESULT_VERDICT_INDEX]=="PASS" else "fail",));return verdict,reasons,parsed
    def _clear_results(self):
        for item in self.result_tree.get_children():self.result_tree.delete(item)
        self.result_rows.clear()
    def _export_excel(self):
        if not self.result_rows:messagebox.showwarning("无数据","当前没有可导出的测试数据");return
        try:from openpyxl import Workbook;from openpyxl.utils import get_column_letter
        except ImportError:messagebox.showerror("缺少依赖","请安装 openpyxl");return
        directory=self._excel_dir();os.makedirs(directory,exist_ok=True);safe=re.sub(r'[<>:"/\\|?*\x00-\x1f]+',"_",self.product_var.get().strip() or "product");default=os.path.join(directory,f"{safe}_{self.current_file_tag}_results_{datetime.now():%Y%m%d_%H%M%S}.xlsx");path=filedialog.asksaveasfilename(title="导出实时测试数据",initialdir=directory,initialfile=os.path.basename(default),defaultextension=".xlsx",filetypes=(("Excel 工作簿","*.xlsx"),))
        if not path:return
        book=Workbook();sheet=book.active;sheet.title="联合测试结果";sheet.append([self.result_tree.heading(c,"text") for c in self.result_tree["columns"]])
        for row in self.result_rows:sheet.append(row)
        sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
        for index,(_key,_label,width) in enumerate(RESULT_COLUMNS,1):sheet.column_dimensions[get_column_letter(index)].width=min(32,max(10,width/7))
        book.save(path);self._log("INFO",f"Excel 已导出：{path}");messagebox.showinfo("导出完成",f"Excel 已保存到：\n{path}")
    def _save_ui_log(self):
        os.makedirs(self._log_dir(),exist_ok=True);path=filedialog.asksaveasfilename(title="导出操作日志",initialdir=self._log_dir(),initialfile=f"operation_{datetime.now():%Y%m%d_%H%M%S}.txt",defaultextension=".txt",filetypes=(("文本文件","*.txt"),))
        if not path:return
        with open(path,"w",encoding="utf-8") as f:f.write(self.log_text.get("1.0",tk.END))
        self._log("INFO",f"操作日志已保存：{path}")
    def _toggle_operation_autosave(self):
        checked=bool(self.operation_auto_var.get());self.settings.setdefault("autosave",{})["operation_log"]=checked;self._save_settings();self._log("INFO",f"操作日志自动保存已{'开启' if checked else '关闭'}")
    def _log(self,level,message):self.events.put(("raw",f"[{datetime.now():%Y-%m-%d %H:%M:%S.%f}] [{level}] {message}"))
    def _parse_log(self,message):self.events.put(("parse",f"[{datetime.now():%Y-%m-%d %H:%M:%S.%f}] {message}"))
    def _drain_events(self):
        try:
            while True:
                target,message=self.events.get_nowait();widget=self.parse_text if target=="parse" else self.log_text;widget.insert(tk.END,message.rstrip()+"\n");widget.see(tk.END)
        except queue.Empty:pass
        self.root.after(80,self._drain_events)
    def _on_close(self):
        if self.runner:self.runner.cancel_event.set()
        for client in self.clients.values():client.close()
        self.root.destroy()


JointTesterGUI = MultiDeviceTesterGUI
