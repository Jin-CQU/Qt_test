"""
IMU UDP数据接收模块
接收来自Unity IMUStreamer的二进制数据包 (端口30301)

帧格式 (大端):
  帧头:     0xAE 0xAE
  包序号:   uint16
  IMU条数:  uint8
  Mark:     uint8
  Unity时间: double (秒)
  IMU数据:  N × 48 bytes (hw_ts: uint64, acc[3]: float, gyr[3]: float, gnt[3]: float, reserved: float)
  CRC-8:    多项式 0xD5
"""
import time
import socket
import threading
import struct
import logging
from typing import List, Dict, Any
from PyQt6.QtCore import QObject, pyqtSignal


class UdpImuReceiver(QObject):
    """
    UDP IMU数据接收器 - PyQt6版本
    负责接收来自Unity AR眼镜的IMU二进制数据包
    """

    # 信号定义
    imu_data_received = pyqtSignal(list)  # 接收到IMU数据时发出，参数为List[Dict]
    status_changed = pyqtSignal(str, int)  # 状态变化：(状态字符串, 包数量)
    error_occurred = pyqtSignal(str)  # 错误发生

    def __init__(self, host='0.0.0.0', port=30301, buffer_size=8192):
        """
        初始化IMU UDP接收器

        Args:
            host: 监听的主机地址
            port: 监听的端口号 (默认30301)
            buffer_size: 接收缓冲区大小
        """
        super().__init__()
        self.host = host
        self.port = port
        self.buffer_size = buffer_size
        self.socket = None
        self.running = False
        self.packet_count = 0
        self.logger = logging.getLogger('UdpImuReceiver')

        # 时间同步: 第一个包建立 sync_offset，将 Unity 时间转换为 PC 系统时间
        self.sync_offset = 0.0
        self.synced = False
        self._last_unity_ts = 0.0  # 上一次收到的 Unity 时间，用于检测重启/跳变
        self._sync_reset_threshold = 60.0  # Unity 时间回退超过此阈值则重新同步

        # CRC-8 校验表 (多项式 0xD5，与Unity端一致)
        self._crc_table = self._init_crc_table()

    def _init_crc_table(self):
        """初始化CRC-8查表"""
        table = []
        for i in range(256):
            cur = i
            for j in range(8):
                if (cur & 0x80) != 0:
                    cur = (cur << 1) ^ 0xD5
                else:
                    cur <<= 1
            table.append(cur & 0xFF)
        return table

    def _calc_crc(self, data: bytes, length: int) -> int:
        """计算CRC-8校验值"""
        crc = 0
        for i in range(length):
            crc = self._crc_table[crc ^ data[i]]
        return crc

    def start(self):
        """启动IMU接收器"""
        if self.running:
            self.logger.warning("IMU接收器已经在运行中")
            return

        try:
            self.running = True
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

            # 增加socket接收缓冲区大小，减少丢包
            try:
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 * 1024 * 1024)
                actual_buffer = self.socket.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
                self.logger.info(f"IMU Socket接收缓冲区大小: {actual_buffer} 字节")
            except Exception as e:
                self.logger.warning(f"设置IMU socket缓冲区失败: {e}")

            self.socket.bind((self.host, self.port))
            self.socket.settimeout(0.1)  # 100ms超时以确保干净关闭

            self.receiver_thread = threading.Thread(
                target=self._receive_loop,
                daemon=True,
                name="UDP-IMU-Receiver"
            )
            self.receiver_thread.start()
            self.logger.info(f"IMU接收器已启动，监听 {self.host}:{self.port}")

        except Exception as e:
            self.running = False
            self.logger.error(f"启动IMU接收器失败: {e}")
            self.error_occurred.emit(f"启动IMU接收器失败: {e}")
            raise

    def stop(self):
        """停止IMU接收器"""
        if not self.running:
            return

        self.running = False
        if self.socket:
            self.socket.close()

        if hasattr(self, 'receiver_thread') and self.receiver_thread.is_alive():
            self.receiver_thread.join(timeout=2.0)

        self.logger.info("IMU接收器已停止")

    def reset_sync(self):
        """手动重置时间同步，下次收到数据包时重新校准。
        建议在每次开始新录制会话时调用，确保 IMU 时间戳与 PC 时钟对齐。
        """
        self.synced = False
        self._last_unity_ts = 0.0
        self.logger.info("IMU时间同步已重置，等待下次数据包重新校准")

    def _receive_loop(self):
        """接收循环，在单独线程中运行"""
        while self.running:
            try:
                data, addr = self.socket.recvfrom(self.buffer_size)
                recv_pc_ts = time.time()

                # 解析IMU数据包
                packets = self._parse_imu_packet(data)

                if packets:
                    current_unity_ts = packets[0]['unity_ts']

                    # 检测 Unity 时间大幅回退 (说明 AR 设备/Unity APP 重启了)
                    if self.synced and self._last_unity_ts > 0:
                        ts_drop = self._last_unity_ts - current_unity_ts
                        if ts_drop > self._sync_reset_threshold:
                            self.logger.warning(
                                f"检测到 Unity 时间回退 {ts_drop:.1f}s "
                                f"(上次={self._last_unity_ts:.3f}, 当前={current_unity_ts:.3f})，"
                                f"判定为 AR 设备重启，重置时间同步"
                            )
                            self.synced = False

                    # 时间同步: 首包或重同步时建立 sync_offset = PC系统时间 - Unity时间
                    if not self.synced:
                        self.sync_offset = time.time() - packets[0]['unity_ts']
                        self.synced = True
                        self.logger.info(f"IMU时间同步已建立，偏移量: {self.sync_offset:.6f}s")

                    self._last_unity_ts = packets[-1]['unity_ts']

                    # 给每个 packet 附加接收时刻的 PC 时间戳 (用于 data_manager 锚定时间轴)
                    for pkt in packets:
                        pkt['system_ts'] = pkt['unity_ts'] + self.sync_offset
                        pkt['recv_pc_ts'] = recv_pc_ts

                    self.packet_count += 1
                    self.imu_data_received.emit(packets)

            except socket.timeout:
                continue
            except Exception as e:
                if self.running:  # 只在运行状态下记录错误
                    self.logger.error(f"接收IMU数据时出错: {e}")
                    self.error_occurred.emit(f"接收IMU数据时出错: {e}")

    def _parse_imu_packet(self, data: bytes) -> List[Dict[str, Any]]:
        """
        解析IMU二进制数据包

        Args:
            data: 原始UDP数据包

        Returns:
            解析后的IMU数据字典列表，每条字典包含:
            - unity_ts: float, Unity时间戳
            - hw_ts: int, 硬件时间戳 (μs)
            - acc: [x, y, z], 加速度
            - gyr: [x, y, z], 陀螺仪
            - gnt: [x, y, z], 地磁计/姿态
            - mark: int, 事件标记
            - seq: int, 包序号
        """
        packets = []

        # 最小长度检查
        if len(data) < 15:
            return packets

        # 帧头检查
        if data[0] != 0xAE or data[1] != 0xAE:
            return packets

        try:
            # 解析帧头信息 (大端)
            seq = struct.unpack('>H', data[2:4])[0]
            count = data[4]
            mark = data[5]
            unity_ts = struct.unpack('>d', data[6:14])[0]

            # 验证数据长度
            expected_len = 15 + 48 * count
            if len(data) != expected_len:
                self.logger.warning(f"IMU包长度异常: 期望{expected_len}, 实际{len(data)}, 条数={count}")
                return packets

            # CRC-8 校验 (最后一个字节是CRC，覆盖前面所有数据)
            crc_received = data[-1]
            crc_calculated = self._calc_crc(data, len(data) - 1)
            if crc_received != crc_calculated:
                self.logger.warning(f"IMU CRC校验失败: 包序号={seq}, 期望={crc_calculated}, 实际={crc_received}")
                return packets

            # 解析每条IMU数据 (48 bytes: hw_ts(8B) + acc3/gyr3/gnt3/reserved(10 floats, 40B))
            for i in range(count):
                offset = 14 + i * 48
                hw_ts = struct.unpack('>Q', data[offset:offset+8])[0]
                values = struct.unpack('>10f', data[offset+8:offset+48])
                ax, ay, az, gx, gy, gz, mx, my, mz, _ = values

                packets.append({
                    'unity_ts': unity_ts,
                    'hw_ts': hw_ts,
                    'acc': [ax, ay, az],
                    'gyr': [gx, gy, gz],
                    'gnt': [mx, my, mz],
                    'mark': mark,
                    'seq': seq
                })

        except Exception as e:
            self.logger.error(f"解析IMU包失败: {e}")

        return packets

    def get_packet_count(self) -> int:
        """获取已接收的IMU数据包数量"""
        return self.packet_count
