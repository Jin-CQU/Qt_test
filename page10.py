# page10.py - 眼电实验页面

import sys
import os
import random
from datetime import datetime
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout, QLabel,
    QLineEdit, QSpinBox, QPushButton, QMessageBox, QFileDialog, QGroupBox,
    QCheckBox, QScrollArea, QComboBox, QGridLayout
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap

# 眼部动作类型
EYE_MOVEMENTS = {
    'look_up': '向上看',
    'look_down': '向下看',
    'look_left': '向左看',
    'look_right': '向右看',
    'blink_2': '眨眼两次',
    'blink_3': '眨眼三次'
}

class Page10Widget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("眼电信号采集实验")

        # 默认参数
        self.name = ""
        self.num_runs = 3  # Run 的数量
        self.prompt_duration = 2.0  # 提示阶段时长（秒）
        self.action_duration = 3.0  # 动作阶段时长（秒）
        self.trial_duration = 5.0  # 单个 Trial 总时长（秒）
        
        # 数据存储路径
        self.storage_path = self._get_default_storage_path()

        # 状态变量
        self.current_run = 0
        self.current_trial = 0
        self.trial_sequence = []  # 当前 Run 的 Trial 序列
        self.all_runs_sequences = []  # 所有 Runs 的序列
        self.is_random_order = True  # 是否随机顺序
        self.trial_counts = {}  # Trial类型数量配置

        # 主布局
        main_layout = QVBoxLayout(self)
        main_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)

        # 实验说明标签
        self.instruction_label = QLabel(
            "眼电信号采集实验\n\n"
            "实验流程：\n"
            "• 每个 Trial 包含 2 秒提示 + 3 秒动作执行\n"
            "• 请在提示阶段保持静息，在动作阶段按提示执行眼部动作\n"
            "• 动作类型：向上看、向下看、向左看、向右看、眨眼两次、眨眼三次\n"
            "• 可自定义每种动作类型的数量，选择随机或固定顺序\n"
        )
        instruction_font = self.instruction_label.font()
        instruction_font.setPointSize(12)
        self.instruction_label.setFont(instruction_font)
        self.instruction_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.instruction_label.setWordWrap(True)
        main_layout.addWidget(self.instruction_label)

        # 配置区域
        config_widget = QWidget()
        config_layout = QVBoxLayout(config_widget)
        
        # 基本设置
        basic_group = QGroupBox("基本设置")
        basic_form = QFormLayout()
        
        self.name_input = QLineEdit()
        basic_form.addRow("受试者姓名:", self.name_input)
        
        self.runs_spin = QSpinBox()
        self.runs_spin.setRange(1, 20)
        self.runs_spin.setValue(self.num_runs)
        basic_form.addRow("Runs 数量:", self.runs_spin)
        
        # Trial顺序选择
        self.trial_order_combo = QComboBox()
        self.trial_order_combo.addItems(["随机顺序", "固定顺序"])
        basic_form.addRow("Trial顺序:", self.trial_order_combo)
        
        basic_group.setLayout(basic_form)
        config_layout.addWidget(basic_group)
        
        # Trial 类型和数量配置
        trial_group = QGroupBox("Trial 类型和数量配置")
        trial_group_note = QLabel("设置每个Run中各类型Trial的数量（0表示不使用该类型）")
        trial_group_note.setStyleSheet("color: #666; font-size: 10px;")
        
        trial_main_layout = QVBoxLayout()
        trial_main_layout.addWidget(trial_group_note)
        
        trial_grid = QGridLayout()
        trial_grid.setColumnStretch(1, 1)
        
        self.trial_spin_boxes = {}
        row = 0
        for key, label in EYE_MOVEMENTS.items():
            trial_label = QLabel(label)
            trial_spin = QSpinBox()
            trial_spin.setRange(0, 20)
            trial_spin.setValue(1)  # 默认每种类型1个
            trial_spin.setMinimumWidth(80)
            
            trial_grid.addWidget(trial_label, row, 0)
            trial_grid.addWidget(trial_spin, row, 1)
            
            self.trial_spin_boxes[key] = trial_spin
            row += 1
        
        # 添加总计显示
        self.total_trials_label = QLabel("总计: 6 个 Trials")
        self.total_trials_label.setStyleSheet("font-weight: bold; color: #0066cc;")
        trial_grid.addWidget(self.total_trials_label, row, 0, 1, 2)
        
        # 连接信号以更新总计
        for spin in self.trial_spin_boxes.values():
            spin.valueChanged.connect(self.update_total_trials)
        
        trial_main_layout.addLayout(trial_grid)
        trial_group.setLayout(trial_main_layout)
        config_layout.addWidget(trial_group)
        
        # 数据存储路径设置
        storage_group = QGroupBox("数据存储路径")
        storage_layout = QHBoxLayout()
        
        self.storage_path_label = QLabel(self.storage_path)
        self.storage_path_label.setStyleSheet("background: #f0f0f0; padding: 5px; border: 1px solid #ccc;")
        self.storage_path_label.setWordWrap(True)
        storage_layout.addWidget(self.storage_path_label, 1)
        
        self.browse_btn = QPushButton("浏览...")
        self.browse_btn.setMaximumWidth(80)
        self.browse_btn.clicked.connect(self.browse_storage_path)
        storage_layout.addWidget(self.browse_btn)
        
        storage_group.setLayout(storage_layout)
        config_layout.addWidget(storage_group)
        
        # 开始按钮
        self.start_btn = QPushButton("开始实验")
        self.start_btn.setMinimumHeight(40)
        self.start_btn.clicked.connect(self.start_experiment)
        config_layout.addWidget(self.start_btn)
        
        # 将配置区域添加到滚动区域
        scroll = QScrollArea()
        scroll.setWidget(config_widget)
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(500)
        main_layout.addWidget(scroll)

        # 实验进度显示标签
        self.progress_label = QLabel("")
        progress_font = self.progress_label.font()
        progress_font.setPointSize(14)
        progress_font.setBold(True)
        self.progress_label.setFont(progress_font)
        self.progress_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.progress_label.hide()
        main_layout.addWidget(self.progress_label)

        # 提示/动作显示标签
        self.display_label = QLabel("")
        display_font = self.display_label.font()
        display_font.setPointSize(48)
        display_font.setBold(True)
        self.display_label.setFont(display_font)
        self.display_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.display_label.setMinimumHeight(600)  # 增加高度以容纳图片
        self.display_label.setScaledContents(False)  # 不自动拉伸内容
        self.display_label.hide()
        main_layout.addWidget(self.display_label)

        # 倒计时标签
        self.countdown_label = QLabel("")
        countdown_font = self.countdown_label.font()
        countdown_font.setPointSize(24)
        self.countdown_label.setFont(countdown_font)
        self.countdown_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.countdown_label.hide()
        main_layout.addWidget(self.countdown_label)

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

    def update_total_trials(self):
        """更新总trial数量显示"""
        total = sum(spin.value() for spin in self.trial_spin_boxes.values())
        self.total_trials_label.setText(f"总计: {total} 个 Trials")
        if total == 0:
            self.total_trials_label.setStyleSheet("font-weight: bold; color: red;")
        else:
            self.total_trials_label.setStyleSheet("font-weight: bold; color: #0066cc;")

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

    def start_experiment(self):
        """开始实验"""
        # 验证输入
        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "错误", "请输入受试者姓名！")
            return
        
        # 检查至少配置了一个Trial
        total_trials = sum(spin.value() for spin in self.trial_spin_boxes.values())
        if total_trials == 0:
            QMessageBox.warning(self, "错误", "请至少配置一个 Trial！")
            return
        
        self.name = name
        self.num_runs = self.runs_spin.value()
        self.is_random_order = (self.trial_order_combo.currentIndex() == 0)
        
        # 构建trial配置字典
        self.trial_counts = {}
        for key, spin in self.trial_spin_boxes.items():
            count = spin.value()
            if count > 0:
                self.trial_counts[key] = count

        # 启动自动录制
        main_window = self.window()
        if hasattr(main_window, 'start_auto_recording'):
            success = main_window.start_auto_recording(
                experiment_name="eog_experiment",
                participant_id=name,
                page_name="Page10_EOG",
                storage_path=self.storage_path
            )
            if not success:
                QMessageBox.warning(self, "错误", "启动数据记录失败！")
                return

        # 隐藏配置界面
        self.instruction_label.hide()
        self.name_input.parent().parent().parent().hide()  # 隐藏滚动区域
        self.start_btn.hide()

        # 生成所有 Runs 的 Trial 序列
        self._generate_all_sequences()

        # 显示进度和显示标签
        self.progress_label.show()
        self.display_label.show()
        self.countdown_label.show()

        # 记录事件：实验开始
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                'session_start',
                'experiment',
                'Page10_EOG',
                metadata={
                    'participant': name,
                    'total_runs': self.num_runs,
                    'trials_per_run': total_trials,
                    'trial_order': '随机' if self.is_random_order else '固定',
                    'trial_counts': self.trial_counts
                }
            )

        # 开始第一个 Run
        self.current_run = 1
        self.start_run()

    def _generate_all_sequences(self):
        """生成所有 Runs 的 Trial 序列"""
        self.all_runs_sequences = []
        
        # 根据配置的数量生成基础序列
        base_sequence = []
        for trial_type, count in self.trial_counts.items():
            base_sequence.extend([trial_type] * count)
        
        for run_idx in range(self.num_runs):
            # 为每个 Run 生成序列
            if self.is_random_order:
                # 随机顺序：打乱序列
                sequence = base_sequence.copy()
                random.shuffle(sequence)
            else:
                # 固定顺序：使用原始顺序
                sequence = base_sequence.copy()
            
            self.all_runs_sequences.append(sequence)

    def start_run(self):
        """开始一个 Run"""
        main_window = self.window()
        
        # 获取当前 Run 的序列
        self.trial_sequence = self.all_runs_sequences[self.current_run - 1]
        self.current_trial = 0
        
        # 记录事件：Run 开始
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                f'run_{self.current_run}_start',
                'experiment',
                'Page10_EOG',
                metadata={
                    'run_number': self.current_run,
                    'total_trials': len(self.trial_sequence),
                    'trial_sequence': self.trial_sequence  # 记录本Run的trial顺序
                }
            )
        
        # 更新进度显示
        self.progress_label.setText(f"Run {self.current_run}/{self.num_runs}")
        
        # 开始第一个 Trial
        QtCore.QTimer.singleShot(500, self.start_trial)

    def start_trial(self):
        """开始一个 Trial"""
        if self.current_trial >= len(self.trial_sequence):
            # 当前 Run 结束
            self.end_run()
            return
        
        # 获取当前 Trial 的类型
        trial_type = self.trial_sequence[self.current_trial]
        trial_name = EYE_MOVEMENTS[trial_type]
        
        main_window = self.window()
        
        # 记录事件：Trial 开始（提示阶段）
        # 事件名直接包含trial类型,便于后续分析
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                f'trial_{self.current_trial + 1}_{trial_type}_prompt_start',
                'experiment',
                'Page10_EOG',
                metadata={
                    'run': self.current_run,
                    'trial': self.current_trial + 1,
                    'trial_type': trial_type,
                    'trial_name': trial_name,
                    'phase': 'prompt'
                }
            )
        
        # 显示提示信息（静息状态 + 提示）
        self.display_label.clear()  # 清除之前的图片或文字
        self.display_label.setText(f"准备\n{trial_name}")
        self.display_label.setStyleSheet("color: blue;")
        
        # 2秒后进入动作阶段
        QtCore.QTimer.singleShot(int(self.prompt_duration * 1000), self.start_action_phase)

    def start_action_phase(self):
        """开始动作执行阶段"""
        trial_type = self.trial_sequence[self.current_trial]
        trial_name = EYE_MOVEMENTS[trial_type]
        
        main_window = self.window()
        
        # 记录事件：动作阶段开始
        # 事件名直接包含trial类型
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                f'trial_{self.current_trial + 1}_{trial_type}_action_start',
                'experiment',
                'Page10_EOG',
                metadata={
                    'run': self.current_run,
                    'trial': self.current_trial + 1,
                    'trial_type': trial_type,
                    'trial_name': trial_name,
                    'phase': 'action'
                }
            )
        
        # 显示动作指令图片
        image_path = f"resources/eog_images/{trial_type}.png"
        if os.path.exists(image_path):
            # 加载图片
            pixmap = QPixmap(image_path)
            # 缩放图片保持宽高比，设置最大尺寸为600x600
            scaled_pixmap = pixmap.scaled(600, 600, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.display_label.setPixmap(scaled_pixmap)
            self.display_label.setStyleSheet("")  # 清除之前的文字样式
        else:
            # 如果图片不存在，回退到文字显示
            self.display_label.clear()
            self.display_label.setText(trial_name)
            self.display_label.setStyleSheet("color: red; font-weight: bold;")
        
        # 3秒后结束 Trial
        QtCore.QTimer.singleShot(int(self.action_duration * 1000), self.end_trial)

    def end_trial(self):
        """结束当前 Trial"""
        trial_type = self.trial_sequence[self.current_trial]
        trial_name = EYE_MOVEMENTS[trial_type]
        
        main_window = self.window()
        
        # 记录事件：Trial 结束
        # 事件名直接包含trial类型
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                f'trial_{self.current_trial + 1}_{trial_type}_end',
                'experiment',
                'Page10_EOG',
                metadata={
                    'run': self.current_run,
                    'trial': self.current_trial + 1,
                    'trial_type': trial_type,
                    'trial_name': trial_name
                }
            )
        
        # 进入下一个 Trial
        self.current_trial += 1
        
        # 短暂休息后开始下一个 Trial
        QtCore.QTimer.singleShot(500, self.start_trial)

    def end_run(self):
        """结束当前 Run"""
        main_window = self.window()
        
        # 记录事件：Run 结束
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                f'run_{self.current_run}_end',
                'experiment',
                'Page10_EOG',
                metadata={
                    'run_number': self.current_run,
                    'completed_trials': len(self.trial_sequence)
                }
            )
        
        # 检查是否还有更多 Runs
        if self.current_run < self.num_runs:
            # 显示休息提示
            self.display_label.clear()  # 清除图片
            self.display_label.setText(f"Run {self.current_run} 完成\n休息 5 秒")
            self.display_label.setStyleSheet("color: green;")
            
            # 记录事件：休息开始
            if hasattr(main_window, 'data_manager'):
                main_window.data_manager.add_event_marker(
                    f'rest_after_run_{self.current_run}',
                    'rest',
                    'Page10_EOG',
                    metadata={
                        'rest_duration': 5,
                        'next_run': self.current_run + 1
                    }
                )
            
            # 5秒休息后开始下一个 Run
            self.current_run += 1
            QtCore.QTimer.singleShot(5000, self.start_run)
        else:
            # 所有 Runs 完成，结束实验
            self.end_experiment()

    def end_experiment(self):
        """结束实验"""
        main_window = self.window()
        
        # 计算总trial数
        total_trials = sum(len(seq) for seq in self.all_runs_sequences)
        
        # 记录事件：Session 结束
        if hasattr(main_window, 'data_manager'):
            main_window.data_manager.add_event_marker(
                'session_end',
                'experiment',
                'Page10_EOG',
                metadata={
                    'total_runs_completed': self.num_runs,
                    'total_trials_completed': total_trials
                }
            )
        
        # 停止自动录制
        if hasattr(main_window, 'stop_auto_recording'):
            main_window.stop_auto_recording()
        
        # 显示完成信息
        self.display_label.clear()  # 清除图片
        self.display_label.setText("实验完成！\n感谢您的参与")
        self.display_label.setStyleSheet("color: green;")
        
        # 3秒后重置界面
        QtCore.QTimer.singleShot(3000, self.reset_ui)

    def reset_ui(self):
        """重置界面"""
        # 隐藏实验显示
        self.progress_label.hide()
        self.display_label.hide()
        self.countdown_label.hide()
        
        # 显示配置界面
        self.instruction_label.show()
        self.name_input.parent().parent().parent().show()
        self.start_btn.show()
        
        # 重置状态
        self.current_run = 0
        self.current_trial = 0
        self.trial_sequence = []
        self.all_runs_sequences = []


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = Page10Widget()
    w.show()
    sys.exit(app.exec())
