# 飞控 IMU 工作台

分发版无需安装 Python：解压对应平台的完整压缩包，Windows 双击 `IMUWorkbench.exe`，Linux 双击 `IMUWorkbench`。

开发者在项目根目录启动：`.venv/bin/python app/imu_gui.py`。安装、Windows 启动和打包见 [GUI 使用说明](docs/GUI使用说明.md)。

- `app/`：程序和命令行工具；`tests/`：测试；`docs/`：使用说明。
- `logs/raw/`：原始波形；`logs/csv/`：导出的采样数据。
- `logs/reports/`：分析报告和图表；`logs/debug/`：调试日志归档位置。

这些目录用于归档。转换工具未指定输出时仍在输入文件旁生成 CSV。

## 代码结构与验证

- **界面**：`imu_gui.py` 负责主窗口、连接与页面协调；`imu_analysis_panel.py` 管理分析任务、临时预览和报告视图，`imu_test_panel.py` 管理台架测试。设备 I/O 和报告生成在 `imu_workers.py` 的工作线程执行。
- **离线分析**：`imu_vibration_csv.py` 解码 VIB2；`imu_point_stats.py` 按传感器和测点统计；`imu_plot.py` 绘图。`imu_workbench.py` 组织单文件报告，`imu_compare.py` 复用已有报告进行多波形对比。这些模块不依赖 Qt。
- **设备通信**：GUI 与命令行共用 `imu_vibration_download.py` 的目录与下载逻辑，以及 `imu_shell_transport.py` 的 NSH 帧处理。POSIX 交互终端仅由 `mavlink_shell.py` 引入。

从项目根目录运行，不需要连接飞控，也不依赖 `logs/` 下的本地文件：

```bash
.venv/bin/python -m unittest discover -s tests -v
QT_QPA_PLATFORM=offscreen .venv/bin/python app/imu_gui.py --smoke-test
```

## AI / 脚本调用：离线 CLI

在项目根目录运行。下面三条命令使用仓库自带的 `A_mid.bin`；输出目录必须存在，已有文件不会被覆盖。

```bash
mkdir -p logs/csv
.venv/bin/python app/imu_cli.py convert examples/rpm_compare/A_mid.bin -o logs/csv/A_mid_samples.csv
.venv/bin/python app/imu_cli.py rms logs/csv/A_mid_samples.csv --sensor accel
.venv/bin/python app/imu_cli.py fft logs/csv/A_mid_samples.csv --sensor accel --point 2 --axis x
```

- **接口约定**：每次调用（帮助除外）stdout 输出一个 JSON 对象。成功时 `ok: true`、退出码 0；参数或数据错误时 `ok: false`、`error` 是原因、退出码非零。`convert` 的 `test_outcome` 是产测结果，和转换是否成功无关。`samples_csv`、`spectrum_csv` 是可供后续工具读取的绝对路径。
- **RMS**：`groups` 按测点返回 `sample_count` 和三轴 `ac_rms`（逐轴去本组均值，不含直流）。`--sensor` 选 `accel` 或 `gyro`；可加 `--point` 只取一个测点。比较扫频点时只选 1–20，0 和 21 是参考点。
- **FFT**：JSON 给出采样率、频点间隔、频点数和非直流最大幅值所在的频点（无非零幅值时为 `null`）。完整 CSV 含从 0 Hz 起的全部 `N // 2 + 1` 个单边频点，包含 X、Y、Z 及 `magnitude` 四个通道。`--axis` 只筛选摘要，不截断文件；用 `-o` 指定新的频谱 CSV 路径。示例中 X 轴 AC RMS 最大的是测点 2（约 1.1 m/s²），频谱在 12 Hz 处达到峰值。
- **如何读取频谱**：`frequency_hz` 为频率；每通道的 `*_amplitude` 是与 GUI 相同的单边峰值幅值（`accel` 为 m/s²，`gyro` 为 rad/s），不是功率谱密度。`*_real` / `*_imag` 是均匀化、去均值、加周期 Hann 窗后未经幅值归一化的 `rfft` 系数，可分析相位；不能用来还原去窗前的原始采样。`magnitude` 是先取时域三轴模长再做 FFT。AI 可从文件读取任意频段，不必把整张表放进对话。

### 检查、频段分析和多日志对比

```bash
.venv/bin/python app/imu_cli.py inspect examples/rpm_compare/A_mid.bin
.venv/bin/python app/imu_cli.py band logs/csv/A_mid_samples.csv --sensor accel --point 2 --low 4 --high 20
.venv/bin/python app/imu_cli.py compare examples/rpm_compare/A_mid.bin examples/rpm_compare/B_wide.bin --sensor accel --motor main_rpm --tolerance-rpm 150
```

`inspect` 支持 VIB2 和采样 CSV，不生成中间文件。每组独立检查 FFT 的最低样本数（4）、递增时间戳和间隔偏差（相对中位数不超过 20%）；时序不合格不影响已通过检查的 RMS 数据。`rpm` 给出实际存在的电机记录及样本数。`band` 使用与 GUI 相同的 Welch PSD（至少 12 个样本、逐段去均值、周期 Hann 窗、50% 重叠），对中心频率落在闭区间内的频点计算 `sqrt(sum(PSD) × Δf)`；不截取部分频点。区间越过 Nyquist 或没有频点则报错。

`compare` 支持一个基准与一个或多个候选 VIB2/CSV。对每个候选分别匹配，只使用指定电机有正实测平均 RPM 且有该传感器采样的扫频点。优先最大化容差内的一对一配对数，再最小化总绝对 RPM 差，不插值、不复用测点。每对返回原始 RPM、分轴 AC RMS、样本数和后减前的差值；未配对、缺测、停转单列。容差没有默认值，示例的 150 RPM 不代表通用标准。

### 与打开的窗口联动（可选）

启动时显式启用本机同用户的分析桥；不启用不影响离线工具。可以在界面手动打开日志，或在启动时传入文件。在另一终端运行后三条命令：

```bash
.venv/bin/python app/imu_gui.py --ai-bridge --open examples/rpm_compare/A_mid.bin
.venv/bin/python app/imu_cli.py get-context
.venv/bin/python app/imu_cli.py show-analysis examples/rpm_compare/A_mid.bin --view fft --point 2 --sensor accel --axis x
.venv/bin/python app/imu_cli.py get-context
```

`get-context` 返回当前实际页面/视图、已载入文件、当前选择和计算状态；未选择的项为 `null`。`show-analysis` 只接受已载入的原文件，可定位 RMS 表格单元或显示指定轴的 FFT/Welch。FFT 返回已受理不等于绘制完毕：等 `busy=false` 后检查 `rendered` 和 `detail`。一次只对接一个窗口；多实例可在 GUI 与对应 CLI 启动前设置相同的 `IMU_AI_SESSION` 以隔离。默认没有网络监听、远程打开文件、设备操作或任意命令接口。

AI 工作流见 [imu-analysis 技能](.agents/skills/imu-analysis/SKILL.md)。
