# PyQt6 → C++ Qt6 移植分析与方案

> 目标：将 Python PyQt6 实验上位机中的三个核心模块移植为 C++ Qt6 桌面应用。
> 移植模块：Page9（实时波形可视化）、Page12（实时SSVEP推理）、Page13（多设备协同实验数据采集控制）

---

## 一、项目全局架构理解

### 1.1 系统数据流

```
┌─────────────────────────────────────────────────────────────────────────┐
│                        Python 上位机整体架构                             │
│                                                                         │
│  ┌──────────┐    UDP:30300    ┌──────────────┐    信号槽    ┌─────────┐ │
│  │ EEG硬件  │ ──────────────→ │ UdpEegReceiver│ ──────────→ │  Page9  │ │
│  │(ESP32)   │   47B/通道/包   │  (QObject)    │             │ 实时波形│ │
│  └──────────┘                 └──────┬───────┘             └─────────┘ │
│                                      │ 信号槽                         │
│                                      ├──────────→ ┌─────────┐        │
│                                      │            │ Page12  │        │
│                                      │            │ 实时推理│        │
│                                      │            └─────────┘        │
│                                      │ 信号槽                         │
│                                      ├──────────→ ┌─────────┐        │
│                                      │            │ Page13  │        │
│                                      │            │ 实验采集│        │
│                                      │            └─────────┘        │
│                                      │ 信号槽(QueuedConnection)       │
│                                      └──────────→ ┌──────────────┐   │
│                                                   │ DataManager   │   │
│                                                   │ (独立QThread) │   │
│                                                   │ CSV/JSON落盘  │   │
│                                                   └──────────────┘   │
│                                                                         │
│  ┌──────────┐    UDP:30301    ┌──────────────┐                         │
│  │ Unity AR │ ──────────────→ │ UdpImuReceiver│ ──→ Page13 IMU波形    │
│  │(IMU数据) │   二进制IMU包   │  (QObject)    │ ──→ DataManager落盘   │
│  └──────────┘                 └──────────────┘                         │
│                                                                         │
│  ┌──────────┐    UDP:50500    ┌──────────────────────┐                 │
│  │ Unity AR │ ──────────────→ │ UnityRobotBridge     │ ← Page13使用    │
│  │(心跳)    │ ←────────────── │ UDP:40400 发送指令   │                 │
│  └──────────┘   UDP:40400     │ UDP:31001 机器人控制 │                 │
│                 发送配置/指令   └──────────────────────┘                 │
└─────────────────────────────────────────────────────────────────────────┘
```

### 1.2 核心通信协议

| 通道 | 端口 | 方向 | 格式 | 说明 |
|------|------|------|------|------|
| EEG数据 | 30300 | ESP32→PC | 二进制(47B/通道) | 帧头0xADAD，3字节有符号EEG采样，8字节uint64时间戳(μs) |
| IMU数据 | 30301 | Unity→PC | 二进制(可变长) | 帧头0xAEAE，CRC-8校验，含acc/gyr/gnt各3轴 |
| Unity心跳 | 50500 | Unity→PC | JSON | `{"type":"hello","client_id":"..."}` |
| Unity指令 | 40400 | PC→Unity | JSON | config/command/experiment_control |
| 机器人控制 | 31001 | PC→广播 | JSON | `{"type":"robot","action":"start/stop"}` |

### 1.3 EEG数据包格式（47字节/通道）

```
偏移  长度  字段         说明
0     2    帧头         0xAD 0xAD
2     3    (保留)       
5     1    通道号        channel (0-N)
6     2    数据长度      大端uint16，字节数 = 采样点数 × 3
8     N×3  EEG采样数据   每个采样点3字节有符号整数(大端)
                        转换: raw_value / 1000.0 → 微伏(μV)
38    8    硬件时间戳    大端uint64，单位：微秒(μs)
                        转换: raw / 1000000.0 → 秒(s)
46    1    (校验/保留)
```

### 1.4 IMU数据包格式（变长）

```
偏移  长度     字段         说明
0     2       帧头         0xAE 0xAE
2     2       包序号       大端uint16
4     1       IMU条数      count (N)
5     1       Mark         事件标记
6     8       Unity时间    大端double (秒)
14    N×48    IMU数据      每条48字节:
              +0(8B): hw_ts  大端uint64
              +8(40B): 10个大端float = acc[3]+gyr[3]+gnt[3]+reserved
14+N×48  1    CRC-8       多项式0xD5，覆盖前面所有字节
```

---

## 二、三个移植模块的详细分析

### 2.1 Page9：实时EEG波形可视化

**源文件**: `page9.py` (1342行)

**功能概要**：
- 8通道EEG实时波形显示（2×4网格布局）
- 通道选择开关（复选框控制）
- 时间窗口/Y轴范围/刷新率可配置
- UDP连接控制（启动/停止）
- 数据录制控制（开始/停止录制）
- 配置管理（JSON文件读写）
- CSV数据导出

**关键组件**：

#### ChannelPlotWidget（单通道波形组件）

| 特性 | Python实现 | C++移植要点 |
|------|-----------|------------|
| 数据缓冲 | `collections.deque` (无maxlen手动管理) | `std::vector<float>` + 环形索引 或 `boost::circular_buffer` |
| 绘图引擎 | pyqtgraph `PlotWidget` | QCustomPlot 或 Qt Charts |
| 更新策略 | 每50个样本更新一次(~20Hz)，前100样本每10个更新 | QTimer驱动的定时刷新，逻辑相同 |
| 降采样 | numpy `np.linspace` 均匀采样到2000点 | 手动实现等间距采样，或直接使用OpenGL渲染 |
| 时间轴 | 硬件时间戳→相对时间→滑动窗口显示 | 相同逻辑，QDateTime或double秒数 |
| Y轴锁定 | `enableAutoRange(false)` + `setLimits` | QCustomPlot: `setRangeLock` |

**时间戳处理逻辑**（必须精确复刻）：
```
1. 第一个包到达时记录 time_base = timestamp（硬件时间戳或系统时间）
2. 之后所有时间转为相对时间: relative_time = timestamp - time_base
3. 显示窗口: [latest_time - window_size, latest_time]
4. 映射到显示坐标: display_time = absolute_time - display_start_time
5. 裁剪: 只显示 display_time ∈ [0, window_size] 的数据
```

