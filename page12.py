import time
import socket
import threading
import queue
import json
import numpy as np
from collections import deque
from scipy.signal import butter, filtfilt

# 尝试导入 sklearn
try:
    from sklearn.cross_decomposition import CCA
    SKLEARN_AVAILABLE = True
except ImportError:
    SKLEARN_AVAILABLE = False
    print("警告: 未检测到 scikit-learn 库，SSVEP 推理功能将不可用。")

from PyQt6 import QtCore, QtWidgets, QtGui
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox, 
    QFormLayout, QDoubleSpinBox, QTextEdit, QGridLayout, QProgressBar
)
from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot, QThread, QObject, QTimer
import pyqtgraph as pg

# ================= 配置常量 =================
UNITY_CMD_PORT = 50500    # 接收 Unity 心跳/注册 (UDP)
UNITY_LISTEN_PORT = 40400 # Unity 监听的端口 (UDP)
ROBOT_PORT = 31001        # 机器人监听的端口 (UDP 广播)

SAMPLING_RATE = 1000      
WINDOW_SECONDS = 2      
STRIDE_SECONDS = 0.2      

# 默认目标频率配置
DEFAULT_TARGET_FREQS = [8.2, 9.2, 10.2, 11.2]
DEFAULT_TARGET_PHASES = [0.0, 0.25, 0.5, 0.75] 
DEFAULT_LABELS = ["Left", "Right", "Forward", "Back"] 

CONFIDENCE_THRESHOLD = 0.55
COOLDOWN_TIME = 3.0         
WARMUP_TIME = 1.0
MAX_SILENCE_TIME = 6.0      # 最长沉默时间(秒)，超过此时间强制发送none指令

# ================= 高性能绘图组件 =================
class OptimizedChannelPlot(QWidget):
    """
    本地定义的高性能绘图组件 (Numpy Ring Buffer 版)
    特性：
    1. 使用预分配 Numpy 数组，避免 list 转换开销。
    2. 使用 np.roll 实现滑动窗口。
    3. 渲染与数据接收解耦 (QTimer)。
    """
    def __init__(self, channel_num, parent=None):
        super().__init__(parent)
        self.channel_num = channel_num
        self.fs = SAMPLING_RATE # 1000Hz
        self.time_window = 5.0  # 显示5秒
        self.buffer_size = int(self.fs * self.time_window) # 5000点
        
        # 预分配 Numpy 缓冲区 (全0初始化)
        # 为了保持绘图连续性，我们始终保持 buffer 是有序的 (旧->新)
        self.data_buffer = np.zeros(self.buffer_size, dtype=np.float32)
        # 时间轴可以是固定的相对时间 (0-5s)，每次 update 只更新 y 轴数据？
        # 不，为了看清波形走势，x轴最好是滚动的绝对时间
        self.time_buffer = np.zeros(self.buffer_size, dtype=np.float64)
        
        # UI 初始化
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        
        # 标题
        self.title_label = QLabel(f"CH {channel_num}")
        self.title_label.setStyleSheet("font-weight: bold; font-size: 10px; color: #555; margin-left: 5px;")
        layout.addWidget(self.title_label)
        
        # 绘图控件
        self.plot_widget = pg.PlotWidget()
        self.plot_widget.setBackground('w')
        self.plot_widget.showGrid(x=True, y=True, alpha=0.3)
        self.plot_widget.setMouseEnabled(x=False, y=False)
        self.plot_widget.setMenuEnabled(False)
        self.plot_widget.hideButtons()
        
        # 性能优化设置
        self.plot_widget.setDownsampling(mode='peak') # 峰值降采样，保留波形特征
        self.plot_widget.setClipToView(True)          # 只渲染可见区域
        
        # 曲线对象
        self.curve = self.plot_widget.plot(pen=pg.mkPen(color='#007ACC', width=1))
        layout.addWidget(self.plot_widget)
        
        # 设置坐标轴范围
        self.plot_widget.setYRange(-100, 100)
        self.plot_widget.setXRange(0, self.time_window, padding=0)
        
        # 渲染定时器 (20 FPS = 50ms，足够流畅且低负载)
        self.render_timer = QTimer(self)
        self.render_timer.timeout.connect(self.refresh_plot)
        self.render_timer.start(50) 

    def add_batch(self, timestamps, values):
        """批量添加数据 (利用 Numpy 优化)"""
        n = len(values)
        if n == 0: return
        
        # 如果新数据长度超过缓冲区，只取最后 buffer_size 个
        if n >= self.buffer_size:
            self.data_buffer[:] = values[-self.buffer_size:]
            self.time_buffer[:] = timestamps[-self.buffer_size:]
        else:
            # 核心优化：利用 np.roll 整体左移，然后填充尾部
            # 这种方式比 deque 转 list 再转 array 快得多
            self.data_buffer[:-n] = self.data_buffer[n:]
            self.data_buffer[-n:] = values
            
            self.time_buffer[:-n] = self.time_buffer[n:]
            self.time_buffer[-n:] = timestamps

    def refresh_plot(self):
        """定时刷新绘图"""
        if not self.isVisible():
            return
            
        # 只有当缓冲区有有效数据（时间戳不全为0）时才刷新
        if self.time_buffer[-1] > 0:
            latest_ts = self.time_buffer[-1]
            
            # 计算相对时间，使最新点始终位于 time_window 处
            # 这样 X 轴可以保持固定 (0, time_window)，波形向左流动
            # 映射关系: absolute_time -> relative_time
            # relative = absolute - (latest - window)
            # 例如: window=5, latest=100. relative = t - 95. latest变成5.
            offset = latest_ts - self.time_window
            
            # 利用 Numpy 广播快速计算相对时间
            display_times = self.time_buffer - offset
            
            # 直接传递给曲线，X轴范围固定为 (0, self.time_window)
            # 小于 0 的部分会被自动裁剪不显示
            self.curve.setData(display_times, self.data_buffer)

    def set_time_window(self, seconds):
        """调整时间窗口 (需要重新分配 buffer)"""
        if seconds == self.time_window: return
        
        self.time_window = seconds
        self.plot_widget.setXRange(0, self.time_window, padding=0)
        
        new_size = int(self.fs * self.time_window)
        
        if new_size != self.buffer_size:
            self.buffer_size = new_size
            self.data_buffer = np.zeros(new_size, dtype=np.float32)
            self.time_buffer = np.zeros(new_size, dtype=np.float64)

