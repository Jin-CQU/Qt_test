# PyQt6 → C++ Qt6 上位机移植：分析与方案设计文档

> **目标**: 将 Python PyQt6 实验上位机中的 Page9（实时波形可视化）、Page12（实时SSVEP推理）、Page13（多设备协同实验）三个核心模块移植为 C++ Qt6 桌面应用。
> **工具链**: MinGW + CMake + Qt6 Widgets + QCustomPlot + Eigen3
> **日期**: 2026-05-23

---

## 一、原系统架构分析

### 1.1 整体数据流

```
EEG硬件(ESP32) ──UDP:30300──► UdpEegReceiver ──signal──►┬─► Page9  实时波形(8ch)
                                                        ├─► Page12 实时推理(6ch)
                                                        ├─► Page13 实验采集(6ch EEG + 9ch IMU)
                                                        └─► DataManager CSV/JSON落盘

Unity AR(IMU)  ──UDP:30301──► UdpImuReceiver ──signal──►┬─► Page13 IMU波形(9ch)
                                                        └─► DataManager IMU落盘

Unity AR(心跳) ──UDP:50500──► UnityRobotBridge ◄──UDP:40400── Page13 发送实验指令
Robot          ◄──UDP:31001── UnityRobotBridge                          Page13 发送机器人指令
```

### 1.2 三层架构

| 层 | Python | C++ 对应 |
|----|--------|---------|
| GUI层 (主线程) | MainWindow + Page9/12/13 QWidget | QMainWindow + QStackedWidget |
| 数据/算法层 | DataManager(QThread), SSVEPInferenceWorker(QThread), UnityRobotBridge(多Thread) | 同名QObject + QThread::moveToThread |
| 网络硬件层 | UdpEegReceiver(30300), UdpImuReceiver(30301) | QUdpSocket + QThread |

### 1.3 线程模型（关键）

Python 使用 `QThread` + `moveToThread` 模式，C++ 完全对应：

```
主线程(GUI)           Worker线程              I/O线程
    │                     │                     │
    ├─ signal ──────────► slot                  │
    │                     │── signal ──────────► slot(UI update)
    │                     │                     │
    │              DataManager              UdpEegReceiver
    │              (CSV写入)                (UDP recv)
```

**跨线程通信全部使用 `Qt::QueuedConnection`**，包括 main.py 中 `QMetaObject::invokeMethod` 调用 DataManager 的场景。

### 1.4 信号连接拓扑（main.py 中）

```
udp_receiver.data_received ───┬──► main.on_data_received (batch timer → page9)
                              ├──► page12.worker.process_packet
                              ├──► page13._on_eeg_packet
                              └──► DataManager.write_data_packet

imu_receiver.imu_data_received ───┬──► page13._on_imu_packet
                                  └──► DataManager.write_imu_batch

page13.request_record  ──► main.handle_record_request  (QueuedConnection)
page13.send_marker     ──► DataManager.handle_event_marker
page13.update_context  ──► DataManager.update_experiment_context
```

---

## 二、二进制协议规范（C++ 解析必须 100% 兼容）

### 2.1 EEG 协议 (port 30300)

**帧头**: `0xAD 0xAD`，大端字节序，每通道 47 字节。

| 偏移 | 长度 | 字段 | 解析方式 |
|------|------|------|---------|
| 0 | 2 | 帧头 | `0xAD 0xAD` |
| 2 | 3 | 保留 | 跳过 |
| 5 | 1 | 通道号 | `uint8_t` |
| 6 | 2 | 数据长度 | 大端 `uint16_t`，字节数 = 采样点数 × 3 |
| 8 | N×3 | EEG 采样点 | 3字节有符号整数(大端)，`value / 1000.0` → μV |
| 38 | 8 | 硬件时间戳 | 大端 `uint64_t`，单位微秒，`/ 1_000_000.0` → 秒 |

**3字节有符号整数解析**（关键陷阱）：

```cpp
int32_t raw = (b1 << 16) | (b2 << 8) | b3;
if (raw & 0x800000) raw |= 0xFF000000;  // 符号扩展
double microvolts = raw / 1000.0;
```

