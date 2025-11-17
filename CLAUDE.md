# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

这是一个基于 PyQt6 的脑电（EEG）实验系统，用于实时 EEG 数据采集、多通道数据记录和事件标记。系统支持11个实验任务页面，每个页面负责特定的认知实验范式，包括N-Back、EOG（眼电）、SSVEP（稳态视觉诱发电位）等实验。

## 常用开发命令

### 环境设置
```bash
# 安装依赖（推荐使用 uv）
uv sync

# 或使用 pip
pip install -e .

# 激活虚拟环境（Windows）
.venv\Scripts\activate
```

### 运行程序
```bash
python main.py
```

### 开发调试
```bash
# 查看实时日志
tail -f logs/*.log

# 检查数据输出（默认目录）
ls -la D:/5.Data/1.EoG_Experiments/Qt_test/

# 或检查配置的当前数据目录
cat config/app_config.json | grep data_directory
```

## 核心架构

### 三层架构设计
1. **GUI层**：主窗口（main.py）+ UI文件（ui/）+ 11个实验页面（page1.py - page11.py）
2. **数据层**：数据管理器（data_manager.py）负责线程安全的数据存储和事件标记
3. **网络层**：UDP接收器（udp_receiver.py）+ 工具模块（util/）处理实时数据

### 关键组件
- **主程序**：[main.py](main.py) - 系统入口和主窗口
- **UI定义**：[ui/my_ui.py](ui/my_ui.py) - PyQt6生成的UI界面
- **数据管理器**：[data_manager.py](data_manager.py) - 核心数据处理模块
- **UDP接收器**：[udp_receiver.py](udp_receiver.py) - 网络数据接收模块
- **工具模块**：
  - [util/EEGReceiver.py](util/EEGReceiver.py) - EEG数据接收基础类
  - [util/TCPClientSide.py](util/TCPClientSide.py) - TCP客户端示例

### 完整目录结构
```
Qt_test/
├── main.py                 # 主程序入口 (885行)
├── data_manager.py         # 数据管理器 (522行)
├── udp_receiver.py         # UDP接收器 (378行)
├── page1.py ~ page11.py    # 11个实验页面 (171-949行)
│   ├── page1.py           # 页面1：简单认知任务
│   ├── page2.py           # 页面2：基础实验
│   ├── page3.py           # 页面3：N-Back实验
│   ├── page4.py           # 页面4：认知测试
│   ├── page5.py           # 页面5：自动录制实验
│   ├── page6.py           # 页面6：心算实验
│   ├── page7.py           # 页面7：刺激与响应
│   ├── page8.py           # 页面8：认知任务
│   ├── page9.py           # 页面9：实时波形显示与配置
│   ├── page10.py          # 页面10：EOG（眼电）实验
│   └── page11.py          # 页面11：SSVEP（稳态视觉诱发电位）实验
├── ui/                     # UI相关文件
│   ├── my_ui.ui           # Qt Designer UI文件
│   ├── my_ui.py           # PyQt6生成的UI代码
│   └── video_frame.py     # 视频帧组件
├── util/                   # 工具模块
│   ├── EEGReceiver.py     # EEG接收器类
│   └── TCPClientSide.py   # TCP客户端
├── config/
│   └── app_config.json    # 应用配置文件
├── styles/
│   └── styles.qss         # Qt样式表
├── resources/              # 资源文件
│   └── eog_images/        # EOG实验图像资源
├── image/                  # 图像资源
├── logs/                   # 日志目录
└── red_blink.py            # 红色闪烁实验模块
```

### 数据流程
```
EEG硬件(192.168.1.20:30300) → UDP接收器 → 数据解析 → 实时显示 → 数据存储
     ↓                      ↓          ↓         ↓        ↓
  多线程接收              信号机制    GUI更新   文件写入
                          ↓
                    事件标记系统
```

## 关键开发模式

### 页面开发模板
所有实验页面继承统一的QWidget模式：
```python
class PageXWidget(QWidget):
    def __init__(self, data_manager=None, parent=None):
        super().__init__(parent)
        self.data_manager = data_manager
        self.setup_ui()
        self.setup_connections()
```

### 事件标记系统
使用标准化的事件添加接口：
```python
# 添加事件标记
self.data_manager.add_event_marker(
    event_type="experiment_start",
    description="实验开始",
    page_name=self.__class__.__name__,
    trial_number=current_trial
)
```

