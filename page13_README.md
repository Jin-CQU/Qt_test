# Page13: AR-机器人落地实验采集系统 (原型)

## 完成状态

✅ **Python上位机端已完成**：`page13.py` + `main.py` 修改
⏳ **Unity端需最小改动**：增加 `experiment_control` 指令监听
⏳ **机器人协议待确认**：当前为模拟JSON广播，需替换为L100真实协议

---

## 文件变更

| 文件 | 操作 | 说明 |
|------|------|------|
| `page13.py` | 新增 | Page13主页面：实验控制+波形监控+通信桥 |
| `main.py` | 修改 | 注册Page13、信号连接、导航按钮 |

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
│                              │  [▶ 开始下一个Trial]        │
│  频率/Trial数:               │  [⏹ 停止实验]               │
│  8Hz: [20]  9Hz: [20]       │  [🤖机器人启动][🛑停止]      │
│  10Hz:[20]  11Hz:[20]       │                              │
│                              │  EEG: ● 在线                │
│  ──────────────────────      │  AR:  ● 在线 (1 clients)    │
│  【6通道实时波形】            │  Robot: 模拟模式             │
│  ┌────┐ ┌────┐              │                              │
│  │CH1 │ │CH2 │              │  [系统日志]                  │
│  └────┘ └────┘              │  [14:30:05] Trial 3 STIM..  │
│  ┌────┐ ┌────┐              │  [14:30:05] 机器人启动...   │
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
| 手动Trial触发 | ✅ | 实验员点击"开始下一个Trial" |
| Cue→Stim→Rest流程 | ✅ | 自动计时，阶段切换 |
| Unity AR控制 | ✅ | 发送 `experiment_control` 指令 |
| 机器人启停 | ✅ | Stim阶段自动启动，Rest自动停止 |
| 6通道波形监控 | ✅ | 复用page12的OptimizedChannelPlot |
| 事件Mark系统 | ✅ | session/trial/phase三级标记 |
| 数据录制 | ✅ | 通过DataManager自动落盘 |

---

## 实验流程

```
[实验员点击"开始实验"]
        ↓
[生成Trial序列] → [启动数据录制] → [发送session_start Mark]
        ↓
[显示"准备就绪，点击开始Trial"]
        ↓
[实验员确认被试站稳 → 点击"开始Trial"]
        ↓
┌─────────────────────────────────────────────┐
│ CUE (2s):                                    │
│   - Unity显示"请注视目标X"                    │
│   - 发送Mark: trial_N_cue                   │
│   - 机器人: 停止                             │
├─────────────────────────────────────────────┤
│ STIM (5s):                                   │
│   - Unity目标X开始闪烁                        │
│   - 发送Mark: trial_N_stim                  │
│   - 【发送机器人启动指令】                     │
│   - 被试: 注视目标 + 机器人带动行走            │
├─────────────────────────────────────────────┤
│ REST (2s):                                   │
│   - Unity停止闪烁                            │
│   - 发送Mark: trial_N_rest                  │
│   - 【发送机器人停止指令】                     │
│   - 实验员: 辅助被试转身/回起点                │
└─────────────────────────────────────────────┘
        ↓
[自动暂停，等待实验员点击"开始下一个Trial"]
        ↓
[重复直到所有Trial完成]
        ↓
[发送session_end Mark] → [停止录制] → [保存数据]
```

---

## Unity端需做的最小改动

当前Page13向Unity发送的指令格式：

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

### 建议在Unity端新增脚本：`ExperimentUdpController.cs`

放在 `Rokid_test_3/Assets/Communication/` 目录下：

```csharp
using UnityEngine;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

public class ExperimentUdpController : MonoBehaviour
{
    public SSVEPStimulus[] targets;
    public Text instructionText;
    
    private UdpClient udpClient;
    private Thread listenThread;
    private bool isRunning = false;
    
    void Start()
    {
        udpClient = new UdpClient(40400); // 监听40400端口
        isRunning = true;
        listenThread = new Thread(ListenLoop);
        listenThread.IsBackground = true;
        listenThread.Start();
    }
    
    void ListenLoop()
    {
        while (isRunning)
        {
            try {
                IPEndPoint ep = new IPEndPoint(IPAddress.Any, 0);
                byte[] data = udpClient.Receive(ref ep);
                string json = Encoding.UTF8.GetString(data);
                // 解析并执行...
            } catch { }
        }
    }
    
    // 解析 experiment_control 消息并调用targets[i].StartStimulus() etc.
}
```

**或者更简单**：直接修改现有的 `BCIClient.cs`，在 `HandleCommand` 中增加对 `experiment_control` 的支持。

---

## 机器人协议替换指南

当前Page13中的机器人指令是模拟JSON格式：

```python
# page13.py 第 ~180 行
msg = {"type": "robot", "action": action, "speed": speed, "timestamp": time.time()}
self.udp_sock.sendto(data, ('<broadcast>', ROBOT_PORT))
```

**拿到L100真实协议后，只需修改 `UnityRobotBridge.send_robot_command()` 方法：**

```python
def send_robot_command(self, action: str, speed: float = 0.0):
    """L100真实协议示例 (假设为二进制协议)"""
    if action == "start":
        # 示例: 二进制帧头 + 速度 + CRC
        cmd_bytes = bytes([0xAA, 0x55, int(speed * 100), 0x01, 0x00])
    elif action == "stop":
        cmd_bytes = bytes([0xAA, 0x55, 0x00, 0x00, 0x00])
    self.udp_sock.sendto(cmd_bytes, ('<broadcast>', ROBOT_PORT))
```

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

1. **本周**：先在不改Unity的情况下测试Page13的基本流程（手动Trial触发、Mark系统、数据录制）
2. **并行**：联系L100厂商获取通信协议
3. **下周**：改Unity端支持 `experiment_control`，联调完整流程
