# -*- coding: utf-8 -*-
"""QM9790 交换机端 + NV5600 网卡端联合测试核心。"""

from __future__ import annotations

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterable, Optional

import paramiko


LogCallback = Callable[[str], None]

ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))"
)
PRIVILEGED_COMMANDS = ("mlxlink", "mlxconfig", "mget_temp", "mst", "service", "systemctl")
BREAKOUT_COUNTS = (1, 2, 4, 8)


def normalize_breakout_count(value: object, default: int = 2) -> int:
    """Return a supported switch breakout count.

    Older settings files do not contain this field, so they keep the former
    two-way behaviour. Strings such as ``"8x100G"`` are also accepted to make
    hand-edited settings files less fragile.
    """
    match = re.search(r"\d+", str(value or ""))
    count = int(match.group()) if match else default
    return count if count in BREAKOUT_COUNTS else default


def switch_port_group(physical_port: int, breakout_count: object = 2) -> list[str]:
    """Build logical switch-port names for one physical port.

    Mellanox/NVIDIA switches use the bare physical port for the first child on
    the target NV5600 setup.  Therefore an 8-way port is represented as
    ``1, 1/2, ..., 1/8`` rather than ``1/1, ..., 1/8``.
    """
    count = normalize_breakout_count(breakout_count)
    base = str(int(physical_port))
    return [base] + [f"{base}/{lane}" for lane in range(2, count + 1)]


def generate_switch_ports(physical_port_count: int, breakout_count: object = 2) -> list[str]:
    """Build all selectable logical switch ports in physical-port order."""
    ports: list[str] = []
    for physical_port in range(1, int(physical_port_count) + 1):
        ports.extend(switch_port_group(physical_port, breakout_count))
    return ports


@dataclass(frozen=True)
class EndpointConfig:
    label: str
    host: str
    username: str
    password: str
    sudo_password: str
    command_template: str
    port: int = 22
    connect_timeout: int = 15
    command_timeout: int = 90

    def validate(self) -> None:
        if not self.host.strip():
            raise ValueError(f"{self.label}：主机地址不能为空")
        if not self.username.strip():
            raise ValueError(f"{self.label}：用户名不能为空")
        if "{device}" not in self.command_template:
            raise ValueError(f"{self.label}：命令模板必须包含 {{device}}")


@dataclass
class TestResult:
    side: str
    device: str
    test_name: str
    command: str
    output: str
    success: bool
    started_at: datetime
    finished_at: datetime


@dataclass(frozen=True)
class TestTask:
    side: str
    client: "SSHCommandClient"
    devices: tuple[str, ...]
    test_name: str
    command_template: str


