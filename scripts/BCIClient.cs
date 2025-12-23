using System;
using System.IO; 
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using UnityEngine;
using System.Collections; 
using System.Collections.Concurrent;

public class BCIClient : MonoBehaviour
{
    public enum BCIClientState { Disconnected, Connecting, Connected, FeedbackActive }

    [Header("Network Settings")]
    public string serverIP = "192.168.1.20"; 
    public int serverPort = 50500; // PC 监听的端口 (用于发送 Hello)
    public int listenPort = 40400; // 本机监听的端口 (用于接收 Command)

    [Header("Feedback Settings")]
    public float feedbackDuration = 1.0f; 

    [Header("SSVEP Targets")]
    public SSVEPStimulus targetForward;
    public SSVEPStimulus targetLeft;
    public SSVEPStimulus targetRight;
    public SSVEPStimulus targetBack;

    private UdpClient udpClient;
    private Thread networkThread;
    
    private volatile bool isRunning = false;
    private volatile BCIClientState currentState = BCIClientState.Disconnected; 
    private BCIClientState lastState = BCIClientState.Disconnected;
    
    private SSVEPStimulus currentActiveTarget = null; 
    private float feedbackTimer = 0f;                 

    private ConcurrentQueue<string> commandQueue = new ConcurrentQueue<string>();
    private readonly object stateLock = new object();

    [Serializable]
    public class BCITargetData { public string label; public float freq; public float phase; }

    [Serializable]
    public class BCIMessage { public string type; public string action; public float confidence; public float cooldown; public BCITargetData[] targets; }
    
    [Serializable]
    class ConfigData { public string serverIP; public int port; }

    void Start()
    {
        // 关键：允许后台运行，防止 UDP 接收被系统挂起
        Screen.sleepTimeout = SleepTimeout.NeverSleep;
        Application.runInBackground = true;

        LoadConfig();
        isRunning = true;
        networkThread = new Thread(NetworkLoop);
        networkThread.IsBackground = true;
        networkThread.Priority = System.Threading.ThreadPriority.Highest;
        networkThread.Start();
    }

    void LoadConfig()
    {
        string configPath = Path.Combine(Application.persistentDataPath, "bci_config.json");
        try
        {
            if (File.Exists(configPath))
            {
                string json = File.ReadAllText(configPath);
                ConfigData loadedData = JsonUtility.FromJson<ConfigData>(json);
                if (loadedData != null && !string.IsNullOrEmpty(loadedData.serverIP))
                {
                    serverIP = loadedData.serverIP;
                }
            }
            else
            {
                ConfigData defaultData = new ConfigData { serverIP = serverIP, port = serverPort };
                File.WriteAllText(configPath, JsonUtility.ToJson(defaultData, true));
            }
        }
        catch (Exception) { }
    }

    void NetworkLoop()
    {
        IPEndPoint remoteEP = new IPEndPoint(IPAddress.Any, 0);
        DateTime lastServerTime = DateTime.MinValue;
        DateTime lastHelloTime = DateTime.MinValue;

        try
        {
            // 绑定本地端口 40400
            udpClient = new UdpClient(listenPort);
            udpClient.Client.ReceiveTimeout = 100; // 短超时，避免阻塞
        }
        catch (Exception e)
        {
            Debug.LogError($"[BCI] UDP Bind Failed: {e.Message}");
            return;
        }

        while (isRunning)
        {
            try
            {
                // 1. 发送心跳 (Hello) 给 PC
                if ((DateTime.Now - lastHelloTime).TotalSeconds > 1.0)
                {
                    string helloMsg = "{\"type\":\"hello\"}";
                    byte[] helloBytes = Encoding.UTF8.GetBytes(helloMsg);
                    udpClient.Send(helloBytes, helloBytes.Length, serverIP, serverPort);
                    lastHelloTime = DateTime.Now;
                    
                    if (currentState == BCIClientState.Disconnected)
                    {
                        lock (stateLock) { currentState = BCIClientState.Connecting; }
                    }
                }

                // 2. 接收数据 (Config / Command)
                if (udpClient.Available > 0)
                {
                    byte[] receivedBytes = udpClient.Receive(ref remoteEP);
                    string json = Encoding.UTF8.GetString(receivedBytes);
                    
                    // 只要收到任何数据，就认为连接正常
                    lastServerTime = DateTime.Now;
                    lock (stateLock) 
                    {
                        if (currentState == BCIClientState.Disconnected || currentState == BCIClientState.Connecting)
                            currentState = BCIClientState.Connected; 
                    }

                    commandQueue.Enqueue(json);
                }
                else
                {
                    Thread.Sleep(10);
                }

                // 3. 超时检测 (3秒无数据 = 断开)
                if ((DateTime.Now - lastServerTime).TotalSeconds > 3.0)
                {
                    lock (stateLock) { currentState = BCIClientState.Disconnected; }
                }
            }
            catch (Exception)
            {
                // UDP 错误忽略，继续重试
            }
        }
        
        if (udpClient != null) udpClient.Close();
    }

