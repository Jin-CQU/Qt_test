# Page13: AR-机器人落地实验采集系统 (v2.2)

## 完成状态

✅ **Python上位机端已完成**：`page13.py` + `main.py` 修改
✅ **一键操作流程**：每个Trial仅需一次点击或按空格键
✅ **自动同步机制**：`cue_duration >= robot_delay` 保证SSVEP闪烁时机器人已在移动
✅ **数据全session保存**：非trial阶段数据也保存，通过Phase列筛选
⏳ **Unity端需最小改动**：增加 `experiment_control` 指令监听
⏳ **机器人协议待确认**：当前为模拟JSON广播，需替换为真实协议

---

## 文件变更

| 文件 | 操作 | 说明 |
|------|------|------|
| `page13.py` | 修改 | Page13主页面：简化操作流程 (v2.2)，删除R/S键，一键启动Trial |
| `main.py` | 修改 | 注册Page13、信号连接、导航按钮 |
| `BCI_AR_Robot_数据采集方案.md` | 修改 | 更新为v2.2操作流程和标记体系 |

---

## Page13 功能概览

### 界面布局

```
┌─────────────────────────────┬──────────────────────────────┐
│  【左侧：配置与监控】          │  【右侧：控制与状态】          │
│                              │                              │
│  被试姓名: [________]        │  ┌───────────────────────┐  │
│  保存路径: [浏览...]         │  │ Trial: 3 / 20         │  │
│                              │  │ Phase: STIM           │  │
│  实验参数:                   │  │ 目标: Forward (8Hz)   │  │
│  Cue:  [2.0] s              │  └───────────────────────┘  │
│  Stim: [5.0] s              │                              │
│  Rest: [2.0] s              │  [▶ 开始实验]               │
│  机器人延迟: [2.0] s        │  [▶ 开始下一个Trial]        │
│                              │  [⏹ 停止实验]               │
│  频率/Trial数:               │  [🤖机器人启动][🛑停止]      │
│  8Hz: [20]  9Hz: [20]       │                              │
│  10Hz:[20]  11Hz:[20]       │  EEG: ● 在线                │
│                              │  AR:  ● 在线 (1 clients)    │
│  ──────────────────────      │  Robot: 模拟模式             │
│  【6通道实时波形】            │                              │
│  ┌────┐ ┌────┐              │  [系统日志]                  │
│  │CH1 │ │CH2 │              │  [14:30:05] Trial 3 STIM..  │
│  └────┘ └────┘              │  [14:30:05] 机器人运动中...  │
│  ┌────┐ ┌────┐              │                              │
│  │CH3 │ │CH4 │              │                              │
│  └────┘ └────┘              │                              │
│  ┌────┐ ┌────┐              │                              │
│  │CH5 │ │CH6 │              │                              │
│  └────┘ └────┘              │                              │
└─────────────────────────────┴──────────────────────────────┘
```

### 核心功能

| 功能 | 状态 | 说明 |
|------|------|------|
| Trial序列生成 | ✅ | 4频率×N次，随机打乱 |
| 手动Trial触发 | ✅ | 实验员点击"开始下一个Trial"或按空格键 |
| Cue→Stim→Ready流程 | ✅ | 自动计时，Stim结束后进入READY等待 |
| Unity AR控制 | ✅ | 发送 `experiment_control` 指令 |
| 机器人启停 | ✅ | 平板App手动控制，上位机视觉同步 |
| 6通道波形监控 | ✅ | 复用page12的OptimizedChannelPlot |
| 事件Mark系统 | ✅ | session/trial/phase三级标记 + robot_start_moving估算 |
| 数据录制 | ✅ | 通过DataManager自动落盘，全session连续保存 |
| CUE≥机器人延迟约束 | ✅ | UI自动约束，确保Stim开始时机器人已在移动 |
| 空格键快捷键 | ✅ | 绑定"开始下一个Trial"按钮 |

---

## 实验流程 (v2.2 简化版)

