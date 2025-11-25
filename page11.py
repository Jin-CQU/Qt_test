# page11.py - SSVEP实验页面

import sys
import os
import random
import time
import math
from datetime import datetime
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QSpinBox, QDoubleSpinBox, QPushButton, QMessageBox, QFileDialog, QGroupBox,
    QCheckBox, QScrollArea, QComboBox, QGridLayout, QTextEdit
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap, QPainter, QColor

# SSVEP刺激频率选项 - 当前支持4个固定频率
SSVEP_FREQUENCIES = {
    'freq_6': '6 Hz',
    'freq_8': '8 Hz',
    'freq_10': '10 Hz',
    'freq_12': '12 Hz',
}

# SSVEP频率位置映射
SSVEP_FREQUENCY_POSITIONS = {
    'freq_6': 'top_left',
    'freq_8': 'top_right',
    'freq_10': 'bottom_left',
    'freq_12': 'bottom_right',
}

class VisualStimulusWidget(QWidget):
    """视觉刺激小部件，显示闪烁的方块
    
    使用采样正弦编码方法（Sampled Sinusoidal Coding）实现SSVEP刺激
    根据公式: stim(n, f, φ) = 1/2 * {1 + sin[2πf(n/R) + φ]}
    其中 n 为帧序号，f 为刺激频率，R 为屏幕刷新率，φ 为相位
    """

    def __init__(self, frequency=6, position_label="", parent=None):
        super().__init__(parent)
        self.frequency = frequency
        self.position_label = position_label
        self.is_active = False
        # 注视点显示标志
        self.show_fixation_flag = False
        self.fixation_size = 24  # 注视点十字大小（像素）
        self.setMinimumSize(150, 150)

        # 采样正弦编码参数
        self.refresh_rate = 62.5  # 屏幕刷新率（Hz），根据实际显示器调整
        self.frame_number = 0  # 当前帧序号
        self.phase = 0.0  # 相位（弧度）
        self.current_brightness = 0.0  # 当前亮度值 [0.0, 1.0]
        
        # 统计信息
        self.start_time = 0.0
        self.frame_count = 0
        self.last_stats_time = 0.0

    def set_frequency(self, frequency):
        """设置刺激频率"""
        self.frequency = frequency
    
    def set_refresh_rate(self, refresh_rate):
        """设置屏幕刷新率"""
        self.refresh_rate = refresh_rate
    
    def set_phase(self, phase):
        """设置相位（度数）"""
        self.phase = math.radians(phase)

    def start_stimulation(self):
        """开始刺激
        
        初始化状态，由外部主定时器驱动更新
        """
        if self.frequency > 0:
            # 初始化（重置所有计数器）
            self.frame_number = 0
            self.frame_count = 0
            self.start_time = time.perf_counter()
            self.last_stats_time = self.start_time
            self.is_active = True
            self.current_brightness = 0.0
            self.update()

    def show_fixation(self, duration_ms: int = 500):
        """在刺激中心显示注视十字，持续 duration_ms 毫秒。"""
        # 设置标志并触发重绘
        self.show_fixation_flag = True
        self.update()

        # 在指定时间后隐藏注视点
        QtCore.QTimer.singleShot(int(duration_ms), self.hide_fixation)

    def hide_fixation(self):
        """隐藏注视点并重绘。"""
        self.show_fixation_flag = False
        self.update()

    def stop_stimulation(self):
        """停止刺激"""
        self.is_active = False
        self.current_brightness = 0.0
        
        # 输出统计信息（仅当刚结束一次完整的刺激时）
        if self.frame_count > 0 and self.start_time > 0:
            duration = time.perf_counter() - self.start_time
            actual_fps = self.frame_count / duration if duration > 0 else 0
            print(f"[{self.position_label}] 频率: {self.frequency} Hz, "
                  f"刷新率: {self.refresh_rate} Hz, "
                  f"实际帧率: {actual_fps:.2f} fps, "
                  f"总帧数: {self.frame_count}, "
                  f"持续时间: {duration:.3f}s")
            
            # 重置统计信息，避免累积
            self.frame_count = 0
            self.start_time = 0.0
        
        self.update()  # 立即更新界面

    def update_frame(self):
        """更新帧（采样正弦编码方法）
        # note: 采样正弦编码
        使用公式: stim(n, f, φ) = 1/2 * {1 + sin[2πf(n/R) + φ]}
        n: 帧序号, f: 刺激频率, R: 刷新率, φ: 相位
        """
        # 【关键】只有激活状态才更新
        if not self.is_active:
            return
        
        current_time = time.perf_counter()
        
        # 根据采样正弦编码公式计算当前帧亮度
        # stim(n, f, φ) = 0.5 * (1 + sin(2π * f * (n/R) + φ))
        n = self.frame_number
        f = self.frequency
        R = self.refresh_rate
        phase = self.phase
        
        # 计算亮度值 [0.0, 1.0]
        angle = 2 * math.pi * f * (n / R) + phase
        self.current_brightness = 0.5 * (1.0 + math.sin(angle))
        
        # 更新计数器
        self.frame_number += 1
        self.frame_count += 1
        
        # 触发重绘
        self.update()

    def paintEvent(self, event):
        """绘制刺激方块（使用正弦调制的亮度）"""
        painter = QPainter(self)
        
        # 如果处于注视点显示状态，则优先绘制白色十字
        if self.show_fixation_flag:
            # 背景设为黑色
            painter.fillRect(self.rect(), QColor(0, 0, 0))
            pen = painter.pen()
            pen.setColor(QColor(255, 255, 255))
            pen.setWidth(6)
            painter.setPen(pen)

            # 中心坐标
            w = self.width()
            h = self.height()
            cx = w // 2
            cy = h // 2
            s = max(8, int(self.fixation_size))

            # 绘制垂直线
            painter.drawLine(cx, cy - s, cx, cy + s)
            # 绘制水平线
            painter.drawLine(cx - s, cy, cx + s, cy)
            return

        if self.is_active:
            # 根据当前亮度值计算颜色
            # brightness范围 [0.0, 1.0]，映射到颜色值 [0, 255]
            intensity = int(self.current_brightness * 255)
            # note： 刺激颜色修改
            # 使用红色通道作为刺激颜色（可以改为白色或其他颜色）
            painter.fillRect(self.rect(), QColor(intensity, intensity, intensity))
            # 其他颜色选项：
            # 白色刺激: QColor(intensity, intensity, intensity)
            # 绿色刺激: QColor(0, intensity, 0)
            # 蓝色刺激: QColor(0, 0, intensity)
            # 黄色刺激: QColor(intensity, intensity, 0)
        else:
            # 非激活状态 - 深灰色背景
            painter.fillRect(self.rect(), QColor(0, 0, 0))


