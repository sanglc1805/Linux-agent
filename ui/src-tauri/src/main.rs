// Prevents an additional console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{File, OpenOptions};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use tauri::{Manager, RunEvent};

struct BackendProcess {
    child: Mutex<Option<Child>>,
}

fn project_root() -> PathBuf {
    // ui/src-tauri -> repository root
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .and_then(|path| path.parent())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
}

fn random_token() -> String {
    let mut bytes = [0u8; 24];
    if let Ok(mut file) = File::open("/dev/urandom") {
        if file.read_exact(&mut bytes).is_err() {
            bytes = [0u8; 24];
        }
    }
    if bytes.iter().all(|byte| *byte == 0) {
        let nanos = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|value| value.as_nanos())
            .unwrap_or(0);
        let process = std::process::id() as u128;
        let mixed = nanos ^ (process << 32) ^ 0x9e3779b97f4a7c15u128;
        for (index, byte) in bytes.iter_mut().enumerate() {
            *byte = ((mixed >> ((index % 16) * 8)) & 0xff) as u8 ^ (index as u8).wrapping_mul(31);
        }
    }
    bytes.iter().map(|byte| format!("{:02x}", byte)).collect()
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|listener| listener.local_addr())
        .map(|address| address.port())
        .unwrap_or(8765)
}

fn health_ok(port: u16) -> bool {
    let address = format!("127.0.0.1:{}", port)
        .parse()
        .ok();
    let Some(address) = address else {
        return false;
    };
    let Ok(mut stream) = TcpStream::connect_timeout(&address, Duration::from_millis(350)) else {
        return false;
    };
    let _ = stream.set_read_timeout(Some(Duration::from_millis(600)));
    let request = format!(
        "GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n",
        port
    );
    if stream.write_all(request.as_bytes()).is_err() {
        return false;
    }
    let mut response = String::new();
    let _ = stream.read_to_string(&mut response);
    response.starts_with("HTTP/1.1 200") || response.starts_with("HTTP/1.0 200")
}

fn spawn_backend(root: &PathBuf, port: u16, token: &str) -> Result<Child, String> {
    let venv_python = root.join(".venv").join("bin").join("python");
    let python: PathBuf = if venv_python.is_file() {
        venv_python
    } else {
        PathBuf::from("python3")
    };

    let log_path = std::env::temp_dir().join("linux-agent-ui-backend.log");
    let log_writer = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
        .map_err(|error| format!("cannot open backend log {}: {}", log_path.display(), error))?;
    let log_reader = log_writer
        .try_clone()
        .map_err(|error| format!("cannot duplicate log handle: {}", error))?;

    let child = Command::new(&python)
        .arg("-m")
        .arg("linux_agent.ui.app")
        .arg("--host")
        .arg("127.0.0.1")
        .arg("--port")
        .arg(port.to_string())
        .arg("--token")
        .arg(token)
        .current_dir(root)
        .env("LINUX_AGENT_UI_TOKEN", token)
        .env("PYTHONUNBUFFERED", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::from(log_writer))
        .stderr(Stdio::from(log_reader))
        .spawn()
        .map_err(|error| format!("failed to start {}: {}", python.display(), error))?;

    Ok(child)
}

fn main() {
    let root = project_root();
    let port = free_port();
    let token = random_token();

    tauri::Builder::default()
        .setup(move |app| {
            let child = spawn_backend(&root, port, &token)?;
            let backend = Arc::new(BackendProcess {
                child: Mutex::new(Some(child)),
            });
            app.manage(backend.clone());

            let handle = app.handle().clone();
            let url = format!("http://127.0.0.1:{}/#token={}", port, token);

            thread::spawn(move || {
                let deadline = Instant::now() + Duration::from_secs(45);
                let mut ready = false;
                let mut exited = false;
                while Instant::now() < deadline {
                    if health_ok(port) {
                        ready = true;
                        break;
                    }
                    if let Ok(mut guard) = backend.child.lock() {
                        if let Some(process) = guard.as_mut() {
                            if matches!(process.try_wait(), Ok(Some(_))) {
                                exited = true;
                                break;
                            }
                        }
                    }
                    thread::sleep(Duration::from_millis(200));
                }

                if let Some(window) = handle.get_webview_window("main") {
                    if ready {
                        if let Ok(parsed) = url.parse() {
                            let _ = window.navigate(parsed);
                        }
                        // Navigate happens on the webview's UI thread; wait briefly before showing.
                        thread::sleep(Duration::from_millis(350));
                    }
                    let _ = window.show();
                    let _ = window.set_focus();
                }

                if exited {
                    handle.exit(1);
                    return;
                }

                // Keep the desktop app tied to the lifetime of its local backend.
                loop {
                    thread::sleep(Duration::from_millis(500));
                    let exited = match backend.child.lock() {
                        Ok(mut guard) => match guard.as_mut() {
                            Some(process) => matches!(process.try_wait(), Ok(Some(_)) | Err(_)),
                            None => true,
                        },
                        Err(_) => true,
                    };
                    if exited {
                        handle.exit(1);
                        break;
                    }
                }
            });

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Linux Agent")
        .run(|app_handle, event| {
            if let RunEvent::Exit = event {
                if let Some(backend) = app_handle.try_state::<Arc<BackendProcess>>() {
                    if let Ok(mut guard) = backend.child.lock() {
                        if let Some(mut child) = guard.take() {
                            let _ = child.kill();
                            let _ = child.wait();
                        }
                    }
                }
            }
        });
}