**时间同步**: 首包建立 `sync_offset = system_time_s - hw_timestamp_s`。

### 2.2 IMU 协议 (port 30301)

**帧头**: `0xAE 0xAE`，大端字节序，可变长度。

| 偏移 | 长度 | 字段 |
|------|------|------|
| 0 | 2 | 帧头 `0xAE 0xAE` |
| 2 | 2 | 包序号 (大端 uint16) |
| 4 | 1 | IMU 条数 N |
| 5 | 1 | Mark |
| 6 | 8 | Unity 时间戳 (大端 double) |
| 14 | N×48 | IMU 数据条目 |
| 14+N×48 | 1 | CRC-8 (多项式 0xD5) |

**单条 IMU 数据 (48字节)**:

| 偏移 | 长度 | 字段 |
|------|------|------|
| 0 | 8 | 硬件时间戳 (大端 uint64, μs) |
| 8 | 12 | AccX/Y/Z (3× 大端 float) |
| 20 | 12 | GyrX/Y/Z (3× 大端 float) |
| 32 | 12 | GntX/Y/Z (3× 大端 float) |
| 44 | 4 | Reserved |

**CRC-8 查表** (多项式 0xD5，与 Python 完全一致)：

```cpp
static uint8_t crc8_table[256];
void init_crc8() {
    for (int i = 0; i < 256; i++) {
        uint8_t cur = i;
        for (int j = 0; j < 8; j++)
            cur = (cur & 0x80) ? (cur << 1) ^ 0xD5 : (cur << 1);
        crc8_table[i] = cur;
    }
}
uint8_t crc8(const uint8_t* data, int len) {
    uint8_t crc = 0;
    for (int i = 0; i < len; i++) crc = crc8_table[crc ^ data[i]];
    return crc;
}
```

**时间同步 + 重启检测**: 首包建立 `sync_offset`，若 Unity 时间回退 > 60s 判定为 AR 设备重启 → 重同步。

---

## 三、三个目标模块详细分析

### 3.1 Page9 — 实时波形可视化 (page9.py ~1340行)

**功能**: 8通道 EEG 实时波形 2×4 网格显示，控制面板（UDP/录制/显示设置），CSV 导出。

**核心组件**:

| 组件 | Python | C++ |
|------|--------|-----|
| 绘图引擎 | `pyqtgraph.PlotWidget` | `QCustomPlot` (qcustomplot.h/cpp) |
| 数据缓冲 | `collections.deque` (max 10000) | `std::vector<double>` + 环形索引 |
| 时间基准 | `time_base` 首次建立 | 相同逻辑 |
| 降采样 | `np.linspace` → 2000点 | 手动等间距采样 |
| 批量更新 | main.py `QTimer(33ms)` 批量分发 | 同机制 |
| 配置管理 | JSON 读写 | `QJsonDocument` |

**ChannelPlotWidget 关键逻辑**:
1. `update_data(timestamp, value)`: 追加到 deque，每50个样本触发一次 plot 更新
2. 时间戳有效性检查: `timestamp <= 0 or timestamp > 1e10` → 回退系统时间
3. 首次调用建立 `time_base`，后续 `relative_time = timestamp - time_base`
4. 显示窗口: `[latest_time - time_window, latest_time]`
5. 降采样: 当 `data_buffer.size() > max_display_points(2000)` 时均匀采样

**控制面板要素**: UDP 连接控制(QLineEdit+QSpinBox)、录制启停、时间窗口/Y轴范围/刷新率设置、通道选择 QCheckBox×8、状态日志 QTextEdit。

### 3.2 Page12 — 实时 SSVEP 推理 (page12.py ~840行)

**功能**: 6通道 EEG 缓冲 → CCA 频率识别 → UDP 指令发送给 Unity/Robot。

**核心组件**:

