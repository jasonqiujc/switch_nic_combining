# -*- coding: utf-8 -*-
"""网卡 / 交换机联合测试 Windows Qt 界面。"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QDoubleSpinBox, QSplitter,
    QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QToolButton, QVBoxLayout, QWidget,
)

from joint_tester import (
    BREAKOUT_COUNTS, EndpointConfig, JointTestRunner, SSHCommandClient, TestTask,
    generate_switch_ports, normalize_breakout_count, switch_port_group,
)
from result_analysis import (
    DEFAULT_STANDARDS, RESULT_COLUMNS, RESULT_VERDICT_INDEX, build_detailed_result_row,
    evaluate_result, parse_mlxlink_output,
)


SOURCE_DIR = os.path.dirname(os.path.abspath(__file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", SOURCE_DIR)
if getattr(sys, "frozen", False) and sys.platform == "darwin":
    # macOS .app包内部不应写入settings/log。测试时可用专用环境变量改到临时目录。
    APP_DIR = os.environ.get("NIC_SWITCH_TESTER_DATA_DIR") or os.path.join(
        os.path.expanduser("~/Library/Application Support"), "NIC Switch Joint Tester"
    )
else:
    APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else SOURCE_DIR
CONFIG_FILE = os.path.join(APP_DIR, "settings.json")
DEFAULT_CONFIG_FILE = os.path.join(BUNDLE_DIR, "settings.default.json")
SLOT_COUNT = 3
ACTION_LABELS = {
    "fec": "FEC直方图",
    "clear_counters": "清除端口计数器",
    "ber": "查看误码率",
    "status": "查看端口状态",
    "enter_test": "进入跑流模式",
    "tuning": "进入调谐模式",
    "exit_test": "退出PRBS模式",
    "temperature": "查看温度",
    "connection_status": "查询连接状态",
    "aggregate": "端口聚合",
    "split": "端口拆分",
    "split_status": "查看端口拆分情况",
    "start_opensmd": "启动opensmd服务",
    "start_mst": "启动MST服务",
    "service_status": "检查服务状态",
}
COMMAND_ACTION_LABELS = {
    **ACTION_LABELS,
    "fec": "FEC直方图",
    "clear_counters": "清除指定端口计数器",
}

MODERN_STYLE = r"""
QWidget { font-family: "Segoe UI", "Microsoft YaHei UI"; font-size: 12px; color: #172033; }
QMainWindow, QDialog { background: #f3f6fb; }
QGroupBox { background: #ffffff; border: 1px solid #dbe3ef; border-radius: 7px; margin-top: 11px; padding: 7px 5px 5px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #334155; }
QPushButton, QToolButton { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px; min-height: 24px; padding: 0 8px; }
QPushButton:hover, QToolButton:hover { border-color: #3b82f6; background: #eff6ff; }
QPushButton:pressed, QToolButton:pressed { background: #dbeafe; }
QPushButton#primaryButton { color: white; background: #2563eb; border-color: #2563eb; font-weight: 600; }
QPushButton#primaryButton:hover { background: #1d4ed8; }
QPushButton#dangerButton { color: #b91c1c; background: #fff1f2; border-color: #fecdd3; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: white; border: 1px solid #cbd5e1; border-radius: 4px; min-height: 24px; padding: 0 5px; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border: 1px solid #3b82f6; }
QPlainTextEdit, QTextEdit, QTableWidget { background: #ffffff; border: 1px solid #dbe3ef; border-radius: 4px; selection-background-color: #bfdbfe; }
QHeaderView::section { background: #eaf0f8; border: none; border-right: 1px solid #d8e0eb; border-bottom: 1px solid #cbd5e1; padding: 4px; font-weight: 600; }
QTableWidget { gridline-color: #e2e8f0; alternate-background-color: #f8fafc; }
QTabWidget::pane { background: white; border: 1px solid #dbe3ef; border-radius: 5px; }
QTabBar::tab { background: #e8edf5; padding: 5px 12px; margin-right: 2px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
QTabBar::tab:selected { background: white; color: #2563eb; font-weight: 600; }
QMenuBar { background: #ffffff; border-bottom: 1px solid #dbe3ef; padding: 1px; }
QMenuBar::item:selected, QMenu::item:selected { background: #dbeafe; color: #1d4ed8; }
QMenu { background: white; border: 1px solid #cbd5e1; padding: 3px; }
QSplitter::handle { background: #dbe3ef; width: 2px; height: 2px; }
QScrollBar:horizontal, QScrollBar:vertical { background: #edf2f7; border: none; margin: 0; }
QScrollBar::handle:horizontal, QScrollBar::handle:vertical { background: #94a3b8; border-radius: 5px; min-width: 30px; min-height: 30px; }
QToolButton#portButton { min-width: 50px; max-width: 64px; min-height: 24px; max-height: 24px; padding: 0 4px; background: #f8fafc; font-size: 12px; }
QToolButton#portButton[selected="true"] { color: white; background: #16a34a; border: 1px solid #087b36; font-weight: 700; }
QLabel#statusOk { color: #15803d; font-weight: 700; }
QLabel#statusBad { color: #dc2626; font-weight: 700; }
QLabel#muted { color: #64748b; }
"""


def deep_merge(target, defaults):
    for key, value in defaults.items():
        if key not in target:
            target[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(target[key], dict):
            deep_merge(target[key], value)
    return target


class Bridge(QObject):
    log = Signal(str, str)
    connected = Signal(object)
    progress = Signal(str)
    partial = Signal(str, object, int)
    finished = Signal(str, object, int)
    failed = Signal(str)


class ResultTable(QTableWidget):
    """保留普通滚轮的纵向滚动，Shift+滚轮或触摸板横向手势滚动宽表格。"""
    def wheelEvent(self, event):
        pixel=event.pixelDelta();angle=event.angleDelta();horizontal=pixel.x() or angle.x()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            horizontal=pixel.y() or angle.y()
        if horizontal:
            bar=self.horizontalScrollBar();bar.setValue(bar.value()-horizontal);event.accept();return
        super().wheelEvent(event)


class JointTesterQtWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("NIC And Switch Joint Test Tool V3.12 Qt")
        self.resize(1680, 920); self.setMinimumSize(1100, 700)
        self.settings = self._load_settings(); self.profiles = self.settings["profiles"]
        self.profile_names = list(self.profiles)
        self.runtime_secrets = [{"password": x.get("password", ""), "sudo_password": x.get("sudo_password", "")} for x in self.settings["connections"]]
        self.clients = {}; self.selections = {i: {"switch": set(), "nic": set()} for i in range(SLOT_COUNT)}
        self.result_rows = []; self.port_buttons = {}; self.runner = None; self.test_running = False
        self.current_run_verdicts = []; self.current_run_result_count = 0; self.current_target_cycles = None
        self.current_file_tag = "realtime"; self.current_run_rows_start = 0
        self.auto_excel_path = None
        self.bridge = Bridge(); self.bridge.log.connect(self._append_log); self.bridge.connected.connect(self._after_connect)
        self.bridge.progress.connect(self._update_test_progress); self.bridge.partial.connect(self._after_partial_test)
        self.bridge.finished.connect(self._after_test); self.bridge.failed.connect(self._test_error)
        self._build_menu(); self._build_ui(); self._refresh_device_rows(); self._render_ports()
        self._emit_log("INFO", "Qt界面已启动；支持1-3台设备")

    # configuration
    def _load_settings(self):
        os.makedirs(APP_DIR, exist_ok=True)
        if not os.path.exists(CONFIG_FILE):
            shutil.copyfile(DEFAULT_CONFIG_FILE, CONFIG_FILE)
        with open(CONFIG_FILE, encoding="utf-8") as file: settings = json.load(file)
        with open(DEFAULT_CONFIG_FILE, encoding="utf-8") as file: defaults = json.load(file)
        deep_merge(settings, defaults)
        settings["config_version"] = defaults.get("config_version", "3.12")
        settings.setdefault("autosave", {}).setdefault("operation_log", False)
        while len(settings["connections"]) < SLOT_COUNT:
            item = copy.deepcopy(defaults["connections"][min(len(settings["connections"]), len(defaults["connections"]) - 1)])
            item["name"] = f"设备{len(settings['connections']) + 1}"; settings["connections"].append(item)
        settings["connections"] = settings["connections"][:SLOT_COUNT]
        profiles=settings.get("profiles",{})
        fallback_profile=next(iter(profiles),"QM9790")
        def enrich_device(item):
            legacy=item.get("profile") if item.get("profile") in profiles else fallback_profile
            template=profiles.get(legacy,{})
            source_id="01:00.0" if legacy=="NV5600" else "lid-2"
            device_id=item.get("device_id",source_id)
            commands=copy.deepcopy(item.get("commands") or template.get("commands",{}))
            if not item.get("commands"):
                for group in commands.values():
                    for action,value in list(group.items()):group[action]=str(value).replace(source_id,"{device_id}")
            item.setdefault("library_id",uuid.uuid4().hex)
            item.setdefault("device_type",legacy or "linux")
            item.setdefault("description","")
            item["device_id"]=device_id
            item.setdefault("switch_port_count",int(template.get("switch_port_count",32)))
            item.setdefault("nic_count",int(template.get("nic_count",21)))
            item.setdefault("com_port","")
            item.setdefault("baud_rate",115200)
            item.setdefault("serial_device_type","")
            item.setdefault("initialize_mst",legacy=="QM9790")
            item["commands"]=commands
            item["profile"]=legacy
            return item
        for i, item in enumerate(settings["connections"]):
            item.setdefault("active", i == 0); item.setdefault("remember_password", True)
            item.setdefault("password", ""); item.setdefault("sudo_password", "")
            item["switch_breakout"] = normalize_breakout_count(item.get("switch_breakout", 2));enrich_device(item)
        settings["connections"][0]["active"] = True
        settings["standards"] = deep_merge(settings.get("standards", {}), DEFAULT_STANDARDS)
        if not isinstance(settings.get("device_history"), list): settings["device_history"] = []
        for record in settings["device_history"]:
            record.setdefault("name", f"{record.get('profile','设备')}-{record.get('host','')}")
            record["switch_breakout"] = normalize_breakout_count(record.get("switch_breakout",2));enrich_device(record)
        history_by_identity={(item.get("host"),item.get("username")):item for item in settings["device_history"]}
        identities=set(history_by_identity)
        for item in settings["connections"]:
            identity=(item.get("host"),item.get("username"))
            if identity in history_by_identity:
                record=history_by_identity[identity];item["library_id"]=record["library_id"]
                for key in ("device_type","description","device_id","switch_port_count","nic_count","com_port","baud_rate","serial_device_type","initialize_mst","commands"):
                    item[key]=copy.deepcopy(record.get(key,item.get(key)))
            if item.get("active") and item.get("host") and item.get("username") and identity not in identities:
                keep=bool(item.get("remember_password",False));record=copy.deepcopy(item);record.update({"name":item.get("device_name") or f"{item.get('device_type','设备')}-{item.get('host','')}","remember_password":keep,"password":item.get("password","") if keep else "","sudo_password":item.get("sudo_password","") if keep else "","last_used":"已保存配置"});settings["device_history"].append(record);identities.add(identity)
        self._write_settings(settings); return settings

    @staticmethod
    def _write_settings(settings):
        temp = CONFIG_FILE + ".tmp"
        with open(temp, "w", encoding="utf-8") as file: json.dump(settings, file, ensure_ascii=False, indent=2)
        os.replace(temp, CONFIG_FILE)

    def _save_settings(self): self._write_settings(self.settings)
    def _log_dir(self): return self.settings["paths"].get("logs", "").strip() or os.path.join(APP_DIR, "test_reports")
    def _excel_dir(self): return self.settings["paths"].get("excel", "").strip() or os.path.join(APP_DIR, "excel_reports")
    def _active_slots(self): return [i for i, x in enumerate(self.settings["connections"]) if x.get("active", i == 0)]

    # menu and shell
    def _action(self, menu, text, slot, shortcut=None):
        action = QAction(text, self); action.triggered.connect(slot)
        if shortcut: action.setShortcut(shortcut)
        menu.addAction(action); return action

    def _build_menu(self):
        bar = self.menuBar()
        file_menu = bar.addMenu("文件")
        self._action(file_menu, "打开日志与Excel目录", self._open_storage, "Ctrl+O")
        self._action(file_menu, "打开 settings.json", lambda: self._open_external(CONFIG_FILE))
        self._action(file_menu, "导出当前Excel", self._export_excel, "Ctrl+E")
        file_menu.addSeparator(); self._action(file_menu, "退出", self.close, "Alt+F4")
        device = bar.addMenu("设备")
        self._action(device, "设备管理", self._device_dialog, "Ctrl+D")
        device.addSeparator()
        self._action(device, "连接全部已添加设备", self._connect_all)
        self._action(device, "断开全部设备", self._disconnect_all)
        test = bar.addMenu("测试")
        self._action(test, "FEC直方图（立即）", self._run_fec, "F5")
        self._action(test, "FEC直方图（定时）", self._schedule_dialog, "Shift+F5")
        port_test = test.addMenu("端口测试")
        for action in ("ber", "enter_test", "tuning", "exit_test", "status"):
            self._action(port_test, ACTION_LABELS[action], lambda _=False, a=action: self._run_current_action(a))
        system_test = test.addMenu("系统测试")
        for action in ("temperature", "connection_status"):
            self._action(system_test, ACTION_LABELS[action], lambda _=False, a=action: self._run_system_action(a))
        advanced = test.addMenu("高级操作")
        for action in ("aggregate", "split", "split_status"):
            self._action(advanced, ACTION_LABELS[action], lambda _=False, a=action: self._run_system_action(a, action in ("aggregate", "split")))
        self._action(test, "自定义测试", self._custom_dialog, "Ctrl+T")
        test.addSeparator(); self._action(test, "停止当前测试", self._cancel, "Esc")
        service = bar.addMenu("服务")
        self._action(service, "启动opensmd服务", lambda: self._run_service_action("start_opensmd", True))
        self._action(service, "启动MST服务", lambda: self._run_service_action("start_mst", True))
        service.addSeparator(); self._action(service, "检查服务状态", lambda: self._run_service_action("service_status"))
        settings = bar.addMenu("设置")
        self._action(settings, "命令配置", self._command_dialog)
        self._action(settings, "快捷命令配置", self._shortcut_dialog)
        self._action(settings, "判定设置", self._standard_dialog)
        self._action(settings, "路径配置", self._path_dialog)
        win = bar.addMenu("Windows工具")
        self._action(win, "在程序目录打开PowerShell", self._windows_powershell)
        self._action(win, "在程序目录打开CMD", self._windows_cmd)
        self._action(win, "SSH当前设备", self._windows_ssh)
        if not sys.platform.startswith("win"): win.setEnabled(False)

    def _open_external(self, path):
        try:
            if sys.platform.startswith("win"): os.startfile(path)
            else: subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])
        except Exception as exc: QMessageBox.critical(self, "无法打开", str(exc))

    def _open_storage(self):
        for path in (self._log_dir(), self._excel_dir()): os.makedirs(path, exist_ok=True); self._open_external(path)
    def _windows_powershell(self):
        if sys.platform.startswith("win"): subprocess.Popen(["powershell.exe", "-NoExit", "-Command", "Set-Location", "-LiteralPath", APP_DIR])
    def _windows_cmd(self):
        if sys.platform.startswith("win"): subprocess.Popen(["cmd.exe", "/K", "cd", "/d", APP_DIR])
    def _windows_ssh(self):
        if sys.platform.startswith("win"):
            x = self.settings["connections"][self._current_slot()]; subprocess.Popen(["cmd.exe", "/K", "ssh", f"{x['username']}@{x['host']}"])

    # main layout
    def _build_ui(self):
        root = QWidget(); self.setCentralWidget(root); outer = QVBoxLayout(root); outer.setContentsMargins(5, 3, 5, 4); outer.setSpacing(3)
        outer.addWidget(self._device_card())
        work = QSplitter(Qt.Orientation.Horizontal); work.setChildrenCollapsible(False)
        left = QSplitter(Qt.Orientation.Vertical); left.setChildrenCollapsible(False)
        left.addWidget(self._result_card()); left.addWidget(self._raw_card()); left.setStretchFactor(0, 2); left.setStretchFactor(1, 4); left.setSizes([220, 420])
        right = QSplitter(Qt.Orientation.Vertical); right.setChildrenCollapsible(False)
        right.addWidget(self._action_card()); right.addWidget(self._parse_card()); right.setStretchFactor(0, 1); right.setStretchFactor(1, 4); right.setSizes([155, 485])
        work.addWidget(left); work.addWidget(right); work.setStretchFactor(0, 7); work.setStretchFactor(1, 3); work.setSizes([1180, 480]); outer.addWidget(work, 1)
        outer.addWidget(self._port_card())

    def _device_card(self):
        box = QGroupBox("设备选择与连接（最少1台，最多3台）"); box.setSizePolicy(QSizePolicy.Policy.Preferred,QSizePolicy.Policy.Maximum);box.setMaximumHeight(175);main = QVBoxLayout(box);main.setContentsMargins(5,5,5,4);main.setSpacing(3);top = QHBoxLayout();top.setSpacing(5);rows = QVBoxLayout();rows.setSpacing(2)
        self.device_rows = []; self.profile_combos = []; self.device_summaries = []; self.device_statuses = []; self.add_buttons = []
        for i in range(SLOT_COUNT):
            holder = QWidget(); stack = QVBoxLayout(holder); stack.setContentsMargins(0,0,0,0);stack.setSpacing(1)
            row = QWidget(); layout = QHBoxLayout(row); layout.setContentsMargins(0,0,0,0);layout.setSpacing(4)
            layout.addWidget(QLabel(f"设备{i+1}")); combo = QComboBox();combo.setMinimumWidth(230)
            combo.activated.connect(lambda index,n=i:self._device_combo_selected(n,index));layout.addWidget(combo);self.profile_combos.append(combo)
            summary = QLabel(); summary.setObjectName("muted"); layout.addWidget(summary,1); self.device_summaries.append(summary)
            connect = QPushButton("连接"); connect.setFixedWidth(50);connect.setObjectName("primaryButton"); connect.clicked.connect(lambda _=False,n=i:self._connect_slots([n])); layout.addWidget(connect)
            disconnect = QPushButton("断开");disconnect.setFixedWidth(50); disconnect.clicked.connect(lambda _=False,n=i:self._disconnect(n)); layout.addWidget(disconnect)
            if i: remove = QPushButton("移除");remove.setFixedWidth(50); remove.setObjectName("dangerButton"); remove.clicked.connect(lambda _=False,n=i:self._remove_slot(n)); layout.addWidget(remove)
            status = QLabel("未连接"); status.setObjectName("statusBad"); status.setFixedWidth(62); layout.addWidget(status); self.device_statuses.append(status)
            add=QComboBox();add.setMinimumWidth(250);add.setMaximumWidth(360);add.activated.connect(lambda index,n=i:self._add_device_selected(n,index));stack.addWidget(row);stack.addWidget(add,0,Qt.AlignmentFlag.AlignLeft)
            self.device_rows.append(row); self.add_buttons.append(add); rows.addWidget(holder)
        top.addLayout(rows, 1)
        config = QGroupBox("配置中心");config.setSizePolicy(QSizePolicy.Policy.Maximum,QSizePolicy.Policy.Maximum);grid = QGridLayout(config);grid.setContentsMargins(4,4,4,3);grid.setSpacing(3)
        for n,(text,func) in enumerate((("设备管理",self._device_dialog),("命令配置",self._command_dialog),("路径配置",self._path_dialog),("打开文件存放地址",self._open_storage))):
            button=QPushButton(text);button.clicked.connect(func);grid.addWidget(button,n//2,n%2)
        top.addWidget(config); main.addLayout(top)
        bottom=QHBoxLayout();bottom.setSpacing(5);bottom.addWidget(QLabel("产品/SN"));self.product=QLineEdit("product");self.product.setMaximumWidth(220);bottom.addWidget(self.product)
        bottom.addSpacing(6);bottom.addWidget(QLabel("日志目录"));self.log_path=QLabel(self._log_dir());self.log_path.setObjectName("muted");bottom.addWidget(self.log_path,1);main.addLayout(bottom)
        return box

    def _result_card(self):
        box=QGroupBox("实时测试数据");layout=QVBoxLayout(box);bar=QHBoxLayout()
        for text,func in (("导出Excel",self._export_excel),("清空当前缓存",self._clear_results),("判定设置",self._standard_dialog)):
            b=QPushButton(text);b.clicked.connect(func);bar.addWidget(b)
        self.auto_excel=QCheckBox("实时数据自动保存");self.auto_excel.setChecked(bool(self.settings.get("autosave",{}).get("realtime_excel",False)));self.auto_excel.toggled.connect(self._toggle_excel_autosave);bar.addWidget(self.auto_excel)
        self.report_label=QLabel("尚未生成统一日志");self.report_label.setObjectName("muted");bar.addWidget(self.report_label,1);layout.addLayout(bar)
        heads=[label for _key,label,_width in RESULT_COLUMNS]
        self.table=ResultTable(0,len(heads));self.table.setHorizontalHeaderLabels(heads);self.table.setAlternatingRowColors(True);self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn);self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel);self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header=self.table.horizontalHeader();header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive);header.setStretchLastSection(False)
        for index,(_key,_label,width) in enumerate(RESULT_COLUMNS):self.table.setColumnWidth(index,width)
        self.table.verticalHeader().setDefaultSectionSize(22);self.table.verticalHeader().setVisible(False);self.table.setToolTip("拖动底部横向滚动条，或按住 Shift 使用鼠标滚轮左右浏览");layout.addWidget(self.table);return box

    def _raw_card(self):
        box=QGroupBox("操作日志 / PowerShell 原始信息");layout=QVBoxLayout(box);bar=QHBoxLayout();custom=QPushButton("自定义测试");custom.clicked.connect(self._custom_dialog);bar.addWidget(custom);self.auto_operation=QCheckBox("操作日志自动保存");self.auto_operation.setChecked(bool(self.settings.get("autosave",{}).get("operation_log",False)));self.auto_operation.toggled.connect(self._toggle_operation_autosave);bar.addWidget(self.auto_operation);hint=QLabel("开启后定时/循环每轮生成独立Log，任务结束再完成汇总Log");hint.setObjectName("muted");bar.addWidget(hint,1);layout.addLayout(bar)
        self.raw=QPlainTextEdit();self.raw.setReadOnly(True);self.raw.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap);self.raw.setFont(QFont("Consolas",10));layout.addWidget(self.raw)
        foot=QHBoxLayout();clear=QPushButton("清空日志");clear.clicked.connect(self.raw.clear);foot.addWidget(clear);save=QPushButton("保存到日志目录");save.clicked.connect(self._save_raw);foot.addWidget(save);stop=QPushButton("停止当前测试");stop.setObjectName("dangerButton");stop.clicked.connect(self._cancel);foot.addWidget(stop);foot.addStretch();self.operation=QLabel("就绪");self.operation.setObjectName("statusOk");foot.addWidget(self.operation);layout.addLayout(foot);return box

    def _action_card(self):
        box=QGroupBox("测试操作");layout=QVBoxLayout(box);title=QLabel("FEC 直方图");title.setFont(QFont("Segoe UI",11,QFont.Weight.DemiBold));layout.addWidget(title);row=QHBoxLayout();now=QPushButton("立即执行");now.setObjectName("primaryButton");now.clicked.connect(self._run_fec);timer=QPushButton("定时执行");timer.clicked.connect(self._schedule_dialog);row.addWidget(now);row.addWidget(timer);layout.addLayout(row)
        group=QGroupBox("快捷命令");self.shortcut_layout=QHBoxLayout(group);layout.addWidget(group);hint=QLabel("快捷命令可在“设置 → 快捷命令配置”中修改");hint.setObjectName("muted");layout.addWidget(hint);layout.addStretch();self._render_shortcuts();return box

    def _parse_card(self):
        box=QGroupBox("端口解析及报错 Log");layout=QVBoxLayout(box);self.parsed=QPlainTextEdit();self.parsed.setReadOnly(True);self.parsed.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap);self.parsed.setFont(QFont("Consolas",10));self.parsed.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn);layout.addWidget(self.parsed);clear=QPushButton("清空解析日志");clear.clicked.connect(self.parsed.clear);layout.addWidget(clear,0,Qt.AlignmentFlag.AlignRight);return box

    def _port_card(self):
        box=QGroupBox("交换机 / NIC 端口");layout=QVBoxLayout(box);bar=QHBoxLayout();self.port_toggle=QToolButton();self.port_toggle.setText("▲ 隐藏端口面板");self.port_toggle.clicked.connect(self._toggle_ports);bar.addWidget(self.port_toggle);bar.addWidget(QLabel("当前设备"));self.port_slot=QComboBox();self.port_slot.currentIndexChanged.connect(self._render_ports);bar.addWidget(self.port_slot)
        self.switch_radio=QRadioButton("交换机端口");self.nic_radio=QRadioButton("网卡端口");self.switch_radio.setChecked(True);self.switch_radio.toggled.connect(self._render_ports);bar.addWidget(self.switch_radio);bar.addWidget(self.nic_radio)
        all_button=QPushButton("全选");all_button.setToolTip("全选当前设备的当前端口组");all_button.clicked.connect(self._select_all);none=QPushButton("取消本组");none.clicked.connect(self._select_none);clear_selected=QPushButton("清除端口计数器");clear_selected.setToolTip("对当前设备已选端口逐个执行已配置的清除命令");clear_selected.clicked.connect(self._clear_selected_counters);clear_all=QPushButton("清空全部选择");clear_all.setObjectName("dangerButton");clear_all.setToolTip("清空所有已添加设备的交换机和网卡端口选择");clear_all.clicked.connect(self._clear_all_selections);bar.addWidget(all_button);bar.addWidget(none);bar.addWidget(clear_selected);bar.addWidget(clear_all);self.port_count=QLabel();self.port_count.setObjectName("muted");bar.addWidget(self.port_count);self.selection_summary=QLabel();self.selection_summary.setStyleSheet("color:#d000a8;font-weight:600");bar.addWidget(self.selection_summary,1);layout.addLayout(bar)
        group_bar=QHBoxLayout();group_bar.setSpacing(4);group_bar.addWidget(QLabel("拆分"));self.breakout_combo=QComboBox();self.breakout_combo.addItems([f"{count}×" for count in BREAKOUT_COUNTS]);self.breakout_combo.setFixedWidth(64);self.breakout_combo.setToolTip("首路使用裸端口号；例如8×端口1为1、1/2…1/8");self.breakout_combo.currentTextChanged.connect(self._breakout_changed);group_bar.addWidget(self.breakout_combo);group_bar.addSpacing(5);group_bar.addWidget(QLabel("物理口"));self.physical_port_combo=QComboBox();self.physical_port_combo.setFixedWidth(66);group_bar.addWidget(self.physical_port_combo);self.select_group_button=QPushButton("选择整组");self.select_group_button.clicked.connect(self._select_physical_group);group_bar.addWidget(self.select_group_button);self.clear_group_button=QPushButton("取消整组");self.clear_group_button.clicked.connect(self._clear_physical_group);group_bar.addWidget(self.clear_group_button);group_note=QLabel("首路为裸端口号");group_note.setObjectName("muted");group_bar.addWidget(group_note,1);layout.addLayout(group_bar)
        self.port_scroll=QScrollArea();self.port_scroll.setWidgetResizable(True);self.port_scroll.setMinimumHeight(108);self.port_scroll.setMaximumHeight(156);self.port_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded);self.port_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded);self.port_content=QWidget();self.port_grid=QGridLayout(self.port_content);self.port_grid.setContentsMargins(4,3,4,3);self.port_grid.setHorizontalSpacing(4);self.port_grid.setVerticalSpacing(3);self.port_grid.setAlignment(Qt.AlignmentFlag.AlignTop|Qt.AlignmentFlag.AlignLeft);self.port_scroll.setWidget(self.port_content);layout.addWidget(self.port_scroll);return box

    # devices and ports
    def _refresh_device_rows(self):
        for i in range(SLOT_COUNT):
            active=i==0 or self.settings["connections"][i].get("active",False);self.device_rows[i].setVisible(active);self.add_buttons[i].setVisible(not active);x=self.settings["connections"][i];self.device_summaries[i].setText(f"{x.get('host','')}  ·  {x.get('username','')}  ·  {self._device_type(i)}  ·  交换机 {self._switch_breakout(i)}×");self._fill_device_combo(self.profile_combos[i],i,False);self._fill_device_combo(self.add_buttons[i],i,True)
        current=self.port_slot.currentText();self.port_slot.blockSignals(True);self.port_slot.clear();self.port_slot.addItems([f"设备{i+1}" for i in self._active_slots()]);
        if current:self.port_slot.setCurrentText(current)
        self.port_slot.blockSignals(False)

    def _current_slot(self):
        match=re.search(r"(\d+)$",self.port_slot.currentText());return int(match.group(1))-1 if match else 0
    def _profile(self,slot):return self.settings["connections"][slot].get("profile",self.profile_names[0])
    def _device_type(self,slot):
        item=self.settings["connections"][slot];return item.get("device_type") or item.get("device_name") or self._profile(slot)
    def _commands(self,slot):
        item=self.settings["connections"][slot];commands=item.get("commands")
        if isinstance(commands,dict):return commands
        return self.profiles[self._profile(slot)]["commands"]
    def _fill_device_combo(self,combo,slot,adding):
        combo.blockSignals(True);combo.clear();combo.addItem(f"＋ 添加设备 {slot+1}（从设备库选择）" if adding else "— 选择已保存设备 —",None)
        current=self.settings["connections"][slot];selected_index=0
        for record in self.settings.get("device_history",[]):
            combo.addItem(self._history_text(record),copy.deepcopy(record));index=combo.count()-1
            if not adding and (record.get("library_id")==current.get("library_id") or (record.get("host"),record.get("username"))==(current.get("host"),current.get("username"))):selected_index=index
        combo.addItem("＋ 打开设备管理…","__manage__");combo.setCurrentIndex(selected_index if not adding else 0);combo.blockSignals(False)
    def _device_combo_selected(self,slot,index):
        data=self.profile_combos[slot].itemData(index)
        if data=="__manage__":self._device_dialog();self._refresh_device_rows();return
        if isinstance(data,dict):self._apply_history_to_slot(slot,data)
    def _add_device_selected(self,slot,index):
        data=self.add_buttons[slot].itemData(index)
        if data=="__manage__":self._device_dialog();self._refresh_device_rows();return
        if isinstance(data,dict):self._apply_history_to_slot(slot,data)
    def _switch_port_count(self,slot):
        item=self.settings["connections"][slot];profile=self._profile(slot);fallback=self.profiles.get(profile,{}).get("switch_port_count",32)
        return max(1,int(item.get("switch_port_count",fallback)))
    def _switch_breakout(self,slot):return normalize_breakout_count(self.settings["connections"][slot].get("switch_breakout",2))
    def _remove_slot(self,slot):self._disconnect(slot,True);self.settings["connections"][slot]["active"]=False;self.selections[slot]={"switch":set(),"nic":set()};self._save_settings();self._refresh_device_rows();self._render_ports()
    def _devices(self,slot,role):
        item=self.settings["connections"][slot];profile=self._profile(slot)
        if role=="nic":return [f"mlx5_{i}" for i in range(max(0,int(item.get("nic_count",self.profiles.get(profile,{}).get("nic_count",1)))))]
        return generate_switch_ports(self._switch_port_count(slot),self._switch_breakout(slot))
    def _clear_layout(self,layout):
        while layout.count():
            item=layout.takeAt(0);widget=item.widget()
            if widget:widget.deleteLater()
    def _render_ports(self,*_):
        if not hasattr(self,"port_grid") or not self.port_slot.count():return
        self._clear_layout(self.port_grid);self.port_buttons={};slot=self._current_slot();role="switch" if self.switch_radio.isChecked() else "nic";devices=self._devices(slot,role);selected=self.selections[slot][role];selected.intersection_update(devices)
        switch_mode=role=="switch";self.breakout_combo.setEnabled(switch_mode);self.physical_port_combo.setEnabled(switch_mode);self.select_group_button.setEnabled(switch_mode);self.clear_group_button.setEnabled(switch_mode)
        self.breakout_combo.blockSignals(True);self.breakout_combo.setCurrentText(f"{self._switch_breakout(slot)}×");self.breakout_combo.blockSignals(False)
        current_physical=self.physical_port_combo.currentText();self.physical_port_combo.clear()
        if switch_mode:self.physical_port_combo.addItems([str(n) for n in range(1,self._switch_port_count(slot)+1)]);self.physical_port_combo.setCurrentText(current_physical if current_physical else "1")
        suffix=f" · {self._switch_breakout(slot)}×拆分（首路为裸端口号）" if switch_mode else ""
        columns=24
        title=QLabel(f"设备{slot+1} · {self._device_type(slot)} · {'交换机端口' if switch_mode else '网卡端口'}{suffix}");title.setFont(QFont("Segoe UI",9,QFont.Weight.DemiBold));self.port_grid.addWidget(title,0,0,1,columns)
        for i,device in enumerate(devices):
            b=QToolButton();b.setObjectName("portButton");b.setText(device);b.setProperty("selected",device in selected);b.clicked.connect(lambda _=False,d=device:self._toggle_device(d));self.port_grid.addWidget(b,1+i//columns,i%columns);self.port_buttons[device]=b
        self.port_count.setText(f"当前组共 {len(devices)} 个，已选 {len(selected)} 个");self.selection_summary.setText("    ".join(f"设备{i+1}: 交换机 {len(self.selections[i]['switch'])} / 网卡 {len(self.selections[i]['nic'])}" for i in self._active_slots()))
    def _toggle_device(self,device):
        selected=self.selections[self._current_slot()]["switch" if self.switch_radio.isChecked() else "nic"]
        selected.remove(device) if device in selected else selected.add(device);self._render_ports()
    def _select_all(self):
        slot=self._current_slot();role="switch" if self.switch_radio.isChecked() else "nic";self.selections[slot][role]=set(self._devices(slot,role));self._render_ports()
    def _select_none(self):self.selections[self._current_slot()]["switch" if self.switch_radio.isChecked() else "nic"].clear();self._render_ports()
    def _clear_all_selections(self):
        if self.test_running:QMessageBox.warning(self,"测试中","请先停止当前测试，再清空端口选择");return
        total=sum(len(groups[role]) for groups in self.selections.values() for role in ("switch","nic"))
        for groups in self.selections.values():groups["switch"].clear();groups["nic"].clear()
        self._render_ports();self._emit_log("INFO",f"已清空全部设备的端口选择，共取消 {total} 个")
    def _clear_selected_counters(self):
        slot=self._current_slot();role="switch" if self.switch_radio.isChecked() else "nic";ports=sorted(self.selections[slot][role],key=self._device_key)
        if not ports:QMessageBox.warning(self,"未选择端口","请先选择需要清除计数器的端口");return
        label="交换机" if role=="switch" else "网卡"
        if QMessageBox.question(self,"清除端口计数器",f"确定对设备{slot+1}的{label}端口执行已配置的清除计数器命令？\n\n{', '.join(ports)}")!=QMessageBox.StandardButton.Yes:return
        self._run_current_action("clear_counters")
    def _breakout_changed(self,value):
        if not self.switch_radio.isChecked():return
        slot=self._current_slot();count=normalize_breakout_count(value);old=self._switch_breakout(slot)
        if count==old:return
        self.settings["connections"][slot]["switch_breakout"]=count;self.selections[slot]["switch"].intersection_update(self._devices(slot,"switch"));self._save_settings();self._render_ports();self._emit_log("INFO",f"设备{slot+1}交换机端口已切换为 {count}× 拆分")
    def _select_physical_group(self):
        if not self.switch_radio.isChecked() or not self.physical_port_combo.currentText():return
        slot=self._current_slot();physical=int(self.physical_port_combo.currentText());self.selections[slot]["switch"].update(switch_port_group(physical,self._switch_breakout(slot)));self._render_ports()
    def _clear_physical_group(self):
        if not self.switch_radio.isChecked() or not self.physical_port_combo.currentText():return
        slot=self._current_slot();physical=int(self.physical_port_combo.currentText());self.selections[slot]["switch"].difference_update(switch_port_group(physical,self._switch_breakout(slot)));self._render_ports()
    def _toggle_ports(self):self.port_scroll.setVisible(not self.port_scroll.isVisible());self.port_toggle.setText("▲ 隐藏端口面板" if self.port_scroll.isVisible() else "▼ 显示端口面板")

    # history and dialogs
    @staticmethod
    def _history_text(item):
        name=item.get("name") or f"{item.get('device_type','设备')}-{item.get('host','')}"
        return f"{name}  |  {item.get('device_type','')}  |  {item.get('username','')}@{item.get('host','')}"

    def _generic_commands(self):
        source=copy.deepcopy(self.profiles[self.profile_names[0]]["commands"])
        for group in source.values():
            for action,value in list(group.items()):group[action]=str(value).replace("lid-2","{device_id}")
        return source

    def _store_device_history(self, connection, password, sudo_password):
        host=connection.get("host","").strip();username=connection.get("username","").strip()
        if not host or not username:return
        keep=bool(connection.get("remember_password",False));profile=connection.get("profile",self.profile_names[0])
        record={"name":connection.get("device_name") or f"{profile}-{host}","profile":profile,"host":host,"username":username,"switch_breakout":normalize_breakout_count(connection.get("switch_breakout",2)),"remember_password":keep,"password":password if keep else "","sudo_password":sudo_password if keep else "","last_used":datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        history=self.settings.setdefault("device_history",[]);identity=(profile,host,username)
        history[:]=[item for item in history if (item.get("profile"),item.get("host"),item.get("username"))!=identity]
        history.insert(0,record);del history[50:]

    def _apply_history_to_slot(self,slot,record):
        keep=bool(record.get("remember_password",False));password=record.get("password","") if keep else "";sudo=record.get("sudo_password","") if keep else ""
        loaded=copy.deepcopy(record);loaded.update(name=f"设备{slot+1}",device_name=record.get("name",""),active=True,remember_password=keep,password=password,sudo_password=sudo);loaded["switch_breakout"]=normalize_breakout_count(loaded.get("switch_breakout",2));loaded.setdefault("commands",self._generic_commands())
        self._disconnect(slot,True);self.settings["connections"][slot].update(loaded);self.runtime_secrets[slot]={"password":password,"sudo_password":sudo}
        self.selections[slot]={"switch":set(),"nic":set()}
        self._save_settings();self._refresh_device_rows();self.port_slot.setCurrentText(f"设备{slot+1}");self._render_ports();self._emit_log("INFO",f"已将历史设备 {self._history_text(record)} 加载到设备{slot+1}")

    def _edit_device_record(self,parent,index=None):
        existing=copy.deepcopy(self.settings.get("device_history",[])[index]) if index is not None else {}
        d=QDialog(parent);d.setWindowTitle("编辑设备" if index is not None else "添加设备");d.resize(650,720);form=QFormLayout(d);name=QLineEdit(existing.get("name",""));host=QLineEdit(existing.get("host",""));user=QLineEdit(existing.get("username","root"));password=QLineEdit(existing.get("password","") if existing.get("remember_password") else "");password.setEchoMode(QLineEdit.EchoMode.Password);sudo=QLineEdit(existing.get("sudo_password","") if existing.get("remember_password") else "");sudo.setEchoMode(QLineEdit.EchoMode.Password);description=QLineEdit(existing.get("description",""));device_id=QLineEdit(existing.get("device_id","lid-2"));device_type=QLineEdit(existing.get("device_type",existing.get("profile","linux")));com_port=QLineEdit(existing.get("com_port",""));baud=QSpinBox();baud.setRange(1,10000000);baud.setValue(int(existing.get("baud_rate",115200)));serial_type=QLineEdit(existing.get("serial_device_type",""));switch_ports=QSpinBox();switch_ports.setRange(1,512);switch_ports.setValue(int(existing.get("switch_port_count",32)));nic_count=QSpinBox();nic_count.setRange(0,512);nic_count.setValue(int(existing.get("nic_count",21)));breakout=QComboBox();breakout.addItems([f"{count}×" for count in BREAKOUT_COUNTS]);breakout.setCurrentText(f"{normalize_breakout_count(existing.get('switch_breakout',2))}×");initialize_mst=QCheckBox("连接后初始化MST");initialize_mst.setChecked(bool(existing.get("initialize_mst",False)));remember=QCheckBox("保存密码");remember.setChecked(bool(existing.get("remember_password",True)))
        for label,widget in (("设备名称",name),("IP / Host",host),("SSH用户名",user),("SSH密码",password),("sudo / root密码",sudo),("描述",description),("设备ID",device_id),("设备类型",device_type),("COM口",com_port),("波特率",baud),("串口设备类型",serial_type),("交换机物理端口数",switch_ports),("NIC数量",nic_count),("交换机端口拆分",breakout)):form.addRow(label,widget)
        form.addRow(initialize_mst)
        form.addRow(remember);warning=QLabel("保存密码后将以明文写入 settings.json，请限制文件访问权限");warning.setStyleSheet("color:#b06000");form.addRow("",warning);buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);form.addRow(buttons);buttons.rejected.connect(d.reject)
        def save():
            if not name.text().strip() or not host.text().strip() or not user.text().strip():QMessageBox.warning(d,"信息不完整","设备名称、IP/Host和用户名不能为空");return
            for pos,item in enumerate(self.settings.get("device_history",[])):
                if pos!=index and item.get("name","").strip()==name.text().strip():QMessageBox.warning(d,"名称重复","设备名称不能重复");return
            keep=remember.isChecked();record={"library_id":existing.get("library_id",uuid.uuid4().hex),"name":name.text().strip(),"profile":existing.get("profile",self.profile_names[0]),"host":host.text().strip(),"username":user.text().strip(),"description":description.text().strip(),"device_id":device_id.text().strip(),"device_type":device_type.text().strip() or "linux","com_port":com_port.text().strip(),"baud_rate":baud.value(),"serial_device_type":serial_type.text().strip(),"switch_port_count":switch_ports.value(),"nic_count":nic_count.value(),"switch_breakout":normalize_breakout_count(breakout.currentText()),"initialize_mst":initialize_mst.isChecked(),"commands":copy.deepcopy(existing.get("commands") or self._generic_commands()),"remember_password":keep,"password":password.text() if keep else "","sudo_password":sudo.text() if keep else "","last_used":datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
            history=self.settings.setdefault("device_history",[])
            if index is None:history.append(record)
            else:history[index]=record
            self._save_settings();d.accept()
        buttons.accepted.connect(save);return d.exec()==QDialog.DialogCode.Accepted

    def _device_dialog(self):
        d=QDialog(self);d.setWindowTitle("设备管理");d.resize(1180,600);layout=QVBoxLayout(d);note=QLabel("设备库不再限制QM9790/NV5600型号；每台设备的端口数、设备ID和命令都可独立配置。");note.setObjectName("muted");layout.addWidget(note)
        table=QTableWidget(0,9);table.setHorizontalHeaderLabels(("设备名称","设备类型","IP / Host","用户名","设备ID","物理端口","NIC数量","拆分","已保存密码"));table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows);table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection);table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers);table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch);layout.addWidget(table)
        def refresh():
            table.setRowCount(0)
            for row,item in enumerate(self.settings.get("device_history",[])):
                table.insertRow(row);values=(item.get("name",""),item.get("device_type",""),item.get("host",""),item.get("username",""),item.get("device_id",""),item.get("switch_port_count",32),item.get("nic_count",0),f"{normalize_breakout_count(item.get('switch_breakout',2))}×","是" if item.get("remember_password") and item.get("password") else "否")
                for column,value in enumerate(values):table.setItem(row,column,QTableWidgetItem(str(value)))
            if table.rowCount():table.selectRow(0)
        refresh();buttons=QHBoxLayout();add=QPushButton("添加设备");add.setObjectName("primaryButton");edit=QPushButton("编辑设备");delete=QPushButton("删除设备");delete.setObjectName("dangerButton");buttons.addWidget(add);buttons.addWidget(edit);buttons.addWidget(delete);buttons.addSpacing(20);slot=QComboBox();slot.addItems([f"设备{i+1}" for i in range(SLOT_COUNT)]);slot.setCurrentText(self.port_slot.currentText());buttons.addWidget(QLabel("加载到"));buttons.addWidget(slot);load=QPushButton("加载选中设备");buttons.addWidget(load);buttons.addStretch();close=QPushButton("关闭");buttons.addWidget(close);layout.addLayout(buttons)
        def selected_index():
            rows=table.selectionModel().selectedRows();return rows[0].row() if rows else -1
        def apply_selected():
            row=selected_index()
            if row<0:QMessageBox.warning(d,"未选择","请先选择一条历史设备");return
            try:self._apply_history_to_slot(int(slot.currentText()[-1])-1,self.settings["device_history"][row]);refresh()
            except Exception as exc:QMessageBox.warning(d,"加载失败",str(exc))
        def add_record():
            if self._edit_device_record(d):refresh();self._refresh_device_rows()
        def edit_record(*_):
            row=selected_index()
            if row<0:QMessageBox.warning(d,"未选择","请先选择一个设备");return
            if self._edit_device_record(d,row):refresh();self._refresh_device_rows()
        def delete_selected():
            row=selected_index()
            if row<0:return
            if QMessageBox.question(d,"删除设备",f"确定从设备库删除 {self._history_text(self.settings['device_history'][row])} ？")!=QMessageBox.StandardButton.Yes:return
            del self.settings["device_history"][row];self._save_settings();refresh();self._refresh_device_rows()
        add.clicked.connect(add_record);edit.clicked.connect(edit_record);table.doubleClicked.connect(edit_record);load.clicked.connect(apply_selected);delete.clicked.connect(delete_selected);close.clicked.connect(d.accept);d.exec();self._refresh_device_rows()

    def _history_dialog(self):self._device_dialog()

    # dialogs

    def _command_dialog(self):
        history=self.settings.get("device_history",[])
        if not history:QMessageBox.warning(self,"暂无设备","请先在设备管理中添加设备");return
        d=QDialog(self);d.setWindowTitle("按设备配置命令");d.resize(860,560);layout=QVBoxLayout(d);bar=QHBoxLayout();device=QComboBox()
        for index,item in enumerate(history):device.addItem(self._history_text(item),index)
        role=QComboBox();role.addItems(("switch","nic","system","service"));action=QComboBox();bar.addWidget(QLabel("设备"));bar.addWidget(device,1);bar.addWidget(QLabel("命令组"));bar.addWidget(role);bar.addWidget(QLabel("操作"));bar.addWidget(action);layout.addLayout(bar);hint=QLabel("端口命令使用 {device} 代入端口，可使用 {device_id} 代入设备ID。“清除指定端口计数器”在 switch/nic 命令组中可分别修改。");hint.setObjectName("muted");layout.addWidget(hint);text=QPlainTextEdit();layout.addWidget(text)
        def record():return history[int(device.currentData())]
        def commands():return record().setdefault("commands",self._generic_commands())
        def refresh():
            group=commands().setdefault(role.currentText(),{});action.blockSignals(True);action.clear()
            for key in group:action.addItem(COMMAND_ACTION_LABELS.get(key,key),key)
            action.blockSignals(False);load()
        def load():text.setPlainText(commands().get(role.currentText(),{}).get(action.currentData(),""))
        device.currentIndexChanged.connect(refresh);role.currentTextChanged.connect(refresh);action.currentIndexChanged.connect(load);refresh();buttons=QHBoxLayout();save=QPushButton("保存当前设备命令");save.setObjectName("primaryButton");short=QPushButton("配置三个快捷命令");close=QPushButton("关闭");buttons.addStretch();buttons.addWidget(save);buttons.addWidget(short);buttons.addWidget(close);layout.addLayout(buttons)
        def save_command():
            command=text.toPlainText().strip()
            if not command or (role.currentText() in ("switch","nic") and "{device}" not in command):QMessageBox.warning(d,"配置错误","命令不能为空；端口/网卡命令必须包含 {device}");return
            key=action.currentData();commands()[role.currentText()][key]=command;library_id=record().get("library_id")
            for connection in self.settings["connections"]:
                if connection.get("library_id")==library_id:connection["commands"]=copy.deepcopy(record()["commands"])
            self._save_settings();self._emit_log("INFO",f"{record().get('name','设备')} 的{COMMAND_ACTION_LABELS.get(key,key)}命令已保存")
        save.clicked.connect(save_command);short.clicked.connect(lambda:(d.accept(),self._shortcut_dialog()));close.clicked.connect(d.reject);d.exec()

    def _path_dialog(self):
        d=QDialog(self);d.setWindowTitle("路径配置");layout=QFormLayout(d);logs=QLineEdit(self._log_dir());excel=QLineEdit(self._excel_dir())
        def row(edit):box=QWidget();line=QHBoxLayout(box);line.setContentsMargins(0,0,0,0);line.addWidget(edit);b=QPushButton("选择");b.clicked.connect(lambda: edit.setText(QFileDialog.getExistingDirectory(d,"选择目录",edit.text()) or edit.text()));line.addWidget(b);return box
        layout.addRow("统一日志目录",row(logs));layout.addRow("Excel目录",row(excel));buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);layout.addRow(buttons);buttons.rejected.connect(d.reject)
        def save():self.settings["paths"]={"logs":logs.text().strip(),"excel":excel.text().strip()};self._save_settings();self.log_path.setText(self._log_dir());d.accept()
        buttons.accepted.connect(save);d.exec()

    def _standard_dialog(self):
        d=QDialog(self);d.setWindowTitle("QM9790标准判定设置");d.resize(700,500);layout=QVBoxLayout(d);tabs=QTabWidget();layout.addWidget(tabs);controls={}
        for title,key,fields in (("温度","temperature",(("最小值(℃)","min"),("最大值(℃)","max"))),("电压","voltage",(("最小值(mV)","min"),("最大值(mV)","max"))),("Raw BER","raw_ber",(("最大值","max"),)),("BER Per Lane","ber_per_lane",(("最大值","max"),)),("FEC Margin","fec_margin",(("7-bin最小值","bin7_min"),("15-bin最小值","bin15_min")))):
            page=QWidget();form=QFormLayout(page);enabled=QCheckBox("启用此项判定");enabled.setChecked(self.settings["standards"][key]["enabled"]);form.addRow(enabled);values={}
            for label,field in fields:edit=QLineEdit(str(self.settings["standards"][key][field]));form.addRow(label,edit);values[field]=edit
            controls[key]=(enabled,values);tabs.addTab(page,title)
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);layout.addWidget(buttons);buttons.rejected.connect(d.reject)
        def save():
            try:
                for key,(enabled,values) in controls.items():
                    data={"enabled":enabled.isChecked()}
                    for field,edit in values.items():data[field]=int(edit.text()) if key=="fec_margin" else (float(edit.text()) if key in ("temperature","voltage") else edit.text().strip())
                    self.settings["standards"][key]=data
                self._save_settings();d.accept()
            except ValueError:QMessageBox.warning(d,"输入错误","请输入有效数字")
        buttons.accepted.connect(save);d.exec()

    def _shortcut_dialog(self):
        d=QDialog(self);d.setWindowTitle("快捷命令配置");d.resize(760,500);layout=QVBoxLayout(d);tabs=QTabWidget();layout.addWidget(tabs);items=self.settings["shortcuts"]
        while len(items)<3:items.append({"name":f"快捷功能{len(items)+1}","role":"system","command":""})
        records=[]
        for i,item in enumerate(items[:3]):page=QWidget();form=QFormLayout(page);name=QLineEdit(item["name"]);role=QComboBox();role.addItems(("switch","nic","system"));role.setCurrentText(item["role"]);command=QPlainTextEdit(item["command"]);form.addRow("按钮名称",name);form.addRow("作用对象",role);form.addRow("命令",command);tabs.addTab(page,f"快捷功能{i+1}");records.append((name,role,command))
        buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Save|QDialogButtonBox.StandardButton.Cancel);layout.addWidget(buttons);buttons.rejected.connect(d.reject)
        def save():
            values=[]
            for name,role,command in records:
                text=command.toPlainText().strip()
                if not name.text().strip() or not text or (role.currentText() in ("switch","nic") and "{device}" not in text):QMessageBox.warning(d,"配置错误","名称和命令不能为空；端口/网卡命令必须包含 {device}");return
                values.append({"name":name.text().strip(),"role":role.currentText(),"command":text})
            self.settings["shortcuts"]=values;self._save_settings();self._render_shortcuts();d.accept()
        buttons.accepted.connect(save);d.exec()

    def _custom_dialog(self):
        d=QDialog(self);d.setWindowTitle("自定义测试");d.resize(700,450);layout=QFormLayout(d);slot=QComboBox();slot.addItems([f"设备{i+1}" for i in self._active_slots()]);slot.setCurrentText(self.port_slot.currentText());role=QComboBox();role.addItems(("switch","nic","system"));role.setCurrentText("switch" if self.switch_radio.isChecked() else "nic");name=QLineEdit("自定义测试");command=QPlainTextEdit();layout.addRow("设备",slot);layout.addRow("对象",role);layout.addRow("测试名称",name);layout.addRow("命令（端口命令使用 {device}）",command);buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);layout.addRow(buttons);buttons.rejected.connect(d.reject)
        def run():
            text=command.toPlainText().strip()
            if not text or (role.currentText() in ("switch","nic") and "{device}" not in text):QMessageBox.warning(d,"输入错误","命令不能为空；端口命令必须包含 {device}");return
            try:task=self._make_task(int(slot.currentText()[-1])-1,role.currentText(),"custom",text,name.text().strip() or "自定义测试")
            except Exception as exc:QMessageBox.warning(d,"无法开始",str(exc));return
            d.accept();self._run_tasks([task],"custom")
        buttons.accepted.connect(run);d.exec()

    def _schedule_dialog(self):
        try:tasks=self._fec_tasks()
        except Exception as exc:QMessageBox.warning(self,"无法开始",str(exc));return
        d=QDialog(self);d.setWindowTitle("定时FEC");form=QFormLayout(d);interval=QDoubleSpinBox();interval.setRange(0,100000);interval.setValue(1);interval_unit=QComboBox();interval_unit.addItems(("分钟","秒"));interval_box=QWidget();interval_row=QHBoxLayout(interval_box);interval_row.setContentsMargins(0,0,0,0);interval_row.addWidget(interval);interval_row.addWidget(interval_unit);cycles_on=QCheckBox("按循环次数停止");cycles_on.setChecked(True);cycles=QSpinBox();cycles.setRange(1,100000);cycles.setValue(10);duration_on=QCheckBox("按持续时间停止");duration=QDoubleSpinBox();duration.setRange(.01,100000);duration.setValue(60);duration_unit=QComboBox();duration_unit.addItems(("分钟","秒"));duration_box=QWidget();duration_row=QHBoxLayout(duration_box);duration_row.setContentsMargins(0,0,0,0);duration_row.addWidget(duration);duration_row.addWidget(duration_unit);form.addRow("循环间隔",interval_box);form.addRow(cycles_on,cycles);form.addRow(duration_on,duration_box);note=QLabel("循环间隔与持续时间可分别选择分钟或秒，默认单位为分钟。");note.setObjectName("muted");form.addRow(note);buttons=QDialogButtonBox(QDialogButtonBox.StandardButton.Ok|QDialogButtonBox.StandardButton.Cancel);form.addRow(buttons);buttons.rejected.connect(d.reject)
        def start():
            if not cycles_on.isChecked() and not duration_on.isChecked():QMessageBox.warning(d,"输入错误","至少启用一种停止条件");return
            interval_seconds=interval.value()*(60 if interval_unit.currentText()=="分钟" else 1);duration_minutes=duration.value() if duration_unit.currentText()=="分钟" else duration.value()/60
            repeat={"interval_seconds":interval_seconds,"max_cycles":cycles.value() if cycles_on.isChecked() else None,"duration_minutes":duration_minutes if duration_on.isChecked() else None};d.accept();self._run_tasks(tasks,"scheduled_fec",repeat)
        buttons.accepted.connect(start);d.exec()

    # connection and tasks
    def _endpoint(self,slot):
        x=self.settings["connections"][slot];secret=self.runtime_secrets[slot];template=self._commands(slot)["switch"]["fec"].replace("{device_id}",x.get("device_id","") or "lid-2")
        return EndpointConfig(f"设备{slot+1}-{self._device_type(slot)}",x.get("host","").strip(),x.get("username","").strip(),secret["password"],secret["sudo_password"],template)
    def _connect_slots(self,slots):
        if self.test_running:QMessageBox.warning(self,"测试中","当前测试结束后再连接设备");return
        try:pairs=[(i,self._endpoint(i)) for i in slots];[config.validate() for _,config in pairs]
        except Exception as exc:QMessageBox.warning(self,"配置错误",str(exc));return
        self.operation.setText("连接中…")
        def worker():
            results=[]
            for i,config in pairs:
                old=self.clients.pop(i,None)
                if old:old.close()
                client=SSHCommandClient(config)
                try:
                    client.connect();detail=""
                    if self.settings["connections"][i].get("initialize_mst",False):
                        if config.username.strip().lower()!="root":
                            sudo_ok,sudo_output=client.execute("sudo -S -p '' true")
                            if not sudo_ok:raise RuntimeError("已连接SSH，但sudo权限验证失败："+(sudo_output or "请检查sudo/root密码"))
                        mst_ok,mst_output=client.execute("mst start");detail="MST初始化成功" if mst_ok else "MST初始化警告："+(mst_output or "未返回详细信息")
                    self.clients[i]=client;results.append((i,True,detail))
                except Exception as exc:client.close();results.append((i,False,f"{type(exc).__name__}: {exc}"))
            self.bridge.connected.emit(results)
        threading.Thread(target=worker,daemon=True).start()
    def _connect_all(self):self._connect_slots(self._active_slots())
    def _after_connect(self,results):
        for i,ok,error in results:self.device_statuses[i].setText("已连接" if ok else "连接失败");self.device_statuses[i].setObjectName("statusOk" if ok else "statusBad");self.device_statuses[i].style().unpolish(self.device_statuses[i]);self.device_statuses[i].style().polish(self.device_statuses[i]);self._emit_log("INFO" if ok else "ERROR",f"设备{i+1} {'连接成功'+('；'+error if error else '') if ok else '连接失败: '+error}")
        self.operation.setText("就绪")
    def _disconnect(self,slot,quiet=False):
        client=self.clients.pop(slot,None)
        if client:client.close()
        if hasattr(self,"device_statuses"):
            label=self.device_statuses[slot];label.setText("未连接");label.setObjectName("statusBad");label.style().unpolish(label);label.style().polish(label)
        if not quiet:self._emit_log("INFO",f"设备{slot+1}已断开")
    def _disconnect_all(self):
        for slot in self._active_slots():self._disconnect(slot,True)
        self._emit_log("INFO","全部设备已断开")
    @staticmethod
    def _device_key(value):
        match=re.match(r"(?:mlx5_)?(\d+)(?:/(\d+))?$",value);return (int(match.group(1)),int(match.group(2) or 0)) if match else (9999,value)
    def _make_task(self,slot,role,action,command=None,name=None):
        client=self.clients.get(slot)
        if not client or not client.connected:raise RuntimeError(f"设备{slot+1}未连接")
        device_type=self._device_type(slot);command=command or self._commands(slot)[role][action];command=command.replace("{device_id}",self.settings["connections"][slot].get("device_id","") or "lid-2")
        if role in ("system","service") and "{device}" not in command:devices=("system",)
        else:
            group="nic" if role=="nic" else "switch";devices=tuple(sorted(self.selections[slot][group],key=self._device_key))
            if not devices:raise ValueError(f"请先选择设备{slot+1}的{'网卡' if group=='nic' else '交换机'}端口")
        role_label={"system":"系统","service":"服务","nic":"网卡端","switch":"交换机端"}.get(role,role)
        return TestTask(f"设备{slot+1}|{device_type}|{role_label}",client,devices,name or action,command)

    def _selected_action_tasks(self,action):
        tasks=[]
        for slot in self._active_slots():
            for role in ("switch","nic"):
                if self.selections[slot][role]:tasks.append(self._make_task(slot,role,action,name=ACTION_LABELS.get(action,action)))
        if not tasks:raise ValueError("请先选择至少一个交换机或NIC端口")
        return tasks

    def _run_current_action(self,action):
        role="switch" if self.switch_radio.isChecked() else "nic"
        if action in ("enter_test","tuning","exit_test"):
            answer=QMessageBox.question(self,ACTION_LABELS[action],f"确定对当前设备已选{'交换机' if role=='switch' else '网卡'}端口执行“{ACTION_LABELS[action]}”？")
            if answer!=QMessageBox.StandardButton.Yes:return
        try:task=self._make_task(self._current_slot(),role,action,name=ACTION_LABELS[action])
        except Exception as exc:QMessageBox.warning(self,"无法开始",str(exc));return
        self._run_tasks([task],action)

    def _run_system_action(self,action,confirm=False):
        if confirm and QMessageBox.question(self,"高级操作",f"“{ACTION_LABELS[action]}”会修改设备端口配置，确定继续？")!=QMessageBox.StandardButton.Yes:return
        try:task=self._make_task(self._current_slot(),"system",action,name=ACTION_LABELS[action])
        except Exception as exc:QMessageBox.warning(self,"无法开始",str(exc));return
        self._run_tasks([task],action)

    def _run_service_action(self,action,confirm=False):
        if confirm and QMessageBox.question(self,"服务操作",f"确定在当前设备执行“{ACTION_LABELS[action]}”？")!=QMessageBox.StandardButton.Yes:return
        try:task=self._make_task(self._current_slot(),"service",action,name=ACTION_LABELS[action])
        except Exception as exc:QMessageBox.warning(self,"无法开始",str(exc));return
        self._run_tasks([task],action)
    def _fec_tasks(self):
        tasks=[]
        for slot in self._active_slots():
            for role in ("switch","nic"):
                if self.selections[slot][role]:tasks.append(self._make_task(slot,role,"fec"))
        if not tasks:raise ValueError("请先选择至少一个交换机或NIC端口")
        return tasks
    def _run_fec(self):
        try:tasks=self._fec_tasks()
        except Exception as exc:QMessageBox.warning(self,"无法开始",str(exc));return
        self._run_tasks(tasks,"joint_fec")
    def _render_shortcuts(self):
        if not hasattr(self,"shortcut_layout"):return
        self._clear_layout(self.shortcut_layout)
        for i,item in enumerate(self.settings["shortcuts"][:3]):button=QPushButton(item.get("name",f"快捷功能{i+1}"));button.clicked.connect(lambda _=False,n=i:self._run_shortcut(n));self.shortcut_layout.addWidget(button)
    def _run_shortcut(self,index):
        item=self.settings["shortcuts"][index]
        try:task=self._make_task(self._current_slot(),item["role"],"custom",item["command"],item["name"])
        except Exception as exc:QMessageBox.warning(self,"无法开始",str(exc));return
        self._run_tasks([task],f"shortcut_{index+1}")
    def _run_tasks(self,tasks,name,repeat=None):
        if self.test_running:QMessageBox.warning(self,"测试中","当前已有测试在运行");return
        product=self.product.text().strip() or name;first=tasks[0].client;second=tasks[1].client if len(tasks)>1 else first
        def notify(text):
            self.bridge.log.emit("INFO",text)
            if repeat:self.bridge.progress.emit(text)
        self.runner=JointTestRunner(first,second,notify);self.test_running=True
        self.current_run_verdicts=[];self.current_run_result_count=0;self.current_target_cycles=repeat.get("max_cycles") if repeat else None
        self.current_file_tag="scheduled" if repeat else "realtime";self.current_run_rows_start=len(self.result_rows);self.auto_excel_path=None
        self.operation.setText("定时测试准备中…" if repeat else "测试中…");self._emit_log("INFO",f"开始测试：{name}")
        def worker():
            try:
                if repeat:
                    path,results,rounds=self.runner.run_repeated_tasks(
                        tasks,self._log_dir(),product,
                        round_callback=lambda log_path,items,round_number:self.bridge.partial.emit(log_path,items,round_number),
                        file_tag=self.current_file_tag,
                        autosave_round_logs=bool(self.settings.get("autosave",{}).get("operation_log",False)),
                        **repeat,
                    )
                    # 每轮结果已实时送入界面，结束信号只负责汇总，避免重复插入。
                    results=[]
                else:path,results=self.runner.run_tasks(tasks,self._log_dir(),product,file_tag=self.current_file_tag);rounds=1
                self.bridge.finished.emit(path,results,rounds)
            except Exception as exc:self.bridge.failed.emit(f"{type(exc).__name__}: {exc}")
        threading.Thread(target=worker,daemon=True).start()
    def _cancel(self):
        if self.runner and self.test_running:self.runner.cancel_event.set();self._emit_log("WARNING","已请求停止")

    # output
    def _emit_log(self,level,message):self.bridge.log.emit(level,message)
    def _safe_product(self):return re.sub(r'[<>:"/\\|?*\x00-\x1f]+',"_",self.product.text().strip() or "product")
    def _ensure_auto_excel_path(self):
        if not self.auto_excel_path:
            os.makedirs(self._excel_dir(),exist_ok=True);self.auto_excel_path=os.path.join(self._excel_dir(),f"{self._safe_product()}_{self.current_file_tag}_results_auto_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
        return self.auto_excel_path
    def _toggle_excel_autosave(self,checked):
        self.settings.setdefault("autosave",{})["realtime_excel"]=bool(checked);self._save_settings()
        if checked:
            self.auto_excel_path=None
            if self.result_rows:self._auto_save_excel()
            self._emit_log("INFO",f"实时数据自动保存已开启：{self._excel_dir()}")
        else:self._emit_log("INFO","实时数据自动保存已关闭")
    def _toggle_operation_autosave(self,checked):
        self.settings.setdefault("autosave",{})["operation_log"]=bool(checked);self._save_settings()
        state="开启" if checked else "关闭";self._emit_log("INFO",f"操作日志自动保存已{state}")
    def _append_log(self,level,message):self.raw.appendPlainText(f"[{datetime.now():%Y-%m-%d %H:%M:%S.%f}] [{level}] {message}")
    def _update_test_progress(self,message):
        match=re.search(r"循环测试第\s*(\d+)\s*轮开始",message)
        if not match:return
        round_number=int(match.group(1));target=f"/{self.current_target_cycles}" if self.current_target_cycles else ""
        self.operation.setText(f"定时测试中 · 第 {round_number}{target} 轮执行中 · 累计 {self.current_run_result_count} 条")
    def _process_results(self,path,results,cycle="N/A"):
        verdicts=[]
        for item in results:
            parsed=parse_mlxlink_output(item.output);parts=(item.side.split("|",2)+["",""])[:3]
            if item.test_name=="clear_counters":verdict="PASS" if item.success else "FAIL";reasons=[] if item.success else [item.output or "命令执行失败"]
            else:verdict,reasons=evaluate_result(item.success,item.test_name,parsed,self.settings["standards"]);row=build_detailed_result_row(timestamp=item.finished_at.strftime("%Y-%m-%d %H:%M:%S"),log_name=os.path.basename(path),slot=parts[0],model=parts[1],role=parts[2],port=item.device,test_name=ACTION_LABELS.get(item.test_name,item.test_name),verdict=verdict,parsed=parsed,cycle=cycle);self.result_rows.append(row);self._insert_row(row)
            verdicts.append(verdict);detail="；".join(reasons) if reasons else ("计数器已清除" if item.test_name=="clear_counters" else "符合已启用标准");line=f"{' '.join(parts)} {item.device} {item.test_name}: {verdict}；{detail}；解析={parsed}";self.parsed.appendPlainText(line);self._emit_log("INFO",f"[{item.side}/{item.device}] 命令: {item.command}\n{item.output}")
        if self.settings.get("autosave",{}).get("realtime_excel",False) and self.result_rows:self._auto_save_excel()
        self.report_label.setText(f"统一日志：{os.path.basename(path)}")
        return verdicts
    def _after_partial_test(self,path,results,round_number):
        cycle=f"[{round_number}/{self.current_target_cycles}]" if self.current_target_cycles else f"[{round_number}/-]"
        verdicts=self._process_results(path,results,cycle);self.current_run_verdicts.extend(verdicts);self.current_run_result_count+=len(verdicts)
        passed=self.current_run_verdicts.count("PASS");failed=self.current_run_verdicts.count("FAIL");target=f"/{self.current_target_cycles}" if self.current_target_cycles else ""
        self.operation.setText(f"定时测试 · 第 {round_number}{target} 轮已解析 · 本轮 {len(verdicts)} 条 · 累计 {self.current_run_result_count} 条（PASS {passed} / FAIL {failed}）")
        if results:self.table.scrollToBottom()
        self._emit_log("INFO",f"第 {round_number} 轮实时数据已解析：本轮 {len(verdicts)} 条，累计 {self.current_run_result_count} 条，判定通过 {passed} 条，未通过 {failed} 条")
    def _after_test(self,path,results,rounds):
        if results:
            verdicts=self._process_results(path,results);self.current_run_verdicts.extend(verdicts);self.current_run_result_count+=len(verdicts)
        verdicts=list(self.current_run_verdicts);self.test_running=False
        passed=verdicts.count("PASS");failed=verdicts.count("FAIL");self.operation.setText(f"就绪 · {rounds} 轮 / {len(verdicts)} 条 · PASS {passed} / FAIL {failed}")
        self._emit_log("INFO",f"完成：判定通过 {passed} 条，未通过 {failed} 条，共 {rounds} 轮");QMessageBox.information(self,"测试完成",f"判定通过 {passed}/{len(verdicts)}\n完成 {rounds} 轮\n\n{path}")
    def _insert_row(self,row):
        index=self.table.rowCount();self.table.insertRow(index)
        for column,value in enumerate(row):item=QTableWidgetItem(str(value));item.setTextAlignment(Qt.AlignmentFlag.AlignCenter);self.table.setItem(index,column,item)
        color=QColor("#dcfce7" if row[RESULT_VERDICT_INDEX]=="PASS" else "#fee2e2")
        for column in range(self.table.columnCount()):self.table.item(index,column).setBackground(color)
    def _test_error(self,message):self.test_running=False;self.operation.setText("失败");self.current_target_cycles=None;self._emit_log("ERROR",message);self.parsed.appendPlainText(f"[ERROR] {message}");QMessageBox.critical(self,"测试失败",message)
    def _clear_results(self):
        self.table.setRowCount(0);self.result_rows.clear();self.current_run_rows_start=0
        if self.settings.get("autosave",{}).get("realtime_excel",False) and self.auto_excel_path:self._auto_save_excel()
    def _write_excel(self,path,rows=None):
        try:from openpyxl import Workbook;from openpyxl.utils import get_column_letter
        except ImportError:raise RuntimeError("缺少 openpyxl，请重新安装 requirements.txt")
        rows=self.result_rows if rows is None else rows
        os.makedirs(os.path.dirname(path),exist_ok=True);book=Workbook();sheet=book.active;sheet.title="联合测试结果";sheet.append([self.table.horizontalHeaderItem(i).text() for i in range(self.table.columnCount())]);[sheet.append(row) for row in rows];sheet.freeze_panes="A2";sheet.auto_filter.ref=sheet.dimensions
        for index,(_key,_label,width) in enumerate(RESULT_COLUMNS,1):sheet.column_dimensions[get_column_letter(index)].width=min(32,max(10,width/7))
        book.save(path)
    def _auto_save_excel(self):
        try:path=self._ensure_auto_excel_path();self._write_excel(path,self.result_rows[self.current_run_rows_start:]);self._emit_log("INFO",f"实时数据已自动保存：{path}")
        except Exception as exc:self._emit_log("ERROR",f"实时数据自动保存失败：{exc}")
    def _export_excel(self):
        if not self.result_rows:QMessageBox.warning(self,"无数据","当前没有可导出的测试数据");return
        os.makedirs(self._excel_dir(),exist_ok=True);default=os.path.join(self._excel_dir(),f"{self._safe_product()}_{self.current_file_tag}_results_{datetime.now():%Y%m%d_%H%M%S}.xlsx");path,_=QFileDialog.getSaveFileName(self,"导出实时测试数据",default,"Excel 工作簿 (*.xlsx)")
        if not path:return
        if not path.lower().endswith(".xlsx"):path+=".xlsx"
        try:self._write_excel(path)
        except Exception as exc:QMessageBox.critical(self,"导出失败",str(exc));return
        self._emit_log("INFO",f"Excel已导出：{path}");QMessageBox.information(self,"导出完成",path)
    def _save_raw(self):
        os.makedirs(self._log_dir(),exist_ok=True);default=os.path.join(self._log_dir(),f"operation_{datetime.now():%Y%m%d_%H%M%S}.txt");path,_=QFileDialog.getSaveFileName(self,"导出操作日志",default,"文本文件 (*.txt)")
        if not path:return
        if not path.lower().endswith(".txt"):path+=".txt"
        with open(path,"w",encoding="utf-8") as file:file.write(self.raw.toPlainText())
        self._emit_log("INFO",f"操作日志已保存：{path}")
    def closeEvent(self,event):
        if self.runner:self.runner.cancel_event.set()
        for client in self.clients.values():client.close()
        event.accept()
