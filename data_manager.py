"""
数据管理模块
负责实验数据的存储、mark打标和实验事件管理
基于EoG_Experiments项目的DataRecorder，针对Qt_test项目进行扩展
"""

import csv
import os
import json
import time
import threading
from datetime import datetime
from typing import Dict, List, Any, Optional
from dataclasses import dataclass, asdict
from PyQt6.QtCore import QObject, pyqtSignal
from udp_receiver import EegDataPacket


@dataclass
class ExperimentEvent:
    """实验事件数据结构"""
    event_name: str          # 事件名称
    system_timestamp: float  # 系统时间戳
    hardware_timestamp: float  # 硬件时间戳（如果已同步）
    experiment_phase: str    # 实验阶段
    page_name: str          # 页面名称
    metadata: Dict[str, Any]  # 额外的元数据
    trial_number: int = -1   # 试次编号


@dataclass
class ExperimentConfig:
    """实验配置"""
    participant_name: str = ""
    experiment_type: str = ""
    start_time: float = 0.0
    end_time: float = 0.0
    total_trials: int = 0
    conditions: List[str] = None
    parameters: Dict[str, Any] = None

    def __post_init__(self):
        if self.conditions is None:
            self.conditions = []
        if self.parameters is None:
            self.parameters = {}


class DataManager(QObject):
    """
    全局数据管理器
    负责数据存储、事件记录和实验状态管理
    """

    # PyQt6信号定义
    recording_started = pyqtSignal(str)  # 开始记录，传递文件路径
    recording_stopped = pyqtSignal()     # 停止记录
    event_marked = pyqtSignal(str)       # 事件标记完成
    data_saved = pyqtSignal(str, int)    # 数据保存完成，传递文件路径和数据量
    error_occurred = pyqtSignal(str)     # 错误发生

    def __init__(self):
        super().__init__()

        # 数据存储相关 - 支持多通道分文件
        self.csv_files = {}          # {channel: file_handle}
        self.csv_writers = {}        # {channel: csv_writer}
        self.is_recording = False
        self.recording_start_time = None
        self.base_filepath = None    # 基础文件路径（不含扩展名）
        self.channels_seen = set()   # 记录已创建文件的通道
        self.pending_events = []     # 缓存等待写入的事件标记
        self.pending_markers = {}    # 待写入的事件标记 {channel: [event_name1, event_name2, ...]}

        # 实验状态
        self.current_experiment = None
        self.experiment_config = ExperimentConfig()
        self.experiment_events = []
        self.mark_points = []
        self.current_phase = "idle"
        self.current_page = "unknown"
        self.current_trial = -1

        # 线程安全 - 使用RLock支持重入
        self._lock = threading.RLock()

        # 数据统计
        self.total_data_packets = 0
        self.total_events = 0
        self.channels_seen = set()   # 记录已见过的通道

        # 日志
        import logging
        self.logger = logging.getLogger('DataManager')

    def start_recording(self, directory: str, filename: str = None) -> bool:
        """
        开始记录数据到CSV文件（每个通道单独的文件）

        Args:
            directory: 保存目录
            filename: 文件名（不含扩展名），如果为None则自动生成

        Returns:
            bool: 是否成功开始记录
        """
        csv_filepath = None
        error_msg = None
        
        with self._lock:
            if self.is_recording:
                self.logger.warning("数据记录已在进行中")
                return False

            try:
                # 创建目录
                os.makedirs(directory, exist_ok=True)

                # 生成文件名
                if filename is None:
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    filename = f"eeg_experiment_{timestamp}"

                # 检查文件是否存在，如果存在则添加序号
                base_filename = filename
                counter = 1
                while os.path.exists(os.path.join(directory, f"{filename}_ch0.csv")):
                    filename = f"{base_filename}_{counter}"
                    counter += 1

                # 保存基础文件路径（不含通道后缀）
                self.base_filepath = os.path.join(directory, filename)
                csv_filepath = self.base_filepath  # 用于信号发射
                json_filepath = f"{self.base_filepath}_config.json"

                # 清空通道记录和事件缓存
                self.csv_files = {}
                self.csv_writers = {}
                self.channels_seen = set()
                self.pending_events = []
                self.pending_markers = {}  # 清空待写入标记
                
                # 不再预创建通道文件，改为延迟创建（只创建有数据的通道）
                # 事件标记会被缓存，在通道文件创建时写入

                # 保存实验配置
                self.experiment_config.start_time = time.time()
                with open(json_filepath, 'w', encoding='utf-8') as f:
                    json.dump(asdict(self.experiment_config), f, indent=2, ensure_ascii=False)

                # 更新状态
                self.is_recording = True
                self.recording_start_time = time.time()
                self.total_data_packets = 0
                self.total_events = 0

                self.logger.info(f"数据记录已开始: {self.base_filepath}_chX.csv (延迟创建通道文件)")

            except Exception as e:
                self.logger.error(f"开始数据记录失败: {e}")
                error_msg = f"开始数据记录失败: {e}"
                self._close_all_channels()
        
        # 在锁外发送信号
        if csv_filepath and not error_msg:
            self.recording_started.emit(csv_filepath)
            return True
        elif error_msg:
            self.error_occurred.emit(error_msg)
            return False
        else:
            return False

    def _create_channel_file(self, channel: int):
        """
        为指定通道创建CSV文件，并写入缓存的事件标记
        
        Args:
            channel: 通道编号 (0-7)
        """
        if channel in self.csv_files:
            return  # 文件已存在
        
        try:
            channel_filepath = f"{self.base_filepath}_ch{channel}.csv"
            
            # 打开文件
            csv_file = open(channel_filepath, 'w', newline='', encoding='utf-8')
            csv_writer = csv.writer(csv_file)
            
            # 写入表头
            header = [
                'hardware_timestamp',
                'system_timestamp',
                f'channel_{channel}',
                'event_marker',
                'experiment_phase',
                'page_name',
                'trial_number'
            ]
            csv_writer.writerow(header)
            
            # 将缓存的事件添加到该通道的待写入队列（而不是立即写入空数据行）
            if self.pending_events:
                if channel not in self.pending_markers:
                    self.pending_markers[channel] = []
                for event in self.pending_events:
                    self.pending_markers[channel].append(event['event_name'])
            
            # 保存文件句柄和writer
            self.csv_files[channel] = csv_file
            self.csv_writers[channel] = csv_writer
            self.channels_seen.add(channel)
            
            event_count = len(self.pending_events)
            self.logger.info(f"通道 {channel} 文件已创建: {channel_filepath}, 已添加 {event_count} 个缓存事件到待写入队列")
            
        except Exception as e:
            self.logger.error(f"创建通道 {channel} 文件失败: {e}")
            raise

    def _close_all_channels(self):
        """关闭所有通道文件"""
        for channel, csv_file in self.csv_files.items():
            try:
                if csv_file:
                    csv_file.close()
            except:
                pass
        self.csv_files = {}
        self.csv_writers = {}

    def stop_recording(self) -> bool:
        """
        停止数据记录（关闭所有通道文件）

        Returns:
            bool: 是否成功停止记录
        """
        # 用于在锁外发送信号
        should_emit_signal = False
        error_msg = None
        
        with self._lock:
            if not self.is_recording:
                return True

            try:
                # 更新实验配置
                self.experiment_config.end_time = time.time()

                # 保存基础文件路径
                base_filepath = self.base_filepath

                # 关闭所有通道文件
                self._close_all_channels()

                # 保存事件数据到单独的JSON文件
                if self.experiment_events and base_filepath:
                    events_file = f"{base_filepath}_events.json"
                    try:
                        with open(events_file, 'w', encoding='utf-8') as f:
                            events_data = [asdict(event) for event in self.experiment_events]
                            json.dump(events_data, f, indent=2, ensure_ascii=False)
                    except Exception as e:
                        self.logger.error(f"保存事件文件失败: {e}")

                # 更新配置文件（添加结束时间）
                if base_filepath:
                    config_filepath = f"{base_filepath}_config.json"
                    try:
                        with open(config_filepath, 'w', encoding='utf-8') as f:
                            json.dump(asdict(self.experiment_config), f, indent=2, ensure_ascii=False)
                    except Exception as e:
                        self.logger.error(f"更新配置文件失败: {e}")

                # 记录统计信息
                total_packets = self.total_data_packets
                total_events = self.total_events
                total_channels = len(self.channels_seen)
                pending_count = len(self.pending_events)

                # 清除缓存的事件
                self.pending_events = []

                self.is_recording = False
                self.logger.info(f"数据记录已停止。总计记录: {total_packets} 数据包, {total_channels} 个通道, {total_events} 事件")
                if pending_count > 0:
                    self.logger.warning(f"有 {pending_count} 个事件未写入（因为没有收到任何通道数据）")
                
                should_emit_signal = True

            except Exception as e:
                self.logger.error(f"停止数据记录失败: {e}")
                error_msg = f"停止数据记录失败: {e}"
                self.is_recording = False
                self._close_all_channels()
                if self.csv_file:
                    try:
                        self.csv_file.close()
                    except:
                        pass
                    self.csv_file = None
        
        # 在锁外发送信号，避免死锁
        if should_emit_signal:
            self.recording_stopped.emit()
            return True
        elif error_msg:
            self.error_occurred.emit(error_msg)
            return False
        else:
            return False

    def write_data_packet(self, packet: EegDataPacket):
        """
        写入EEG数据包到对应通道的CSV文件

        Args:
            packet: EEG数据包
        """
        if not self.is_recording:
            return

        try:
            with self._lock:
                channel = packet.channel
                
                # 确保该通道文件已创建
                if channel not in self.csv_files:
                    self._create_channel_file(channel)
                
                # 获取该通道的writer
                csv_writer = self.csv_writers.get(channel)
                if not csv_writer:
                    return
                
                # 检查是否有待写入的事件标记
                pending_marker = ""
                if channel in self.pending_markers and self.pending_markers[channel]:
                    # 取出该通道的第一个待写入标记
                    pending_marker = self.pending_markers[channel].pop(0)
                    if not self.pending_markers[channel]:
                        del self.pending_markers[channel]
                
                # 限制每个包写入的数据点数量（避免文件过大）
                max_points = 10  # 每个包最多写入10个采样点
                data_to_write = packet.data[:max_points] if packet.data else []

                # 写入该通道的数据
                for i, sample_value in enumerate(data_to_write):
                    # 为每个采样点生成独立的时间戳
                    sample_timestamp = packet.hardware_timestamp + i * 0.001
                    sample_sys_timestamp = packet.system_timestamp + i * 0.001

                    # 创建数据行（第一行附加事件标记）
                    row = [
                        sample_timestamp,
                        sample_sys_timestamp,
                        sample_value,  # 该通道的数据值
                        pending_marker if i == 0 else "",  # 只在第一个采样点附加事件标记
                        self.current_phase,
                        self.current_page,
                        self.current_trial
                    ]

                    csv_writer.writerow(row)
                    self.total_data_packets += 1

                # 定期强制刷新缓冲区
                if self.total_data_packets % 1000 == 0:
                    self.force_flush()

        except Exception as e:
            self.logger.error(f"写入数据包失败: {e}")
            self.error_occurred.emit(f"写入数据包失败: {e}")

    def add_event_marker(self, event_name: str, phase: str = None, page_name: str = None,
                        metadata: Dict[str, Any] = None):
        """
        添加事件标记

        Args:
            event_name: 事件名称
            phase: 实验阶段（如果为None则使用当前阶段）
            page_name: 页面名称（如果为None则使用当前页面）
            metadata: 额外的元数据
        """
        system_ts = time.time()

        # 确定阶段和页面
        if phase is None:
            phase = self.current_phase
        if page_name is None:
            page_name = self.current_page

        # 创建事件对象
        event = ExperimentEvent(
            event_name=event_name,
            system_timestamp=system_ts,
            hardware_timestamp=system_ts,  # 后续会根据需要进行同步
            experiment_phase=phase,
            page_name=page_name,
            metadata=metadata or {},
            trial_number=self.current_trial
        )

        # 添加到事件列表
        with self._lock:
            self.experiment_events.append(event)
            self.total_events += 1

        # 将事件标记添加到所有通道的待写入队列（而不是立即写入单独的行）
        if self.is_recording:
            try:
                with self._lock:
                    # 如果还没有通道文件创建，缓存事件
                    if not self.csv_writers:
                        event_data = {
                            'hardware_timestamp': event.hardware_timestamp,
                            'system_timestamp': event.system_timestamp,
                            'event_name': event_name,
                            'phase': phase,
                            'page_name': page_name,
                            'trial_number': self.current_trial
                        }
                        self.pending_events.append(event_data)
                        self.logger.debug(f"事件 '{event_name}' 已缓存，等待通道文件创建")
                    else:
                        # 为每个已创建的通道添加待写入标记
                        for channel in self.csv_writers.keys():
                            if channel not in self.pending_markers:
                                self.pending_markers[channel] = []
                            self.pending_markers[channel].append(event_name)
                        self.logger.debug(f"事件 '{event_name}' 已添加到 {len(self.csv_writers)} 个通道的待写入队列")
            except Exception as e:
                self.logger.error(f"添加事件标记失败: {e}")

        # 记录mark点
        mark_point = {
            'timestamp': system_ts,
            'event_name': event_name,
            'phase': phase,
            'page': page_name,
            'trial': self.current_trial,
            'metadata': metadata or {}
        }
        self.mark_points.append(mark_point)

        self.logger.info(f"事件标记已添加: {event_name} 在 {phase} 阶段")
        self.event_marked.emit(event_name)

    def set_experiment_phase(self, phase: str):
        """设置当前实验阶段"""
        self.current_phase = phase
        self.add_event_marker(f'phase_changed_to_{phase}', phase)

    def set_current_page(self, page_name: str):
        """设置当前页面"""
        if self.current_page != page_name:
            old_page = self.current_page
            self.current_page = page_name
            self.add_event_marker('page_changed', 'navigation',
                                {'from_page': old_page, 'to_page': page_name})

    def set_current_trial(self, trial_number: int):
        """设置当前试次编号"""
        if self.current_trial != trial_number:
            self.current_trial = trial_number
            self.add_event_marker('trial_changed', 'trial',
                                {'trial_number': trial_number})

    def configure_experiment(self, config: ExperimentConfig):
        """配置实验参数"""
        self.experiment_config = config
        self.add_event_marker('experiment_configured', 'setup')

    def get_recording_status(self) -> Dict[str, Any]:
        """获取记录状态信息"""
        return {
            'is_recording': self.is_recording,
            'start_time': self.recording_start_time,
            'duration': time.time() - self.recording_start_time if self.recording_start_time else 0,
            'total_packets': self.total_data_packets,
            'total_events': self.total_events,
            'current_phase': self.current_phase,
            'current_page': self.current_page,
            'current_trial': self.current_trial
        }

    def get_experiment_events(self) -> List[ExperimentEvent]:
        """获取所有实验事件"""
        with self._lock:
            return self.experiment_events.copy()

    def get_mark_points(self) -> List[Dict[str, Any]]:
        """获取所有标记点"""
        with self._lock:
            return self.mark_points.copy()

    def clear_data(self):
        """清空所有数据（用于新实验）"""
        with self._lock:
            self.experiment_events.clear()
            self.mark_points.clear()
            self.total_data_packets = 0
            self.total_events = 0
            self.current_trial = -1
            self.current_phase = "idle"
            self.experiment_config = ExperimentConfig()

    def is_active(self) -> bool:
        """检查是否正在记录"""
        return self.is_recording

    def force_flush(self):
        """强制刷新所有通道文件的缓冲区"""
        for channel, csv_file in self.csv_files.items():
            try:
                if csv_file:
                    csv_file.flush()
            except Exception as e:
                self.logger.error(f"刷新通道 {channel} 文件缓冲区失败: {e}")