| 组件 | Python | C++ |
|------|--------|-----|
| 高性能绘图 | `OptimizedChannelPlot` (numpy 预分配) | `QCustomPlot` + `QVector<double>` 预分配 |
| 数据缓冲 | `numpy.zeros(5000, float32)` | `std::vector<float>(5000)` 预分配 |
| 环形左移 | `np.roll(arr, -n)` | `std::memmove` |
| 滤波器 | `scipy.signal.butter` + `filtfilt` | 自实现 `ButterworthFilter` |
| CCA | `sklearn.cross_decomposition.CCA` | `Eigen::JacobiSVD` |
| 参考信号 | `np.sin/cos` 预计算 | 手动循环 + Eigen Matrix |
| 推理线程 | `SSVEPInferenceWorker(QThread)` | QObject + moveToThread |
| 数据队列 | `queue.Queue` | `QQueue` + `QMutex` + `QWaitCondition` |
| UDP 通信 | `socket.socket` | `QUdpSocket` |

**CCA 算法流程**:
```
1. 预处理: Butterworth 带通滤波 6-50Hz (4阶, 1000Hz采样率)
2. 对每个目标频率:
   a. 窄带滤波 (freq±1.5Hz)
   b. CCA: X(6ch×2000点) vs 参考信号(6维: sin+cos × 1st/2nd/3rd谐波)
   c. SNR: 窄带滤波后能量 / 总能量
3. 综合评分: cca_corr × (0.7 + 0.3 × min(SNR×10, 1.0))
4. 连续确认: CONFIRM_THRESHOLD=2, CONFIDENCE_THRESHOLD=0.59
5. 发送指令 → UDP broadcast
```

**推理循环状态机**:
```
loop every 0.2s (STRIDE_SECONDS):
  ├── 冷却期(cooldown 2s) / 热身期(warmup 1s) → 清空队列+缓冲区, 跳过
  ├── 沉默超时(6s 未发指令) → 强制发 "none"
  ├── RMS < 1e-6 → 跳过（无有效数据）
  ├── 执行 CCA 推理
  ├── score > 0.59 AND 连续确认 → 发送指令, 清空缓冲, 进冷却
  └── 否则 → 继续积累数据
```

**CCA Eigen3 实现关键**:
```cpp
Eigen::MatrixXd Xc = X.rowwise() - X.colwise().mean();
Eigen::MatrixXd Yc = Y.rowwise() - Y.colwise().mean();
Eigen::MatrixXd Cxy = (Xc.transpose() * Yc) / (X.rows() - 1);
Eigen::JacobiSVD<Eigen::MatrixXd> svd(Cxy, ComputeThinU | ComputeThinV);
double corr = svd.singularValues()(0);
// 注意: 需与 sklearn CCA 输出逐点验证，确保数值差异 < 1e-4
```

**Butterworth filtfilt 自实现**:
1. 从 Python `scipy.signal.butter(4, [low, high], 'band')` 导出系数，硬编码到 C++
2. 实现正向 IIR 滤波: `y[n] = sum(b_i * x[n-i]) - sum(a_i * y[n-i])`
3. `filtfilt`: 正向滤波 → 反转序列 → 正向滤波 → 反转序列（零相位）

**Unity 通信端口**: 监听 50500 (心跳), 发送 40400 (配置/指令)

### 3.3 Page13 — 多设备协同实验 (page13.py ~1440行)

**功能**: AR-机器人联合 SSVEP 实验全流程控制，EEG+IMU 双 Tab 波形，实验状态机。

**核心组件**:

| 组件 | Python | C++ |
|------|--------|-----|
| 通信桥 | `UnityRobotBridge` (3 daemon threads) | QObject + 3×QThread moveToThread |
| 实验状态机 | IDLE→READY→CUE→STIM→...→FINISHED | `enum class Phase` + QTimer 驱动 |
| EEG 波形 | 复用 page12 的 `OptimizedChannelPlot` ×6 | 复用同名 C++ 类 |
| IMU 波形 | 复用 ×9 (Acc3+Gyr3+Gnt3) | 复用 ×9 |
| 目标配置表 | `QTableWidget` + `QDoubleSpinBox` | 完全等价 |
| 事件标记 | 信号转发至 DataManager | 同模式 |
| 键盘事件 | `keyPressEvent` 空格触发 Trial | 同 |