### 配置管理
系统配置通过 [config/app_config.json](config/app_config.json) 进行：
- 网络配置：UDP主机(192.168.1.20)和端口(30300)
- 存储配置：数据目录路径（D:/5.Data/...）
- 显示配置：绘图参数（时间窗口、刷新率、显示点数等）
- 实验配置：自动录制选项、页面切换标记等

## 重要技术细节

### 无空值事件策略
**核心原则**：事件标记附加到数据行，不单独创建空值行
- CSV文件：10ms时间精度，事件附加到EEG数据行
- JSON事件文件：微秒级时间精度，精确事件时间戳
- 数据完整性：确保每行都有完整的EEG数据

### 线程安全设计
- 使用 `threading.RLock` 保护多线程数据写入
- PyQt6信号槽机制确保线程间安全通信
- 数据管理器支持并发读写操作

### 性能优化
- **实时绘图**：降采样、批量更新、禁用抗锯齿
- **内存管理**：限制显示点数（默认2000点），自动裁剪历史数据
- **延迟文件创建**：只为有数据的通道创建CSV文件
- **文件编码**：UTF-8编码，支持中文路径

### 页面类型分类

#### 自动录制页面（Page3, Page5, Page6, Page10, Page11）
- **Page3 (N-Back)**：工作记忆测试
- **Page5**：自动录制认知实验
- **Page6 (心算)**：数学计算任务
- **Page10 (EOG)**：眼电信号采集实验，支持多种眼部动作
- **Page11 (SSVEP)**：稳态视觉诱发电位实验，4个频率刺激源，支持0.01秒精度控制
- 特点：实验开始时自动启动录制，结束时自动停止录制，集成完整的事件标记系统

#### 手动录制页面（Page9）
- 提供用户控制的录制按钮
- 最复杂的实验页面（1,342行，58,067字符）
- 支持灵活的录制管理和多通道显示
- 包含配置界面和实时绘图功能

#### 其他实验页面（Page1, 2, 4, 7, 8）
- 专注特定实验任务
- 各有特色的UI实现
- 代码规模：171-663行

#### Page11 SSVEP实验特色
- **4个固定频率刺激**：6Hz（左上）、8Hz（右上）、10Hz（左下）、12Hz（右下）
- **高精度时长控制**：支持0.01秒（10毫秒）精度
- **小数频率支持**：频率可精确到0.01Hz（如8.33Hz、12.5Hz等）
- **多模式刺激**：支持方波、正弦波、锯齿波三种闪烁模式
- **实时强度调制**：采用高精度时间戳计算强度，支持平滑亮度渐变
- **灵活配置**：可自定义每种频率的试验数量
- **随机/固定顺序**：支持随机或固定顺序的试验呈现
- **自动数据记录**：集成完整的事件标记系统
- **微秒级事件标记**：精确记录刺激开始/停止时间戳
- **准备阶段**：5秒倒计时准备阶段

## 项目规模统计

### 代码行数统计（总计约7,600行）
```
page11.py:     949行 (35,895字符) - 页面11：SSVEP实验（新增）
page9.py:    1,342行 (58,067字符) - 页面9：实时波形显示与配置
page7.py:      663行 (25,432字符) - 页面7：刺激与响应
page10.py:     547行 (21,092字符) - 页面10：EOG实验
page6.py:      531行 (21,620字符) - 页面6：心算实验
page8.py:      436行 (20,018字符) - 页面8：认知任务
page5.py:      410行 (16,534字符) - 页面5：自动录制实验
page4.py:      237行 (9,440字符)   - 页面4：认知测试
page3.py:      225行 (10,621字符) - 页面3：N-Back实验
page1.py:      235行 (9,517字符)  - 页面1：简单认知任务
page2.py:      171行 (6,346字符)  - 页面2：基础实验
main.py:       885行 (41,331字符) - 主程序
data_manager.py: 522行 (20,566字符) - 数据管理器
udp_receiver.py: 378行 (14,009字符) - UDP接收器
```

### 核心模块
- **数据层**：data_manager.py (522行) - 核心数据处理
- **网络层**：udp_receiver.py (378行) - 网络数据接收
- **主窗口**：main.py (885行) - GUI主窗口
- **最复杂页面**：page9.py (1,342行) - 手动录制与配置
- **最新功能**：page11.py (949行) - SSVEP实验，支持高精度时长控制

## 数据存储格式

### CSV文件格式（每通道一个）
```csv
hardware_timestamp,system_timestamp,channel_0,event_marker,experiment_phase,page_name,trial_number
```

### JSON配置和事件文件
- 实验元数据：通道数、采样率、实验参数
- 精确事件时间戳：微秒级精度的事件记录