# ================= 核心算法类 =================
class AsyncSSVEPAnalyzer:
    """SSVEP 分析器 (封装 CCA 逻辑)"""
    def __init__(self, target_freqs, fs):
        self.freqs = target_freqs
        self.fs = fs
        self.cca = CCA(n_components=1) if SKLEARN_AVAILABLE else None
        
        # 滤波器设计 (6阶巴特沃斯高通)
        fmaxd = 6  
        nyq = 0.5 * fs
        fmaxn = fmaxd / nyq  
        self.b, self.a = butter(6, fmaxn, btype='high')

    def update_freqs(self, target_freqs):
        self.freqs = target_freqs

    def _generate_reference_signal(self, freq, length_samples):
        t = np.linspace(0, length_samples / self.fs, length_samples, endpoint=False)
        sin_wave = np.sin(2 * np.pi * freq * t)
        cos_wave = np.cos(2 * np.pi * freq * t)
        return np.array([sin_wave, cos_wave]).T

    def preprocess(self, raw_data):
        try: return filtfilt(self.b, self.a, raw_data, axis=1) # noqa
        except: return raw_data

    def predict(self, buffer_data):
        if not self.cca: return -1, 0.0
        
        n_samples = buffer_data.shape[1]
        eeg_data = self.preprocess(buffer_data) 
        X = eeg_data.T 
        scores = []
        for freq in self.freqs:
            Y = self._generate_reference_signal(freq, n_samples)
            try:
                self.cca.fit(X, Y)
                X_c, Y_c = self.cca.transform(X, Y)
                corr = np.corrcoef(X_c[:, 0], Y_c[:, 0])[0, 1]
                scores.append(corr if not np.isnan(corr) else 0.0)
            except: scores.append(0.0)
        if not scores: return -1, 0.0
        return np.argmax(scores), max(scores)

