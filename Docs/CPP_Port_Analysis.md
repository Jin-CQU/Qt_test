# PyQt6 → C++ Qt 上位机移植分析与方案文档

> **版本**: v1.0  
> **目标**: 指导 Agent 将 Python PyQt6 实验上位机移植为 C++ Qt 上位机  
> **核心模块**: Page9(实时波形)、Page12(实时推理)、Page13(多设备协同实验)  
> **日期**: 2026-05-22

---

## 1. 项目整体架构分析

### 1.1 原系统三层架构

```
┌─────────────────────────────────────────────────────────────┐
│                        GUI 层 (主线程)                        │
│  MainWindow ──► Page9 / Page12 / Page13 (QWidget)            │
│                 ├─ 波形显示 (pyqtgraph)                       │
│                 ├─ 实验控制面板                               │
│                 └─ 状态/日志显示                              │
├─────────────────────────────────────────────────────────────┤
│                      数据/算法层                               │
│  DataManager ──► CSV落盘 + JSON配置 (独立QThread)             │
│  SSVEPInferenceWorker ──► CCA推理 (独立QThread)               │
│  UnityRobotBridge ──► 网络IO (多线程: 监听/发送/广播)         │
├─────────────────────────────────────────────────────────────┤
│                     网络硬件层                                 │
│  UdpEegReceiver (30300) ──► EEG二进制协议解析                  │
│  UdpImuReceiver (30301) ──► IMU二进制协议解析(CRC-8)          │
└─────────────────────────────────────────────────────────────┘
```

### 1.2 核心数据流

```
EEG硬件 ──UDP──► UdpEegReceiver ──pyqtSignal──►┬─► Page9/12/13 波形显示
                                               ├─► DataManager.write_data_packet (CSV落盘)
                                               └─► SSVEPInferenceWorker.process_packet (推理)

IMU硬件 ──UDP──► UdpImuReceiver ──pyqtSignal──►┬─► Page13 IMU波形显示
                                               └─► DataManager.write_imu_batch (CSV落盘)

Page13实验状态机 ──► UnityRobotBridge ──UDP──► Unity AR (40400)
                                      ──UDP──► Robot (31001)
```

### 1.3 C++ 移植总体原则

| 原则 | 说明 |
|------|------|
| **线程安全** | 所有非GUI操作必须在独立QThread中进行，通过信号槽与主线程通信 |
| **零拷贝绘图** | 使用预分配缓冲区，避免高频数据拷贝导致UI卡顿 |
| **协议兼容** | EEG/IMU二进制协议、Unity JSON指令格式必须100%兼容 |
| **算法等价** | CCA推理、Butterworth滤波、参考信号生成须与Python版本数值一致 |

---

## 2. 模块一：Page9 实时波形可视化 (page9.py ~1340行)

### 2.1 核心类结构

```
Page9Widget (QWidget)
├── ChannelPlotWidget × 8
│   ├── pg.PlotWidget (pyqtgraph)
│   ├── deque time_buffer / data_buffer (Python)
│   └── update_data(timestamp, value) → setData()
├── 控制面板 (右侧)
│   ├── UDP连接控制 (QLineEdit + QSpinBox)
│   ├── 数据录制控制 (DataManager交互)
│   └── 显示设置 (时间窗口/Y轴/刷新率)
└── 状态栏 (底部QTextEdit日志)
```

### 2.2 关键机制详解

#### (1) 数据缓冲策略
- `deque` 手动管理，最大保留10000个点
- 时间戳处理：第一次调用时建立 `time_base`，后续使用相对时间 `timestamp - time_base`
- 无效时间戳检测：`timestamp <= 0 or timestamp > 1e10` 时回退到系统时间

#### (2) 批量更新机制 (主窗口层)
```python
# main.py 中实现，避免逐包更新UI
self._data_update_queue.append(packet)
self._update_timer = QTimer()
self._update_timer.timeout.connect(self._batch_update_page9)
self._update_timer.start(33)  # 30Hz批量刷新
```

#### (3) 降采样策略
- 当数据点超过2000个时，使用 `np.linspace` 均匀采样显示
- 保留波形整体特征，避免Overdraw

