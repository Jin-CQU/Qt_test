"""
page13.py - AR-机器人落地实验采集系统 (v2.2)

设计原则:
1. Unity端只负责被动显示 (接收指令→显示/闪烁)，不做数据采集
2. 数据采集完全由Python上位机负责 (DataManager)
3. 每个目标(Forward/Right/Back/Left)独立配置频率+相位+Trial数
4. 实验流程简化: 每个Trial仅需一次点击(或空格键)，自动完成 Cue→Stim→Ready
5. 机器人通过平板App手动控制，上位机通过 cue_duration >= robot_delay 保证同步

通信拓扑:
    ESP32 ──UDP──→ Python上位机 (page13)
                        │
                        ├──→ Unity AR (端口40400): 阶段控制指令 + 频率配置
                        ├──→ 机器人 (平板App手动控制，上位机不做直接控制)
                        └──→ DataManager: EEG数据 + 事件Mark → 落盘

实验流程 (per trial):
    T0: 操作员点击"开始下一个Trial"(或按空格) + 同步按平板前进键
        → 上位机发送 Cue 指令，记录 trial_cue 标记
    T0 + cue_duration: Cue结束 (cue_duration >= robot_delay)
        → 上位机自动发送 Stim 指令，记录 trial_stim + robot_start_moving 标记
        → 此时机器人已开始移动，SSVEP闪烁与移动同步
    T0 + cue_duration + stim_duration: Stim结束
        → 上位机发送 Rest 指令停止闪烁，记录 trial_stim_end 标记
        → 进入 READY 状态，提示操作员按平板停止按钮
    操作员按平板停止 + 准备好后 → 开始下一个Trial

Unity指令 (BCIClient兼容):
    {"type":"config", "targets":[{"label":"Forward","freq":8.0,"phase":0.0},...]}
    {"type":"experiment_control", "action":"cue|stim|rest|stop_all", "target_idx":N}
    {"type":"command", "action":"Forward|Left|Right|Back"}  (兼容实时推理模式)

作者: Auto-generated for journal experiment
日期: 2026-05-14 (v2.2: 简化操作流程，删除R/S键标记，一键启动Trial)
"""

import time
import socket
import threading
import json
import os
import queue
import ctypes
from datetime import datetime
from typing import List, Dict, Optional, Tuple

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox,
    QFormLayout, QDoubleSpinBox, QSpinBox, QLineEdit, QTextEdit,
    QGridLayout, QProgressBar, QFileDialog, QMessageBox, QSplitter,
    QFrame, QScrollArea, QHeaderView, QTableWidget, QTableWidgetItem
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer

# 复用 page12 的高性能波形组件
from page12 import OptimizedChannelPlot

# ================= 配置常量 =================
UNITY_HEARTBEAT_PORT = 50500   # 接收Unity心跳
UNITY_CMD_PORT = 40400         # Unity监听端口 (发送指令)
ROBOT_PORT = 31001             # 机器人监听端口 (UDP广播)
SAMPLING_RATE = 1000

# 默认目标配置: 每个目标有独立的频率、相位、Trial数
# 注意: 频率可在UI中随时修改，不硬编码
DEFAULT_TARGET_CONFIGS = [
    {"label": "Forward", "freq": 8.0,  "phase": 0.00, "trials": 10},
    {"label": "Left",    "freq": 9.0, "phase": 0.25, "trials": 10},
    {"label": "Right",   "freq": 10.0,  "phase": 0.50, "trials": 10},
    {"label": "Back",    "freq": 11.0, "phase": 0.75, "trials": 10},
]

# 默认实验参数
DEFAULT_CUE_DURATION = 4.0
DEFAULT_STIM_DURATION = 10.0
DEFAULT_REST_DURATION = 2.0
DEFAULT_ROBOT_DELAY = 2.0   # 机器人从接收指令到实际运动的延迟 (秒)


