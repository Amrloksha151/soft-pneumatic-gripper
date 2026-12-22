import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import {
  Activity,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  Bot,
  Check,
  ChevronRight,
  CircleHelp,
  Compass,
  DoorOpen,
  Gauge,
  Gamepad2,
  Hand,
  HeartPulse,
  Home,
  Link2,
  LoaderCircle,
  LockKeyhole,
  MoveHorizontal,
  Network,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  Signal,
  Square,
  Sun,
  Moon,
  Unplug,
  Wifi,
  X,
} from "lucide-react";
import "./App.css";

type JsonMap = Record<string, any>;
type Device = { ip: string; port?: number; name?: string; state?: string; mode?: string };
type Connection = { connected: boolean; address?: string; name?: string; role?: string; state?: string; mode?: string };
type ControllerStatus = {
  connected: boolean;
  enabled: boolean;
  deadman: boolean;
  name?: string;
  status: string;
  activeJoint?: string | null;
  role?: string;
};
type LogItem = { key: string; kind: string; title: string; detail: string; time: string; tone: string };

const emptyConnection: Connection = { connected: false };
const emptyController: ControllerStatus = { connected: false, enabled: false, deadman: false, status: "Waiting for controller" };
const controllerMappings = [
  ["L1", "Hold to jog · release to hold the reached pose"],
  ["Sticks", "Left: J1 / J2 · Right: J3 / J4"],
  ["R2 / L2", "Vacuum on / vent"],
  ["Cross · Circle", "AUTO move · Home"],
  ["Square · Triangle", "Grip · Release vacuum"],
  ["Create · Options", "MANUAL · IDLE / stop"],
  ["L3 · R3", "Reset · Toggle controller"],
  ["Mute / extra", "ESTOP where the button is exposed"],
];
const jointDefaults = { J1: "90", J2: "90", J3: "0", J4: "90" };

function timeLabel(value?: number | string) {
  if (!value) return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return new Date(Number(value) > 1e12 ? Number(value) : Date.now()).toLocaleTimeString([], {
    hour: "2-digit", minute: "2-digit", second: "2-digit",
  });
}

function numberOr(value: unknown, fallback = 0) {
  const valueNumber = Number(value);
  return Number.isFinite(valueNumber) ? valueNumber : fallback;
}

type Theme = "light" | "dark";