#### (4) 配置持久化
- 配置文件：`config/app_config.json`
- 包含：network(udp_host/port), storage(data_directory), display(time_window/y_range/fps)

### 2.3 C++ 移植映射

| Python 组件 | C++ 对应方案 | 说明 |
|------------|-------------|------|
| `pyqtgraph.PlotWidget` | `QCustomPlot` + `QCPGraph` | 推荐，API接近pyqtgraph，支持OpenGL加速 |
| `deque<float>` | `QVector<double>` / `std::deque<double>` | 或预分配 `std::vector` + 环形索引 |
| `numpy.array` / `np.mean/std` | `std::vector` + 手动计算 / `Eigen` | 均值/标准差自行计算，非常简单 |
| `np.linspace` 降采样 | 手动步进采样 | `step = size / max_points` |
| `QTimer(33ms)` | `QTimer` | 完全等价 |
| JSON配置 | `QJsonDocument` + `QSettings` | Qt原生支持 |
| CSV导出 | `QFile` + `QTextStream` | Qt原生支持 |

### 2.4 Page9 移植要点清单

- [ ] 创建 `ChannelPlotWidget`：继承 `QWidget`，内部使用 `QCustomPlot`
- [ ] 实现环形缓冲区：`std::vector<double>` 预分配，头指针索引方式替换 `deque` 的频繁内存分配
- [ ] 时间戳基准建立逻辑：首次数据包到达时记录 `time_base`
- [ ] 降采样逻辑：显示前均匀采样到2000点以内
- [ ] 批量更新：主窗口维护 `std::vector<EegDataPacket>` 队列，30ms定时器批量分发
- [ ] 配置读写：`QJsonObject` 读写 `config/app_config.json`
- [ ] 通道选择：8个 `QCheckBox` 控制对应 `ChannelPlotWidget` 的 `setVisible`

---

## 3. 模块二：Page12 实时SSVEP推理 (page12.py ~840行)

### 3.1 核心类结构

```
Page12Widget (QWidget)
├── OptimizedChannelPlot × 6 (继承自QWidget，高性能绘图)
│   ├── numpy环形缓冲区 (np.zeros预分配)
│   ├── np.roll 滑动窗口更新
│   └── QTimer(50ms) → refresh_plot()
├── 控制面板
│   ├── 推理结果大字显示 (QLabel)
│   ├── 置信度进度条 (QProgressBar)
│   ├── 频率配置 (QDoubleSpinBox × 4)
│   └── 系统日志 (QTextEdit)
└── SSVEPInferenceWorker (QObject → 独立QThread)
    ├── AsyncSSVEPAnalyzer (CCA算法核心)
    │   ├── 带通滤波器 (butter 4阶, 6-50Hz)
    │   ├── 窄带滤波器组 (各目标频率±1.5Hz)
    │   ├── 参考信号缓存 (基频+2/3次谐波 sin/cos)
    │   └── predict() → CCA + SNR加权 + 连续确认
    ├── numpy_buffer (6通道 × 2000点)
    ├── 数据队列 (queue.Queue)
    ├── Unity心跳监听线程
    └── UDP广播发送 (命令/配置)
```

### 3.2 关键算法详解

#### (1) AsyncSSVEPAnalyzer — CCA推理器

**滤波器设计：**
```python
# 带通滤波 (6-50Hz, 4阶Butterworth)
nyq = 0.5 * fs  # 500
low_cut = 6.0 / nyq   # 0.012
high_cut = 50.0 / nyq # 0.1
b_bp, a_bp = butter(4, [low_cut, high_cut], btype='band')

# 窄带滤波 (目标频率±1.5Hz)
for freq in freqs:
    low = max(1.0, freq - 1.5) / nyq
    high = min(nyq*0.95, freq + 1.5) / nyq
    b, a = butter(4, [low, high], btype='band')
```

**参考信号生成：**
```python
# 预计算模板，n_samples = 2000 (2秒@1000Hz)
t = np.linspace(0, 2.0, 2000, endpoint=False)
for h in [1, 2, 3]:  # 谐波
    harmonics.append(np.sin(2π * h*freq * t))
    harmonics.append(np.cos(2π * h*freq * t))
ref = np.column_stack(harmonics)  # shape: (2000, 6) 对于4个频率
```

