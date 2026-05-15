# BCI-AR-Robot 联合实验数据采集方案 (v2.2)

## 1. 背景与问题

### 1.1 实验系统组成

| 组件 | 功能 | 通信方式 | 时间精度 |
|------|------|----------|----------|
| **Python上位机 (page13)** | EEG数据采集+实验控制+事件标记 | — | 毫秒级 (QTimer) |
| **Unity AR (Rokid Max2)** | SSVEP视觉刺激呈现 (4方向/4频率) | UDP 40400 | 帧级 (90/120Hz) |
| **下肢外骨骼机器人** | 带动被试行走 | 平板App手动控制 | 秒级延迟 (~2s) |
| **脑电采集设备 (ESP32)** | 6通道EEG数据 | UDP -> PC | 毫秒级 (1000Hz采样) |

### 1.2 核心矛盾

**问题1: 机器人执行延迟 (~2s)**

下肢外骨骼机器人从接收到"前进"指令到电机启动、克服惯性、实际带动人体运动，存在约2秒的机械延迟。这个延迟是硬件固有的，无法从软件层面消除。

**问题2: 机器人控制未与上位机打通**

机器人目前只能通过平板App手动控制，上位机的UDP指令不被机器人解析。这意味着：
- 需要一个操作员在上位机点击"开始Trial"（或按空格键）
- 同时需要同一个人在平板上按启动键
- 两个操作的时间差应尽量小（目标 <100ms）

### 1.3 方案设计原则

既然无法消除延迟，核心思路变为：**利用cue_duration吸收机器人延迟，让SSVEP闪烁开始时机器人已在移动**。具体原则：

1. **一键操作**：每个Trial仅需一次上位机操作（点击按钮或按空格），大幅降低操作复杂度
2. **延迟吸收**：`cue_duration >= robot_delay`，确保Stim开始时机器人已经开始移动
3. **估算标记保留**：保留 `robot_start_moving` 估算标记（基于trial_cue时刻 + robot_delay），便于分析
4. **全session保存**：所有EEG数据连续保存，通过Phase列筛选有效段
5. **操作员只需管平板**：机器人停止完全由操作员在平板App上控制，上位机不做干预

---

## 2. 事件标记体系

### 2.1 完整标记时间线 (per trial) — v2.2 简化版

核心设计思路: **操作员一键启动Trial, CUE阶段吸收机器人延迟, Stim开始时机器人已在移动**。
`cue_duration` 的最小值被强制约束为 `robot_delay`，确保同步。

```
═══════════════════════════════════════════════════════════════════
T0 (操作员同步)        CUE (cue_duration ≥ robot_delay)    STIM (stim_duration)
←←←←←←←←←←←←←←←←←←←→  ←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←←→  ←←←←←←←←←←←←←←←←←←←←←→
                                                                    
t ≈ T0               trial_N_cue               CUE阶段开始
                       ├─ Unity: 显示目标提示 (不闪烁)
                       ├─ 上位机: "⚡ 请同步按下平板前进键"
                       └─ 操作员: 一手按上位机按钮/空格, 一手按平板前进
                       
     [~robot_delay 机器人启动延迟, 与CUE重叠]

t ≈ T0+cue_duration  trial_N_stim              STIM开始 (SSVEP t=0)
（CUE结束）            ├─ Unity: 目标开始闪烁
    ↑                  ├─ robot_start_moving 自动估算标记
    ↑                  ├─ 此时机器人已开始移动！← 同步保证
    ↑                  └─ 上位机: "🏃 SSVEP闪烁 + 机器人运动中"

t = T0+cue+stim      trial_N_stim_end          STIM结束
                       ├─ Unity: 停止闪烁 (rest指令)
                       ├─ 上位机: "请按平板停止按钮，准备好后继续"
                       └─ 操作员: 按平板停止, 辅助被试转身

                       [READY状态, 等待操作员按空格/点击开始下一个Trial]

═══════════════════════════════════════════════════════════════════

关键优势: 
- 操作简化: 每个Trial仅需一次上位机操作 + 一次平板操作
- 同步保证: cue_duration >= robot_delay, Stim开始时机器人已在移动
- SSVEP有效数据 = stim_duration (完整)
- 机器人延迟被CUE阶段完全吸收, 不占用STIM时间
```