function initialTheme(): Theme {
  try {
    const saved = window.localStorage.getItem("pneumonic-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    // Local storage can be unavailable in constrained webviews.
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function useDeviceEvents(onMessage: (message: JsonMap) => void, onConnection: (connection: Connection & { reason?: string }) => void) {
  useEffect(() => {
    let unlistenMessage: (() => void) | undefined;
    let unlistenConnection: (() => void) | undefined;
    let cancelled = false;
    void (async () => {
      try {
        const [messageStop, connectionStop] = await Promise.all([
          listen<JsonMap>("gate://message", (event) => onMessage(event.payload)),
          listen<Connection & { reason?: string }>("gate://connection", (event) => onConnection(event.payload)),
        ]);
        if (cancelled) {
          messageStop();
          connectionStop();
        } else {
          unlistenMessage = messageStop;
          unlistenConnection = connectionStop;
        }
      } catch {
        // Tauri event APIs become available when the app is running in its shell.
      }
    })();
    return () => {
      cancelled = true;
      unlistenMessage?.();
      unlistenConnection?.();
    };
  }, [onConnection, onMessage]);
}

function App() {
  const [connection, setConnection] = useState<Connection>(emptyConnection);
  const [devices, setDevices] = useState<Device[]>([]);
  const [address, setAddress] = useState("");
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState<"discover" | "connect" | "">("");
  const [message, setMessage] = useState("");
  const [telemetry, setTelemetry] = useState<JsonMap>({});
  const [mode, setMode] = useState("NONE");
  const [role, setRole] = useState("observer");
  const [activeTab, setActiveTab] = useState("Overview");
  const [selectedJoint, setSelectedJoint] = useState("J1");
  const [joints, setJoints] = useState(jointDefaults);
  const [targetVacuum, setTargetVacuum] = useState("25");
  const [events, setEvents] = useState<LogItem[]>([]);
  const [lastAck, setLastAck] = useState("");
  const [lastAckTone, setLastAckTone] = useState<"success" | "danger">("success");
  const [commandBusy, setCommandBusy] = useState(false);
  const [manualHold, setManualHold] = useState(false);
  const pressureHistory = useRef<number[]>([]);
  const [history, setHistory] = useState<number[]>([]);
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const [controller, setController] = useState<ControllerStatus>(emptyController);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      window.localStorage.setItem("pneumonic-theme", theme);
    } catch {
      // The visual theme still applies for this session.
    }
  }, [theme]);

  const addEvent = useCallback((kind: string, title: string, detail = "", tone = "neutral", ts?: number) => {
    setEvents((previous) => [
      { key: `${Date.now()}-${Math.random()}`, kind, title, detail, tone, time: timeLabel(ts) },
      ...previous,
    ].slice(0, 30));
  }, []);

  const onMessage = useCallback((packet: JsonMap) => {
    const type = packet?.type;
    const payload = packet?.payload ?? {};
    if (type === "telemetry" || type === "state") {
      setTelemetry(payload);
      if (payload.mode) setMode(payload.mode);
      const pressure = numberOr(payload.vacuum_kpa);
      pressureHistory.current = [...pressureHistory.current.slice(-38), pressure];
      setHistory(pressureHistory.current);
      return;
    }
    if (type === "auth_ok") {
      if (payload.role) setRole(payload.role);
      addEvent("connection", "Device authenticated", `Session role: ${payload.role ?? "observer"}`, "success", packet.ts);
      return;
    }
    if (type === "ack") {
      if (payload.status === "controller") setRole("controller");
      setLastAck(payload.detail || payload.status || "Command accepted");
      setLastAckTone("success");
      addEvent("command", "Command accepted", payload.detail || payload.status || "", "success", packet.ts);
      return;
    }
    if (type === "error") {
      const detail = `${payload.code ?? "DEVICE_ERROR"} · ${payload.message ?? "The device rejected the command."}`;
      setLastAck(detail);
      setLastAckTone("danger");
      if (payload.code === "READ_ONLY" || payload.code === "CONTROL_LOCKED") {
        setRole("observer");
        setManualHold(false);
      }
      addEvent("error", "Device rejected a command", detail, "danger", packet.ts);
      return;
    }
    if (type === "event" || type === "offline_event") {
      const eventName = payload.event ?? payload.payload?.event ?? "Device event";
      const data = payload.data ?? payload.payload ?? {};
      const detail = data.message ?? data.reason ?? data.id ?? "";
      const demoted = eventName === "role_changed" && data.role === "observer";
      if (demoted) {
        setRole("observer");
        setManualHold(false);
      }
      const tone = demoted || ["fault", "estop", "cmd_failed", "grip_timeout", "seal_lost"].includes(eventName) ? "danger" : "success";
      addEvent(type === "offline_event" ? "offline" : "event", eventName.replaceAll("_", " "), String(detail), tone, payload.ts ?? packet.ts);
    }
  }, [addEvent]);

  const onConnection = useCallback((next: Connection & { reason?: string }) => {
    setConnection(next);
    if (next.connected) {
      setRole(next.role ?? "observer");
      if (next.mode) setMode(next.mode);
      setMessage("");
    } else {
      setRole("observer");
      setManualHold(false);
      setMode("NONE");
      setTelemetry({});
      setHistory([]);
      pressureHistory.current = [];
      if (next.reason) addEvent("connection", "Device disconnected", next.reason, "warning");
    }
  }, [addEvent]);

  useDeviceEvents(onMessage, onConnection);

  useEffect(() => {
    void invoke<Connection>("connection_info").then((info) => {
      if (info.connected) {
        setConnection(info);
        setRole(info.role ?? "observer");
      }
    }).catch(() => undefined);
    void invoke<ControllerStatus>("controller_status").then(setController).catch(() => undefined);
  }, []);

  useEffect(() => {
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    void listen<ControllerStatus>("controller://status", (event) => setController(event.payload))
      .then((stop) => { if (cancelled) stop(); else unlisten = stop; })
      .catch(() => undefined);
    return () => { cancelled = true; unlisten?.(); };
  }, []);

  useEffect(() => {
    const targets = Object.fromEntries(Object.entries(joints).map(([joint, value]) => [joint, Number(value)]));
    const vacuumKpa = Number(targetVacuum);
    if (Object.values(targets).some((value) => !Number.isFinite(value)) || !Number.isFinite(vacuumKpa)) return;
    void invoke("sync_controller_settings", { targets, vacuumKpa }).catch(() => undefined);
  }, [joints, targetVacuum]);

  useEffect(() => {
    const pause = () => {
      if (controller.enabled || controller.deadman || manualHold) {
        void invoke("controller_pause", { reason: "Window lost focus — pose held" }).catch(() => undefined);
      }
    };
    window.addEventListener("blur", pause);
    return () => window.removeEventListener("blur", pause);
  }, [controller.enabled, controller.deadman, manualHold]);

  useEffect(() => {
    const faulted = telemetry.state === "FAULT" || telemetry.state === "ESTOP";
    if (faulted && (controller.enabled || controller.deadman)) {
      void invoke("controller_pause", { reason: "Device fault — pose held" }).catch(() => undefined);
    }
  }, [telemetry.state, controller.enabled, controller.deadman]);

  const send = useCallback(async (type: string, payload: JsonMap = {}) => {
    try {
      setCommandBusy(true);
      await invoke<string>("send_command", { messageType: type, payload });
      setLastAck("Sent · waiting for device response");
      return true;
    } catch (error) {
      setMessage(String(error));
      setLastAck(String(error));
      setLastAckTone("danger");
      addEvent("error", "Command could not be sent", String(error), "danger");
      return false;
    } finally {
      setCommandBusy(false);
    }
  }, [addEvent]);

  useEffect(() => {
    if (!connection.connected || role !== "controller") return;
    const interval = mode === "MANUAL" ? 100 : 1000;
    const timer = window.setInterval(() => {
      void invoke("send_command", { messageType: "heartbeat", payload: {} }).catch(() => undefined);
    }, interval);
    return () => window.clearInterval(timer);
  }, [connection.connected, mode, role]);

  useEffect(() => {
    const stopManual = () => {
      if (manualHold && connection.connected && role === "controller") {
        void invoke("send_command", { messageType: "vacuum", payload: { level: 0 } }).catch(() => undefined);
        setManualHold(false);
      }
    };
    window.addEventListener("blur", stopManual);
    return () => window.removeEventListener("blur", stopManual);
  }, [connection.connected, manualHold, role]);

  const discover = async () => {
    setBusy("discover");
    setMessage("");
    try {
      const found = await invoke<Device[]>("discover_devices");
      setDevices(found);
      if (!found.length) setMessage("No gripper found yet. Check that the board and this computer are on the same network.");
      else if (!address) setAddress(`${found[0].ip}:${found[0].port ?? 47801}`);
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy("");
    }
  };

  const connect = async (selectedAddress = address) => {
    setBusy("connect");
    setMessage("");
    try {
      const next = await invoke<Connection>("connect_device", { address: selectedAddress, token });
      setConnection(next);
      setRole(next.role ?? "observer");
      if (next.mode) setMode(next.mode);
      setAddress(selectedAddress);
      setToken("");
      setLastAck("Authenticated session ready");
    } catch (error) {
      setMessage(String(error));
    } finally {
      setBusy("");
    }
  };

  const disconnect = async () => {
    if (manualHold) await send("vacuum", { level: 0 });
    try {
      await invoke("disconnect_device");
    } catch (error) {
      setMessage(String(error));
    }
  };

  const toggleController = async () => {
    try {
      const next = await invoke<ControllerStatus>("set_controller_enabled", { enabled: !controller.enabled });
      setController(next);
    } catch (error) {
      setMessage(String(error));
    }
  };

  const takeControl = async () => {
    await send("take_control");
  };

  const setOperatingMode = async (nextMode: string) => {
    const ok = await send("set_mode", { mode: nextMode });
    if (ok) setMode(nextMode);
  };

  const holdVacuum = async () => {
    if (!canControl || mode !== "MANUAL") return;
    const ok = await send("vacuum", { level: 70 });
    if (ok) setManualHold(true);
  };

  const releaseVacuum = async () => {
    setManualHold(false);
    if (connection.connected && role === "controller") await send("vacuum", { level: 0 });
  };

  const isFault = telemetry.state === "FAULT" || telemetry.state === "ESTOP";
  const canControl = connection.connected && role === "controller";
  const pressure = numberOr(telemetry.vacuum_kpa);
  const load = numberOr(telemetry.load_kg);
  const pumpDuty = Math.max(0, Math.min(1, numberOr(telemetry.pump_duty)));
  const pressurePercent = Math.max(0, Math.min(100, pressure / 38 * 100));
  const points = useMemo(() => {
    if (!history.length) return "0,78 220,78";
    return history.map((value, index) => {
      const x = history.length === 1 ? 220 : index / (history.length - 1) * 220;
      const y = 78 - Math.max(0, Math.min(38, value)) / 38 * 62;
      return `${x},${y}`;
    }).join(" ");
  }, [history]);

  const moveMulti = async () => {
    const targets = Object.fromEntries(Object.entries(joints).map(([joint, value]) => [joint, Number(value)]));
    const invalid = Object.values(targets).some((value) => !Number.isFinite(value));
    if (invalid) {
      setMessage("Enter a number for each joint target.");
      return;
    }
    await send("move_multi", { targets, speed_scale: 0.6 });
  };

  const grip = async () => {
    const value = Number(targetVacuum);
    if (!Number.isFinite(value) || value < 0 || value > 38) {
      setMessage("Choose a vacuum target between 0 and 38 kPa.");
      return;
    }
    await send("grip", { target_vacuum_kpa: value, timeout_ms: 4000 });
  };

  const statusLabel = isFault ? telemetry.state : connection.connected ? "Connected" : "Offline";
  const controllerLabel = !controller.connected ? "No controller" : !connection.connected ? "No device" : !controller.enabled ? "Inactive" : controller.deadman ? "Deadman held" : "Hold L1";
  const controllerLive = controller.connected && controller.enabled && connection.connected && role === "controller";
  const recentEvents = events.slice(0, 5);

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-lockup">
          <div className="brand-mark"><span className="brand-orbit" /><HeartPulse size={22} strokeWidth={1.8} /></div>
          <div><div className="brand-name">Pneumonic<span> Gate</span></div><div className="brand-caption">GRIPPER CONTROL</div></div>
        </div>

        <div className="side-section-label">WORKSPACE</div>
        <nav className="side-nav" aria-label="Workspace">
          {[{ name: "Overview", icon: Gauge }, { name: "Controls", icon: MoveHorizontal }, { name: "Activity", icon: Activity }].map(({ name, icon: Icon }) => (
            <button key={name} className={`nav-item ${activeTab === name ? "active" : ""}`} onClick={() => setActiveTab(name)}>
              <Icon size={17} strokeWidth={1.8} /><span>{name}</span>{name === "Activity" && events.length > 0 && <span className="nav-count">{events.length}</span>}
            </button>
          ))}
        </nav>

        <div className="sidebar-device">
          <div className="side-section-label">DEVICE</div>
          {connection.connected ? (
            <div className="device-card connected-card">
              <div className="device-card-top"><span className="device-pulse"><span /></span><span className="device-card-name">{connection.name || "Gripper arm"}</span><span className="tiny-menu">···</span></div>
              <div className="device-address"><Wifi size={13} /> {connection.address}</div>
              <div className="device-card-bottom"><span className="online-dot" /> {role === "controller" ? "Controller" : "Observer"}<span className="device-divider">·</span>{telemetry.state || connection.state || "READY"}</div>
              {role !== "controller" && <button className="take-control-link" onClick={() => void takeControl()}><Hand size={13} /> Request control</button>}
              <button className="disconnect-link" onClick={disconnect}><Unplug size={13} /> Disconnect</button>
            </div>
          ) : (
            <div className="device-card disconnected-card">
              <div className="device-card-top"><span className="device-pulse asleep"><span /></span><span className="device-card-name">No device connected</span></div>
              <p>Find your gripper on the local network to begin.</p>
              <button className="discover-button" onClick={discover} disabled={busy === "discover"}>
                {busy === "discover" ? <LoaderCircle size={14} className="spin" /> : <Compass size={14} />}
                {busy === "discover" ? "Looking nearby…" : "Discover device"}
              </button>
              {devices.length > 0 && <div className="found-list">{devices.map((device) => <button key={device.ip} onClick={() => { setAddress(`${device.ip}:${device.port ?? 47801}`); void connect(`${device.ip}:${device.port ?? 47801}`); }}><span>{device.name || "Gate gripper"}</span><small>{device.ip}</small><ChevronRight size={14} /></button>)}</div>}
              <div className="manual-connect">
                <label htmlFor="device-address">Or connect by address</label>
                <div className="address-row"><input id="device-address" value={address} onChange={(event) => setAddress(event.target.value)} placeholder="192.168.1.42" /><Link2 size={14} /></div>
                <label htmlFor="device-token">Device auth token</label>
                <div className="address-row"><input id="device-token" type="password" value={token} onChange={(event) => setToken(event.target.value)} placeholder="From secrets.py" autoComplete="off" /><LockKeyhole size={14} /></div>
                <button className="connect-button" onClick={() => void connect()} disabled={busy === "connect" || !address.trim() || !token}>
                  {busy === "connect" ? <LoaderCircle size={14} className="spin" /> : <Network size={14} />}
                  Connect securely
                </button>
              </div>
            </div>
          )}
          {message && <div className="inline-message" role="alert"><AlertTriangle size={14} /><span>{message}</span><button aria-label="Dismiss message" onClick={() => setMessage("")}><X size={13} /></button></div>}
        </div>

        <div className="sidebar-footer">
          <div className="help-row"><CircleHelp size={15} /><span>Protocol v1</span><span className="footer-tag">NDJSON</span></div>
          <div className="user-row"><div className="avatar">PG</div><div><strong>Local operator</strong><small>Desktop console</small></div><span className="user-menu">···</span></div>
        </div>
      </aside>

      <main className="main-content">
        <header className="topbar">
          <div className="breadcrumb"><span>Workspace</span><ChevronRight size={14} /><strong>{activeTab}</strong></div>
          <div className="topbar-actions"><div className={`connection-pill ${connection.connected ? "is-online" : ""}`}><span className="online-dot" />{statusLabel}</div><button className="icon-button" aria-label={connection.connected ? "Refresh device state" : "Refresh device discovery"} onClick={() => connection.connected ? void send("get_state") : void discover()} disabled={busy === "discover" || commandBusy}><RefreshCw size={16} className={busy === "discover" ? "spin" : ""} /></button><button className="icon-button" aria-label={`Switch to ${theme === "light" ? "dark" : "light"} reading mode`} title={`Switch to ${theme === "light" ? "dark" : "light"} reading mode`} onClick={() => setTheme((current) => current === "light" ? "dark" : "light")}>{theme === "light" ? <Moon size={16} /> : <Sun size={16} />}</button></div>
        </header>

        <div className="page-wrap">
          {isFault && <div className="fault-banner"><AlertTriangle size={19} /><div><strong>{telemetry.state === "ESTOP" ? "Emergency stop is active" : "Device fault needs attention"}</strong><span>{telemetry.fault_msg || "Motion is halted. Check the gripper and reset only when it is safe."}</span></div>{canControl && <button onClick={() => void send("reset")}>Reset device</button>}</div>}

          {activeTab === "Overview" && <>
            <section className="welcome-row">
              <div><div className="eyebrow"><span className="eyebrow-line" /> OPERATOR CONSOLE</div><h1>A gentler grip,<br /><em>guided with care.</em></h1><p className="welcome-copy">Your gripper’s live workspace. Keep an eye on pressure, movement, and every small signal from the device.</p></div>
              <div className="welcome-art" aria-hidden="true"><div className="art-sun" /><div className="art-ring ring-one" /><div className="art-ring ring-two" /><div className="art-grip"><div className="grip-stem" /><div className="grip-cup" /><div className="grip-object" /></div><span className="art-label">SOFT TOUCH / PRECISE CONTROL</span></div>
            </section>

            <section className="metric-grid" aria-label="Live telemetry">
              <article className="metric-card pressure-card"><div className="metric-heading"><span className="metric-icon sage-icon"><Gauge size={17} /></span><span>Vacuum pressure</span><span className="metric-live">LIVE</span></div><div className="pressure-main"><strong>{connection.connected ? pressure.toFixed(1) : "—"}</strong><span>kPa</span><div className="pressure-target">target <b>{numberOr(telemetry.vacuum_target_kpa).toFixed(1)} kPa</b></div></div><div className="pressure-meter"><div className="meter-track"><span style={{ width: `${pressurePercent}%` }} /></div><div className="meter-labels"><span>0</span><span>soft hold</span><span>38 kPa limit</span></div></div></article>
              <article className="metric-card"><div className="metric-heading"><span className="metric-icon clay-icon"><Hand size={17} /></span><span>Load at gripper</span><span className={`object-state ${telemetry.object_held ? "holding" : ""}`}><span />{telemetry.object_held ? "Object held" : "No object"}</span></div><div className="metric-value"><strong>{connection.connected ? load.toFixed(2) : "—"}</strong><span>kg</span></div><div className="metric-foot"><span>Load cell reading</span><span className="metric-foot-value">{telemetry.subsystems?.loadcell === false ? "Sensor off" : "10 kg rated"}</span></div></article>
              <article className="metric-card"><div className="metric-heading"><span className="metric-icon blue-icon"><Activity size={17} /></span><span>Pump output</span><span className="metric-live">LIVE</span></div><div className="metric-value"><strong>{connection.connected ? Math.round(pumpDuty * 100) : "—"}</strong><span>%</span></div><div className="pump-track"><span style={{ width: `${pumpDuty * 100}%` }} /></div><div className="metric-foot"><span>Current duty cycle</span><span className="metric-foot-value">{pumpDuty > 0 ? "Running" : "At rest"}</span></div></article>
              <article className="metric-card mode-card"><div className="metric-heading"><span className="metric-icon lavender-icon"><Bot size={17} /></span><span>Operating mode</span></div><div className="mode-large">{telemetry.mode || mode}</div><div className="mode-chips"><span className={mode === "MANUAL" ? "selected" : ""}>Manual</span><span className={mode === "AUTO" ? "selected" : ""}>Auto</span></div><div className="metric-foot"><span>Device state</span><span className="metric-foot-value">{telemetry.state || connection.state || "Waiting"}</span></div></article>
            </section>

            <section className="dashboard-grid">
              <article className="panel chart-panel"><div className="panel-title-row"><div><div className="eyebrow small-eyebrow">SENSOR HISTORY</div><h2>Pressure over time</h2></div><span className="chart-period"><span className="online-dot" /> Live · 15 Hz</span></div><div className="chart-wrap"><div className="chart-y-labels"><span>38</span><span>25</span><span>12</span><span>0</span></div><svg className="pressure-chart" viewBox="0 0 220 84" preserveAspectRatio="none" role="img" aria-label="Recent vacuum pressure samples"><defs><linearGradient id="chartFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0%" stopColor="var(--copper)" stopOpacity=".27" /><stop offset="100%" stopColor="var(--copper)" stopOpacity="0" /></linearGradient></defs><path d={`M 0,84 L ${points} L 220,84 Z`} fill="url(#chartFill)" /><polyline points={points} fill="none" stroke="var(--copper)" strokeWidth="1.7" vectorEffect="non-scaling-stroke" strokeLinecap="round" strokeLinejoin="round" /></svg></div><div className="chart-x-labels"><span>Recent</span><span>Pressure reading</span><span>Now</span></div><div className="chart-foot"><span><span className="legend-line" /> Vacuum pressure</span><span>{history.length ? `${history.length} samples received` : "Waiting for first sample"}</span></div></article>

              <article className="panel mode-panel"><div className="panel-title-row"><div><div className="eyebrow small-eyebrow">CONTROL STATE</div><h2>Choose a mode</h2></div><span className="lock-note"><ShieldCheck size={14} /> Device-validated</span></div><p className="panel-description">Switching modes eases motion to a stop first.</p><div className="mode-selectors">{[{ label: "Idle", value: "IDLE", icon: Pause, desc: "Safe and still" }, { label: "Manual", value: "MANUAL", icon: Hand, desc: "Hold to move" }, { label: "Auto", value: "AUTO", icon: Bot, desc: "Run a sequence" }].map(({ label, value, icon: Icon, desc }) => <button key={value} className={`mode-option ${mode === value ? "current" : ""}`} onClick={() => void setOperatingMode(value)} disabled={!canControl || commandBusy}><span className="mode-option-icon"><Icon size={17} /></span><span><b>{label}</b><small>{desc}</small></span>{mode === value && <Check size={15} className="mode-check" />}</button>)}</div><div className="panel-status"><span className="status-leaf"><ShieldCheck size={15} /></span><span><b>{canControl ? "Control link is ready" : connection.connected ? "Observer session" : "Waiting for a device"}</b><small>{canControl ? "Commands are checked by the gripper before acting." : connection.connected ? "Request control when the current operator is idle." : "Discover a nearby gripper or enter its address."}</small></span></div><div className="quick-stop-row"><button disabled={!canControl || commandBusy} onClick={() => void send("stop")}><Square size={13} /> Stop motion</button><button disabled={!canControl || commandBusy} onClick={() => void send("cancel")}><X size={13} /> Cancel auto queue</button></div></article>
            </section>

            <section className="lower-grid"><article className="panel position-panel"><div className="panel-title-row"><div><div className="eyebrow small-eyebrow">JOINT POSITION</div><h2>Arm at a glance</h2></div><button className="subtle-action" onClick={() => setActiveTab("Controls")}>Open controls <ChevronRight size={14} /></button></div><div className="joint-list">{["J1", "J2", "J3", "J4"].map((joint) => <div className="joint-row" key={joint}><span className="joint-name">{joint}</span><div className="joint-track"><span style={{ width: `${Math.max(3, Math.min(100, (numberOr(telemetry.joints?.[joint], numberOr(joints[joint as keyof typeof joints])) + 180) / 360 * 100))}%` }} /></div><b>{connection.connected ? `${numberOr(telemetry.joints?.[joint], numberOr(joints[joint as keyof typeof joints])).toFixed(1)}°` : "—"}</b></div>)}</div></article>
              <article className="panel event-panel"><div className="panel-title-row"><div><div className="eyebrow small-eyebrow">DEVICE ACTIVITY</div><h2>Recent signals</h2></div><button className="subtle-action" onClick={() => setActiveTab("Activity")}>All activity <ChevronRight size={14} /></button></div>{recentEvents.length ? <div className="mini-events">{recentEvents.slice(0, 3).map((item) => <div className="mini-event" key={item.key}><span className={`event-mark ${item.tone}`}><Activity size={13} /></span><div><b>{item.title}</b><small>{item.detail || item.time}</small></div><time>{item.time}</time></div>)}</div> : <div className="empty-events"><span><Signal size={18} /></span><div><b>Quiet for now</b><small>Device events and command results will appear here.</small></div></div>}</article></section>
          </>}

          {activeTab === "Controls" && <section className="controls-view"><div className="view-heading"><div className="eyebrow"><span className="eyebrow-line" /> MOTION & GRIP</div><h1>Careful hands,<br /><em>clear intentions.</em></h1><p>Commands are validated by the gripper before they reach the hardware. Choose one action at a time.</p></div><div className="controls-columns"><article className="panel control-panel"><div className="control-panel-heading"><span className="metric-icon sage-icon"><MoveHorizontal size={18} /></span><div><div className="eyebrow small-eyebrow">MANUAL MODE</div><h2>Jog a joint</h2></div><span className={`required-mode ${mode === "MANUAL" ? "ready" : ""}`}>{mode === "MANUAL" ? "Ready" : "Select Manual"}</span></div><p className="panel-description">Press and hold an arrow to move. Releasing the button sends a zero command.</p><label className="field-label" htmlFor="joint-select">Joint</label><select id="joint-select" value={selectedJoint} onChange={(event) => setSelectedJoint(event.target.value)}><option>J1</option><option>J2</option><option>J3</option><option>J4</option></select><div className="jog-pad"><span className="jog-axis-label">{selectedJoint} · CONTINUOUS JOG</span><button aria-label={`Jog ${selectedJoint} positive`} disabled={!canControl || mode !== "MANUAL"} onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); void send("jog", { joint: selectedJoint, value: 0.65, rate_scale: 0.5, precision: true }); }} onPointerUp={() => void send("jog", { joint: selectedJoint, value: 0, rate_scale: 0.5, precision: true })} onPointerCancel={() => void send("jog", { joint: selectedJoint, value: 0, rate_scale: 0.5, precision: true })}><ArrowUp size={20} /></button><button aria-label={`Jog ${selectedJoint} negative`} disabled={!canControl || mode !== "MANUAL"} onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); void send("jog", { joint: selectedJoint, value: -0.65, rate_scale: 0.5, precision: true }); }} onPointerUp={() => void send("jog", { joint: selectedJoint, value: 0, rate_scale: 0.5, precision: true })} onPointerCancel={() => void send("jog", { joint: selectedJoint, value: 0, rate_scale: 0.5, precision: true })}><ArrowDown size={20} /></button><span className="jog-footnote">Slow precision · 50% rate</span></div><div className="control-divider" /><div className="hold-vacuum-row"><div><b>Manual vacuum</b><small>Hold to run at 70% pump duty.</small></div><button className={`hold-button ${manualHold ? "holding" : ""}`} disabled={!canControl || mode !== "MANUAL"} onPointerDown={(event) => { event.currentTarget.setPointerCapture(event.pointerId); void holdVacuum(); }} onPointerUp={() => void releaseVacuum()} onPointerCancel={() => void releaseVacuum()}>{manualHold ? <><Pause size={15} /> Holding · release to stop</> : <><Play size={15} /> Press & hold</>}</button></div></article>

              <article className="panel control-panel"><div className="control-panel-heading"><span className="metric-icon clay-icon"><Compass size={18} /></span><div><div className="eyebrow small-eyebrow">AUTO MODE</div><h2>Move the arm</h2></div><span className={`required-mode ${mode === "AUTO" ? "ready" : ""}`}>{mode === "AUTO" ? "Ready" : "Select Auto"}</span></div><p className="panel-description">Set a target pose. The on-board safety guard checks all joint limits.</p><div className="target-grid">{Object.entries(joints).map(([joint, value]) => <label key={joint}><span>{joint}</span><div><input inputMode="decimal" value={value} onChange={(event) => setJoints((current) => ({ ...current, [joint]: event.target.value }))} aria-label={`${joint} target angle`} /><i>°</i></div></label>)}</div><button className="primary-action" disabled={!canControl || mode !== "AUTO" || commandBusy} onClick={() => void moveMulti()}><MoveHorizontal size={16} /> Move to pose <ChevronRight size={15} /></button><button className="secondary-action" disabled={!canControl || mode !== "AUTO" || commandBusy} onClick={() => void send("home")}><Home size={16} /> Return to home</button><div className="control-divider" /><div className="grip-controls"><div><b>Acquire a grip</b><small>Closed-loop vacuum with a 4 second timeout.</small></div><label className="vacuum-input"><input inputMode="decimal" value={targetVacuum} onChange={(event) => setTargetVacuum(event.target.value)} aria-label="Target vacuum in kilopascals" /><span>kPa</span></label></div><button className="primary-action grip-action" disabled={!canControl || mode !== "AUTO" || commandBusy} onClick={() => void grip()}><Hand size={16} /> Grip at target <ChevronRight size={15} /></button><button className="vent-action" disabled={!canControl || mode !== "AUTO" || commandBusy} onClick={() => void send("release", { mode: "vent" })}><DoorOpen size={16} /> Release vacuum</button></article></div><article className="panel controller-panel"><div className="panel-title-row"><div><div className="eyebrow small-eyebrow">HANDHELD INPUT</div><h2>DualSense controller</h2></div><span className={`controller-chip ${controllerLive ? "is-live" : ""}`}><Gamepad2 size={13} /> {controllerLabel}</span></div><div className="controller-body"><div className="controller-summary"><div className={`controller-state ${controllerLive ? "is-live" : ""}`}><span /><b>{controller.name || "No gamepad detected"}</b></div><p>{controller.status}</p><dl><div><dt>Session</dt><dd>{controller.role ?? role}</dd></div><div><dt>Moving</dt><dd>{controller.activeJoint || "None"}</dd></div></dl><button className="controller-activate" onClick={() => void toggleController()} disabled={!controller.connected}>{controller.enabled ? <><Pause size={14} /> Pause controller</> : <><Play size={14} /> Activate controller</>}</button></div><div className="controller-mapping">{controllerMappings.map(([keys, meaning]) => <div className="controller-map-row" key={keys}><kbd>{keys}</kbd><span>{meaning}</span></div>)}<p className="controller-footnote">Release a stick, L1, or window focus to stop jogging at the pose already reached. The gripper still enforces limits and ESTOP.</p></div></div></article><div className="control-note"><ShieldCheck size={18} /><span><b>Safety belongs to the device.</b> Pneumonic Gate displays and sends your intent; the firmware applies configured limits and remains responsible for hardware safety.</span></div></section>}

          {activeTab === "Activity" && <section className="activity-view"><div className="view-heading"><div className="eyebrow"><span className="eyebrow-line" /> EVENT LOG</div><h1>Every signal,<br /><em>kept in view.</em></h1><p>Live commands, device events, faults, and buffered events replayed after reconnect.</p></div><div className="panel activity-list-panel"><div className="panel-title-row"><div><div className="eyebrow small-eyebrow">SESSION STREAM</div><h2>Recent activity</h2></div><button className="subtle-action" onClick={() => setEvents([])} disabled={!events.length}>Clear list <X size={14} /></button></div>{events.length ? events.map((item) => <div className="activity-row" key={item.key}><span className={`activity-icon ${item.tone}`}>{item.tone === "danger" ? <AlertTriangle size={16} /> : item.kind === "offline" ? <Wifi size={16} /> : item.kind === "command" ? <Check size={16} /> : <Activity size={16} />}</span><div className="activity-copy"><div><b>{item.title}</b>{item.kind === "offline" && <span className="replay-chip">REPLAYED</span>}</div><small>{item.detail || "No additional details"}</small></div><time>{item.time}</time></div>) : <div className="large-empty"><div><Activity size={21} /></div><h3>Nothing has happened yet</h3><p>Connect to a gripper to see its live activity.</p></div>}</div></section>}

          <footer className="page-footer"><span>Made for a softer kind of precision.</span><span className="footer-links"><span className="footer-safe"><ShieldCheck size={13} /> Device-side safety active</span><span>NDJSON · v1</span></span></footer>
        </div>
      </main>

      <button className="estop-float" title="Send emergency stop to the gripper" aria-label="Emergency stop" disabled={!connection.connected} onClick={() => { if (window.confirm("Send emergency stop to the gripper? Motion and the vacuum pump will be stopped.")) void send("estop", { reason: "Operator emergency stop from Pneumonic Gate" }); }}><AlertTriangle size={17} /><span>ESTOP</span></button>
      {lastAck && <div className={`command-toast ${lastAckTone}`} role="status"><span className="toast-check">{lastAckTone === "danger" ? <AlertTriangle size={13} /> : <Check size={13} />}</span><span>{lastAck}</span><button aria-label="Dismiss command status" onClick={() => setLastAck("")}><X size={13} /></button></div>}
    </div>
  );
}

export default App;
