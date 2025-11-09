"""
配置管理模块
负责应用程序配置的保存、加载和管理
"""

import json
import os
from dataclasses import dataclass, asdict
from typing import Dict, Any, Optional
from PyQt6.QtCore import QObject, pyqtSignal


@dataclass
class NetworkConfig:
    """网络配置"""
    udp_host: str = "192.168.1.20"
    udp_port: int = 30300
    buffer_size: int = 8192
    timeout: float = 0.1


@dataclass
class StorageConfig:
    """存储配置"""
    data_directory: str = "data/experiments"
    auto_create_directory: bool = True
    file_naming_pattern: str = "eeg_{timestamp}"
    backup_enabled: bool = True
    backup_directory: str = "data/backup"


@dataclass
class DisplayConfig:
    """显示配置"""
    default_time_window: int = 10  # 秒
    default_refresh_rate: str = "30 FPS"
    default_y_range: int = 500  # μV
    auto_scale_enabled: bool = False
    max_display_points: int = 1000


@dataclass
class ExperimentConfig:
    """实验配置"""
    default_participant_name: str = ""
    default_experiment_type: str = ""
    auto_recording: bool = False
    mark_on_page_change: bool = True
    mark_on_trial_change: bool = True


@dataclass
class AppConfig:
    """应用程序总配置"""
    network: NetworkConfig = None
    storage: StorageConfig = None
    display: DisplayConfig = None
    experiment: ExperimentConfig = None

    def __post_init__(self):
        if self.network is None:
            self.network = NetworkConfig()
        if self.storage is None:
            self.storage = StorageConfig()
        if self.display is None:
            self.display = DisplayConfig()
        if self.experiment is None:
            self.experiment = ExperimentConfig()


class ConfigManager(QObject):
    """
    配置管理器
    负责配置的保存、加载和信号通知
    """

    # 信号定义
    config_changed = pyqtSignal(str)  # 配置变更，传递配置类型
    config_loaded = pyqtSignal()     # 配置加载完成
    config_saved = pyqtSignal()      # 配置保存完成
    config_error = pyqtSignal(str)   # 配置错误

    def __init__(self, config_file: str = "config/app_config.json"):
        super().__init__()
        self.config_file = config_file
        self.config = AppConfig()
        self._ensure_config_directory()

    def _ensure_config_directory(self):
        """确保配置目录存在"""
        config_dir = os.path.dirname(self.config_file)
        if config_dir:
            os.makedirs(config_dir, exist_ok=True)

    def load_config(self) -> bool:
        """加载配置文件"""
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    config_data = json.load(f)

                # 解析网络配置
                if 'network' in config_data:
                    network_data = config_data['network']
                    self.config.network = NetworkConfig(**network_data)

                # 解析存储配置
                if 'storage' in config_data:
                    storage_data = config_data['storage']
                    self.config.storage = StorageConfig(**storage_data)

                # 解析显示配置
                if 'display' in config_data:
                    display_data = config_data['display']
                    self.config.display = DisplayConfig(**display_data)

                # 解析实验配置
                if 'experiment' in config_data:
                    experiment_data = config_data['experiment']
                    self.config.experiment = ExperimentConfig(**experiment_data)

                print(f"配置已从 {self.config_file} 加载")
                self.config_loaded.emit()
                return True
            else:
                print(f"配置文件 {self.config_file} 不存在，使用默认配置")
                return False

        except Exception as e:
            error_msg = f"加载配置文件失败: {e}"
            print(error_msg)
            self.config_error.emit(error_msg)
            return False

    def save_config(self) -> bool:
        """保存配置文件"""
        try:
            self._ensure_config_directory()

            config_data = {
                'network': asdict(self.config.network),
                'storage': asdict(self.config.storage),
                'display': asdict(self.config.display),
                'experiment': asdict(self.config.experiment)
            }

            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(config_data, f, indent=2, ensure_ascii=False)

            print(f"配置已保存到 {self.config_file}")
            self.config_saved.emit()
            return True

        except Exception as e:
            error_msg = f"保存配置文件失败: {e}"
            print(error_msg)
            self.config_error.emit(error_msg)
            return False

    def update_network_config(self, **kwargs):
        """更新网络配置"""
        for key, value in kwargs.items():
            if hasattr(self.config.network, key):
                setattr(self.config.network, key, value)
                self.config_changed.emit('network')

    def update_storage_config(self, **kwargs):
        """更新存储配置"""
        for key, value in kwargs.items():
            if hasattr(self.config.storage, key):
                setattr(self.config.storage, key, value)
                self.config_changed.emit('storage')

    def update_display_config(self, **kwargs):
        """更新显示配置"""
        for key, value in kwargs.items():
            if hasattr(self.config.display, key):
                setattr(self.config.display, key, value)
                self.config_changed.emit('display')

    def update_experiment_config(self, **kwargs):
        """更新实验配置"""
        for key, value in kwargs.items():
            if hasattr(self.config.experiment, key):
                setattr(self.config.experiment, key, value)
                self.config_changed.emit('experiment')

    def get_network_config(self) -> NetworkConfig:
        """获取网络配置"""
        return self.config.network

    def get_storage_config(self) -> StorageConfig:
        """获取存储配置"""
        return self.config.storage

    def get_display_config(self) -> DisplayConfig:
        """获取显示配置"""
        return self.config.display

    def get_experiment_config(self) -> ExperimentConfig:
        """获取实验配置"""
        return self.config.experiment

    def reset_to_defaults(self):
        """重置为默认配置"""
        self.config = AppConfig()
        self.config_changed.emit('all')

    def validate_config(self) -> Dict[str, bool]:
        """验证配置的有效性"""
        validation_result = {
            'network': True,
            'storage': True,
            'display': True,
            'experiment': True
        }

        # 验证网络配置
        network = self.config.network
        if not (1 <= network.udp_port <= 65535):
            validation_result['network'] = False
        if network.buffer_size <= 0:
            validation_result['network'] = False

        # 验证存储配置
        storage = self.config.storage
        if not storage.data_directory.strip():
            validation_result['storage'] = False

        # 验证显示配置
        display = self.config.display
        if display.default_time_window <= 0:
            validation_result['display'] = False
        if display.default_y_range <= 0:
            validation_result['display'] = False

        return validation_result

    def get_config_summary(self) -> str:
        """获取配置摘要"""
        return (
            f"网络: {self.config.network.udp_host}:{self.config.network.udp_port}\n"
            f"存储: {self.config.storage.data_directory}\n"
            f"显示: {self.config.display.default_time_window}s窗口, "
            f"{self.config.display.default_y_range}μV范围"
        )