### 2.2 标记详细说明

| 标记名称 | 触发方式 | 时间精度 | 用途 |
|----------|----------|----------|------|
| `trial_N_cue` | 自动 (点击按钮/空格时) | ±10ms | Cue阶段开始, 被试看到提示, 机器人指令发出 |
| `trial_N_stim` | 自动 (Cue定时器到期) | ±10ms | **SSVEP分析的t=0参考点** |
| `robot_start_moving` | 自动 (基于trial_N_cue + robot_delay) | ±延迟估算误差 | **运动相关分析的t=0参考点** |
| `trial_N_stim_end` | 自动 (Stim定时器到期) | ±10ms | SSVEP刺激结束 |
| `session_start` | 自动 (实验开始) | ±10ms | 整个实验的开始 |
| `session_end` | 自动 (实验结束) | ±10ms | 整个实验的结束 |
| `session_aborted` | 自动 (手动停止) | ±10ms | 实验中止 |

**v2.2删除的标记**（与v2.1相比）：
- ❌ `robot_start_triggered` — 不再需要键盘R键人工标记
- ❌ `robot_stop_triggered` — 不再需要键盘S键人工标记
- ❌ `robot_stop_moving` — 机器人停止由平板手动控制，上位机不干预
- ❌ `trial_N_rest` — 取消自动REST阶段，Stim结束后直接进入READY等待

### 2.3 标记的JSON数据结构

```json
// 视觉刺激事件 (自动, 精确)
{
  "event_type": "trial_3_stim",
  "timestamp": 1715689234.123456,
  "data": {
    "trial": 3,
    "target_idx": 0,
    "label": "Forward",
    "frequency": 8.0
  }
}

// 机器人运动估算事件 (自动, 标记为estimated)
{
  "event_type": "trial_3_robot_start_moving",
  "timestamp": 1715689236.123456,
  "data": {
    "trial": 3,
    "estimated": true,
    "robot_delay": 2.0,
    "note": "基于操作员同步操作时刻 + robot_delay 估算"
  }
}
```

---

## 3. 实验操作流程

### 3.1 实验准备

1. 启动Python上位机 `python main.py`
2. 进入Page13 (AR-Robot实验)
3. 确认以下连接状态均为绿色/在线:
   - EEG: ● 在线 (有数据流入)
   - AR: ● 在线 (Unity心跳正常)
4. 打开平板上的机器人控制App, 确认可以正常控制机器人前进/停止
5. 设置实验参数:
   - Cue时长: **≥ 机器人延迟** (UI强制约束, 默认2.0s)
   - Stim时长: 5.0s (推荐, 给运动和SSVEP都留足时间)
   - **机器人延迟: 2.0s** (根据实测调整)
6. 点击 **📡 发送频率配置** 按钮, 将频率和相位配置发送给Unity

### 3.2 每个Trial的操作步骤

```
Step 1: 操作员确认被试在机器人上站稳
        点击上位机 [▶ 开始下一个Trial] 按钮 或 按【空格键】
        【同步】一手按平板App "前进"按钮
        ↓
Step 2: [CUE阶段 自动开始]
        Unity显示目标提示 (如 "请注视 Forward"), 不闪烁
        上位机显示 "⚡ 请同步按下平板前进键"
        机器人利用CUE期间启动
        ↓
Step 3: [STIM阶段自动开始] SSVEP闪烁 + 机器人行走 同步!
        上位机显示 "🏃 SSVEP闪烁 + 机器人运动中"
        被试注视闪烁目标, 机器人带动行走
        操作员观察被试状态
        ↓
Step 4: [STIM阶段自动结束] Unity停止闪烁
        上位机显示 "Trial完成 | 请按平板停止按钮 | 准备好后按空格继续"
        操作员按平板App "停止"按钮
        实验员辅助被试转身/回起点
        ↓
Step 5: [READY状态]
        操作员确认被试准备好后
        按【空格键】或点击 [▶ 开始下一个Trial] → 回到 Step 1
```

