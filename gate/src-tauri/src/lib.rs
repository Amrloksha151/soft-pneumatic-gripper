use gilrs::{Axis, Button, Event, EventType, Gilrs};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream, UdpSocket};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Emitter, Manager, State};

const PROTOCOL_VERSION: u64 = 1;
const DISCOVERY_PORT: u16 = 47800;
const DEFAULT_TCP_PORT: u16 = 47801;
const MAX_LINE_BYTES: usize = 512;
const CONTROLLER_DEADZONE: f32 = 0.12;
const J3_MAX_HOLD_MS: u64 = 7500;
const PENDING_ACTION_MAX_MS: u64 = 2000;

#[derive(Default)]
struct Session {
    writer: Option<TcpStream>,
    generation: u64,
    address: Option<String>,
    name: Option<String>,
    role: Option<String>,
}

struct ControllerState {
    connected: bool,
    enabled: bool,
    deadman: bool,
    name: Option<String>,
    status: String,
    active_joint: Option<String>,
}

#[derive(Clone)]
struct ControllerSettings {
    targets: HashMap<String, f64>,
    vacuum_kpa: f64,
}

impl Default for ControllerSettings {
    fn default() -> Self {
        let mut targets = HashMap::new();
        targets.insert("J1".into(), 90.0);
        targets.insert("J2".into(), 90.0);
        targets.insert("J3".into(), 0.0);
        targets.insert("J4".into(), 90.0);
        Self { targets, vacuum_kpa: 25.0 }
    }
}

#[derive(Clone)]
struct PendingModeAction {
    target_mode: String,
    command: String,
    payload: Value,
    created_ms: u64,
}

#[derive(Clone, Default)]
struct SharedState {
    session: Arc<Mutex<Session>>,
    next_id: Arc<Mutex<u64>>,
    controller: Arc<Mutex<ControllerState>>,
    settings: Arc<Mutex<ControllerSettings>>,
    pending_mode_action: Arc<Mutex<Option<PendingModeAction>>>,
}

impl Default for ControllerState {
    fn default() -> Self {
        Self {
            connected: false,
            enabled: false,
            deadman: false,
            name: None,
            status: "Waiting for controller".into(),
            active_joint: None,
        }
    }
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}

fn envelope(message_type: &str, id: Value, payload: Value) -> Value {
    json!({
        "proto": PROTOCOL_VERSION,
        "type": message_type,
        "id": id,
        "ts": now_ms(),
        "payload": payload,
    })
}

fn write_message(stream: &mut TcpStream, message: &Value) -> Result<(), String> {
    let mut line = serde_json::to_vec(message).map_err(|err| err.to_string())?;
    line.push(b'\n');
    if line.len() > MAX_LINE_BYTES {
        return Err(format!("Protocol message is {} bytes; maximum is {MAX_LINE_BYTES}", line.len()));
    }
    stream.write_all(&line).map_err(|err| format!("Socket write failed: {err}"))?;
    stream.flush().map_err(|err| format!("Socket flush failed: {err}"))
}

fn read_line_bounded(stream: &mut TcpStream, limit: usize) -> Result<Vec<u8>, String> {
    let mut line = Vec::with_capacity(256);
    let mut byte = [0u8; 1];
    loop {
        match stream.read(&mut byte) {
            Ok(0) => return Err("Device closed the connection".into()),
            Ok(_) if byte[0] == b'\n' => return Ok(line),
            Ok(_) if byte[0] == b'\r' => continue,
            Ok(_) => {
                if line.len() >= limit {
                    return Err("Device sent a line over the protocol size limit".into());
                }
                line.push(byte[0]);
            }
            Err(err) => return Err(format!("Socket read failed: {err}")),
        }
    }
}

fn parse_line(bytes: &[u8]) -> Result<Value, String> {
    let message: Value = serde_json::from_slice(bytes).map_err(|err| format!("Invalid device JSON: {err}"))?;
    if message.get("proto").and_then(Value::as_u64) != Some(PROTOCOL_VERSION) {
        return Err("Device protocol version is not supported (expected v1)".into());
    }
    Ok(message)
}

