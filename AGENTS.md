# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## 项目概述

这是一个基于 PyQt6 的多模态（EEG + IMU）实验系统，用于实时数据的采集、多通道记录和精确的事件标记。系统经过多次升级，已支持与 Unity AR 眼镜及移动机器人的闭环通信。系统包含 13 个实验任务页面，每个页面负责特定的实验范式，涵盖基础认知任务（N-Back）、眼电采集（EOG）、稳态视觉诱发电位（SSVEP）以及高复杂度的“AR-机器人联调采集”试验。

## 常用开发命令

### 环境设置
`ash
# 安装依赖（推荐使用 uv）
uv sync

# 或使用 pip
pip install -e .

# 激活虚拟环境（Windows）
.venv\Scripts\activate
`

### 运行程序
`ash
python main.py
`

### 开发调试
`ash
# 查看实时日志
tail -f logs/*.log

# 检查当前配置的数据目录
cat config/app_config.json | grep data_directory
`

## 核心架构

### 三层架构设计
1. **GUI层**：主窗口（main.py）+ UI文件（ui/）+ 13个实验页面（page1.py - page13.py）
2. **数据层**：数据管理器（data_manager.py）负责多线程和多模态异构数据（EEG+IMU）的存盘及打标
3. **网络与硬件层**：包含脑电设备通讯的 UDP接收器（udp_receiver.py）、高频姿态捕获的 IMU 接收器（imu_receiver.py）以及向外部 AR/机器人 发送控制指令的网络对象。

### 完整目录结构
`
Qt_test/
├── main.py                 # 主程序入口，负责依赖注入与页面路由
├── data_manager.py         # 核心数据管理器
├── udp_receiver.py         # EEG UDP 数据接收器
├── imu_receiver.py         # IMU 二进制数据接收解析器
├── page1.py ~ page13.py    # 13 个功能页面
│   ├── page1.py           # 页面1：简单认知任务
│   ├── ...                # 页面2-8：各类基础、心算、自动认知任务
│   ├── page9.py           # 页面9：实时波形显示与配置主控
│   ├── page10.py          # 页面10：EOG眼电采集
│   ├── page11.py          # 页面1 1：SSVEP 实验控制
│   ├── page12.py          # 页面12：高性能 SSVEP 引擎与自定义绘图 (AR/Robot 通导)
│   └── page13.py          # 页面13：AR-机器人落地采集混合范式面板
├── ui/                     # UI文件(Qt Designer生成)
├── util/                   # 工具类
├── config/                 # json应用与SSVEP参数配置
├── styles/                 # 样式表(qss)
└── logs/                   # 日志
`

### 数据流程

随着多设备集成，数据流程被解耦为硬件监听和 UI/存储 分发模式：

`
硬件端                网络层                    协议层                    处理/应用层
EEG (30300)   --> UDP Receiver    --> 协议组装验证   --[信槽]--> UI 绘图引擎 (Page12/13)
                                                    └─[信槽]--> Data Manager (CSV 落盘)
IMU (30301)   --> IMU Receiver    --> 二进制帧解析   --[信槽]--> UI 绘图引擎
                                                    └─[信槽]--> Data Manager 
`

同时，应用层 (特别是 Page12, Page13) 内部具有状态机机制，可以生成各类 Trial 控制信号，主动分发给：
1. **Unity AR (50500 / 40400)**: 下发显示提示与阶段切换命令
2. **Robot (31001)**: 播报与动作同步

## 关键开发模式

### 页面开发模板
实验页面继承特定的 QWidget 模板被主程序动态载入：
`python
class PageXWidget(QWidget):
    def __init__(self, parent=None, udp_receiver=None, imu_receiver=None):
        super().__init__(parent)
        # 获取底层服务引用
        self.udp_receiver = udp_receiver
        self.imu_receiver = imu_receiver
        # 获取写入器全局单例 (通过 main 透传或自身实例化)
        self.data_manager = ...
        self.setup_ui()
`

### 事件标记与日志打标
所有核心状态变迁严格依靠主线程调用 DataManager 的标记方法，确保行为与生理电数据的强时间对齐：
`python
# 例如在 Page13 范式跳转中
self.data_manager.write_event("TRIAL_STIM")
`

### 持续增长的高性能模块
* **OptimizedChannelPlot**：在 page12.py/page13.py 中被大量使用，采用 pyqtgraph 配合 NumPy 环形缓冲区实现零复制绘图，防止主 UI 在 1000Hz+ 高密度双接收器传入数据时卡死。
* **时钟同步处理**：IMU 和 EEG 设备通过 sync_offset 和自身发送的时间戳做硬件漂移对齐。

## 各自业务的划分特点

#### 传统手动/自动任务 (Page1 - Page11)
涵盖短时记忆 (N-Back)、数学心算、多频微秒闪烁(SSVEP)、眼动等标准认知测验；多使用 Qt 标准组件，利用简单的 Timer 分发逻辑控制屏幕。

#### AR - Robot 复合场景 (Page12, Page13)
这是目前的最新版核心业务落地场景。
- **Page12 (算法核心验证)**：封装了 AsyncSSVEPAnalyzer 解析器基于 Scikit-learn 的 CCA 提取预测，并处理了与底盘服务器的 UDP 对接逻辑。
- **Page13 (实验中控面板)**：具有独立的 EEG / IMU 图表可视化标签页（直接从接收器捕获实时波缓存）。内建了精密的实验状态机 (CUE -> STIM -> REST 的时间流水线)，并实现广播网桥 UnityRobotBridge 向所有协联体进行下发。

## 代码模块统计 (近似参考)
`
page13.py        约 1400 行 - AR 落地环境联合控制面板
page9.py         约 1340 行 - 传统脑电实时波形调试中心
page12.py        约 840 行  - 高频绘图及 SSVEP CCA 解析网络中心
main.py          约 900 行  - 调度装配壳
page11.py        约 950 行  - 高精度 SSVEP 测试平台
page7 / 10 等    400~600 行 之间
udp_receiver.py  约 320 行 
imu_receiver.py  约 220 行  - 包含字节/位运算以及CRC解析 
data_manager.py  约 280 行  - 落盘模块
`

## 常见维护修改

### 添加设备
当新增 IMU 或其他传感器时，模仿 imu_receiver.py 开启独立的 QThread 或 python 守护线程以堵塞方式监听 socket，再将处理成 numpy 或 dict 的纯数据经 pyqtSignal 推送到主线程的 TaskManager/UI 中（绝不在子线程内画图或写 GUI）。

### 修改 Page13 (最新主导实验) 业务逻辑
- **通信时序**：集中修改 _state_sub_step 和 _trigger_action_by_substep() 方法，这些方法控制了 什么时候向 Unity 发指令、什么时候向 Robot 播报。
- **网络变更**：检查初始化检查 IP/PORT 列表是否与平板一致。

### 数据存储
目前数据统一产出为 .csv 报表与配置 .json。
若发现存储的数据出现“错行 / 时间戳重复 / 数据维度不对”，请首查 data_manager.py 中各种 write 锁（	hreading.RLock）的包裹区间，以及 CSV writer 头尾定义。
