use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream, UdpSocket};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tauri::{AppHandle, Emitter, State};

const PROTOCOL_VERSION: u64 = 1;
const DISCOVERY_PORT: u16 = 47800;
const DEFAULT_TCP_PORT: u16 = 47801;
const MAX_LINE_BYTES: usize = 512;

#[derive(Default)]
struct Session {
    writer: Option<TcpStream>,
    generation: u64,
    address: Option<String>,
    name: Option<String>,
    role: Option<String>,
}

#[derive(Default)]
struct SharedState {
    session: Arc<Mutex<Session>>,
    next_id: Arc<Mutex<u64>>,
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

    let reader_state = Arc::clone(&state.session);
    let reader_app = app.clone();
    std::thread::spawn(move || {
        let mut reader = reader;
        loop {
            match read_line_bounded(&mut reader, 4096).and_then(|line| parse_line(&line)) {
                Ok(message) => {
                    let _ = reader_app.emit("gate://message", message);
                }
                Err(reason) => {
                    let current = if let Ok(mut session) = reader_state.lock() {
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
                        let _ = reader_app.emit("gate://connection", json!({ "connected": false, "reason": reason }));
                    }
                    break;
                }
            }
        }
    });

    let connected = json!({
        "connected": true,
        "address": target.to_string(),
        "name": name,
        "role": role,
        "state": reply.pointer("/payload/state").cloned().unwrap_or(Value::Null),
        "mode": reply.pointer("/payload/mode").cloned().unwrap_or(Value::Null),
    });
    let _ = app.emit("gate://connection", connected.clone());
    Ok(connected)
}

#[tauri::command]
fn disconnect_device(app: AppHandle, state: State<'_, SharedState>) -> Result<(), String> {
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
    let id = {
        let mut next = state.next_id.lock().map_err(|_| "Command ID state is unavailable".to_string())?;
        *next = next.wrapping_add(1);
        format!("gate-{}", *next)
    };
    let message = envelope(&message_type, json!(id), payload);
    let mut session = state.session.lock().map_err(|_| "Connection state is unavailable".to_string())?;
    let stream = session.writer.as_mut().ok_or_else(|| "Not connected to a device".to_string())?;
    write_message(stream, &message)?;
    Ok(id)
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .manage(SharedState::default())
        .invoke_handler(tauri::generate_handler![
            discover_devices,
            connect_device,
            disconnect_device,
            send_command,
            connection_info
        ])
        .run(tauri::generate_context!())
        .expect("error while running Pneumonic Gate");
}