# ================= 后台工作线程 =================
class SSVEPInferenceWorker(QObject):
    """负责缓冲数据、执行推理、网络通信"""
    
    # 信号定义
    log_message = pyqtSignal(str)
    inference_result = pyqtSignal(str, float) # Action, Confidence
    client_status_changed = pyqtSignal(int)   # Connected Clients Count
    
    def __init__(self):
        super().__init__()
        self.running = False
        self.data_queue = queue.Queue()
        self.lock = threading.Lock()
        
        # 缓冲区配置
        self.n_channels = 6 # 默认处理前6个通道
        self.buffer_len = int(SAMPLING_RATE * WINDOW_SECONDS)
        self.numpy_buffer = np.zeros((self.n_channels, self.buffer_len), dtype=np.float32)
        
        # 状态控制
        self.last_trigger_time = 0   
        self.last_send_time = 0      # 上次发送指令的时间（用于强制发送检测）
        self.warmup_end_time = 0
        
        # 分析器
        self.target_freqs = list(DEFAULT_TARGET_FREQS)
        self.labels = list(DEFAULT_LABELS)
        self.analyzer = AsyncSSVEPAnalyzer(self.target_freqs, SAMPLING_RATE)
        
        # 网络通信
        self.clients = {} 
        self.udp_sock = None
        self.unity_thread = None
        self.process_thread = None

    def start_worker(self):
        """启动工作线程逻辑"""
        self.running = True
        self.numpy_buffer.fill(0)
        self.last_trigger_time = 0
        self.last_send_time = time.time()  # 初始化发送时间
        self.warmup_end_time = time.time() + WARMUP_TIME
        
        # 初始化 UDP Socket
        try:
            self.udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            self.udp_sock.bind(("0.0.0.0", UNITY_CMD_PORT))
            self.log_message.emit(f"网络监听已启动: 端口 {UNITY_CMD_PORT}")
            
            # 启动 Unity 心跳监听线程
            self.unity_thread = threading.Thread(target=self.unity_listener, daemon=True)
            self.unity_thread.start()
            
            # 启动推理循环线程
            self.process_thread = threading.Thread(target=self.processing_loop, daemon=True)
            self.process_thread.start()
            
        except Exception as e:
            self.log_message.emit(f"启动失败: {e}")

    def stop_worker(self):
        """停止工作线程逻辑"""
        self.running = False
        if self.udp_sock:
            try:
                self.udp_sock.close()
            except: pass
            self.udp_sock = None

    @pyqtSlot(object)
    def process_packet(self, packet):
        """接收来自 UDP Receiver 的数据包 (Qt Slot)"""
        if not self.running: return
        
        # 只处理前6个通道
        if packet.channel >= self.n_channels: return
        
        try:
            # 提取数据并放入队列
            samples = np.array(packet.data, dtype=np.float32)
            self.data_queue.put((packet.channel, samples))
        except Exception as e:
            print(f"Packet process error: {e}")

    def unity_listener(self):
        """监听 Unity 心跳 (运行在独立线程)"""
        while self.running and self.udp_sock:
            try:
                data, addr = self.udp_sock.recvfrom(1024)
                msg = json.loads(data.decode('utf-8'))
                
                if msg.get("type") == "hello":
                    client_key = (addr[0], UNITY_LISTEN_PORT)
                    
                    with self.lock:
                        is_new = client_key not in self.clients
                        self.clients[client_key] = time.time() 
                        
                        if is_new:
                            self.log_message.emit(f"新客户端接入: {client_key[0]}")
                            self.client_status_changed.emit(len(self.clients))
                            # 重置缓冲区
                            if len(self.clients) == 1:
                                self.last_trigger_time = 0
                                self.last_send_time = time.time()  # 重置发送时间
                                self.warmup_end_time = time.time() + WARMUP_TIME 
                                self.numpy_buffer.fill(0)
                        
                    self.send_config(target_client=client_key)
            except Exception as e:
                # Socket closed or other error
                if self.running: pass

    def _cleanup_clients(self):
        """清理超时客户端"""
        now = time.time()
        with self.lock:
            timeout_keys = [k for k, v in self.clients.items() if now - v > 10.0]
            for k in timeout_keys:
                del self.clients[k]
                self.log_message.emit(f"客户端超时断开: {k[0]}")
            
            if timeout_keys:
                self.client_status_changed.emit(len(self.clients))

    def send_config(self, target_client=None):
        """发送配置给客户端"""
        targets_list = []
        length = min(len(self.labels), len(self.target_freqs), len(DEFAULT_TARGET_PHASES))
        for i in range(length):
            targets_list.append({
                "label": self.labels[i], 
                "freq": self.target_freqs[i], 
                "phase": DEFAULT_TARGET_PHASES[i]
            })
        
        msg = { 
            "type": "config", 
            "cooldown": COOLDOWN_TIME + WARMUP_TIME, 
            "targets": targets_list 
        }
        
        if target_client:
            self._send_udp_packet(msg, target_client)
        else:
            self._broadcast_udp(msg)

    def send_command(self, command, confidence):
        """发送指令"""
        msg = {
            "type": "command", 
            "action": command, 
            "confidence": float(confidence),
            "timestamp": time.time()
        }
        self._broadcast_udp(msg)
        self.last_send_time = time.time()  # 更新发送时间
        self.inference_result.emit(command, confidence)

    def _broadcast_udp(self, msg_dict):
        if not self.udp_sock: return
        try:
            data = (json.dumps(msg_dict) + "\n").encode('utf-8')
            
            # 1. 发送给所有注册的客户端 (Unity 单播)
            with self.lock:
                clients_copy = list(self.clients.keys())
            
            for client_addr in clients_copy:
                self.udp_sock.sendto(data, client_addr)
                
            # 2. 发送广播给机器人 (Robot 广播)
            self.udp_sock.sendto(data, ('<broadcast>', ROBOT_PORT))
            
        except Exception as e:
            print(f"UDP Broadcast Error: {e}")

    def _send_udp_packet(self, msg_dict, addr):
        if not self.udp_sock: return
        try:
            data = (json.dumps(msg_dict) + "\n").encode('utf-8')
            self.udp_sock.sendto(data, addr)
        except: pass

    def processing_loop(self):
        """主推理循环 (运行在独立线程)"""
        last_predict = time.time()
        
        while self.running:
            self._cleanup_clients()

            # 1. 处理数据队列，更新缓冲区
            while not self.data_queue.empty():
                try:
                    ch_idx, samples = self.data_queue.get(block=False)
                    n = len(samples)
                    if n > 0:
                        with self.lock:
                            self.numpy_buffer[ch_idx] = np.roll(self.numpy_buffer[ch_idx], -n)
                            self.numpy_buffer[ch_idx, -n:] = samples
                except queue.Empty:
                    break

            now = time.time()
            if now - last_predict >= STRIDE_SECONDS:
                last_predict = now
                
                # 检查冷却时间
                elapsed_cool = now - self.last_trigger_time
                if elapsed_cool < COOLDOWN_TIME:
                    with self.lock:
                        self.numpy_buffer.fill(0)
                        self.warmup_end_time = self.last_trigger_time + COOLDOWN_TIME + WARMUP_TIME
                    continue

                # 检查热身时间
                rem_warm = self.warmup_end_time - now
                if rem_warm > 0:
                    continue

                # 检查是否超过最大沉默时间（不在冷却期内）
                silence_duration = now - self.last_send_time
                if silence_duration > MAX_SILENCE_TIME:
                    self.send_command("none", 0.0)
                    self.log_message.emit(f"超过{MAX_SILENCE_TIME}秒无指令，强制发送none")
                    continue

                # 执行推理
                with self.lock: buffer_copy = self.numpy_buffer.copy()
                
                if np.sqrt(np.mean(buffer_copy**2)) < 1e-6: continue

                best_idx, score = self.analyzer.predict(buffer_copy)
                
                if best_idx != -1 and score > CONFIDENCE_THRESHOLD:
                    cmd = self.labels[best_idx]
                    self.send_command(cmd, score)
                    self.last_trigger_time = now
            else:
                time.sleep(0.01)