class Page11Widget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SSVEP实验")

        # 实验参数
        self.name = ""
        self.num_trials = 10  # 试验次数（这里作为总计试验数）
        self.trial_duration = 5.0  # 单次试验持续时间（秒）
        self.inter_trial_interval = 2.0  # 试验间隔（秒）

        # 数据存储路径
        self.storage_path = self._get_default_storage_path()

        # 状态变量
        self.current_trial = 0
        self.trial_sequence = []  # 存储试验序列
        self.is_experiment_running = False
        self.current_stimulus_widget = None
        self.current_frequency_key = None  # 当前试验的频率键
        self.frequency_counts = {}  # 频率数量配置
        self.is_random_order = True  # 是否随机顺序
        
        # 相位和频率配置（字典：位置键 -> {'frequency': 频率值, 'phase': 相位值}）
        self.position_configs = {
            'top_left': {'frequency': 6, 'phase': 0},
            'top_right': {'frequency': 8, 'phase': 0},
            'bottom_left': {'frequency': 10, 'phase': 0},
            'bottom_right': {'frequency': 12, 'phase': 0}
        }

        # 定时器
        self.trial_timer = QTimer()
        self.trial_timer.timeout.connect(self.end_trial)

        self.inter_trial_timer = QTimer()
        self.inter_trial_timer.timeout.connect(self.start_next_trial)

        # 准备阶段定时器
        self.preparation_timer = QTimer()
        self.preparation_timer.timeout.connect(self.update_preparation_countdown)
        self.preparation_countdown = 5  # 准备阶段倒计时（秒）
        
        # 主帧更新定时器（统一驱动所有刺激器）
        self.master_frame_timer = QTimer()
        self.master_frame_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.master_frame_timer.timeout.connect(self.update_all_stimuli)
        self.master_timer_interval = 1000.0 / 62.5  # 62.5Hz（根据显示器实际刷新率调整）
        
        # 主定时器FPS统计
        self.master_frame_count = 0
        self.master_last_stats_time = 0.0

        # 使用水平分割器布局：左侧配置，右侧视觉刺激
        main_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        main_splitter.setChildrenCollapsible(False)
        self.setLayout(QVBoxLayout())
        self.layout().addWidget(main_splitter)
        self.layout().setContentsMargins(5, 5, 5, 5)
        self.layout().setSpacing(5)

        # ========== 左侧配置面板 ==========
        config_container = QWidget()
        config_container.setMaximumWidth(380)
        config_container.setMinimumWidth(320)
        config_container.setMaximumWidth(380)
        config_layout = QVBoxLayout(config_container)
        config_layout.setContentsMargins(10, 10, 10, 10)

        # 实验说明标签
        self.instruction_label = QLabel(
            "SSVEP实验说明\n\n"
            "• 注视闪烁的方块\n"
            "• 保持注意力集中\n"
            "• 可自定义多种刺激频率及其数量\n"
            "• 支持随机或固定顺序试验\n"
            "• 6Hz(左上) 8Hz(右上) 10Hz(左下) 12Hz(右下)"
        )
        instruction_font = self.instruction_label.font()
        instruction_font.setPointSize(11)
        instruction_font.setBold(True)
        self.instruction_label.setFont(instruction_font)
        self.instruction_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.instruction_label.setWordWrap(True)
        self.instruction_label.setStyleSheet("""
            QLabel {
                padding: 10px;
                background-color: #e3f2fd;
                border: 2px solid #2196F3;
                border-radius: 8px;
            }
        """)
        config_layout.addWidget(self.instruction_label)

        # 配置区域（使用滚动区域包装）
        config_scroll = QScrollArea()
        config_scroll.setWidgetResizable(True)
        config_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        config_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        config_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        config_widget = QWidget()
        inner_layout = QVBoxLayout(config_widget)
        inner_layout.setContentsMargins(5, 5, 5, 5)

        # 基本设置
        basic_group = QGroupBox("基本设置")
        basic_form = QFormLayout()

        self.name_input = QLineEdit()
        basic_form.addRow("受试者姓名:", self.name_input)

        self.duration_spin = QDoubleSpinBox()
        self.duration_spin.setRange(0.10, 60.00)
        self.duration_spin.setDecimals(2)
        self.duration_spin.setSingleStep(0.10)
        self.duration_spin.setValue(self.trial_duration)
        self.duration_spin.setSuffix(" 秒")
        basic_form.addRow("单次试验时长:", self.duration_spin)

        self.interval_spin = QDoubleSpinBox()
        self.interval_spin.setRange(0.00, 30.00)
        self.interval_spin.setDecimals(2)
        self.interval_spin.setSingleStep(0.10)
        self.interval_spin.setValue(self.inter_trial_interval)
        self.interval_spin.setSuffix(" 秒")
        basic_form.addRow("试验间隔:", self.interval_spin)

        # 试验顺序选择
        self.trial_order_combo = QComboBox()
        self.trial_order_combo.addItems(["随机顺序", "固定顺序"])
        basic_form.addRow("试验顺序:", self.trial_order_combo)

        basic_group.setLayout(basic_form)
        inner_layout.addWidget(basic_group)

        # 数据存储路径设置
        storage_group = QGroupBox("数据存储路径")
        storage_layout = QHBoxLayout()

        self.storage_path_label = QLabel(self.storage_path)
        self.storage_path_label.setStyleSheet("background: #f0f0f0; padding: 5px; border: 1px solid #ccc;")
        self.storage_path_label.setWordWrap(True)
        self.storage_path_label.setMaximumHeight(50)
        storage_layout.addWidget(self.storage_path_label, 1)

        self.browse_btn = QPushButton("浏览...")
        self.browse_btn.setMaximumWidth(80)
        self.browse_btn.clicked.connect(self.browse_storage_path)
        storage_layout.addWidget(self.browse_btn)

        storage_group.setLayout(storage_layout)
        inner_layout.addWidget(storage_group)

        # 频率数量配置
        frequency_group = QGroupBox("频率数量配置")
        freq_note = QLabel("设置各频率的试验数量（0表示不使用该频率）")
        freq_note.setStyleSheet("color: #666; font-size: 10px;")

        freq_main_layout = QVBoxLayout()
        freq_main_layout.addWidget(freq_note)

        freq_grid = QGridLayout()
        freq_grid.setColumnStretch(1, 1)

        # 为每个频率创建SpinBox
        self.frequency_spin_boxes = {}
        row = 0
        for freq_key, freq_text in SSVEP_FREQUENCIES.items():
            # 提取频率数字
            freq_value = int(freq_key.split('_')[1])
            label_text = f"{freq_value} Hz"
            freq_label = QLabel(label_text)
            freq_spin = QSpinBox()
            freq_spin.setRange(0, 20)
            freq_spin.setValue(1)  # 默认每种频率1个
            freq_spin.setMinimumWidth(80)

            freq_grid.addWidget(freq_label, row, 0)
            freq_grid.addWidget(freq_spin, row, 1)

            self.frequency_spin_boxes[freq_key] = freq_spin
            row += 1

        # 添加总计显示
        self.total_trials_label = QLabel("总计: 4 个试验")
        self.total_trials_label.setStyleSheet("font-weight: bold; color: #0066cc;")
        freq_grid.addWidget(self.total_trials_label, row, 0, 1, 2)

        # 连接信号以更新总计
        for spin in self.frequency_spin_boxes.values():
            spin.valueChanged.connect(self.update_total_trials)

        freq_main_layout.addLayout(freq_grid)
        frequency_group.setLayout(freq_main_layout)
        inner_layout.addWidget(frequency_group)

        # ========== 频率相位配置区域 ==========
        phase_group = QGroupBox("频率相位配置")
        phase_note = QLabel("为每个刺激位置设置频率和相位（相位范围：0-360度）")
        phase_note.setStyleSheet("color: #666; font-size: 10px;")
        
        phase_main_layout = QVBoxLayout()
        phase_main_layout.addWidget(phase_note)
        
        phase_grid = QGridLayout()
        phase_grid.setColumnStretch(1, 1)
        phase_grid.setColumnStretch(3, 1)
        
        # 位置标签映射
        position_labels = {
            'top_left': '左上角',
            'top_right': '右上角',
            'bottom_left': '左下角',
            'bottom_right': '右下角'
        }
        
        # 为每个位置创建频率和相位配置
        self.position_frequency_spins = {}
        self.position_phase_spins = {}
        
        row = 0
        for pos_key, label in position_labels.items():
            # 位置标签
            pos_label = QLabel(f"{label}:")
            pos_label.setStyleSheet("font-weight: bold;")
            phase_grid.addWidget(pos_label, row, 0, 1, 4)
            row += 1
            
            # 频率配置
            freq_label = QLabel("  频率:")
            freq_spin = QDoubleSpinBox()
            freq_spin.setRange(0.1, 100.0)
            freq_spin.setDecimals(1)
            freq_spin.setSingleStep(0.5)
            freq_spin.setValue(self.position_configs[pos_key]['frequency'])
            freq_spin.setSuffix(" Hz")
            freq_spin.setMinimumWidth(80)
            
            phase_grid.addWidget(freq_label, row, 0)
            phase_grid.addWidget(freq_spin, row, 1)
            
            self.position_frequency_spins[pos_key] = freq_spin
            
            # 相位配置
            phase_label = QLabel("  相位:")
            phase_spin = QSpinBox()
            phase_spin.setRange(0, 360)
            phase_spin.setSingleStep(15)
            phase_spin.setValue(self.position_configs[pos_key]['phase'])
            phase_spin.setSuffix(" °")
            phase_spin.setMinimumWidth(80)
            
            phase_grid.addWidget(phase_label, row, 2)
            phase_grid.addWidget(phase_spin, row, 3)
            
            self.position_phase_spins[pos_key] = phase_spin
            
            row += 1
        
        phase_main_layout.addLayout(phase_grid)
        
        # 添加保存配置按钮
        save_config_btn = QPushButton("💾 保存配置")
        save_config_btn.setStyleSheet("""
            QPushButton {
                background-color: #2196F3;
                color: white;
                border: none;
                padding: 8px 16px;
                font-size: 12px;
                font-weight: bold;
                border-radius: 4px;
                margin-top: 10px;
            }
            QPushButton:hover {
                background-color: #1976D2;
            }
            QPushButton:pressed {
                background-color: #0D47A1;
            }
        """)
        save_config_btn.clicked.connect(self.save_configuration)
        phase_main_layout.addWidget(save_config_btn)
        
        phase_group.setLayout(phase_main_layout)
        inner_layout.addWidget(phase_group)

        # 添加伸缩因子，让配置区域紧凑排列
        inner_layout.addStretch()

        config_scroll.setWidget(config_widget)
        config_layout.addWidget(config_scroll, 1)

        # ========== 右侧视觉刺激区域 ==========
        stimulus_container = QWidget()
        stimulus_layout = QVBoxLayout(stimulus_container)
        stimulus_layout.setContentsMargins(10, 10, 10, 10)
        stimulus_layout.setSpacing(5)

        # 使用垂直分割器将刺激区域和控制区域分开
        right_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        right_splitter.setChildrenCollapsible(False)

        # 设置分割比例：刺激区域8，控制区域2
        right_splitter.setStretchFactor(0, 8)
        right_splitter.setStretchFactor(1, 2)

        # 上半部分：视觉刺激区域
        stimulus_area = QWidget()
        stimulus_area.setFixedHeight(700)  # 设置固定高度，避免被压扁
        stimulus_area_layout = QVBoxLayout(stimulus_area)
        stimulus_area_layout.setContentsMargins(5, 5, 5, 5)

        # 视觉刺激显示区域标题
        stimulus_title = QLabel("视觉刺激显示区域")
        title_font = stimulus_title.font()
        title_font.setPointSize(14)
        title_font.setBold(True)
        stimulus_title.setFont(title_font)
        stimulus_title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        stimulus_title.setStyleSheet("""
            padding: 8px;
            background-color: #f5f5f5;
            border-radius: 5px;
        """)
        stimulus_area_layout.addWidget(stimulus_title)

        # 创建视觉刺激网格
        self.stimulus_group = QGroupBox("4个刺激位置")
        self.stimulus_group.setStyleSheet("""
            QGroupBox {
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #cccccc;
                border-radius: 8px;
                margin: 5px;
                padding-top: 15px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
            }
        """)

        # 使用居中容器包装网格布局
        center_container = QWidget()
        center_container.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding
        )
        center_layout = QVBoxLayout(center_container)
        center_layout.setContentsMargins(20, 20, 20, 20)
        center_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        # 添加刺激网格到stimulus_area_layout
        stimulus_area_layout.addWidget(center_container, 1)

        # 使用网格布局
        self.stimulus_grid = QGridLayout()
        self.stimulus_grid.setSpacing(20)  # 增加间距
        self.stimulus_widgets = {}

        # 行0，列0：左上角
        self.top_left_stimulus = VisualStimulusWidget(
            frequency=self.position_configs['top_left']['frequency'],
            position_label="左上"
        )
        self.top_left_stimulus.set_phase(self.position_configs['top_left']['phase'])
        self.top_left_stimulus.setMinimumSize(500, 300)
        self.top_left_stimulus.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed
        )
        self.top_left_stimulus.setStyleSheet("""
            QWidget {
                border: 3px solid #666;
                border-radius: 10px;
                background-color: #222;
            }
        """)
        self.stimulus_grid.addWidget(self.top_left_stimulus, 0, 0)
        self.stimulus_widgets['top_left'] = self.top_left_stimulus

        # 行0，列1：右上角
        self.top_right_stimulus = VisualStimulusWidget(
            frequency=self.position_configs['top_right']['frequency'],
            position_label="右上"
        )
        self.top_right_stimulus.set_phase(self.position_configs['top_right']['phase'])
        self.top_right_stimulus.setMinimumSize(500, 300)
        self.top_right_stimulus.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed
        )
        self.top_right_stimulus.setStyleSheet("""
            QWidget {
                border: 3px solid #666;
                border-radius: 10px;
                background-color: #222;
            }
        """)
        self.stimulus_grid.addWidget(self.top_right_stimulus, 0, 1)
        self.stimulus_widgets['top_right'] = self.top_right_stimulus

        # 行1，列0：左下角
        self.bottom_left_stimulus = VisualStimulusWidget(
            frequency=self.position_configs['bottom_left']['frequency'],
            position_label="左下"
        )
        self.bottom_left_stimulus.set_phase(self.position_configs['bottom_left']['phase'])
        self.bottom_left_stimulus.setMinimumSize(500, 300)
        self.bottom_left_stimulus.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed
        )
        self.bottom_left_stimulus.setStyleSheet("""
            QWidget {
                border: 3px solid #666;
                border-radius: 10px;
                background-color: #222;
            }
        """)
        self.stimulus_grid.addWidget(self.bottom_left_stimulus, 1, 0)
        self.stimulus_widgets['bottom_left'] = self.bottom_left_stimulus

        # 行1，列1：右下角
        self.bottom_right_stimulus = VisualStimulusWidget(
            frequency=self.position_configs['bottom_right']['frequency'],
            position_label="右下"
        )
        self.bottom_right_stimulus.set_phase(self.position_configs['bottom_right']['phase'])
        self.bottom_right_stimulus.setMinimumSize(500, 300)
        self.bottom_right_stimulus.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed
        )
        self.bottom_right_stimulus.setStyleSheet("""
            QWidget {
                border: 3px solid #666;
                border-radius: 10px;
                background-color: #222;
            }
        """)
        self.stimulus_grid.addWidget(self.bottom_right_stimulus, 1, 1)
        self.stimulus_widgets['bottom_right'] = self.bottom_right_stimulus

        # 添加网格到居中容器
        center_layout.addLayout(self.stimulus_grid)

        # 将居中容器添加到GroupBox
        groupbox_layout = QVBoxLayout()
        groupbox_layout.setContentsMargins(10, 10, 10, 10)
        groupbox_layout.addWidget(center_container, alignment=QtCore.Qt.AlignmentFlag.AlignCenter)
        self.stimulus_group.setLayout(groupbox_layout)

        # 下半部分：控制按钮和状态显示
        control_area = QWidget()
        control_area.setFixedHeight(180)  # 设置固定高度，避免纵向溢出
        control_area_layout = QVBoxLayout(control_area)
        control_area_layout.setContentsMargins(5, 5, 5, 5)

        # 控制按钮区域
        control_widget = QWidget()
        control_layout = QHBoxLayout(control_widget)
        control_layout.setContentsMargins(10, 10, 10, 10)

        self.start_button = QPushButton("开始实验")
        self.start_button.setMinimumHeight(35)  # 减小高度
        self.start_button.setStyleSheet("""
            QPushButton {
                background-color: #4CAF50;
                color: white;
                border: none;
                padding: 8px 20px;
                font-size: 14px;
                font-weight: bold;
                border-radius: 6px;
            }
            QPushButton:hover {
                background-color: #45a049;
                transform: scale(1.02);
            }
            QPushButton:pressed {
                background-color: #3d8b40;
            }
            QPushButton:disabled {
                background-color: #cccccc;
            }
        """)
        self.start_button.clicked.connect(self.start_experiment)

        self.stop_button = QPushButton("停止实验")
        self.stop_button.setMinimumHeight(35)  # 减小高度
        self.stop_button.setStyleSheet("""
            QPushButton {
                background-color: #f44336;
                color: white;
                border: none;
                padding: 8px 20px;
                font-size: 14px;
                font-weight: bold;
                border-radius: 6px;
            }
            QPushButton:hover {
                background-color: #da190b;
                transform: scale(1.02);
            }
            QPushButton:pressed {
                background-color: #c62828;
            }
            QPushButton:disabled {
                background-color: #cccccc;
            }
        """)
        self.stop_button.clicked.connect(self.stop_experiment)
        self.stop_button.setEnabled(False)

        control_layout.addWidget(self.start_button)
        control_layout.addWidget(self.stop_button)

        control_area_layout.addWidget(control_widget)

        # 状态显示区域
        status_widget = QWidget()
        status_layout = QVBoxLayout(status_widget)
        status_layout.setContentsMargins(5, 3, 5, 8)  # 减小边距，节省空间

        self.status_label = QLabel("就绪")
        self.status_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.status_label.setFixedHeight(30)  # 减小高度
        self.status_label.setStyleSheet("""
            font-size: 14px;
            padding: 6px;
            background-color: #f5f5f5;
            border: 1px solid #ddd;
            border-radius: 4px;
            font-weight: bold;
        """)
        status_layout.addWidget(self.status_label)

        # 进度显示
        self.progress_label = QLabel("试验进度: 0 / 0")
        self.progress_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.progress_label.setFixedHeight(25)  # 减小高度
        self.progress_label.setStyleSheet("""
            font-size: 12px;
            padding: 6px;
            background-color: #e8f5e9;
            border: 1px solid #4CAF50;
            border-radius: 4px;
        """)
        status_layout.addWidget(self.progress_label)

        # 准备阶段倒计时显示
        self.countdown_label = QLabel("")
        countdown_font = self.countdown_label.font()
        countdown_font.setPointSize(24)  # 减小字体大小
        countdown_font.setBold(True)
        self.countdown_label.setFont(countdown_font)
        self.countdown_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.countdown_label.setFixedHeight(40)  # 减小高度
        self.countdown_label.setStyleSheet("""
            color: #2196F3;
            background-color: rgba(33, 150, 243, 0.1);
            border: 2px solid #2196F3;
            border-radius: 8px;
            font-weight: bold;
        """)
        self.countdown_label.hide()  # 初始隐藏
        status_layout.addWidget(self.countdown_label)

        control_area_layout.addWidget(status_widget)

        # 添加到分割器
        right_splitter.addWidget(self.stimulus_group)
        right_splitter.addWidget(control_area)

        # 将分割器添加到stimulus_container
        stimulus_layout.addWidget(right_splitter, 1)

        # 添加到分割器
        main_splitter.addWidget(config_container)
        main_splitter.addWidget(stimulus_container)

        # 设置分割比例：左侧1，右侧3（让刺激区域更大）
        main_splitter.setStretchFactor(0, 1)
        main_splitter.setStretchFactor(1, 3)

        # 保存引用以便后续控制显示/隐藏
        self.main_splitter = main_splitter
        self.config_container = config_container
        self.stimulus_container = stimulus_container
        
        # 保存原始样式和窗口状态
        self.original_stylesheet = self.styleSheet()
        self.was_fullscreen = False
        
        # 首次检测显示器刷新率（窗口可能还未显示）
        self.detect_screen_refresh_rate()
        
        # 加载保存的配置
        self.load_configuration()
    
    def showEvent(self, event):
        """窗口显示事件 - 重新检测刷新率（此时窗口已分配到具体显示器）"""
        super().showEvent(event)
        # 延迟检测，确保窗口完全显示
        QtCore.QTimer.singleShot(100, self.detect_screen_refresh_rate)

    def update_total_trials(self):
        """更新试验总数显示"""
        total = sum(spin.value() for spin in self.frequency_spin_boxes.values())
        self.total_trials_label.setText(f"总计: {total} 个试验")
    
    def detect_screen_refresh_rate(self):
        """检测显示器真实刷新率（检测窗口所在的显示器）"""
        # note: 刷新率检测
        try:
            # 获取窗口所在的屏幕（而不是主屏幕）
            screen = self.screen()
            if screen is None:
                # 如果窗口还没显示，使用主屏幕
                screen = QApplication.primaryScreen()
                print("[系统检测] 窗口未显示，使用主显示器")
            
            if screen:
                refresh_rate = screen.refreshRate()
                screen_name = screen.name() if hasattr(screen, 'name') else "未知"
                screen_geometry = screen.geometry()
                
                print(f"[系统检测] 显示器: {screen_name}")
                print(f"[系统检测] 分辨率: {screen_geometry.width()}x{screen_geometry.height()}")
                print(f"[系统检测] 刷新率: {refresh_rate} Hz")
                
                # note: 更新刷新率到刺激器和主定时器
                # 更新所有刺激器的刷新率
                for widget in self.stimulus_widgets.values():
                    widget.set_refresh_rate(refresh_rate)
                
                # note:更新主定时器间隔
                self.master_timer_interval = 1000.0 / refresh_rate
                print(f"[系统配置] 主定时器间隔: {self.master_timer_interval:.2f} ms")
            else:
                print("[警告] 无法检测显示器刷新率，使用默认60Hz")
        except Exception as e:
            print(f"[错误] 检测刷新率失败: {e}，使用默认60Hz")
    
    def update_all_stimuli(self):
        """主定时器回调：更新所有激活的刺激器"""
        current_time = time.perf_counter()
        
        # 统计主定时器FPS
        if self.master_last_stats_time == 0.0:
            self.master_last_stats_time = current_time
        
        self.master_frame_count += 1
        
        if current_time - self.master_last_stats_time >= 1.0:
            master_fps = self.master_frame_count / (current_time - self.master_last_stats_time)
            print(f"[主定时器] 实际FPS: {master_fps:.2f}")
            self.master_frame_count = 0
            self.master_last_stats_time = current_time
        
        # 更新所有激活的刺激器
        for widget in self.stimulus_widgets.values():
            if widget.is_active:
                widget.update_frame()
    
    def save_configuration(self):
        """保存当前配置到文件"""
        try:
            import json
            
            # 读取当前配置
            config = {
                'trial_duration': self.duration_spin.value(),
                'inter_trial_interval': self.interval_spin.value(),
                'trial_order': self.trial_order_combo.currentIndex(),
                'frequency_counts': {},
                'position_configs': {}
            }
            
            # 保存频率数量配置
            for freq_key, spin in self.frequency_spin_boxes.items():
                config['frequency_counts'][freq_key] = spin.value()
            
            # 保存频率相位配置
            for pos_key in self.position_configs.keys():
                config['position_configs'][pos_key] = {
                    'frequency': self.position_frequency_spins[pos_key].value(),
                    'phase': self.position_phase_spins[pos_key].value()
                }
            
            # 确保配置目录存在
            config_dir = 'config'
            if not os.path.exists(config_dir):
                os.makedirs(config_dir)
            
            # 保存到文件
            config_file = os.path.join(config_dir, 'ssvep_config.json')
            with open(config_file, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            
            QMessageBox.information(
                self,
                "保存成功",
                f"配置已保存到:\n{os.path.abspath(config_file)}"
            )
        
        except Exception as e:
            QMessageBox.warning(
                self,
                "保存失败",
                f"保存配置时出错:\n{str(e)}"
            )
    
    def load_configuration(self):
        """从文件加载配置"""
        try:
            import json
            
            config_file = 'config/ssvep_config.json'
            if not os.path.exists(config_file):
                return  # 文件不存在，使用默认配置
            
            with open(config_file, 'r', encoding='utf-8') as f:
                config = json.load(f)
            
            # 应用基本设置
            if 'trial_duration' in config:
                self.duration_spin.setValue(config['trial_duration'])
            if 'inter_trial_interval' in config:
                self.interval_spin.setValue(config['inter_trial_interval'])
            if 'trial_order' in config:
                self.trial_order_combo.setCurrentIndex(config['trial_order'])
            
            # 应用频率数量配置
            if 'frequency_counts' in config:
                for freq_key, count in config['frequency_counts'].items():
                    if freq_key in self.frequency_spin_boxes:
                        self.frequency_spin_boxes[freq_key].setValue(count)
            
            # 应用频率相位配置
            if 'position_configs' in config:
                for pos_key, pos_config in config['position_configs'].items():
                    if pos_key in self.position_frequency_spins:
                        if 'frequency' in pos_config:
                            self.position_frequency_spins[pos_key].setValue(pos_config['frequency'])
                        if 'phase' in pos_config:
                            self.position_phase_spins[pos_key].setValue(pos_config['phase'])
                        
                        # 更新内部配置
                        self.position_configs[pos_key]['frequency'] = pos_config.get('frequency', 6)
                        self.position_configs[pos_key]['phase'] = pos_config.get('phase', 0)
            
            print(f"已加载配置: {config_file}")
        
        except Exception as e:
            print(f"加载配置失败: {str(e)}")
            # 加载失败时使用默认配置，不显示错误提示

    def _get_default_storage_path(self):
        """获取默认存储路径"""
        try:
            import json
            config_file = "config/app_config.json"
            if os.path.exists(config_file):
                with open(config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    return config.get('storage', {}).get('data_directory', 'data/experiments')
        except:
            pass
        return 'data/experiments'

    def browse_storage_path(self):
        """浏览并选择存储路径"""
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择数据存储目录",
            self.storage_path,
            QFileDialog.Option.ShowDirsOnly
        )
        if directory:
            self.storage_path = directory
            self.storage_path_label.setText(directory)

    def start_preparation_phase(self):
        """开始5秒准备阶段"""
        # 保存当前窗口状态
        main_window = self.window()
        self.was_fullscreen = main_window.isFullScreen()
        
        # 保存主窗口原始样式
        if not hasattr(self, 'original_main_window_stylesheet'):
            self.original_main_window_stylesheet = main_window.styleSheet()
        
        # 进入全屏模式
        main_window.showFullScreen()
        
        # 设置主窗口黑色背景
        main_window.setStyleSheet("""
            QMainWindow {
                background-color: #000000;
            }
            QWidget {
                background-color: #000000;
            }
        """)
        
        # 设置黑色背景
        self.setStyleSheet("""
            QWidget#Page11Widget {
                background-color: #000000;
            }
        """)
        self.setObjectName("Page11Widget")
        
        # 设置stimulus_container黑色背景
        self.stimulus_container.setStyleSheet("""
            QWidget {
                background-color: #000000;
            }
        """)
        
        # 设置stimulus_group透明背景和白色边框
        self.stimulus_group.setStyleSheet("""
            QGroupBox {
                font-weight: bold;
                font-size: 13px;
                color: #ffffff;
                border: 0px solid #ffffff;
                border-radius: 8px;
                margin: 5px;
                padding-top: 15px;
                background-color: transparent;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
                color: #ffffff;
            }
        """)
        
        # 显示倒计时标签（白色文字）
        self.countdown_label.setStyleSheet("""
            color: #ffffff;
            background-color: rgba(33, 150, 243, 0.3);
            border: 2px solid #2196F3;
            border-radius: 8px;
            font-weight: bold;
        """)
        self.countdown_label.show()

        # 隐藏配置相关组件
        self.instruction_label.hide()

        # 隐藏左侧配置面板，让右侧区域占据全部空间
        self.config_container.hide()

        # 更新状态（白色文字，半透明背景）
        self.status_label.setText("准备阶段，请调整坐姿并放松...")
        self.status_label.setStyleSheet("""
            font-size: 16px; 
            padding: 1px; 
            background-color: rgba(255, 152, 0, 0.3); 
            border: 2px solid #ff9800; 
            border-radius: 5px; 
            font-weight: bold;
            color: #ffffff;
        """)
        
        # 更新进度标签样式（白色文字）
        self.progress_label.setStyleSheet("""
            font-size: 12px;
            padding: 6px;
            background-color: rgba(76, 175, 80, 0.3);
            border: 1px solid #4CAF50;
            border-radius: 4px;
            color: #ffffff;
        """)

        # 开始倒计时
        self.preparation_countdown = 5
        self.countdown_label.setText(str(self.preparation_countdown))
        self.preparation_timer.start(1000)  # 每秒更新

    def update_preparation_countdown(self):
        """更新准备阶段倒计时"""
        self.preparation_countdown -= 1

        if self.preparation_countdown > 0:
            self.countdown_label.setText(str(self.preparation_countdown))
        else:
            # 准备阶段结束
            self.preparation_timer.stop()
            self.countdown_label.hide()

            # 开始第一个试验
            self.start_next_trial()

    def _generate_trial_sequence(self):
        """根据配置生成试验序列"""
        # 构建基础序列
        base_sequence = []
        for freq_key, count in self.frequency_counts.items():
            if count > 0:
                base_sequence.extend([freq_key] * count)

        # 根据顺序选择打乱或保持
        if self.is_random_order:
            sequence = base_sequence.copy()
            random.shuffle(sequence)
        else:
            sequence = base_sequence.copy()

        self.trial_sequence = sequence
        self.num_trials = len(sequence)

    def start_experiment(self):
        """开始实验"""
        self.name = self.name_input.text().strip()
        if not self.name:
            QMessageBox.warning(self, "警告", "请输入受试者姓名")
            return

        # 获取频率配置
        self.frequency_counts = {}
        for freq_key, spin in self.frequency_spin_boxes.items():
            count = spin.value()
            if count > 0:
                self.frequency_counts[freq_key] = count

        # 验证至少配置了一个频率
        if len(self.frequency_counts) == 0:
            QMessageBox.warning(self, "警告", "请至少配置一个频率的试验数量！")
            return
        
        # 读取并应用频率相位配置
        for pos_key in self.position_configs.keys():
            freq = self.position_frequency_spins[pos_key].value()
            phase = self.position_phase_spins[pos_key].value()
            self.position_configs[pos_key]['frequency'] = freq
            self.position_configs[pos_key]['phase'] = phase
            
            # 应用到刺激器
            widget = self.stimulus_widgets[pos_key]
            widget.set_frequency(freq)
            widget.set_phase(phase)

        # 获取其他参数
        self.trial_duration = self.duration_spin.value()
        self.inter_trial_interval = self.interval_spin.value()
        self.is_random_order = (self.trial_order_combo.currentIndex() == 0)

        # 【重要】停止所有正在运行的定时器（防止重复启动）
        self.trial_timer.stop()
        self.inter_trial_timer.stop()
        self.preparation_timer.stop()
        self.master_frame_timer.stop()

        # 停止所有刺激
        for widget in self.stimulus_widgets.values():
            widget.stop_stimulation()
        
        # 启动主帧更新定时器
        self.master_frame_count = 0
        self.master_last_stats_time = 0.0
        # note: 启动主帧更新定时器
        self.master_frame_timer.start(int(self.master_timer_interval))

        # 生成试验序列
        self._generate_trial_sequence()

        # 计算总试验数
        total_trials = sum(self.frequency_counts.values())

        # 启动自动录制
        main_window = self.window()
        if hasattr(main_window, 'start_auto_recording'):
            success = main_window.start_auto_recording(
                experiment_name="ssvep_experiment",
                participant_id=self.name,
                page_name="Page11_SSVEP",
                storage_path=self.storage_path
            )
            if not success:
                QMessageBox.warning(self, "错误", "启动数据记录失败！")
                return

        # 记录事件：实验开始
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                'session_start',
                'experiment',
                'Page11_SSVEP',
                metadata={
                    'participant': self.name,
                    'total_trials': total_trials,
                    'trial_duration': self.trial_duration,
                    'inter_trial_interval': self.inter_trial_interval,
                    'trial_order': '随机' if self.is_random_order else '固定',
                    'frequency_counts': self.frequency_counts,
                    'position_configs': self.position_configs  # 记录频率相位配置
                }
            )

        # 初始化试验计数器
        self.current_trial = 0

        self.is_experiment_running = True
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)

        # 进入准备阶段
        self.start_preparation_phase()

    def start_next_trial(self):
        """开始下一个试验"""
        # 【重要】首先检查实验是否还在运行
        if not self.is_experiment_running:
            return

        # 检查是否完成所有试验
        if self.current_trial >= self.num_trials:
            self.finish_experiment()
            return

        # 【重要】停止所有定时器，防止竞态条件
        self.trial_timer.stop()
        self.inter_trial_timer.stop()

        # 停止所有刺激
        for widget in self.stimulus_widgets.values():
            widget.stop_stimulation()

        # 从试验序列中获取当前频率
        self.current_frequency_key = self.trial_sequence[self.current_trial]
        freq_value = int(self.current_frequency_key.split('_')[1])
        position_key = SSVEP_FREQUENCY_POSITIONS[self.current_frequency_key]

        # 记录事件：试验开始
        main_window = self.window()
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                f'trial_{self.current_trial + 1}_start',
                'experiment',
                'Page11_SSVEP',
                metadata={
                    'trial': self.current_trial + 1,
                    'frequency': freq_value,
                    'frequency_key': self.current_frequency_key,
                    'position': position_key,
                    'trial_duration': self.trial_duration,
                    'configured_frequency': self.position_configs[position_key]['frequency'],
                    'configured_phase': self.position_configs[position_key]['phase']
                }
            )

        # 启动对应位置的刺激器
        self.current_stimulus_widget = self.stimulus_widgets[position_key]
        # 使用配置的频率和相位，而不是固定映射的频率
        configured_freq = self.position_configs[position_key]['frequency']
        configured_phase = self.position_configs[position_key]['phase']
        self.current_stimulus_widget.set_frequency(configured_freq)
        self.current_stimulus_widget.set_phase(configured_phase)
        # 先显示注视点（白色十字）0.5秒，再启动刺激与计时
        # 在注视点期间显示提示
        self.status_label.setText("注视十字（准备）...")
        self.status_label.setStyleSheet("""
            font-size: 16px; 
            padding: 1px; 
            background-color: rgba(33, 150, 243, 0.3); 
            border: 2px solid #2196F3; 
            border-radius: 5px; 
            font-weight: bold;
            color: #ffffff;
        """)

        # 显示注视点 500ms
        self.current_stimulus_widget.show_fixation(500)

        # 延迟开始刺激的回调
        def _start_stim(widget=self.current_stimulus_widget, fv=freq_value):
            # 开始刺激
            widget.start_stimulation()

            # 更新UI为试验进行中
            freq_text = f"{fv} Hz"
            self.status_label.setText(f"试验 {self.current_trial + 1}: {freq_text}")
            self.status_label.setStyleSheet("""
                font-size: 16px; 
                padding: 1px; 
                background-color: rgba(76, 175, 80, 0.3); 
                border: 2px solid #4CAF50; 
                border-radius: 5px; 
                font-weight: bold;
                color: #ffffff;
            """)
            # note ： 字体显示不全 padding调整为1px
            self.progress_label.setText(f"试验进度: {self.current_trial + 1} / {self.num_trials}")

            # 启动试验定时器
            self.trial_timer.start(int(self.trial_duration * 1000))

        QtCore.QTimer.singleShot(500, _start_stim)

    def end_trial(self):
        """结束当前试验"""
        # 【重要】检查实验是否还在运行
        if not self.is_experiment_running:
            return

        # 记录事件：试验结束
        main_window = self.window()
        if hasattr(main_window, 'data_manager'):
            freq_value = int(self.current_frequency_key.split('_')[1]) if self.current_frequency_key else 0
            main_window.data_manager.add_event_marker(
                f'trial_{self.current_trial + 1}_end',
                'experiment',
                'Page11_SSVEP',
                metadata={
                    'trial': self.current_trial + 1,
                    'frequency': freq_value,
                    'frequency_key': self.current_frequency_key
                }
            )

        # 停止当前刺激
        if self.current_stimulus_widget:
            self.current_stimulus_widget.stop_stimulation()

        self.current_trial += 1

        # 开始间隔
        if self.current_trial < self.num_trials:
            self.status_label.setText("休息中...")
            self.status_label.setStyleSheet("""
                font-size: 16px; 
                padding: 1px; 
                background-color: rgba(158, 158, 158, 0.3); 
                border: 2px solid #9e9e9e; 
                border-radius: 5px; 
                font-weight: bold;
                color: #ffffff;
            """)
            # 【关键修复】先停止inter_trial_timer，防止重复启动
            self.inter_trial_timer.stop()
            self.inter_trial_timer.start(int(self.inter_trial_interval * 1000))
        else:
            # 所有试验完成
            self.finish_experiment()

    def finish_experiment(self):
        """完成实验"""
        main_window = self.window()

        # 停止所有刺激
        for widget in self.stimulus_widgets.values():
            widget.stop_stimulation()

        # 停止定时器
        self.trial_timer.stop()
        self.inter_trial_timer.stop()
        self.preparation_timer.stop()
        self.master_frame_timer.stop()

        # 记录事件：Session 结束
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                'session_end',
                'experiment',
                'Page11_SSVEP',
                metadata={
                    'total_trials_completed': self.num_trials,
                    'participant': self.name
                }
            )
        
        # 【关键修复】延迟停止录制，确保所有标记都已写入文件
        # 使用QTimer.singleShot延迟200ms后再停止录制和恢复界面
        QtCore.QTimer.singleShot(200, self._finish_experiment_cleanup)

        # 隐藏倒计时标签
        self.countdown_label.hide()
        
        # 恢复主窗口原始样式
        if hasattr(self, 'original_main_window_stylesheet'):
            main_window.setStyleSheet(self.original_main_window_stylesheet)
        
        # 恢复原始样式
        self.setStyleSheet(self.original_stylesheet)
        self.stimulus_container.setStyleSheet("")
        
        # 恢复stimulus_group原始样式
        self.stimulus_group.setStyleSheet("""
            QGroupBox {
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #cccccc;
                border-radius: 8px;
                margin: 5px;
                padding-top: 15px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
            }
        """)
        
        # 退出全屏（恢复到原始状态）
        if not self.was_fullscreen:
            main_window.showNormal()

        # 重新显示左侧配置面板
        self.config_container.show()

        # 重新显示实验说明
        self.instruction_label.show()

        # 重置状态
        self.is_experiment_running = False
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.start_button.show()  # 显示开始按钮

        # 恢复状态和进度标签到初始状态
        self.status_label.setText("就绪")
        self.status_label.setFixedHeight(30)
        self.status_label.setStyleSheet("""
            font-size: 14px;
            padding: 6px;
            background-color: #f5f5f5;
            border: 1px solid #ddd;
            border-radius: 4px;
            font-weight: bold;
        """)
        self.progress_label.setText("试验进度: 0 / 0")
        self.progress_label.setFixedHeight(25)
        self.progress_label.setStyleSheet("""
            font-size: 12px;
            padding: 6px;
            background-color: #e8f5e9;
            border: 1px solid #4CAF50;
            border-radius: 4px;
        """)
        
        # 恢复倒计时标签样式
        self.countdown_label.setStyleSheet("""
            color: #2196F3;
            background-color: rgba(33, 150, 243, 0.1);
            border: 2px solid #2196F3;
            border-radius: 8px;
            font-weight: bold;
        """)

        # 显示完成消息
        QMessageBox.information(
            self,
            "实验完成",
            f"实验已完成！\n"
            f"受试者: {self.name}\n"
            f"完成试验数: {self.num_trials}\n"
            f"试验顺序: {'随机' if self.is_random_order else '固定'}"
        )
    
    def _finish_experiment_cleanup(self):
        """完成实验后的清理工作（在标记写入后执行）"""
        main_window = self.window()
        
        # 停止自动录制
        if hasattr(main_window, 'stop_auto_recording'):
            main_window.stop_auto_recording()

    def stop_experiment(self):
        """停止实验"""
        if not self.is_experiment_running:
            return

        main_window = self.window()

        # 停止所有刺激
        for widget in self.stimulus_widgets.values():
            widget.stop_stimulation()

        # 停止定时器
        self.trial_timer.stop()
        self.inter_trial_timer.stop()
        self.preparation_timer.stop()
        self.master_frame_timer.stop()

        # 记录事件：Session 停止（手动停止）
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                'session_stopped',
                'experiment',
                'Page11_SSVEP',
                metadata={
                    'trials_completed': self.current_trial,
                    'total_trials': self.num_trials,
                    'participant': self.name,
                    'stop_type': 'manual'
                }
            )
        
        # 【关键修复】延迟停止录制，确保所有标记都已写入文件
        QtCore.QTimer.singleShot(200, self._stop_experiment_cleanup)

        # 隐藏倒计时标签
        self.countdown_label.hide()
        
        # 恢复主窗口原始样式
        if hasattr(self, 'original_main_window_stylesheet'):
            main_window.setStyleSheet(self.original_main_window_stylesheet)
        
        # 恢复原始样式
        self.setStyleSheet(self.original_stylesheet)
        self.stimulus_container.setStyleSheet("")
        
        # 恢复stimulus_group原始样式
        self.stimulus_group.setStyleSheet("""
            QGroupBox {
                font-weight: bold;
                font-size: 13px;
                border: 2px solid #cccccc;
                border-radius: 8px;
                margin: 5px;
                padding-top: 15px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px 0 5px;
            }
        """)
        
        # 退出全屏（恢复到原始状态）
        if not self.was_fullscreen:
            main_window.showNormal()

        # 重新显示左侧配置面板
        self.config_container.show()

        # 重新显示实验说明
        self.instruction_label.show()

        # 重置状态
        self.is_experiment_running = False
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.start_button.show()  # 显示开始按钮

        # 恢复状态和进度标签到初始状态
        self.status_label.setText("就绪")
        self.status_label.setFixedHeight(30)
        self.status_label.setStyleSheet("""
            font-size: 14px;
            padding: 6px;
            background-color: #f5f5f5;
            border: 1px solid #ddd;
            border-radius: 4px;
            font-weight: bold;
        """)
        self.progress_label.setText("试验进度: 0 / 0")
        self.progress_label.setFixedHeight(25)
        self.progress_label.setStyleSheet("""
            font-size: 12px;
            padding: 6px;
            background-color: #e8f5e9;
            border: 1px solid #4CAF50;
            border-radius: 4px;
        """)
        
        # 恢复倒计时标签样式
        self.countdown_label.setStyleSheet("""
            color: #2196F3;
            background-color: rgba(33, 150, 243, 0.1);
            border: 2px solid #2196F3;
            border-radius: 8px;
            font-weight: bold;
        """)

        QMessageBox.information(self, "实验停止", "实验已手动停止")
    
    def _stop_experiment_cleanup(self):
        """停止实验后的清理工作（在标记写入后执行）"""
        main_window = self.window()
        
        # 停止自动录制
        if hasattr(main_window, 'stop_auto_recording'):
            main_window.stop_auto_recording()
