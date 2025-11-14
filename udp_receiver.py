"""
UDP数据接收模块
适配Qt_test项目的EEG数据接收和处理功能
基于EoG_Experiments项目的核心实现，针对PyQt6应用进行优化
"""

import socket
import threading
import time
import queue
import struct
import logging
from dataclasses import dataclass
from typing import Optional, List, Tuple, Dict, Any
from PyQt6.QtCore import QObject, pyqtSignal, QTimer


@dataclass
class EegDataPacket:
    """EEG数据包结构"""
    hardware_timestamp: float  # 来自EEG硬件的时间戳
    system_timestamp: float    # 系统接收到的时间戳
    data: List[float]          # 解析后的微伏值数据列表
    packet_id: int = 0         # 数据包ID，用于跟踪
    channel: int = 0           # 通道号
    raw_packet: bytes = None   # 原始数据包用于调试


class UdpEegReceiver(QObject):
    """
    UDP EEG数据接收器 - PyQt6版本
    负责接收来自硬件的数据包，并提供时间戳同步功能
    针对Qt应用优化，使用信号槽机制进行数据传递
    """

    # PyQt6信号定义
    data_received = pyqtSignal(EegDataPacket)  # 接收到新数据时发出
    status_changed = pyqtSignal(str, int, str)  # 状态变化：(状态, 包数量, 通道信息)
    error_occurred = pyqtSignal(str)  # 错误发生
    sync_established = pyqtSignal(float)  # 时间同步建立，传递偏移量

    def __init__(self, host='0.0.0.0', port=30300, buffer_size=8192):
        """
        初始化UDP接收器

        Args:
            host: 监听的主机地址
            port: 监听的端口号
            buffer_size: 接收缓冲区大小
        """
        super().__init__()
        self.host = host
        self.port = port
        self.buffer_size = buffer_size
        self.socket = None
        self.running = False
        self.data_queue = queue.Queue()
        self.sync_offset = 0.0
        self.synced = False
        self.packet_count = 0
        self.active_channels = set()
        self.logger = logging.getLogger('UdpEegReceiver')

        # 用于统计的数据
        self.last_status_update = time.time()
        self.status_update_interval = 1.0  # 每秒更新一次状态

    def update_connection_settings(self, host: str, port: int):
        """
        更新UDP连接设置（只能在停止状态下更新）
        
        Args:
            host: 新的监听主机地址
            port: 新的监听端口号
        """
        if self.running:
            self.logger.warning("无法在运行状态下更新连接设置，请先停止接收器")
            raise RuntimeError("无法在运行状态下更新连接设置，请先停止接收器")
        
        self.host = host
        self.port = port
        self.logger.info(f"UDP连接设置已更新: {self.host}:{self.port}")

    def start(self):
        """启动UDP接收器"""
        if self.running:
            self.logger.warning("接收器已经在运行中")
            return

        try:
            self.running = True
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            
            # 增加socket接收缓冲区大小，减少丢包
            try:
                # 设置为2MB接收缓冲区
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
                actual_buffer = self.socket.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
                self.logger.info(f"Socket接收缓冲区大小: {actual_buffer} 字节")
            except Exception as e:
                self.logger.warning(f"设置socket缓冲区失败: {e}")
            
            self.socket.bind((self.host, self.port))
            self.socket.settimeout(0.1)  # 100ms超时以确保干净关闭
            
            # 统计变量
            self._recv_count = 0
            self._last_stat_time = time.time()

            self.receiver_thread = threading.Thread(
                target=self._receive_loop,
                daemon=True,
                name="UDP-Receiver-Thread"
            )
            self.receiver_thread.start()
            self.logger.info(f"UDP接收器已启动，监听 {self.host}:{self.port}")

        except Exception as e:
            self.running = False
            self.logger.error(f"启动UDP接收器失败: {e}")
            self.error_occurred.emit(f"启动UDP接收器失败: {e}")
            raise

    def stop(self):
        """停止UDP接收器"""
        if not self.running:
            return

        self.running = False
        if self.socket:
            self.socket.close()

        if hasattr(self, 'receiver_thread') and self.receiver_thread.is_alive():
            self.receiver_thread.join(timeout=2.0)

        self.logger.info("UDP接收器已停止")

    def _receive_loop(self):
        """接收循环，在单独线程中运行"""
        while self.running:
            try:
                data, addr = self.socket.recvfrom(self.buffer_size)
                system_ts = time.time()
                
                # 统计接收速率
                self._recv_count += 1
                if self._recv_count % 100 == 0:
                    elapsed = system_ts - self._last_stat_time
                    rate = 100 / elapsed if elapsed > 0 else 0
                    self.logger.info(f"UDP接收速率: {rate:.1f} packet/s (已接收{self._recv_count}个)")
                    self._last_stat_time = system_ts

                # 解析EEG数据包
                packets = self._parse_eeg_packet(data, system_ts)

                # 处理解析后的数据包
                for packet in packets:
                    # 第一个数据包建立时间同步
                    if not self.synced:
                        self.sync_offset = system_ts - packet.hardware_timestamp
                        self.synced = True
                        self.sync_established.emit(self.sync_offset)
                        self.logger.info(f"时间同步已建立，偏移量: {self.sync_offset:.6f}s")

                    # 更新统计信息
                    self.packet_count += 1
                    self.active_channels.add(packet.channel)

                    # 将数据包放入队列
                    self.data_queue.put(packet)

                    # 发出PyQt6信号
                    self.data_received.emit(packet)

                # 定期更新状态
                current_time = time.time()
                if current_time - self.last_status_update > self.status_update_interval:
                    self._update_status()
                    self.last_status_update = current_time

            except socket.timeout:
                continue
            except Exception as e:
                if self.running:  # 只在运行状态下记录错误
                    self.logger.error(f"接收数据时出错: {e}")
                    self.error_occurred.emit(f"接收数据时出错: {e}")

    def _parse_eeg_packet(self, data: bytes, system_ts: float) -> List[EegDataPacket]:
        """
        解析EEG数据包（优化版本）
        自动检测通道数：支持单通道(47字节)、多通道(47*N字节)格式

        Args:
            data: 原始数据包
            system_ts: 系统时间戳

        Returns:
            解析后的数据包列表
        """
        packets = []

        # 快速长度检查
        if len(data) < 47:
            return packets

        # 快速帧头检查
        if len(data) < 2 or data[0] != 0xAD or data[1] != 0xAD:
            return packets

        # 自动检测通道数：数据包长度必须是47的整数倍
        CHANNEL_FRAME_SIZE = 47
        data_len = len(data)
        
        if data_len % CHANNEL_FRAME_SIZE == 0:
            # 多通道数据包：计算通道数量
            num_channels = data_len // CHANNEL_FRAME_SIZE
            
            for i in range(num_channels):
                start_idx = i * CHANNEL_FRAME_SIZE
                end_idx = start_idx + CHANNEL_FRAME_SIZE
                channel_frame = data[start_idx:end_idx]

                # 验证每个通道帧都有正确的帧头
                if len(channel_frame) >= 2 and channel_frame[0] == 0xAD and channel_frame[1] == 0xAD:
                    packet = self._parse_single_channel_frame(channel_frame, system_ts)
                    if packet:
                        packets.append(packet)
        else:
            # 数据包长度不是47的整数倍，记录警告
            self.logger.warning(f"数据包长度 {data_len} 不是 {CHANNEL_FRAME_SIZE} 的整数倍，无法解析")

        return packets

    def _parse_single_channel_frame(self, frame_data: bytes, system_ts: float) -> Optional[EegDataPacket]:
        """
        解析单通道数据帧

        Args:
            frame_data: 单通道数据帧(47字节)
            system_ts: 系统时间戳

        Returns:
            解析后的数据包或None
        """
        try:
            if len(frame_data) < 47:
                return None

            # 解析通道号
            channel = frame_data[5]

            # 获取数据长度（大端）
            data_length = (frame_data[6] << 8) | frame_data[7]

            # 获取时间戳（大端uint64）
            timestamp_offset = 38  # 时间戳在38-46字节
            if timestamp_offset + 8 > len(frame_data):
                return None

            hardware_ts_raw = struct.unpack('>Q', frame_data[timestamp_offset:timestamp_offset+8])[0]
            
            # 调试：打印前几个数据包的原始时间戳
            if not hasattr(self, '_debug_count'):
                self._debug_count = 0
            if self._debug_count < 5:
                self.logger.info(f"原始时间戳: {hardware_ts_raw}, 通道: {channel}")
                self._debug_count += 1
            
            # 关键修复：硬件时间戳单位是微秒(μs)，不是毫秒(ms)
            hardware_ts = hardware_ts_raw / 1000000.0  # 从微秒转换为秒

            # 解析3字节EEG数据点
            data_point_count = data_length // 3  # 移除数据点数量限制，支持更多数据点
            samples = []

            for j in range(data_point_count):
                data_offset = 8 + j * 3
                if data_offset + 2 < len(frame_data):
                    # 解析3字节有符号整数
                    byte1 = frame_data[data_offset]
                    byte2 = frame_data[data_offset + 1]
                    byte3 = frame_data[data_offset + 2]

                    if (byte1 & 0x80) != 0:
                        # 负数 - 扩展符号位到32位
                        raw_value = (byte1 << 16) | (byte2 << 8) | byte3 | (0xFF << 24)
                    else:
                        # 正数
                        raw_value = (byte1 << 16) | (byte2 << 8) | byte3

                    # 转换为32位有符号整数
                    if raw_value >= 0x80000000:
                        raw_value -= 0x100000000

                    # 转换为微伏值
                    microvolts = raw_value / 1000.0
                    samples.append(microvolts)

            # 创建数据包
            packet = EegDataPacket(
                hardware_timestamp=hardware_ts,
                system_timestamp=system_ts,
                data=samples,
                channel=channel,
                raw_packet=frame_data
            )

            return packet

        except Exception as e:
            self.logger.error(f"解析单通道数据帧失败: {e}")
            return None

    def _update_status(self):
        """更新状态信息"""
        if self.synced:
            status = "已同步"
        else:
            status = "等待同步"

        channel_info = f"通道: {sorted(list(self.active_channels))}" if self.active_channels else "通道: 无数据"

        # 发出状态变化信号
        self.status_changed.emit(status, self.packet_count, channel_info)

    def get_synchronized_timestamp(self, hardware_ts: float) -> float:
        """
        将硬件时间戳转换为系统时间

        Args:
            hardware_ts: 硬件时间戳

        Returns:
            同步后的系统时间戳
        """
        if not self.synced:
            raise RuntimeError("时间同步尚未建立")
        return hardware_ts + self.sync_offset

    def get_latest_data(self) -> Optional[EegDataPacket]:
        """获取最新的EEG数据包（非阻塞）"""
        try:
            return self.data_queue.get_nowait()
        except queue.Empty:
            return None

    def get_all_data(self) -> List[EegDataPacket]:
        """获取队列中的所有数据包"""
        packets = []
        while True:
            packet = self.get_latest_data()
            if packet is None:
                break
            packets.append(packet)
        return packets

    def is_synced(self) -> bool:
        """检查是否已建立时间同步"""
        return self.synced

    def get_packet_count(self) -> int:
        """获取已接收的数据包数量"""
        return self.packet_count

    def get_queue_size(self) -> int:
        """获取队列中待处理的数据包数量"""
        return self.data_queue.qsize()

    def get_active_channels(self) -> List[int]:
        """获取活跃的通道列表"""
        return sorted(list(self.active_channels))

    def clear_queue(self):
        """清空数据队列"""
        while not self.data_queue.empty():
            try:
                self.data_queue.get_nowait()
            except queue.Empty:
                break