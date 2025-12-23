import socket
import threading
import time
import queue
import numpy as np
import json
import struct
from scipy.signal import butter, filtfilt
from sklearn.cross_decomposition import CCA

# ================= 配置区域 =================
DEBUG = True              

# 1. 网络配置
ESP32_PORT = 30300        # 接收脑电数据 (UDP)
UNITY_CMD_PORT = 50500    # 接收 Unity 心跳/注册 (UDP)
UNITY_LISTEN_PORT = 40400 # Unity 监听的端口 (UDP)
ROBOT_PORT = 31001        # 机器人监听的端口 (UDP 广播)
BUFFER_SIZE = 4096        

# 2. 信号处理配置
SAMPLING_RATE = 1000      
WINDOW_SECONDS = 2      
STRIDE_SECONDS = 0.2      

# 3. SSVEP 目标频率
TARGET_FREQS = [8.2, 9.2, 10.2, 11.2]
TARGET_PHASES = [0.0, 0.25, 0.5, 0.75] 
LABELS = ["Left", "Right", "Forward", "Back"] 

# 4. 阈值配置
CONFIDENCE_THRESHOLD = 0.3  
COOLDOWN_TIME = 3.0         
WARMUP_TIME = 1.0           

# 5. 协议配置
FRAME_HEADER = b'\xAD\xAD'
FRAME_LEN = 47
CRC_OFFSET = 46
TIMESTAMP_OFFSET = 38
DATA_OFFSET = 8

# ================== 辅助模块 ==================
class CRC8:
    def __init__(self):
        self.table = []
        for i in range(256):
            cur = i
            for _ in range(8):
                if (cur & 0x80): cur = (cur << 1) ^ 0xD5
                else: cur <<= 1
            self.table.append(cur & 0xFF)
    def calculate(self, data):
        crc = 0
        for byte in data: crc = self.table[crc ^ byte]
        return crc

# ================== 核心算法 ==================
class AsyncSSVEPAnalyzer:
    def __init__(self, target_freqs, fs):
        self.freqs = target_freqs
        self.fs = fs
        self.cca = CCA(n_components=1) 
        fmaxd = 6  
        nyq = 0.5 * fs
        fmaxn = fmaxd / nyq  
        self.b, self.a = butter(6, fmaxn, btype='high')

    def _generate_reference_signal(self, freq, length_samples):
        t = np.linspace(0, length_samples / self.fs, length_samples, endpoint=False)
        sin_wave = np.sin(2 * np.pi * freq * t)
        cos_wave = np.cos(2 * np.pi * freq * t)
        return np.array([sin_wave, cos_wave]).T

    def preprocess(self, raw_data):
        try: return filtfilt(self.b, self.a, raw_data, axis=1)
        except: return raw_data

    def predict(self, buffer_data):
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