    void Update()
    {
        while (commandQueue.TryDequeue(out string jsonCmd))
        {
            HandleCommand(jsonCmd);
        }
        UpdateVisualState();
    }

    void UpdateVisualState()
    {
        SSVEPStimulus[] allTargets = { targetForward, targetLeft, targetRight, targetBack };
        
        BCIClientState safeCurrentState;
        lock (stateLock) { safeCurrentState = currentState; }
        
        bool justConnected = (safeCurrentState == BCIClientState.Connected && lastState != BCIClientState.Connected);
        bool justDisconnected = (safeCurrentState == BCIClientState.Disconnected && lastState != BCIClientState.Disconnected);

        // 断开瞬间：停止所有
        if (justDisconnected)
        {
            foreach (var t in allTargets) if (t != null) { t.StopStimulus(); t.gameObject.SetActive(false); }
            currentActiveTarget = null;
            feedbackTimer = 0f;
            lastState = safeCurrentState;
            return;
        }

        if (safeCurrentState == BCIClientState.FeedbackActive)
        {
            feedbackTimer -= Time.deltaTime;
            foreach (var t in allTargets)
            {
                if (t == null) continue;
                if (t == currentActiveTarget)
                {
                    if (!t.gameObject.activeSelf) t.gameObject.SetActive(true);
                    t.Highlight(); 
                }
                else
                {
                    if (t.gameObject.activeSelf) t.gameObject.SetActive(false); 
                }
            }

            if (feedbackTimer <= 0)
            {
                lock (stateLock) { currentState = BCIClientState.Connected; }
                currentActiveTarget = null;
                // 恢复所有
                foreach (var t in allTargets) if (t != null) { t.gameObject.SetActive(true); t.StartStimulus(); }
            }
        }
        else if (safeCurrentState == BCIClientState.Connected)
        {
            if (justConnected)
            {
                foreach (var t in allTargets) if (t != null) { t.gameObject.SetActive(true); t.StartStimulus(); }
            }
            else
            {
                foreach (var t in allTargets) if (t != null && !t.gameObject.activeSelf) { t.gameObject.SetActive(true); t.StartStimulus(); }
            }
        }
        else // Disconnected
        {
            foreach (var t in allTargets) if (t != null && t.gameObject.activeSelf) { t.StopStimulus(); t.gameObject.SetActive(false); }
        }
        lastState = safeCurrentState; 
    }

    void HandleCommand(string json)
    {
        try
        {
            BCIMessage msg = JsonUtility.FromJson<BCIMessage>(json);

            if (msg.type == "command")
            {
                string action = msg.action;
                SSVEPStimulus target = null;
                switch (action)
                {
                    case "Forward": target = targetForward; break;
                    case "Left":    target = targetLeft; break;
                    case "Right":   target = targetRight; break;
                    case "Back":    target = targetBack; break;
                }

                if (target != null)
                {
                    currentActiveTarget = target;
                    feedbackTimer = feedbackDuration;
                    lock (stateLock) { currentState = BCIClientState.FeedbackActive; }
                }
            }
            else if (msg.type == "config")
            {
                if (msg.cooldown > 0) feedbackDuration = msg.cooldown;
                if (msg.targets != null)
                {
                    foreach (var t in msg.targets)
                    {
                        SSVEPStimulus stim = null;
                        switch (t.label)
                        {
                            case "Forward": stim = targetForward; break;
                            case "Left":    stim = targetLeft; break;
                            case "Right":   stim = targetRight; break;
                            case "Back":    stim = targetBack; break;
                        }
                        if (stim != null) { stim.frequency = t.freq; stim.phase = t.phase; }
                    }
                }
            }
        }
        catch (Exception) { }
    }

    void OnDestroy()
    {
        isRunning = false;
        if (networkThread != null && networkThread.IsAlive) networkThread.Join(500);
        if (udpClient != null) udpClient.Close();
    }
}