fn resolve_address(address: &str) -> Result<SocketAddr, String> {
    let trimmed = address.trim();
    let with_port = if trimmed.rsplit_once(':').is_some_and(|(_, port)| port.parse::<u16>().is_ok()) {
        trimmed.to_owned()
    } else {
        format!("{trimmed}:{DEFAULT_TCP_PORT}")
    };
    with_port
        .parse::<SocketAddr>()
        .map_err(|_| format!("Enter an IPv4 address and optional port, for example 192.168.1.42:{DEFAULT_TCP_PORT}"))
}

fn next_command_id(state: &SharedState) -> String {
    let mut next = match state.next_id.lock() {
        Ok(next) => next,
        Err(_) => return "gate-0".into(),
    };
    *next = next.wrapping_add(1);
    format!("gate-{}", *next)
}

fn issue_command(state: &SharedState, message_type: &str, payload: Value) -> Result<String, String> {
    let id = next_command_id(state);
    let message = envelope(message_type, json!(id), payload);
    let mut session = state.session.lock().map_err(|_| "Connection state is unavailable".to_string())?;
    let stream = session.writer.as_mut().ok_or_else(|| "Not connected to a device".to_string())?;
    write_message(stream, &message)?;
    Ok(id)
}

fn queue_mode_action(state: &SharedState, target_mode: &str, command: &str, payload: Value) {
    if let Ok(mut pending) = state.pending_mode_action.lock() {
        *pending = Some(PendingModeAction {
            target_mode: target_mode.to_owned(),
            command: command.to_owned(),
            payload,
            created_ms: now_ms(),
        });
    }
}

fn clear_pending_action(state: &SharedState) {
    if let Ok(mut pending) = state.pending_mode_action.lock() {
        *pending = None;
    }
}

fn should_release_pending_action(target_mode: &str, current_mode: Option<&str>, created_ms: u64, now: u64) -> bool {
    if now.saturating_sub(created_ms) > PENDING_ACTION_MAX_MS {
        return false;
    }
    current_mode == Some(target_mode)
}

fn pending_action_expired(created_ms: u64, now: u64) -> bool {
    now.saturating_sub(created_ms) > PENDING_ACTION_MAX_MS
}

fn take_pending_action_for_mode(state: &SharedState, current_mode: Option<&str>) -> Option<PendingModeAction> {
    let mut pending = state.pending_mode_action.lock().ok()?;
    let now = now_ms();
    let action = pending.clone()?;
    if should_release_pending_action(&action.target_mode, current_mode, action.created_ms, now) {
        *pending = None;
        return Some(action);
    }
    if pending_action_expired(action.created_ms, now) {
        *pending = None;
    }
    None
}

fn controller_snapshot(state: &SharedState) -> Value {
    let controller = state.controller.lock().ok();
    let role = state.session.lock().ok().and_then(|session| session.role.clone());
    match controller {
        Some(controller) => json!({
            "connected": controller.connected,
            "enabled": controller.enabled,
            "deadman": controller.deadman,
            "name": controller.name,
            "status": controller.status,
            "activeJoint": controller.active_joint,
            "role": role,
        }),
        None => json!({ "connected": false, "enabled": false, "deadman": false, "status": "Controller state is unavailable" }),
    }
}

fn emit_controller_status(app: &AppHandle, state: &SharedState) {
    let _ = app.emit("controller://status", controller_snapshot(state));
}

fn controller_can_command(state: &SharedState, require_deadman: bool) -> bool {
    let controller_ok = match state.controller.lock() {
        Ok(controller) => controller.connected && controller.enabled && (!require_deadman || controller.deadman),
        Err(_) => return false,
    };
    let session_ok = match state.session.lock() {
        Ok(session) => session.writer.is_some() && session.role.as_deref() == Some("controller"),
        Err(_) => return false,
    };
    controller_ok && session_ok
}

