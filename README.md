# EEG 实验系统文档

## 项目概述

这是一个基于 PyQt6 的脑电（EEG）实验系统，支持实时数据采集、多通道数据记录和事件标记。系统通过 UDP 接收硬件设备的 EEG 数据，并提供11个实验任务页面，包括N-Back、EOG（眼电）、SSVEP（稳态视觉诱发电位）等多种认知实验范式。

### 主要功能

- **实时 EEG 数据可视化**：使用 PyQtGraph 实时显示 8 通道脑电波形
- **多通道数据记录**：自动为每个通道创建独立的 CSV 文件
- **事件标记系统**：记录实验过程中的关键时间点（刺激、响应、超时等）
- **自动/手动录制**：支持实验自动录制（Page3/5/6/10/11）和 Page9 手动录制
- **自定义存储路径**：每个实验页面可自定义数据保存位置
- **无空值策略**：事件标记附加到实际数据行，确保数据完整性
- **SSVEP实验**：支持4个固定频率刺激（6/8/10/12Hz），0.01秒精度控制
- **EOG实验**：支持6种眼部动作，完整的Run-Trial结构

### 技术栈

- **Python 3.11+**
- **PyQt6 6.4.2** - GUI 框架
- **PyQtGraph** - 高性能实时绘图
- **UDP Socket** - 数据接收（192.168.1.20:30300）
- **Threading** - 多线程数据处理

---

## 目录结构

```
Qt_test/
├── main.py                 # 主程序入口 (885行)
├── data_manager.py         # 数据管理器（核心）
├── udp_receiver.py         # UDP 数据接收器
├── page1.py ~ page11.py    # 11个实验任务页面
│   ├── page1.py           # 简单认知任务
│   ├── page2.py           # 基础实验
│   ├── page3.py           # N-Back实验（自动录制）
│   ├── page4.py           # 认知测试
│   ├── page5.py           # 自动录制实验
│   ├── page6.py           # 心算实验（自动录制）
│   ├── page7.py           # 刺激与响应
│   ├── page8.py           # 认知任务
│   ├── page9.py           # 实时波形显示与配置（手动录制）
│   ├── page10.py          # EOG眼电实验（自动录制）
│   └── page11.py          # SSVEP稳态视觉诱发电位实验（自动录制）
├── config/
│   └── app_config.json     # 应用配置文件
├── logs/                   # 日志文件目录
├── styles/
│   └── styles.qss          # Qt 样式表
├── ui/                     # UI 文件
├── util/                   # 工具模块
│   ├── EEGReceiver.py
│   └── TCPClientSide.py
├── resources/              # 资源文件
│   └── eog_images/        # EOG实验图像
└── README.md               # 本文档
```

---

## 快速开始

### 安装依赖

```bash
pip install PyQt6 PyQt6-sip pyqtgraph
```

### 运行程序

```bash
python main.py
```

### 配置 UDP 接收器

默认配置：
- **IP 地址**: 192.168.1.20
- **端口**: 30300
- **采样率**: 1000Hz
- **通道数**: 4 个活跃通道（0-3）

---

## 核心模块说明

### 1. 数据管理器 (data_manager.py)

#### 核心功能

**多通道文件存储**
- 每个通道独立保存为 CSV 文件
- 文件命名格式：`{experiment}_{participant}_{timestamp}_ch{N}.csv`
- 自动创建：只为实际接收到数据的通道创建文件

**事件标记系统**
- 事件附加到数据行，无空值
- 支持事件缓存（在文件创建前）
- 自动同步到所有通道文件

**线程安全**
- 使用 `threading.RLock` 确保多线程安全
- 支持高频数据写入（100 packet/s）

#### 主要方法

```python
# 开始录制
data_manager.start_recording(directory, filename)

# 停止录制
data_manager.stop_recording()

# 添加事件标记
data_manager.add_event_marker(
    event_name='trial_1_stimulus',
    phase='experiment',
    page_name='Page6_MentalCalculation',
    metadata={'trial': 1, 'reaction_time': 1.234}
)

# 写入数据包
data_manager.write_data_packet(packet)
```

#### 文件输出

**CSV 文件**（每个通道）：
```csv
hardware_timestamp,system_timestamp,channel_0,event_marker,experiment_phase,page_name,trial_number
14026.980,1762690919.980,-5.720,,idle,Page6_MentalCalculation,-1
14026.982,1762690919.982,-6.056,preparation_start,preparation,Page6_MentalCalculation,-1
14036.994,1762690929.994,-8.552,trial_1_stimulus,experiment,Page6_MentalCalculation,1
14037.228,1762690930.228,-8.897,trial_1_response,experiment,Page6_MentalCalculation,1
```

