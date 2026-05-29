# EEG / IMU / Events 时间戳同步时序图

```
时间轴 ──────────────────────────────────────────────────────────────────────────►

硬件端          ┌──────────────┐              ┌──────────────┐
                │  EEG 采样     │              │  IMU 采样     │
                │  (1kHz)      │              │  (435Hz)     │
                └──────┬───────┘              └──────┬───────┘
                       │ hw_ts (μs)                  │ hw_ts (ns)
                       │                             │ unity_ts (s)
                       ▼                             ▼
UDP传输         UDP包到达socket              UDP包到达socket
  (局域网)      (192.168.1.20:30300)        (AR眼镜:30301)
                       │                             │
                       │  ① time.time()              │  ④ time.time()
                       │  system_ts                  │  recv_pc_ts
                       ▼                             ▼
接收线程        ┌──────────────────┐        ┌──────────────────┐
                │ udp_receiver     │        │ imu_receiver     │
                │ _receive_loop    │        │ _receive_loop    │
                │                  │        │                  │
                │ sync_offset =    │        │ sync_offset =    │
                │ system_ts -      │        │ time.time() -    │
                │ hardware_ts      │        │ unity_ts         │
                │ (仅首包建立)      │        │ (仅首包/重启时)   │
                └──────┬───────────┘        └──────┬───────────┘
                       │                             │
                       │ data_received.emit()        │ imu_data_received.emit()
                       │ (EegDataPacket)             │ (List[Dict])
                       │                             │  含 recv_pc_ts 字段
                       ▼                             ▼
              ┌──── QueuedConnection ────┐  ┌── QueuedConnection ──┐
              │  (跨线程投递到            │  │  (跨线程投递到         │
              │   data_manager 线程)      │  │   data_manager 线程)  │
              └─────────────┬────────────┘  └──────────┬───────────┘
                            │                          │
                            ▼                          ▼
写入线程        ┌─────────────────────────────────────────────────────┐
(data_manager)  │                                                     │
                │  ② write_data_packet(packet)                        │
                │  ┌─────────────────────────────────────────┐        │
                │  │ ts = packet.hardware_timestamp           │        │
                │  │      + sync_offset                       │        │
                │  │      + i * 0.001                         │        │
                │  │                                         │        │
                │  │ CSV: [ts, value, marker, phase, trial]   │        │
                │  │       ↑                                  │        │
                │  │       └── ≈ ① 时刻的 PC 系统时间          │        │
                │  └─────────────────────────────────────────┘        │
                │                                                     │
                │  ⑤ write_imu_batch(packets)                         │
                │  ┌─────────────────────────────────────────┐        │
                │  │ base_pc_ts = packets[0]['recv_pc_ts']    │        │
                │  │ base_hw_ns = packets[0]['hw_ts']         │        │
                │  │                                         │        │
                │  │ FOR each pkt:                            │        │
                │  │   pc_ts = base_pc_ts                    │        │
                │  │         + (pkt.hw_ts - base_hw_ns)/1e9  │        │
                │  │                                         │        │
                │  │ CSV: [pc_ts, unity_ts, hw_ts, ...]       │        │
                │  │       ↑                                  │        │
                │  │       └── ≈ ④ 时刻的 PC 系统时间          │        │
                │  └─────────────────────────────────────────┘        │
                │                                                     │
                │  ③ 事件标记 (handle_event_marker)                    │
                │  ┌─────────────────────────────────────────┐        │
                │  │ _pending_events.append(无timestamp)      │        │
                │  │         ↓                                 │        │
                │  │ 下一个 EEG 数据行写入时:                    │        │
                │  │   ev["timestamp"] = ts (同 ②)            │        │
                │  │         ↓                                 │        │
                │  │ events.json 保存                          │        │
                │  │       ↑                                   │        │
                │  │       └── ≈ ② 时刻的 PC 系统时间           │        │
                │  └─────────────────────────────────────────┘        │
                └─────────────────────────────────────────────────────┘
                            │
                            ▼
                    ┌───────────────┐
                    │   CSV 文件     │
                    │               │
                    │ EEG ch0.csv:  │   Timestamp ≈ PC time (①处打标)
                    │ IMU imu.csv:  │   SystemTs ≈ PC time (④处打标)
                    │ Events json:  │   timestamp ≈ PC time (②处赋值)
                    │               │
                    │ 三者同一时钟域  │
                    └───────────────┘

关键设计:
  ● ①②③ 共享 EEG 的 sync_offset，时间戳同源
  ● ④⑤ 使用 recv_pc_ts (recvfrom 时打标)，与 ① 同为 socket 接收时刻
  ● HW_Timestamp 差分提供 IMU 包内亚毫秒精度
  ● QueuedConnection 的队列延迟不影响时间戳 (打标在接收线程)
```