**数据包处理流程**（`update_data`方法）：
```
1. 遍历packets列表
2. 按通道分组
3. 对每个packet:
   - base_timestamp = hardware_timestamp（如果有效）或 system_timestamp
   - num_samples = len(packet.data)
   - sample_interval = 0.001s (假设1000Hz)
   - first_sample_time = base_timestamp - (num_samples-1) * interval
   - 为每个采样点计算: timestamp = first_sample_time + i * interval
   - 调用 ChannelPlotWidget.update_data(timestamp, value)
```

**UI布局**：
```
┌──────────────────────────────────────────────────┐
│          实时EEG波形显示与系统配置 (标题)          │
├────────────────────────────────┬─────────────────┤
│  ┌──────────────────────────┐ │ 控制面板 (ScrollArea)│
│  │ 通道选择: □CH0..□CH7     │ │ ┌─ UDP数据接收 ─┐  │
│  ├──────────────────────────┤ │ │ 状态/同步/端口 │  │
│  │ ┌────┐ ┌────┐ ┌────┐ ┌─┤ │ │ [启动] [停止]  │  │
│  │ │CH0 │ │CH1 │ │CH2 │ │ │ ├─┤ └──────────────┘  │
│  │ └────┘ └────┘ └────┘ │ │ │ ┌─ 数据存储 ──┐  │
│  │ ┌────┐ ┌────┐ ┌────┐ │ │ │ │ [开始] [停止] │  │
│  │ │CH4 │ │CH5 │ │CH6 │ │ │ │ │ 路径: ...     │  │
│  │ └────┘ └────┘ └────┘ │ │ │ └──────────────┘  │
│  │         (ScrollArea)  │ │ ┌─ 显示设置 ──┐  │
│  └──────────────────────────┘ │ │ 窗口/刷新率  │  │
│                                │ │ Y轴范围      │  │
│                                │ └──────────────┘  │
│                                │ [保存配置] [清空]  │
├────────────────────────────────┴─────────────────┤
│ 状态日志 (QTextEdit, 最大3-4行, 可滚动)            │
└──────────────────────────────────────────────────┘
```

**Python依赖及C++替代**：

| Python库 | 用途 | C++替代方案 |
|----------|------|------------|
| PyQt6 | GUI框架 | Qt6 (Widgets模块) |
| pyqtgraph | 高性能绘图 | **QCustomPlot** (推荐) 或 Qt Charts |
| numpy | 数组操作/降采样 | Eigen3 或 手动数组操作 |
| collections.deque | 环形缓冲区 | `std::vector` + 手动管理 或 `boost::circular_buffer` |
| json | 配置文件 | Qt的 `QJsonDocument` / `QJsonObject` |
| csv | 数据导出 | 手动写CSV或Qt `QTextStream` |

---

### 2.2 Page12：实时SSVEP推理

**源文件**: `page12.py` (839行)

**功能概要**：
- 实时EEG数据缓冲（6通道×2秒环形缓冲区）
- CCA（典型相关分析）SSVEP频率识别
- 推理结果通过UDP发送给Unity AR和机器人
- 6通道实时波形监控
- 频率参数动态配置
- 客户端管理（Unity心跳监听）
- 冷却/热身/连续确认机制

**关键组件**：

#### OptimizedChannelPlot（高性能波形组件，page12本地定义，被page13复用）

| 特性 | Python实现 | C++移植要点 |
|------|-----------|------------|
| 缓冲区 | 预分配numpy数组 (float32) | `std::vector<float>` 预分配 |
| 数据插入 | `np.roll` 左移 + 尾部填充 | `std::memmove` 或手动环形索引 |
| 渲染 | QTimer 20FPS，`setData` 更新 | QTimer 20FPS，批量更新曲线 |
| 时间轴 | 固定相对时间(0-5s)，波形左移 | 相同逻辑 |
| 降采样 | pyqtgraph 内置 `peak` 模式 | QCustomPlot 自适应降采样 |

#### AsyncSSVEPAnalyzer（SSVEP分析器）

**核心算法流程**：
```
1. 预处理: Butterworth带通滤波 6-50Hz (scipy.signal.butter + filtfilt)
2. 对每个目标频率:
   a. 获取预计算的参考信号 (基频+2次+3次谐波的正弦/余弦)
   b. CCA: fit(X=EEG数据, Y=参考信号) → 计算第一典型相关系数
   c. 计算SNR: 窄带滤波后能量 / 总能量
3. 综合评分: CCA相关系数 × (0.7 + 0.3 × min(SNR×10, 1.0))
4. 连续确认: 连续2次识别到同一频率才触发
5. 阈值判定: 综合评分 > 0.59 且 已确认 → 发送指令
```

**CCA算法实现**：
- 使用 `sklearn.cross_decomposition.CCA`
- n_components=1
- 输入: X = (n_samples, n_channels) EEG数据转置
- 输入: Y = (n_samples, 2×H) 参考信号 (H=谐波数, 最多3次)
- 输出: 第一典型变量的相关系数

**Python依赖及C++替代**：

| Python库 | 用途 | C++替代方案 |
|----------|------|------------|
| sklearn.CCA | 典型相关分析 | **Eigen3 手动实现CCA** (SVD分解) |
| scipy.signal | Butterworth滤波 | **自定义IIR滤波器** (系数预计算) |
| numpy | 矩阵运算 | **Eigen3** |

**CCA的C++实现要点**：
```cpp
// CCA算法核心 (需用Eigen3实现)
// 1. 对X和Y分别中心化
// 2. 计算 S = X^T * Y / (n-1)
// 3. 对S做SVD分解
// 4. 第一典型相关系数 = SVD的第一个奇异值
// 5. 典型变量 = SVD的左/右奇异向量

// Eigen3实现:
#include <Eigen/Dense>
Eigen::JacobiSVD<Eigen::MatrixXd> svd(
    X_centered.transpose() * Y_centered / (n-1),
    Eigen::ComputeThinU | Eigen::ComputeThinV
);
double corr = svd.singularValues()(0);
```

**IIR滤波器的C++实现**：
```cpp
// Butterworth滤波器系数可从Python预计算，硬编码到C++中
// 或使用第三方IIR滤波库
// 关键参数: 采样率1000Hz, 带通6-50Hz, 4阶
// 窄带滤波: 中心频率±1.5Hz, 4阶

struct IIRFilter {
    std::vector<double> b, a;  // 分子/分母系数
    std::vector<double> z;     // 状态(延迟线)
    
    double process(double x);
    std::vector<double> filtfilt(const std::vector<double>& input);
};
```

#### SSVEPInferenceWorker（后台推理工作线程）