### 3.3 操作员注意事项

- **同步是关键**: 按下上位机按钮/空格的同时按下平板前进键，两者时间差应 <100ms
- **Cue时长 ≥ 机器人延迟**: UI已强制约束，无需手动检查。如需精确同步，将cue设为等于robot_delay
- **Stim结束后按平板停止**: 上位机只提示，不干预，操作员自行决定何时按平板停止
- **被试安全优先**: 如果被试不稳或出现异常，立即按平板停止按钮，然后点击上位机"停止实验"
- **实操建议**: 将平板放在PC键盘旁边，方便一手操作平板，一手操作键盘空格键

---

## 4. 数据分析策略

### 4.1 分析维度与时间锁定点

```
┌────────────────────────────────────────────────────────────────┐
│ 分析维度                    │ 时间锁定参考点                    │
├────────────────────────────────────────────────────────────────┤
│ SSVEP响应 (频谱/信噪比)      │ trial_N_stim                     │
│ 运动相关电位 (ERD/ERS)       │ robot_start_moving (估算)        │
│ SSVEP+运动耦合分析           │ trial_N_stim (视觉)              │
│                              │ + robot_start_moving (运动)      │
│ 操作员同步精度评估           │ trial_N_cue (上位机) vs          │
│                              │   robot_start_moving (平板延迟)  │
└────────────────────────────────────────────────────────────────┘
```

### 4.2 SSVEP分析 (以 trial_N_stim 为t=0)

SSVEP分析使用精确的STIM开始时刻。由于 `cue_duration >= robot_delay`，STIM开始时机器人已在移动：

```python
# 伪代码: SSVEP epoch提取
for trial in trials:
    t0 = events[trial]['trial_stim']  # 精确, Unity即时响应
    eeg_data = raw_eeg[t0 : t0 + stim_duration]
    
    # 全程都是视觉+运动数据 (因为机器人已在移动)
    # 如需分离纯视觉期 (如有), 可用 robot_start_moving 对齐:
    robot_delay_offset = events[trial]['robot_start_moving'] - t0
    visual_only      = eeg_data[0.0 : robot_delay_offset]  # 闪烁已开始但机器人刚启动
    visual_plus_move = eeg_data[robot_delay_offset :]      # 闪烁+稳定运动
```

### 4.3 运动相关分析 (以 robot_start_moving 为t=0)

使用估算的运动开始时刻分析运动相关的EEG变化：

```python
# 伪代码: 运动相关epoch提取
for trial in trials:
    t_moving = events[trial]['robot_start_moving']  # 估算标记
    
    # 运动执行期: 实际运动开始前后
    move_epoch = raw_eeg[t_moving - 1.0 : t_moving + 3.0]
```

### 4.4 操作员同步精度评估

可以通过以下方式评估操作质量：

```python
# robot_start_moving 与 trial_N_cue 的时间差应 ≈ robot_delay
for trial in trials:
    delay_observed = trial['robot_start_moving'] - trial['trial_cue']
    delay_expected = trial['robot_delay_setting']
    error = abs(delay_observed - delay_expected)
    # error 应接近0 (因为robot_start_moving就是基于trial_cue + robot_delay计算的)
```

如需评估操作员按下平板按钮与上位机按钮的时间差，需要额外设备（如双通道按键记录器），v2.2方案不直接提供此数据。

### 4.5 机器人延迟的精确标定

