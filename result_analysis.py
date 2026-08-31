# -*- coding: utf-8 -*-
"""mlxlink 输出解析与 QM9790 风格判定标准。"""

from __future__ import annotations

import re
from typing import Any


DEFAULT_STANDARDS = {
    "temperature": {"enabled": True, "min": 10.0, "max": 85.0},
    "voltage": {"enabled": True, "min": 3100.0, "max": 3500.0},
    "raw_ber": {"enabled": True, "max": "1E-8"},
    "ber_per_lane": {"enabled": True, "max": "1E-8"},
    "fec_margin": {"enabled": True, "bin7_min": 4, "bin15_min": 8},
}

RESULT_COLUMNS = [
    ("time", "时间", 150), ("log_name", "Log Name", 190),
    ("cycle", "循环次数", 90),
    ("slot", "连接", 70), ("model", "设备", 85), ("role", "端", 80),
    ("test", "测试项", 120), ("verdict", "判定", 70),
    ("serial", "SN", 115), ("port", "Port", 85),
    ("vendor", "Vendor Name", 130), ("vendor_pn", "Vendor Part Number", 160),
    ("temperature", "Temperature", 110), ("voltage", "Voltage(mV)", 105),
    ("clear_time", "Time Since Last Clear [Min]", 185),
    ("state", "Link State", 95), ("speed", "Speed", 90), ("fec", "FEC", 180),
    ("raw_ber", "Raw Physical BER", 125),
    ("ber_per_lane", "BER Per Lane (Raw Physical)", 205),
    ("symbol_ber", "Symbol BER", 110),
    ("effective_ber", "Effective Physical BER", 155), ("fec_margin", "FEC Margin", 95),
    ("link_down", "Link Down Counter", 135),
    ("link_recovery", "Link Error Recovery Counter", 185),
]
RESULT_COLUMNS += [(f"raw_ch{i}", f"CH{i} Raw Physical BER", 145) for i in range(1, 9)]
RESULT_COLUMNS += [(f"symbol_ch{i}", f"CH{i} Symbol BER", 125) for i in range(1, 9)]
RESULT_COLUMNS += [(f"effective_ch{i}", f"CH{i} Effective Physical BER", 175) for i in range(1, 9)]
RESULT_COLUMNS += [("max_error_bin", "最大误码阶数", 110)]
RESULT_COLUMNS += [(f"bin{i}", f"Bin {i}", 82) for i in range(1, 16)]
RESULT_VERDICT_INDEX = next(index for index, (key, _label, _width) in enumerate(RESULT_COLUMNS) if key == "verdict")


def build_detailed_result_row(
    *, timestamp: str, log_name: str, slot: str, model: str, role: str,
    port: str, test_name: str, verdict: str, parsed: dict[str, Any], cycle: str = "N/A"
) -> list[Any]:
    margin = parsed["fec_margin"] if parsed.get("fec_margin") is not None else "N/A"
    row: list[Any] = [
        timestamp, log_name, cycle, slot, model, role, test_name, verdict,
        parsed.get("serial", "N/A"), port, parsed.get("vendor_name", "N/A"),
        parsed.get("vendor_part_number", "N/A"), parsed.get("temperature", "N/A"),
        parsed.get("voltage", "N/A"), parsed.get("time_since_last_clear", "N/A"),
        parsed.get("state", "N/A"), parsed.get("speed", "N/A"), parsed.get("fec", "N/A"),
        parsed.get("raw_ber", "N/A"), parsed.get("ber_per_lane", "N/A"),
        parsed.get("symbol_ber", "N/A"),
        parsed.get("effective_physical_ber", "N/A"), margin,
        parsed.get("link_down_counter", "N/A"), parsed.get("link_error_recovery_counter", "N/A"),
    ]
    row.extend(parsed.get("raw_ber_per_lane", ["N/A"] * 8))
    row.extend(parsed.get("symbol_ber_per_lane", ["N/A"] * 8))
    row.extend(parsed.get("effective_physical_ber_per_lane", ["N/A"] * 8))
    row.append(parsed.get("max_error_bin", "N/A"))
    bins = parsed.get("fec_bins", {})
    row.extend(bins.get(index, "N/A") for index in range(1, 16))
    return row


def _field(output: str, names: tuple[str, ...]) -> str:
    for name in names:
        match = re.search(
            rf"^\s*{re.escape(name)}\s*:\s*([^\r\n]+)",
            output,
            re.MULTILINE | re.IGNORECASE,
        )
        if match:
            return match.group(1).strip()
    return "N/A"


def _number(value: str) -> float | None:
    if not value or value in ("-", "N/A"):
        return None
    match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", value)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _lane_values(value: str) -> list[float]:
    if not value or value in ("-", "N/A"):
        return []
    values = []
    for token in re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", value):
        try:
            values.append(float(token))
        except ValueError:
            pass
    return values


def _lane_text_values(output: str, names: tuple[str, ...], lane_count: int = 8) -> list[str]:
    raw = _field(output, names)
    if raw in ("", "-", "N/A"):
        return ["N/A"] * lane_count
    values = [value.strip() for value in raw.split(",") if value.strip()]
    return (values + ["N/A"] * lane_count)[:lane_count]