# ================= Unity/机器人通信桥 (v2 重构) =================
class UnityRobotBridge(QtCore.QObject):
    """
    负责与Unity AR和下肢机器人的UDP通信
    
    设计改进:
    1. 监听与发送socket分离: 避免timeout影响发送
    2. 独立发送工作线程: UI主线程零阻塞
    3. 广播+单播双保险: 本机127.0.0.1 + 255.255.255.255广播
    4. 消息序列号: 方便联调时核对丢包
    5. 发送后flush: 减少系统缓冲延迟
    """
    unity_status_changed = pyqtSignal(int, str)  # (client_count, status_text)
    log_message = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.running = False

        # 监听socket (接收Unity心跳)
        self.sock_listen: Optional[socket.socket] = None
        self.listen_thread: Optional[threading.Thread] = None

        # 发送socket (专用发送, 无timeout)
        self.sock_send: Optional[socket.socket] = None

        # 客户端列表
        self.clients: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()

        # 发送队列 (解耦主线程与网络IO)
        self.send_queue: queue.Queue = queue.Queue()
        self.send_thread: Optional[threading.Thread] = None

        # 消息序列号 (用于联调追踪)
        self._seq_counter = 0
        self._seq_lock = threading.Lock()

    def start(self):
        """启动通信桥"""
        self.running = True
        try:
            # 1. 创建监听socket
            self.sock_listen = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock_listen.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock_listen.bind(("0.0.0.0", UNITY_HEARTBEAT_PORT))
            self.sock_listen.settimeout(0.5)

            # 2. 创建专用发送socket (无timeout, 独立端口)
            self.sock_send = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.sock_send.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            self.sock_send.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            # 绑定到本机局域网IP，确保单播/广播都从该网卡发出
            self.sock_send.bind(("0.0.0.0", 0))
            # Windows上需要显式设置发送缓冲区大小
            self.sock_send.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)

            # 3. 启动监听线程
            self.listen_thread = threading.Thread(target=self._listen_loop, daemon=True, name="Bridge-Listen")
            self.listen_thread.start()

            # 4. 启动发送线程
            self.send_thread = threading.Thread(target=self._send_loop, daemon=True, name="Bridge-Send")
            self.send_thread.start()

            # 5. 启动广播线程 (修复: 原本忘记启动该线程, 导致Unity一直无法自动发现)
            self.broadcast_thread = threading.Thread(target=self._broadcast_loop, daemon=True, name="Bridge-Broadcast")
            self.broadcast_thread.start()

            self.log_message.emit(f"通信桥已启动: 心跳端口 {UNITY_HEARTBEAT_PORT} | 发送端口已就绪")
        except Exception as e:
            self.log_message.emit(f"通信桥启动失败: {e}")

    def stop(self):
        self.running = False
        # 清空发送队列, 避免线程阻塞
        while not self.send_queue.empty():
            try:
                self.send_queue.get_nowait()
            except queue.Empty:
                break
        # 放入一个结束标记
        try:
            self.send_queue.put(None, block=False)
        except queue.Full:
            pass

        for sock in (self.sock_listen, self.sock_send):
            if sock:
                try:
                    sock.close()
                except:
                    pass
        self.sock_listen = None
        self.sock_send = None
    
    def _broadcast_loop(self):
        """持续广播发现包，让Unity启动后能自动发现PC (无论谁先启动)"""
        discovery_msg = {"type": "discovery", "timestamp": time.time()}
        payload = self._pack_json(discovery_msg)
        broadcast_addr = ('<broadcast>', UNITY_CMD_PORT)
        loopback_addr = ('127.0.0.1', UNITY_CMD_PORT)
        while self.running:
            try:
                if self.sock_send:
                    self.sock_send.sendto(payload, broadcast_addr)
                    self.sock_send.sendto(payload, loopback_addr)  # 同机运行时通过127.0.0.1穿透
            except Exception:
                pass
            time.sleep(1.0)  # 每秒广播一次

    def _next_seq(self) -> int:
        with self._seq_lock:
            self._seq_counter += 1
            return self._seq_counter

    def _listen_loop(self):
        """心跳监听循环 (独立线程)"""
        while self.running and self.sock_listen:
            try:
                data, addr = self.sock_listen.recvfrom(1024)
                try:
                    msg = json.loads(data.decode('utf-8'))
                except Exception as e:
                    # 避免默默忽略解析错误
                    self.log_message.emit(f"从 {addr} 收到异常数据格式: {e}")
                    continue

                if msg.get("type") == "hello":
                    client_id = msg.get("client_id", addr[0])
                    with self.lock:
                        is_new = client_id not in self.clients
                        self.clients[client_id] = {"ip": addr[0], "last_seen": time.time()}
                        if is_new:
                            self.log_message.emit(f"Unity客户端接入: {addr[0]} (id={client_id[:8]}...)")
                    self.unity_status_changed.emit(len(self.clients), "在线")
            except socket.timeout:
                pass
            except Exception as e:
                # 把网络层的异常抛出来看看
                # self.log_message.emit(f"监听循环异常: {e}") # 屏蔽大量的网络报错，但保留异常捕获结构
                pass

            # 超时清理 (每0.5秒至少执行一次)
            with self.lock:
                now = time.time()
                timeout_ids = [cid for cid, info in self.clients.items() if now - info["last_seen"] > 10.0]
                for cid in timeout_ids:
                    ip = self.clients[cid]["ip"]
                    del self.clients[cid]
                    self.log_message.emit(f"Unity客户端断开: {ip}")
                if timeout_ids:
                    self.unity_status_changed.emit(len(self.clients), "在线" if self.clients else "离线")

    def _send_loop(self):
        """发送工作线程: 从队列取出消息并实际发送"""
        while self.running:
            try:
                item = self.send_queue.get(timeout=0.1)
                if item is None:  # 结束标记
                    break
                addr, payload_bytes, desc = item
                if self.sock_send:
                    try:
                        self.sock_send.sendto(payload_bytes, addr)
                        # Windows下尝试flush (虽然UDP没有真正的flush, 但小包会立即发出)
                    except Exception as e:
                        self.log_message.emit(f"发送失败 [{desc}]: {e}")
                self.send_queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                self.log_message.emit(f"发送线程异常: {e}")

    # ---- 对外API: 所有发送都是异步(入队), 不阻塞主线程 ----

    def _enqueue(self, addr, payload_bytes: bytes, desc: str):
        """将发送任务放入队列 (主线程调用, 非阻塞)"""
        try:
            self.send_queue.put((addr, payload_bytes, desc), block=False)
        except queue.Full:
            self.log_message.emit(f"发送队列满, 丢弃: {desc}")

    def _pack_json(self, msg_dict: dict) -> bytes:
        """JSON序列化, 不带换行符(节省带宽)"""
        return json.dumps(msg_dict, separators=(',', ':')).encode('utf-8')

    def send_config_to_all(self, target_configs: List[dict]):
        """向所有Unity客户端发送频率配置"""
        targets = [{"label": cfg["label"], "freq": cfg["freq"], "phase": cfg["phase"]} for cfg in target_configs]
        msg = {"type": "config", "cooldown": 3.0, "targets": targets}
        payload = self._pack_json(msg)

        with self.lock:
            clients_copy = list(self.clients.values())

        for client_info in clients_copy:
            client_addr = (client_info["ip"], UNITY_CMD_PORT)
            self._enqueue(client_addr, payload, f"config->{client_info['ip']}")
        
        # 【新增】同时广播，确保未注册的Unity也能收到
        self._enqueue(('<broadcast>', UNITY_CMD_PORT), payload, "config->broadcast")

        self.log_message.emit(f"→ Unity Config 已发送 (freqs={[t['freq'] for t in targets]}, clients={len(clients_copy)})")

    def send_experiment_command(self, action: str, target_idx: int = -1, duration: float = 0.0):
        """发送实验阶段控制指令给Unity (异步)"""
        if not self.sock_send:
            return
        label = DEFAULT_TARGET_CONFIGS[target_idx]["label"] if 0 <= target_idx < len(DEFAULT_TARGET_CONFIGS) else ""
        msg = {
            "type": "experiment_control",
            "action": action,
            "target_idx": target_idx,
            "label": label,
            "duration": duration,
            "seq": self._next_seq()
        }
        payload = self._pack_json(msg)

        with self.lock:
            clients_copy = list(self.clients.values())

        for client_info in clients_copy:
            client_addr = (client_info["ip"], UNITY_CMD_PORT)
            self._enqueue(client_addr, payload, f"exp/{action}->{client_info['ip']}")
        
        # 【新增】同时广播，确保未注册的Unity也能收到
        self._enqueue(('<broadcast>', UNITY_CMD_PORT), payload, f"exp/{action}->broadcast")

        status = f"clients={len(clients_copy)}" if clients_copy else "无客户端"
        self.log_message.emit(f"→ Unity: {action} {label} ({status})")

    def send_feedback_command(self, action: str):
        """发送兼容BCIClient的command消息 (异步)"""
        if not self.sock_send:
            return
        msg = {"type": "command", "action": action, "confidence": 0.9, "seq": self._next_seq()}
        payload = self._pack_json(msg)

        with self.lock:
            clients_copy = list(self.clients.values())

        for client_info in clients_copy:
            client_addr = (client_info["ip"], UNITY_CMD_PORT)
            self._enqueue(client_addr, payload, f"feedback/{action}->{client_info['ip']}")
        
        # 【新增】同时广播，确保未注册的Unity也能收到
        self._enqueue(('<broadcast>', UNITY_CMD_PORT), payload, f"feedback/{action}->broadcast")
        
        self.log_message.emit(f"→ Unity Feedback: {action}")

    def send_robot_command(self, action: str, speed: float = 0.0):
        """
        发送机器人控制指令 (UDP广播 + 本机单播双保险)
        发送给: 127.0.0.1 (本地回环) + 255.255.255.255 (全网广播)
        """
        if not self.sock_send:
            return
        msg = {
            "type": "robot",
            "action": action,
            "speed": speed,
            "timestamp": time.time(),
            "seq": self._next_seq()
        }
        payload = self._pack_json(msg)

        # 双保险发送: 本地回环 + 全网广播
        # 1. 本机回环
        self._enqueue(("127.0.0.1", ROBOT_PORT), payload, f"robot/{action}->127.0.0.1")

        # 2. 目标设备单播 (192.168.1.20 为机器人/网络调试助手固定IP)
        # self._enqueue(("192.168.1.20", ROBOT_PORT), payload, f"robot/{action}->192.168.1.20")

        # 3. 全网广播
        self._enqueue(('<broadcast>', ROBOT_PORT), payload, f"robot/{action}->broadcast")

        # 3. 已知的Unity客户端也发一份 (防止广播被防火墙拦截)
        with self.lock:
            clients_copy = list(self.clients.keys())
        for client_addr in clients_copy:
            # Unity客户端的IP, 但改用ROBOT_PORT
            robot_addr = (client_addr[0], ROBOT_PORT)
            self._enqueue(robot_addr, payload, f"robot/{action}->{client_addr[0]}")

        self.log_message.emit(f"→ Robot[{ROBOT_PORT}]: {action} (seq={msg['seq']}, speed={speed})")

    def get_client_count(self) -> int:
        with self.lock:
            return len(self.clients)

    def get_last_seq(self) -> int:
        with self._seq_lock:
            return self._seq_counter