**JSON 配置文件**：
```json
{
  "experiment_name": "mental_calculation",
  "participant_id": "WZJ",
  "page_name": "Page6_MentalCalculation",
  "start_time": 1762690919.123,
  "end_time": 1762690960.456
}
```

**JSON 事件文件**：
```json
[
  {
    "event_name": "trial_1_stimulus",
    "system_timestamp": 1762690929.994,
    "hardware_timestamp": 14036.994,
    "experiment_phase": "experiment",
    "page_name": "Page6_MentalCalculation",
    "trial_number": 1,
    "metadata": {
      "loop": 1,
      "trial": 1,
      "expression": "45 + 23",
      "displayed_result": 68,
      "is_correct": true
    }
  }
]
```

---

### 2. UDP 接收器 (udp_receiver.py)

#### 数据格式

**多通道数据包**（188 字节）：
- 包含 4 个通道的数据（channel 0-3）
- 每个通道 47 字节
- 每包 10 个采样点

**硬件时间戳**：
- 格式：uint64 微秒
- 转换：`timestamp_seconds = uint64_value / 1000000.0`

#### 数据流

```
硬件设备 → UDP (192.168.1.20:30300) → udp_receiver.py → data_manager.py → CSV 文件
         (100 packet/s)                 (解析)            (写入)           (存储)
```

---

## 事件标记系统

### 无空值策略

**核心机制**：事件标记不单独写入行，而是附加到下一个数据包的第一个采样点。

#### 工作流程

```
1. 调用 add_event_marker('trial_1_stimulus')
   ↓
2. 事件加入 pending_markers 队列
   ↓
3. 下一个数据包到达
   ↓
4. 取出事件标记，附加到第一个采样点
   ↓
5. 写入数据行（包含真实 EEG 数据 + 事件标记）
```

#### 优势

✅ **无空值** - 通道数据列始终有实际 EEG 数据  
✅ **数据完整** - 每行包含完整信息  
✅ **分析友好** - 不需要处理 NaN 或空值  
✅ **文件更小** - 减少单独的事件标记行  

#### 时间精度

- **CSV 中的时间**：有最多 10ms 的滞后（数据包间隔）
- **JSON 中的时间**：精确到微秒
- **推荐**：科研分析使用 JSON 文件中的精确时间戳

---

## 实验页面说明

### Page6 - 心算实验（示例）

#### 实验流程

```
1. 准备阶段 (10秒倒计时) → preparation_start
2. 实验开始 → experiment_actual_start
3. Loop 1 → loop_1_start
   ├─ Trial 1: 显示算式 → trial_1_stimulus
   │          用户响应 → trial_1_response (或 trial_1_timeout)
   ├─ Trial 2: ...
   └─ Trial N
4. Loop 结束 → loop_1_end
5. 休息阶段 (10秒) → rest_after_loop_1
6. Loop 2 → ...
7. 实验结束倒计时 → experiment_ending
8. 停止录制 → experiment_end
```

#### 事件标记详解

##### 1. preparation_start - 准备阶段开始
- **触发**: 点击"Start Calculation"后
- **元数据**: `{"countdown_duration": 10}`

##### 2. experiment_actual_start - 实验正式开始
- **触发**: 准备倒计时结束
- **元数据**: `{"total_loops": 6, "trials_per_loop": 10, "delay_per_trial": 4.0}`

##### 3. loop_N_start - 循环开始
- **触发**: 每轮循环开始前
- **示例**: `loop_1_start`, `loop_2_start`

##### 4. trial_N_stimulus - 题目显示 ⭐
- **触发**: 题目显示在屏幕上
- **元数据**: `{"loop": 1, "trial": 5, "expression": "45 + 23", "displayed_result": 68, "is_correct": true}`
- **重要性**: ERP 分析的关键时间点

##### 5. trial_N_response - 用户响应 ⭐
- **触发**: 用户按键时
- **元数据**: `{"user_answer": "correct", "is_correct": true, "reaction_time": 1.234}`
- **重要性**: 包含反应时间数据

##### 6. trial_N_timeout - 超时未响应
- **触发**: 题目时间耗尽，用户未响应
- **元数据**: `{"timeout_duration": 4.0}`

##### 7. loop_N_end - 循环结束
- **触发**: 每轮循环完成
- **元数据**: `{"total_trials": 10, "correct_count": 8, "accuracy": 0.800}`

