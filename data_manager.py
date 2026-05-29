"""
数据管理模块 - 线程安全版
"""

import csv
import os
import json
import time
import threading
from dataclasses import dataclass, asdict
from typing import Dict, List, Any
from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot
from udp_receiver import EegDataPacket

@dataclass
class ExperimentConfig:
    participant_name: str = ""
    experiment_type: str = ""
    start_time: float = 0.0
    end_time: float = 0.0
    parameters: Dict[str, Any] = None

class DataManager(QObject):
    """
    负责数据落盘。
    设计为通过 moveToThread 在后台线程运行，避免 I/O 阻塞 UI。
    """
    # 信号定义
    recording_started = pyqtSignal(str)
    recording_stopped = pyqtSignal()
    error_occurred = pyqtSignal(str)
    event_marked = pyqtSignal(str) # Added to match existing usage in main.py
    
    def __init__(self):
        super().__init__()
        self.is_recording = False
        self.base_filepath = None
        self.csv_files = {}   # {channel_id: file_handle}
        self.csv_writers = {} # {channel_id: csv_writer}
        
        # IMU 文件
        self.imu_file = None
        self.imu_writer = None
        
        # 状态缓存
        self.current_config = ExperimentConfig()
        self.current_page = "unknown"
        self.current_phase = "idle"
        self.current_trial = -1
        
        # 事件缓存机制 (确保事件能被写入到数据流中)
        self.pending_markers = {} # {channel_id: [marker_list]}
        self.events_log = [] # 内存中存储所有事件，用于最后保存为JSON
        self._pending_events = [] # 事件记录待赋时间戳 (等 marker 写入数据行时再取精确时间)
        
        # 线程锁 (虽然在独立线程运行，但为了防止外部意外调用，保留锁)
        self._lock = threading.RLock()
        self.sync_offset = 0.0

    @pyqtSlot(float)
    def set_sync_offset(self, offset: float):
        """设置时间同步偏移量"""
        self.sync_offset = offset
        print(f"[DataManager] 时间同步偏移量已更新: {offset:.6f}s")

    @pyqtSlot(str, str, result=bool)
    def start_recording(self, directory: str, filename_prefix: str):
        """槽函数：开始录制"""
        with self._lock:
            if self.is_recording: return False
            try:
                os.makedirs(directory, exist_ok=True)
                timestamp = time.strftime("%Y%m%d_%H%M%S")
                final_name = f"{filename_prefix}_{timestamp}"
                self.base_filepath = os.path.join(directory, final_name)
                
                # 保存配置 JSON
                self.current_config.start_time = time.time()
                with open(f"{self.base_filepath}_config.json", 'w', encoding='utf-8') as f:
                    json.dump(asdict(self.current_config), f, indent=2)
                
                self.csv_files = {}
                self.csv_writers = {}
                self.pending_markers = {}
                self.events_log = [] # 清空事件日志
                self._pending_events.clear()
                
                # 打开 IMU 文件
                self._open_imu_file()
                
                self.is_recording = True
                
                self.recording_started.emit(self.base_filepath)
                print(f"[DataManager] 录制开始: {self.base_filepath}")
                return True
                
            except Exception as e:
                self.error_occurred.emit(f"无法开始录制: {e}")
                return False

    @pyqtSlot(result=bool)
    def stop_recording(self):
        """槽函数：停止录制"""
        with self._lock:
            if not self.is_recording: return False
            try:
                # 刷出尚未获得数据时间戳的事件（EEG断连兜底）
                if self._pending_events:
                    fallback_ts = time.time()
                    for ev in self._pending_events:
                        ev["timestamp"] = fallback_ts
                        self.events_log.append(ev)
                    self._pending_events.clear()

                # 关闭所有文件
                for f in self.csv_files.values():
                    f.close()
                self.csv_files.clear()
                self.csv_writers.clear()
                
                # 关闭 IMU 文件
                self._close_imu_file()
                
                self.is_recording = False
                
                # 更新结束时间
                if self.base_filepath:
                    self.current_config.end_time = time.time()
                    try:
                        # 保存配置
                        with open(f"{self.base_filepath}_config.json", 'w', encoding='utf-8') as f:
                            json.dump(asdict(self.current_config), f, indent=2)
                        
                        # 保存事件日志到单独的JSON文件
                        if self.events_log:
                            with open(f"{self.base_filepath}_events.json", 'w', encoding='utf-8') as f:
                                json.dump(self.events_log, f, indent=2, ensure_ascii=False)
                                print(f"[DataManager] 事件日志已保存: {len(self.events_log)} 条")
                    except Exception as e:
                        print(f"[DataManager] 保存元数据失败: {e}")
                
                self.recording_stopped.emit()
                print("[DataManager] 录制结束")
                return True
                
            except Exception as e:
                self.error_occurred.emit(f"停止录制出错: {e}")
                return False

    @pyqtSlot(EegDataPacket)
    def write_data_packet(self, packet: EegDataPacket):
        """槽函数：接收并写入数据包 (高频调用)"""
        if not self.is_recording: return
        
        # 注意：这里尽量减少逻辑运算，只做 I/O
        try:
            ch = packet.channel
            # 延迟创建文件 (Lazy Creation)
            if ch not in self.csv_writers:
                self._create_channel_file(ch)
            
            writer = self.csv_writers[ch]
            
            # 检查是否有待写入的 Marker
            marker_str = ""
            if ch in self.pending_markers and self.pending_markers[ch]:
                marker_str = ";".join(self.pending_markers[ch])
                self.pending_markers[ch].clear() # 清空
                
            # 写入数据 (每个采样点一行，或者每个包一行，这里按每个点一行)
            # 优化：每个包只有第一行带 Marker，避免冗余
            for i, val in enumerate(packet.data):
                # 计算系统时间戳 (Hardware Timestamp + Sync Offset)
                base_ts = packet.hardware_timestamp + self.sync_offset
                ts = base_ts + (i * 0.001) # 假设1kHz

                # Marker 写入数据行时，用此行的精确数据时间戳记录事件
                if i == 0 and marker_str and self._pending_events:
                    for ev in self._pending_events:
                        ev["timestamp"] = ts
                        self.events_log.append(ev)
                    self._pending_events.clear()

                row = [
                    f"{ts:.6f}",          # 系统时间 (已同步)
                    f"{val:.3f}",         # 原始数值
                    marker_str if i==0 else "", # 事件标记
                    self.current_phase,   # 当前阶段
                    self.current_trial    # 当前Trial
                ]
                writer.writerow(row)
                
        except Exception as e:
            print(f"Write Error: {e}")

    def _create_channel_file(self, channel_id):
        path = f"{self.base_filepath}_ch{channel_id}.csv"
        f = open(path, 'w', newline='', encoding='utf-8')
        writer = csv.writer(f)
        # 写入表头
        writer.writerow(["Timestamp", "Value_uV", "Marker", "Phase", "Trial"])
        self.csv_files[channel_id] = f
        self.csv_writers[channel_id] = writer

    def _open_imu_file(self):
        """打开IMU数据文件"""
        if not self.base_filepath:
            return
        try:
            path = f"{self.base_filepath}_imu.csv"
            self.imu_file = open(path, 'w', newline='', encoding='utf-8')
            self.imu_writer = csv.writer(self.imu_file)
            self.imu_writer.writerow([
                "SystemTimestamp", "UnityTimestamp", "HW_Timestamp", "AccX", "AccY", "AccZ",
                "GyrX", "GyrY", "GyrZ", "GntX", "GntY", "GntZ", "Mark"
            ])
            print(f"[DataManager] IMU文件已创建: {path}")
        except Exception as e:
            print(f"[DataManager] 创建IMU文件失败: {e}")

    def _close_imu_file(self):
        """关闭IMU数据文件"""
        if self.imu_file:
            try:
                self.imu_file.close()
                print("[DataManager] IMU文件已关闭")
            except Exception as e:
                print(f"[DataManager] 关闭IMU文件失败: {e}")
            finally:
                self.imu_file = None
                self.imu_writer = None

    @pyqtSlot(str, dict)
    def handle_event_marker(self, marker_name: str, metadata: dict):
        """槽函数：处理事件标记"""
        print(f"[Event] {marker_name} | Trial: {self.current_trial}")
        
        # 记录到待赋时间戳列表 (等 marker 写入数据行时再取精确的数据时间戳)
        if self.is_recording:
            self._pending_events.append({
                "name": marker_name,
                "trial": self.current_trial,
                "phase": self.current_phase,
                "metadata": metadata
            })
        
        # 将 Marker 加入到所有活跃通道的待写入队列
        # 这样下一次数据包到来时，就会把这个 Marker 写入文件
        # 从而保证 Marker 与数据的时间对齐
        with self._lock:
            # 如果当前没有活跃写入器，可能导致 Marker 丢失，所以需要缓存给未来创建的通道
            # 这里简化逻辑：只给已存在的通道加，或者给所有通道加
            # 为了严谨，应该维护一个全局 pending list，但这里简单处理
            for ch in self.csv_writers.keys():
                if ch not in self.pending_markers:
                    self.pending_markers[ch] = []
                self.pending_markers[ch].append(marker_name)
        
        self.event_marked.emit(marker_name)

    @pyqtSlot(dict)
    def update_experiment_context(self, context: dict):
        """更新上下文信息 (Trial, Phase, Page)"""
        if 'trial' in context:
            self.current_trial = context['trial']
        if 'phase' in context:
            self.current_phase = context['phase']
        if 'page' in context:
            self.current_page = context['page']
        if 'config' in context:
            # 更新配置对象
            cfg = context['config']
            self.current_config.participant_name = cfg.get('participant', 'unknown')
            self.current_config.experiment_type = cfg.get('type', 'general')
            self.current_config.parameters = cfg.get('params', {})
    
    # Compatibility methods for existing main.py calls
    def configure_experiment(self, config: ExperimentConfig):
        self.current_config = config
        
    def set_current_page(self, page_name: str):
        self.current_page = page_name
        
    @pyqtSlot(list)
    def write_imu_batch(self, packets: list):
        """槽函数：接收并写入IMU数据包列表 (高频调用)

        SystemTimestamp 不再依赖 imu_receiver 的 sync_offset (一次校准、容易漂移/错位)，
        而是用 HW_Timestamp(ns) 的相对差分重建精确时间轴，锚定到写入时刻的 time.time()。
        这样无论 imu_receiver 何时建立同步，SystemTimestamp 始终与 EEG Timestamp 处于
        同一 PC 时钟域。
        """
        if not self.is_recording or not self.imu_writer:
            return
        try:
            base_pc_ts = time.time()
            base_hw_ns = packets[0]['hw_ts']

            for pkt in packets:
                pc_ts = base_pc_ts + (pkt['hw_ts'] - base_hw_ns) / 1e9
                row = [
                    f"{pc_ts:.6f}",
                    f"{pkt['unity_ts']:.6f}",
                    str(pkt['hw_ts']),
                    f"{pkt['acc'][0]:.4f}",
                    f"{pkt['acc'][1]:.4f}",
                    f"{pkt['acc'][2]:.4f}",
                    f"{pkt['gyr'][0]:.4f}",
                    f"{pkt['gyr'][1]:.4f}",
                    f"{pkt['gyr'][2]:.4f}",
                    f"{pkt['gnt'][0]:.4f}",
                    f"{pkt['gnt'][1]:.4f}",
                    f"{pkt['gnt'][2]:.4f}",
                    str(pkt.get('mark', 0))
                ]
                self.imu_writer.writerow(row)
        except Exception as e:
            print(f"IMU Write Error: {e}")

    def add_event_marker(self, event_name: str, phase: str = None, page_name: str = None, metadata: Dict[str, Any] = None):
        # Wrapper for handle_event_marker
        self.handle_event_marker(event_name, metadata or {})
        
    def get_recording_status(self) -> Dict[str, Any]:
        return {
            'is_recording': self.is_recording,
            'total_packets': 0, # Not tracked in this simplified version
            'total_events': 0
        }
