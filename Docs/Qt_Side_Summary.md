# Qt 上位机端改造总结 —— IMU 数据接收与落盘

## 完成时间
2026-05-15

## 改造目标
配合 Unity 端 (`pc-imu-bridge` 分支) 的 IMU 数据上行功能，在 PC 上位机 (page13) 中新增 IMU 二进制数据接收模块，实现 EEG + IMU 的同步采集与存储。

## 文件变更总览

| 文件 | 操作 | 变更说明 |
|------|------|----------|
| `imu_receiver.py` | **新增** | `UdpImuReceiver` 类，监听 UDP 30301，解析 `0xAE 0xAE` 二进制 IMU 帧 |
| `data_manager.py` | **修改** | 新增 IMU CSV 文件创建/关闭/写入逻辑；新增 `write_imu_batch` 槽函数 |
| `main.py` | **修改** | 集成 `UdpImuReceiver` 生命周期管理（创建/启动/信号连接/停止） |
| `Docs/Qt_Side_Summary.md` | **新增** | 本文档 |

## 新增模块详解

### 1. UdpImuReceiver (imu_receiver.py)

**职责**：独立线程接收来自 Unity IMUStreamer 的 UDP 二进制数据包，解析为结构化字典列表，通过 PyQt6 信号发射给 DataManager。

**核心设计**：
- **端口**: `30301`（与 EEG 的 30300 相邻区分）
- **线程模型**: 独立后台线程 `_receive_loop`，100ms socket timeout 保证干净退出
- **缓冲区**: 2MB socket 接收缓冲，降低丢包率
- **CRC-8 校验**: 复用 Unity 端的 CRC-8 查表法（多项式 `0xD5`），校验失败则丢弃整包
- **帧格式对齐**: 严格按 15 + 48×N 字节解析，长度不符则丢弃

**输出信号**：
```python
imu_data_received.emit(list)  # List[Dict]
# 每条字典结构:
{
    'unity_ts': float,    # Unity Time.realtimeSinceStartup
    'hw_ts': int,         # Rokid 硬件时间戳 (μs)
    'acc': [x, y, z],     # 加速度 (m/s²)
    'gyr': [x, y, z],     # 陀螺仪 (rad/s)
    'gnt': [x, y, z],     # 地磁计/姿态
    'mark': int,          # 事件标记 (默认0)
    'seq': int            # 包序号
}
```

### 2. DataManager IMU 扩展 (data_manager.py)

**新增内容**：

#### `start_recording` 中
- 打开 `{prefix}_imu.csv` 文件
- 写入表头: `UnityTimestamp,HW_Timestamp,AccX,AccY,AccZ,GyrX,GyrY,GyrZ,GntX,GntY,GntZ,Mark`

#### `stop_recording` 中
- 关闭 IMU 文件句柄

#### 新增槽函数 `write_imu_batch(packets: list)`
- PyQt6 `@pyqtSlot(list)` 装饰，支持跨线程信号连接
- 将每条 IMU 数据写入 CSV，时间戳保留 6 位小数
- 异常捕获，避免单条写入失败导致后续数据丢失

**存储文件结构示例**：
```
data/
└── <prefix>_20260515_143022/
    ├── <prefix>_config.json
    ├── <prefix>_events.json
    ├── <prefix>_ch0.csv  ~  ch5.csv   (EEG, 原有)
    └── <prefix>_imu.csv               (IMU, 新增)
```

### 3. main.py 集成

**生命周期管理**：
```python
# 初始化 (init_data_system)
self.imu_receiver = UdpImuReceiver(host='0.0.0.0', port=30301)
self.imu_receiver.start()

# 信号连接 (setup_data_connections)
self.imu_receiver.imu_data_received.connect(self.data_manager.write_imu_batch)
self.imu_receiver.error_occurred.connect(self.on_error_occurred)

# 退出清理 (closeEvent)
self.imu_receiver.stop()
```

## 端到端数据流验证

### Unity → PC 数据链路
```
Rokid IMU Sensor
    │
    ▼ Native API
Unity IMUStreamer.HandleIMUData()
    │ 10ms 批量打包
    ▼ UDP 30301 (二进制)
PC UdpImuReceiver._parse_imu_packet()
    │ PyQt Signal
    ▼ DataManager.write_imu_batch()
    │ CSV I/O (子线程)
    ▼ <prefix>_imu.csv
```

### 验证步骤
1. **Unity 端**: 确认 IMUStreamer 的 `serverIP` 为 PC 实际 IP
2. **PC 端**: 运行 page13，观察控制台输出 `IMU接收器已启动，监听 0.0.0.0:30301`
3. **开始实验**: 点击 "开始实验"，DataManager 创建 `_imu.csv`
4. **实时监控**: 实验进行中，使用以下 Python 脚本验证数据到达：
   ```python
   import struct, socket
   s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
   s.bind(('0.0.0.0', 30301))
   while True:
       data, _ = s.recvfrom(2048)
       if data[:2] == b'\xae\xae':
           count = data[4]
           print(f"收到IMU包: {count}条, 长度={len(data)}")
   ```
5. **实验结束后**: 检查 `_imu.csv` 是否有数据，时间戳是否连续

## 性能指标

| 指标 | 数值 | 说明 |
|------|------|------|
| IMU 接收端口 | 30301 | 与 EEG 30300 分离 |
| 发送周期 | 10ms | Unity 端打包周期 |
| 单帧最大条数 | 50 | 防止 UDP 分片 |
| 单条 IMU 大小 | 48 bytes | 紧凑二进制 |
| 单帧开销 | 15 bytes | 帧头(2)+序号(2)+条数(1)+Mark(1)+时间(8)+CRC(1) |
| 典型帧大小 | 63~111 bytes | 100Hz(1条)~200Hz(2条) |
| 带宽占用 | ~10 KB/s | 200Hz 场景下 |

## 与 Unity 端版本对应关系

| 组件 | Unity 端 (`pc-imu-bridge`) | Qt 端 (本改造) |
|------|---------------------------|---------------|
| IMU 发送 | `IMUStreamer.cs` | `UdpImuReceiver` |
| 帧头 | `0xAE 0xAE` | `0xAE 0xAE` |
| 字节序 | 大端 (Big Endian) | 大端解析 (`>`) |
| CRC | 多项式 `0xD5` | 多项式 `0xD5` |
| 端口 | 30301 (发送) | 30301 (接收) |
| Mark | uint8, 写入帧 | 解析后写入 CSV |

## 注意事项
1. **防火墙**: PC 端需确保 30301 端口未被防火墙阻断（UDP 入站）
2. **时间同步**: IMU 的 `UnityTimestamp` 与 EEG 的 `hardware_timestamp + sync_offset` 属于不同时间基准，后续分析时需注意对齐方式
3. **丢包检测**: 可通过 `seq` 字段检测 IMU 丢包（Unity 端递增，PC 端检查连续性）
4. **IMU 文件大小**: 200Hz 实验持续 1 小时约产生 ~30MB 的 `_imu.csv`