##### 8. rest_after_loop_N - 休息阶段
- **触发**: 循环结束后
- **元数据**: `{"rest_duration": 10, "next_loop": 2}`

##### 9. experiment_ending - 结束倒计时
- **触发**: 最后一轮结束后
- **元数据**: `{"countdown_duration": 10}`

---

## 数据分析指南

### 方法 1：使用 CSV（简单快速）

适用于对时间精度要求不高的场景（10ms 误差可接受）。

```python
import pandas as pd

# 读取 CSV
df = pd.read_csv('mental_calculation_WZJ_20251109_ch0.csv')

# 提取所有事件
events = df[df['event_marker'] != '']

# 提取特定事件
stimulus_events = df[df['event_marker'].str.contains('stimulus')]

# 时间锁定分析
for idx, event in stimulus_events.iterrows():
    event_time = event['hardware_timestamp']
    # 提取事件前后 1 秒的数据
    window = df[(df['hardware_timestamp'] >= event_time - 1) & 
                (df['hardware_timestamp'] <= event_time + 1)]
    # 进行 ERP 分析
```

### 方法 2：使用 JSON（精确时间）⭐ 推荐

适用于需要精确事件时间的科研分析（微秒级）。

```python
import pandas as pd
import json

# 读取 CSV（EEG 数据）
df = pd.read_csv('mental_calculation_WZJ_20251109_ch0.csv')

# 读取 JSON（精确事件时间）
with open('mental_calculation_WZJ_20251109_events.json', 'r') as f:
    events = json.load(f)

# 使用 JSON 中的精确时间戳
for event in events:
    if 'stimulus' in event['event_name']:
        # 精确事件时间
        event_time = event['hardware_timestamp']
        
        # 提取事件前后数据
        window = df[(df['hardware_timestamp'] >= event_time - 0.2) & 
                    (df['hardware_timestamp'] <= event_time + 1.0)]
        
        # ERP 分析（-200ms 到 +1000ms）
        baseline = window[window['hardware_timestamp'] < event_time]
        response = window[window['hardware_timestamp'] >= event_time]
```

### 方法 3：多通道分析

```python
import pandas as pd
import numpy as np

# 读取所有通道
channels = []
for ch in range(4):
    df = pd.read_csv(f'mental_calculation_WZJ_20251109_ch{ch}.csv')
    channels.append(df)

# 提取事件时间（从第一个通道）
stimulus_times = channels[0][
    channels[0]['event_marker'].str.contains('stimulus', na=False)
]['hardware_timestamp'].values

# 对所有通道进行 ERP 分析
for stim_time in stimulus_times:
    erp_data = []
    for ch_df in channels:
        window = ch_df[
            (ch_df['hardware_timestamp'] >= stim_time - 0.2) & 
            (ch_df['hardware_timestamp'] <= stim_time + 1.0)
        ][f'channel_{len(erp_data)}'].values
        erp_data.append(window)
    
    # erp_data 形状: (4 channels, time_points)
    erp_array = np.array(erp_data)
```

---

## 自动录制与手动录制

### 自动录制（Page3, Page5, Page6, Page10, Page11）

**触发条件**：点击实验开始按钮时自动开始录制，实验结束时自动停止。

- **Page3 (N-Back)**：工作记忆测试，自动录制N-Back任务
- **Page5**：自动录制认知实验
- **Page6 (心算)**：数学计算任务，自动记录算式和反应时间
- **Page10 (EOG)**：眼电信号采集，自动记录Run-Trial结构和眼部动作
- **Page11 (SSVEP)**：稳态视觉诱发电位，4个频率刺激，自动记录试验序列

```python
# 在实验页面中
def start_experiment(self):
    # 启动自动录制
    main_window = self.window()
    if hasattr(main_window, 'start_auto_recording'):
        main_window.start_auto_recording(
            experiment_name="mental_calculation",
            participant_id=self.name,
            page_name="Page6_MentalCalculation",
            storage_path=self.storage_path  # 自定义路径
        )
    
    # 实验逻辑...

def end_experiment(self):
    # 停止自动录制
    main_window = self.window()
    if hasattr(main_window, 'stop_auto_recording'):
        main_window.stop_auto_recording()
```

### 手动录制（Page9）

**用户控制**：提供"开始录制"和"停止录制"按钮，用户手动控制录制过程。

```python
# Page9 的录制控制
def start_manual_recording(self):
    if self.data_manager:
        self.data_manager.start_recording(
            directory=self.storage_path,
            filename=f"manual_recording_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )

def stop_manual_recording(self):
    if self.data_manager:
        self.data_manager.stop_recording()
```

