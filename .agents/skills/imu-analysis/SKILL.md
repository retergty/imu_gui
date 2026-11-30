---
name: imu-analysis
description: 分析本项目的产测 IMU VIB2 或采样 CSV，检查数据质量、定位最大振动测点和主频、查询完整 FFT 或频段 RMS、按实测 RPM 比较日志，或与已打开的工作台分析页联动。只需转换 CSV 时用 imu-log-to-csv；不用于普通 PX4 ULog、设备控制或启动台架。
---

在项目根目录用 `.venv/bin/python app/imu_cli.py` 调用下列子命令，使用 `--help` 查参数。每次先检查退出码及 stdout JSON 的 `ok`。`test_outcome` 是产测结果而非工具执行结果；非 success 仍可分析已有样本，但须披露。不要覆盖已有结果；在新的本地结果目录保存派生文件。

1. 输入为文件时先 `inspect FILE`。读取 `groups`（测点、传感器、样本数、采样率、FFT 可用性及原因）和 `rpm`；无记录、`rpm_count=0`、实测 0 RPM 不是同一件事。请求说“当前”时先 `get-context`；无唯一选择就询问，不把多文件总览的第一个文件当成用户选择。`samples_csv` 可在窗口打开期间复用，需交付的结果不要放在临时预览目录。
2. 对 VIB2 使用 `convert FILE -o NEW_SAMPLES.csv`，然后把返回的 `samples_csv` 交给 `rms` / `fft` / `band`；已有采样 CSV 直接使用。只做检查或 RPM 对比不必转换。
3. `rms CSV --sensor accel` 按测点给出三轴去均值的 AC RMS。问“最大振动测点”未指定轴时，仅在扫频点 1–20 中按 `sqrt(x²+y²+z²)` 排序（这里 x/y/z 是分轴 AC RMS），再选择该点最大的分轴。指定轴时直接按该轴排序。排除参考点 0、21；无扫频数据、全零或并列时如实报告，不臆定唯一主轴。
4. 仅对 `fft_ready=true` 的组使用 `fft CSV --point P --sensor accel --axis x -o NEW_SPECTRUM.csv`。读取 JSON 峰值和频率间隔，需要更多频率或相位时按列读取 `spectrum_csv` 的完整单边频谱，而不是只看图或把整表塞进上下文。`magnitude` 是时域模长的频谱，不等于三轴幅值相加。不要把振动峰直接归因为电机故障。
5. 问某频段的 RMS 时用 `band CSV --sensor accel --point P --low L --high H`，不要把 FFT 最大幅值当成频段 RMS。报告实际纳入的频点、带宽分辨率和单位；遇到时间缺口/样本不足时只报告可计算的结果，不自行补齐。
6. 对比用 `compare BEFORE AFTER [OTHER ...] --sensor accel --motor main_rpm --tolerance-rpm R`。说明容差；未给容差且会影响结论时先询问或明确披露探索值。只解释 `matches` 中的实测一对一配对，`delta_ac_rms` 为后减前；同时报告实测 RPM 差、未配对和缺测。不要拿相同测点号强配。
7. 用户要展示时，先 `get-context` 确认原文件在 `files` 中，然后 `show-analysis ORIGINAL_FILE --view fft --sensor accel --point P --axis x`（或 `--view rms`）。FFT 异步：再次读取上下文，直到 `busy=false`，且 `rendered=true`、文件/测点/轴相符。窗口未启用桥时返回 `APP_NOT_RUNNING`，离线分析仍可完成。不要使用设备、Shell 或台架接口。

交付时区分 AC RMS、FFT 峰值幅度和频段 RMS；加速度为 m/s²，角速度为 rad/s。注明文件、测点/传感器、样本数、主频与分辨率，并提供可复核的频谱路径。