fn set_controller_note(state: &SharedState, note: &str) {
    if let Ok(mut controller) = state.controller.lock() {
        controller.status = note.to_owned();
    }
}

fn stop_joint_motion(app: &AppHandle, state: &SharedState, joint: &str, note: &str) {
    set_controller_note(state, note);
    if let Ok(mut controller) = state.controller.lock() {
        controller.active_joint = None;
    }
    let session_ok = state
        .session
        .lock()
        .map(|session| session.writer.is_some() && session.role.as_deref() == Some("controller"))
        .unwrap_or(false);
    if session_ok {
        let _ = issue_command(state, "jog", json!({ "joint": joint, "value": 0, "rate_scale": 0.5, "precision": true }));
        let _ = issue_command(state, "vacuum", json!({ "level": 0 }));
    }
    emit_controller_status(app, state);
}

fn stop_controller_motion(app: &AppHandle, state: &SharedState, note: &str, release_deadman: bool) {
    if let Ok(mut controller) = state.controller.lock() {
        controller.active_joint = None;
        controller.status = note.to_owned();
        if release_deadman {
            controller.deadman = false;
        }
    }
    let session_ok = state
        .session
        .lock()
        .map(|session| session.writer.is_some() && session.role.as_deref() == Some("controller"))
        .unwrap_or(false);
    if session_ok {
        for joint in ["J1", "J2", "J3", "J4"] {
            let _ = issue_command(state, "jog", json!({ "joint": joint, "value": 0, "rate_scale": 0.5, "precision": true }));
        }
        let _ = issue_command(state, "vacuum", json!({ "level": 0 }));
    }
    emit_controller_status(app, state);
}

fn shaped_stick(value: f32) -> f32 {
    let magnitude = value.abs();
    if magnitude <= CONTROLLER_DEADZONE {
        return 0.0;
    }
    let sign = if value > 0.0 { 1.0 } else { -1.0 };
    sign * ((magnitude - CONTROLLER_DEADZONE) / (1.0 - CONTROLLER_DEADZONE)).min(1.0)
}

fn active_joint_label(axes: &[f32; 4]) -> Option<String> {
    let names = ["J1", "J2", "J3", "J4"];
    let active: Vec<&str> = axes
        .iter()
        .zip(names)
        .filter(|(value, _)| value.abs() > 0.02)
        .map(|(_, name)| name)
        .collect();
    if active.is_empty() {
        None
    } else {
        Some(active.join(" + "))
    }
}

fn controller_estop(app: &AppHandle, state: &SharedState) {
    let sent = issue_command(
        state,
        "estop",
        json!({ "reason": "ESTOP from DualSense controller" }),
    )
    .is_ok();
    set_controller_note(state, if sent { "ESTOP sent from controller" } else { "ESTOP unavailable — no device" });
    emit_controller_status(app, state);
}

