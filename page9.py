"""
Page9 - 实时波形显示页面（集成配置功能）
用于显示实时EEG数据波形和系统状态，包含所有配置功能
"""

import sys
import time
import json
import numpy as np
from collections import deque
from datetime import datetime
from PyQt6 import QtCore, QtWidgets
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QFormLayout, QLabel, QPushButton,
    QGroupBox, QFrame, QCheckBox, QSpinBox, QComboBox, QTextEdit, QLineEdit, QFileDialog,
    QMessageBox, QTabWidget, QScrollArea
)
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QFont
import pyqtgraph as pg

# 配置PyQtGraph
pg.setConfigOption('background', 'w')
pg.setConfigOption('foreground', 'k')


class ChannelPlotWidget(QWidget):
    """单通道波形显示组件"""

    def __init__(self, channel_num: int, parent=None):
        super().__init__(parent)
        self.channel_num = channel_num
        self.setup_ui()

        # 数据缓冲区（只保留时间窗口内的数据，不使用maxlen自动清理）
        # 采样率1000Hz，10秒窗口需要10000个点，设置2倍余量
        self.buffer_size = 20000  # 初始大小
        self.time_buffer = deque()  # 移除maxlen，手动管理缓冲区大小
        self.data_buffer = deque()  # 移除maxlen，手动管理缓冲区大小

        # 统计信息
        self.sample_count = 0
        self.last_update_time = 0
        self.last_valid_timestamp = 0.0  # 初始化上次有效时间戳

        # 当前时间窗口设置（秒）
        self.time_window = 10

        # 采样率估算
        self.estimated_sample_rate = 100  # 默认100Hz
        self.last_timestamp = 0

    def setup_ui(self):
        """设置UI"""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)

        # 通道标题（优化样式）
        title_label = QLabel(f"通道 {self.channel_num}")
        title_font = QFont()
        title_font.setPointSize(9)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setStyleSheet("padding: 2px; color: #333;")
        layout.addWidget(title_label)

        # 创建绘图组件
        self.plot_widget = pg.PlotWidget()
        
        # 设置坐标轴标签（调整样式和间距）
        self.plot_widget.setLabel('left', '幅度 (μV)', **{'font-size': '9pt'})
        self.plot_widget.setLabel('bottom', '时间 (s)', **{'font-size': '9pt'})
        
        # 调整坐标轴与标签的距离
        axis_left = self.plot_widget.getAxis('left')
        axis_bottom = self.plot_widget.getAxis('bottom')
        
        # 设置字体大小，减小标签与坐标轴的距离
        font = QFont()
        font.setPointSize(8)
        axis_left.setStyle(tickFont=font)
        axis_bottom.setStyle(tickFont=font)
        
        # 调整坐标轴文本间距（减小边距）
        axis_left.setWidth(45)  # 左侧轴宽度，默认约60-80
        axis_bottom.setHeight(35)  # 底部轴高度，默认约50-60
        
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)  # 增加网格透明度
        self.plot_widget.setMinimumHeight(200)  # 增加最小高度到200
        self.plot_widget.setMaximumHeight(280)  # 增加最大高度到280
        
        # 设置背景颜色为白色，提升美观度
        self.plot_widget.setBackground('w')

        # 设置坐标轴范围（固定不变）
        self.plot_widget.setYRange(-100, 100)  # ±100μV范围（缩小以便看清数据）
        self.plot_widget.setXRange(0, 10)       # 10秒时间窗口
        
        # 禁用自动范围调整，保持X轴和Y轴完全固定
        self.plot_widget.enableAutoRange(axis='x', enable=False)
        self.plot_widget.enableAutoRange(axis='y', enable=False)
        
        # 关键修复：禁用鼠标交互导致的自动缩放
        self.plot_widget.setMouseEnabled(x=False, y=False)  # 禁用鼠标拖拽和缩放
        self.plot_widget.setMenuEnabled(False)  # 禁用右键菜单
        
        # 锁定ViewBox边界，防止任何自动调整
        view_box = self.plot_widget.getViewBox()
        view_box.setLimits(xMin=0, xMax=10, yMin=-100, yMax=100)
        view_box.setRange(xRange=(0, 10), yRange=(-100, 100), padding=0)

        # 创建曲线（优化显示效果）
        self.curve = self.plot_widget.plot(
            # pen=pg.mkPen(color=(0, 100, 200), width=1.5),  # 蓝色线条，宽度1.5像素
            # symbol=None,                                    # 移除点标记，线条更流畅
            # antialias=True                                  # 启用抗锯齿，线条更平滑
            pen=pg.mkPen(color='b', width=0.5),  # 线条宽度0.5像素（可调节：0.5-3）
            symbol='o',                         # 添加圆点标记
            symbolSize=1,                       # 点的大小（可调节：1-5）
            symbolBrush='b'
        )
        
        # 性能优化：启用剪裁以只渲染可见区域
        self.curve.setClipToView(True)

        layout.addWidget(self.plot_widget)

        # 统计信息标签（紧凑样式）
        self.stats_label = QLabel("等待数据...")
        stats_font = QFont()
        stats_font.setPointSize(7)
        self.stats_label.setFont(stats_font)
        self.stats_label.setStyleSheet("color: #666; padding: 2px;")
        layout.addWidget(self.stats_label)

    def update_data(self, timestamp: float, data_value: float):
        """更新数据（改进时间戳处理版本）"""
        # 初始化时间基准（只在第一次调用时）
        if not hasattr(self, 'time_offset_initialized'):
            self.time_offset_initialized = False
            self.time_base = 0.0
        
        # 使用传入的时间戳，如果无效则使用系统时间
        if timestamp <= 0 or timestamp > 1e10:  # 检查时间戳是否有效
            current_time = time.time()
            if not self.time_offset_initialized:
                self.time_base = current_time
                self.time_offset_initialized = True
            relative_time = current_time - self.time_base
        else:
            # 使用包中的时间戳，建立相对时间基准
            if not self.time_offset_initialized:
                self.time_base = timestamp
                self.time_offset_initialized = True
            relative_time = timestamp - self.time_base

        # 添加当前时间和数据
        self.time_buffer.append(relative_time)
        self.data_buffer.append(data_value)
        self.sample_count += 1

        # 改进的缓冲区管理策略：
        # 只保留最近的N个数据点，而不是基于时间范围
        # 这样可以应对数据包到达不连续的情况
        max_buffer_points = 10000  # 保留最近的10000个数据点（足够显示）
        
        if len(self.time_buffer) > max_buffer_points:
            # 删除最旧的数据
            excess = len(self.time_buffer) - max_buffer_points
            for _ in range(excess):
                self.time_buffer.popleft()
                self.data_buffer.popleft()

        # 改进采样率估算 - 使用移动平均
        if self.sample_count > 1:
            # 计算实际时间差（使用相对时间）
            time_diff = relative_time - self.last_valid_timestamp
            if 0.0001 < time_diff < 1.0:  # 合理的时间差范围 (0.1ms到1s)
                new_sample_rate = 1.0 / time_diff
                # 使用移动平均平滑采样率估算
                if self.estimated_sample_rate == 100:  # 初始值
                    self.estimated_sample_rate = new_sample_rate
                else:
                    self.estimated_sample_rate = 0.9 * self.estimated_sample_rate + 0.1 * new_sample_rate
        self.last_valid_timestamp = relative_time

        # 降低统计信息更新频率
        if self.sample_count % 100 == 0 or self.sample_count <= 10:  # 前10个样本立即显示，之后每100个样本更新
            if len(self.data_buffer) > 0:
                mean_val = np.mean(self.data_buffer)
                std_val = np.std(self.data_buffer)
                min_val = np.min(self.data_buffer)
                max_val = np.max(self.data_buffer)

                self.stats_label.setText(
                    f"样本数: {self.sample_count} | "
                    f"采样率: {self.estimated_sample_rate:.1f}Hz | "
                    f"均值: {mean_val:.1f}μV | "
                    f"标准差: {std_val:.1f}μV"
                )

        # 提高绘图更新频率，前100个样本更频繁更新，之后降低频率
        # 优化：降低更新频率以提升流畅度
        # 对于1000Hz数据，每50个样本更新一次足够（20Hz刷新率）
        update_interval = 50 if self.sample_count > 100 else 10  # 前100个样本每10个更新，之后每50个更新
        
        if self.sample_count % update_interval == 0 and len(self.time_buffer) > 1:
            time_array = np.array(self.time_buffer)
            data_array = np.array(self.data_buffer)
            
            # 详细调试：每1000个样本打印缓冲区的时间分布
            if self.sample_count % 5000 == 0:  # 降低调试输出频率
                print(f"\nCH{self.channel_num} 缓冲区: {len(time_array)}点, "
                      f"时间[{time_array.min():.2f}, {time_array.max():.2f}]s, "
                      f"最新时间={time_array[-1]:.2f}s")

            # 新策略：直接显示缓冲区中所有数据，不再基于时间过滤
            # 因为数据包到达不连续，基于时间过滤会丢失大部分数据
            
            # 获取最新的时间作为参考
            latest_time = time_array[-1] if len(time_array) > 0 else 0
            
            # 计算显示窗口的起始时间
            if latest_time > self.time_window:
                display_start_time = latest_time - self.time_window
            else:
                display_start_time = 0
            
            # 将所有时间转换为相对于显示起点的时间
            # 这样即使数据稀疏，也能看到所有点
            display_time_array = time_array - display_start_time
            display_data_array = data_array
            
            # 只保留在0到time_window范围内的数据点
            mask = (display_time_array >= 0) & (display_time_array <= self.time_window)
            display_time_array = display_time_array[mask]
            display_data_array = display_data_array[mask]

            # 性能优化：对于大量数据点，使用降采样提升绘图性能
            # 对于10秒窗口，显示2000个点已经足够流畅（相当于200Hz显示率）
            max_display_points = 2000
            if len(display_time_array) > max_display_points:
                # 使用均匀采样，保持数据分布
                indices = np.linspace(0, len(display_time_array) - 1, max_display_points, dtype=int)
                display_time_array = display_time_array[indices]
                display_data_array = display_data_array[indices]

            # 使用setData更新图表
            try:
                if len(display_time_array) > 0:
                    # 强制刷新绘图，确保所有点连接
                    self.curve.setData(
                        x=display_time_array, 
                        y=display_data_array,
                        connect='all'  # 强制连接所有点
                    )
            except Exception as e:
                # 如果出现错误，记录但不清空数据
                print(f"通道{self.channel_num}更新图表出错: {e}")
                import traceback
                traceback.print_exc()

    def set_time_window(self, seconds: float):
        """设置时间窗口大小"""
        self.time_window = seconds
        self.plot_widget.setXRange(0, seconds)
        
        # 确保坐标轴保持固定
        self.plot_widget.enableAutoRange(axis='x', enable=False)
        self.plot_widget.enableAutoRange(axis='y', enable=False)
        
        # 重新锁定ViewBox边界
        view_box = self.plot_widget.getViewBox()
        current_y_min, current_y_max = self.plot_widget.viewRange()[1]
        view_box.setLimits(xMin=0, xMax=seconds, yMin=current_y_min, yMax=current_y_max)
        view_box.setRange(xRange=(0, seconds), yRange=(current_y_min, current_y_max), padding=0)

        # 触发缓冲区大小重新计算
        required_size = int(self.time_window * self.estimated_sample_rate * 1.5)
        if required_size != self.buffer_size:
            # 这将在下一次update_data调用时自动调整缓冲区大小
            pass

    def clear_data(self):
        """清空数据"""
        self.time_buffer.clear()
        self.data_buffer.clear()
        self.sample_count = 0
        # 重置所有时间基准变量
        if hasattr(self, 'time_offset_initialized'):
            self.time_offset_initialized = False
        if hasattr(self, 'time_base'):
            self.time_base = 0.0
        self.last_valid_timestamp = 0.0
        self.estimated_sample_rate = 100  # 重置采样率估算
        self.curve.clear()
        self.stats_label.setText("等待数据...")

    def set_enabled(self, enabled: bool):
        """启用/禁用通道"""
        self.setEnabled(enabled)
        if not enabled:
            self.clear_data()