**线程模型**：
```
┌─ 主线程(UI) ──────────────────────────────────────────┐
│  Page12Widget                                          │
│    ↑ update_result() / update_waveforms()               │
│    │ (Qt信号槽, 跨线程自动QueuedConnection)              │
├─ QThread(worker_thread) ──────────────────────────────┤
│  SSVEPInferenceWorker (QObject, moveToThread)           │
│    • start_worker() / stop_worker()                     │
│    • process_packet(): 接收EEG数据入队列                 │
│    • processing_loop(): 推理循环 (独立子线程)             │
│    • unity_listener(): 心跳监听 (独立子线程)              │
└────────────────────────────────────────────────────────┘
```

**推理循环状态机** (`processing_loop`)：
```
循环每 0.2s (STRIDE_SECONDS) 执行一次:
  1. 清理超时客户端
  2. 检查是否在冷却/热身期:
     - 冷却: trigger_time + 2s > now → 清空队列+缓冲区, continue
     - 热身: warmup_end_time > now → 同上, continue
  3. 正常工作期:
     - 从data_queue取出所有packet，更新numpy_buffer
     - 每0.2s执行推理:
       a. 检查沉默时间 > 6s → 强制发"none"
       b. 检查RMS < 1e-6 → 跳过
       c. 执行CCA推理
       d. 置信度>0.59 且 连续确认 → 发送指令
       e. 触发后: 清空缓冲区+队列, 重置确认计数
```

**UI布局**：
```
┌─────────────────────────────────────────────────────────┐
│ PC端实时SSVEP推理 (AR/Robot联动)     ● 系统运行中/停止   │
├──────────────────────────────┬──────────────────────────┤
│  实时脑电波形 (前6通道)       │  推理结果: [Forward]      │
│  ┌────┐ ┌────┐              │  置信度: ████████░░ 82%   │
│  │CH0 │ │CH1 │              │  ─────────────────────    │
│  └────┘ └────┘              │  连接状态:                │
│  ┌────┐ ┌────┐              │    AR客户端: 1            │
│  │CH2 │ │CH3 │              │    Robot端口: 31001       │
│  └────┘ └────┘              │  ─────────────────────    │
│  ┌────┐ ┌────┐              │  目标频率配置:            │
│  │CH4 │ │CH5 │              │    Left: [8.0] Hz        │
│  └────┘ └────┘              │    Right: [9.0] Hz       │
│                              │    Forward: [10.0] Hz    │
│                              │    Back: [11.0] Hz       │
│                              │    [应用频率配置]         │
│                              │  ─────────────────────    │
│                              │  系统日志:                │
│                              │    [14:30] Forward 0.85   │
│                              │  ─────────────────────    │
│                              │  [启动推理系统]           │
└──────────────────────────────┴──────────────────────────┘
```

---

### 2.3 Page13：多设备协同实验数据采集控制

**源文件**: `page13.py` (1444行) + `imu_receiver.py` (252行)

**功能概要**：
- AR-机器人联合SSVEP实验全流程控制
- 实验状态机 (IDLE→READY→CUE→STIM→READY→...→FINISHED)
- UDP通信桥 (Unity心跳监听 + 指令发送 + 机器人控制)
- EEG 6通道 + IMU 9通道实时波形显示（Tab切换）
- 事件标记系统（精确到毫秒级）
- 数据录制管理（自动通过DataManager落盘）
- 被试信息管理和数据路径配置
- 目标频率/相位/Trial数可配置
- 键盘快捷键（空格=开始下一个Trial）

**关键组件**：

#### UnityRobotBridge（UDP通信桥）

**设计特点**（与page12的SSVEPInferenceWorker不同，是独立重构版本）：
1. **监听/发送socket分离**: 避免timeout影响发送性能
2. **独立发送线程**: 队列异步发送，UI零阻塞
3. **广播+单播双保险**: 127.0.0.1 + 255.255.255.255 + 已注册客户端单播
4. **消息序列号**: 方便联调追踪丢包
5. **持续广播发现包**: 每秒广播discovery，无论谁先启动都能发现

**线程模型**：
```
┌─ 主线程(UI) ─────────────────────────────────────────────────┐
│  Page13Widget                                                 │
│    通过调用 bridge.send_xxx() 将消息入队 (非阻塞)              │
│    ↑ 信号: unity_status_changed / log_message                  │
├─ Bridge-Listen 线程 ─────────────────────────────────────────┤
│  _listen_loop():                                              │
│    sock_listen.recvfrom(1024) → 解析hello → 更新clients表     │
│    超时清理: 10秒无心跳则移除客户端                              │
├─ Bridge-Send 线程 ───────────────────────────────────────────┤
│  _send_loop():                                                │
│    send_queue.get(timeout=0.1) → sock_send.sendto()           │
│    None为结束标记                                              │
├─ Bridge-Broadcast 线程 ──────────────────────────────────────┤
│  _broadcast_loop():                                           │
│    每秒发送 discovery 包到 broadcast:40400 + 127.0.0.1:40400   │
└───────────────────────────────────────────────────────────────┘
```

**对外API** (全部非阻塞，入队即返回)：
```python
send_config_to_all(target_configs)    # 发送频率配置
send_experiment_command(action, target_idx, duration)  # cue/stim/rest/stop_all
send_feedback_command(action)          # 兼容BCIClient的command
send_robot_command(action, speed)      # 机器人控制(广播+回环)
```

#### 实验状态机

```
                    ┌──────────┐
                    │  IDLE    │ ← 初始状态 / 停止实验
                    └────┬─────┘
                         │ 点击"开始实验"
                    ┌────▼─────┐
                    │  READY   │ ← 等待操作员触发
                    └────┬─────┘
                         │ 点击"开始下一个Trial" / 按空格
                    ┌────▼─────┐
                    │   CUE    │ cue_duration (默认2s)
                    │          │ Unity显示目标提示，不闪烁
                    │          │ 操作员同步按平板前进键
                    └────┬─────┘
                         │ cue_timer到期，自动
                    ┌────▼─────┐
                    │   STIM   │ stim_duration (默认5s)
                    │          │ Unity SSVEP闪烁
                    │          │ 机器人已开始移动
                    └────┬─────┘
                         │ stim_timer到期，自动
                    ┌────▼─────┐
                    │  READY   │ 等待操作员触发下一个Trial
                    └────┬─────┘
                         │ 所有Trial完成
                    ┌────▼─────┐
                    │ FINISHED │ 发送stop_all，停止录制
                    └──────────┘
```

**事件标记时间线（per trial）**：
```
T0: trial_N_cue           (操作员按空格/点击)
T0 + cue_duration:
    trial_N_stim          (自动触发)
    trial_N_robot_start_moving  (估算标记)
T0 + cue_duration + stim_duration:
    trial_N_stim_end      (自动触发)
```