fn controller_face_action(app: &AppHandle, state: &SharedState, action: &str) {
    let motion_action = matches!(action, "cross" | "circle" | "square" | "triangle");
    if !controller_can_command(state, motion_action) {
        return;
    }
    let settings = match state.settings.lock() {
        Ok(settings) => settings.clone(),
        Err(_) => return,
    };

    let note = match action {
        "cross" => {
            if issue_command(state, "set_mode", json!({ "mode": "AUTO" })).is_ok() {
                queue_mode_action(state, "AUTO", "move_multi", json!({ "targets": settings.targets, "speed_scale": 0.6 }));
                "AUTO requested; move will run after AUTO is active"
            } else {
                "AUTO move could not be sent"
            }
        }
        "circle" => {
            if issue_command(state, "set_mode", json!({ "mode": "AUTO" })).is_ok() {
                queue_mode_action(state, "AUTO", "home", json!({}));
                "AUTO requested; home will run after AUTO is active"
            } else {
                "Home could not be requested"
            }
        }
        "square" => {
            if issue_command(state, "set_mode", json!({ "mode": "AUTO" })).is_ok() {
                queue_mode_action(state, "AUTO", "grip", json!({ "target_vacuum_kpa": settings.vacuum_kpa, "timeout_ms": 4000 }));
                "AUTO requested; grip will run after AUTO is active"
            } else {
                "Grip could not be requested"
            }
        }
        "triangle" => {
            if issue_command(state, "set_mode", json!({ "mode": "AUTO" })).is_ok() {
                queue_mode_action(state, "AUTO", "release", json!({ "mode": "vent" }));
                "AUTO requested; vent will run after AUTO is active"
            } else {
                "Vacuum vent could not be requested"
            }
        }
        "create" => {
            if issue_command(state, "set_mode", json!({ "mode": "MANUAL" })).is_ok() {
                "MANUAL mode requested from controller"
            } else {
                "MANUAL mode request could not be sent"
            }
        }
        "options" => {
            clear_pending_action(state);
            let _ = issue_command(state, "set_mode", json!({ "mode": "IDLE" }));
            let _ = issue_command(state, "stop", json!({}));
            "IDLE / stop sent from controller"
        }
        "l3" => {
            let _ = issue_command(state, "reset", json!({}));
            "Reset requested from controller"
        }
        _ => return,
    };
    set_controller_note(state, note);
    emit_controller_status(app, state);
}

fn handle_device_message(app: &AppHandle, state: &SharedState, message: &Value) {
    let kind = message.get("type").and_then(Value::as_str);
    let payload = message.get("payload").cloned().unwrap_or(Value::Null);
    if kind == Some("error") {
        clear_pending_action(state);
    }
    let current_mode = payload.get("mode").and_then(Value::as_str);
    let mode_for_action = match kind {
        Some("state") | Some("telemetry") | Some("ack") => current_mode,
        _ => None,
    };
    if let Some(action) = take_pending_action_for_mode(state, mode_for_action) {
        match issue_command(state, &action.command, action.payload) {
            Ok(_) => {
                let note = match action.command.as_str() {
                    "move_multi" => "AUTO active; move sent from controller",
                    "home" => "AUTO active; home sent from controller",
                    "grip" => "AUTO active; grip sent from controller",
                    "release" => "AUTO active; vacuum vent sent from controller",
                    _ => "AUTO active; queued action sent from controller",
                };
                set_controller_note(state, note);
                emit_controller_status(app, state);
            }
            Err(_) => {
                set_controller_note(state, "AUTO active; queued action could not be sent");
                emit_controller_status(app, state);
            }
        }
    }
    let _ = app.emit("gate://message", message.clone());
}

