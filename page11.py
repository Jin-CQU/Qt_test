# page11.py - SSVEP实验页面

import sys
import os
import random
import time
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
    
    使用高精度定时器和时间戳校准，确保闪烁频率准确性
    """

    def __init__(self, frequency=6, position_label="", parent=None):
        super().__init__(parent)
        self.frequency = frequency
        self.position_label = position_label
        self.is_active = False
        self.current_state = False
        self.setMinimumSize(150, 150)

        # 高精度定时器（Qt.TimerType.PreciseTimer）
        self.flash_timer = QTimer()
        self.flash_timer.setTimerType(QtCore.Qt.TimerType.PreciseTimer)
        self.flash_timer.timeout.connect(self.toggle_state)
        
        # 时间戳校准相关
        self.start_time = 0.0  # 刺激开始时间
        self.expected_toggles = 0  # 期望的切换次数
        self.actual_toggles = 0  # 实际切换次数
        self.toggle_times = []  # 记录切换时间戳（用于分析）
        
        # 频率监控统计
        self.frame_count = 0
        self.last_stats_time = 0.0

    def set_frequency(self, frequency):
        """设置刺激频率"""
        self.frequency = frequency

    def start_stimulation(self):
        """开始刺激
        
        使用高精度定时器，并记录开始时间用于后续校准
        """
        if self.frequency > 0:
            # 使用浮点数保持精度，由Qt内部处理
            interval_ms = 1000.0 / (2.0 * self.frequency)
            
            # 记录开始时间和初始化计数器
            self.start_time = time.perf_counter()
            self.expected_toggles = 0
            self.actual_toggles = 0
            self.toggle_times = []
            self.frame_count = 0
            self.last_stats_time = self.start_time
            
            # 启动高精度定时器
            self.flash_timer.start(int(interval_ms))
            self.is_active = True
            self.current_state = False
            self.update()

    def stop_stimulation(self):
        """停止刺激"""
        self.flash_timer.stop()
        self.is_active = False
        self.current_state = False
        
        # 输出频率统计信息（用于调试和验证）
        if self.actual_toggles > 0 and len(self.toggle_times) > 1:
            duration = self.toggle_times[-1] - self.toggle_times[0]
            actual_freq = (self.actual_toggles / 2.0) / duration if duration > 0 else 0
            print(f"[{self.position_label}] 设定频率: {self.frequency} Hz, "
                  f"实际频率: {actual_freq:.3f} Hz, "
                  f"切换次数: {self.actual_toggles}, "
                  f"持续时间: {duration:.3f}s")
        
        self.update()  # 立即更新界面

    def toggle_state(self):
        """切换闪烁状态（带时间戳校准）"""
        current_time = time.perf_counter()
        
        # 记录切换时间
        self.toggle_times.append(current_time)
        self.actual_toggles += 1
        
        # 计算期望的切换次数（基于精确时间）
        elapsed = current_time - self.start_time
        self.expected_toggles = int(elapsed * 2 * self.frequency)
        
        # 时间校准：如果实际切换落后于期望，跳过本次显示更新
        # 这样可以让频率更接近目标值
        if self.actual_toggles < self.expected_toggles - 1:
            # 落后太多，不切换状态，等待追赶
            return
        
        # 正常切换状态
        self.current_state = not self.current_state
        self.frame_count += 1
        
        # 每秒输出一次统计信息（调试用）
        if current_time - self.last_stats_time >= 1.0:
            actual_freq = self.frame_count / (current_time - self.last_stats_time)
            # print(f"[{self.position_label}] 瞬时频率: {actual_freq:.2f} Hz (目标: {self.frequency} Hz)")
            self.frame_count = 0
            self.last_stats_time = current_time
        
        self.update()

    def paintEvent(self, event):
        """绘制刺激方块"""
        painter = QPainter(self)
        if self.is_active and self.current_state:
            # 亮状态 - 使用高对比度颜色
            painter.fillRect(self.rect(), QColor(255, 0, 0))  # 红色
        else:
            # 暗状态
            painter.fillRect(self.rect(), QColor(50, 50, 50))  # 深灰色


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

        # 定时器
        self.trial_timer = QTimer()
        self.trial_timer.timeout.connect(self.end_trial)

        self.inter_trial_timer = QTimer()
        self.inter_trial_timer.timeout.connect(self.start_next_trial)

        # 准备阶段定时器
        self.preparation_timer = QTimer()
        self.preparation_timer.timeout.connect(self.update_preparation_countdown)
        self.preparation_countdown = 5  # 准备阶段倒计时（秒）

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

        # 行0，列0：左上角 - 6Hz
        self.top_left_stimulus = VisualStimulusWidget(frequency=6, position_label="左上")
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

        # 行0，列1：右上角 - 8Hz
        self.top_right_stimulus = VisualStimulusWidget(frequency=8, position_label="右上")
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

        # 行1，列0：左下角 - 10Hz
        self.bottom_left_stimulus = VisualStimulusWidget(frequency=10, position_label="左下")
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

        # 行1，列1：右下角 - 12Hz
        self.bottom_right_stimulus = VisualStimulusWidget(frequency=12, position_label="右下")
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

    def update_total_trials(self):
        """更新试验总数显示"""
        total = sum(spin.value() for spin in self.frequency_spin_boxes.values())
        self.total_trials_label.setText(f"总计: {total} 个试验")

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

        # 获取其他参数
        self.trial_duration = self.duration_spin.value()
        self.inter_trial_interval = self.interval_spin.value()
        self.is_random_order = (self.trial_order_combo.currentIndex() == 0)

        # 【重要】停止所有正在运行的定时器（防止重复启动）
        self.trial_timer.stop()
        self.inter_trial_timer.stop()
        self.preparation_timer.stop()

        # 停止所有刺激
        for widget in self.stimulus_widgets.values():
            widget.stop_stimulation()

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
                    'frequency_counts': self.frequency_counts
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
                    'trial_duration': self.trial_duration
                }
            )

        # 启动对应位置的刺激器
        self.current_stimulus_widget = self.stimulus_widgets[position_key]
        self.current_stimulus_widget.set_frequency(freq_value)
        self.current_stimulus_widget.start_stimulation()

        # 更新UI（黑色背景模式）
        freq_text = f"{freq_value} Hz"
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