#### IMU数据处理

**IMU数据映射到9个显示通道**：
```
CH0=AccX  CH1=AccY  CH2=AccZ
CH3=GyrX  CH4=GyrY  CH5=GyrZ
CH6=GntX  CH7=GntY  CH8=GntZ
```

**IMU时间同步机制**：
1. 第一个包建立 sync_offset = PC系统时间 - Unity时间
2. 每个 packet 的 system_ts = unity_ts + sync_offset
3. 检测 Unity 时间大幅回退(>60s) → 判定为AR设备重启 → 重置同步
4. 每次开始新录制时调用 `reset_sync()` 重新校准

**UI布局**：
```
┌────────────────────────────────────┬─────────────────────────┐
│ ┌────────────────────────────────┐ │ 实验状态               │
│ │ [EEG] [IMU]  ← Tab切换        │ │  Trial: 3/80           │
│ │ ┌────┐ ┌────┐ ┌────┐          │ │  Phase: STIM           │
│ │ │CH0 │ │CH1 │ │CH2 │  (EEG)   │ │  ⚡请同步按平板前进键   │
│ │ └────┘ └────┘ └────┘          │ │  目标: Forward         │
│ │ ┌────┐ ┌────┐ ┌────┐          │ │  频率: 8.0Hz           │
│ │ │CH3 │ │CH4 │ │CH5 │          │ ├─────────────────────────┤
│ │ └────┘ └────┘ └────┘          │ │ [▶ 开始实验]           │
│ │                                │ │ [▶ 开始下一个Trial]     │
│ │ (或 IMU 9通道 3×3 网格)        │ │ [⏹ 停止实验]           │
│ └────────────────────────────────┘ │ [🤖启动][🛑停止]        │
│ ┌────────────────────────────────┐ ├─────────────────────────┤
│ │ 系统日志                       │ │ 连接状态               │
│ │ [14:30] Trial 3 STIM...        │ │  EEG: ● 在线           │
│ └────────────────────────────────┘ │  AR: ● 在线 (1)         │
│                                    │  Robot: 模拟            │
│                                    ├─────────────────────────┤
│                                    │ 网络调试/被试信息       │
│                                    │ 实验参数(秒)            │
│                                    │ 目标配置(表格)          │
│                                    │ [发送频率配置]          │
└────────────────────────────────────┴─────────────────────────┘
```

---

## 三、C++移植方案

### 3.1 推荐技术栈

| 层面 | 技术 | 理由 |
|------|------|------|
| GUI框架 | **Qt 6.6+** (Widgets) | 与PyQt6 API高度对应，移植成本最低 |
| 绘图引擎 | **QCustomPlot 2.x** | 轻量、高性能、API直观、支持实时曲线、无需OpenGL |
| 数学运算 | **Eigen3** | CCA算法所需的矩阵分解(SVD)、向量运算 |
| JSON处理 | Qt内置 `QJsonDocument` | 跨平台、与Qt信号槽无缝集成 |
| 网络 | Qt `QUdpSocket` / `QTcpSocket` | 非阻塞IO、信号槽驱动、跨平台 |
| 线程 | Qt `QThread` + `QObject::moveToThread` | 与Python的QThread用法完全对应 |
| 构建系统 | **CMake 3.20+** | 跨平台、管理第三方依赖方便 |

### 3.2 C++项目目录结构

```
CppQtApp/
├── CMakeLists.txt
├── src/
│   ├── main.cpp                    # 程序入口
│   ├── MainWindow.h/cpp            # 主窗口 (对应main.py的Ui_MainWindow)
│   │
│   ├── receivers/                  # 数据接收层
│   │   ├── EegDataPacket.h         # EEG数据包结构体
│   │   ├── UdpEegReceiver.h/cpp    # EEG UDP接收器 (对应udp_receiver.py)
│   │   └── UdpImuReceiver.h/cpp    # IMU UDP接收器 (对应imu_receiver.py)
│   │
│   ├── data/                       # 数据管理层
│   │   ├── DataManager.h/cpp       # 数据管理器 (对应data_manager.py)
│   │   └── ExperimentConfig.h      # 实验配置结构体
│   │
│   ├── widgets/                    # UI组件
│   │   ├── ChannelPlotWidget.h/cpp # 单通道波形 (对应page9.py的ChannelPlotWidget)
│   │   ├── OptimizedChannelPlot.h/cpp  # 高性能波形 (对应page12.py的OptimizedChannelPlot)
│   │   └── WaveformGrid.h/cpp      # 多通道波形网格容器
│   │
│   ├── pages/                      # 页面模块
│   │   ├── Page9Widget.h/cpp       # 实时波形可视化页面
│   │   ├── Page12Widget.h/cpp      # 实时SSVEP推理页面
│   │   └── Page13Widget.h/cpp      # 多设备协同实验页面
│   │
│   ├── algorithm/                  # 算法模块
│   │   ├── SSVEPAnalyzer.h/cpp     # CCA + SSVEP分析 (对应AsyncSSVEPAnalyzer)
│   │   ├── CCA.h/cpp               # 典型相关分析实现
│   │   └── IIRFilter.h/cpp         # Butterworth IIR滤波器
│   │
│   ├── network/                    # 网络通信
│   │   └── UnityRobotBridge.h/cpp  # Unity/机器人通信桥
│   │
│   └── utils/                      # 工具
│       ├── ConfigManager.h/cpp     # 配置管理 (JSON读写)
│       ├── CsvWriter.h/cpp         # CSV数据写入
│       └── RingBuffer.h            # 线程安全环形缓冲区模板
│
├── config/
│   └── app_config.json             # 配置文件 (格式与Python版完全相同)
├── resources/                      # 图标等资源
│   └── icons/
└── third_party/
    ├── qcustomplot/                 # QCustomPlot源码
    └── eigen/                       # Eigen3头文件
```

### 3.3 核心数据结构定义