---

## 自定义存储路径

每个实验页面都支持自定义数据存储路径。

### 默认路径

配置文件 `config/app_config.json`：
```json
{
  "storage": {
    "data_directory": "data/experiments"
  }
}
```

### 页面级自定义

在每个实验页面（Page3, Page5, Page6）中：

1. **浏览按钮**：点击选择目录
2. **路径显示**：显示当前选择的路径
3. **保存到选择的路径**：实验数据自动保存到该路径

```python
def browse_storage_path(self):
    directory = QFileDialog.getExistingDirectory(
        self,
        "选择数据存储目录",
        self.storage_path,
        QFileDialog.Option.ShowDirsOnly
    )
    if directory:
        self.storage_path = directory
        self.storage_path_label.setText(directory)
```

---

## 性能优化

### 实时绘图优化

```python
# 降低更新频率
UPDATE_INTERVAL = 50  # 每 50 个数据包更新一次

# 数据降采样
if len(buffer) > MAX_POINTS:
    step = len(buffer) // MAX_POINTS
    buffer = buffer[::step]

# 禁用抗锯齿
plot_widget.setAntialiasing(False)

# 裁剪数据
plot_item.setClipToView(True)
```

### 数据写入优化

```python
# 批量写入
if self.total_data_packets % 1000 == 0:
    self.force_flush()

# 限制每包写入点数
max_points = 10  # 每包最多 10 个采样点
data_to_write = packet.data[:max_points]
```

---

## 常见问题

### Q1: 为什么生成的文件数量比预期少？

**A**: 系统采用**延迟创建策略**，只为实际接收到数据的通道创建文件。如果硬件只发送 4 个通道的数据，则只生成 4 个 CSV 文件（而不是 8 个）。

### Q2: CSV 中的事件时间与实际时间有误差吗？

**A**: 是的，有最多 **10ms** 的滞后。事件标记附加到下一个数据包，而数据包间隔为 10ms。对于 ERP 分析（时间窗口通常为 -200ms ~ +1000ms），这个误差是完全可接受的。如需精确时间，请使用 JSON 文件中的时间戳。

### Q3: 如何确保所有事件都被记录？

**A**: 系统使用**事件缓存机制**。如果事件发生时还没有通道文件创建，事件会被缓存。一旦第一个通道文件创建，所有缓存事件会被写入。

### Q4: 为什么 channel_X 列没有空值？

**A**: 采用**无空值策略**。事件标记不再单独写入行，而是附加到包含真实 EEG 数据的行中，确保每行都有完整的通道数据。

### Q5: 如何添加自定义事件标记？

**A**: 在实验逻辑中调用：
```python
main_window = self.window()
if hasattr(main_window, 'data_manager'):
    main_window.data_manager.add_event_marker(
        event_name='custom_event',
        phase='experiment',
        page_name='Page_CustomExperiment',
        metadata={'key': 'value'}
    )
```

### Q6: 反应时间的计算精度如何？

**A**: 反应时间使用 Python 的 `time.time()` 计算，精度取决于系统时钟，通常为微秒级。示例：
```python
import time
self.trial_start_time = time.time()
# ... 用户响应
response_time = time.time()
reaction_time = response_time - self.trial_start_time
```

### Q7: SSVEP实验的频率控制精度如何？

**A**: Page11 SSVEP实验支持0.01秒（10毫秒）精度控制：
- 使用 `QDoubleSpinBox` 替代 `QSpinBox`
- 设置 `setDecimals(2)` 实现两位小数
- 试验时长范围：0.10秒 - 60.00秒
- 试验间隔范围：0.00秒 - 30.00秒
- 支持精确到0.01秒的定时器控制

### Q8: SSVEP实验支持哪些刺激频率？

**A**: Page11 SSVEP实验预设4个固定频率：
- **6Hz** - 左上角位置
- **8Hz** - 右上角位置
- **10Hz** - 左下角位置
- **12Hz** - 右下角位置

每个频率的试验数量可独立配置（0-20个），支持随机或固定顺序呈现。

### Q9: EOG实验支持哪些眼部动作？

**A**: Page10 EOG实验支持6种眼部动作：
- 向上看 (look_up)
- 向下看 (look_down)
- 向左看 (look_left)
- 向右看 (look_right)
- 眨眼两次 (blink_2)
- 眨眼三次 (blink_3)

每个动作类型可独立配置数量，支持Run-Trial结构，每个Run包含多个Trial。

---

## 系统架构