fn start_controller_polling(app: AppHandle, state: SharedState) {
    std::thread::spawn(move || {
        let mut gilrs = match Gilrs::new() {
            Ok(gilrs) => gilrs,
            Err(_) => {
                set_controller_note(&state, "Gamepad backend unavailable");
                emit_controller_status(&app, &state);
                return;
            }
        };

        let initial_name = gilrs
            .gamepads()
            .find(|(_, gamepad)| gamepad.is_connected())
            .map(|(_, gamepad)| gamepad.name().to_owned());
        if let Some(name) = initial_name {
            if let Ok(mut controller) = state.controller.lock() {
                controller.connected = true;
                controller.name = Some(name);
                controller.status = "Controller found — press R3 to activate".into();
            }
            emit_controller_status(&app, &state);
        }

        let mut axes = [0.0_f32; 4];
        let mut j3_start: Option<Instant> = None;
        let mut j3_latched = false;
        let mut last_resend = Instant::now();

        loop {
            while let Some(event) = gilrs.next_event() {
                gilrs.update(&event);
                let Event { id, event, .. } = event;
                match event {
                    EventType::Connected => {
                        let name = gilrs.gamepad(id).name().to_owned();
                        if let Ok(mut controller) = state.controller.lock() {
                            controller.connected = true;
                            controller.name = Some(name);
                            controller.status = "Controller found — press R3 to activate".into();
                        }
                        emit_controller_status(&app, &state);
                    }
                    EventType::Disconnected => {
                        axes = [0.0; 4];
                        j3_start = None;
                        j3_latched = false;
                        if let Ok(mut controller) = state.controller.lock() {
                            controller.connected = false;
                            controller.enabled = false;
                            controller.name = None;
                        }
                        stop_controller_motion(&app, &state, "Controller disconnected — pose held", true);
                    }
                    EventType::ButtonPressed(button, _) => match button {
                        Button::LeftTrigger => {
                            if let Ok(mut controller) = state.controller.lock() {
                                controller.deadman = true;
                                controller.status = "Deadman held — sticks ready".into();
                            }
                            emit_controller_status(&app, &state);
                        }
                        Button::RightTrigger2 => {
                            if controller_can_command(&state, true) {
                                let _ = issue_command(&state, "vacuum", json!({ "on": true }));
                                set_controller_note(&state, "Vacuum on from R2");
                                emit_controller_status(&app, &state);
                            }
                        }
                        Button::LeftTrigger2 => {
                            if controller_can_command(&state, false) {
                                let _ = issue_command(&state, "vacuum", json!({ "level": 0 }));
                                set_controller_note(&state, "Vacuum vented from L2");
                                emit_controller_status(&app, &state);
                            }
                        }
                        Button::South => controller_face_action(&app, &state, "cross"),
                        Button::East => controller_face_action(&app, &state, "circle"),
                        Button::West => controller_face_action(&app, &state, "square"),
                        Button::North => controller_face_action(&app, &state, "triangle"),
                        Button::Select => controller_face_action(&app, &state, "create"),
                        Button::Start => controller_face_action(&app, &state, "options"),
                        Button::LeftThumb => controller_face_action(&app, &state, "l3"),
                        Button::RightThumb => {
                            let enabled = match state.controller.lock() {
                                Ok(mut controller) => {
                                    controller.enabled = !controller.enabled;
                                    controller.status = if controller.enabled {
                                        "Controller active — hold L1 to jog".into()
                                    } else {
                                        "Controller paused".into()
                                    };
                                    controller.enabled
                                }
                                Err(_) => false,
                            };
                            if !enabled {
                                axes = [0.0; 4];
                                j3_start = None;
                                j3_latched = false;
                                stop_controller_motion(&app, &state, "Controller paused — pose held", true);
                            }
                            emit_controller_status(&app, &state);
                        }
                        // DualSense Mute is exposed as an extra button on some platforms.
                        Button::C | Button::Z => controller_estop(&app, &state),
                        _ => {}
                    },
                    EventType::ButtonReleased(button, _) if button == Button::LeftTrigger => {
                        axes = [0.0; 4];
                        j3_start = None;
                        j3_latched = false;
                        stop_controller_motion(&app, &state, "Deadman released — pose held", true);
                    }
                    EventType::AxisChanged(axis, value, _) => {
                        let (index, joint) = match axis {
                            Axis::LeftStickX => (0, "J1"),
                            Axis::LeftStickY => (1, "J2"),
                            Axis::RightStickX => (2, "J3"),
                            Axis::RightStickY => (3, "J4"),
                            _ => continue,
                        };
                        let shaped = shaped_stick(value);
                        if shaped.abs() <= 0.02 {
                            let was_active = axes[index].abs() > 0.02;
                            axes[index] = 0.0;
                            if joint == "J3" {
                                j3_start = None;
                                j3_latched = false;
                            }
                            if was_active {
                                stop_joint_motion(&app, &state, joint, "Stick released — pose held");
                            }
                            continue;
                        }
                        if !controller_can_command(&state, true) || (joint == "J3" && j3_latched) {
                            continue;
                        }
                        axes[index] = shaped;
                        if joint == "J3" {
                            let start = j3_start.get_or_insert_with(Instant::now);
                            if start.elapsed() >= Duration::from_millis(J3_MAX_HOLD_MS) {
                                axes[index] = 0.0;
                                j3_latched = true;
                                let _ = issue_command(&state, "jog", json!({ "joint": "J3", "value": 0, "rate_scale": 0.5, "precision": true }));
                                set_controller_note(&state, "J3 hold limit — center stick to reset");
                                emit_controller_status(&app, &state);
                                continue;
                            }
                        }
                        let _ = issue_command(
                            &state,
                            "jog",
                            json!({ "joint": joint, "value": shaped, "rate_scale": 0.5, "precision": true }),
                        );
                        if let Ok(mut controller) = state.controller.lock() {
                            controller.active_joint = active_joint_label(&axes);
                            controller.status = "Jogging — release to hold pose".into();
                        }
                        emit_controller_status(&app, &state);
                    }
                    _ => {}
                }
            }
            if last_resend.elapsed() >= Duration::from_millis(100) {
                if controller_can_command(&state, true) {
                    for (index, joint) in ["J1", "J2", "J3", "J4"].iter().enumerate() {
                        if axes[index].abs() > 0.02 {
                            let _ = issue_command(
                                &state,
                                "jog",
                                json!({ "joint": joint, "value": axes[index], "rate_scale": 0.5, "precision": true }),
                            );
                        }
                    }
                }
                last_resend = Instant::now();
            }
            std::thread::sleep(Duration::from_millis(20));
        }
    });
}