**UnityRobotBridge 三路 UDP**:

| 方向 | 端口 | 用途 |
|------|------|------|
| 监听 | 50500 | Unity 心跳 `{"type":"hello",...}` |
| 发送→Unity | 40400 | config / experiment_control / command |
| 发送→Robot | 31001 | `{"type":"robot","action":"start/stop"}` |

**发送机制**: 主线程入队(非阻塞) → 独立发送线程 `QWaitCondition` 唤醒 → `QUdpSocket::writeDatagram`
**广播+单播双保险**: 先单播已注册客户端 → 再广播 255.255.255.255 + 127.0.0.1
**客户端超时**: 10秒无心跳移除

**实验状态机**:
```
操作员点击[开始实验] → 生成 Trial 序列(各目标×N次, std::shuffle)
  → Phase=READY, 等待操作员触发
    → 点击[开始Trial] / 空格键
      → Phase=CUE → 发Unity cue → 启动 cue_timer(默认2s)
        → 超时 → Phase=STIM → 发Unity stim + Robot start → 启动 stim_timer(默认5s)
          → 超时 → 发 stop_all → current_trial++
            → 若还有Trial → Phase=READY（等待人工触发）
            → 若全部完成 → Phase=FINISHED → 停止录制
```

**事件标记时间线** (per trial):
- `trial_N_cue`: 操作员触发时
- `trial_N_stim`: cue_timer 到期，自动
- `trial_N_robot_start_moving`: stim 开始时
- `trial_N_stim_end`: stim_timer 到期

**信号转发模式** (不直接调用 DataManager):
```cpp
// Page13 发射，mainwindow 连接
signals:
    void request_record(bool start, QJsonObject meta);
    void send_marker(QString name, QJsonObject meta);
    void update_context(QJsonObject ctx);
```

**IMU 9通道映射**:

| CH | 数据 | Y轴 |
|----|------|-----|
| 0-2 | AccX/Y/Z | ±2.0 / (-2,0) |
| 3-5 | GyrX/Y/Z | ±250.0 |
| 6-8 | GntX/Y/Z | (-200,0)/(0,200)/(-100,100) |

---

## 四、C++ 技术方案

### 4.1 依赖库

| 用途 | 库 | 版本 | 引入方式 |
|------|-----|------|---------|
| GUI | Qt6 (Widgets + Network) | 6.5+ | 系统安装 / 在线安装器 |
| 实时绘图 | QCustomPlot | 2.1.1 | 2个文件 (h/cpp) 直接嵌入 |
| 矩阵运算 | Eigen3 | 3.4+ | Header-only，直接嵌入 |
| 构建 | CMake | 3.20+ | MinGW 自带或 MSYS2 |

> 建议: JSON 处理直接用 Qt 内置 `QJsonDocument`，不引入 nlohmann/json，减少依赖。

### 4.2 项目目录结构

```
BCIHost_Cpp/
├── CMakeLists.txt
├── config/
│   └── app_config.json              # 与 Python 版格式完全兼容
├── src/
│   ├── main.cpp
│   ├── mainwindow.h / mainwindow.cpp
│   ├── core/
│   │   ├── data_manager.h/cpp       # DataManager (QObject→独立QThread)
│   │   ├── csv_writer.h/cpp         # CSV 写入工具
│   │   └── eeg_packet.h             # EegDataPacket, ImuDataPacket 结构体
│   ├── network/
│   │   ├── udp_eeg_receiver.h/cpp   # EEG UDP 接收+解析 (QThread)
│   │   ├── udp_imu_receiver.h/cpp   # IMU UDP 接收+CRC+解析 (QThread)
│   │   └── unity_robot_bridge.h/cpp # Page13 通信桥 (3 sub-threads)
│   ├── plot/
│   │   ├── channel_plot_widget.h/cpp     # Page9 标准绘图 (QCustomPlot)
│   │   └── optimized_channel_plot.h/cpp  # Page12/13 高性能绘图 (预分配+环形缓冲)
│   ├── algorithm/
│   │   ├── butterworth_filter.h/cpp # IIR + filtfilt
│   │   ├── cca.h/cpp                # CCA (Eigen3 SVD)
│   │   └── ssvep_analyzer.h/cpp     # SSVEP 推理封装 (滤波+CCA+SNR+确认)
│   ├── pages/
│   │   ├── page9_widget.h/cpp       # 实时波形可视化
│   │   ├── page12_widget.h/cpp      # 实时 SSVEP 推理
│   │   └── page13_widget.h/cpp      # 多设备协同实验
│   └── utils/
│       └── crc8.h                   # CRC-8 查表
├── third_party/
│   ├── eigen/                        # Eigen3 headers
│   └── qcustomplot/                  # qcustomplot.h + qcustomplot.cpp
└── resources/
    └── icons/
```