class CombinedLog:
    """线程安全的原始操作日志。

    文件内容尽量保持设备查询工具常见的“时间/级别/命令/原始输出”形式。
    PASS/FAIL 属于界面判定数据，不再混入原始操作日志。
    """

    def __init__(
        self,
        output_dir: str,
        product_name: str = "product",
        file_tag: str = "",
        log_kind: str = "combined",
    ):
        # 仅替换 Windows/macOS/Linux 文件名中的非法字符，保留中文 SN/型号。
        safe_product = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", product_name.strip())
        safe_product = safe_product.strip(". ") or "product"
        safe_tag = re.sub(r'[^A-Za-z0-9_-]+', "_", file_tag.strip()).strip("_-")
        tag_part = f"_{safe_tag}" if safe_tag else ""
        safe_kind = re.sub(r'[^A-Za-z0-9_-]+', "_", log_kind.strip()).strip("_-") or "combined"
        os.makedirs(output_dir, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        self.path = os.path.join(output_dir, f"{safe_product}{tag_part}_{safe_kind}_{timestamp}.log")
        self._lock = threading.Lock()
        with open(self.path, "w", encoding="utf-8", newline="\n") as file:
            file.write("")
        self.event("系统", f"测试日志开始，产品/SN: {product_name.strip() or 'product'}")

    def event(self, source: str, message: str, level: str = "INFO") -> None:
        lines = str(message).rstrip().splitlines() or [""]
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        prefix = f"[{timestamp}] [{str(level).strip().upper() or 'INFO'}]"
        # “系统”是默认来源，省略它可使格式更接近成熟软件的操作日志。
        if source and source != "系统":
            prefix += f" [{source}]"
        with self._lock, open(self.path, "a", encoding="utf-8", newline="\n") as file:
            for line in lines:
                file.write(f"{prefix} {line}\n")
            file.flush()

    def result(self, item: TestResult) -> None:
        # 统一日志按最终写入顺序排列（设备、物理端口及其分支），因此这里使用
        # 写入时间，避免并行设备的实际开始时间造成日志时间倒序。
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        source = f" [{item.side}]" if item.side else ""
        with self._lock, open(self.path, "a", encoding="utf-8", newline="\n") as file:
            # sudo 是实际执行命令的一部分，保留在日志中；密码仍由执行层过滤。
            file.write(f"[{timestamp}] [INFO]{source} {item.command}\n\n")
            file.write((item.output.rstrip() or "（命令无输出）") + "\n")
            if not item.success:
                file.write(f"[{timestamp}] [ERROR]{source} 端口 {item.device} 命令执行返回异常\n")
            file.write("\n")
            file.flush()

    def finish(self, _success: bool) -> None:
        # 最终质量判定保留在实时数据表/Excel；原始日志只说明任务已结束。
        self.event("系统", "测试任务结束", level="WARNING")


class SSHCommandClient:
    """每个端点使用自己的 SSH 会话，避免两端输出串台。"""

    def __init__(self, config: EndpointConfig):
        self.config = config
        self._ssh: Optional[paramiko.SSHClient] = None
        self._lock = threading.Lock()

    @property
    def connected(self) -> bool:
        if not self._ssh:
            return False
        transport = self._ssh.get_transport()
        return bool(transport and transport.is_active())

    def connect(self) -> None:
        self.config.validate()
        with self._lock:
            if self.connected:
                return
            self.close()
            ssh = paramiko.SSHClient()
            ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            try:
                ssh.connect(
                    hostname=self.config.host,
                    port=self.config.port,
                    username=self.config.username,
                    password=self.config.password,
                    timeout=self.config.connect_timeout,
                    banner_timeout=self.config.connect_timeout,
                    auth_timeout=self.config.connect_timeout,
                )
            except Exception:
                ssh.close()
                raise
            self._ssh = ssh

    def close(self) -> None:
        if self._ssh:
            self._ssh.close()
        self._ssh = None

    def prepare_command(self, command: str) -> str:
        """普通账号执行Mellanox硬件/服务命令时自动使用sudo。

        旧版连接后会先进入 ``sudo -i`` Root Shell；新版每条命令
        使用独立exec channel，因此需要在每条特权命令上显式提权。
        """
        stripped = command.strip()
        if not stripped:
            return stripped
        if stripped.startswith("sudo "):
            # -S从stdin读取密码，-p ''禁止sudo提示词污染原始日志。
            if not re.match(r"^sudo\s+-S(?:\s|$)", stripped):
                return "sudo -S -p '' " + stripped[5:].lstrip()
            return stripped
        executable = stripped.split(None, 1)[0]
        if self.config.username.strip().lower() != "root" and executable in PRIVILEGED_COMMANDS:
            return "sudo -S -p '' " + stripped
        return stripped

    @staticmethod
    def clean_output(output: str) -> str:
        """清理PTY返回的ANSI颜色码及回车覆盖字符。"""
        return ANSI_ESCAPE_RE.sub("", output).replace("\r\n", "\n").replace("\r", "\n")

    @staticmethod
    def remove_secret_echoes(output: str, *secrets: str) -> str:
        """Remove terminal-echo lines that contain only an entered password.

        Hardware output can legitimately contain numeric values equal to a
        password, so only a complete trimmed line match is removed.
        """
        secret_lines = {str(secret).strip() for secret in secrets if str(secret).strip()}
        if not secret_lines:
            return output.strip()
        return "\n".join(
            line for line in output.splitlines() if line.strip() not in secret_lines
        ).strip()

    def execute(self, command: str) -> tuple[bool, str]:
        command = self.prepare_command(command)
        with self._lock:
            if not self.connected:
                raise RuntimeError(f"{self.config.label} SSH 未连接")
            assert self._ssh is not None
            stdin, stdout, stderr = self._ssh.exec_command(
                command,
                timeout=self.config.command_timeout,
                get_pty=command.lstrip().startswith("sudo "),
            )
            if command.lstrip().startswith("sudo "):
                stdin.write((self.config.sudo_password or self.config.password) + "\n")
                stdin.flush()
            stdout_text = stdout.read().decode("utf-8", errors="replace")
            stderr_text = stderr.read().decode("utf-8", errors="replace")
            exit_code = stdout.channel.recv_exit_status()
            output = stdout_text
            if stderr_text.strip():
                output += ("\n" if output and not output.endswith("\n") else "") + stderr_text
            cleaned = self.clean_output(output)
            cleaned = self.remove_secret_echoes(
                cleaned, self.config.password, self.config.sudo_password
            )
            return exit_code == 0, cleaned


class JointTestRunner:
    def __init__(
        self,
        switch_client: SSHCommandClient,
        nic_client: SSHCommandClient,
        log_callback: Optional[LogCallback] = None,
    ):
        self.switch_client = switch_client
        self.nic_client = nic_client
        self.log_callback = log_callback or (lambda _message: None)
        self.cancel_event = threading.Event()

    def _notify(self, message: str) -> None:
        self.log_callback(message)

    def _run_side(
        self,
        side: str,
        client: SSHCommandClient,
        devices: Iterable[str],
        test_name: str,
        command_template: str,
        combined_log: CombinedLog,
    ) -> list[TestResult]:
        results: list[TestResult] = []
        for device in devices:
            if self.cancel_event.is_set():
                combined_log.event(side, "收到取消指令，停止本端测试", level="WARNING")
                break
            command = command_template.format(device=device)
            prepare = getattr(client, "prepare_command", None)
            if prepare:
                command = prepare(command)
            started_at = datetime.now()
            try:
                success, output = client.execute(command)
            except Exception as exc:
                success, output = False, f"{type(exc).__name__}: {exc}"
            result = TestResult(
                side=side,
                device=device,
                test_name=test_name,
                command=command,
                output=output,
                success=success,
                started_at=started_at,
                finished_at=datetime.now(),
            )
            results.append(result)
        return results

    @staticmethod
    def _validated_tasks(tasks: Iterable[TestTask]) -> list[TestTask]:
        task_list = [task for task in tasks if task.devices]
        if not task_list:
            raise ValueError("没有可执行的测试任务，请选择端口和测试项")
        for task in task_list:
            if not task.command_template.strip():
                raise ValueError(f"{task.side} / {task.test_name}：命令不能为空")
            if not task.client.connected:
                raise RuntimeError(f"{task.side} SSH 未连接")
        return task_list

    def _execute_tasks(
        self,
        task_list: list[TestTask],
        combined_log: CombinedLog,
    ) -> list[TestResult]:
        # 同一 SSH 会话按顺序执行，不同会话之间仍并行；日志在执行完成后
        # 按 task_list / devices 的原始顺序统一写入，避免设备间输出交错。
        grouped: dict[int, list[TestTask]] = {}
        for task in task_list:
            grouped.setdefault(id(task.client), []).append(task)
            message=f"开始查询端口: {task.side} / {', '.join(task.devices)}"
            combined_log.event("系统", message)
            combined_log.event(
                task.side,
                f"开始对{len(task.devices)}个端口/设备执行 {task.test_name}，请等待",
                level="WARNING",
            )
            self._notify(message)

        def run_group(group: list[TestTask]) -> list[TestResult]:
            group_results: list[TestResult] = []
            for task in group:
                group_results.extend(
                    self._run_side(
                        task.side,
                        task.client,
                        task.devices,
                        task.test_name,
                        task.command_template,
                        combined_log,
                    )
                )
            return group_results

        results: list[TestResult] = []
        with ThreadPoolExecutor(
            max_workers=min(3, len(grouped)), thread_name_prefix="joint-test"
        ) as executor:
            futures = [executor.submit(run_group, group) for group in grouped.values()]
            for future in as_completed(futures):
                try:
                    results.extend(future.result())
                except Exception as exc:
                    combined_log.event(
                        "系统", f"任务组异常: {type(exc).__name__}: {exc}", level="ERROR"
                    )
                    self._notify(f"任务组异常: {exc}")
        pending=list(results);ordered: list[TestResult]=[]
        for task in task_list:
            for device in task.devices:
                index=next((i for i,item in enumerate(pending) if item.side==task.side and item.test_name==task.test_name and item.device==device),None)
                if index is not None:ordered.append(pending.pop(index))
        ordered.extend(pending)
        for result in ordered:
            combined_log.result(result)
            outcome = "查询完成" if result.success else "命令执行返回异常"
            self._notify(f"[{result.side}] {result.device} {outcome}")
        combined_log.event(
            "系统", f"本次共 {len(ordered)} 个端口/设备查询完成", level="WARNING"
        )
        return ordered

    def run_tasks(
        self,
        tasks: Iterable[TestTask],
        output_dir: str,
        product_name: str,
        file_tag: str = "",
    ) -> tuple[str, list[TestResult]]:
        task_list = self._validated_tasks(tasks)

        self.cancel_event.clear()
        combined_log = CombinedLog(output_dir, product_name, file_tag)
        for task in task_list:
            combined_log.event(
                "系统",
                f"测试任务: {task.side} / {task.test_name} / {', '.join(task.devices)}",
            )

        results = self._execute_tasks(task_list, combined_log)

        expected_count = sum(len(task.devices) for task in task_list)
        overall_success = len(results) == expected_count and all(item.success for item in results)
        combined_log.finish(overall_success)
        return combined_log.path, results

    def run_repeated_tasks(
        self,
        tasks: Iterable[TestTask],
        output_dir: str,
        product_name: str,
        *,
        max_cycles: Optional[int] = None,
        duration_minutes: Optional[float] = None,
        interval_seconds: float = 60,
        round_callback: Optional[Callable[[str, list[TestResult], int], None]] = None,
        file_tag: str = "",
        autosave_round_logs: bool = False,
    ) -> tuple[str, list[TestResult], int]:
        """循环执行同一组任务，并将全部轮次写入一个统一日志。

        可只设置循环次数或持续时间，也可同时设置；同时设置时任一条件先到即停止。
        第一轮立即执行，轮次之间使用可取消等待。
        """
        task_list = self._validated_tasks(tasks)
        if max_cycles is None and duration_minutes is None:
            raise ValueError("循环次数和持续时间至少启用一种")
        if max_cycles is not None and max_cycles < 1:
            raise ValueError("循环次数必须大于 0")
        if duration_minutes is not None and duration_minutes <= 0:
            raise ValueError("持续时间必须大于 0")
        if interval_seconds < 0:
            raise ValueError("循环间隔不能小于 0")

        self.cancel_event.clear()
        combined_log = CombinedLog(output_dir, product_name, file_tag, "summary")
        started = time.monotonic()
        deadline = started + duration_minutes * 60 if duration_minutes is not None else None
        all_results: list[TestResult] = []
        rounds = 0
        expected_each_round = sum(len(task.devices) for task in task_list)

        while not self.cancel_event.is_set():
            if max_cycles is not None and rounds >= max_cycles:
                break
            if deadline is not None and rounds > 0 and time.monotonic() >= deadline:
                break
            rounds += 1
            combined_log.event("系统", f"循环测试第 {rounds} 轮开始")
            self._notify(f"循环测试第 {rounds} 轮开始")
            round_results = self._execute_tasks(task_list, combined_log)
            all_results.extend(round_results)
            combined_log.event("系统", f"循环测试第 {rounds} 轮结束，共 {len(round_results)} 条结果")
            if autosave_round_logs:
                round_log = CombinedLog(output_dir, product_name, file_tag, f"round_{rounds:03d}")
                round_log.event("系统", f"定时/循环测试第 {rounds} 轮操作日志")
                round_log.event("系统", f"本轮结果数: {len(round_results)}")
                for result in round_results:
                    round_log.result(result)
                round_success = len(round_results) == expected_each_round and all(item.success for item in round_results)
                round_log.finish(round_success)
                self._notify(f"第 {rounds} 轮操作日志已自动保存：{round_log.path}")
            if round_callback:
                try:
                    round_callback(combined_log.path, list(round_results), rounds)
                except Exception as exc:
                    combined_log.event(
                        "系统", f"每轮结果回调异常: {type(exc).__name__}: {exc}", level="ERROR"
                    )

            if self.cancel_event.is_set():
                break
            if max_cycles is not None and rounds >= max_cycles:
                break
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                break
            wait_seconds = interval_seconds if remaining is None else min(interval_seconds, remaining)
            if wait_seconds > 0 and self.cancel_event.wait(wait_seconds):
                break

        overall_success = (
            rounds > 0
            and len(all_results) == rounds * expected_each_round
            and all(item.success for item in all_results)
            and not self.cancel_event.is_set()
        )
        reason = "收到取消指令" if self.cancel_event.is_set() else "达到循环停止条件"
        combined_log.event("系统", f"循环结束: {reason}；已完成 {rounds} 轮")
        combined_log.finish(overall_success)
        return combined_log.path, all_results, rounds

    def run(
        self,
        switch_ports: Iterable[str],
        nic_devices: Iterable[str],
        output_dir: str,
        product_name: str,
    ) -> tuple[str, list[TestResult]]:
        ports = list(switch_ports)
        nics = list(nic_devices)
        if not ports:
            raise ValueError("请至少填写一个 QM9790 交换机端口")
        if not nics:
            raise ValueError("请至少填写一个 NV5600 网卡设备")
        if not self.switch_client.connected or not self.nic_client.connected:
            raise RuntimeError("两端 SSH 都连接成功后才能开始联合测试")

        tasks = [
            TestTask(
                "QM9790-交换机端",
                self.switch_client,
                tuple(ports),
                "check_fec_histogram",
                self.switch_client.config.command_template,
            ),
            TestTask(
                "NV5600-网卡端",
                self.nic_client,
                tuple(nics),
                "check_nic_fec_histogram",
                self.nic_client.config.command_template,
            ),
        ]
        path, results = self.run_tasks(tasks, output_dir, product_name)
        side_order = {"QM9790-交换机端": 0, "NV5600-网卡端": 1}
        results.sort(key=lambda item: (side_order.get(item.side, 99), item.device))
        return path, results


def parse_devices(value: str) -> list[str]:
    """支持逗号、分号、空格和换行分隔，并去重但保留顺序。"""
    devices: list[str] = []
    seen: set[str] = set()
    for item in re.split(r"[,;、\s]+", value.strip()):
        if item and item not in seen:
            seen.add(item)
            devices.append(item)
    return devices