### 数据流图

```
硬件 EEG 设备
    ↓ UDP (100 packet/s, 1000Hz sampling)
UDP Receiver (udp_receiver.py)
    ↓ EegDataPacket
Main Window (main.py)
    ↓ Signal/Slot
Data Manager (data_manager.py)
    ├─→ CSV Files (per channel)
    ├─→ JSON Config File
    └─→ JSON Events File
```

### 线程模型

```
主线程 (GUI)
├─ 实验页面逻辑
└─ 实时绘图更新

UDP 接收线程
├─ Socket 接收
├─ 数据解析
└─ 信号发射

数据写入
└─ 使用 RLock 保证线程安全
```

---

## 扩展开发

### 添加新的实验页面

1. **创建页面文件**：`page10.py`
2. **继承 QWidget**
3. **添加实验逻辑**
4. **集成自动录制**：

```python
class Page10Widget(QWidget):
    def start_experiment(self):
        # 启动自动录制
        main_window = self.window()
        if hasattr(main_window, 'start_auto_recording'):
            main_window.start_auto_recording(
                experiment_name="new_experiment",
                participant_id=self.name,
                page_name="Page10_NewExperiment",
                storage_path=self.storage_path
            )
        
        # 添加事件标记
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                'experiment_phase_1',
                'experiment',
                'Page10_NewExperiment',
                metadata={'param': 'value'}
            )
```

5. **在 main.py 中注册页面**

### 自定义事件标记

遵循命名规范：
- 小写字母 + 下划线
- 包含阶段信息（loop_N, trial_N）
- 描述性强（stimulus, response, timeout）

### 元数据设计

```python
metadata = {
    'trial': 1,                    # 试次编号
    'reaction_time': 1.234,        # 反应时间（秒）
    'accuracy': 0.85,              # 准确率
    'condition': 'hard',           # 实验条件
    'custom_param': 'value'        # 自定义参数
}
```

---

## 故障排除

### 问题：UDP 无法接收数据

**检查清单**：
1. 硬件设备是否开启
2. IP 地址和端口是否正确（192.168.1.20:30300）
3. 防火墙是否阻止 UDP 连接
4. 网络连接是否正常

**解决方案**：
```python
# 在 udp_receiver.py 中启用调试日志
self.logger.setLevel(logging.DEBUG)
```

### 问题：实时绘图卡顿

**优化方案**：
1. 增加更新间隔：`UPDATE_INTERVAL = 100`
2. 减少显示点数：`MAX_DISPLAY_POINTS = 1000`
3. 启用降采样
4. 关闭抗锯齿

### 问题：CSV 文件损坏

**预防措施**：
1. 确保磁盘空间充足
2. 不要在录制时强制关闭程序
3. 定期调用 `force_flush()` 刷新缓冲区

**恢复方法**：
- CSV 文件是文本格式，可手动修复
- 使用 JSON 事件文件作为备份

---

## 版本历史

### v4.0 (2025-11-16) - 当前版本
- ✅ 添加 Page11 SSVEP稳态视觉诱发电位实验
- ✅ 支持4个固定频率刺激（6/8/10/12Hz）
- ✅ 实现0.01秒（10毫秒）高精度时长控制
- ✅ 集成完整的事件标记系统和自动数据记录
- ✅ 支持随机/固定顺序的试验呈现

### v3.0 (2025-11-09)
- ✅ 实现无空值事件标记策略
- ✅ 优化通道文件创建机制（延迟创建 + 事件缓存）
- ✅ 添加 Page6 心算实验的详细事件标记
- ✅ 支持每个实验页面自定义存储路径
- ✅ 硬件时间戳修复（微秒转换）

### v2.0
- ✅ 多通道分文件存储
- ✅ 事件标记系统
- ✅ 自动/手动录制功能

### v1.0
- ✅ 基础 UDP 接收
- ✅ 实时波形显示
- ✅ 单文件数据记录

---

## 贡献指南

欢迎提交 Issue 和 Pull Request！

### 开发环境设置

```bash
# 克隆仓库
git clone https://github.com/liaoyizhi123/Qt_test.git

# 安装依赖
pip install -r requirements.txt

# 运行测试
python -m pytest tests/
```

---

## 许可证

本项目遵循 MIT 许可证。

---

## 联系方式

- **项目仓库**: https://github.com/liaoyizhi123/Qt_test
- **问题反馈**: 请在 GitHub Issues 中提交

---

**最后更新**: 2025年11月16日
**文档版本**: 4.0 - 新增SSVEP实验支持