### 4.3 CMakeLists.txt 核心配置

```cmake
cmake_minimum_required(VERSION 3.20)
project(BciExperimentApp VERSION 1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(Qt6 REQUIRED COMPONENTS Core Widgets Network)
find_package(Eigen3 REQUIRED)

set(QCP_DIR ${CMAKE_SOURCE_DIR}/third_party/qcustomplot)

add_executable(${PROJECT_NAME}
    src/main.cpp
    src/mainwindow.cpp
    src/core/data_manager.cpp
    src/core/csv_writer.cpp
    src/network/udp_eeg_receiver.cpp
    src/network/udp_imu_receiver.cpp
    src/network/unity_robot_bridge.cpp
    src/plot/channel_plot_widget.cpp
    src/plot/optimized_channel_plot.cpp
    src/algorithm/butterworth_filter.cpp
    src/algorithm/cca.cpp
    src/algorithm/ssvep_analyzer.cpp
    src/pages/page9_widget.cpp
    src/pages/page12_widget.cpp
    src/pages/page13_widget.cpp
    ${QCP_DIR}/qcustomplot.cpp
)

target_include_directories(${PROJECT_NAME} PRIVATE
    ${CMAKE_SOURCE_DIR}/src
    ${QCP_DIR}
)

target_link_libraries(${PROJECT_NAME} PRIVATE
    Qt6::Core Qt6::Widgets Qt6::Network
    Eigen3::Eigen
)
```

### 4.4 核心 C++ 数据结构

```cpp
// ===== eeg_packet.h =====
struct EegDataPacket {
    double hardware_timestamp = 0.0;  // 秒 (原始μs / 1e6)
    double system_timestamp = 0.0;
    std::vector<float> data;          // μV
    int channel = 0;
    uint32_t packet_id = 0;
};

// ===== IMU 数据 =====
struct ImuDataPacket {
    uint64_t hw_ts = 0;        // 硬件时间戳 (μs)
    double unity_ts = 0.0;     // Unity 时间 (s)
    double system_ts = 0.0;    // PC 系统时间 (s)
    float acc[3] = {0,0,0};    // 加速度 X/Y/Z
    float gyr[3] = {0,0,0};    // 陀螺仪 X/Y/Z
    float gnt[3] = {0,0,0};    // 地磁计 X/Y/Z
    uint8_t mark = 0;
    uint16_t seq = 0;
};

// ===== Page13 目标配置 =====
struct TargetConfig {
    QString label;    // "Forward", "Left", "Right", "Back"
    double freq;      // Hz
    double phase;     // 0.0 ~ 1.0
    int trials;       // 试验次数
};
```

### 4.5 关键 C++ 类接口

#### UdpEegReceiver

```cpp
class UdpEegReceiver : public QObject {
    Q_OBJECT
public:
    void start(const QString& host, quint16 port = 30300);
    void stop();
signals:
    void dataReceived(const EegDataPacket& packet);
    void statusChanged(const QString& status, int count, const QString& channels);
    void errorOccurred(const QString& msg);
    void syncEstablished(double offset);
private slots:
    void onReadyRead();
private:
    QUdpSocket* m_socket = nullptr;
    QThread* m_thread = nullptr;
    double m_syncOffset = 0.0;
    bool m_synced = false;
    std::vector<EegDataPacket> parseFrame(const QByteArray& data, double sysTs);
};
```