**CCA推理流程：**
```python
# 输入: eeg_data (n_channels, n_samples) → X (n_samples, n_channels)
X = eeg_data.T
for each freq:
    Y = ref_cache[freq]        # (2000, 6)
    cca.fit(X, Y)
    Xc, Yc = cca.transform(X, Y)
    corr = np.corrcoef(Xc[:,0], Yc[:,0])[0,1]
    snr = compute_snr(eeg_data, freq)
    combined_score = corr * (0.7 + 0.3 * min(snr*10, 1.0))
```

**连续确认机制：**
- `CONFIRM_THRESHOLD = 2`
- 需连续2次识别到同一结果才发送指令

#### (2) SSVEPInferenceWorker — 后台推理线程

**处理循环伪代码：**
```
while running:
    if 在冷却期(2s)或热身期(1s):
        清空数据队列，缓冲区归零
        continue
    
    while 数据队列有数据:
        取出(ch_idx, samples)
        numpy_buffer[ch_idx] = np.roll(...)
        numpy_buffer[ch_idx, -n:] = samples
    
    if 距离上次推理 >= 0.2s (STRIDE):
        if 超过6秒未发送指令 → 发送 "none"
        if RMS < 1e-6 → 跳过（无有效数据）
        
        best_idx, score, confirmed = analyzer.predict(buffer_copy)
        if score > 0.59 and confirmed:
            发送指令 → UDP广播
            重置缓冲区，清空队列
            进入冷却期
```

#### (3) OptimizedChannelPlot — 高性能绘图

```python
# 预分配Numpy数组 (核心优化)
data_buffer = np.zeros(5000, dtype=np.float32)  # 5秒@1000Hz
time_buffer = np.zeros(5000, dtype=np.float64)

# 批量更新 (无deque转换开销)
self.data_buffer[:-n] = self.data_buffer[n:]
self.data_buffer[-n:] = values

# 定时刷新 (20FPS)
offset = latest_ts - time_window
display_times = time_buffer - offset  # Numpy广播
self.curve.setData(display_times, data_buffer)
```

### 3.3 C++ 移植映射

| Python 组件 | C++ 对应方案 | 说明 |
|------------|-------------|------|
| `numpy` 矩阵运算 | `Eigen3` | Header-only，支持SVD(用于CCA) |
| `scipy.signal.butter` + `filtfilt` | 自实现 `ButterworthFilter` + `FiltFilt` | 见下方算法移植章节 |
| `sklearn.cross_decomposition.CCA` | Eigen3 SVD自实现 | 见下方CCA实现 |
| `np.roll` | `std::copy` / `std::memmove` | 或环形缓冲区指针 |
| `pyqtgraph` (OptimizedChannelPlot) | `QCustomPlot` | 开启OpenGL加速 |
| `queue.Queue` | `QQueue` + `QMutex` | 线程安全队列 |
| `threading.Thread` | `QThread` | Qt线程模型 |
| `socket.UDP` | `QUdpSocket` | Qt网络模块 |

### 3.4 关键算法移植：Butterworth滤波器 (C++)

Python使用 `scipy.signal.butter` + `filtfilt` (零相位滤波)。C++需自实现或引入库。

**推荐方案：自实现4阶Butterworth + filtfilt**

参考实现路径：
1. 使用双线性变换将模拟滤波器转为数字滤波器
2. 计算归一化截止频率 `wc = tan(π * fc / fs)`
3. 生成sos系数或ba系数
4. `filtfilt`：正向滤波 + 反向滤波，消除相位延迟

**关键公式：**
```cpp
// 4阶Butterworth模拟极点
for k = 1 to 4:
    theta = π * (2k + 4 - 1) / (2 * 4)  // N=4
    pole = exp(i * theta)
    // 双线性变换...
```

