# Windows 运行与 EXE 打包

## 方式一：直接启动最小源码包

1. 安装 64 位 Python 3.10-3.13，安装时勾选 `Add Python to PATH`。
2. 将整个最小源码包解压到普通可写目录，例如 `D:\SwitchTester`。
3. 双击 `run_windows.bat`。

首次会在当前目录创建 `.venv-runtime` 并安装依赖，后续双击会直接启动。

## 方式二：生成可直接双击的单文件 EXE

1. 完成上述 Python 安装。
2. 双击 `build_windows_exe.bat`。
3. 等待完成后，EXE 位于：

```text
dist\NIC_Switch_JointTester_V3_11_Qt.exe
```

该 EXE 是基于 PySide6/Qt 的 `--onefile --windowed` 打包，运行电脑不需要另外安装 Python，可直接双击启动。Qt运行库会让EXE比Tkinter版本更大，首次打开也可能稍慢。

打包只会携带无密码的 `settings.default.json`，不会将开发电脑已保存的 `settings.json` 和历史设备打进EXE。

## 运行后的文件

EXE 首次启动时，会在 EXE 同级目录生成：

```text
settings.json       设备库、命令、实时数据自动保存开关和可选密码配置
test_reports\       FEC及其他测试自动生成的统一日志
excel_reports\      手动导出及实时数据自动保存Excel
```

日志和 Excel 目录可在程序的“配置中心 → 路径配置”中修改。“打开文件存放地址”会同时打开这两个目录。

因此不要将 EXE 放到 `C:\Program Files` 这类普通用户不可写的目录。建议使用 `D:\SwitchTester` 或桌面下的独立文件夹。

设备管理中的“保存密码”默认启用。启用后SSH与sudo密码会以明文写入 `settings.json`，请限制该目录访问权限；不希望落盘时可取消勾选。

设备管理中保存的设备会加入设备库。主界面设备下拉框和“添加设备2/3”下拉框会直接显示设备库内容，无需先指定要配置设备1还是设备2。

FEC测试最终汇总Log始终自动保存。V3.11保留“操作日志自动保存”开关：开启时，定时/循环每完成一轮会生成一个带轮次编号的独立Log，任务结束后完成一个 `summary` 汇总Log。统一日志不会写入sudo密码回显，也不会在末尾追加“解析与标准判定”区块。

V3.12统一Log采用“时间、级别、实际命令、设备原始输出”的操作记录格式，取消逐端口及总体 `PASS/FAIL` 文本。后台自动sudo保持不变；判定结果继续显示在实时数据表并写入Excel。

V3.7定时FEC不再等到全部循环结束才解析：每轮完成后会立即更新实时数据表和端口解析Log，并在底部状态栏显示轮次、本轮/累计条数及PASS/FAIL。

V3.11文件名会标明执行方式：立即执行生成 `product_realtime_combined_*.log` 和 `product_realtime_results_auto_*.xlsx`；定时执行生成 `product_scheduled_summary_*.log` 和 `product_scheduled_results_auto_*.xlsx`。开启操作日志自动保存后，每轮还会生成 `product_scheduled_round_001_*.log`、`round_002`等文件。定时Excel只保存本次定时任务的数据。

V3.11设备管理取消固定型号选择，可录入任意设备类型、设备ID、端口数量和连接信息。命令改为按设备独立配置，其中“清除指定端口计数器”可分别修改switch/nic命令。手动导出Excel和操作日志会弹出另存为对话框，手动日志为 `.txt`。

V3.10实时数据和Excel增加“循环次数”列：立即执行显示 `N/A`，例如循环3次显示 `[1/3]`至 `[3/3]`。“最大误码阶数”已移到 `Bin 1` 前面。

交换机端口拆分模式按设备保存，支持 1×/2×/4×/8×，历史设备也会记住该设置。首路使用裸端口号，例如物理端口1的8×端口依次为 `1、1/2、1/3、1/4、1/5、1/6、1/7、1/8`。

## 联网说明

- 首次运行源码版、首次执行打包脚本时，需要联网从 PyPI 安装依赖。
- 已生成的 EXE 启动时不需要联网，仅需要能访问测试设备的 SSH IP。
- Windows Defender 可能对未签名的内部 PyInstaller EXE 给出提示；建议在公司内部使用代码签名证书签名。

## Windows 显示缩放

端口数量会随拆分模式变化，例如 NV5600 的64个物理端口在8×模式下会显示512个逻辑端口。在 Windows 125%/150% 显示缩放下，请使用端口面板滚动条或鼠标滚轮访问未显示的端口。