#### DataManager

```cpp
class DataManager : public QObject {
    Q_OBJECT
public slots:
    bool startRecording(const QString& dir, const QString& prefix);
    bool stopRecording();
    void writeDataPacket(const EegDataPacket& pkt);       // QueuedConnection
    void writeImuBatch(const QList<ImuDataPacket>& pkts); // QueuedConnection
    void handleEventMarker(const QString& name, const QVariantMap& meta);
    void updateExperimentContext(const QVariantMap& ctx);
signals:
    void recordingStarted(const QString& path);
    void recordingStopped();
    void errorOccurred(const QString& msg);
    void eventMarked(const QString& name);
private:
    QMutex m_lock;
    bool m_recording = false;
    QMap<int, QFile*> m_csvFiles;
    QMap<int, QTextStream*> m_csvStreams;
    // pending markers: 等待下一个数据包到达后附着
    QMap<int, QStringList> m_pendingMarkers;
};
```

#### SSVEPAnalyzer

```cpp
class SSVEPAnalyzer {
public:
    struct Result { int bestIdx = -1; double score = 0.0; bool confirmed = false; };
    SSVEPAnalyzer(const std::vector<double>& freqs, double fs = 1000.0, int nSamples = 2000);
    Result predict(const Eigen::MatrixXf& eegData); // (nChannels, nSamples)
    void updateFreqs(const std::vector<double>& freqs);
    void resetConfirm();
private:
    Eigen::MatrixXd getReference(double freq); // 预计算缓存的参考信号
    double computeSNR(const Eigen::MatrixXf& data, double freq);
    CCA m_cca;
    std::vector<double> m_freqs;
    std::map<double, Eigen::MatrixXd> m_refCache;
    // Butterworth 系数（从 Python 导出硬编码）
    std::vector<double> m_bBp, m_aBp;  // 带通 6-50Hz
    int m_confirmCount = 0, m_lastDetected = -1;
};
```

#### UnityRobotBridge

```cpp
class UnityRobotBridge : public QObject {
    Q_OBJECT
public:
    void start(); void stop();
    // 非阻塞 API (消息入队)
    void sendConfigToAll(const QList<TargetConfig>& configs);
    void sendExperimentCommand(const QString& action, int targetIdx, double duration);
    void sendFeedbackCommand(const QString& action);
    void sendRobotCommand(const QString& action, double speed = 0.0);
    int clientCount() const;
signals:
    void unityStatusChanged(int count, const QString& text);
    void logMessage(const QString& msg);
private:
    QUdpSocket *m_listenSock = nullptr, *m_sendSock = nullptr;
    QThread *m_listenThread = nullptr, *m_sendThread = nullptr, *m_broadcastThread = nullptr;
    struct SendTask { QHostAddress addr; quint16 port; QByteArray payload; QString desc; };
    QQueue<SendTask> m_sendQueue;
    QMutex m_sendMutex;
    QWaitCondition m_sendCond;
    struct ClientInfo { QString ip; qint64 lastSeen; };
    QMap<QString, ClientInfo> m_clients;
    int m_seq = 0;
    bool m_running = false;
    void listenLoop(); void sendLoop(); void broadcastLoop();
};
```

#### Page13Widget（实验状态机）

```cpp
class Page13Widget : public QWidget {
    Q_OBJECT
public:
    enum class Phase { IDLE, READY, CUE, STIM, REST, FINISHED };
signals:
    void requestRecord(bool start, QJsonObject meta);
    void sendMarker(QString name, QJsonObject meta);
    void updateContext(QJsonObject ctx);
private slots:
    void onStartExperiment();
    void onStartNextTrial();
    void onStopExperiment();
    void onCueTimeout();
    void onStimTimeout();
private:
    Phase m_phase = Phase::IDLE;
    int m_currentTrial = 0;
    std::vector<TargetConfig> m_targets;
    std::vector<int> m_trialSequence;  // 打乱后的 trial 索引序列
    QTimer* m_cueTimer = nullptr;
    QTimer* m_stimTimer = nullptr;
    UnityRobotBridge* m_bridge = nullptr;
};
```