```cpp
// ========== EegDataPacket.h ==========
#pragma once
#include <cstdint>
#include <vector>

struct EegDataPacket {
    double hardware_timestamp;  // 秒 (原始μs / 1000000.0)
    double system_timestamp;    // 系统时间
    std::vector<float> data;    // 采样数据 (μV)
    int channel = 0;            // 通道号
    uint32_t packet_id = 0;     // 包序号
};

// ========== ExperimentConfig.h ==========
#pragma once
#include <QString>
#include <QMap>
#include <QVariant>

struct ExperimentConfig {
    QString participant_name;
    QString experiment_type;
    double start_time = 0.0;
    double end_time = 0.0;
    QMap<QString, QVariant> parameters;
};

// ========== IMU数据结构 ==========
struct ImuDataPacket {
    double unity_ts;      // Unity时间戳(秒)
    double system_ts;     // PC系统时间(秒)
    uint64_t hw_ts;       // 硬件时间戳(μs)
    float acc[3];         // 加速度 x,y,z
    float gyr[3];         // 陀螺仪 x,y,z
    float gnt[3];         // 地磁计 x,y,z
    uint8_t mark;         // 事件标记
    uint16_t seq;         // 包序号
};

// ========== 目标配置 (Page13) ==========
struct TargetConfig {
    QString label;    // "Forward", "Left", "Right", "Back"
    double freq;      // Hz
    double phase;     // 0.0 ~ 1.0
    int trials;       // 试验次数
};
```

### 3.4 信号槽映射表

Python信号槽 → C++信号槽的对应关系：

| Python | C++ |
|--------|-----|
| `pyqtSignal(EegDataPacket)` | `Q_SIGNAL void dataReceived(const EegDataPacket& packet)` |
| `pyqtSignal(str, float)` | `Q_SIGNAL void inferenceResult(const QString& action, float confidence)` |
| `pyqtSignal(str)` | `Q_SIGNAL void logMessage(const QString& msg)` |
| `pyqtSlot(EegDataPacket)` | `Q_SLOT void processData(const EegDataPacket& packet)` |
| `connect(a.sig, b.slot)` | `connect(a, &A::sig, b, &B::slot)` |
| `QueuedConnection` (跨线程) | `Qt::QueuedConnection` (语法相同) |

### 3.5 移植优先级和依赖关系

```
第一阶段: 基础设施 (可并行)
├── EegDataPacket 数据结构
├── RingBuffer 环形缓冲区
├── IIRFilter 滤波器
├── ConfigManager 配置管理
└── CsvWriter CSV写入

第二阶段: 数据接收层 (依赖第一阶段)
├── UdpEegReceiver (EEG接收+解析)
└── UdpImuReceiver (IMU接收+解析+CRC校验)

第三阶段: 数据管理层 (依赖第二阶段)
└── DataManager (录制控制+数据落盘+事件标记)

第四阶段: UI组件 (依赖第一阶段)
├── ChannelPlotWidget (基础波形组件)
├── OptimizedChannelPlot (高性能波形组件)
└── WaveformGrid (多通道网格)

第五阶段: 页面 (依赖第三、四阶段)
├── Page9Widget  (波形可视化 → 最简单，先移植)
├── Page13Widget (实验采集 → 依赖UnityRobotBridge)
└── Page12Widget (实时推理 → 依赖CCA算法)

第六阶段: 高级功能 (依赖第五阶段)
├── CCA算法实现 (Eigen3)
├── SSVEPAnalyzer
└── MainWindow集成

可选:
└── UnityRobotBridge (Page13的通信桥，可单独测试)
```

### 3.6 各模块移植详细指引

#### 3.6.1 UdpEegReceiver 移植要点

```cpp
class UdpEegReceiver : public QObject {
    Q_OBJECT
public:
    explicit UdpEegReceiver(QObject* parent = nullptr);

    void start(const QString& host = "0.0.0.0", uint16_t port = 30300);
    void stop();
    void updateConnectionSettings(const QString& host, uint16_t port);

signals:
    void dataReceived(const EegDataPacket& packet);
    void statusChanged(const QString& status, int packetCount, const QString& channelInfo);
    void errorOccurred(const QString& errorMsg);
    void syncEstablished(double offset);

private slots:
    void onReadyRead();  // QUdpSocket::readyRead → 读取+解析

private:
    QUdpSocket* m_socket;
    QThread* m_receiveThread;  // 可选：用QThread或直接在主线程(QUdpSocket异步)

    // 解析
    std::vector<EegDataPacket> parseEegPacket(const QByteArray& data, double systemTs);
    EegDataPacket parseSingleChannelFrame(const QByteArray& frame, double systemTs);

    // 同步
    double m_syncOffset = 0.0;
    bool m_synced = false;
    int m_packetCount = 0;
    QSet<int> m_activeChannels;
};
```

**关键移植注意事项**：
1. `QUdpSocket` 在主线程使用时，`readyRead` 信号自动异步触发，无需额外线程
2. 如果接收速率过高导致UI卡顿，可将socket移到QThread中
3. 帧头检测: `data[0] == 0xAD && data[1] == 0xAD`
4. 3字节有符号整数解析需注意符号扩展
5. 时间戳: `qFromBigEndian<quint64>(data.mid(38, 8))` → 除以1000000.0

#### 3.6.2 UdpImuReceiver 移植要点

```cpp
class UdpImuReceiver : public QObject {
    Q_OBJECT
public:
    explicit UdpImuReceiver(QObject* parent = nullptr);
    void start(const QString& host = "0.0.0.0", uint16_t port = 30301);
    void stop();
    void resetSync();

signals:
    void imuDataReceived(const QList<ImuDataPacket>& packets);  // 注意: 批量
    void statusChanged(const QString& status, int packetCount);
    void errorOccurred(const QString& errorMsg);

private:
    QUdpSocket* m_socket;
    uint8_t m_crcTable[256];  // CRC-8查表

    void initCrcTable();
    uint8_t calcCrc(const QByteArray& data, int length);
    QList<ImuDataPacket> parseImuPacket(const QByteArray& data);

    // 时间同步
    double m_syncOffset = 0.0;
    bool m_synced = false;
    double m_lastUnityTs = 0.0;
    static constexpr double SYNC_RESET_THRESHOLD = 60.0;
};
```

#### 3.6.3 ChannelPlotWidget 移植要点 (QCustomPlot)

```cpp
class ChannelPlotWidget : public QWidget {
    Q_OBJECT
public:
    explicit ChannelPlotWidget(int channelNum, QWidget* parent = nullptr);

    void updateData(double timestamp, float dataValue);
    void setTimeWindow(double seconds);
    void setYRange(double min, double max);
    void clearData();
    void setEnabled(bool enabled);

private:
    QCustomPlot* m_plot;
    QCPGraph* m_curve;

    // 数据缓冲 (替代deque)
    std::vector<double> m_timeBuffer;
    std::vector<float> m_dataBuffer;
    int m_bufferMaxSize = 10000;

    // 时间基准
    bool m_timeOffsetInit = false;
    double m_timeBase = 0.0;
    double m_lastValidTimestamp = 0.0;
    double m_estimatedSampleRate = 100.0;
    int m_sampleCount = 0;

    // 显示参数
    double m_timeWindow = 10.0;
    int m_updateInterval = 50;  // 每50个样本更新一次

    QTimer* m_renderTimer;  // 可选：定时刷新代替逐点刷新
};
```