# ================== 系统控制 ==================
class HeadlessSystem:
    def __init__(self):
        self.running = True
        self.data_queue = queue.Queue() 
        self.lock = threading.Lock() 
        
        self.n_channels = 6 
        self.buffer_len = int(SAMPLING_RATE * WINDOW_SECONDS)
        self.numpy_buffer = np.zeros((self.n_channels, self.buffer_len), dtype=np.float32)
        
        self.last_trigger_time = 0   
        self.warmup_end_time = 0     

        # Unity/Robot 通信相关
        self.clients = {} 
        self.udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        # 开启广播权限 (关键!)
        self.udp_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        
        self.stats = {"udp_packets": 0, "frames_parsed": 0, "crc_errors": 0, "buffer_updates": 0}
        self.analyzer = AsyncSSVEPAnalyzer(TARGET_FREQS, SAMPLING_RATE)
        self.crc_calculator = CRC8()

    def start(self):
        print(f"=== SSVEP Async System Started (Hybrid UDP Mode) ===")
        print(f"Target Freqs: {TARGET_FREQS}")
        
        t_eeg = threading.Thread(target=self.eeg_listener, daemon=True)
        t_unity = threading.Thread(target=self.unity_listener, daemon=True)
        t_proc = threading.Thread(target=self.processing_loop, daemon=True)
        
        t_eeg.start()
        t_unity.start()
        t_proc.start()
        
        try:
            while self.running: time.sleep(1)
        except KeyboardInterrupt:
            self.running = False
            print("Stopping system...")

    # 1. 接收 ESP32 脑电数据
    def eeg_listener(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", ESP32_PORT))
        print(f"[EEG] Listening on 0.0.0.0:{ESP32_PORT}")
        last_log = time.time()

        while self.running:
            try:
                data, _ = sock.recvfrom(BUFFER_SIZE)
                if not data: continue
                self.stats["udp_packets"] += 1
                
                i = 0
                while i <= len(data) - FRAME_LEN:
                    if data[i:i+2] == FRAME_HEADER:
                        frame = data[i : i+FRAME_LEN]
                        if self.crc_calculator.calculate(frame[:CRC_OFFSET]) == frame[CRC_OFFSET]:
                            self._parse_frame(frame)
                            self.stats["frames_parsed"] += 1
                        else:
                            self.stats["crc_errors"] += 1
                        i += FRAME_LEN 
                    else: i += 1
                
                if DEBUG and time.time() - last_log > 3.0:
                    print(f"[STATUS] Pkts: {self.stats['udp_packets']} | CRC Err: {self.stats['crc_errors']}")
                    last_log = time.time()
            except Exception as e: print(f"EEG UDP Error: {e}")

    def _parse_frame(self, frame):
        try:
            ch_idx = frame[5]
            if ch_idx >= self.n_channels: return 
            num_points = ((frame[6] << 8) | frame[7]) // 3
            samples = []
            for j in range(num_points):
                offset = DATA_OFFSET + j * 3
                val = int.from_bytes(frame[offset : offset+3], byteorder='big', signed=True)
                samples.append(val / 1000.0)
            if samples:
                self.data_queue.put((ch_idx, np.array(samples, dtype=np.float32)))
        except: pass

    # 2. 处理 Unity/Robot 通信 (接收心跳/注册)
    def unity_listener(self):
        self.udp_sock.bind(("0.0.0.0", UNITY_CMD_PORT))
        print(f"[Net] Listening for Hello on 0.0.0.0:{UNITY_CMD_PORT}")
        
        while self.running:
            try:
                data, addr = self.udp_sock.recvfrom(1024)
                msg = json.loads(data.decode('utf-8'))
                
                if msg.get("type") == "hello":
                    client_key = (addr[0], UNITY_LISTEN_PORT)
                    
                    is_new = client_key not in self.clients
                    self.clients[client_key] = time.time() 
                    
                    if is_new:
                        device_type = msg.get("device", "unknown")
                        print(f"[Net] New Client Registered: {client_key} ({device_type})")
                        if len(self.clients) == 1:
                            with self.lock:
                                self.last_trigger_time = 0
                                self.warmup_end_time = time.time() + WARMUP_TIME 
                                self.numpy_buffer.fill(0)
                    
                    self.send_config(target_client=client_key)
            except: pass

    def _cleanup_clients(self):
        now = time.time()
        timeout_keys = [k for k, v in self.clients.items() if now - v > 10.0]
        for k in timeout_keys:
            print(f"[Net] Client Timeout: {k}")
            del self.clients[k]

    def send_config(self, target_client=None):
        targets_list = []
        length = min(len(LABELS), len(TARGET_FREQS), len(TARGET_PHASES))
        for i in range(length):
            targets_list.append({"label": LABELS[i], "freq": TARGET_FREQS[i], "phase": TARGET_PHASES[i]})
        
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
        msg = {
            "type": "command", 
            "action": command, 
            "confidence": float(confidence)
        }
        self._broadcast_udp(msg)
        print(f">>> SENT: {command} ({confidence:.2f}) -> {len(self.clients)} Clients + Robot Broadcast")

    def _broadcast_udp(self, msg_dict):
        try:
            data = (json.dumps(msg_dict) + "\n").encode('utf-8')
            
            # 1. 发送给所有注册的客户端 (Unity 单播)
            for client_addr in list(self.clients.keys()):
                self.udp_sock.sendto(data, client_addr)
                
            # 2. 发送广播给机器人 (Robot 广播)
            self.udp_sock.sendto(data, ('<broadcast>', ROBOT_PORT))
            
        except Exception as e:
            print(f"UDP Send Error: {e}")

    def _send_udp_packet(self, msg_dict, addr):
        try:
            data = (json.dumps(msg_dict) + "\n").encode('utf-8')
            self.udp_sock.sendto(data, addr)
        except: pass

    # 3. 主推理循环
    def processing_loop(self):
        print("[PROCESS] Loop started")
        last_predict = time.time()
        last_debug = time.time()
        
        while self.running:
            self._cleanup_clients()

            if not self.data_queue.empty():
                with self.lock:
                    while not self.data_queue.empty():
                        try:
                            ch_idx, samples = self.data_queue.get(block=False)
                            n = len(samples)
                            if n > 0:
                                self.numpy_buffer[ch_idx] = np.roll(self.numpy_buffer[ch_idx], -n)
                                self.numpy_buffer[ch_idx, -n:] = samples
                        except: break

            now = time.time()
            if now - last_predict >= STRIDE_SECONDS:
                last_predict = now
                
                elapsed_cool = now - self.last_trigger_time
                if elapsed_cool < COOLDOWN_TIME:
                    with self.lock:
                        self.numpy_buffer.fill(0)
                        self.warmup_end_time = self.last_trigger_time + COOLDOWN_TIME + WARMUP_TIME
                    if DEBUG and now - last_debug > 1.0:
                        print(f"[COOLDOWN] {COOLDOWN_TIME - elapsed_cool:.1f}s")
                        last_debug = now
                    continue

                rem_warm = self.warmup_end_time - now
                if rem_warm > 0:
                    if DEBUG and now - last_debug > 1.0:
                        print(f"[WARMUP] {rem_warm:.1f}s")
                        last_debug = now
                    continue

                with self.lock: buffer_copy = self.numpy_buffer.copy()
                if np.sqrt(np.mean(buffer_copy**2)) < 1e-6: continue

                best_idx, score = self.analyzer.predict(buffer_copy)
                if best_idx == -1: continue

                if DEBUG and now - last_debug > 1.0:
                    print(f"[DEBUG] Score: {score:.3f} ({LABELS[best_idx]})")
                    last_debug = now

                if score > CONFIDENCE_THRESHOLD:
                    # 只要有客户端在线，或者机器人端口开启，就发送
                    # 这里改得宽松点：即使没有 AR 连上，也往机器人广播发
                    self.send_command(LABELS[best_idx], score)
                    self.last_trigger_time = now
            else:
                time.sleep(0.01)

if __name__ == "__main__":
    HeadlessSystem().start()