---

## 五、分阶段实施计划

### Phase 1: 基础设施 (3-5天)
- CMake + Qt6 + QCustomPlot + Eigen3 项目骨架
- 核心数据结构 (EegDataPacket, ImuDataPacket, TargetConfig)
- CRC-8 查表实现
- ConfigManager (JSON 读写，复用 app_config.json)
- MainWindow 骨架 (QStackedWidget 页面切换)

### Phase 2: 数据接收层 (3-5天)
- UdpEegReceiver: 47字节帧解析，3字节有符号整数，时间同步
- UdpImuReceiver: 可变长帧解析，CRC-8 校验，时间同步+重启检测(>60s)
- 编写 UDP 回环测试 (C++ 接收 ← Python 发送模拟包)

### Phase 3: Page9 实时波形 (5-7天)
- ChannelPlotWidget: QCustomPlot 版单通道波形，deque→环形缓冲，降采样，时间基准
- Page9Widget: 2×4网格 + 控制面板(UDP/录制/显示设置/通道选择)
- DataManager: CSV落盘(QThread独立)，事件标记，pending marker 机制
- **里程碑**: 8通道 EEG 实时波形显示正常，可录制

### Phase 4: Page13 实验采集 (5-7天)
- OptimizedChannelPlot: 预分配缓冲 + memmove 环形 + 20FPS 定时刷新
- UnityRobotBridge: 三线程(监听/发送/广播)，队列异步发送，客户端管理
- Page13Widget: 状态机 + 目标配置表 + Trial序列 + EEG/IMU双Tab波形 + 事件标记信号
- **里程碑**: 完整实验流程可控 (IDLE→READY→CUE→STIM→FINISHED)

### Phase 5: Page12 实时推理 (5-7天)
- ButterworthFilter: 从 Python 导出系数硬编码，filtfilt 零相位滤波
- **数值验证**: C++ vs Python 滤波器输出逐点对比
- CCA (Eigen3 SVD): 与 sklearn.CCA 输出对比验证 (差异 < 1e-4)
- SSVEPAnalyzer: 参考信号预计算 + SNR + 连续确认
- SSVEPInferenceWorker: QThread + 数据队列 + 推理循环(0.2s stride) + 冷却/热身/沉默
- Page12Widget: 推理结果 UI + 6通道波形 + UDP 指令发送
- **里程碑**: 全链路可用 (EEG→推理→Unity指令)，准确率与 Python 版一致

### Phase 6: 集成 + 优化 + 测试 (3-5天)
- MainWindow 集成三个页面，信号连接
- 1000Hz 压力测试，UDP 丢包检查，UI 卡顿检查
- CCA 推理准确率对比 (同数据 Python vs C++)
- 长时间运行稳定性测试 (>1小时)
- 内存泄漏检测

**总计**: 约 24-36 天

---

## 六、关键陷阱清单

| 陷阱 | 详情 | 解决方案 |
|------|------|---------|
| **大端解析** | 所有 EEG/IMU 字段均为大端 | 使用 `qFromBigEndian<T>()` |
| **3字节有符号整数** | 24-bit → 32-bit 符号扩展 | 检查 bit23，手动扩展 |
| **filtfilt 零相位** | 不能直接 `lfilter`，会产生相位畸变 | 正→反→正→反四步滤波 |
| **CCA 数值一致性** | sklearn CCA 有特定归一化 | 同数据验证，差异 < 1e-4 |
| **deque maxlen** | Python deque 自动裁剪 | C++ 手动管理 vector 大小 |
| **QThread moveToThread** | 对象 moveToThread 后必须在所属线程调用 | 只用信号槽跨线程，不直接调用 |
| **Page12/13 端口冲突** | 都绑定 50500/40400 | 同时只能显示一个页面，showEvent/hideEvent 管理生命周期 |
| **IMU 时间回退** | Unity 重启后时间跳变 | 检测 >60s 回退，重新 sync |
| **UDP 丢包** | 1000Hz 高频率可能导致丢包 | 增大 socket 缓冲区至 2MB |
| **QCustomPlot 性能** | 默认 replot 开销大 | 禁用抗锯齿，rpRefreshHint，30FPS 定时刷新 |