> **Agent注意**：若时间允许，建议引入 [DSPFilters](https://github.com/vinniefalco/DSPFilters) 库；若追求精简，则手写4阶Butterworth + filtfilt。

### 3.5 关键算法移植：CCA (C++)

Python `sklearn.CCA` 核心是**典型相关分析**，等价于：

```cpp
// 对 X(n_samples, n_channels) 和 Y(n_samples, n_harmonics)
// 1. 中心化
X = X - mean(X); Y = Y - mean(Y);

// 2. 计算协方差
Cxx = X^T * X; Cyy = Y^T * Y; Cxy = X^T * Y;

// 3. 求解广义特征值问题
// 或简化为：对 Cxy 做 SVD
U, S, Vt = SVD(Cxy)

// 4. 第一对 canonical variables 的相关系数 = S[0]
// 实际sklearn实现略有不同，建议用Eigen的BDCSVD
```

**Eigen3实现代码框架：**
```cpp
#include <Eigen/Dense>
#include <Eigen/SVD>

double cca_correlation(const MatrixXd& X, const MatrixXd& Y) {
    // X: (n_samples, n_channels), Y: (n_samples, n_harmonics)
    MatrixXd Xc = X.rowwise() - X.colwise().mean();
    MatrixXd Yc = Y.rowwise() - Y.colwise().mean();
    
    // 使用QR分解或直接SVD协方差矩阵
    // sklearn CCA 实际上是对 inv(Cxx)*Cxy*inv(Cyy)*Cyx 做特征分解
    // 简化版可直接对 Cxy = Xc^T * Yc 做SVD，取最大奇异值
    JacobiSVD<MatrixXd> svd(Xc.transpose() * Yc, ComputeThinU | ComputeThinV);
    return svd.singularValues()(0) / (n_samples - 1);  // 需归一化
}
```

> **数值等价验证**：移植后必须使用相同的测试数据对比Python和C++的CCA输出，确保correlation值差异 < 1e-4。

### 3.6 参考信号预计算

```cpp
// 在C++中预计算，使用std::vector或Eigen::MatrixXd
// t = linspace(0, window_seconds, n_samples)
// ref[freq] = [sin(2π*freq*t), cos(2π*freq*t), sin(2π*2*freq*t), cos(2π*2*freq*t), ...]
```

### 3.7 Page12 移植要点清单

- [ ] `ButterworthFilter` 类：4阶带通，支持 filtfilt
- [ ] `SSVEPAnalyzer` 类：封装CCA、滤波、参考信号、SNR计算
- [ ] `InferenceWorker` 类：`QObject` + `moveToThread()`，数据队列用 `QMutex` 保护
- [ ] `OptimizedChannelPlot` 类：预分配 `QVector<double>`，定时器刷新
- [ ] UDP通信：`QUdpSocket` 绑定端口，心跳监听 + 广播发送
- [ ] 冷却/热身/沉默超时逻辑：完全复现Python状态机

---

## 4. 模块三：Page13 多设备协同实验 (page13.py ~1440行)

### 4.1 核心类结构

```
Page13Widget (QWidget)
├── 左侧显示区 (QSplitter)
│   ├── TabWidget
│   │   ├── EEG Tab: OptimizedChannelPlot × 6 (2×3网格)
│   │   └── IMU Tab: OptimizedChannelPlot × 9 (Acc3/Gyr3/Gnt3)
│   └── 系统日志 (QTextEdit)
└── 右侧控制面板 (QScrollArea)
    ├── 实验状态 (Trial/Phase/目标/频率)
    ├── 手动控制按钮 (开始实验/Trial/停止/机器人启停)
    ├── 连接状态 (EEG/Unity/Robot)
    ├── 网络调试按钮
    ├── 被试信息 + 存储路径
    ├── 实验参数 (Cue/Stim/Rest/机器人延迟)
    └── 目标配置表格 (频率/相位/Trial数)

UnityRobotBridge (QObject, 独立线程管理)
├── sock_listen: 监听Unity心跳 (50500)
├── sock_send: 专用发送socket (40400/31001)
├── listen_thread: 心跳监听
├── send_thread: 发送队列处理
├── broadcast_thread: 每秒广播discovery包
└── clients: 已注册Unity客户端字典

实验状态机:
IDLE → READY → CUE(计时器) → STIM(计时器) → READY → ... → FINISHED
```

### 4.2 关键机制详解

#### (1) Unity/机器人通信桥 (UnityRobotBridge)

**三路UDP：**
| 方向 | 端口 | 用途 |
|------|------|------|
| 监听 | 50500 | 接收Unity `{"type":"hello", ...}` 心跳 |
| 发送→Unity | 40400 | 发送 config / experiment_control / command |
| 发送→Robot | 31001 | 发送 robot action (start/stop) |

**消息格式：**
```json
// 频率配置
{"type":"config", "cooldown":3.0, "targets":[{"label":"Forward","freq":8.0,"phase":0.0},...]}

// 实验阶段控制
{"type":"experiment_control", "action":"cue|stim|rest|stop_all", "target_idx":N, "label":"", "duration":5.0, "seq":1}

// 实时推理指令 (BCIClient兼容)
{"type":"command", "action":"Forward|Left|Right|Back", "confidence":0.9, "seq":1}

// 机器人指令
{"type":"robot", "action":"start|stop", "speed":0.5, "timestamp":1234567890, "seq":1}

// 发现广播
{"type":"discovery", "timestamp":1234567890}
```

**发送队列机制：**
```python
# 主线程调用 → 入队 (非阻塞)
self.send_queue.put((addr, payload_bytes, desc))

# 独立发送线程 → 实际发送
while running:
    item = send_queue.get(timeout=0.1)
    sock_send.sendto(payload_bytes, addr)
```

**广播+单播双保险：**
- 配置/指令发送时：先发送给所有已注册客户端(单播)，再发广播
- Robot指令：发127.0.0.1 + 广播 + 已知客户端IP

#### (2) 实验状态机

```
操作员点击【开始实验】
    ↓
生成随机Trial序列 (各目标重复N次，shuffle)
    ↓
Phase = READY, 启用【开始下一个Trial】按钮
    ↓
操作员点击【开始Trial】或按空格 (同步按平板前进键)
    ↓
Phase = CUE
发送Unity: experiment_control/cue
发送Marker: trial_N_cue
启动Cue定时器 (默认2s)
    ↓
Cue超时
Phase = STIM
发送Unity: experiment_control/stim (带duration)
发送Marker: trial_N_stim + robot_start_moving
启动Stim定时器 (默认5s)
    ↓
Stim超时
发送Marker: trial_N_stim_end
发送Unity: experiment_control/rest
current_trial += 1
Phase = READY (等待人工触发下一个Trial)
    ↓
... 重复直到所有Trial完成 ...
    ↓
Phase = FINISHED
发送 stop_all
发送 session_end Marker
停止录制
```

#### (3) 事件标记系统

Page13 不直接调用 DataManager，而是通过信号由主窗口转发：
```python
# Page13 发射信号
self.send_marker.emit("trial_1_cue", {"trial":1, "target_idx":0, ...})
self.request_record.emit(True, {"participant":"WZJ", ...})
self.update_context.emit({"trial":1, "phase":"cue"})

# main.py 连接信号
page_13.send_marker.connect(data_manager.handle_event_marker)
page_13.request_record.connect(self.handle_record_request)
page_13.update_context.connect(data_manager.update_experiment_context)
```

#### (4) IMU数据显示

IMU数据映射到9个通道：
| 通道 | 数据 | Y轴范围 |
|------|------|---------|
| 0 | AccX | ±2.0 |
| 1 | AccY | ±2.0 |
| 2 | AccZ | (-2, 0) |
| 3 | GyrX | ±250.0 |
| 4 | GyrY | ±250.0 |
| 5 | GyrZ | ±250.0 |
| 6 | GntX | (-200, 0) |
| 7 | GntY | (0, 200) |
| 8 | GntZ | (-100, 100) |

### 4.3 C++ 移植映射

| Python 组件 | C++ 对应方案 |
|------------|-------------|
| `UnityRobotBridge` | `UnityRobotBridge : public QObject` |
| `threading.Thread` ×3 | `QThread` + `moveToThread` 或 `QtConcurrent` |
| `queue.Queue` | `QQueue<QByteArray>` + `QMutex` + `QWaitCondition` |
| `socket.UDP` | `QUdpSocket` |
| `json.dumps` | `QJsonDocument::toJson(QJsonDocument::Compact)` |
| `random.shuffle` | `std::shuffle` + `std::mt19937` |
| `QTableWidget` + cellWidget | `QTableWidget` + `setCellWidget` (QDoubleSpinBox) |
| `QSplitter` | `QSplitter` | 完全等价 |
| `QMessageBox` | `QMessageBox` | 完全等价 |
| `keyPressEvent` | `keyPressEvent` | 完全等价 |

### 4.4 Page13 移植要点清单

- [ ] `UnityRobotBridge` 类：管理3个socket，3个线程，客户端字典(`QMap<QString, ClientInfo>`)
- [ ] 发送队列：`QQueue<SendTask>`，`QMutex`保护，`QWaitCondition`唤醒发送线程
- [ ] 心跳监听：解析JSON，维护客户端超时(10秒)
- [ ] 广播线程：每秒发送discovery包
- [ ] 实验状态机：`enum class ExperimentPhase { IDLE, READY, CUE, STIM, REST, FINISHED }`
- [ ] Trial序列生成：`std::vector<int>`，用 `std::shuffle` + `std::random_device`
- [ ] QTimer驱动状态转换：`cue_timer`、`stim_timer`
- [ ] 信号定义：`request_record(bool, QJsonObject)`、`send_marker(QString, QJsonObject)`、`update_context(QJsonObject)`
- [ ] EEG数据连接：`_on_eeg_packet` 批量送入 `OptimizedChannelPlot`
- [ ] IMU数据连接：`_on_imu_packet` 解析后分发到9个IMU plot
- [ ] 目标配置表格：4行×4列，`QTableWidget` + `QDoubleSpinBox`/`QSpinBox`作为cell widget
- [ ] 键盘事件：空格键触发下一个Trial（焦点在输入框时透传）
- [ ] 存储路径：默认读 `config/app_config.json`，支持浏览修改并回写

---

## 5. 数据协议规范 (C++解析必须100%兼容)

### 5.1 EEG协议 (UdpEegReceiver)

**传输层：** UDP，端口30300，帧头 `0xAD 0xAD`

**单通道帧格式 (47字节，大端)：**
| 偏移 | 长度 | 内容 |
|------|------|------|
| 0 | 2 | 帧头 `0xAD 0xAD` |
| 2 | 3 | 保留 |
| 5 | 1 | 通道号 (uint8) |
| 6 | 2 | 数据长度 (大端uint16) |
| 8 | 9 | EEG数据点 (3字节有符号整数 × 3点) |
| ... | ... | ... |
| 38 | 8 | 硬件时间戳 (大端uint64，单位**微秒**) |

**3字节有符号整数解析：**
```cpp
int32_t raw = (byte1 << 16) | (byte2 << 8) | byte3;
if (byte1 & 0x80) raw |= 0xFF000000;  // 符号扩展
// 或等价于:
if (raw >= 0x800000) raw -= 0x1000000;
double microvolts = raw / 1000.0;
```

**时间戳：** 硬件时间戳为微秒，除以 `1_000_000.0` 得秒。首次接收时建立 `sync_offset = system_time - hardware_time`。

**多通道包：** 总长度必须是47的整数倍，逐通道解析。

### 5.2 IMU协议 (UdpImuReceiver)

**传输层：** UDP，端口30301，帧头 `0xAE 0xAE`

**帧格式 (大端)：**
| 偏移 | 长度 | 内容 |
|------|------|------|
| 0 | 2 | 帧头 `0xAE 0xAE` |
| 2 | 2 | 包序号 (uint16) |
| 4 | 1 | IMU条数 (uint8) |
| 5 | 1 | Mark (uint8) |
| 6 | 8 | Unity时间戳 (double，秒) |
| 14 | 48×N | IMU数据 |
| 14+48×N | 1 | CRC-8 |

**单条IMU数据 (48字节)：**
| 偏移 | 长度 | 内容 |
|------|------|------|
| 0 | 8 | 硬件时间戳 (uint64, μs) |
| 8 | 12 | AccX/Y/Z (3×float) |
| 20 | 12 | GyrX/Y/Z (3×float) |
| 32 | 12 | GntX/Y/Z (3×float) |
| 44 | 4 | Reserved (float) |

**CRC-8 (多项式 0xD5)：**
```cpp
// 查表法
uint8_t crc_table[256];
void init_crc() {
    for (int i = 0; i < 256; i++) {
        uint8_t cur = i;
        for (int j = 0; j < 8; j++) {
            if (cur & 0x80) cur = (cur << 1) ^ 0xD5;
            else cur <<= 1;
        }
        crc_table[i] = cur;
    }
}
uint8_t calc_crc(const uint8_t* data, int len) {
    uint8_t crc = 0;
    for (int i = 0; i < len; i++)
        crc = crc_table[crc ^ data[i]];
    return crc;
}
```

**时间同步：**
- 首包建立 `sync_offset = PC_system_time - unity_timestamp`
- 检测Unity时间回退超过60秒 → 重新同步
- 每条数据附加 `system_ts = unity_ts + sync_offset`

---

## 6. 推荐C++依赖库

| 用途 | 库名 | 版本/说明 | 引入方式 |
|------|------|-----------|---------|
| GUI框架 | Qt6 (Widgets + Network) | 6.5+ | 系统包或官方安装器 |
| 实时绘图 | QCustomPlot | 2.1.1 | 两个文件(qcustomplot.h/cpp)直接嵌入 |
| 矩阵运算 | Eigen3 | 3.4+ | Header-only，直接嵌入 |
| JSON处理 | nlohmann/json | 3.11+ | Header-only (`json.hpp`) 或 Qt QJson |
| 信号处理(可选) | DSPFilters | 主分支 | 若不想手写滤波器可使用 |

> **建议**：为降低移植复杂度，优先使用 Qt 内置的 `QJsonDocument` 代替 nlohmann/json；Eigen3 必引入用于CCA；QCustomPlot 必引入用于波形显示。

---

## 7. 推荐C++项目文件结构

```
BCIHost_Cpp/
├── CMakeLists.txt
├── config/
│   └── app_config.json          # 与Python版本兼容的配置文件
├── src/
│   ├── main.cpp
│   ├── mainwindow.h/cpp         # 主窗口，负责页面路由和依赖注入
│   ├── core/                    # 核心数据层
│   │   ├── data_manager.h/cpp   # DataManager (QObject, 独立线程)
│   │   ├── eeg_packet.h         # EegDataPacket 结构体
│   │   ├── experiment_config.h  # ExperimentConfig 结构体
│   │   └── csv_writer.h/cpp     # CSV文件写入工具
│   ├── network/                 # 网络硬件层
│   │   ├── udp_eeg_receiver.h/cpp   # EEG UDP接收器 (QThread)
│   │   ├── udp_imu_receiver.h/cpp   # IMU UDP接收器 (QThread)
│   │   └── unity_robot_bridge.h/cpp # Page13通信桥
│   ├── plot/                    # 可视化组件
│   │   ├── optimized_channel_plot.h/cpp  # Page12/13高性能绘图
│   │   └── channel_plot_widget.h/cpp     # Page9标准绘图
│   ├── algorithm/               # 算法层
│   │   ├── butterworth_filter.h/cpp  # Butterworth + filtfilt
│   │   ├── ssvep_analyzer.h/cpp      # CCA推理核心
│   │   └── reference_signal.h/cpp    # 参考信号生成
│   ├── pages/                   # 页面层
│   │   ├── page9_widget.h/cpp   # 实时波形
│   │   ├── page12_widget.h/cpp  # 实时推理
│   │   └── page13_widget.h/cpp  # 多设备协同实验
│   └── utils/                   # 工具
│       └── crc8.h               # CRC-8查表
├── third_party/                 # 第三方库
│   ├── eigen3/                  # 或系统路径引用
│   └── qcustomplot/             # qcustomplot.h + qcustomplot.cpp
└── resources/
    └── icons/
```

---

## 8. 分阶段移植实施建议

### 第一阶段：基础设施 (1-2周)
1. 搭建Qt6项目框架(CMake)，引入QCustomPlot和Eigen3
2. 实现 `EegDataPacket` 结构体和EEG/IMU协议解析器
3. 实现 `UdpEegReceiver` 和 `UdpImuReceiver` (QUdpSocket + QThread)
4. 实现 `DataManager` (CSV写入 + JSON配置 + 事件标记)
5. 实现主窗口页面切换框架

### 第二阶段：Page9 实时波形 (1周)
1. 实现 `ChannelPlotWidget` (QCustomPlot版本)
2. 实现8通道网格布局 + 控制面板
3. 连接UDP数据流，验证波形显示
4. 实现配置读写和CSV导出

### 第三阶段：Page12 实时推理 (2周)
1. 实现 `ButterworthFilter` (C++)，与Python输出对比验证
2. 实现 `SSVEPAnalyzer` (CCA + 参考信号)，数值对比验证
3. 实现 `OptimizedChannelPlot` (高性能环形缓冲区绘图)
4. 实现 `InferenceWorker` (QThread + 数据队列 + 状态机)
5. 实现UDP指令发送和Unity心跳监听
6. 整联调：从EEG输入到指令输出全链路验证

### 第四阶段：Page13 多设备协同 (2周)
1. 实现 `UnityRobotBridge` (三路UDP + 三线程 + 队列)
2. 实现实验状态机 (IDLE→READY→CUE→STIM)
3. 实现EEG+IMU双Tab波形显示
4. 实现目标配置表格和Trial序列生成
5. 实现事件标记信号与DataManager集成
6. 与Unity AR + Robot 实机联调

### 第五阶段：优化与测试 (1周)
1. 1000Hz EEG数据压力测试，确保无丢包无UI卡顿
2. CCA推理准确率对比测试 (与Python版本同数据)
3. 长时间运行稳定性测试 (>1小时)
4. 内存泄漏检测

---

## 9. 关键风险与注意事项

| 风险点 | 影响 | 缓解措施 |
|--------|------|---------|
| **CCA数值不一致** | 推理结果偏差 | 使用同一份测试数据，Python/C++输出逐点对比 |
| **滤波器相位延迟** | 波形畸变，CCA失效 | 必须使用`filtfilt`(零相位)，不能直接用`lfilter` |
| **UI卡顿** | 1000Hz数据下掉帧 | 严格分离数据线程和UI线程，批量更新，使用OpenGL绘图 |
| **UDP丢包** | 数据缺失 | 增大socket缓冲区(2MB)，独立发送线程，不阻塞接收 |
| **时间同步漂移** | Marker与数据不对齐 | 同步偏移量实时计算，IMU检测跳变重同步 |
| **JSON格式不兼容** | Unity无法解析 | 完全复制Python的JSON字段名和结构，紧凑格式无空格 |
| **内存泄漏** | 长时间实验崩溃 | 使用智能指针，`valgrind`/AddressSanitizer检测 |

---

## 10. 附录：Python → C++ 类型速查表

| Python (PyQt6) | C++ (Qt6) |
|----------------|-----------|
| `pyqtSignal(str, int)` | `signals: void foo(QString, int);` |
| `pyqtSlot(float)` | `public slots: void onFoo(float);` |
| `QThread` + `moveToThread` | `QThread* thread = new QThread(); obj->moveToThread(thread);` |
| `queue.Queue` | `QQueue<T>` + `QMutex` |
| `threading.Lock` | `QMutex` / `QReadWriteLock` |
| `time.time()` | `QDateTime::currentDateTime().toMSecsSinceEpoch() / 1000.0` |
| `json.dumps(d, separators=(',',':'))` | `QJsonDocument(obj).toJson(QJsonDocument::Compact)` |
| `socket.sendto(data, addr)` | `QUdpSocket::writeDatagram(data, host, port)` |
| `np.zeros(N)` | `Eigen::VectorXd::Zero(N)` / `QVector<double>(N, 0.0)` |
| `np.roll(arr, -n)` | `std::rotate` / 手动 `memmove` |
| `np.linspace` | 手写循环: `for(i=0; i<N; i++) t[i] = i * step;` |
| `np.corrcoef` | `Eigen` 计算 Pearson: `cov(x,y)/(std(x)*std(y))` |

---

*本文档基于对原Python项目完整代码阅读分析生成，所有协议细节、算法参数、状态机逻辑均与源码一致。*