```
[实验员点击"开始实验"]
        ↓
[生成Trial序列] → [启动数据录制] → [发送session_start Mark]
        ↓
[显示"准备就绪，点击开始Trial或按空格"]
        ↓
[实验员确认被试站稳 → 点击"开始Trial"或按空格 + 同步按平板前进键]
        ↓
┌─────────────────────────────────────────────┐
│ CUE (≥机器人延迟, 默认2s):                   │
│   - Unity显示"请注视目标X"                    │
│   - 发送Mark: trial_N_cue                   │
│   - 操作员同步按下平板App前进键               │
│   - 机器人利用CUE期间启动                    │
├─────────────────────────────────────────────┤
│ STIM (5s):                                   │
│   - Unity目标X开始闪烁                        │
│   - 发送Mark: trial_N_stim                  │
│   - 延迟估算: robot_start_moving            │
│   - SSVEP闪烁 + 机器人行走 同步! ★           │
│   - 被试: 注视目标 + 机器人带动行走            │
├─────────────────────────────────────────────┤
│ [Stim结束]                                   │
│   - Unity停止闪烁 (发rest指令)               │
│   - 发送Mark: trial_N_stim_end              │
│   - 上位机提示"请按平板停止按钮"              │
│   - 实验员: 辅助被试转身/回起点                │
│   - 操作员按平板停止按钮停止机器人             │
└─────────────────────────────────────────────┘
        ↓
[进入READY状态，等待操作员按空格或点击开始下一个Trial]
        ↓
[重复直到所有Trial完成]
        ↓
[发送session_end Mark] → [停止录制] → [保存数据]
```

---

## 一键操作流程 (v2.2)

### 背景

v2.2版本大幅简化了操作流程。操作员不再需要双手同时操作平板+键盘R/S键，每个Trial只需**一次操作**（点击按钮或按空格），同时按下平板App的前进键即可。

同步保证机制：`cue_duration` 的最小值被UI约束为 `robot_delay` 的值，确保Cue结束时（即Stim开始时）机器人已经开始移动。

### 操作方式

| 操作 | 上位机操作 | 平板操作 | 产生的标记 |
|------|-----------|----------|-----------|
| 开始Trial | 点击【开始下一个Trial】或按 **空格** | 同步按"前进"键 | `trial_N_cue` → `trial_N_stim` → `robot_start_moving` |
| 停止机器人 | — | 按"停止"键 | （无上位机标记，平板手动控制） |
| 继续下一个 | 点击【开始下一个Trial】或按 **空格** | 同步按"前进"键 | 同上 |

### 标记时间线 (per trial, v2.2)

核心: **操作员一键启动Trial, 利用cue_duration吸收机器人延迟, Stim开始时机器人已在移动**

```
T0 (操作员同步操作)       CUE (cue_duration ≥ robot_delay)     STIM (stim_duration)
←←←←←←←←←←←←←←←←←←←→   ←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←→   ←←←←←←←←←←←←←←←←←←←←←←→

trial_N_cue              T0时刻: CUE开始, 显示目标提示 (不闪烁)
                           操作员同步按: 上位机按钮/空格 + 平板前进键
                           
                         [~robot_delay 机器人启动延迟, 与CUE重叠]
                         
trial_N_stim             CUE结束 → STIM开始 (SSVEP闪烁)
                           robot_start_moving 估算标记
                           此时机器人已开始移动！← 同步保证
                           
                         [SSVEP闪烁 + 机器人行走, 全程重合]

trial_N_stim_end         STIM结束 → 发rest指令停止闪烁
                           上位机提示: "请按平板停止按钮，准备好后继续"
                           
                         [操作员按平板停止，辅助被试转身]
                         
                         [READY状态: 按空格/点击开始下一个Trial]
```

### 同步保证机制

```
条件: cue_duration >= robot_delay (UI强制约束)

T0          : 操作员按上位机按钮 + 平板前进键
T0 + 2s     : 机器人开始移动
T0 + 2s     : CUE结束 → STIM开始 (因为 cue_duration >= robot_delay)
              ↑
              └── 机器人移动与SSVEP闪烁同时或稍早开始！
```