---

## 七、测试策略

### 7.1 单元测试 (Qt Test)
- EegDataPacket 解析: 构造已知 47 字节数据，验证 channel/data/timestamp
- ImuDataPacket 解析: 已知 IMU 包 + CRC 校验
- IIRFilter: 与 scipy.signal output 对比
- CCA: 与 sklearn.CCA output 对比
- 环形缓冲区: 边界条件，满/空/覆盖

### 7.2 集成测试
- UDP 回环: 本机 Python 脚本发送模拟 EEG/IMU → C++ 接收验证
- 通信桥: 模拟 Unity 心跳 JSON → 验证客户端管理

### 7.3 系统测试
- C++ 与 Python 并行运行，同数据对比 CCA 推理结果
- 长时间运行 (>1h)，监控内存/CPU

---

## 八、Python → C++ 快速对照

| Python | C++ |
|--------|-----|
| `pyqtSignal(EegDataPacket)` | `Q_SIGNAL void dataReceived(const EegDataPacket&);` |
| `QThread + moveToThread` | `QThread* t = new QThread; obj->moveToThread(t); t->start();` |
| `queue.Queue` | `QQueue<T>` + `QMutex` + `QWaitCondition` |
| `threading.Thread(daemon=True)` | `QThread` (finished → deleteLater) |
| `np.zeros((ch, N), float32)` | `std::vector<float>(ch*N, 0.0f)` 或 `Eigen::MatrixXf::Zero(ch, N)` |
| `np.roll(arr, -n)` | `std::memmove(buf, buf+n, (size-n)*sizeof(T))` |
| `np.linspace(0, T, N)` | `for(i=0;i<N;i++) t[i] = i*T/(N-1);` |
| `scipy.butter(4, [w1,w2], 'band')` | 从 Python 导出系数 → 硬编码 `double b[]`, `double a[]` |
| `json.dumps(d)` | `QJsonDocument(QJsonObject::fromVariantMap(d)).toJson(Compact)` |
| `socket.sendto(data, addr)` | `sock->writeDatagram(data, QHostAddress(ip), port)` |
| `time.time()` | `QDateTime::currentMSecsSinceEpoch() / 1000.0` |
| `random.shuffle(seq)` | `std::shuffle(seq.begin(), seq.end(), std::mt19937{std::random_device{}()})` |

---

## 九、实施确认记录

> 日期: 2026-05-23 | 头脑风暴确认

### 环境配置

| 项目 | 值 |
|------|-----|
| Qt6 路径 | `D:\Qt\6.8.3\mingw_64` |
| 编译器 | MinGW (Qt Online Installer) |
| C++ 标准 | C++17 |
| 构建系统 | CMake 3.20+ |

### 范围确认

- **仅移植 3 个核心页面**: Page9、Page12、Page13
- 其他页面(Page1-8, 10-11) 不在范围内，用占位符首页替代
- MainWindow 左侧导航栏简化为: 首页 + Page9 + Page12 + Page13 四个按钮

### UI 风格

- **复用 Python 版 UI**: 布局、图标、QSS 样式表直接复用
- 图标文件从 `resources/icons/` 复制到 C++ 项目
- `styles.qss` 几乎可直接复用(Qt CSS 语法一致)
- Page13 的 iOS 风格组件 (QGroupBox 圆角、深色/浅色配色) 在 C++ 中复刻

### 实施策略

- **方法 A: 逐阶段自下而上** (已确认)
- 每个阶段产出可编译运行的中间版本
- 6 个阶段: 基础设施 → 网络层 → Page9 → Page13 → Page12 → 集成测试
