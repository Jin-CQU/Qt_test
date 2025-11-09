"""
配置页面
提供用户界面来配置应用程序的各种设置
"""

import os
from PyQt6 import QtWidgets
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox, QLabel,
    QLineEdit, QSpinBox, QCheckBox, QComboBox, QPushButton, QFileDialog,
    QTabWidget, QTextEdit, QMessageBox, QFormLayout, QFrame
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QFont, QIntValidator

from config_manager import ConfigManager, NetworkConfig, StorageConfig, DisplayConfig, ExperimentConfig


class NetworkConfigWidget(QWidget):
    """网络配置组件"""

    config_changed = pyqtSignal()

    def __init__(self, config_manager: ConfigManager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.setup_ui()
        self.load_config()

    def setup_ui(self):
        """设置UI"""
        layout = QVBoxLayout(self)

        # 网络设置组框
        network_group = QGroupBox("网络设置")
        network_layout = QFormLayout(network_group)

        # UDP主机地址
        self.udp_host_edit = QLineEdit()
        self.udp_host_edit.setPlaceholderText("例如: 192.168.1.20")
        network_layout.addRow("UDP主机地址:", self.udp_host_edit)

        # UDP端口
        self.udp_port_spin = QSpinBox()
        self.udp_port_spin.setRange(1, 65535)
        self.udp_port_spin.setValue(30300)
        network_layout.addRow("UDP端口:", self.udp_port_spin)

        # 缓冲区大小
        self.buffer_size_spin = QSpinBox()
        self.buffer_size_spin.setRange(1024, 65536)
        self.buffer_size_spin.setValue(8192)
        self.buffer_size_spin.setSuffix(" 字节")
        network_layout.addRow("缓冲区大小:", self.buffer_size_spin)

        # 超时设置
        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(10, 5000)
        self.timeout_spin.setValue(100)
        self.timeout_spin.setSuffix(" ms")
        network_layout.addRow("接收超时:", self.timeout_spin)

        layout.addWidget(network_group)

        # 连接信号
        self.udp_host_edit.textChanged.connect(self.on_config_changed)
        self.udp_port_spin.valueChanged.connect(self.on_config_changed)
        self.buffer_size_spin.valueChanged.connect(self.on_config_changed)
        self.timeout_spin.valueChanged.connect(self.on_config_changed)

    def load_config(self):
        """加载配置"""
        config = self.config_manager.get_network_config()
        self.udp_host_edit.setText(config.udp_host)
        self.udp_port_spin.setValue(config.udp_port)
        self.buffer_size_spin.setValue(config.buffer_size)
        self.timeout_spin.setValue(int(config.timeout * 1000))

    def save_config(self):
        """保存配置"""
        self.config_manager.update_network_config(
            udp_host=self.udp_host_edit.text().strip(),
            udp_port=self.udp_port_spin.value(),
            buffer_size=self.buffer_size_spin.value(),
            timeout=self.timeout_spin.value() / 1000.0
        )

    def on_config_changed(self):
        """配置变更处理"""
        self.config_changed.emit()


class StorageConfigWidget(QWidget):
    """存储配置组件"""

    config_changed = pyqtSignal()

    def __init__(self, config_manager: ConfigManager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.setup_ui()
        self.load_config()

    def setup_ui(self):
        """设置UI"""
        layout = QVBoxLayout(self)

        # 存储设置组框
        storage_group = QGroupBox("存储设置")
        storage_layout = QFormLayout(storage_group)

        # 数据目录
        dir_layout = QHBoxLayout()
        self.data_dir_edit = QLineEdit()
        self.data_dir_edit.setPlaceholderText("选择数据存储目录")
        self.browse_dir_btn = QPushButton("浏览...")
        self.browse_dir_btn.clicked.connect(self.browse_data_directory)
        dir_layout.addWidget(self.data_dir_edit)
        dir_layout.addWidget(self.browse_dir_btn)
        storage_layout.addRow("数据目录:", dir_layout)

        # 自动创建目录
        self.auto_create_dir_check = QCheckBox("自动创建目录")
        storage_layout.addRow(self.auto_create_dir_check)

        # 文件命名模式
        self.file_naming_combo = QComboBox()
        self.file_naming_combo.addItems([
            "eeg_{timestamp}",
            "eeg_{participant}_{timestamp}",
            "{experiment_type}_{timestamp}",
            "custom"
        ])
        self.file_naming_edit = QLineEdit()
        self.file_naming_edit.setPlaceholderText("自定义命名模式")
        file_naming_layout = QVBoxLayout()
        file_naming_layout.addWidget(self.file_naming_combo)
        file_naming_layout.addWidget(self.file_naming_edit)
        self.file_naming_edit.hide()  # 初始隐藏
        storage_layout.addRow("文件命名模式:", file_naming_layout)

        # 备份设置
        backup_group = QGroupBox("备份设置")
        backup_layout = QFormLayout(backup_group)

        self.backup_enabled_check = QCheckBox("启用备份")
        backup_layout.addRow(self.backup_enabled_check)

        backup_dir_layout = QHBoxLayout()
        self.backup_dir_edit = QLineEdit()
        self.backup_dir_edit.setPlaceholderText("选择备份目录")
        self.browse_backup_btn = QPushButton("浏览...")
        self.browse_backup_btn.clicked.connect(self.browse_backup_directory)
        backup_dir_layout.addWidget(self.backup_dir_edit)
        backup_dir_layout.addWidget(self.browse_backup_btn)
        backup_layout.addRow("备份目录:", backup_dir_layout)

        layout.addWidget(storage_group)
        layout.addWidget(backup_group)

        # 连接信号
        self.data_dir_edit.textChanged.connect(self.on_config_changed)
        self.auto_create_dir_check.stateChanged.connect(self.on_config_changed)
        self.file_naming_combo.currentTextChanged.connect(self.on_naming_pattern_changed)
        self.file_naming_edit.textChanged.connect(self.on_config_changed)
        self.backup_enabled_check.stateChanged.connect(self.on_config_changed)
        self.backup_dir_edit.textChanged.connect(self.on_config_changed)

    def browse_data_directory(self):
        """浏览数据目录"""
        directory = QFileDialog.getExistingDirectory(
            self, "选择数据存储目录", self.data_dir_edit.text()
        )
        if directory:
            self.data_dir_edit.setText(directory)

    def browse_backup_directory(self):
        """浏览备份目录"""
        directory = QFileDialog.getExistingDirectory(
            self, "选择备份目录", self.backup_dir_edit.text()
        )
        if directory:
            self.backup_dir_edit.setText(directory)

    def on_naming_pattern_changed(self, pattern):
        """命名模式变更处理"""
        if pattern == "custom":
            self.file_naming_edit.show()
        else:
            self.file_naming_edit.hide()

    def load_config(self):
        """加载配置"""
        config = self.config_manager.get_storage_config()
        self.data_dir_edit.setText(config.data_directory)
        self.auto_create_dir_check.setChecked(config.auto_create_directory)

        # 设置文件命名模式
        index = self.file_naming_combo.findText(config.file_naming_pattern)
        if index >= 0:
            self.file_naming_combo.setCurrentIndex(index)
        else:
            self.file_naming_combo.setCurrentText("custom")
            self.file_naming_edit.setText(config.file_naming_pattern)
            self.file_naming_edit.show()

        self.backup_enabled_check.setChecked(config.backup_enabled)
        self.backup_dir_edit.setText(config.backup_directory)

    def save_config(self):
        """保存配置"""
        file_naming = self.file_naming_combo.currentText()
        if file_naming == "custom":
            file_naming = self.file_naming_edit.text()

        self.config_manager.update_storage_config(
            data_directory=self.data_dir_edit.text().strip(),
            auto_create_directory=self.auto_create_dir_check.isChecked(),
            file_naming_pattern=file_naming,
            backup_enabled=self.backup_enabled_check.isChecked(),
            backup_directory=self.backup_dir_edit.text().strip()
        )

    def on_config_changed(self):
        """配置变更处理"""
        self.config_changed.emit()


class DisplayConfigWidget(QWidget):
    """显示配置组件"""

    config_changed = pyqtSignal()

    def __init__(self, config_manager: ConfigManager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.setup_ui()
        self.load_config()

    def setup_ui(self):
        """设置UI"""
        layout = QVBoxLayout(self)

        # 显示设置组框
        display_group = QGroupBox("显示设置")
        display_layout = QFormLayout(display_group)

        # 时间窗口
        self.time_window_spin = QSpinBox()
        self.time_window_spin.setRange(1, 60)
        self.time_window_spin.setValue(10)
        self.time_window_spin.setSuffix(" 秒")
        display_layout.addRow("默认时间窗口:", self.time_window_spin)

        # 刷新率
        self.refresh_rate_combo = QComboBox()
        self.refresh_rate_combo.addItems(["30 FPS", "60 FPS", "120 FPS"])
        display_layout.addRow("默认刷新率:", self.refresh_rate_combo)

        # Y轴范围
        self.y_range_spin = QSpinBox()
        self.y_range_spin.setRange(100, 2000)
        self.y_range_spin.setValue(500)
        self.y_range_spin.setSuffix(" μV")
        display_layout.addRow("默认Y轴范围:", self.y_range_spin)

        # 自动缩放
        self.auto_scale_check = QCheckBox("启用自动缩放")
        display_layout.addRow(self.auto_scale_check)

        # 最大显示点数
        self.max_points_spin = QSpinBox()
        self.max_points_spin.setRange(100, 10000)
        self.max_points_spin.setValue(1000)
        display_layout.addRow("最大显示点数:", self.max_points_spin)

        layout.addWidget(display_group)

        # 连接信号
        self.time_window_spin.valueChanged.connect(self.on_config_changed)
        self.refresh_rate_combo.currentTextChanged.connect(self.on_config_changed)
        self.y_range_spin.valueChanged.connect(self.on_config_changed)
        self.auto_scale_check.stateChanged.connect(self.on_config_changed)
        self.max_points_spin.valueChanged.connect(self.on_config_changed)

    def load_config(self):
        """加载配置"""
        config = self.config_manager.get_display_config()
        self.time_window_spin.setValue(config.default_time_window)
        self.refresh_rate_combo.setCurrentText(config.default_refresh_rate)
        self.y_range_spin.setValue(config.default_y_range)
        self.auto_scale_check.setChecked(config.auto_scale_enabled)
        self.max_points_spin.setValue(config.max_display_points)

    def save_config(self):
        """保存配置"""
        self.config_manager.update_display_config(
            default_time_window=self.time_window_spin.value(),
            default_refresh_rate=self.refresh_rate_combo.currentText(),
            default_y_range=self.y_range_spin.value(),
            auto_scale_enabled=self.auto_scale_check.isChecked(),
            max_display_points=self.max_points_spin.value()
        )

    def on_config_changed(self):
        """配置变更处理"""
        self.config_changed.emit()


class ExperimentConfigWidget(QWidget):
    """实验配置组件"""

    config_changed = pyqtSignal()

    def __init__(self, config_manager: ConfigManager, parent=None):
        super().__init__(parent)
        self.config_manager = config_manager
        self.setup_ui()
        self.load_config()

    def setup_ui(self):
        """设置UI"""
        layout = QVBoxLayout(self)

        # 实验设置组框
        experiment_group = QGroupBox("实验设置")
        experiment_layout = QFormLayout(experiment_group)

        # 默认参与者姓名
        self.participant_name_edit = QLineEdit()
        self.participant_name_edit.setPlaceholderText("默认参与者姓名")
        experiment_layout.addRow("默认参与者姓名:", self.participant_name_edit)

        # 默认实验类型
        self.experiment_type_edit = QLineEdit()
        self.experiment_type_edit.setPlaceholderText("默认实验类型")
        experiment_layout.addRow("默认实验类型:", self.experiment_type_edit)

        # 自动记录
        self.auto_recording_check = QCheckBox("启动时自动开始记录")
        experiment_layout.addRow(self.auto_recording_check)

        # 事件标记设置
        marking_group = QGroupBox("事件标记设置")
        marking_layout = QVBoxLayout(marking_group)

        self.mark_page_change_check = QCheckBox("页面切换时自动添加标记")
        marking_layout.addWidget(self.mark_page_change_check)

        self.mark_trial_change_check = QCheckBox("试次切换时自动添加标记")
        marking_layout.addWidget(self.mark_trial_change_check)

        layout.addWidget(experiment_group)
        layout.addWidget(marking_group)

        # 连接信号
        self.participant_name_edit.textChanged.connect(self.on_config_changed)
        self.experiment_type_edit.textChanged.connect(self.on_config_changed)
        self.auto_recording_check.stateChanged.connect(self.on_config_changed)
        self.mark_page_change_check.stateChanged.connect(self.on_config_changed)
        self.mark_trial_change_check.stateChanged.connect(self.on_config_changed)

    def load_config(self):
        """加载配置"""
        config = self.config_manager.get_experiment_config()
        self.participant_name_edit.setText(config.default_participant_name)
        self.experiment_type_edit.setText(config.default_experiment_type)
        self.auto_recording_check.setChecked(config.auto_recording)
        self.mark_page_change_check.setChecked(config.mark_on_page_change)
        self.mark_trial_change_check.setChecked(config.mark_on_trial_change)

    def save_config(self):
        """保存配置"""
        self.config_manager.update_experiment_config(
            default_participant_name=self.participant_name_edit.text().strip(),
            default_experiment_type=self.experiment_type_edit.text().strip(),
            auto_recording=self.auto_recording_check.isChecked(),
            mark_on_page_change=self.mark_page_change_check.isChecked(),
            mark_on_trial_change=self.mark_trial_change_check.isChecked()
        )

    def on_config_changed(self):
        """配置变更处理"""
        self.config_changed.emit()


class ConfigPageWidget(QWidget):
    """配置页面主组件"""

    # 配置应用信号
    config_applied = pyqtSignal()

    def __init__(self, config_manager: ConfigManager = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("系统配置")
        self.setMinimumSize(800, 600)

        # 使用传入的配置管理器，或创建新的实例
        self.config_manager = config_manager if config_manager is not None else ConfigManager()

        self.setup_ui()
        self.load_all_configs()

    def setup_ui(self):
        """设置UI"""
        main_layout = QVBoxLayout(self)

        # 标题
        title_label = QLabel("系统配置")
        title_font = QFont()
        title_font.setPointSize(16)
        title_font.setBold(True)
        title_label.setFont(title_font)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        main_layout.addWidget(title_label)

        # 创建选项卡
        self.tab_widget = QTabWidget()
        main_layout.addWidget(self.tab_widget)

        # 网络配置选项卡
        self.network_widget = NetworkConfigWidget(self.config_manager)
        self.tab_widget.addTab(self.network_widget, "网络配置")

        # 存储配置选项卡
        self.storage_widget = StorageConfigWidget(self.config_manager)
        self.tab_widget.addTab(self.storage_widget, "存储配置")

        # 显示配置选项卡
        self.display_widget = DisplayConfigWidget(self.config_manager)
        self.tab_widget.addTab(self.display_widget, "显示配置")

        # 实验配置选项卡
        self.experiment_widget = ExperimentConfigWidget(self.config_manager)
        self.tab_widget.addTab(self.experiment_widget, "实验配置")

        # 按钮区域
        button_layout = QHBoxLayout()

        self.save_btn = QPushButton("保存配置")
        self.save_btn.clicked.connect(self.save_all_configs)
        self.save_btn.setStyleSheet("QPushButton { font-weight: bold; }")

        self.reset_btn = QPushButton("重置为默认")
        self.reset_btn.clicked.connect(self.reset_to_defaults)

        self.test_btn = QPushButton("测试连接")
        self.test_btn.clicked.connect(self.test_connection)

        button_layout.addWidget(self.save_btn)
        button_layout.addWidget(self.reset_btn)
        button_layout.addWidget(self.test_btn)
        button_layout.addStretch()

        main_layout.addLayout(button_layout)

        # 状态显示区域
        self.status_text = QTextEdit()
        self.status_text.setMaximumHeight(100)
        self.status_text.setReadOnly(True)
        main_layout.addWidget(QLabel("状态信息:"))
        main_layout.addWidget(self.status_text)

        # 连接配置变更信号
        self.network_widget.config_changed.connect(self.on_config_changed)
        self.storage_widget.config_changed.connect(self.on_config_changed)
        self.display_widget.config_changed.connect(self.on_config_changed)
        self.experiment_widget.config_changed.connect(self.on_config_changed)

        # 连接配置管理器信号
        self.config_manager.config_saved.connect(self.on_config_saved)
        self.config_manager.config_error.connect(self.on_config_error)

    def load_all_configs(self):
        """加载所有配置"""
        if self.config_manager.load_config():
            self.log_message("配置已成功加载")
        else:
            self.log_message("使用默认配置（配置文件不存在）")

        # 加载各个组件的配置
        self.network_widget.load_config()
        self.storage_widget.load_config()
        self.display_widget.load_config()
        self.experiment_widget.load_config()

    def save_all_configs(self):
        """保存所有配置"""
        # 先验证配置
        validation_result = self.config_manager.validate_config()
        invalid_sections = [section for section, valid in validation_result.items() if not valid]

        if invalid_sections:
            QMessageBox.warning(
                self, "配置验证失败",
                f"以下配置部分包含无效设置：\n{', '.join(invalid_sections)}\n\n请检查并修正配置后重试。"
            )
            return

        # 保存各个组件的配置
        self.network_widget.save_config()
        self.storage_widget.save_config()
        self.display_widget.save_config()
        self.experiment_widget.save_config()

        # 保存到文件
        if self.config_manager.save_config():
            self.log_message("所有配置已成功保存")
            # 发出配置应用信号，通知主应用程序应用新配置
            print("配置页面即将发出config_applied信号")
            self.config_applied.emit()
            print("配置页面已发出config_applied信号")
        else:
            self.log_message("配置保存失败")

    def reset_to_defaults(self):
        """重置为默认配置"""
        reply = QMessageBox.question(
            self, "确认重置",
            "确定要重置所有配置为默认值吗？此操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.config_manager.reset_to_defaults()
            self.load_all_configs()
            self.log_message("配置已重置为默认值")

    def test_connection(self):
        """测试网络连接"""
        self.log_message("正在测试网络连接...")

        # 这里可以添加实际的连接测试逻辑
        network_config = self.config_manager.get_network_config()
        self.log_message(f"测试连接到 {network_config.udp_host}:{network_config.udp_port}")

        # 模拟测试结果
        self.log_message("✅ 连接测试成功（模拟）")

    def on_config_changed(self):
        """配置变更处理"""
        self.log_message("配置已修改，点击保存按钮保存更改")

    def on_config_saved(self):
        """配置保存成功处理"""
        self.log_message("配置文件已保存")

    def on_config_error(self, error_message):
        """配置错误处理"""
        self.log_message(f"❌ 配置错误: {error_message}")

    def log_message(self, message):
        """记录状态消息"""
        from datetime import datetime
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.status_text.append(f"[{timestamp}] {message}")

    def get_config_manager(self) -> ConfigManager:
        """获取配置管理器实例"""
        return self.config_manager