# ================= 主页面 Widget =================
class Page13Widget(QWidget):
    """
    Page 13: AR-机器人落地实验采集系统
    Unity只负责被动显示，数据采集由本上位机完成
    """
    # 对外信号 (与DataManager通信)
    request_record = pyqtSignal(bool, dict)
    send_marker = pyqtSignal(str, dict)
    update_context = pyqtSignal(dict)

    def __init__(self, parent=None, udp_receiver=None, imu_receiver=None):
        super().__init__(parent)
        self.udp_receiver = udp_receiver
        self.imu_receiver = imu_receiver

        # 实验状态
        self.phase = "IDLE"  # IDLE / READY / CUE / STIM / REST / FINISHED
        self.current_trial = 0
        self.total_trials = 0
        self.trial_sequence: List[int] = []  # 目标索引序列 [0,2,1,3,...]
        self.is_experiment_running = False

        # 计时器
        self.cue_timer = QTimer(self)
        self.cue_timer.timeout.connect(self._on_cue_end)
        self.stim_timer = QTimer(self)
        self.stim_timer.timeout.connect(self._on_stim_end)
        # rest_timer 保留但不再使用自动REST流程（stim结束后直接进入READY等待手动触发）
        self.rest_timer = QTimer(self)

        # 注意: 机器人通过平板App手动控制，上位机只负责视觉同步与标记

        # 通信桥
        self.bridge = UnityRobotBridge()
        self.bridge.unity_status_changed.connect(self._on_unity_status_changed)
        self.bridge.log_message.connect(self._log)

        # 波形显示
        self.plots: Dict[int, OptimizedChannelPlot] = {}      # EEG波形
        self.imu_plots: Dict[int, OptimizedChannelPlot] = {}  # IMU波形
        self._imu_labels = ["AccX", "AccY", "AccZ", "GyrX", "GyrY", "GyrZ", "GntX", "GntY", "GntZ"]

        self._setup_ui()
        self._connect_data_stream()
        self._connect_imu_stream()
        # 移除 __init__ 中的自启动，改为在 showEvent 中启动，避免与其他页面（如page12）端口冲突
        # self.bridge.start()

    def showEvent(self, event):
        """当页面显示时自动启动通信桥"""
        super().showEvent(event)
        if not self.bridge.running:
            self.bridge.start()
            self._log("页面已显示，自动启动通信桥")

    def hideEvent(self, event):
        """当页面隐藏时自动停止通信桥"""
        super().hideEvent(event)
        if self.bridge.running:
            self.bridge.stop()
            self._log("页面已隐藏，自动停止通信桥")

    # ================= UI 构建 =================
    def _setup_ui(self):
        """重写UI布局: EEG波形为主, 日志次之, 控制面板紧凑化"""
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(4)

        # === 主水平分割: 左(EEG+日志) | 右(控制面板) ===
        h_splitter = QSplitter(Qt.Orientation.Horizontal)

        # ---- 左侧: 垂直分割 EEG波形(上) + 系统日志(下) ----
        left_panel = QWidget()
        left_vlayout = QVBoxLayout(left_panel)
        left_vlayout.setContentsMargins(0, 0, 0, 0)
        left_vlayout.setSpacing(4)

        v_splitter = QSplitter(Qt.Orientation.Vertical)

        # 1. 实时波形 (EEG + IMU Tab切换)
        self.tab_widget = QtWidgets.QTabWidget()
        self.tab_widget.setStyleSheet("QTabWidget::pane { border: 1px solid #E5E5EA; border-radius: 4px; } QTabBar::tab { font-size: 11px; font-weight: 600; padding: 4px 12px; } QTabBar::tab:selected { background: #1A1A1A; color: #FFFFFF; }")

        # --- EEG Tab ---
        eeg_tab = QWidget()
        eeg_layout = QVBoxLayout(eeg_tab)
        eeg_layout.setContentsMargins(2, 2, 2, 2)
        eeg_layout.setSpacing(2)
        wave_group = QGroupBox("")
        wave_group.setStyleSheet("QGroupBox { border: none; margin-top: 0px; padding-top: 0px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        wave_grid = QGridLayout()
        wave_grid.setContentsMargins(2, 2, 2, 2)
        wave_grid.setSpacing(2)
        for i in range(6):
            plot = OptimizedChannelPlot(i)
            plot.setMinimumHeight(80)
            self.plots[i] = plot
            wave_grid.addWidget(plot, i // 3, i % 3)
        wave_group.setLayout(wave_grid)
        eeg_layout.addWidget(wave_group)
        self.tab_widget.addTab(eeg_tab, "EEG")

        # --- IMU Tab ---
        imu_tab = QWidget()
        imu_layout = QVBoxLayout(imu_tab)
        imu_layout.setContentsMargins(2, 2, 2, 2)
        imu_layout.setSpacing(2)
        imu_group = QGroupBox("")
        imu_group.setStyleSheet("QGroupBox { border: none; margin-top: 0px; padding-top: 0px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        imu_grid = QGridLayout()
        imu_grid.setContentsMargins(2, 2, 2, 2)
        imu_grid.setSpacing(2)
        for i in range(9):
            plot = OptimizedChannelPlot(i)
            plot.title_label.setText(self._imu_labels[i])
            plot.setMinimumHeight(60)
            match i:
                case 0 | 2:
                    plot.plot_widget.setYRange(-5.0, 5.0)
                case 1:
                    plot.plot_widget.setYRange(4.0, 14.0)
                case 3 | 4 | 5:
                    plot.plot_widget.setYRange(-5.0, 5.0)
                case 6:
                    plot.plot_widget.setYRange(-200.0, 0) 
                case 7:
                    plot.plot_widget.setYRange(0, 200.0) 
                case 8:
                    plot.plot_widget.setYRange(-100.0, 100.0)
            self.imu_plots[i] = plot
            imu_grid.addWidget(plot, i // 3, i % 3)
        imu_group.setLayout(imu_grid)
        imu_layout.addWidget(imu_group)
        self.tab_widget.addTab(imu_tab, "IMU")

        v_splitter.addWidget(self.tab_widget)

        # 2. 系统日志
        log_group = QGroupBox("系统日志")
        log_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        log_layout = QVBoxLayout()
        log_layout.setContentsMargins(2, 2, 2, 2)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMinimumHeight(100)
        log_layout.addWidget(self.log_text)
        log_group.setLayout(log_layout)
        v_splitter.addWidget(log_group)

        v_splitter.setStretchFactor(0, 3)
        v_splitter.setStretchFactor(1, 1)
        v_splitter.setSizes([500, 150])
        left_vlayout.addWidget(v_splitter)
        h_splitter.addWidget(left_panel)

        # ---- 右侧: 控制面板 (用ScrollArea包裹, 紧凑排列) ----
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(4, 4, 4, 4)
        right_layout.setSpacing(6)

        # ===== 1. 实验状态 (紧凑) =====
        status_group = QGroupBox("实验状态")
        status_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        status_vlayout = QVBoxLayout()
        status_vlayout.setContentsMargins(4, 4, 4, 4)
        status_vlayout.setSpacing(3)

        self.status_trial = QLabel("Trial: -- / --")
        self.status_trial.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_trial.setStyleSheet(
            "font-size:13px;font-weight:600;padding:4px;background:#F2F2F7;border-radius:4px;color:#1A1A1A;"
        )
        status_vlayout.addWidget(self.status_trial)

        self.status_phase = QLabel("Phase: IDLE")
        self.status_phase.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_phase.setStyleSheet(
            "font-size:16px;font-weight:600;padding:6px;background:#F2F2F7;"
            "border:1px solid #C7C7CC;border-radius:4px;color:#1A1A1A;"
        )
        status_vlayout.addWidget(self.status_phase)

        self.status_robot_cue = QLabel("")
        self.status_robot_cue.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_robot_cue.setStyleSheet(
            "font-size:11px;font-weight:600;padding:4px;"
            "background:#FFF3CD;border:1px solid #FFC107;border-radius:4px;color:#856404;"
        )
        self.status_robot_cue.setVisible(False)
        status_vlayout.addWidget(self.status_robot_cue)

        self.status_target = QLabel("目标: --")
        self.status_target.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_target.setStyleSheet(
            "font-size:11px;padding:3px;background:#F2F2F7;border-radius:3px;color:#1A1A1A;"
        )
        status_vlayout.addWidget(self.status_target)

        self.status_freq = QLabel("频率: -- Hz | 相位: --")
        self.status_freq.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_freq.setStyleSheet(
            "font-size:10px;padding:3px;background:#F2F2F7;border-radius:3px;color:#6E6E73;"
        )
        status_vlayout.addWidget(self.status_freq)

        status_group.setLayout(status_vlayout)
        right_layout.addWidget(status_group)

        # ===== 2. 手动控制 (紧凑按钮) =====
        ctrl_group = QGroupBox("手动控制")
        ctrl_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        ctrl_layout = QVBoxLayout()
        ctrl_layout.setContentsMargins(4, 4, 4, 4)
        ctrl_layout.setSpacing(4)

        self.btn_start_exp = QPushButton("▶ 开始实验")
        self.btn_start_exp.setMinimumHeight(30)
        self.btn_start_exp.setStyleSheet(
            "background:#1A1A1A;color:#FFFFFF;font-weight:600;font-size:12px;padding:6px;border-radius:4px;"
        )
        self.btn_start_exp.clicked.connect(self._start_experiment)
        ctrl_layout.addWidget(self.btn_start_exp)

        self.btn_start_trial = QPushButton("▶ 开始下一个Trial")
        self.btn_start_trial.setMinimumHeight(34)
        self.btn_start_trial.setStyleSheet(
            "background:#1A1A1A;color:#FFFFFF;font-weight:600;font-size:13px;padding:6px;border-radius:4px;"
        )
        self.btn_start_trial.clicked.connect(self._start_next_trial)
        self.btn_start_trial.setEnabled(False)
        ctrl_layout.addWidget(self.btn_start_trial)

        self.btn_stop_exp = QPushButton("⏹ 停止实验")
        self.btn_stop_exp.setMinimumHeight(30)
        self.btn_stop_exp.setStyleSheet(
            "background:#3A3A3C;color:#FFFFFF;font-weight:600;font-size:12px;padding:6px;border-radius:4px;"
        )
        self.btn_stop_exp.clicked.connect(self._stop_experiment)
        self.btn_stop_exp.setEnabled(False)
        ctrl_layout.addWidget(self.btn_stop_exp)

        robot_layout = QHBoxLayout()
        robot_layout.setSpacing(4)
        self.btn_robot_start = QPushButton("🤖 启动")
        self.btn_robot_start.setStyleSheet(
            "background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;"
        )
        self.btn_robot_start.clicked.connect(lambda: self.bridge.send_robot_command("start", 0.5))
        robot_layout.addWidget(self.btn_robot_start)

        self.btn_robot_stop = QPushButton("🛑 停止")
        self.btn_robot_stop.setStyleSheet(
            "background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;"
        )
        self.btn_robot_stop.clicked.connect(lambda: self.bridge.send_robot_command("stop"))
        robot_layout.addWidget(self.btn_robot_stop)
        ctrl_layout.addLayout(robot_layout)

        ctrl_group.setLayout(ctrl_layout)
        right_layout.addWidget(ctrl_group)

        # ===== 3. 连接状态 (紧凑 2x2 网格) =====
        conn_group = QGroupBox("连接状态")
        conn_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        conn_grid = QGridLayout()
        conn_grid.setContentsMargins(4, 4, 4, 4)
        conn_grid.setSpacing(3)

        self.eeg_status = QLabel("● EEG 等待数据...")
        self.eeg_status.setStyleSheet("color:#C7C7CC;font-size:10px;font-weight:600;")
        conn_grid.addWidget(QLabel("EEG:"), 0, 0)
        conn_grid.addWidget(self.eeg_status, 0, 1)

        self.unity_status = QLabel("○ Unity 离线")
        self.unity_status.setStyleSheet("color:#C7C7CC;font-size:10px;font-weight:600;")
        conn_grid.addWidget(QLabel("AR:"), 1, 0)
        conn_grid.addWidget(self.unity_status, 1, 1)

        self.robot_status = QLabel("○ 机器人 模拟")
        self.robot_status.setStyleSheet("color:#C7C7CC;font-size:10px;font-weight:600;")
        conn_grid.addWidget(QLabel("Robot:"), 2, 0)
        conn_grid.addWidget(self.robot_status, 2, 1)

        self.net_queue_status = QLabel("队列: 0")
        self.net_queue_status.setStyleSheet("color:#6E6E73;font-size:10px;")
        conn_grid.addWidget(QLabel("NetBuf:"), 3, 0)
        conn_grid.addWidget(self.net_queue_status, 3, 1)

        self.net_seq_status = QLabel("Seq: --")
        self.net_seq_status.setStyleSheet("color:#6E6E73;font-size:10px;")
        conn_grid.addWidget(QLabel("Seq:"), 4, 0)
        conn_grid.addWidget(self.net_seq_status, 4, 1)

        conn_group.setLayout(conn_grid)
        right_layout.addWidget(conn_group)

        # ===== 4. 网络调试 (紧凑) =====
        debug_group = QGroupBox("网络调试")
        debug_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        debug_layout = QVBoxLayout()
        debug_layout.setContentsMargins(4, 4, 4, 4)
        debug_layout.setSpacing(3)

        debug_row1 = QHBoxLayout()
        debug_row1.setSpacing(3)
        self.btn_test_robot_start = QPushButton("Robot Start")
        self.btn_test_robot_start.setStyleSheet("background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;")
        self.btn_test_robot_start.clicked.connect(lambda: self.bridge.send_robot_command("start", 0.5))
        debug_row1.addWidget(self.btn_test_robot_start)

        self.btn_test_robot_stop = QPushButton("Robot Stop")
        self.btn_test_robot_stop.setStyleSheet("background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;")
        self.btn_test_robot_stop.clicked.connect(lambda: self.bridge.send_robot_command("stop"))
        debug_row1.addWidget(self.btn_test_robot_stop)
        debug_layout.addLayout(debug_row1)

        debug_row2 = QHBoxLayout()
        debug_row2.setSpacing(3)
        self.btn_test_unity_cue = QPushButton("Unity Cue")
        self.btn_test_unity_cue.setStyleSheet("background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;")
        self.btn_test_unity_cue.clicked.connect(lambda: self.bridge.send_experiment_command("cue", 0, 0.0))
        debug_row2.addWidget(self.btn_test_unity_cue)

        self.btn_test_unity_stim = QPushButton("Unity Stim")
        self.btn_test_unity_stim.setStyleSheet("background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;")
        self.btn_test_unity_stim.clicked.connect(lambda: self.bridge.send_experiment_command("stim", 0, 5.0))
        debug_row2.addWidget(self.btn_test_unity_stim)
        debug_layout.addLayout(debug_row2)

        self.btn_test_burst = QPushButton("🚀 压力测试: 连发10条")
        self.btn_test_burst.setStyleSheet(
            "background:#F2F2F7;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;"
        )
        self.btn_test_burst.clicked.connect(self._test_burst_robot)
        debug_layout.addWidget(self.btn_test_burst)

        debug_group.setLayout(debug_layout)
        right_layout.addWidget(debug_group)

        # ===== 5. 被试信息 (紧凑 1行) =====
        info_group = QGroupBox("被试信息")
        info_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        info_hlayout = QHBoxLayout()
        info_hlayout.setContentsMargins(4, 4, 4, 4)
        info_hlayout.setSpacing(4)

        info_hlayout.addWidget(QLabel("姓名:"))
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("请输入被试姓名")
        self.name_input.setMaximumWidth(120)
        info_hlayout.addWidget(self.name_input)

        self.path_label = QLabel(self._default_storage_path())
        self.path_label.setStyleSheet("background:#F2F2F7;padding:3px;border:1px solid #E5E5EA;border-radius:3px;font-size:10px;color:#1A1A1A;")
        self.path_label.setWordWrap(True)
        info_hlayout.addWidget(self.path_label, 1)

        browse_btn = QPushButton("浏览...")
        browse_btn.setMaximumWidth(50)
        browse_btn.setStyleSheet("background:#FFFFFF;color:#1A1A1A;font-weight:500;font-size:10px;padding:4px;border:1px solid #E5E5EA;border-radius:4px;")
        browse_btn.clicked.connect(self._browse_path)
        info_hlayout.addWidget(browse_btn)

        info_group.setLayout(info_hlayout)
        right_layout.addWidget(info_group)

        # ===== 6. 实验参数 (紧凑 1行) =====
        param_group = QGroupBox("实验参数 (秒)")
        param_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        param_hlayout = QHBoxLayout()
        param_hlayout.setContentsMargins(4, 4, 4, 4)
        param_hlayout.setSpacing(6)

        self.cue_spin = QDoubleSpinBox()
        self.cue_spin.setRange(0.5, 10.0)
        self.cue_spin.setDecimals(1)
        self.cue_spin.setSingleStep(0.5)
        self.cue_spin.setValue(DEFAULT_CUE_DURATION)
        self.cue_spin.setSuffix("s")
        self.cue_spin.setMaximumWidth(70)
        param_hlayout.addWidget(QLabel("Cue:"))
        param_hlayout.addWidget(self.cue_spin)

        self.stim_spin = QDoubleSpinBox()
        self.stim_spin.setRange(1.0, 20.0)
        self.stim_spin.setDecimals(1)
        self.stim_spin.setSingleStep(0.5)
        self.stim_spin.setValue(DEFAULT_STIM_DURATION)
        self.stim_spin.setSuffix("s")
        self.stim_spin.setMaximumWidth(70)
        param_hlayout.addWidget(QLabel("Stim:"))
        param_hlayout.addWidget(self.stim_spin)

        self.rest_spin = QDoubleSpinBox()
        self.rest_spin.setRange(0.5, 10.0)
        self.rest_spin.setDecimals(1)
        self.rest_spin.setSingleStep(0.5)
        self.rest_spin.setValue(DEFAULT_REST_DURATION)
        self.rest_spin.setSuffix("s")
        self.rest_spin.setMaximumWidth(70)
        param_hlayout.addWidget(QLabel("Rest:"))
        param_hlayout.addWidget(self.rest_spin)

        self.robot_delay_spin = QDoubleSpinBox()
        self.robot_delay_spin.setRange(0.0, 5.0)
        self.robot_delay_spin.setDecimals(1)
        self.robot_delay_spin.setSingleStep(0.1)
        self.robot_delay_spin.setValue(DEFAULT_ROBOT_DELAY)
        self.robot_delay_spin.setSuffix("s")
        self.robot_delay_spin.setMaximumWidth(70)
        self.robot_delay_spin.setToolTip("机器人从接收指令到实际运动的延迟")
        param_hlayout.addWidget(QLabel("机器人延迟:"))
        param_hlayout.addWidget(self.robot_delay_spin)

        param_hlayout.addStretch(1)
        param_group.setLayout(param_hlayout)

        # CUE时长必须 >= 机器人延迟，确保Stim开始时机器人已在移动
        self.cue_spin.setMinimum(self.robot_delay_spin.value())
        self.robot_delay_spin.valueChanged.connect(self._on_robot_delay_changed)
        right_layout.addWidget(param_group)

        # ===== 7. 目标配置 (紧凑表格) =====
        target_group = QGroupBox("目标配置")
        target_group.setStyleSheet("QGroupBox { border: 1px solid #E5E5EA; border-radius: 4px; margin-top: 8px; padding-top: 4px; } QGroupBox::title { font-size: 11px; font-weight: 600; color: #1A1A1A; subcontrol-origin: margin; left: 6px; padding: 0 4px; }")
        target_layout = QVBoxLayout()
        target_layout.setContentsMargins(4, 4, 4, 4)
        target_layout.setSpacing(3)

        self.target_table = QTableWidget()
        self.target_table.setColumnCount(4)
        self.target_table.setHorizontalHeaderLabels(["目标", "频率", "相位", "Trial"])
        self.target_table.horizontalHeader().setStretchLastSection(True)
        self.target_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.target_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.target_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.target_table.setMaximumHeight(140)
        self.target_table.setStyleSheet("QTableWidget { font-size: 10px; border: 1px solid #E5E5EA; gridline-color: #E5E5EA; } QTableWidget::item { padding: 2px; } QHeaderView::section { background: #F2F2F7; padding: 4px; border: 1px solid #E5E5EA; font-weight: 600; }")
        self.target_table.verticalHeader().setDefaultSectionSize(22)

        self.target_table.setRowCount(len(DEFAULT_TARGET_CONFIGS))
        self.target_freq_spins: List[QDoubleSpinBox] = []
        self.target_phase_spins: List[QDoubleSpinBox] = []
        self.target_trial_spins: List[QSpinBox] = []

        for i, cfg in enumerate(DEFAULT_TARGET_CONFIGS):
            item = QTableWidgetItem(cfg["label"])
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.target_table.setItem(i, 0, item)

            freq_spin = QDoubleSpinBox()
            freq_spin.setRange(0.1, 100.0)
            freq_spin.setDecimals(1)
            freq_spin.setSingleStep(0.5)
            freq_spin.setValue(cfg["freq"])
            freq_spin.valueChanged.connect(self._update_total)
            self.target_table.setCellWidget(i, 1, freq_spin)
            self.target_freq_spins.append(freq_spin)

            phase_spin = QDoubleSpinBox()
            phase_spin.setRange(0.0, 1.0)
            phase_spin.setDecimals(2)
            phase_spin.setSingleStep(0.05)
            phase_spin.setValue(cfg["phase"])
            self.target_table.setCellWidget(i, 2, phase_spin)
            self.target_phase_spins.append(phase_spin)

            trial_spin = QSpinBox()
            trial_spin.setRange(0, 50)
            trial_spin.setValue(cfg["trials"])
            trial_spin.valueChanged.connect(self._update_total)
            self.target_table.setCellWidget(i, 3, trial_spin)
            self.target_trial_spins.append(trial_spin)

        target_layout.addWidget(self.target_table)

        self.total_label = QLabel("总计: 80 trials")
        self.total_label.setStyleSheet("font-weight:600;color:#1A1A1A;font-size:10px;padding:3px;")
        target_layout.addWidget(self.total_label)

        send_cfg_btn = QPushButton("📡 发送频率配置")
        send_cfg_btn.setStyleSheet(
            "background:#1A1A1A;color:#FFFFFF;font-weight:600;font-size:11px;padding:6px;border-radius:4px;"
        )
        send_cfg_btn.clicked.connect(self._send_target_config_to_unity)
        target_layout.addWidget(send_cfg_btn)

        target_group.setLayout(target_layout)
        right_layout.addWidget(target_group)

        right_layout.addStretch(0)
        scroll.setWidget(right_widget)
        h_splitter.addWidget(scroll)

        # 设置主分割比例: 左70% | 右30%
        h_splitter.setStretchFactor(0, 7)
        h_splitter.setStretchFactor(1, 3)
        h_splitter.setSizes([900, 400])

        main_layout.addWidget(h_splitter)

        # EEG连接状态监控定时器
        self.eeg_check_timer = QTimer(self)
        self.eeg_check_timer.timeout.connect(self._check_eeg_status)
        self.eeg_check_timer.start(1000)
        self._last_packet_time = 0.0

        # 网络发送队列监控定时器
        self.net_check_timer = QTimer(self)
        self.net_check_timer.timeout.connect(self._check_net_status)
        self.net_check_timer.start(200)


    # ================= 数据流连接 =================
    def _connect_data_stream(self):
        if self.udp_receiver:
            self._log("EEG数据流就绪 (页面激活时自动连接)")
        else:
            self._log("警告: 未提供udp_receiver，无法接收EEG数据")

    def _connect_imu_stream(self):
        if self.imu_receiver:
            self._log("IMU数据流就绪 (页面激活时自动连接)")
        else:
            self._log("警告: 未提供imu_receiver，无法接收IMU数据")

    def connect_data_signals(self):
        """连接数据信号 (由 main.py 在页面切换时调用)"""
        if self.udp_receiver:
            self.udp_receiver.data_received.connect(self._on_eeg_packet)
        if self.imu_receiver:
            self.imu_receiver.imu_data_received.connect(self._on_imu_packet)

    def disconnect_data_signals(self):
        """断开数据信号 (由 main.py 在页面切换时调用)"""
        if self.udp_receiver:
            try: self.udp_receiver.data_received.disconnect(self._on_eeg_packet)
            except TypeError: pass
        if self.imu_receiver:
            try: self.imu_receiver.imu_data_received.disconnect(self._on_imu_packet)
            except TypeError: pass

    def _on_eeg_packet(self, packet):
        """处理EEG数据包"""
        self._last_packet_time = time.time()
        ch = packet.channel
        if ch in self.plots:
            base_ts = packet.hardware_timestamp if packet.hardware_timestamp > 0 else time.time()
            n = len(packet.data)
            interval = 0.001
            start_ts = base_ts - (n - 1) * interval
            timestamps = [start_ts + i * interval for i in range(n)]
            self.plots[ch].add_batch(timestamps, packet.data)

    def _on_imu_packet(self, packets: list):
        """处理IMU数据包列表，显示到IMU波形组件

        packets: List[Dict]，每个Dict包含:
            unity_ts(float), hw_ts(int), acc[3], gyr[3], gnt[3], mark, seq
        """
        if not packets:
            return

        # IMU数据映射到9个显示通道:
        # 0=AccX, 1=AccY, 2=AccZ, 3=GyrX, 4=GyrY, 5=GyrZ, 6=GntX, 7=GntY, 8=GntZ
        imu_data = {i: ([], []) for i in range(9)}  # {ch: (timestamps, values)}

        for pkt in packets:
            ts = pkt.get('system_ts', pkt.get('unity_ts', time.time()))
            acc = pkt.get('acc', [0, 0, 0])
            gyr = pkt.get('gyr', [0, 0, 0])
            gnt = pkt.get('gnt', [0, 0, 0])

            imu_data[0][0].append(ts);  imu_data[0][1].append(acc[0])
            imu_data[1][0].append(ts);  imu_data[1][1].append(acc[1])
            imu_data[2][0].append(ts);  imu_data[2][1].append(acc[2])
            imu_data[3][0].append(ts);  imu_data[3][1].append(gyr[0])
            imu_data[4][0].append(ts);  imu_data[4][1].append(gyr[1])
            imu_data[5][0].append(ts);  imu_data[5][1].append(gyr[2])
            imu_data[6][0].append(ts);  imu_data[6][1].append(gnt[0])
            imu_data[7][0].append(ts);  imu_data[7][1].append(gnt[1])
            imu_data[8][0].append(ts);  imu_data[8][1].append(gnt[2])

        for ch in range(9):
            if ch in self.imu_plots and imu_data[ch][0]:
                self.imu_plots[ch].add_batch(imu_data[ch][0], imu_data[ch][1])

    def _check_eeg_status(self):
        """检查EEG连接状态"""
        elapsed = time.time() - self._last_packet_time
        if self._last_packet_time > 0 and elapsed < 3.0:
            self.eeg_status.setText(f"● EEG 在线 (延迟 {elapsed:.2f}s)")
            self.eeg_status.setStyleSheet("color:#1A1A1A;font-weight:600;")
        elif self._last_packet_time > 0:
            self.eeg_status.setText(f"○ EEG 断连 ({elapsed:.1f}s 无数据)")
            self.eeg_status.setStyleSheet("color:#C7C7CC;font-weight:600;")
        else:
            self.eeg_status.setText("○ EEG 等待数据...")
            self.eeg_status.setStyleSheet("color:#C7C7CC;font-weight:600;")

    # ================= Unity/机器人状态回调 =================
    def _on_unity_status_changed(self, count, status):
        if count > 0:
            self.unity_status.setText(f"● Unity 在线 ({count} clients)")
            self.unity_status.setStyleSheet("color:#1A1A1A;font-weight:600;")
        else:
            self.unity_status.setText("○ Unity 离线")
            self.unity_status.setStyleSheet("color:#C7C7CC;font-weight:600;")

    def _check_net_status(self):
        """更新网络发送队列状态 (200ms周期)"""
        qsize = self.bridge.send_queue.qsize()
        color = "#1A1A1A" if qsize < 5 else ("#48484A" if qsize < 20 else "#1A1A1A")
        weight = "400" if qsize < 20 else "600"
        self.net_queue_status.setText(f"发送队列: {qsize}")
        self.net_queue_status.setStyleSheet(f"color:{color};font-size:11px;font-weight:{weight};")
        self.net_seq_status.setText(f"最后Seq: {self.bridge.get_last_seq()}")

    def _test_burst_robot(self):
        """压力测试: 快速连续发送10条robot指令, 验证是否全部收到"""
        self._log("[压力测试] 开始连发10条 Robot start/stop...")
        for i in range(5):
            self.bridge.send_robot_command("start", 0.5)
            self.bridge.send_robot_command("stop")
        self._log("[压力测试] 10条指令已入队, 观察网络调试助手是否全部收到")

    # ================= 配置管理 =================
    def _get_target_configs(self) -> List[dict]:
        """读取当前UI中的目标配置"""
        configs = []
        for i in range(len(DEFAULT_TARGET_CONFIGS)):
            configs.append({
                "label": DEFAULT_TARGET_CONFIGS[i]["label"],
                "freq": self.target_freq_spins[i].value(),
                "phase": self.target_phase_spins[i].value(),
                "trials": self.target_trial_spins[i].value()
            })
        return configs

    def _update_total(self):
        total = sum(spin.value() for spin in self.target_trial_spins)
        self.total_label.setText(f"总计: {total} trials")

    def _send_target_config_to_unity(self):
        """手动发送目标配置到Unity"""
        # 先设置实验控制模式，防止BCIClient自动干预视觉
        self.bridge.send_experiment_command("init", -1, 0.0)
        configs = self._get_target_configs()
        self.bridge.send_config_to_all(configs)
        freqs = [f"{c['label']}:{c['freq']}Hz" for c in configs]
        self._log(f"频率配置已发送到Unity: {', '.join(freqs)}")

    # ================= 实验控制核心 =================
    def _generate_trial_sequence(self):
        """根据目标Trial数生成随机序列"""
        configs = self._get_target_configs()
        seq = []
        for idx, cfg in enumerate(configs):
            seq.extend([idx] * cfg["trials"])
        import random
        random.shuffle(seq)
        self.trial_sequence = seq
        self.total_trials = len(seq)
        self._log(f"Trial序列已生成: {self.total_trials} trials")
        # 打印序列预览 (前20个)
        preview = [configs[i]["label"] for i in seq[:20]]
        self._log(f"序列预览: {preview}{'...' if len(seq) > 20 else ''}")

    def _start_experiment(self):
        """开始整个实验"""
        # 提升Windows定时器精度到1ms (默认~15.6ms)，保证QTimer触发时间准确
        try:
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass

        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "警告", "请输入被试姓名")
            return

        self._generate_trial_sequence()
        if self.total_trials == 0:
            QMessageBox.warning(self, "警告", "请至少配置一个Trial")
            return

        self.current_trial = 0
        self.is_experiment_running = True
        self.phase = "READY"

        # UI状态更新
        self.btn_start_exp.setEnabled(False)
        self.btn_stop_exp.setEnabled(True)
        self.btn_start_trial.setEnabled(True)
        self._update_status_display()

        # 先设置实验控制模式，防止BCIClient自动干预视觉
        self.bridge.send_experiment_command("init", -1, 0.0)
        # 获取配置并发送到Unity
        configs = self._get_target_configs()
        self.bridge.send_config_to_all(configs)

        self.update_context.emit({"phase": "ready", "config": {
            "participant": name,
            "type": "ar_robot_ssvep",
            "params": {
                "cue_duration": self.cue_spin.value(),
                "stim_duration": self.stim_spin.value(),
                "rest_duration": self.rest_spin.value(),
                "trial_sequence": self.trial_sequence,
                "target_configs": configs
            }
        }})

        # 构建按被试分层的保存路径: base_path/姓名/年份_日期_时间/
        base_path = self.path_label.text()
        timestamp_folder = datetime.now().strftime("%Y_%m%d_%H%M%S")
        save_dir = os.path.join(base_path, name, timestamp_folder)
        try:
            os.makedirs(save_dir, exist_ok=True)
        except Exception as e:
            self._log(f"创建目录失败: {e}，回退到基础路径")
            save_dir = base_path

        self._log(f"数据将保存到: {save_dir}")

        # 启动录制
        self.request_record.emit(True, {
            "participant": name,
            "type": "ar_robot_ssvep",
            "page": "Page13",
            "storage_path": save_dir,
            "filename_prefix": name,  # 文件名前缀只用姓名
            "params": {
                "cue_duration": self.cue_spin.value(),
                "stim_duration": self.stim_spin.value(),
                "rest_duration": self.rest_spin.value(),
                "trial_sequence": self.trial_sequence,
                "target_configs": configs
            }
        })

        # Session开始Mark
        self.send_marker.emit("session_start", {
            "participant": name,
            "total_trials": self.total_trials,
            "target_configs": configs
        })

        self._log("=" * 40)
        self._log(f"实验开始 | 被试: {name} | Trials: {self.total_trials}")
        self._log("请点击【开始下一个Trial】或按【空格键】启动第一个Trial")
        self._log("每个Trial开始时，请同步按下平板App的前进键")
        self._log("=" * 40)

    def _start_next_trial(self):
        """开始下一个Trial (一键操作)。

        操作员点击按钮(或按空格)的同时按下平板App前进键，记为T0。
        T0: 发送Cue指令，机器人指令发出(利用cue_duration >= robot_delay保证同步)
        T0 + cue_duration: Cue结束，自动发送Stim指令，SSVEP闪烁开始
        由于 cue_duration >= robot_delay，此时机器人已开始移动，实现移动中采集。
        """
        if not self.is_experiment_running:
            return
        if self.phase != "READY":
            self._log(f"错误: 当前Phase={self.phase}，无法开始新Trial")
            return
        if self.current_trial >= self.total_trials:
            self._finish_experiment()
            return

        target_idx = self.trial_sequence[self.current_trial]
        configs = self._get_target_configs()
        cfg = configs[target_idx]
        freq = cfg["freq"]
        phase = cfg["phase"]
        label = cfg["label"]

        self.phase = "CUE"
        self._update_status_display()

        # 发送Cue指令给Unity (显示目标提示，不闪烁)
        self.bridge.send_experiment_command("cue", target_idx, 0.0)

        # 发送 trial_start / cue 标记 (T0时刻)
        self.send_marker.emit(f"trial_{self.current_trial + 1}_cue", {
            "trial": self.current_trial + 1,
            "target_idx": target_idx,
            "label": label,
            "frequency": freq,
            "phase": phase
        })
        self.update_context.emit({"trial": self.current_trial + 1, "phase": "cue"})

        cue_dur = self.cue_spin.value()
        robot_delay = self.robot_delay_spin.value()
        self._log(f"Trial {self.current_trial + 1}/{self.total_trials} | CUE开始({cue_dur}s) | 目标: {label} ({freq}Hz, φ={phase})")
        self._log(f"  ⚡ 请同步按下平板前进键 | 机器人约 {robot_delay:.1f}s 后开始运动 | CUE结束后STIM自动启动")

        # 禁用Trial按钮直到当前Trial的STIM阶段结束
        self.btn_start_trial.setEnabled(False)

        # 启动Cue计时器
        cue_ms = int(cue_dur * 1000)
        self.cue_timer.start(cue_ms)

    def _on_cue_end(self):
        """Cue结束 → 自动进入Stim阶段。

        由于 cue_duration >= robot_delay，此时机器人已经开始移动或即将移动。
        立即发送Stim指令，使SSVEP闪烁与机器人移动状态重合。
        """
        self.cue_timer.stop()
        if not self.is_experiment_running:
            return

        target_idx = self.trial_sequence[self.current_trial]
        configs = self._get_target_configs()
        cfg = configs[target_idx]
        freq = cfg["freq"]
        label = cfg["label"]
        stim_duration = self.stim_spin.value()
        robot_delay = self.robot_delay_spin.value()

        self.phase = "STIM"
        self._update_status_display()

        # 发送Stim指令给Unity (开始闪烁)
        self.bridge.send_experiment_command("stim", target_idx, stim_duration)

        # 发送Stim标记
        self.send_marker.emit(f"trial_{self.current_trial + 1}_stim", {
            "trial": self.current_trial + 1,
            "target_idx": target_idx,
            "label": label,
            "frequency": freq,
        })
        self.update_context.emit({"trial": self.current_trial + 1, "phase": "stim"})

        # 机器人开始移动的估算标记 (基于 trial_cue + robot_delay)
        self.send_marker.emit(f"trial_{self.current_trial + 1}_robot_start_moving", {
            "trial": self.current_trial + 1,
            "estimated": True,
            "robot_delay": robot_delay,
            "note": "基于操作员同步操作时刻 + robot_delay 估算"
        })

        self._log(f"Trial {self.current_trial + 1} | STIM开始 | SSVEP闪烁({freq}Hz) | 机器人预计已开始运动")

        # 启动Stim计时器
        self.stim_timer.start(int(stim_duration * 1000))

    def _on_stim_end(self):
        """Stim结束 → 发送Rest指令停止闪烁 → 进入READY等待下一个Trial。"""
        self.stim_timer.stop()
        if not self.is_experiment_running:
            return

        trial_num = self.current_trial + 1

        # 发送Stim结束标记
        self.send_marker.emit(f"trial_{trial_num}_stim_end", {
            "trial": trial_num
        })

        # 发送Rest指令给Unity，停止闪烁
        self.bridge.send_experiment_command("rest")

        self.current_trial += 1

        if self.current_trial >= self.total_trials:
            self._finish_experiment()
            return

        self.phase = "READY"
        self._update_status_display()
        self.btn_start_trial.setEnabled(True)
        self.update_context.emit({"trial": self.current_trial + 1, "phase": "ready"})

        self._log(f"Trial {trial_num} 完成。请按平板停止按钮停止机器人，辅助被试回起点/转身")
        self._log(f"  准备好后，请点击【开始下一个Trial】或按【空格键】继续")


    def _finish_experiment(self):
        """完成所有Trial"""
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass

        self.phase = "FINISHED"
        self.is_experiment_running = False
        self._update_status_display()

        self.cue_timer.stop()
        self.stim_timer.stop()
        self.rest_timer.stop()

        self.bridge.send_experiment_command("stop_all")

        self.send_marker.emit("session_end", {
            "total_trials_completed": min(self.current_trial, self.total_trials)
        })

        self.request_record.emit(False, {})

        # 记住本次使用的路径
        self._save_storage_path(self.path_label.text())

        self.btn_start_exp.setEnabled(True)
        self.btn_stop_exp.setEnabled(False)
        self.btn_start_trial.setEnabled(False)

        self._log("=" * 40)
        self._log("实验完成！所有数据已保存。")
        self._log("=" * 40)
        QMessageBox.information(self, "实验完成",
            f"实验已完成！\n共完成 {min(self.current_trial, self.total_trials)} 个Trials。\n数据已保存。")

    def _stop_experiment(self):
        """手动停止实验"""
        try:
            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass

        reply = QMessageBox.question(
            self, "确认停止", "确定要停止实验吗？当前Trial的数据可能不完整。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.is_experiment_running = False
        self.phase = "IDLE"

        self.cue_timer.stop()
        self.stim_timer.stop()
        self.rest_timer.stop()

        self.bridge.send_experiment_command("stop_all")
        self.bridge.send_robot_command("stop")

        self.send_marker.emit("session_aborted", {
            "completed_trials": self.current_trial
        })

        self.request_record.emit(False, {})

        # 记住本次使用的路径
        self._save_storage_path(self.path_label.text())

        self.btn_start_exp.setEnabled(True)
        self.btn_stop_exp.setEnabled(False)
        self.btn_start_trial.setEnabled(False)
        self._update_status_display()

        self._log("实验已手动停止")

    def _update_status_display(self):
        """更新状态显示"""
        phase_colors = {
            "IDLE":     ("#C7C7CC", "#F7F7F8"),
            "READY":    ("#8E8E93", "#F2F2F7"),
            "CUE":      ("#636366", "#E5E5EA"),
            "STIM":     ("#1A1A1A", "#E5E5EA"),
            "REST":     ("#AEAEB2", "#F2F2F7"),
            "FINISHED": ("#48484A", "#F2F2F7"),
        }
        border_color, bg_color = phase_colors.get(self.phase, ("#C7C7CC", "#F7F7F8"))

        self.status_phase.setText(f"Phase: {self.phase}")
        self.status_phase.setStyleSheet(
            f"font-size:22px;font-weight:600;padding:10px;background:{bg_color};"
            f"border:1px solid {border_color};border-radius:6px;color:#1A1A1A;"
        )

        if self.is_experiment_running:
            self.status_trial.setText(f"Trial: {self.current_trial + 1} / {self.total_trials}")
        else:
            self.status_trial.setText("Trial: -- / --")

        # 操作提示
        if self.phase == "CUE":
            self.status_robot_cue.setText("⚡ 请同步按下平板前进键")
            self.status_robot_cue.setStyleSheet(
                "font-size:11px;font-weight:600;padding:4px;"
                "background:#FFF3CD;border:1px solid #FFC107;border-radius:4px;color:#856404;"
            )
            self.status_robot_cue.setVisible(True)
        elif self.phase == "STIM":
            self.status_robot_cue.setText("🏃 SSVEP闪烁 + 机器人运动中")
            self.status_robot_cue.setStyleSheet(
                "font-size:11px;font-weight:600;padding:4px;"
                "background:#D4EDDA;border:1px solid #28A745;border-radius:4px;color:#155724;"
            )
            self.status_robot_cue.setVisible(True)
        elif self.phase == "READY" and self.current_trial > 0:
            self.status_robot_cue.setText("⚠ Trial完成 | 请按平板停止按钮 | 准备好后按空格继续")
            self.status_robot_cue.setStyleSheet(
                "font-size:11px;font-weight:600;padding:4px;"
                "background:#FFF3CD;border:1px solid #FFC107;border-radius:4px;color:#856404;"
            )
            self.status_robot_cue.setVisible(True)
        else:
            self.status_robot_cue.setVisible(False)

        if self.phase in ("CUE", "STIM") and self.current_trial < len(self.trial_sequence):
            idx = self.trial_sequence[self.current_trial]
            configs = self._get_target_configs()
            cfg = configs[idx]
            self.status_target.setText(f"目标: {cfg['label']}")
            self.status_freq.setText(f"频率: {cfg['freq']} Hz | 相位: {cfg['phase']}")
        else:
            self.status_target.setText("目标: --")
            self.status_freq.setText("频率: -- Hz | 相位: --")

    # ================= 工具方法 =================
    def _on_robot_delay_changed(self, value: float):
        """机器人延迟改变时，自动调整cue时长最小值，确保cue >= robot_delay"""
        self.cue_spin.setMinimum(value)
        if self.cue_spin.value() < value:
            self.cue_spin.setValue(value)

    def _log(self, msg: str):
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.append(f"[{timestamp}] {msg}")
        scrollbar = self.log_text.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _default_storage_path(self) -> str:
        try:
            config_file = "config/app_config.json"
            if os.path.exists(config_file):
                with open(config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
                    return config.get('storage', {}).get('data_directory', 'data/experiments')
        except:
            pass
        return 'data/experiments'

    def _browse_path(self):
        directory = QFileDialog.getExistingDirectory(self, "选择数据存储目录", self.path_label.text())
        if directory:
            self.path_label.setText(directory)
            self._save_storage_path(directory)
            self._log(f"保存路径已更新: {directory}")

    def _save_storage_path(self, path: str):
        """将当前路径保存到配置文件，下次启动自动沿用"""
        try:
            config_file = "config/app_config.json"
            config = {}
            if os.path.exists(config_file):
                with open(config_file, 'r', encoding='utf-8') as f:
                    config = json.load(f)
            if 'storage' not in config:
                config['storage'] = {}
            config['storage']['data_directory'] = path
            with open(config_file, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
        except Exception as e:
            self._log(f"保存路径到配置文件失败: {e}")

    # ================= 机器人手动触发标记系统 =================
    def keyPressEvent(self, event):
        """
        空格键 = 开始下一个Trial（当按钮可用时）。

        注意: 当焦点在输入控件(QLineEdit/QSpinBox)上时正常透传按键，
        避免干扰被试姓名、参数输入等操作。
        """
        focus_widget = self.focusWidget()
        if isinstance(focus_widget, (QLineEdit, QSpinBox, QDoubleSpinBox)):
            super().keyPressEvent(event)
            return

        key = event.key()

        if key == Qt.Key.Key_Space:
            if self.btn_start_trial.isEnabled():
                self._start_next_trial()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.bridge.stop()
        self.eeg_check_timer.stop()
        self.net_check_timer.stop()
        event.accept()