# ================= 主页面 Widget =================
class Page12Widget(QWidget):
    """Page 12: PC端实时SSVEP推理与控制页面"""
    
    def __init__(self, parent=None, udp_receiver=None):
        super().__init__(parent)
        self.udp_receiver = udp_receiver
        self.worker_thread = None
        self.worker = None
        
        self.setup_ui()
        self.init_worker()

    def setup_ui(self):
        """初始化 UI"""
        layout = QVBoxLayout(self)
        
        # === 标题栏 ===
        header_layout = QHBoxLayout()
        title_label = QLabel("PC端实时SSVEP推理 (AR/Robot联动)")
        title_font = QtGui.QFont()
        title_font.setPointSize(14)
        title_font.setBold(True)
        title_label.setFont(title_font)
        header_layout.addWidget(title_label)
        
        self.status_indicator = QLabel("● 系统停止")
        self.status_indicator.setStyleSheet("color: gray; font-weight: bold;")
        header_layout.addStretch()
        header_layout.addWidget(self.status_indicator)
        layout.addLayout(header_layout)

        # === 主要内容区 (左右分栏) ===
        content_layout = QHBoxLayout()
        
        # --- 左侧: 波形显示 ---
        waveform_group = QGroupBox("实时脑电波形 (前6通道)")
        waveform_layout = QVBoxLayout(waveform_group)
        
        self.plots = {}
        plot_grid = QGridLayout()
        plot_grid.setContentsMargins(5,5,5,5)
        plot_grid.setSpacing(5)
        
        # 创建6个通道的波形图 (使用本地定义的 OptimizedChannelPlot)
        for i in range(6):
            plot_widget = OptimizedChannelPlot(i)
            plot_widget.setMinimumHeight(120) 
            self.plots[i] = plot_widget
            plot_grid.addWidget(plot_widget, i//2, i%2) # 3行2列
            
        waveform_layout.addLayout(plot_grid)
        content_layout.addWidget(waveform_group, stretch=2)
        
        # --- 右侧: 控制与状态 ---
        control_panel = QVBoxLayout()
        
        # 1. 推理结果显示
        result_group = QGroupBox("推理结果")
        result_layout = QVBoxLayout(result_group)
        
        self.result_label = QLabel("--")
        self.result_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.result_label.setStyleSheet("""
            font-size: 36px; 
            font-weight: bold; 
            color: #2196F3;
            background: #E3F2FD; 
            border-radius: 10px; 
            padding: 10px;
        """)
        self.result_label.setMinimumHeight(80)
        result_layout.addWidget(self.result_label)
        
        self.confidence_bar = QProgressBar()
        self.confidence_bar.setRange(0, 100)
        self.confidence_bar.setValue(0)
        self.confidence_bar.setFormat("置信度: %p%")
        result_layout.addWidget(self.confidence_bar)
        
        control_panel.addWidget(result_group)
        
        # 2. 连接状态
        conn_group = QGroupBox("连接状态")
        conn_layout = QFormLayout(conn_group)
        self.client_count_label = QLabel("0")
        conn_layout.addRow("AR客户端数量:", self.client_count_label)
        conn_layout.addRow("Robot广播端口:", QLabel(str(ROBOT_PORT)))
        conn_layout.addRow("Unity监听端口:", QLabel(str(UNITY_CMD_PORT)))
        control_panel.addWidget(conn_group)
        
        # 3. 参数配置
        config_group = QGroupBox("目标频率配置 (Hz)")
        config_layout = QGridLayout(config_group)
        
        self.freq_inputs = []
        labels = DEFAULT_LABELS
        freqs = DEFAULT_TARGET_FREQS
        
        for i, label in enumerate(labels):
            config_layout.addWidget(QLabel(f"{label}:"), i, 0)
            spin = QDoubleSpinBox()
            spin.setRange(1.0, 40.0)
            spin.setSingleStep(0.1)
            spin.setValue(freqs[i])
            self.freq_inputs.append(spin)
            config_layout.addWidget(spin, i, 1)
            
        apply_btn = QPushButton("应用频率配置")
        apply_btn.clicked.connect(self.apply_config)
        config_layout.addWidget(apply_btn, 4, 0, 1, 2)
        
        control_panel.addWidget(config_group)
        
        # 4. 系统日志
        log_group = QGroupBox("系统日志")
        log_layout = QVBoxLayout(log_group)
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        log_layout.addWidget(self.log_text)
        control_panel.addWidget(log_group, stretch=1)
        
        # 5. 主控制按钮
        self.start_btn = QPushButton("启动推理系统")
        self.start_btn.setMinimumHeight(50)
        self.start_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold; font-size: 14px;")
        self.start_btn.clicked.connect(self.toggle_system)
        control_panel.addWidget(self.start_btn)
        
        content_layout.addLayout(control_panel, stretch=1)
        layout.addLayout(content_layout)

    def init_worker(self):
        """初始化后台 Worker"""
        self.worker = SSVEPInferenceWorker()
        self.worker_thread = QThread()
        self.worker.moveToThread(self.worker_thread)
        
        self.worker_thread.started.connect(self.worker.start_worker)
        self.worker_thread.finished.connect(self.worker.stop_worker)
        
        self.worker.log_message.connect(self.log_message)
        self.worker.inference_result.connect(self.update_result)
        self.worker.client_status_changed.connect(lambda n: self.client_count_label.setText(str(n)))
        
        # 连接数据流
        if self.udp_receiver:
            # 1. 传给 Worker 进行推理
            self.udp_receiver.data_received.connect(self.worker.process_packet)
            # 2. 传给 UI 进行显示 (使用优化后的 update_waveforms)
            self.udp_receiver.data_received.connect(self.update_waveforms)

    def toggle_system(self):
        """切换系统启动/停止状态"""
        if not self.worker_thread.isRunning():
            if not SKLEARN_AVAILABLE:
                self.log_message("无法启动：缺少 scikit-learn 依赖")
                return

            self.worker_thread.start()
            self.status_indicator.setText("● 系统运行中")
            self.status_indicator.setStyleSheet("color: green; font-weight: bold;")
            self.start_btn.setText("停止推理系统")
            self.start_btn.setStyleSheet("background-color: #F44336; color: white; font-weight: bold; font-size: 14px;")
            self.log_message("系统已启动")
        else:
            self.worker.stop_worker()
            self.worker_thread.quit()
            self.worker_thread.wait()
            
            self.status_indicator.setText("● 系统停止")
            self.status_indicator.setStyleSheet("color: gray; font-weight: bold;")
            self.start_btn.setText("启动推理系统")
            self.start_btn.setStyleSheet("background-color: #4CAF50; color: white; font-weight: bold; font-size: 14px;")
            self.log_message("系统已停止")

    def apply_config(self):
        new_freqs = [spin.value() for spin in self.freq_inputs]
        if self.worker:
            self.worker.target_freqs = new_freqs
            self.worker.analyzer.update_freqs(new_freqs)
            self.worker.send_config()
            self.log_message(f"频率配置已更新: {new_freqs}")

    def update_result(self, action, confidence):
        self.result_label.setText(action)
        self.confidence_bar.setValue(int(confidence * 100))
        
        self.result_label.setStyleSheet("""
            font-size: 36px; 
            font-weight: bold; 
            color: white; 
            background: #4CAF50; 
            border-radius: 10px; 
            padding: 10px;
        """)
        QtCore.QTimer.singleShot(1000, lambda: self.result_label.setStyleSheet("""
            font-size: 36px; 
            font-weight: bold; 
            color: #2196F3;
            background: #E3F2FD; 
            border-radius: 10px; 
            padding: 10px;
        """))
        self.log_message(f"识别结果: {action} (置信度: {confidence:.2f})")

    def update_waveforms(self, packet):
        """
        更新波形显示 (运行在主线程)
        优化策略：批量将一个 packet 中的所有数据点加入缓冲区
        """
        if packet.channel in self.plots:
            # 构造时间戳列表
            base_ts = packet.hardware_timestamp if packet.hardware_timestamp > 0 else time.time()
            num_samples = len(packet.data)
            
            # 推算每个采样点的时间戳
            # 假设采样率 1000Hz (interval 1ms)
            interval = 0.001
            start_ts = base_ts - (num_samples - 1) * interval
            timestamps = [start_ts + i * interval for i in range(num_samples)]
            
            # 批量添加
            self.plots[packet.channel].add_batch(timestamps, packet.data)

    def log_message(self, msg):
        timestamp = time.strftime("%H:%M:%S")
        self.log_text.append(f"[{timestamp}] {msg}")
        self.log_text.verticalScrollBar().setValue(self.log_text.verticalScrollBar().maximum())

    def closeEvent(self, event):
        if self.worker_thread.isRunning():
            self.worker.stop_worker()
            self.worker_thread.quit()
            self.worker_thread.wait()
        super().closeEvent(event)