## 常见开发任务

### 添加新的实验页面
1. 创建 `pageX.py` 文件，继承 `QWidget`
2. 实现标准的 `setup_ui()` 和 `setup_connections()` 方法
3. 在主窗口中注册新页面（main.py:638行左右）
4. 配置页面特定的实验参数
5. **自动录制支持**：参考Page3、Page5、Page6、Page10、Page11的模式
6. **高精度控制**：如需亚秒级精度，使用`QDoubleSpinBox`（参考Page11）

### Page11 SSVEP实验开发要点
1. **频率控制**：使用`VisualStimulusWidget`类实现精确的闪烁控制
2. **高精度定时**：使用`QDoubleSpinBox`实现0.01秒精度
3. **事件标记**：
   - `session_start`：实验开始
   - `trial_{n}_start`：每个试验开始
   - `trial_{n}_end`：每个试验结束
   - `session_end`：实验结束
   - `session_stopped`：手动停止
4. **自动录制**：在`start_experiment()`中调用`start_auto_recording()`

### 修改数据采集参数
1. 编辑 [config/app_config.json](config/app_config.json)
2. 调整UDP网络配置或存储路径
3. 重启应用程序以应用新配置

### 调试数据接收问题
1. **检查网络连接**：
   ```bash
   # 测试UDP端口是否可访问
   netstat -an | findstr 30300
   ```
2. **查看UDP接收器日志**：监控数据包接收状态（logs/udp_receiver.log）
3. **验证数据解析**：检查188字节包格式是否正确
4. **使用调试模式**：启用详细日志记录

### UI界面调试
1. **查看UI文件**：使用Qt Designer打开 [ui/my_ui.ui](ui/my_ui.ui)
2. **理解布局结构**：参考 [ui/my_ui.py](ui/my_ui.py)（PyQt6自动生成）
3. **样式调整**：修改 [styles/styles.qss](styles/styles.qss)
4. **视频组件**：查看 [ui/video_frame.py](ui/video_frame.py)

### 性能优化实践
1. **绘图优化**：降低刷新率、减少显示点数
2. **内存控制**：定期清理历史数据缓存
3. **线程管理**：确保UI更新在主线程执行
4. **文件I/O**：使用缓冲区批量写入减少磁盘操作

## 故障排查指南

### 常见问题

#### UDP数据接收失败
**症状**：无数据显示或数据中断
**排查步骤**：
1. 检查网络连接：`ping 192.168.1.20`
2. 验证端口状态：`netstat -an | findstr 30300`
3. 查看接收器日志：`tail -f logs/udp_receiver.log`
4. 确认数据包格式：188字节UDP包

#### 录制文件未生成
**症状**：实验结束后没有数据文件
**排查步骤**：
1. 检查数据目录权限
2. 验证磁盘空间充足
3. 查看data_manager日志：`tail -f logs/data_manager.log`
4. 确认auto_recording设置

#### GUI界面卡顿
**症状**：界面响应缓慢或冻结
**排查步骤**：
1. 降低绘图刷新率（config/app_config.json）
2. 减少显示点数（max_display_points）
3. 检查后台线程状态
4. 使用性能监控工具

#### 中文路径问题
**症状**：数据无法保存到中文路径
**解决方案**：
1. 确保文件编码为UTF-8
2. 使用绝对路径避免相对路径问题
3. 在配置中转义特殊字符

## 注意事项

- **数据路径**：系统默认使用 `D:/5.Data/1.EoG_Experiments/Qt_test/` 存储数据
- **事件标记**：始终使用 `data_manager.add_event_marker()` 添加事件，不要直接操作文件
- **线程安全**：在GUI线程中只更新界面，数据处理通过信号槽机制
- **配置管理**：修改配置后需要重启应用才能生效
- **文件管理**：logs目录下的日志文件已被git忽略，适合调试使用
- **依赖管理**：uv.lock文件确保依赖版本一致性
- **UI文件**：my_ui.py由Qt Designer生成，直接修改会被覆盖
- **编码标准**：项目使用UTF-8编码，支持中文字符

## 开发最佳实践

1. **代码规范**：遵循PEP 8标准，使用类型注解
2. **日志记录**：重要操作添加日志，便于调试
3. **错误处理**：使用try-except捕获异常，避免程序崩溃
4. **资源管理**：及时释放线程和文件句柄
5. **配置分离**：将参数提取到config文件，便于维护
6. **文档更新**：修改代码后及时更新CLAUDE.md和README.md