**QCustomPlot 性能优化**：
```cpp
// 1. 禁用抗锯齿
m_curve->setAntialiased(false);
m_curve->setAntialiasedFill(false);

// 2. 批量设置数据 (不要逐点addData)
m_curve->setData(timeVector, dataVector);

// 3. 减少replot频率
// 使用QTimer，20-30Hz刷新
QTimer* timer = new QTimer(this);
connect(timer, &QTimer::timeout, this, [this]() {
    m_plot->replot(QCustomPlot::rpRefreshHint);
});
timer->start(33);  // ~30 FPS

// 4. 降采样: 只传递2000个点到QCustomPlot
// 在C++中手动实现等间距采样
```

#### 3.6.4 SSVEPAnalyzer + CCA 移植要点

```cpp
// ========== CCA.h ==========
#include <Eigen/Dense>

class CCA {
public:
    CCA(int nComponents = 1);
    void fit(const Eigen::MatrixXd& X, const Eigen::MatrixXd& Y);
    std::pair<Eigen::MatrixXd, Eigen::MatrixXd> transform(const Eigen::MatrixXd& X, const Eigen::MatrixXd& Y);

    double getCorrelation() const { return m_correlation; }

private:
    int m_nComponents;
    Eigen::MatrixXd m_xWeights, m_yWeights;
    double m_correlation = 0.0;
};

// ========== IIRFilter.h ==========
class IIRFilter {
public:
    IIRFilter(const std::vector<double>& b, const std::vector<double>& a);

    // 单通道滤波
    std::vector<double> filter(const std::vector<double>& input);

    // 零相位滤波 (对应scipy filtfilt)
    static std::vector<double> filtfilt(
        const std::vector<double>& b,
        const std::vector<double>& a,
        const std::vector<double>& input
    );

private:
    std::vector<double> m_b, m_a;
    std::vector<double> m_z;  // 状态

    double processOneSample(double x);
};

// ========== SSVEPAnalyzer.h ==========
class SSVEPAnalyzer {
public:
    SSVEPAnalyzer(const std::vector<double>& targetFreqs, double fs, int nSamples = 2000);

    struct Result {
        int bestIndex;
        double score;
        bool confirmed;
    };

    Result predict(const Eigen::MatrixXf& bufferData);
    void updateFreqs(const std::vector<double>& newFreqs);
    void resetConfirm();

private:
    std::vector<double> m_freqs;
    double m_fs;
    int m_nSamples;
    CCA m_cca;

    // 滤波器
    std::vector<double> m_b_bp, m_a_bp;  // 带通 6-50Hz
    std::map<double, std::pair<std::vector<double>, std::vector<double>>> m_narrowFilters;

    // 参考信号缓存
    std::map<double, Eigen::MatrixXd> m_refCache;

    // 连续确认
    int m_confirmCount = 0;
    int m_lastDetected = -1;
    static constexpr int CONFIRM_THRESHOLD = 2;

    void buildReferenceCache();
    Eigen::MatrixXd getReferenceSignal(double freq);
    double computeSNR(const Eigen::MatrixXf& data, double freq);
};
```

**CCA的Eigen3实现**：
```cpp
void CCA::fit(const Eigen::MatrixXd& X, const Eigen::MatrixXd& Y) {
    // 1. 中心化
    Eigen::MatrixXd Xc = X.rowwise() - X.colwise().mean();
    Eigen::MatrixXd Yc = Y.rowwise() - Y.colwise().mean();

    // 2. 白化 (可选但推荐，提高数值稳定性)
    // ...

    // 3. 计算交叉协方差矩阵
    Eigen::MatrixXd Cxy = (Xc.transpose() * Yc) / (X.rows() - 1);

    // 4. SVD
    Eigen::JacobiSVD<Eigen::MatrixXd> svd(Cxy,
        Eigen::ComputeThinU | Eigen::ComputeThinV);

    m_correlation = svd.singularValues()(0);
    m_xWeights = svd.matrixU().col(0);
    m_yWeights = svd.matrixV().col(0);
}
```

**滤波器系数预计算**（可从Python导出）：
```python
# 在Python中运行，将系数导出为C++数组
from scipy.signal import butter
b_bp, a_bp = butter(4, [6.0/500, 50.0/500], btype='band')
print(f"const double b_bp[] = {{{', '.join(f'{x:.18e}' for x in b_bp)}}};")
print(f"const double a_bp[] = {{{', '.join(f'{x:.18e}' for x in a_bp)}}};")
```

#### 3.6.5 DataManager 移植要点

```cpp
class DataManager : public QObject {
    Q_OBJECT
public:
    explicit DataManager(QObject* parent = nullptr);

public slots:
    bool startRecording(const QString& directory, const QString& filenamePrefix);
    bool stopRecording();
    void writeDataPacket(const EegDataPacket& packet);
    void writeImuBatch(const QList<ImuDataPacket>& packets);
    void handleEventMarker(const QString& markerName, const QVariantMap& metadata);
    void updateExperimentContext(const QVariantMap& context);
    void setSyncOffset(double offset);

signals:
    void recordingStarted(const QString& filepath);
    void recordingStopped();
    void errorOccurred(const QString& errorMsg);
    void eventMarked(const QString& eventName);

private:
    bool m_isRecording = false;
    QString m_baseFilepath;

    // CSV文件管理 (每通道一个)
    QMap<int, QFile*> m_csvFiles;
    QMap<int, QTextStream*> m_csvWriters;

    // IMU文件
    QFile* m_imuFile = nullptr;
    QTextStream* m_imuWriter = nullptr;

    // 事件标记
    QMap<int, QStringList> m_pendingMarkers;
    QList<QVariantMap> m_eventsLog;

    // 实验上下文
    ExperimentConfig m_currentConfig;
    QString m_currentPage;
    QString m_currentPhase;
    int m_currentTrial = -1;

    QMutex m_lock;

    void createChannelFile(int channelId);
    void openImuFile();
    void closeImuFile();
};
```

**注意**: DataManager必须通过 `moveToThread` 在独立QThread中运行，与Python版完全一致。

#### 3.6.6 UnityRobotBridge 移植要点