def _fec_bins(output: str) -> dict[int, str]:
    bins: dict[int, str] = {}
    for match in re.finditer(
        r"^\s*(?:FEC\s*)?(?:Bin|bin)\s*\[?\s*(\d+)\s*\]?\s*[:=]\s*(?:\[\s*\d+\s*\]\s*)?([0-9.eE+-]+)",
        output,
        re.MULTILINE,
    ):
        bins[int(match.group(1))] = match.group(2)
    return bins


def _fec_margin(bins: dict[int, str], fec_mode: str) -> int | None:
    positive = []
    for index, count in bins.items():
        try:
            if index > 0 and float(count) > 0:positive.append(index)
        except ValueError:
            continue
    if not positive:
        return None
    capability = 15 if max(bins, default=7) >= 15 or "544,514" in fec_mode.replace(" ", "") else 7
    return capability - max(positive)


def parse_mlxlink_output(output: str) -> dict[str, Any]:
    fec = _field(output, ("FEC", "FEC Mode", "FEC Mode Active"))
    lane_text = _field(output, ("Raw Physical BER Per Lane", "Raw BER Per Lane"))
    raw_ber = _field(output, ("Raw Physical BER", "Raw BER"))
    bins = _fec_bins(output)
    positive_bins=[]
    for index,count in bins.items():
        try:
            if index>0 and float(count)>0:positive_bins.append(index)
        except ValueError:pass
    lowered = output.lower()
    if "permission denied" in lowered or "operation not permitted" in lowered:
        error = "权限不足，无法打开设备"
    elif "failed to open device" in lowered or "no such device" in lowered:
        error = "设备不存在或无法打开"
    elif "command not found" in lowered:
        error = "远程设备缺少所需命令"
    else:
        error = "N/A"
    return {
        "state": _field(output, ("State", "Physical state", "Physical State")),
        "speed": _field(output, ("Speed", "Active Speed")),
        "fec": fec,
        "temperature": _field(output, ("Temperature [C]", "Temperature[C]", "Temperature")),
        "voltage": _field(output, ("Voltage [mV]", "Voltage[mV]", "Voltage")),
        "raw_ber": raw_ber,
        "ber_per_lane": lane_text,
        "serial": _field(output, ("Vendor Serial Number", "Serial Number")),
        "vendor_name": _field(output, ("Vendor Name", "Vendor")),
        "vendor_part_number": _field(output, ("Vendor Part Number", "Vendor PN", "Part Number")),
        "time_since_last_clear": _field(output, ("Time Since Last Clear [Min]", "Time Since Last Clear")),
        "symbol_ber": _field(output, ("Symbol BER",)),
        "effective_physical_ber": _field(output, ("Effective Physical BER",)),
        "raw_ber_per_lane": _lane_text_values(output, ("Raw Physical BER Per Lane", "Raw BER Per Lane", "BER Per Lane")),
        "symbol_ber_per_lane": _lane_text_values(output, ("Symbol BER Per Lane",)),
        "effective_physical_ber_per_lane": _lane_text_values(output, ("Effective Physical BER Per Lane",)),
        "link_down_counter": _field(output, ("Link Down Counter",)),
        "link_error_recovery_counter": _field(output, ("Link Error Recovery Counter",)),
        "fec_bins": {index: bins.get(index, "N/A") for index in range(1, 16)},
        "max_error_bin": f"Bin {max(positive_bins)}" if positive_bins else ("Bin 0" if bins else "N/A"),
        "fec_margin": _fec_margin(bins, fec),
        "error": error,
    }


def evaluate_result(
    command_success: bool,
    test_name: str,
    parsed: dict[str, Any],
    standards: dict[str, Any],
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    if not command_success:
        error = str(parsed.get("error", "N/A"))
        reasons.append("远程命令执行失败" + (f"：{error}" if error not in ("", "-", "N/A") else ""))

    state = str(parsed.get("state", "-"))
    if state not in ("", "-", "N/A") and "active" not in state.lower() and "up" not in state.lower():
        reasons.append(f"端口状态异常: {state}")

    checks = (
        ("temperature", "温度", parsed.get("temperature")),
        ("voltage", "电压", parsed.get("voltage")),
    )
    for key, label, raw_value in checks:
        rule = standards.get(key, {})
        value = _number(str(raw_value))
        if rule.get("enabled") and value is not None:
            minimum, maximum = float(rule["min"]), float(rule["max"])
            if value < minimum or value > maximum:
                reasons.append(f"{label} {value:g} 超出范围 [{minimum:g}, {maximum:g}]")

    for key, label in (("raw_ber", "Raw BER"), ("ber_per_lane", "BER Per Lane")):
        rule = standards.get(key, {})
        if not rule.get("enabled"):
            continue
        raw_value = str(parsed.get(key, "-"))
        values = _lane_values(raw_value)
        if values:
            maximum = float(rule["max"])
            if any(value > maximum for value in values):
                reasons.append(f"{label} 超出上限 {rule['max']}")

    margin_rule = standards.get("fec_margin", {})
    margin = parsed.get("fec_margin")
    if margin_rule.get("enabled") and margin is not None:
        fec_mode = str(parsed.get("fec", ""))
        minimum = int(margin_rule["bin15_min"] if "544,514" in fec_mode.replace(" ", "") else margin_rule["bin7_min"])
        if int(margin) < minimum:
            reasons.append(f"FEC Margin {margin} 小于标准 {minimum}")

    return ("FAIL", reasons) if reasons else ("PASS", [])