如需**闪烁与移动尽可能精确同步**，将 `cue_duration` 设为与 `robot_delay` 相等的值（UI最小值）。

### 键盘快捷键

- **空格键**: 等同于点击"开始下一个Trial"按钮（仅在READY状态且按钮可用时响应）
- 焦点在输入框(QLineEdit/QSpinBox)中时，空格键正常输入，不触发快捷键

---

## 数据保存说明

### 保存范围

**全session连续保存**：从点击"开始实验"到实验结束，所有接收到的EEG数据都会被写入CSV文件。

每行数据包含 `Phase` 和 `Trial` 列，可用于后处理筛选：

```python
import pandas as pd
df = pd.read_csv("ssvep_experiment_xxx_ch0.csv")

# 只取STIM阶段的数据
stim_data = df[df["Phase"] == "stim"]

# 只取特定Trial的STIM数据
trial_3_stim = df[(df["Trial"] == 3) & (df["Phase"] == "stim")]
```

### 事件标记文件

同时生成 `_events.json` 文件，记录所有事件的时间戳和元数据：

```json
[
  {"name": "trial_1_cue", "timestamp": 1715689200.123, "trial": 1, "phase": "cue", ...},
  {"name": "trial_1_stim", "timestamp": 1715689202.123, "trial": 1, "phase": "stim", ...},
  {"name": "trial_1_robot_start_moving", "timestamp": 1715689202.123, "trial": 1, "estimated": true, ...},
  {"name": "trial_1_stim_end", "timestamp": 1715689207.123, "trial": 1, "phase": "stim", ...}
]
```

---

## Unity端需做的最小改动

当前Page13向Unity发送的指令格式不变：

```json
// 1. 配置频率 (Unity BCIClient已支持)
{"type":"config", "cooldown":3.0, "targets":[
    {"label":"Forward","freq":8.0,"phase":0.0},
    {"label":"Right","freq":9.0,"phase":0.25},
    {"label":"Back","freq":10.0,"phase":0.5},
    {"label":"Left","freq":11.0,"phase":0.75}
]}

// 2. 实验阶段控制 (需要Unity新增支持)
{"type":"experiment_control", "action":"cue", "target_idx":0, "label":"Forward"}
{"type":"experiment_control", "action":"stim", "target_idx":0, "label":"Forward", "duration":5.0}
{"type":"experiment_control", "action":"rest"}
{"type":"experiment_control", "action":"stop_all"}
```

**或者更简单**：直接修改现有的 `BCIClient.cs`，在 `HandleCommand` 中增加对 `experiment_control` 的支持。

---

## 机器人协议替换指南

当前Page13中的机器人指令是模拟JSON格式，仅用于网络调试和压力测试。

**拿到L100真实协议后，只需修改 `UnityRobotBridge.send_robot_command()` 方法。**

---

## 运行方法

```bash
cd D:\1.版本管理\3.实验代码\Qt_test\Qt_test

# 激活虚拟环境
.venv\Scripts\activate

# 运行主程序
python main.py
```

然后在左侧导航栏点击 **store.png 图标**（最下面新增的按钮）进入Page13。

---

## 待确认事项

1. **L100机器人通信协议** — 决定 `send_robot_command()` 的具体实现
2. **Rokid Max2刷新率** — 90Hz还是120Hz？决定刺激频率精度
3. **Unity端是否增加 `experiment_control` 支持** — 如果不改Unity，Page13的AR控制指令会被Unity忽略（Unity只会闪烁所有目标）

---

## 下一步建议

1. **本周**：用新方案试跑3-5个trial，验证一键操作流程和同步效果
2. **实验前**：标定机器人的实际延迟，确认 `robot_delay` 参数准确
3. **并行**：联系机器人厂商获取通信协议文档
4. **后续**：改Unity端支持 `experiment_control`，联调完整流程
5. **分析阶段**：参考 `BCI_AR_Robot_数据采集方案.md` 中的数据分析策略