建议在做正式实验前, 进行一次延迟标定:

1. 录制一段机器人运动的视频 (手机60fps即可)
2. 在视频中标记: 平板按下时刻 vs 机器人实际移动时刻
3. 重复10次, 计算平均延迟和标准差
4. 将平均延迟填入上位机的"机器人延迟"参数
5. 将 `cue_duration` 设为等于或略大于该延迟值
6. 在论文中报告: "机器人执行延迟为 X.X ± Y.Y 秒 (mean ± std, n=10)"

---

## 5. 实验参数推荐

### 5.1 各阶段时长

| 参数 | 推荐值 | 说明 |
|------|--------|------|
| Cue | **≥ robot_delay** (默认2.0s) | **关键**: CUE时长必须≥机器人延迟。UI已强制约束。推荐设为等于robot_delay以实现精确同步 |
| Stim | 5.0~8.0s | SSVEP闪烁+行走的核心数据采集窗口。机器人延迟已被CUE吸收，全程都是有效数据 |
| Robot Delay | 标定值 (默认2.0s) | 通过实验前标定获得。修改此值后，cue_duration的最小值会自动同步更新 |

**Stim时长建议**: 如果有效行走需要≥3s，建议Stim设5~6s。

### 5.2 每类目标的Trial数

- SSVEP分类: 每类≥20 trials (标准做法)
- 考虑疲劳: 总trial数不超过80~100 (约30~40分钟)
- 建议: 每类20 trials = 总计80 trials
- 每5~10 trials给被试短暂休息

### 5.3 SSVEP频率选择

```
Forward (前进):  8.0 Hz  (相位 0.00)
Right   (右转):  9.0 Hz  (相位 0.25)
Back    (后退): 10.0 Hz  (相位 0.50)
Left    (左转): 11.0 Hz  (相位 0.75)
```

频率间距≥1Hz, 相位交错避免谐波干扰。

---

## 6. 数据质量检查

### 6.1 实验后快速检查

打开生成的JSON事件文件, 运行以下检查:

```python
import json

with open("events.json") as f:
    events = json.load(f)

# 1. 检查每个trial是否都有完整的标记链
expected_markers_per_trial = [
    'trial_N_cue', 'trial_N_stim',
    'robot_start_moving',
    'trial_N_stim_end'
]

# 2. 检查标记时间间隔是否合理
for trial in trials:
    cue_to_stim = trial['trial_stim'] - trial['trial_cue']
    if cue_to_stim < 1.5 or cue_to_stim > 3.0:
        print(f"⚠ Trial {trial.id}: 异常Cue-Stim间隔 {cue_to_stim:.2f}s")
    
    stim_duration = trial['trial_stim_end'] - trial['trial_stim']
    if stim_duration < 4.0 or stim_duration > 10.0:
        print(f"⚠ Trial {trial.id}: 异常Stim时长 {stim_duration:.2f}s")

# 3. 检查robot_start_moving与trial_cue的延迟是否≈robot_delay_setting
```

### 6.2 关键质量指标

| 指标 | 合格标准 | 优秀标准 |
|------|----------|----------|
| Cue-Stim间隔 | ≈robot_delay (±200ms) | ≈robot_delay (±100ms) |
| 标记完整性 | 100% trial 有cue/stim/stim_end | 100% |
| EEG信噪比 (SNR) | >3dB | >6dB |
| 操作员误操作 | 无 | 无 |

---

## 7. 后续升级路径

当机器人端完成UDP指令适配后, 方案可以进一步简化为:

1. 上位机在一键启动Trial时，自动通过UDP发送机器人启动指令
2. 上位机在STIM结束时自动发送机器人停止指令
3. 机器人在收到指令后给上位机回传"执行开始"确认 (带时间戳)
4. 用回传时间戳替代当前的 `robot_start_moving` 估算

届时操作员只需按一次上位机按钮，机器人和视觉刺激全部自动同步。