```cpp
class UnityRobotBridge : public QObject {
    Q_OBJECT
public:
    explicit UnityRobotBridge(QObject* parent = nullptr);
    void start();
    void stop();

    // 非阻塞API (消息入队)
    void sendConfigToAll(const QList<TargetConfig>& configs);
    void sendExperimentCommand(const QString& action, int targetIdx = -1, double duration = 0.0);
    void sendFeedbackCommand(const QString& action);
    void sendRobotCommand(const QString& action, double speed = 0.0);

    int clientCount() const;
    int lastSeq() const;

signals:
    void unityStatusChanged(int clientCount, const QString& statusText);
    void logMessage(const QString& msg);

private:
    // Socket
    QUdpSocket* m_sockListen = nullptr;
    QUdpSocket* m_sockSend = nullptr;

    // 线程
    QThread* m_listenThread = nullptr;
    QThread* m_sendThread = nullptr;
    QThread* m_broadcastThread = nullptr;

    // 发送队列
    struct SendTask {
        QHostAddress addr;
        quint16 port;
        QByteArray payload;
        QString desc;
    };
    QQueue<SendTask> m_sendQueue;
    QMutex m_sendMutex;
    QWaitCondition m_sendCondition;

    // 客户端管理
    struct ClientInfo {
        QString ip;
        qint64 lastSeen;  // epoch ms
    };
    QMap<QString, ClientInfo> m_clients;
    mutable QMutex m_clientsMutex;

    // 序列号
    int m_seqCounter = 0;
    QMutex m_seqMutex;

    bool m_running = false;

    void listenLoop();
    void sendLoop();
    void broadcastLoop();
    void enqueue(const QHostAddress& addr, quint16 port, const QByteArray& payload, const QString& desc);
    QByteArray packJson(const QVariantMap& msg);
};
```

**QThread使用模式** (与Python moveToThread对应)：
```cpp
// 方法1: Worker-Thread模式 (推荐，与Python完全对应)
class BridgeWorker : public QObject {
    Q_OBJECT
public slots:
    void doListenLoop() { /* ... */ }
    void doSendLoop() { /* ... */ }
};

// 使用:
QThread* listenThread = new QThread;
BridgeWorker* listenWorker = new BridgeWorker;
listenWorker->moveToThread(listenThread);
connect(listenThread, &QThread::started, listenWorker, &BridgeWorker::doListenLoop);
connect(listenThread, &QThread::finished, listenWorker, &QObject::deleteLater);
listenThread->start();

// 方法2: 继承QThread重写run() (也可用，但不如方法1灵活)
class ListenThread : public QThread {
    void run() override { /* ... */ }
};
```

### 3.7 性能优化建议

1. **波形渲染**: 使用QCustomPlot的 `setAdaptiveSampling(true)` + 固定刷新率QTimer(30Hz)
2. **数据缓冲**: 使用预分配 `std::vector` + 环形索引，避免频繁内存分配
3. **EEG解析**: 直接操作QByteArray的原始字节，用 `qFromBigEndian` 解析大端数据
4. **CCA计算**: 预分配Eigen矩阵，避免每次推理时重新分配内存
5. **UDP接收**: QUdpSocket的 `readyRead` 信号驱动，天然异步非阻塞
6. **文件IO**: DataManager在独立QThread中运行，CSV写入使用 `QTextStream` 缓冲

### 3.8 关键移植陷阱警告

| 陷阱 | 说明 | 解决方案 |
|------|------|----------|
| **大端字节序** | EEG/IMU数据包均是大端 | 使用 `qFromBigEndian<T>()` 函数 |
| **3字节有符号整数** | EEG采样点是24位有符号 | 手动实现符号扩展，注意负数处理 |
| **Python的deque maxlen** | deque的maxlen自动裁剪 | C++中需手动管理vector大小 |
| **scipy.signal.filtfilt** | 零相位滤波(正反向滤波) | 需手动实现：正向filter→反转→正向filter→反转 |
| **numpy的roll** | 环形缓冲区左移 | 用 `std::memmove` + 手动填充尾部 |
| **PyQt信号多参数** | `pyqtSignal(str, int, str)` | C++中可用结构体或 `std::tuple` 传递 |
| **CRC-8查表** | IMU数据校验 | 直接从Python移植查表算法(多项式0xD5) |
| **UDP广播权限** | Windows/Linux需不同权限 | `QUdpSocket` 默认处理，但需 `setSocketOption(QAbstractSocket::BroadcastSocketOption)` |
| **QThread生命周期** | `moveToThread` 后对象属线程所有 | 确保 `connect(finished, deleteLater)` |
| **JSON时间戳精度** | Python的 `time.time()` 返回double | C++中用 `QDateTime::currentMSecsSinceEpoch() / 1000.0` |

### 3.9 测试策略

1. **单元测试**: 每个独立模块编写Qt Test
   - EegDataPacket解析: 用已知的47字节测试数据验证
   - ImuDataPacket解析 + CRC校验: 用已知IMU包验证
   - IIRFilter: 与scipy.signal输出对比
   - CCA: 与sklearn.CCA输出对比
   - 环形缓冲区: 边界条件测试

2. **集成测试**:
   - UDP回环测试: 本机发送模拟EEG数据包，验证接收解析
   - Python↔C++通信测试: Python发送数据包，C++接收验证
   - 通信桥测试: 模拟Unity心跳，验证客户端管理

3. **性能对比测试**:
   - 波形刷新率对比 (目标: ≥30 FPS无卡顿)
   - CCA推理延迟对比
   - CPU/内存占用对比

### 3.10 第三方库集成 (CMake)

```cmake
cmake_minimum_required(VERSION 3.20)
project(BciExperimentApp VERSION 1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(Qt6 REQUIRED COMPONENTS Core Widgets Network)
find_package(Eigen3 REQUIRED)

# QCustomPlot (单头文件+源文件)
set(QCUSTOMPLOT_DIR ${CMAKE_SOURCE_DIR}/third_party/qcustomplot)

add_executable(${PROJECT_NAME}
    src/main.cpp
    src/MainWindow.cpp
    # ... 所有源文件
    ${QCUSTOMPLOT_DIR}/qcustomplot.cpp
)

target_include_directories(${PROJECT_NAME} PRIVATE
    ${CMAKE_SOURCE_DIR}/src
    ${QCUSTOMPLOT_DIR}
)

target_link_libraries(${PROJECT_NAME} PRIVATE
    Qt6::Core
    Qt6::Widgets
    Qt6::Network
    Eigen3::Eigen
)

# Windows: 自动复制Qt DLL
if(WIN32)
    add_custom_command(TARGET ${PROJECT_NAME} POST_BUILD
        COMMAND ${CMAKE_COMMAND} -E copy_directory
        ${Qt6_DIR}/../../../bin $<TARGET_FILE_DIR:${PROJECT_NAME}>
    )
endif()
```