#[tauri::command]
fn discover_devices() -> Result<Vec<Value>, String> {
    let socket = UdpSocket::bind("0.0.0.0:0").map_err(|err| format!("Could not open discovery socket: {err}"))?;
    socket.set_broadcast(true).map_err(|err| format!("Could not enable UDP broadcast: {err}"))?;
    socket
        .set_read_timeout(Some(Duration::from_millis(180)))
        .map_err(|err| format!("Could not configure discovery socket: {err}"))?;
    let request = br#"{"type":"discover"}"#;
    for destination in [format!("255.255.255.255:{DISCOVERY_PORT}")] {
        socket
            .send_to(request, destination)
            .map_err(|err| format!("Discovery broadcast failed: {err}"))?;
    }

    let started = Instant::now();
    let mut devices: Vec<Value> = Vec::new();
    let mut buffer = [0u8; 1024];
    while started.elapsed() < Duration::from_millis(1200) {
        match socket.recv_from(&mut buffer) {
            Ok((length, peer)) => {
                let Ok(message) = serde_json::from_slice::<Value>(&buffer[..length]) else { continue };
                if message.get("type").and_then(Value::as_str) != Some("beacon")
                    || message.get("proto").and_then(Value::as_u64) != Some(PROTOCOL_VERSION)
                {
                    continue;
                }
                let mut beacon = message;
                if beacon.get("ip").and_then(Value::as_str).unwrap_or("") == "0.0.0.0" {
                    beacon["ip"] = json!(peer.ip().to_string());
                }
                if !devices.iter().any(|existing| existing.get("ip") == beacon.get("ip")) {
                    devices.push(beacon);
                }
            }
            Err(err) if err.kind() == std::io::ErrorKind::WouldBlock || err.kind() == std::io::ErrorKind::TimedOut => {}
            Err(err) => return Err(format!("Discovery receive failed: {err}")),
        }
    }
    Ok(devices)
}