class Page9Widget(QWidget):
    """
    Page9：实时数据波形显示页面（集成配置功能）
    显示多通道EEG实时数据和系统状态，包含配置选项卡
    """

    def __init__(self, parent=None, udp_receiver=None, data_manager=None):
        super().__init__(parent)
        self.setWindowTitle("实时EEG波形显示与配置")
        self.setMinimumSize(1400, 900)
        
        # 保存UDP接收器和数据管理器引用
        self.udp_receiver = udp_receiver
        self.data_manager = data_manager

        # 组件初始化
        self.channel_plots = {}  # 通道绘图组件字典
        self.active_channels = set()  # 活跃通道集合
        
        # 数据接收状态标志
        self.is_data_receiving_enabled = True  # 控制是否处理接收到的数据

        # 状态信息
        self.is_receiving = False
        self.sync_status = "未连接"
        self.packet_count = 0
        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.update_display)

        # 配置相关
        self.config_file = "config/app_config.json"
        self.config = self.load_config()

        # 设置UI
        self.setup_ui()
        
        # 连接数据管理器信号
        if self.data_manager:
            self.data_manager.recording_started.connect(self.on_recording_started)
            self.data_manager.recording_stopped.connect(self.on_recording_stopped)
            self.data_manager.error_occurred.connect(self.on_data_manager_error)

    def setup_ui(self):
        """设置主UI"""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(10)

        # 标题
        title_label = QLabel("实时EEG波形显示与系统配置")
        title_font = QFont()
        title_font.setPointSize(16)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_layout.addWidget(title_label)

        # 创建主内容区域（移除选项卡，直接显示波形和控制面板）
        content_layout = QHBoxLayout()

        # 左侧：波形显示区域
        self.create_waveform_area(content_layout)

        # 右侧：整合的控制面板
        self.create_control_panel(content_layout)

        main_layout.addLayout(content_layout)

        # 底部：状态信息区域
        self.create_status_area(main_layout)

        # 连接配置变更信号
        self.connect_config_signals()

        # 应用初始配置
        self.apply_config_to_display()

    def create_waveform_tab(self):
        """创建波形显示选项卡（已废弃，功能整合到主界面）"""
        pass

    def create_config_tab(self):
        """创建系统配置选项卡（已废弃，功能整合到控制面板）"""
        pass

    def create_waveform_area(self, parent_layout):
        """创建波形显示区域（带滚动条支持）"""
        # 波形显示组框
        waveform_group = QGroupBox("实时波形")
        waveform_layout = QVBoxLayout(waveform_group)

        # 通道选择区域（优化样式）
        channel_select_frame = QFrame()
        channel_select_frame.setStyleSheet("""
            QFrame {
                background-color: #f5f5f5;
                border: 1px solid #ddd;
                border-radius: 3px;
                padding: 5px;
            }
        """)
        channel_select_layout = QHBoxLayout(channel_select_frame)
        channel_select_layout.setContentsMargins(5, 5, 5, 5)
        
        label = QLabel("显示通道:")
        label.setStyleSheet("font-weight: bold; color: #333;")
        channel_select_layout.addWidget(label)

        # 创建8个通道的复选框
        self.channel_checkboxes = {}
        for i in range(8):
            checkbox = QCheckBox(f"CH{i}")
            # note: 控制显示通道数量
            checkbox.setChecked(i < 6)  # 默认显示前6个通道（修改为6）
            checkbox.stateChanged.connect(self.on_channel_toggled)
            self.channel_checkboxes[i] = checkbox
            channel_select_layout.addWidget(checkbox)

        channel_select_layout.addStretch()
        waveform_layout.addWidget(channel_select_frame)

        # 创建滚动区域来包装波形显示
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        
        # 设置滚动区域样式
        scroll_area.setStyleSheet("""
            QScrollArea {
                border: 1px solid #ddd;
                background-color: white;
            }
            QScrollBar:horizontal {
                border: none;
                background: #f0f0f0;
                height: 12px;
                margin: 0px;
            }
            QScrollBar::handle:horizontal {
                background: #c0c0c0;
                min-width: 20px;
                border-radius: 6px;
            }
            QScrollBar::handle:horizontal:hover {
                background: #a0a0a0;
            }
            QScrollBar:vertical {
                border: none;
                background: #f0f0f0;
                width: 12px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #c0c0c0;
                min-height: 20px;
                border-radius: 6px;
            }
            QScrollBar::handle:vertical:hover {
                background: #a0a0a0;
            }
            QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
                width: 0px;
            }
        """)

        # 创建8个通道的波形显示组件容器
        self.channels_container = QWidget()
        channels_layout = QGridLayout(self.channels_container)
        channels_layout.setSpacing(5)  # 设置组件间距
        channels_layout.setContentsMargins(5, 5, 5, 5)

        # 2x4布局显示8个通道
        for row in range(2):
            for col in range(4):
                channel_num = row * 4 + col
                plot_widget = ChannelPlotWidget(channel_num)
                self.channel_plots[channel_num] = plot_widget

                # 设置每个通道图的固定最小尺寸，防止被压缩
                plot_widget.setMinimumSize(300, 270)  # 宽度300，高度从220增加到270
                
                # 根据复选框状态设置初始启用状态
                plot_widget.set_enabled(self.channel_checkboxes[channel_num].isChecked())

                channels_layout.addWidget(plot_widget, row, col)

        # 设置容器的最小尺寸（确保能容纳所有通道）
        self.channels_container.setMinimumSize(1240, 560)  # 4列x300 + 间距, 2行x270 + 间距
        
        # 将容器放入滚动区域
        scroll_area.setWidget(self.channels_container)
        
        waveform_layout.addWidget(scroll_area)
        parent_layout.addWidget(waveform_group, 3)  # 3:1的比例

    def create_control_panel(self, parent_layout):
        """创建控制面板（整合所有关键配置，使用滚动区域）"""
        # 创建滚动区域容器
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll_area.setMinimumWidth(300)
        scroll_area.setMaximumWidth(340)
        
        # 设置滚动区域样式
        scroll_area.setStyleSheet("""
            QScrollArea {
                border: 1px solid #ddd;
                background-color: #f9f9f9;
            }
            QScrollBar:vertical {
                border: none;
                background: #f0f0f0;
                width: 12px;
                margin: 0px;
            }
            QScrollBar::handle:vertical {
                background: #c0c0c0;
                min-height: 20px;
                border-radius: 6px;
            }
            QScrollBar::handle:vertical:hover {
                background: #a0a0a0;
            }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                height: 0px;
            }
        """)
        
        # 创建控制面板内容widget
        control_widget = QWidget()
        control_layout = QVBoxLayout(control_widget)
        control_layout.setSpacing(8)
        control_layout.setContentsMargins(10, 10, 10, 10)
        
        # 添加标题
        title_label = QLabel("系统控制")
        title_font = QFont()
        title_font.setPointSize(11)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setStyleSheet("background: transparent; padding: 5px; color: #333;")
        control_layout.addWidget(title_label)

        # === 1. UDP连接控制 ===
        udp_group = QGroupBox("UDP数据接收")
        udp_layout = QVBoxLayout(udp_group)
        udp_layout.setSpacing(5)
        
        # 连接状态（紧凑显示）
        self.connection_status_label = QLabel("状态: 已连接")
        self.connection_status_label.setStyleSheet("color: green; font-weight: bold; font-size: 11pt;")
        udp_layout.addWidget(self.connection_status_label)
        
        self.sync_status_label = QLabel("时间同步: 未同步")
        self.sync_status_label.setStyleSheet("font-size: 9pt;")
        udp_layout.addWidget(self.sync_status_label)
        
        self.packet_count_label = QLabel("接收: 0包")
        self.packet_count_label.setStyleSheet("font-size: 9pt;")
        udp_layout.addWidget(self.packet_count_label)
        
        # UDP设置（使用紧凑布局）
        udp_config_layout = QGridLayout()
        udp_config_layout.setHorizontalSpacing(5)
        udp_config_layout.setVerticalSpacing(5)
        
        udp_config_layout.addWidget(QLabel("IP:"), 0, 0)
        self.udp_host_edit = QLineEdit()
        self.udp_host_edit.setText(self.config.get('network', {}).get('udp_host', '192.168.1.20'))
        self.udp_host_edit.setStyleSheet("padding: 3px;")
        udp_config_layout.addWidget(self.udp_host_edit, 0, 1)
        
        udp_config_layout.addWidget(QLabel("端口:"), 1, 0)
        self.udp_port_spin = QSpinBox()
        self.udp_port_spin.setRange(1, 65535)
        self.udp_port_spin.setValue(self.config.get('network', {}).get('udp_port', 30300))
        self.udp_port_spin.setStyleSheet("padding: 3px;")
        udp_config_layout.addWidget(self.udp_port_spin, 1, 1)
        
        udp_layout.addLayout(udp_config_layout)
        
        # UDP启动/停止按钮（并排）
        udp_button_layout = QHBoxLayout()
        udp_button_layout.setSpacing(5)
        self.start_udp_btn = QPushButton("启动")
        self.start_udp_btn.setEnabled(False)
        self.start_udp_btn.clicked.connect(self.start_udp)
        self.start_udp_btn.setStyleSheet("padding: 5px; font-size: 10pt;")
        
        self.stop_udp_btn = QPushButton("停止")
        self.stop_udp_btn.clicked.connect(self.stop_udp)
        self.stop_udp_btn.setStyleSheet("padding: 5px; font-size: 10pt;")
        
        udp_button_layout.addWidget(self.start_udp_btn)
        udp_button_layout.addWidget(self.stop_udp_btn)
        udp_layout.addLayout(udp_button_layout)
        
        control_layout.addWidget(udp_group)

        # === 2. 数据存储（移到前面，更重要）===
        storage_group = QGroupBox("数据存储")
        storage_layout = QVBoxLayout(storage_group)
        storage_layout.setSpacing(5)
        
        # 录制状态显示
        self.recording_status_label = QLabel("录制状态: 未录制")
        self.recording_status_label.setStyleSheet("color: red; font-weight: bold; font-size: 11pt;")
        storage_layout.addWidget(self.recording_status_label)
        
        # 录制控制按钮（并排）
        recording_button_layout = QHBoxLayout()
        recording_button_layout.setSpacing(5)
        
        self.start_recording_btn = QPushButton("🔴 开始录制")
        self.start_recording_btn.clicked.connect(self.start_recording)
        self.start_recording_btn.setStyleSheet("""
            QPushButton { 
                background: #f44336; 
                color: white; 
                font-weight: bold; 
                padding: 8px; 
                border-radius: 3px;
                font-size: 10pt;
            }
            QPushButton:hover {
                background: #da190b;
            }
            QPushButton:disabled {
                background: #cccccc;
            }
        """)
        
        self.stop_recording_btn = QPushButton("⏹ 停止录制")
        self.stop_recording_btn.clicked.connect(self.stop_recording)
        self.stop_recording_btn.setEnabled(False)
        self.stop_recording_btn.setStyleSheet("""
            QPushButton { 
                background: #2196F3; 
                color: white; 
                font-weight: bold; 
                padding: 8px; 
                border-radius: 3px;
                font-size: 10pt;
            }
            QPushButton:hover {
                background: #0b7dda;
            }
            QPushButton:disabled {
                background: #cccccc;
            }
        """)
        
        recording_button_layout.addWidget(self.start_recording_btn)
        recording_button_layout.addWidget(self.stop_recording_btn)
        storage_layout.addLayout(recording_button_layout)
        
        # 存储路径（紧凑显示）
        storage_path_layout = QHBoxLayout()
        storage_path_layout.setSpacing(5)
        
        path_label = QLabel("路径:")
        path_label.setStyleSheet("font-size: 9pt;")
        storage_path_layout.addWidget(path_label)
        
        self.storage_path_label = QLabel(self.config.get('storage', {}).get('data_directory', 'data/experiments'))
        self.storage_path_label.setWordWrap(True)
        self.storage_path_label.setStyleSheet("background: #f0f0f0; padding: 4px; border-radius: 2px; font-size: 9pt;")
        self.storage_path_label.setMaximumHeight(40)
        storage_path_layout.addWidget(self.storage_path_label, 1)
        
        storage_layout.addLayout(storage_path_layout)
        
        self.browse_path_btn = QPushButton("浏览...")
        self.browse_path_btn.clicked.connect(self.browse_storage_path)
        self.browse_path_btn.setStyleSheet("padding: 5px; font-size: 10pt;")
        storage_layout.addWidget(self.browse_path_btn)
        
        control_layout.addWidget(storage_group)

        # === 3. 显示设置（紧凑）===
        display_group = QGroupBox("显示设置")
        display_layout = QGridLayout(display_group)
        display_layout.setHorizontalSpacing(5)
        display_layout.setVerticalSpacing(8)

        # 时间窗口
        display_layout.addWidget(QLabel("时间窗口:"), 0, 0)
        self.time_window_spin = QSpinBox()
        self.time_window_spin.setRange(5, 60)
        self.time_window_spin.setValue(self.config.get('display', {}).get('default_time_window', 10))
        self.time_window_spin.setSuffix(" 秒")
        self.time_window_spin.valueChanged.connect(self.on_time_window_changed)
        self.time_window_spin.setStyleSheet("padding: 3px;")
        display_layout.addWidget(self.time_window_spin, 0, 1)

        # 刷新率
        display_layout.addWidget(QLabel("刷新率:"), 1, 0)
        self.refresh_combo = QComboBox()
        self.refresh_combo.addItems(["30 FPS", "60 FPS"])
        self.refresh_combo.setCurrentText(self.config.get('display', {}).get('default_refresh_rate', '30 FPS'))
        self.refresh_combo.currentTextChanged.connect(self.on_refresh_rate_changed)
        self.refresh_combo.setStyleSheet("padding: 3px;")
        display_layout.addWidget(self.refresh_combo, 1, 1)

        # Y轴范围
        display_layout.addWidget(QLabel("Y轴范围:"), 2, 0)
        self.y_range_spin = QSpinBox()
        self.y_range_spin.setRange(50, 2000)
        self.y_range_spin.setValue(self.config.get('display', {}).get('default_y_range', 100))
        self.y_range_spin.setSuffix(" μV")
        self.y_range_spin.valueChanged.connect(self.on_y_range_changed)
        self.y_range_spin.setStyleSheet("padding: 3px;")
        display_layout.addWidget(self.y_range_spin, 2, 1)

        control_layout.addWidget(display_group)

        # === 4. 操作按钮 ===
        button_group = QGroupBox("操作")
        button_layout = QVBoxLayout(button_group)
        button_layout.setSpacing(5)
        
        self.save_config_btn = QPushButton("💾 保存配置")
        self.save_config_btn.clicked.connect(self.save_config)
        self.save_config_btn.setStyleSheet("""
            QPushButton { 
                background: #4CAF50; 
                color: white; 
                font-weight: bold; 
                padding: 8px; 
                border-radius: 3px;
                font-size: 10pt;
            }
            QPushButton:hover {
                background: #45a049;
            }
        """)
        button_layout.addWidget(self.save_config_btn)
        
        self.clear_data_btn = QPushButton("清空数据")
        self.clear_data_btn.clicked.connect(self.clear_all_data)
        self.clear_data_btn.setStyleSheet("padding: 6px; font-size: 10pt;")
        button_layout.addWidget(self.clear_data_btn)
        
        self.export_btn = QPushButton("导出数据")
        self.export_btn.clicked.connect(self.export_current_data)
        self.export_btn.setStyleSheet("padding: 6px; font-size: 10pt;")
        button_layout.addWidget(self.export_btn)
        
        control_layout.addWidget(button_group)

        # === 5. 自动录制（紧凑）===
        recording_group = QGroupBox("自动录制")
        recording_layout = QHBoxLayout(recording_group)
        recording_layout.setContentsMargins(5, 5, 5, 5)
        self.auto_recording_checkbox = QCheckBox("启用")
        self.auto_recording_checkbox.setChecked(self.config.get('experiment', {}).get('auto_recording', False))
        recording_layout.addWidget(self.auto_recording_checkbox)
        recording_layout.addStretch()
        control_layout.addWidget(recording_group)

        control_layout.addStretch()
        
        # 将控制面板内容widget设置到滚动区域
        scroll_area.setWidget(control_widget)
        
        # 将滚动区域添加到父布局
        parent_layout.addWidget(scroll_area)

    def create_status_area(self, main_layout):
        """创建状态信息区域（紧凑但可滚动版本）"""
        status_group = QGroupBox("状态")
        status_group.setMaximumHeight(90)  # 限制整个组框高度
        status_layout = QVBoxLayout(status_group)
        status_layout.setContentsMargins(3, 3, 3, 3)
        status_layout.setSpacing(0)

        # 状态信息显示（紧凑但保留滚动功能）
        self.status_text = QTextEdit()
        self.status_text.setMaximumHeight(60)  # 最大高度60px，约3-4行
        self.status_text.setReadOnly(True)
        self.status_text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)  # 需要时显示滚动条
        self.status_text.setStyleSheet("""
            QTextEdit {
                font-size: 8pt;
                padding: 3px;
                border: 1px solid #ccc;
            }
        """)
        status_layout.addWidget(self.status_text)

        main_layout.addWidget(status_group)

    def on_channel_toggled(self, state):
        """通道选择变化处理"""
        channel_num = None
        for num, checkbox in self.channel_checkboxes.items():
            if checkbox.sender() == checkbox:
                channel_num = num
                break

        if channel_num is not None:
            is_checked = (state == Qt.CheckState.Checked.value)
            self.channel_plots[channel_num].set_enabled(is_checked)

            if is_checked and channel_num not in self.active_channels:
                self.active_channels.add(channel_num)
            elif not is_checked and channel_num in self.active_channels:
                self.active_channels.remove(channel_num)

            self.update_active_channels_display()

    def on_time_window_changed(self, value):
        """时间窗口大小变化处理"""
        for plot in self.channel_plots.values():
            plot.set_time_window(value)

    def on_refresh_rate_changed(self, text):
        """刷新频率变化处理"""
        fps = int(text.split()[0])
        interval = 1000 // fps  # 转换为毫秒
        self.update_timer.setInterval(interval)

    def on_y_range_changed(self, value):
        """Y轴范围变化处理"""
        for plot in self.channel_plots.values():
            plot.plot_widget.setYRange(-value, value)
            # 锁定新的Y轴范围
            view_box = plot.plot_widget.getViewBox()
            current_x_min, current_x_max = plot.plot_widget.viewRange()[0]
            view_box.setLimits(xMin=current_x_min, xMax=current_x_max, yMin=-value, yMax=value)
            view_box.setRange(xRange=(current_x_min, current_x_max), yRange=(-value, value), padding=0)

    def on_auto_scale_changed(self, state):
        """自动缩放设置变化处理"""
        is_auto_scale = (state == Qt.CheckState.Checked.value)
        # 这里可以实现自动缩放逻辑
        # 暂时留空，后续可以根据需要实现

    def toggle_pause(self):
        """切换暂停状态（已废弃，暂停按钮已移除）"""
        # 功能已移除
        pass

    def clear_all_data(self):
        """清空所有数据"""
        for plot in self.channel_plots.values():
            plot.clear_data()
        self.packet_count = 0
        self.packet_count_label.setText("接收: 0包")
        self.log_message("所有数据已清空")

    def export_current_data(self):
        """导出当前缓冲区的数据到CSV文件"""
        from PyQt6.QtWidgets import QFileDialog
        import csv
        from datetime import datetime
        
        # 检查是否有数据
        has_data = False
        for plot in self.channel_plots.values():
            if len(plot.time_buffer) > 0:
                has_data = True
                break
        
        if not has_data:
            self.log_message("没有数据可导出")
            return
        
        # 生成默认文件名
        default_filename = f"eeg_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        default_path = self.storage_path_label.text()
        
        # 选择保存路径
        filepath, _ = QFileDialog.getSaveFileName(
            self,
            "导出数据",
            f"{default_path}/{default_filename}",
            "CSV Files (*.csv);;All Files (*)"
        )
        
        if not filepath:
            return
        
        try:
            # 收集所有通道的数据
            with open(filepath, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                
                # 写入表头
                header = ['Timestamp']
                for ch in range(8):
                    if ch in self.channel_plots:
                        header.append(f'CH{ch}')
                writer.writerow(header)
                
                # 找出最大时间点数
                max_points = 0
                for plot in self.channel_plots.values():
                    if len(plot.time_buffer) > max_points:
                        max_points = len(plot.time_buffer)
                
                # 按时间点写入数据
                for i in range(max_points):
                    row = []
                    # 获取时间戳（使用CH0的时间，如果有的话）
                    if 0 in self.channel_plots and i < len(self.channel_plots[0].time_buffer):
                        row.append(f"{self.channel_plots[0].time_buffer[i]:.6f}")
                    else:
                        row.append('')
                    
                    # 获取各通道数据
                    for ch in range(8):
                        if ch in self.channel_plots:
                            plot = self.channel_plots[ch]
                            if i < len(plot.data_buffer):
                                row.append(f"{plot.data_buffer[i]:.3f}")
                            else:
                                row.append('')
                        else:
                            row.append('')
                    
                    writer.writerow(row)
            
            self.log_message(f"数据已导出到: {filepath}")
            
        except Exception as e:
            self.log_message(f"导出失败: {e}")
            import traceback
            traceback.print_exc()

    def start_udp(self):
        """启动UDP接收"""
        self.is_data_receiving_enabled = True
        
        if self.udp_receiver and not self.udp_receiver.running:
            try:
                # 读取UI上的IP和端口设置
                new_host = self.udp_host_edit.text().strip()
                new_port = self.udp_port_spin.value()
                
                # 更新UDP接收器的连接设置
                self.udp_receiver.update_connection_settings(new_host, new_port)
                
                # 启动UDP接收器
                self.udp_receiver.start()
                self.log_message(f"UDP接收已启动 ({new_host}:{new_port})")
            except Exception as e:
                self.log_message(f"启动UDP失败: {e}")
                QMessageBox.warning(self, "启动失败", f"无法启动UDP接收器：\n{e}")
                return
        else:
            self.log_message("UDP接收已恢复")
        
        self.start_udp_btn.setEnabled(False)
        self.stop_udp_btn.setEnabled(True)
        self.connection_status_label.setText("状态: 已连接")
        self.connection_status_label.setStyleSheet("color: green; font-weight: bold; font-size: 11pt;")

    def stop_udp(self):
        """停止UDP接收和数据显示"""
        self.is_data_receiving_enabled = False
        
        if self.udp_receiver and self.udp_receiver.running:
            try:
                self.udp_receiver.stop()
                self.log_message("UDP接收已停止")
            except Exception as e:
                self.log_message(f"停止UDP失败: {e}")
                return
        else:
            self.log_message("数据显示已暂停")
        
        self.start_udp_btn.setEnabled(True)
        self.stop_udp_btn.setEnabled(False)
        self.connection_status_label.setText("状态: 已停止")
        self.connection_status_label.setStyleSheet("color: red; font-weight: bold; font-size: 11pt;")

    def start_recording(self):
        """开始数据录制"""
        if not self.data_manager:
            self.log_message("错误: 数据管理器未初始化")
            QMessageBox.warning(self, "错误", "数据管理器未初始化，无法开始录制")
            return
        
        if self.data_manager.is_recording:
            self.log_message("警告: 已经在录制中")
            return
        
        # 获取存储路径
        storage_path = self.storage_path_label.text()
        
        # 生成文件名（用户可以在后续版本中自定义）
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"eeg_data_{timestamp}"
        
        # 开始录制
        success = self.data_manager.start_recording(storage_path, filename)
        
        if success:
            self.log_message(f"已开始录制数据到: {storage_path}/{filename}.csv")
            self.recording_status_label.setText("录制状态: 🔴 录制中")
            self.recording_status_label.setStyleSheet("color: red; font-weight: bold; font-size: 11pt;")
            self.start_recording_btn.setEnabled(False)
            self.stop_recording_btn.setEnabled(True)
        else:
            self.log_message("开始录制失败")
            QMessageBox.warning(self, "错误", "开始录制失败，请检查日志")

    def stop_recording(self):
        """停止数据录制"""
        if not self.data_manager:
            return
        
        if not self.data_manager.is_recording:
            self.log_message("警告: 当前未在录制")
            return
        
        # 停止录制
        success = self.data_manager.stop_recording()
        
        if success:
            status = self.data_manager.get_recording_status()
            self.log_message(f"录制已停止。共记录 {status['total_packets']} 个数据包")
            self.recording_status_label.setText("录制状态: 未录制")
            self.recording_status_label.setStyleSheet("color: gray; font-weight: bold; font-size: 11pt;")
            self.start_recording_btn.setEnabled(True)
            self.stop_recording_btn.setEnabled(False)
        else:
            self.log_message("停止录制失败")

    def on_recording_started(self, filepath):
        """录制开始的回调"""
        self.log_message(f"✓ 录制已启动: {filepath}")

    def on_recording_stopped(self):
        """录制停止的回调"""
        self.log_message("✓ 录制已停止")

    def on_data_manager_error(self, error_msg):
        """数据管理器错误的回调"""
        self.log_message(f"❌ 数据管理器错误: {error_msg}")
        QMessageBox.warning(self, "数据管理器错误", error_msg)

    def browse_storage_path(self):
        """浏览选择存储路径"""
        from PyQt6.QtWidgets import QFileDialog
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择数据存储目录",
            self.storage_path_label.text()
        )
        if directory:
            self.storage_path_label.setText(directory)
            self.config['storage']['data_directory'] = directory
            self.log_message(f"存储路径已更新: {directory}")

    def update_display(self):
        """定时更新显示（由update_timer触发）"""
        # 这个方法用于定时刷新显示
        # 实际的数据更新通过update_data方法完成
        pass

    def update_data(self, packets):
        """更新数据 - 由外部调用（批量优化版本）"""
        # 如果数据接收被禁用，直接返回
        if not self.is_data_receiving_enabled:
            return

        # 调试：打印前几个packet的信息
        if not hasattr(self, '_packet_debug_count'):
            self._packet_debug_count = 0
        
        # 按通道分组数据，减少绘图调用次数
        for packet in packets:
            # 移除调试输出以提升性能
            # if self._packet_debug_count < 5:
            #     print(f"Packet调试: channel={packet.channel}, ...")
            #     self._packet_debug_count += 1
            
            if packet.channel in self.channel_plots:
                plot = self.channel_plots[packet.channel]
                if plot.isEnabled() and packet.data:
                    # 使用硬件时间戳，如果没有则使用系统时间戳
                    base_timestamp = getattr(packet, 'hardware_timestamp', 0)
                    if base_timestamp <= 0 or base_timestamp > 1e10:
                        base_timestamp = getattr(packet, 'system_timestamp', time.time())

                    # 关键修复：根据packet中的数据点数量和实际采样率分配时间戳
                    # 如果packet包含10个点，且假设采样率1000Hz，则这10个点应该覆盖10ms
                    # 但时间戳向后推算：最后一个点在base_timestamp，第一个点在base_timestamp-9ms
                    num_samples = len(packet.data)
                    if num_samples > 0:
                        # 假设采样率为1000Hz
                        sample_interval = 0.001  # 1ms
                        
                        # 关键：base_timestamp是最后一个样本的时间
                        # 所以第一个样本的时间应该是 base_timestamp - (num_samples-1) * interval
                        first_sample_time = base_timestamp - (num_samples - 1) * sample_interval
                        
                        # 移除调试输出以提升性能
                        # if self._packet_debug_count < 5:
                        #     last_sample_time = first_sample_time + (num_samples - 1) * sample_interval
                        #     print(f"  -> 时间戳范围: [{first_sample_time:.6f}, {last_sample_time:.6f}]s")
                        
                        for i, data_value in enumerate(packet.data):
                            # 从第一个样本开始递增
                            timestamp = first_sample_time + i * sample_interval
                            plot.update_data(timestamp, data_value)

        # 更新统计信息（降低更新频率）
        self.packet_count += len(packets)
        if self.packet_count % 100 == 0:  # 每100个包更新一次显示
            self.packet_count_label.setText(f"接收: {self.packet_count}包")

    def update_connection_status(self, is_connected: bool, sync_status: str = None):
        """更新连接状态"""
        self.is_receiving = is_connected

        if is_connected:
            self.connection_status_label.setText("状态: 已连接")
            self.connection_status_label.setStyleSheet("color: green; font-weight: bold;")

            if sync_status:
                self.sync_status_label.setText(f"时间同步: {sync_status}")

            if not self.update_timer.isActive():
                self.update_timer.start(33)  # 30 FPS
        else:
            self.connection_status_label.setText("状态: 未连接")
            self.connection_status_label.setStyleSheet("color: red; font-weight: bold;")
            self.sync_status_label.setText("时间同步: 未同步")
            self.update_timer.stop()

    def update_active_channels_display(self):
        """更新活跃通道显示"""
        if self.active_channels:
            channels_str = ", ".join([f"CH{ch}" for ch in sorted(self.active_channels)])
            self.active_channels_label.setText(f"活跃通道: {channels_str}")
        else:
            self.active_channels_label.setText("活跃通道: 无")

    def log_message(self, message: str):
        """记录日志消息"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        log_entry = f"[{timestamp}] {message}"
        self.status_text.append(log_entry)
        
        # 自动滚动到最新消息
        self.status_text.verticalScrollBar().setValue(
            self.status_text.verticalScrollBar().maximum()
        )

        # 限制日志行数
        document = self.status_text.document()
        if document.blockCount() > 100:
            cursor = self.status_text.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            cursor.select(cursor.SelectionType.BlockUnderCursor)
            cursor.removeSelectedText()

    def cleanup(self):
        """清理资源"""
        if self.update_timer.isActive():
            self.update_timer.stop()

    # ============= 配置相关方法 =============

    def load_config(self):
        """加载配置文件"""
        default_config = {
            'network': {
                'udp_host': '192.168.1.20',
                'udp_port': 30300,
                'buffer_size': 8192,
                'timeout': 0.1
            },
            'display': {
                'default_time_window': 10,
                'default_refresh_rate': '30 FPS',
                'default_y_range': 500,
                'auto_scale_enabled': False,
                'max_display_points': 1000
            }
        }

        try:
            import os
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    # 合并默认配置和加载的配置
                    for section in default_config:
                        if section not in config:
                            config[section] = default_config[section]
                        else:
                            for key, value in default_config[section].items():
                                if key not in config[section]:
                                    config[section][key] = value
                    return config
            else:
                # 创建配置目录
                os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
                return default_config
        except Exception as e:
            print(f"加载配置失败: {e}")
            return default_config

    def save_config(self):
        """保存配置文件"""
        try:
            # 收集配置
            self.config['network']['udp_host'] = self.udp_host_edit.text().strip()
            self.config['network']['udp_port'] = self.udp_port_spin.value()

            self.config['display']['default_time_window'] = self.time_window_spin.value()
            self.config['display']['default_refresh_rate'] = self.refresh_combo.currentText()
            self.config['display']['default_y_range'] = self.y_range_spin.value()

            # 保存到文件
            import os
            os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, indent=2, ensure_ascii=False)

            # 应用配置到显示
            self.apply_config_to_display()

            # 应用配置到UDP接收器（通知主窗口）
            if hasattr(self.parent(), 'restart_udp_receiver_with_config'):
                self.parent().restart_udp_receiver_with_config(self.config['network'])

            QMessageBox.information(self, "配置保存", "配置已成功保存并应用！")
            self.log_message("配置已保存并应用")

        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"保存配置失败: {e}")
            self.log_message(f"配置保存失败: {e}")

    def reset_config(self):
        """重置为默认配置"""
        reply = QMessageBox.question(
            self, "确认重置",
            "确定要重置所有配置为默认值吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            # 重置为默认配置
            self.config = self.load_config()

            # 更新UI
            self.udp_host_edit.setText(self.config['network']['udp_host'])
            self.udp_port_spin.setValue(self.config['network']['udp_port'])
            self.time_window_spin.setValue(self.config['display']['default_time_window'])
            self.refresh_combo.setCurrentText(self.config['display']['default_refresh_rate'])
            self.y_range_spin.setValue(self.config['display']['default_y_range'])

            # 应用配置
            self.apply_config_to_display()
            self.log_message("配置已重置为默认值")

    def apply_config_to_display(self):
        """应用配置到显示组件"""
        try:
            # 应用时间窗口配置
            time_window = self.config.get('display', {}).get('default_time_window', 10)
            for plot in self.channel_plots.values():
                plot.set_time_window(time_window)

            # 应用Y轴范围配置
            y_range = self.config.get('display', {}).get('default_y_range', 500)
            for plot in self.channel_plots.values():
                plot.plot_widget.setYRange(-y_range, y_range)
                # 锁定Y轴范围
                view_box = plot.plot_widget.getViewBox()
                current_x_min, current_x_max = plot.plot_widget.viewRange()[0]
                view_box.setLimits(xMin=current_x_min, xMax=current_x_max, yMin=-y_range, yMax=y_range)
                view_box.setRange(xRange=(current_x_min, current_x_max), yRange=(-y_range, y_range), padding=0)

            # 应用刷新率配置
            refresh_rate = self.config.get('display', {}).get('default_refresh_rate', '30 FPS')
            fps = int(refresh_rate.split()[0])
            interval = 1000 // fps
            self.update_timer.setInterval(interval)

            self.log_message(f"配置已应用: {time_window}s窗口, {refresh_rate}, ±{y_range}μV")

        except Exception as e:
            self.log_message(f"应用配置失败: {e}")

    def connect_config_signals(self):
        """连接配置变更信号"""
        # 网络配置变更时
        self.udp_host_edit.textChanged.connect(self.on_config_changed)
        self.udp_port_spin.valueChanged.connect(self.on_config_changed)

        # 显示配置变更时
        self.time_window_spin.valueChanged.connect(self.on_display_config_changed)
        self.refresh_combo.currentTextChanged.connect(self.on_display_config_changed)
        self.y_range_spin.valueChanged.connect(self.on_display_config_changed)

    def on_config_changed(self):
        """配置变更处理"""
        self.log_message("配置已修改，点击保存按钮保存更改")

    def on_display_config_changed(self, value):
        """显示配置变更时立即应用"""
        if hasattr(self, 'channel_plots') and self.channel_plots:
            # 实时应用显示配置变更
            if self.sender() == self.time_window_spin:
                time_window = self.time_window_spin.value()
                for plot in self.channel_plots.values():
                    plot.set_time_window(time_window)
                self.log_message(f"时间窗口已更新为: {time_window}秒")

            elif self.sender() == self.y_range_spin:
                y_range = self.y_range_spin.value()
                for plot in self.channel_plots.values():
                    plot.plot_widget.setYRange(-y_range, y_range)
                    # 锁定Y轴范围
                    view_box = plot.plot_widget.getViewBox()
                    current_x_min, current_x_max = plot.plot_widget.viewRange()[0]
                    view_box.setLimits(xMin=current_x_min, xMax=current_x_max, yMin=-y_range, yMax=y_range)
                    view_box.setRange(xRange=(current_x_min, current_x_max), yRange=(-y_range, y_range), padding=0)
                self.log_message(f"Y轴范围已更新为: ±{y_range}μV")

            elif self.sender() == self.refresh_combo:
                refresh_rate = self.refresh_combo.currentText()
                fps = int(refresh_rate.split()[0])
                interval = 1000 // fps
                self.update_timer.setInterval(interval)
                self.log_message(f"刷新率已更新为: {refresh_rate}")