---

## 四、分阶段实施计划

### Phase 1: 基础框架 (3-5天)
- 搭建CMake项目 + Qt6 + QCustomPlot + Eigen3
- 实现核心数据结构 (EegDataPacket, ImuDataPacket, TargetConfig)
- 实现 RingBuffer 模板类
- 实现 ConfigManager (JSON读写，复用app_config.json)
- 实现MainWindow骨架 (QStackedWidget + 左侧导航栏)

### Phase 2: 数据接收层 (3-5天)
- 实现 UdpEegReceiver (EEG二进制解析，时间同步)
- 实现 UdpImuReceiver (IMU二进制解析，CRC-8校验，时间同步+重启检测)
- 编写UDP回环测试

### Phase 3: UI组件 + Page9 (5-7天)
- 实现 ChannelPlotWidget (QCustomPlot版本)
- 实现 Page9Widget (波形显示 + UDP控制 + 录制控制 + 配置面板)
- 实现 DataManager (CSV/JSON落盘)
- **里程碑**: Page9功能完整可用，可实时显示EEG波形

### Phase 4: Page13 实验采集 (5-7天)
- 实现 OptimizedChannelPlot (高性能版本)
- 实现 UnityRobotBridge (三线程: 监听/发送/广播)
- 实现 Page13Widget (状态机 + 目标配置 + 事件标记 + IMU波形)
- **里程碑**: Page13功能完整可用，可控制完整实验流程

### Phase 5: Page12 实时推理 (5-7天)
- 实现 IIRFilter (Butterworth + filtfilt)
- 实现 CCA (Eigen3 SVD)
- 实现 SSVEPAnalyzer (参考信号预计算 + SNR计算 + 连续确认)
- 实现 Page12Widget (推理循环 + 波形 + 结果显示 + 网络发送)
- **里程碑**: Page12功能完整可用，可实时SSVEP推理并发送指令

### Phase 6: 集成测试 + 优化 (3-5天)
- MainWindow集成三个页面
- 与Python版本并行运行，对比数据一致性
- 性能优化和bug修复

**总计估算**: 24-36天

---

## 五、附录

### A. Python→C++ API速查表

| Python | C++ Qt6 |
|--------|---------|
| `QWidget` | `QWidget` |
| `QVBoxLayout` | `QVBoxLayout` |
| `QLabel.setText()` | `label->setText()` |
| `QPushButton.clicked.connect()` | `connect(btn, &QPushButton::clicked, ...)` |
| `pyqtSignal(str)` | `Q_SIGNAL void signalName(const QString&)` |
| `pyqtSlot(str)` | `Q_SLOT void slotName(const QString&)` |
| `QTimer.singleShot(ms, lambda)` | `QTimer::singleShot(ms, obj, [obj]() { ... })` |
| `socket.socket(AF_INET, SOCK_DGRAM)` | `QUdpSocket` |
| `sock.bind((host, port))` | `sock->bind(QHostAddress(host), port)` |
| `sock.sendto(data, addr)` | `sock->writeDatagram(data, addr, port)` |
| `json.loads(data)` | `QJsonDocument::fromJson(data).toVariant().toMap()` |
| `json.dumps(msg)` | `QJsonDocument(QJsonObject::fromVariantMap(msg)).toJson()` |
| `deque(maxlen=N)` | `std::vector` + 手动裁剪 / `boost::circular_buffer` |
| `np.zeros(N, dtype=np.float32)` | `std::vector<float>(N, 0.0f)` 或 `Eigen::VectorXf::Zero(N)` |
| `np.roll(arr, -n)` | `std::memmove` + 手动填充 |
| `np.linspace(0, N-1, M)` | 手动实现等间距索引生成 |
| `scipy.signal.butter(4, [low, high], 'band')` | 预计算系数，硬编码到C++ |
| `sklearn.cross_decomposition.CCA` | Eigen3 SVD手动实现 |
| `threading.Thread(target=fn, daemon=True)` | `QThread` + `moveToThread` 模式 |
| `threading.Lock()` | `QMutex` + `QMutexLocker` |
| `queue.Queue()` | `QQueue` + `QMutex` + `QWaitCondition` |

### B. 关键数学公式

**CCA算法**:
给定两个多元变量 X(n×p) 和 Y(n×q), 寻找线性组合 a, b 使得 ρ = corr(Xa, Yb) 最大。
解法: 对交叉协方差矩阵 C = XᵀY/(n-1) 做SVD分解，最大奇异值即为第一典型相关系数。

**Butterworth带通滤波器** (4阶, 6-50Hz, 1000Hz采样率):
归一化频率: low = 6/500 = 0.012, high = 50/500 = 0.1
使用双线性变换从模拟原型得到数字滤波器系数(可从Python导出)。

### C. 数据包解析C++代码片段

```cpp
// 解析EEG单通道帧 (47字节)
EegDataPacket parseSingleChannelFrame(const QByteArray& frame, double systemTs) {
    EegDataPacket pkt;
    pkt.channel = static_cast<uint8_t>(frame[5]);

    // 数据长度 (大端)
    uint16_t dataLength = (static_cast<uint8_t>(frame[6]) << 8) |
                          static_cast<uint8_t>(frame[7]);

    // 硬件时间戳 (大端uint64, 微秒)
    uint64_t hwTsRaw = qFromBigEndian<quint64>(
        reinterpret_cast<const uchar*>(frame.data()) + 38);
    pkt.hardware_timestamp = hwTsRaw / 1000000.0;
    pkt.system_timestamp = systemTs;

    // 解析3字节EEG采样点
    int dataPointCount = dataLength / 3;
    pkt.data.reserve(dataPointCount);
    for (int j = 0; j < dataPointCount; j++) {
        int offset = 8 + j * 3;
        if (offset + 2 >= frame.size()) break;

        uint8_t b1 = static_cast<uint8_t>(frame[offset]);
        uint8_t b2 = static_cast<uint8_t>(frame[offset + 1]);
        uint8_t b3 = static_cast<uint8_t>(frame[offset + 2]);

        int32_t raw = (b1 << 16) | (b2 << 8) | b3;
        if (raw & 0x800000) raw |= 0xFF000000;  // 符号扩展

        pkt.data.push_back(raw / 1000.0f);  // → μV
    }
    return pkt;
}
```