#[tauri::command]
fn connect_device(
    app: AppHandle,
    state: State<'_, SharedState>,
    address: String,
    token: String,
) -> Result<Value, String> {
    if token.is_empty() {
        return Err("Enter the device AUTH_TOKEN to connect".into());
    }
    let target = resolve_address(&address)?;
    let mut stream = TcpStream::connect_timeout(&target, Duration::from_secs(4))
        .map_err(|err| format!("Could not connect to {target}: {err}"))?;
    stream.set_nodelay(true).ok();
    stream
        .set_read_timeout(Some(Duration::from_secs(8)))
        .map_err(|err| format!("Could not set socket timeout: {err}"))?;
    stream
        .set_write_timeout(Some(Duration::from_secs(4)))
        .map_err(|err| format!("Could not set socket timeout: {err}"))?;

    let challenge = parse_line(&read_line_bounded(&mut stream, MAX_LINE_BYTES)?)?;
    if challenge.get("type").and_then(Value::as_str) != Some("auth_challenge") {
        return Err("Device did not send an auth_challenge".into());
    }
    let nonce = challenge
        .pointer("/payload/nonce")
        .and_then(Value::as_str)
        .ok_or_else(|| "Device challenge did not contain a nonce".to_string())?;
    let mut hasher = Sha256::new();
    hasher.update(format!("{nonce}{token}").as_bytes());
    let digest = format!("{:x}", hasher.finalize());
    write_message(
        &mut stream,
        &envelope("auth_response", json!("gate-auth"), json!({ "digest": digest })),
    )?;

    let reply = parse_line(&read_line_bounded(&mut stream, MAX_LINE_BYTES)?)?;
    match reply.get("type").and_then(Value::as_str) {
        Some("auth_ok") => {}
        Some("error") => {
            let code = reply.pointer("/payload/code").and_then(Value::as_str).unwrap_or("AUTH_FAILED");
            return Err(format!("Device rejected authentication: {code}"));
        }
        _ => return Err("Unexpected response to authentication".into()),
    }

    let role = reply.pointer("/payload/role").and_then(Value::as_str).unwrap_or("observer").to_string();
    let name = reply.pointer("/payload/device").and_then(Value::as_str).map(str::to_owned)
        .or_else(|| challenge.pointer("/payload/device").and_then(Value::as_str).map(str::to_owned))
        .unwrap_or_else(|| target.ip().to_string());
    stream
        .set_read_timeout(None)
        .map_err(|err| format!("Could not configure telemetry stream: {err}"))?;

    let reader = stream.try_clone().map_err(|err| format!("Could not create telemetry reader: {err}"))?;
    let generation = {
        let mut session = state.session.lock().map_err(|_| "Connection state is unavailable".to_string())?;
        if let Some(old) = session.writer.take() {
            let _ = old.shutdown(std::net::Shutdown::Both);
        }
        session.generation = session.generation.wrapping_add(1);
        session.address = Some(target.to_string());
        session.name = Some(name.clone());
        session.role = Some(role.clone());
        session.writer = Some(stream);
        session.generation
    };

    clear_pending_action(&state);
    let connected = json!({
        "connected": true,
        "address": target.to_string(),
        "name": name,
        "role": role,
        "state": reply.pointer("/payload/state").cloned().unwrap_or(Value::Null),
        "mode": reply.pointer("/payload/mode").cloned().unwrap_or(Value::Null),
    });
    let _ = app.emit("gate://connection", connected.clone());
    emit_controller_status(&app, &state);

    let shared = state.inner().clone();
    let reader_app = app.clone();
    std::thread::spawn(move || {
        let mut reader = reader;
        loop {
            match read_line_bounded(&mut reader, 4096).and_then(|line| parse_line(&line)) {
                Ok(message) => {
                    handle_device_message(&reader_app, &shared, &message);
                }
                Err(reason) => {
                    let current = if let Ok(mut session) = shared.session.lock() {
                        if session.generation == generation {
                            session.writer = None;
                            session.address = None;
                            session.name = None;
                            session.role = None;
                            true
                        } else {
                            false
                        }
                    } else {
                        false
                    };
                    if current {
                        clear_pending_action(&shared);
                        stop_controller_motion(&reader_app, &shared, &format!("Device disconnected: {reason}"), true);
                        let _ = reader_app.emit("gate://connection", json!({ "connected": false, "reason": reason }));
                    }
                    break;
                }
            }
        }
    });

    Ok(connected)
}

#[tauri::command]
fn disconnect_device(app: AppHandle, state: State<'_, SharedState>) -> Result<(), String> {
    stop_controller_motion(&app, &state, "Disconnected by operator", true);
    clear_pending_action(&state);
    let mut session = state.session.lock().map_err(|_| "Connection state is unavailable".to_string())?;
    if let Some(stream) = session.writer.take() {
        let _ = stream.shutdown(std::net::Shutdown::Both);
    }
    session.address = None;
    session.name = None;
    session.role = None;
    session.generation = session.generation.wrapping_add(1);
    let _ = app.emit("gate://connection", json!({ "connected": false, "reason": "Disconnected by operator" }));
    Ok(())
}

#[tauri::command]
fn send_command(state: State<'_, SharedState>, message_type: String, payload: Value) -> Result<String, String> {
    issue_command(&state, &message_type, payload)
}

#[tauri::command]
fn connection_info(state: State<'_, SharedState>) -> Result<Value, String> {
    let session = state.session.lock().map_err(|_| "Connection state is unavailable".to_string())?;
    Ok(json!({
        "connected": session.writer.is_some(),
        "address": session.address,
        "name": session.name,
        "role": session.role,
    }))
}

#[tauri::command]
fn controller_status(state: State<'_, SharedState>) -> Result<Value, String> {
    Ok(controller_snapshot(&state))
}

#[tauri::command]
fn set_controller_enabled(app: AppHandle, state: State<'_, SharedState>, enabled: bool) -> Result<Value, String> {
    if let Ok(mut controller) = state.controller.lock() {
        controller.enabled = enabled;
        controller.status = if enabled { "Controller active — hold L1 to jog".into() } else { "Controller paused".into() };
    }
    if !enabled {
        stop_controller_motion(&app, &state, "Controller paused — pose held", true);
    }
    emit_controller_status(&app, &state);
    Ok(controller_snapshot(&state))
}

#[tauri::command]
fn controller_pause(app: AppHandle, state: State<'_, SharedState>, reason: String) -> Result<(), String> {
    stop_controller_motion(&app, &state, &reason, true);
    Ok(())
}

#[tauri::command]
fn sync_controller_settings(
    state: State<'_, SharedState>,
    targets: Value,
    vacuum_kpa: f64,
) -> Result<(), String> {
    let mut settings = state.settings.lock().map_err(|_| "Controller settings are unavailable".to_string())?;
    settings.targets.clear();
    if let Some(map) = targets.as_object() {
        for (joint, value) in map {
            if let Some(number) = value.as_f64() {
                if number.is_finite() {
                    settings.targets.insert(joint.clone(), number);
                }
            }
        }
    }
    settings.vacuum_kpa = if vacuum_kpa.is_finite() { vacuum_kpa } else { 25.0 };
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .manage(SharedState::default())
        .setup(|app| {
            let state = app.state::<SharedState>().inner().clone();
            start_controller_polling(app.handle().clone(), state);
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            discover_devices,
            connect_device,
            disconnect_device,
            send_command,
            connection_info,
            controller_status,
            set_controller_enabled,
            controller_pause,
            sync_controller_settings
        ])
        .run(tauri::generate_context!())
        .expect("error while running Pneumonic Gate");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stick_deadzone_and_active_label() {
        assert_eq!(shaped_stick(0.05), 0.0);
        assert_eq!(shaped_stick(-0.05), 0.0);
        assert!(shaped_stick(1.0) > 0.99);
        assert_eq!(active_joint_label(&[0.0, 0.5, 0.0, 0.0]).as_deref(), Some("J2"));
        assert_eq!(active_joint_label(&[0.0; 4]), None);
    }

    #[test]
    fn pending_action_releases_only_for_matching_fresh_mode() {
        assert!(should_release_pending_action("AUTO", Some("AUTO"), 1000, 1500));
        assert!(!should_release_pending_action("AUTO", Some("MANUAL"), 1000, 1500));
        assert!(!should_release_pending_action("AUTO", None, 1000, 1500));
        assert!(!should_release_pending_action("AUTO", Some("AUTO"), 1000, 1000 + PENDING_ACTION_MAX_MS + 1));
        assert!(pending_action_expired(1000, 1000 + PENDING_ACTION_MAX_MS + 1));
    }
}
