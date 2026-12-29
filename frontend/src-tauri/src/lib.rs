use std::sync::Arc;
use std::time::Duration;
use tauri::menu::{MenuBuilder, MenuItemBuilder};
use tauri::tray::TrayIconBuilder;
use tauri::Manager;
use tauri_plugin_autostart::MacosLauncher;
use tokio::sync::Mutex;

const OLLAMA_PORT: u16 = 11434;
#[cfg(not(all(target_os = "windows", target_arch = "aarch64")))]
const DESKTOP_UV_SYNC_COMMAND: &str =
    "uv sync --extra desktop --extra inference-cloud --extra inference-google --group desktop-native --inexact";
#[cfg(all(target_os = "windows", target_arch = "aarch64"))]
const DESKTOP_UV_SYNC_COMMAND: &str =
    "uv sync --python cpython-3.12-windows-x86_64-none --extra desktop --extra inference-cloud --extra inference-google --group desktop-native --inexact";

/// The context window the engine asks Ollama for (`engine/ollama.py`, `JARVIS_NUM_CTX`).
const ENGINE_NUM_CTX: u32 = 16384;

/// The environment of the Ollama this app starts. The engine's own calls and any other client
/// would get the server's default window (about 4k tokens), so the server gets the window the
/// engine itself uses (research asks for it per request too, see `standalone_research_env`).
fn ollama_serve_env(port: u16, jarvis_num_ctx: Option<&str>) -> Vec<(&'static str, String)> {
    let window = jarvis_num_ctx
        .and_then(|v| v.trim().parse::<u32>().ok())
        .filter(|n| *n > 0)
        .unwrap_or(ENGINE_NUM_CTX);
    vec![
        ("OLLAMA_HOST", format!("127.0.0.1:{port}")),
        ("OLLAMA_CONTEXT_LENGTH", window.to_string()),
    ]
}

/// Small, fast model used when startup needs a default Ollama tag.
const STARTUP_MODEL: &str = "qwen3.5:4b";

/// Tiny fallback model if even the startup model can't be pulled.
const FALLBACK_MODEL: &str = "qwen3:0.6b";

/// Qwen3.5 model variants, ordered smallest to largest.
/// Each entry is (ollama_tag, approximate_download_size_gb, min_ram_gb).
const QWEN35_MODELS: &[(&str, f64, f64)] = &[
    ("qwen3.5:0.8b", 1.0, 4.0),
    ("qwen3.5:2b", 2.7, 6.0),
    ("qwen3.5:4b", 3.4, 8.0),
    ("qwen3.5:9b", 6.6, 12.0),
    ("qwen3.5:27b", 17.0, 24.0),
    ("qwen3.5:35b", 24.0, 32.0),
    ("qwen3.5:122b", 81.0, 96.0),
];

/// Get total system RAM in GB.
fn total_ram_gb() -> f64 {
    #[cfg(target_os = "macos")]
    {
        use std::process::Command;
        if let Ok(output) = Command::new("sysctl").args(["-n", "hw.memsize"]).output() {
            if let Ok(s) = String::from_utf8(output.stdout) {
                if let Ok(bytes) = s.trim().parse::<u64>() {
                    return bytes as f64 / (1024.0 * 1024.0 * 1024.0);
                }
            }
        }
    }
    #[cfg(target_os = "linux")]
    {
        if let Ok(contents) = std::fs::read_to_string("/proc/meminfo") {
            for line in contents.lines() {
                if line.starts_with("MemTotal:") {
                    if let Some(kb_str) = line.split_whitespace().nth(1) {
                        if let Ok(kb) = kb_str.parse::<u64>() {
                            return kb as f64 / (1024.0 * 1024.0);
                        }
                    }
                }
            }
        }
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        use std::process::Command;
        // wmic is gone from current Windows 11 builds; CIM through PowerShell is what replaces
        // it. CREATE_NO_WINDOW, or a console flashes up behind the app on every start.
        if let Ok(output) = Command::new("powershell")
            .args([
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "(Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize",
            ])
            .creation_flags(0x0800_0000)
            .output()
        {
            if let Some(kb) = windows_total_memory_kb(&String::from_utf8_lossy(&output.stdout)) {
                return kb as f64 / (1024.0 * 1024.0);
            }
        }
    }
    8.0
}

/// `TotalVisibleMemorySize` in KB from PowerShell's output: the first line that is a whole
/// number, so a profile banner or a blank line before it is skipped.
#[cfg_attr(not(target_os = "windows"), allow(dead_code))]
fn windows_total_memory_kb(stdout: &str) -> Option<u64> {
    stdout
        .lines()
        .find_map(|line| line.trim().parse::<u64>().ok())
        .filter(|kb| *kb > 0)
}

/// Return the Qwen3.5 models that fit in `ram_gb`, smallest first.
fn models_that_fit_in(ram_gb: f64) -> Vec<&'static str> {
    QWEN35_MODELS
        .iter()
        .filter(|(_, _, min_ram)| ram_gb >= *min_ram)
        .map(|(tag, _, _)| *tag)
        .collect()
}

/// The default local model: the second-largest Qwen3.5 model that fits in
/// `ram_gb`. Falls back to the only fitting model, or FALLBACK_MODEL if none
/// fit. Deliberately NOT the largest — leaves RAM headroom for the OS/app.
fn default_local_model(ram_gb: f64) -> &'static str {
    let fitting = models_that_fit_in(ram_gb);
    match fitting.len() {
        0 => FALLBACK_MODEL,
        1 => fitting[0],
        n => fitting[n - 2],
    }
}

/// A resolved boot plan derived purely from the inference config + RAM.
/// Pure and side-effect-free so it can be unit-tested without spawning
/// processes or touching the network.
#[derive(Debug, Clone, PartialEq, Eq)]
struct BootPlan {
    /// Whether to start and wait for the bundled Ollama.
    launch_ollama: bool,
    /// The preferred Ollama model (None for custom endpoints).
    model_to_pull: Option<String>,
    /// Optional `(engine_key, bare_host)` override for a custom endpoint,
    /// e.g. `("lmstudio", "http://localhost:1234")`. Written into
    /// config.toml in the app's engine home so `jarvis serve` picks it up.
    engine_host: Option<(String, String)>,
    /// Args appended after `uv run jarvis serve --port <port>`.
    serve_args: Vec<String>,
    /// The model is on another person's computer (a guest build's door), which may
    /// be off: start without it and wait for it, instead of failing setup.
    door_optional: bool,
}

/// Default OpenAI-compatible engine key used when a custom endpoint config
/// omits one (LM Studio is the canonical local server).
const CUSTOM_FALLBACK_ENGINE: &str = "lmstudio";

/// Decide what to launch/pull/serve from the inference config + system RAM.
/// Pure: no I/O, no spawning.
/// A guest build leaves the agent to `[server] agent` (the orchestrator by
/// default): `--agent` on the command line would override it.
fn boot_plan(cfg: &InferenceConfig, ram_gb: f64, guest: bool) -> BootPlan {
    let mut plan = match cfg.kind {
        SourceKind::Ollama => {
            let model = cfg
                .model
                .clone()
                .unwrap_or_else(|| default_local_model(ram_gb).to_string());
            BootPlan {
                launch_ollama: true,
                model_to_pull: Some(model.clone()),
                engine_host: None,
                serve_args: vec!["--engine".into(), "ollama".into(), "--model".into(), model],
                door_optional: false,
            }
        }
        SourceKind::Custom => {
            let engine = cfg
                .engine
                .clone()
                .unwrap_or_else(|| CUSTOM_FALLBACK_ENGINE.to_string());
            // Record (engine_key, bare_host) only when a host is configured, so
            // boot can write `[engine.<key>] host = ...` into config.toml. An
            // empty host is dropped (no override).
            let engine_host = cfg
                .host
                .clone()
                .filter(|h| !h.is_empty())
                .map(|h| (engine.clone(), h));
            // `model` may be empty if the config is malformed; `jarvis serve`
            // surfaces a clear error then (there is no universal default model
            // for an arbitrary endpoint).
            let model = cfg.model.clone().unwrap_or_default();
            BootPlan {
                launch_ollama: false,
                model_to_pull: None,
                engine_host,
                serve_args: vec!["--engine".into(), engine, "--model".into(), model],
                door_optional: false,
            }
        }
    };
    if guest {
        plan.door_optional = true;
        plan.serve_args.push("--allow-engine-down".into());
    } else {
        plan.serve_args.extend(["--agent".into(), "orchestrator".into()]);
    }
    plan
}

/// What says `jarvis serve` is up. `/health` also asks the model, which is 503
/// while an optional door is off; `/livez` answers once the process serves.
fn ready_path(plan: &BootPlan) -> &'static str {
    if plan.door_optional {
        "/livez"
    } else {
        "/health"
    }
}

/// The port the engine this app starts listens on, decided once: our own engine from an
/// earlier run (named by `desktop-engine.json`), else 8000, else any free port, so a machine that
/// already runs its own engine on 8000 is never attached to.
fn jarvis_port() -> u16 {
    static PORT: std::sync::OnceLock<u16> = std::sync::OnceLock::new();
    *PORT.get_or_init(|| {
        let state = std::fs::read_to_string(engine_state_path()).ok();
        let bind_8000 = std::net::TcpListener::bind(("127.0.0.1", 8000)).is_ok();
        decide_port(state.as_deref(), engine_pid_alive, bind_8000, || {
            std::net::TcpListener::bind(("127.0.0.1", 0))
                .and_then(|l| l.local_addr())
                .map(|a| a.port())
                .unwrap_or(8000)
        })
    })
}

/// Where the app records the engine it spawned (`{"pid", "port"}`), so a later launch
/// finds it again if the app crashed and left it running.
fn engine_state_path() -> std::path::PathBuf {
    app_engine_home().join("desktop-engine.json")
}

/// Atomic: temp file, then rename.
fn write_engine_state_at(path: &std::path::Path, pid: u32, port: u16) -> Result<(), String> {
    let tmp = path.with_extension("json.tmp");
    let body = serde_json::json!({ "pid": pid, "port": port }).to_string();
    std::fs::write(&tmp, body + "\n")
        .and_then(|_| std::fs::rename(&tmp, path))
        .map_err(|e| format!("Could not record the engine: {e}"))
}

/// Pure port decision over `desktop-engine.json`'s text, a pid check, whether 8000 binds and a
/// free-port source.
fn decide_port(
    server_json: Option<&str>,
    alive: impl Fn(u32) -> bool,
    bind_8000_ok: bool,
    free_port: impl FnOnce() -> u16,
) -> u16 {
    let ours = server_json
        .and_then(recorded_engine)
        .and_then(|(pid, port)| (port != 0 && alive(pid)).then_some(port));
    match ours {
        Some(port) => port,
        None if bind_8000_ok => 8000,
        None => free_port(),
    }
}

/// `desktop-engine.json`'s `(pid, port)`.
fn recorded_engine(text: &str) -> Option<(u32, u16)> {
    let v = serde_json::from_str::<serde_json::Value>(text).ok()?;
    let pid = u32::try_from(v.get("pid")?.as_u64()?).ok()?;
    let port = u16::try_from(v.get("port")?.as_u64()?).ok()?;
    Some((pid, port))
}

/// Whether `pid` still runs the engine this app spawned: `jarvis serve` with this app's
/// OPENJARVIS_HOME, so a recycled pid, or a person's own `jarvis serve`, reads as not ours.
fn engine_pid_alive(pid: u32) -> bool {
    engine_pid_alive_in(pid, &app_engine_home())
}

#[cfg(target_os = "linux")]
fn engine_pid_alive_in(pid: u32, home: &std::path::Path) -> bool {
    let cmd = std::fs::read(format!("/proc/{pid}/cmdline")).unwrap_or_default();
    let env = std::fs::read(format!("/proc/{pid}/environ")).unwrap_or_default();
    use std::os::unix::ffi::OsStrExt;
    let want = [b"OPENJARVIS_HOME=".as_slice(), home.as_os_str().as_bytes()].concat();
    is_engine_cmdline(&String::from_utf8_lossy(&cmd).replace('\0', " "))
        && env.split(|b| *b == 0).any(|v| v == want.as_slice())
}

/// `ps e` appends the environment to the command line (own processes only).
#[cfg(target_os = "macos")]
fn engine_pid_alive_in(pid: u32, home: &std::path::Path) -> bool {
    let want = format!("OPENJARVIS_HOME={}", home.display());
    std::process::Command::new("ps")
        .args(["eww", "-p", &pid.to_string(), "-o", "command="])
        .output()
        .map(|o| {
            let line = String::from_utf8_lossy(&o.stdout);
            o.status.success() && is_engine_cmdline(&line) && has_env_word(&line, &want)
        })
        .unwrap_or(false)
}

/// Windows: the job object ends the engine with the app, even on a crash, so a record is always stale.
#[cfg(not(any(target_os = "linux", target_os = "macos")))]
fn engine_pid_alive_in(_pid: u32, _home: &std::path::Path) -> bool {
    false
}

/// `ps eww` joins the environment with single spaces, and macOS's engine home holds one
/// ("Application Support"): match `want` whole, bounded by a space or the line's ends.
#[cfg_attr(not(target_os = "macos"), allow(dead_code))]
fn has_env_word(line: &str, want: &str) -> bool {
    let line = line.trim_end();
    line.match_indices(want).any(|(i, _)| {
        let end = i + want.len();
        (i == 0 || line[..i].ends_with(' ')) && (end == line.len() || line[end..].starts_with(' '))
    })
}

/// The spawn is `uv run … jarvis serve --port N`.
#[cfg_attr(not(any(target_os = "linux", target_os = "macos")), allow(dead_code))]
fn is_engine_cmdline(cmd: &str) -> bool {
    let words: Vec<&str> = cmd.split_whitespace().collect();
    words.windows(2).any(|w| w == ["jarvis", "serve"])
}

/// Tauri's app data dir for `com.openjarvis.desktop`, plus `engine`, computed without an
/// AppHandle. The engine's home for everything this app owns.
fn app_engine_home() -> std::path::PathBuf {
    let os = if cfg!(windows) {
        "windows"
    } else if cfg!(target_os = "macos") {
        "macos"
    } else {
        "linux"
    };
    app_engine_home_for(
        os,
        std::env::var("XDG_DATA_HOME").ok().as_deref(),
        std::env::var("APPDATA").ok().as_deref(),
        &home_dir(),
    )
}

fn app_engine_home_for(
    os: &str,
    xdg_data_home: Option<&str>,
    appdata: Option<&str>,
    home: &str,
) -> std::path::PathBuf {
    let base = match os {
        "windows" => std::path::PathBuf::from(appdata.unwrap_or("")),
        "macos" => std::path::PathBuf::from(home).join("Library/Application Support"),
        _ => match xdg_data_home.filter(|d| !d.is_empty()) {
            Some(dir) => std::path::PathBuf::from(dir),
            None => std::path::PathBuf::from(home).join(".local/share"),
        },
    };
    base.join("com.openjarvis.desktop").join("engine")
}

/// An earlier app version saved its source in the machine-wide `~/.openjarvis`. Copy only
/// `inference.json` (never a database: on a machine with its own engine those are the
/// owner's private memory; keys live in the OS keychain), never over a choice already made
/// here, and never touch the old place. A door source also gets its guest tool restrictions.
fn migrate_legacy_inference_at(
    old_home: &std::path::Path,
    new_home: &std::path::Path,
) -> Result<bool, String> {
    let old = old_home.join("inference.json");
    let new = new_home.join("inference.json");
    if new.exists() || !old.is_file() {
        return Ok(false);
    }
    let text = std::fs::read_to_string(&old).map_err(|e| format!("Could not read {}: {e}", old.display()))?;
    std::fs::create_dir_all(new_home).map_err(|e| format!("Could not create {}: {e}", new_home.display()))?;
    if let Some(profile) = parse_configured_inference_config(&text)
        .as_ref()
        .and_then(saved_door_profile)
    {
        write_guest_tools_at(&profile, &new_home.join("config.toml"))?;
    }
    let tmp = new.with_extension("json.tmp");
    std::fs::write(&tmp, text)
        .and_then(|_| std::fs::rename(&tmp, &new))
        .map_err(|e| format!("Could not write {}: {e}", new.display()))?;
    Ok(true)
}

/// Get the user home directory, handling both Unix (HOME) and Windows (USERPROFILE).
fn home_dir() -> String {
    std::env::var("HOME")
        .or_else(|_| std::env::var("USERPROFILE"))
        .unwrap_or_default()
}

/// Where the installer put its resources (`bin/`, `wheels/`, `engine/`): beside the exe on
/// Windows; on Linux Tauri's deb and AppImage put them in `<prefix>/lib/<productName>`,
/// one level above the exe's `bin/`.
fn bundle_dir() -> Option<std::path::PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let dir = exe.parent()?;
    #[cfg(target_os = "linux")]
    if let Some(lib) = dir.parent().map(|p| p.join("lib/Pronis")).filter(|p| p.is_dir()) {
        return Some(lib);
    }
    Some(dir.to_path_buf())
}

/// `bin/<name>` in the bundle, when the installer shipped one.
fn bundled_bin(name: &str) -> Option<String> {
    let file = if cfg!(target_os = "windows") {
        format!("{name}.exe")
    } else {
        name.to_string()
    };
    let path = bundle_dir()?.join("bin").join(file);
    path.exists().then(|| path.to_string_lossy().into_owned())
}

/// The Ollama shipped in the installer. Tauri puts the Windows sidecar beside the
/// desktop executable with its lib/ollama runners; Linux carries Ollama's own
/// bin/ + lib/ollama tree as `ollama/` in the bundle.
fn bundled_ollama() -> Option<String> {
    #[cfg(target_os = "windows")]
    let path = std::env::current_exe().ok()?.parent()?.join("ollama.exe");
    #[cfg(not(target_os = "windows"))]
    let path = bundle_dir()?.join("ollama").join("bin").join("ollama");
    path.is_file().then(|| path.to_string_lossy().into_owned())
}

fn resolve_bin(name: &str) -> String {
    let home = home_dir();

    // Prefer the bundled Ollama over an unrelated install on PATH: a laptop that ran
    // only the installer has no other, and its runners are the ones bundled with it.
    if name == "ollama" {
        if let Some(bundled) = bundled_ollama() {
            return bundled;
        }
    }

    #[cfg(not(target_os = "windows"))]
    let candidates = vec![
        format!("/opt/homebrew/bin/{name}"),
        format!("{home}/.local/bin/{name}"),
        format!("{home}/.cargo/bin/{name}"),
        format!("/usr/local/bin/{name}"),
        format!("/usr/bin/{name}"),
    ];

    #[cfg(target_os = "windows")]
    let candidates = {
        let localappdata = std::env::var("LOCALAPPDATA").unwrap_or_default();
        let programfiles = std::env::var("ProgramFiles").unwrap_or_default();
        let programfiles_x86 = std::env::var("ProgramFiles(x86)").unwrap_or_default();
        vec![
            // Git for Windows — standard install paths
            format!("{programfiles}\\Git\\cmd\\{name}.exe"),
            format!("{programfiles_x86}\\Git\\cmd\\{name}.exe"),
            format!("{localappdata}\\Programs\\Git\\cmd\\{name}.exe"),
            // Scoop package manager
            format!("{home}\\scoop\\shims\\{name}.exe"),
            // Cargo, local bin
            format!("{home}\\.cargo\\bin\\{name}.exe"),
            format!("{home}\\.local\\bin\\{name}.exe"),
            // Generic program locations
            format!("{localappdata}\\Programs\\{name}\\{name}.exe"),
            format!("{programfiles}\\{name}\\{name}.exe"),
            // Ollama installs to LOCALAPPDATA on Windows
            format!("{localappdata}\\Programs\\Ollama\\{name}.exe"),
            // uv installs via pip/pipx
            format!("{home}\\AppData\\Roaming\\Python\\Scripts\\{name}.exe"),
        ]
    };

    for path in &candidates {
        if std::path::Path::new(path).exists() {
            return path.clone();
        }
    }

    // A guest installer carries a pinned uv in bin/ beside the exe, so a laptop
    // that ran only the installer still finds one.
    if let Some(bundled) = bundled_bin(name) {
        return bundled;
    }

    // Fallback: ask the OS to find it on PATH.
    // On Windows this uses `where.exe`, on Unix `which`.
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        // CREATE_NO_WINDOW: this runs on every boot (cargo is looked up), and each
        // lookup otherwise flashes a console.
        if let Ok(output) = std::process::Command::new("where")
            .arg(format!("{name}.exe"))
            .creation_flags(0x0800_0000)
            .output()
        {
            if output.status.success() {
                let stdout = String::from_utf8_lossy(&output.stdout);
                if let Some(first_line) = stdout.lines().next() {
                    let p = first_line.trim();
                    if !p.is_empty() && std::path::Path::new(p).exists() {
                        return p.to_string();
                    }
                }
            }
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        if let Ok(output) = std::process::Command::new("which").arg(name).output() {
            if output.status.success() {
                let stdout = String::from_utf8_lossy(&output.stdout);
                if let Some(first_line) = stdout.lines().next() {
                    let p = first_line.trim();
                    if !p.is_empty() && std::path::Path::new(p).exists() {
                        return p.to_string();
                    }
                }
            }
        }
    }

    name.to_string()
}

/// Find the OpenJarvis project root (contains pyproject.toml).
/// Checks OPENJARVIS_ROOT env var, the checkout beside the executable,
/// then walks up from the executable. A build that carries its engine then uses
/// only ~/OpenJarvis; any other build probes common clone locations.
fn find_project_root() -> Option<std::path::PathBuf> {
    // 1. Explicit env var override
    if let Ok(root) = std::env::var("OPENJARVIS_ROOT") {
        let path = std::path::PathBuf::from(&root);
        if path.join("pyproject.toml").exists() {
            return Some(path);
        }
    }

    // 2. Find the checkout associated with this executable before considering
    //    unrelated clones elsewhere on the machine.
    if let Ok(exe) = std::env::current_exe() {
        if let Some(root) = project_root_near_executable(&exe) {
            return Some(root);
        }
    }

    let home = home_dir();

    // 3. A build that carries its engine installs it in ~/OpenJarvis: an OpenJarvis clone
    //    elsewhere on the machine is another engine, without the tools this app ships.
    if bundle_dir()
        .map(|p| p.join("engine"))
        .as_deref()
        .and_then(read_stamp)
        .is_some()
    {
        return bundled_engine_root(&home);
    }

    // 4. Fallback: well-known direct paths
    let direct = [
        format!("{home}/OpenJarvis"),
        format!("{home}/projects/hazy/OpenJarvis"),
        format!("{home}/projects/OpenJarvis"),
        format!("{home}/src/OpenJarvis"),
        format!("{home}/Documents/OpenJarvis"),
        format!("{home}/Desktop/OpenJarvis"),
        format!("{home}/Developer/OpenJarvis"),
        format!("{home}/dev/OpenJarvis"),
        format!("{home}/Code/OpenJarvis"),
        format!("{home}/code/OpenJarvis"),
        format!("{home}/repos/OpenJarvis"),
        format!("{home}/github/OpenJarvis"),
    ];
    for p in &direct {
        let path = std::path::PathBuf::from(p);
        if path.join("pyproject.toml").exists() {
            return Some(path);
        }
    }

    // 5. Shallow scan: look for OpenJarvis one level inside common parent dirs.
    //    This catches clones like ~/Documents/my-stuff/OpenJarvis without
    //    needing to enumerate every possible intermediate folder.
    let scan_parents = [
        format!("{home}/Documents"),
        format!("{home}/Desktop"),
        format!("{home}/Developer"),
        format!("{home}/projects"),
        format!("{home}/repos"),
        format!("{home}/src"),
        format!("{home}/Code"),
        format!("{home}/code"),
        format!("{home}/dev"),
        format!("{home}/github"),
    ];
    for parent in &scan_parents {
        let parent_path = std::path::PathBuf::from(parent);
        if let Ok(entries) = std::fs::read_dir(&parent_path) {
            for entry in entries.flatten() {
                let candidate = entry.path().join("OpenJarvis");
                if candidate.join("pyproject.toml").exists() {
                    return Some(candidate);
                }
                // Also check if the entry itself is OpenJarvis (case-insensitive match)
                if let Some(name) = entry.file_name().to_str() {
                    if name.eq_ignore_ascii_case("openjarvis")
                        && entry.path().join("pyproject.toml").exists()
                    {
                        return Some(entry.path());
                    }
                }
            }
        }
    }

    None
}

/// The engine a bundle-carrying build runs: the copy it installed in `~/OpenJarvis`, if any.
fn bundled_engine_root(home: &str) -> Option<std::path::PathBuf> {
    let own = std::path::PathBuf::from(home).join("OpenJarvis");
    own.join("pyproject.toml").exists().then_some(own)
}

fn project_root_near_executable(exe: &std::path::Path) -> Option<std::path::PathBuf> {
    let exe_dir = exe.parent()?;

    if exe_dir.join("pyproject.toml").is_file() {
        return Some(exe_dir.to_path_buf());
    }

    // The Windows installer places the desktop executable in Pronis/ and
    // clones the matching Python backend into Pronis/src/.
    let installed_checkout = exe_dir.join("src");
    if installed_checkout.join("pyproject.toml").is_file() {
        return Some(installed_checkout);
    }

    // Development builds and app bundles may sit inside the checkout.
    let mut dir = exe_dir.parent();
    for _ in 1..8 {
        let current = dir?;
        if current.join("pyproject.toml").is_file() {
            return Some(current.to_path_buf());
        }
        dir = current.parent();
    }

    None
}

// ---------------------------------------------------------------------------
// BackendManager — owns the Ollama + Jarvis server child processes
// ---------------------------------------------------------------------------

struct ChildHandle {
    child: tokio::process::Child,
}

impl ChildHandle {
    async fn kill(&mut self) {
        let _ = self.child.kill().await;
    }

    /// Stop a child spawned with `in_own_group`: SIGTERM to its whole group, a grace period,
    /// SIGKILL to the group, then the child itself. `uv run` does not forward a kill, so
    /// killing only the child orphaned the engine behind it.
    async fn stop_group(&mut self, grace: Duration) {
        #[cfg(unix)]
        if let Some(pgid) = self.child.id() {
            let _ = run_group_signal("TERM", pgid);
            let deadline = tokio::time::Instant::now() + grace;
            while matches!(self.child.try_wait(), Ok(None)) && tokio::time::Instant::now() < deadline {
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
            // Also reaches a grandchild that outlived the leader (the group lives while it does).
            let _ = run_group_signal("KILL", pgid);
        }
        let _ = grace;
        self.kill().await;
    }
}

/// `kill -<sig> -- -<pgid>`: the arguments that signal a whole process group.
#[cfg(unix)]
fn group_signal_args(sig: &str, pgid: u32) -> Vec<String> {
    vec![format!("-{sig}"), "--".into(), format!("-{pgid}")]
}

#[cfg(not(target_os = "windows"))]
fn run_group_signal(sig: &str, pgid: u32) -> bool {
    std::process::Command::new("kill")
        .args(group_signal_args(sig, pgid))
        .stderr(std::process::Stdio::null())
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

/// An engine an earlier run left behind (the app crashed) that this run attached to and never
/// spawned: its group is ended too, so quitting stops it.
async fn stop_recorded_engine(grace: Duration) {
    #[cfg(unix)]
    {
        let Some((pid, _)) = std::fs::read_to_string(engine_state_path())
            .ok()
            .as_deref()
            .and_then(recorded_engine)
        else {
            return;
        };
        if !engine_pid_alive(pid) {
            return;
        }
        // The spawn made the engine its own group leader, so its pid is the group id.
        let _ = run_group_signal("TERM", pid);
        let deadline = tokio::time::Instant::now() + grace;
        while engine_pid_alive(pid) && tokio::time::Instant::now() < deadline {
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        // Also reaches a grandchild still running after the leader exited, as `stop_group` does.
        let _ = run_group_signal("KILL", pid);
    }
    #[cfg(not(unix))]
    let _ = grace;
}

/// Put the child in its own process group (Unix), so `stop_group` can end the whole tree.
fn in_own_group(cmd: &mut tokio::process::Command) {
    #[cfg(unix)]
    cmd.process_group(0);
    #[cfg(not(unix))]
    let _ = cmd;
}

/// Spawn a subprocess whose lifetime cannot escape the async operation that
/// created it.  Tokio's default is `kill_on_drop(false)`, which means aborting
/// the boot task in the small window between `spawn()` and storing the child in
/// `BackendManager` would detach it.  The same default also lets one-shot boot
/// commands (`git clone`, `uv sync`, extension verification) continue after a
/// source reset.  Every subprocess on the boot path must opt in here (or call
/// `kill_on_drop(true)` before `output()`).
fn spawn_owned_child(cmd: &mut tokio::process::Command) -> std::io::Result<tokio::process::Child> {
    cmd.kill_on_drop(true);
    cmd.spawn()
}

/// Windows: `child` and every process it starts die when the app does, however
/// it ends (quit, crash, an installer closing it). Killing `uv.exe` alone left
/// its grandchild `jarvis serve` on the port, and the next start attached to
/// that old engine (staff feedback 2026-11-08). One job for the app's lifetime;
/// its handle is never closed, so Windows closes it, and kills the tree, on exit.
/// shortcut: assigned just after spawn, so a process uv started in that instant
/// would escape; uv resolves the environment first. Spawn suspended if seen.
#[cfg(windows)]
fn kill_with_app(child: &tokio::process::Child) {
    use std::sync::OnceLock;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    static JOB: OnceLock<usize> = OnceLock::new();
    let job = *JOB.get_or_init(|| unsafe {
        let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return 0;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let set = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &info as *const _ as *const std::ffi::c_void,
            std::mem::size_of_val(&info) as u32,
        );
        if set == 0 {
            return 0;
        }
        job as usize
    });
    let assigned = match child.raw_handle() {
        Some(handle) if job != 0 => unsafe {
            AssignProcessToJobObject(job as _, handle as _) != 0
        },
        _ => false,
    };
    if !assigned {
        eprintln!(
            "Warning: the engine is not tied to the app ({}); it may outlive it",
            std::io::Error::last_os_error()
        );
    }
}

/// Rolling buffer holding the most recent ~16 KB of jarvis stderr.
///
/// Populated by a background drainer task spawned at boot so the pipe
/// never fills and back-pressures `jarvis serve`; consumed by the boot
/// path when surfacing failure messages.
type StderrTail = Arc<Mutex<Vec<u8>>>;

const STDERR_TAIL_LIMIT: usize = 16 * 1024;

struct BackendManager {
    ollama: Option<ChildHandle>,
    jarvis: Option<ChildHandle>,
    jarvis_stderr_tail: StderrTail,
    boot_task: Option<tauri::async_runtime::JoinHandle<()>>,
}

impl Default for BackendManager {
    fn default() -> Self {
        Self {
            ollama: None,
            jarvis: None,
            jarvis_stderr_tail: Arc::new(Mutex::new(Vec::new())),
            boot_task: None,
        }
    }
}

impl BackendManager {
    async fn stop_all(&mut self) {
        if let Some(task) = self.boot_task.take() {
            task.abort();
            // `abort()` only requests cancellation.  Await it before touching
            // children or returning so the boot future has dropped any local,
            // not-yet-registered child and cannot write config after reset.
            let _ = task.await;
        }
        if let Some(ref mut h) = self.jarvis {
            h.stop_group(Duration::from_secs(5)).await;
        } else {
            stop_recorded_engine(Duration::from_secs(5)).await;
        }
        self.jarvis = None;
        let _ = std::fs::remove_file(engine_state_path());
        if let Some(ref mut h) = self.ollama {
            h.kill().await;
        }
        self.ollama = None;
    }
}

type SharedBackend = Arc<Mutex<BackendManager>>;

/// Spawn exactly one tracked boot task. Keeping its handle lets recovery
/// abort an in-flight endpoint check/model download before killing children.
async fn start_managed_boot(backend: SharedBackend, status: SharedStatus) {
    let mut manager = backend.lock().await;
    if let Some(task) = manager.boot_task.take() {
        task.abort();
        let _ = task.await;
    }
    let task_backend = backend.clone();
    let task = tauri::async_runtime::spawn(boot_backend(task_backend, status));
    manager.boot_task = Some(task);
}

// ---------------------------------------------------------------------------
// Setup status (reported to frontend)
// ---------------------------------------------------------------------------

#[derive(serde::Serialize, Clone)]
struct SetupStatus {
    phase: String,
    detail: String,
    ollama_ready: bool,
    server_ready: bool,
    model_ready: bool,
    error: Option<String>,
    /// "unconfigured" | "ollama" | "custom" — lets the setup UI choose
    /// between the consent screen and source-aware progress labels.
    source: String,
    /// A fresh desktop install must collect an explicit source choice before
    /// any inference process is allowed to start.
    requires_source: bool,
}

impl Default for SetupStatus {
    fn default() -> Self {
        Self {
            phase: "awaiting_source".into(),
            detail: "Choose where OpenJarvis should run models.".into(),
            ollama_ready: false,
            server_ready: false,
            model_ready: false,
            error: None,
            source: "unconfigured".into(),
            requires_source: true,
        }
    }
}

impl SetupStatus {
    fn starting(cfg: &InferenceConfig) -> Self {
        Self {
            phase: "starting".into(),
            detail: "Initializing...".into(),
            source: match cfg.kind {
                SourceKind::Ollama => "ollama",
                SourceKind::Custom => "custom",
            }
            .into(),
            requires_source: false,
            ..Self::default()
        }
    }
}

type SharedStatus = Arc<Mutex<SetupStatus>>;

// ---------------------------------------------------------------------------
// Health-check helpers
// ---------------------------------------------------------------------------

async fn wait_for_url(url: &str, timeout: Duration) -> bool {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
        .unwrap();
    let deadline = tokio::time::Instant::now() + timeout;
    while tokio::time::Instant::now() < deadline {
        if let Ok(resp) = client.get(url).send().await {
            if resp.status().is_success() {
                return true;
            }
        }
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
    false
}

/// True if a custom OpenAI-compatible endpoint answers at all (any HTTP
/// status counts — even a 404 proves the server is up). `host` is the bare
/// base URL; we probe `<host>/v1/models`.
async fn endpoint_reachable(host: &str, timeout: Duration) -> bool {
    let client = match reqwest::Client::builder()
        .timeout(Duration::from_secs(3))
        .build()
    {
        Ok(c) => c,
        Err(_) => return false,
    };
    let url = format!("{}/v1/models", host.trim_end_matches('/'));
    let deadline = tokio::time::Instant::now() + timeout;
    while tokio::time::Instant::now() < deadline {
        if client.get(&url).send().await.is_ok() {
            return true;
        }
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
    false
}

/// Outcome of waiting for `jarvis serve` to become healthy.
///
/// Unlike [`wait_for_url`] this differentiates "server is up but degraded"
/// (HTTP 503 — usually inference engine failed to load) from "server never
/// came up" and from "child process died before serving anything", because
/// each needs a different user-facing message.
#[derive(Debug)]
enum JarvisStartResult {
    /// `/health` returned 2xx.
    Ready,
    /// Server replied 503. The body is the actionable message (typically
    /// "engine not ready" or a model-load error).
    ServiceUnavailable(String),
    /// The `jarvis serve` child exited before `/health` returned 2xx.
    EarlyExit { code: Option<i32>, stderr: String },
    /// Deadline elapsed without ever seeing 2xx or an early exit.
    Timeout,
}

/// Spawn a detached task that continuously drains `jarvis serve`'s
/// stderr into a rolling tail buffer.
///
/// We MUST keep reading stderr for as long as the child runs — `jarvis
/// serve` is chatty (engine load progress, request logs), and the OS
/// pipe buffer is small (4 KB on Windows, 64 KB on Linux). Once full,
/// the child's next stderr write blocks indefinitely and the server
/// hangs mid-operation. The drainer reads in chunks and keeps only the
/// last `STDERR_TAIL_LIMIT` bytes — enough to surface a tail trace if
/// the child later dies, without unbounded memory growth.
///
/// Returns immediately after spawning the task; the task ends naturally
/// when the child closes stderr (i.e. exits).
fn spawn_jarvis_stderr_drainer(mut stderr: tokio::process::ChildStderr, tail: StderrTail) {
    use tokio::io::AsyncReadExt;
    tokio::spawn(async move {
        let mut buf = vec![0u8; 4096];
        loop {
            match stderr.read(&mut buf).await {
                Ok(0) => break,  // EOF — child closed stderr
                Err(_) => break, // pipe broke — also done
                Ok(n) => {
                    let mut t = tail.lock().await;
                    t.extend_from_slice(&buf[..n]);
                    if t.len() > STDERR_TAIL_LIMIT {
                        let drop_n = t.len() - STDERR_TAIL_LIMIT;
                        t.drain(..drop_n);
                    }
                }
            }
        }
    });
}

/// Read whatever the stderr drainer has buffered so far.
///
/// Safe to call at any time; returns an empty string before the
/// drainer has seen any bytes. Trimmed.
async fn read_jarvis_stderr_tail(backend: &SharedBackend) -> String {
    let tail = backend.lock().await.jarvis_stderr_tail.clone();
    let bytes = tail.lock().await.clone();
    String::from_utf8_lossy(&bytes).trim().to_string()
}

/// Poll `jarvis serve` health, watching the child process state so we
/// never wait 10 minutes for a process that crashed in the first second.
async fn wait_for_jarvis_health(
    url: &str,
    timeout: Duration,
    backend: &SharedBackend,
) -> JarvisStartResult {
    let client = match reqwest::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
    {
        Ok(c) => c,
        Err(_) => return JarvisStartResult::Timeout,
    };
    let deadline = tokio::time::Instant::now() + timeout;
    loop {
        // 1. Has the child already exited? `try_wait` is non-blocking; on
        // Windows where uv / python / the Rust extension can fail to load
        // very fast, this catches the crash within ~500ms instead of after
        // the full HTTP timeout window.
        let exit_status = {
            let mut mgr = backend.lock().await;
            match mgr.jarvis.as_mut() {
                Some(h) => h.child.try_wait().ok().flatten(),
                None => None,
            }
        };
        if let Some(status) = exit_status {
            let stderr = read_jarvis_stderr_tail(backend).await;
            return JarvisStartResult::EarlyExit {
                code: status.code(),
                stderr,
            };
        }

        // 2. Try the health endpoint.
        match client.get(url).send().await {
            Ok(resp) => {
                let status = resp.status();
                if status.is_success() {
                    return JarvisStartResult::Ready;
                }
                if status == reqwest::StatusCode::SERVICE_UNAVAILABLE {
                    // Server is up but the inference engine is not. This
                    // is a terminal-for-us state — polling won't change
                    // anything; the user has to fix their engine config.
                    let body = resp.text().await.unwrap_or_default();
                    return JarvisStartResult::ServiceUnavailable(body);
                }
                // Other non-2xx (e.g. 404 during a brief routing-table
                // warmup window) — fall through and keep polling.
            }
            Err(_) => {
                // Connection refused / DNS / timeout — server still
                // booting. Keep polling.
            }
        }

        if tokio::time::Instant::now() >= deadline {
            return JarvisStartResult::Timeout;
        }
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
}

async fn ollama_has_model(model: &str) -> bool {
    let models = ollama_model_names().await;
    matching_installed_model(&models, model).is_some()
}

fn parse_ollama_model_names(body: &serde_json::Value) -> Vec<String> {
    body.get("models")
        .and_then(|m| m.as_array())
        .map(|models| {
            models
                .iter()
                .filter_map(|m| {
                    m.get("name")
                        .or_else(|| m.get("model"))
                        .and_then(|n| n.as_str())
                })
                .filter(|name| !name.trim().is_empty())
                .map(|name| name.to_string())
                .collect()
        })
        .unwrap_or_default()
}

fn model_names_match(installed: &str, requested: &str) -> bool {
    installed == requested
        || installed.strip_suffix(":latest") == Some(requested)
        || requested.strip_suffix(":latest") == Some(installed)
}

fn matching_installed_model(models: &[String], requested: &str) -> Option<String> {
    models
        .iter()
        .find(|model| model_names_match(model, requested))
        .cloned()
}

fn model_name_looks_embedding_only(model: &str) -> bool {
    let name = model.to_ascii_lowercase();
    [
        "embed",
        "embedding",
        "rerank",
        "minilm",
        "bge-",
        "bge_",
        "e5-",
        "e5_",
    ]
    .iter()
    .any(|marker| name.contains(marker))
}

fn preferred_installed_model(models: &[String]) -> Option<String> {
    models
        .iter()
        .find(|model| !model.trim().is_empty() && !model_name_looks_embedding_only(model))
        .or_else(|| models.iter().find(|model| !model.trim().is_empty()))
        .cloned()
}

fn startup_installed_model(requested_model: &str, installed_models: &[String]) -> Option<String> {
    matching_installed_model(installed_models, requested_model)
        .or_else(|| preferred_installed_model(installed_models))
}

fn should_persist_resolved_model(cfg: &InferenceConfig) -> bool {
    cfg.model
        .as_deref()
        .map(|model| model.trim().is_empty())
        .unwrap_or(true)
}

async fn ollama_model_names() -> Vec<String> {
    let url = format!("http://127.0.0.1:{}/api/tags", OLLAMA_PORT);
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(5))
        .build()
        .unwrap();
    if let Ok(resp) = client.get(&url).send().await {
        if let Ok(body) = resp.json::<serde_json::Value>().await {
            return parse_ollama_model_names(&body);
        }
    }
    Vec::new()
}

async fn pull_model(model: &str) -> Result<(), String> {
    let url = format!("http://127.0.0.1:{}/api/pull", OLLAMA_PORT);
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(600))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client
        .post(&url)
        .json(&serde_json::json!({"name": model, "stream": false}))
        .send()
        .await
        .map_err(|e| format!("Pull request failed: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Pull returned status {}", resp.status()));
    }
    Ok(())
}

// ---------------------------------------------------------------------------
// uv sync error formatting (pure helpers — unit-tested, see #331)
// ---------------------------------------------------------------------------

/// Last `max_chars` characters of a `uv sync` stderr stream, trimmed.
///
/// uv's actionable diagnostic almost always lands at the tail of the
/// stream, so when surfacing a failure to the user we show the end, not
/// the (usually noisy progress-spinner) beginning. Operates on `char`
/// boundaries so it never splits a multi-byte UTF-8 codepoint — important
/// because Windows consoles emit non-ASCII (cp9xx) bytes.
fn uv_sync_stderr_tail(stderr: &str, max_chars: usize) -> String {
    let total = stderr.chars().count();
    let skip = total.saturating_sub(max_chars);
    stderr
        .chars()
        .skip(skip)
        .collect::<String>()
        .trim()
        .to_string()
}

/// Error message shown when `uv sync` runs but exits non-zero (#331).
///
/// `exit_code` is `None` when the process was terminated by a signal with
/// no exit code (rendered as "unknown" rather than a misleading -1).
/// Shown while `uv sync` runs: on a first launch it downloads the whole engine,
/// and a person who sees only a spinner closes the app.
const INSTALL_DETAIL: &str = "Downloading and installing the assistant. The first launch \
     can take 5 to 10 minutes; keep the app open.";
/// Shown while `jarvis serve` comes up; its first start prepares every file it imports.
const START_DETAIL: &str = "Starting the assistant. The first start can take a few minutes; \
     keep the app open.";

/// A uv stderr line worth showing a person ("Downloading torch (110.2MiB)"), or None.
fn uv_progress_line(line: &str) -> Option<String> {
    let line = line.trim();
    [
        "Downloading ",
        "Downloaded ",
        "Resolved ",
        "Prepared ",
        "Installed ",
        "Using CPython ",
    ]
    .iter()
    .any(|p| line.starts_with(p))
    .then(|| line.to_string())
}

/// `text`, then uv's latest line and the time spent so far, on their own line.
fn progress_detail(text: &str, latest: &str, elapsed: Duration) -> String {
    let s = elapsed.as_secs();
    let clock = format!("{}:{:02} elapsed", s / 60, s % 60);
    if latest.is_empty() {
        format!("{text}\n{clock}")
    } else {
        format!("{text}\n{latest} · {clock}")
    }
}

fn format_uv_sync_failure(root: &std::path::Path, exit_code: Option<i32>, stderr: &str) -> String {
    let code = exit_code
        .map(|c| c.to_string())
        .unwrap_or_else(|| "unknown".to_string());
    let tail = uv_sync_stderr_tail(stderr, 800);
    let rust_hint = if looks_like_rust_extension_build_error(stderr) {
        format!("\n\n{}", rust_toolchain_install_hint())
    } else {
        String::new()
    };
    format!(
        "`uv sync` failed in {} (exit {}). Last output:\n\n{}\n\n\
         Try opening a terminal in that directory and running \
         `{}` manually for the full output.{}",
        root.display(),
        code,
        tail,
        DESKTOP_UV_SYNC_COMMAND,
        rust_hint,
    )
}

/// Build-time engine source for the first-launch clone. When unset, use the
/// upstream URL and its default branch. Credentials are managed by Git at runtime.
struct EngineClonePlan {
    repo: String,
    branch: Option<String>,
    args: Vec<String>,
}

impl EngineClonePlan {
    fn manual_clone_hint(&self, target: &str) -> String {
        let branch = self.branch.as_ref().map_or_else(
            || "the repository's default branch".into(),
            |branch| format!("branch ‘{branch}’"),
        );
        format!(
            "Clone {branch} from {} into ‘{target}’ using Git, then relaunch OpenJarvis. \
             For a private repository, authenticate as the user running the app.",
            self.repo,
        )
    }
}

fn engine_clone_plan(repo: Option<&str>, branch: Option<&str>, target: &str) -> EngineClonePlan {
    fn set(v: Option<&str>) -> Option<&str> {
        v.filter(|v| !v.is_empty())
    }
    let repo = set(repo).unwrap_or("https://github.com/open-jarvis/OpenJarvis.git");
    let branch = set(branch);
    let mut args: Vec<String> = ["clone", "--depth", "1"].map(String::from).to_vec();
    if let Some(b) = branch {
        args.extend(["--branch".into(), b.into(), "--single-branch".into()]);
    }
    args.extend([repo.into(), target.into()]);
    EngineClonePlan {
        repo: repo.into(),
        branch: branch.map(String::from),
        args,
    }
}

/// A build pinned to another engine repo must not update to upstream's app, unless it was
/// built with the owner's own update endpoint and key (`OPENJARVIS_GUEST_UPDATES`, set by
/// `scripts/windows/build-installer.sh` together with the endpoint and public key it writes
/// into the config). Without the plugin the frontend's `check()` rejects and is ignored.
fn keeps_updater(pinned_repo: Option<&str>, guest_updates: Option<&str>) -> bool {
    let set = |v: Option<&str>| v.is_some_and(|s| !s.is_empty());
    !set(pinned_repo) || set(guest_updates)
}

fn with_updater<R: tauri::Runtime>(
    b: tauri::Builder<R>,
    pinned_repo: Option<&str>,
    guest_updates: Option<&str>,
) -> tauri::Builder<R> {
    if keeps_updater(pinned_repo, guest_updates) {
        b.plugin(tauri_plugin_updater::Builder::new().build())
    } else {
        b
    }
}

#[cfg(target_os = "linux")]
const APPIMAGE_ENV_STRIP: [&str; 9] = [
    "LD_LIBRARY_PATH",
    "LD_PRELOAD",
    "APPIMAGE",
    "APPIMAGE_UUID",
    "APPDIR",
    "ARGV0",
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONDONTWRITEBYTECODE",
];

/// Strip AppImage-injected environment from a subprocess command (#455).
///
/// When the OpenJarvis desktop binary is shipped as an AppImage, the AppImage
/// runtime sets `LD_LIBRARY_PATH` (and friends) to the extracted-to-/tmp
/// bundled lib dir. Any child we spawn inherits that env by default — but the
/// children we spawn (`uv`, `ollama`, `git`) live outside the AppImage and
/// must NOT load their shared libraries from the AppImage's bundle. The
/// classic symptom: `uv` finds `python3`, `python3` tries to `import numpy`,
/// numpy's `.so` files try to dlopen libstdc++/libssl/libcrypto, the linker
/// picks the AppImage's versions which were built against a different glibc
/// or libcrypto API, and python dies silently — before any startup log
/// reaches us. The user sees "API Server — starting server..." forever.
///
/// Fix: when we detect we're inside an AppImage (the AppImage runtime sets
/// `$APPIMAGE` to the original image path), strip the leaked env vars before
/// spawn. Conditional on `APPIMAGE` being set so regular Linux installs that
/// legitimately use `LD_LIBRARY_PATH` are untouched. Linux-only — the
/// `#[cfg]` makes this a no-op on macOS / Windows.
///
/// On Windows it also sets CREATE_NO_WINDOW: every command here runs headless, and
/// without it uv and the server each open a black console beside the app.
/// Whether this process runs inside an AppImage (its runtime sets `APPIMAGE` / `APPDIR`).
fn in_appimage() -> bool {
    cfg!(target_os = "linux")
        && (std::env::var_os("APPIMAGE").is_some() || std::env::var_os("APPDIR").is_some())
}

/// The `PYTHONPATH` a child may inherit: inside an AppImage the value is the runtime's own
/// injection, which `prepare_subprocess_for_appimage` strips, so none is passed on.
fn inheritable_pythonpath(in_appimage: bool, value: Option<std::ffi::OsString>) -> Option<std::ffi::OsString> {
    if in_appimage { None } else { value }
}

#[cfg_attr(not(any(target_os = "linux", target_os = "windows")), allow(unused_variables))]
fn prepare_subprocess_for_appimage(cmd: &mut tokio::process::Command) {
    #[cfg(target_os = "windows")]
    cmd.creation_flags(0x0800_0000);
    #[cfg(target_os = "linux")]
    {
        if std::env::var_os("APPIMAGE").is_some() || std::env::var_os("APPDIR").is_some() {
            // AppImageKit's AppRun (AppRun.wrapped) exports PYTHONHOME=$APPDIR/usr/: uv's CPython
            // then looks for its stdlib in the image and dies on "No module named 'encodings'".
            for var in APPIMAGE_ENV_STRIP {
                cmd.env_remove(var);
            }
        }
    }
}

/// Error message shown when `uv sync` can't even be spawned (#331) —
/// e.g. the resolved `uv` binary doesn't exist or isn't executable.
fn format_uv_sync_spawn_error(root: &std::path::Path, uv_bin: &str, err: &str) -> String {
    format!(
        "Could not run `uv sync`: {}. Verify uv is installed at \
         `{}` and the OpenJarvis repo is at `{}`.",
        err,
        uv_bin,
        root.display(),
    )
}

fn rust_toolchain_install_hint() -> &'static str {
    #[cfg(all(target_os = "windows", target_arch = "aarch64"))]
    return "The desktop app needs Rust and Visual Studio Build Tools with the x64 C++ workload \
            for its x64 Python backend. Install Rust from https://rustup.rs, run \
            `rustup target add --toolchain stable x86_64-pc-windows-msvc`, then relaunch.";
    #[cfg(not(all(target_os = "windows", target_arch = "aarch64")))]
    "The desktop app needs the Rust toolchain to build `openjarvis_rust`. \
     Install Rust from https://rustup.rs. On Windows, also install Visual Studio \
     Build Tools with the C++ workload, then relaunch."
}

/// Windows ARM64 runs the current Python dependency stack under x64 emulation:
/// the locked numpy/pyarrow and speech wheels do not support win_arm64.
/// The Tauri shell and bundled Ollama remain native ARM64 processes.
#[cfg_attr(
    not(all(target_os = "windows", target_arch = "aarch64")),
    allow(unused_variables)
)]
fn prepare_backend_python(cmd: &mut tokio::process::Command) {
    #[cfg(all(target_os = "windows", target_arch = "aarch64"))]
    {
        cmd.env("UV_PYTHON", "cpython-3.12-windows-x86_64-none");
        // The PyO3 module must match the interpreter, not the desktop shell.
        cmd.env("CARGO_BUILD_TARGET", "x86_64-pc-windows-msvc");
        // Use the same stable compiler where the x64 target was installed,
        // rather than selecting a separate toolchain through the MSRV pin.
        cmd.env("RUSTUP_TOOLCHAIN", "stable");
        // PyO3 cannot infer the target interpreter's ABI across host arches.
        cmd.env("PYO3_CROSS_PYTHON_VERSION", "3.12");
        cmd.env("PYO3_CROSS_PYTHON_IMPLEMENTATION", "CPython");
    }
}

fn looks_like_rust_extension_build_error(stderr: &str) -> bool {
    let lower = stderr.to_ascii_lowercase();
    [
        "openjarvis-rust",
        "openjarvis_rust",
        "maturin",
        "cargo",
        "rustc",
        "link.exe",
        "visual studio",
    ]
    .iter()
    .any(|marker| lower.contains(marker))
}

fn format_missing_rust_toolchain() -> String {
    format!(
        "Could not find Rust's `cargo` command. {}\n\n\
         If Rust is already installed, close and relaunch the desktop app so \
         PATH includes `~/.cargo/bin`.",
        rust_toolchain_install_hint(),
    )
}

fn format_extension_import_failure(root: &std::path::Path, stderr: &str) -> String {
    let tail = uv_sync_stderr_tail(stderr, 4000);
    format!(
        "`openjarvis_rust` is still not importable after building. Last output:\n\n{}\n\n\
         Run these manually for the full build log:\n\n\
           cd {}\n\
           {}\n\
           uv run python -c \"import openjarvis_rust\"",
        if tail.is_empty() {
            "(no stderr output)"
        } else {
            &tail
        },
        root.display(),
        DESKTOP_UV_SYNC_COMMAND,
    )
}

fn add_cargo_bin_to_path(cmd: &mut tokio::process::Command) {
    let mut paths: Vec<std::path::PathBuf> = std::env::var_os("PATH")
        .map(|path| std::env::split_paths(&path).collect())
        .unwrap_or_default();
    paths.insert(
        0,
        std::path::PathBuf::from(home_dir())
            .join(".cargo")
            .join("bin"),
    );
    if let Ok(joined) = std::env::join_paths(paths) {
        cmd.env("PATH", joined);
    }
}

async fn verify_openjarvis_rust_extension(
    root: &std::path::Path,
    uv_bin: &str,
) -> Result<(), String> {
    let mut cmd = tokio::process::Command::new(uv_bin);
    cmd.args(uv_run_args(
        &exe_wheel_args(),
        ["python", "-c", "import openjarvis_rust"].map(String::from),
    ))
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::piped())
        .current_dir(root);
    prepare_subprocess_for_appimage(&mut cmd);
    prepare_backend_python(&mut cmd);
    add_cargo_bin_to_path(&mut cmd);
    cmd.kill_on_drop(true);

    match cmd.output().await {
        Ok(out) if out.status.success() => Ok(()),
        Ok(out) => {
            let stderr = String::from_utf8_lossy(&out.stderr);
            Err(format_extension_import_failure(root, &stderr))
        }
        Err(e) => Err(format!(
            "Could not verify `openjarvis_rust`: {}. Verify uv is installed at `{}`.",
            e, uv_bin
        )),
    }
}

fn port_owner_hint() -> String {
    if cfg!(target_os = "windows") {
        format!("netstat -ano | findstr :{}", jarvis_port())
    } else {
        format!("lsof -i :{}", jarvis_port())
    }
}

fn format_port_unavailable(port: u16, reason: &str) -> String {
    format!(
        "Port {} is not available: {}. Stop the process using that port or \
         change the OpenJarvis port, then relaunch.\n\nTo identify it:\n  {}",
        port,
        reason,
        port_owner_hint(),
    )
}

fn check_jarvis_port_available() -> Result<(), String> {
    match std::net::TcpListener::bind(("127.0.0.1", jarvis_port())) {
        Ok(listener) => {
            drop(listener);
            Ok(())
        }
        Err(err) => Err(format_port_unavailable(jarvis_port(), &err.to_string())),
    }
}

// ---------------------------------------------------------------------------
// Backend boot sequence (runs in background after app launch)
// ---------------------------------------------------------------------------

async fn boot_backend(backend: SharedBackend, status: SharedStatus) {
    // Never infer consent from a missing or malformed config. A fresh desktop
    // install must persist an explicit source choice before this function can
    // launch Ollama, contact a custom endpoint, or download a model.
    let Some(mut cfg) = read_configured_inference_config() else {
        *status.lock().await = SetupStatus::default();
        return;
    };
    let mut pending_rollback = PendingInferenceRollback::new(&cfg);
    let plan = boot_plan(
        &cfg,
        total_ram_gb(),
        resolve_guest_profile(build_guest_profile(), Some(&cfg)).is_some(),
    );
    {
        let mut s = status.lock().await;
        *s = SetupStatus::starting(&cfg);
        s.source = match cfg.kind {
            SourceKind::Ollama => "ollama",
            SourceKind::Custom => "custom",
        }
        .into();
    }

    // For the Ollama path, model resolution may fall back to FALLBACK_MODEL; we
    // record what is actually available here so the serve command below uses
    // it instead of the originally-planned tag. None on the custom path.
    let mut serve_model_override: Option<String> = None;

    if plan.launch_ollama {
        // Phase 1: Start Ollama
        {
            let mut s = status.lock().await;
            s.phase = "ollama".into();
            s.detail = "Starting inference engine...".into();
        }

        // Try the bundled sidecar first, fall back to system ollama
        let ollama_child = {
            let ollama_bin = resolve_bin("ollama");
            let mut sidecar_cmd = tokio::process::Command::new(&ollama_bin);
            sidecar_cmd
                .arg("serve")
                .envs(ollama_serve_env(OLLAMA_PORT, std::env::var("JARVIS_NUM_CTX").ok().as_deref()))
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null());
            // Avoid LD_LIBRARY_PATH leak when running inside an AppImage (#455).
            prepare_subprocess_for_appimage(&mut sidecar_cmd);
            match spawn_owned_child(&mut sidecar_cmd) {
                Ok(child) => Some(child),
                Err(_) => None,
            }
        };

        if let Some(child) = ollama_child {
            backend.lock().await.ollama = Some(ChildHandle { child });
        }

        let ollama_url = format!("http://127.0.0.1:{}/api/tags", OLLAMA_PORT);
        if !wait_for_url(&ollama_url, Duration::from_secs(30)).await {
            let mut s = status.lock().await;
            s.error = Some("Could not start Ollama. Restart the app; if it fails again, another program may be using port 11434.".into());
            return;
        }

        {
            let mut s = status.lock().await;
            s.ollama_ready = true;
            s.detail = "Inference engine ready.".into();
        }

        // Phase 2: Resolve one model to serve. Prefer an installed model on
        // first run so startup does not depend on a download succeeding.
        let model = plan
            .model_to_pull
            .clone()
            .unwrap_or_else(|| STARTUP_MODEL.to_string());
        {
            let mut s = status.lock().await;
            s.phase = "model".into();
            s.detail = format!("Checking for {}...", model);
        }

        let installed_models = ollama_model_names().await;
        let resolved_model = if let Some(installed) =
            startup_installed_model(&model, &installed_models)
        {
            installed
        } else {
            {
                let mut s = status.lock().await;
                s.detail = format!("Downloading {}... (this may take a minute)", model);
            }
            match pull_model(&model).await {
                Ok(()) => model.clone(),
                Err(e) => {
                    eprintln!("Warning: failed to pull {}: {}", model, e);

                    // If a local model appeared while pulling, use it instead of
                    // making startup depend on another network pull.
                    if let Some(installed) = preferred_installed_model(&ollama_model_names().await)
                    {
                        installed
                    } else if ollama_has_model(FALLBACK_MODEL).await {
                        FALLBACK_MODEL.to_string()
                    } else {
                        {
                            let mut s = status.lock().await;
                            s.detail = format!("Downloading {}...", FALLBACK_MODEL);
                        }
                        if let Err(e2) = pull_model(FALLBACK_MODEL).await {
                            if let Some(installed) =
                                preferred_installed_model(&ollama_model_names().await)
                            {
                                installed
                            } else {
                                let mut s = status.lock().await;
                                s.error = Some(format!("Failed to download model: {}", e2));
                                return;
                            }
                        } else {
                            FALLBACK_MODEL.to_string()
                        }
                    }
                }
            }
        };

        if resolved_model != model {
            let mut s = status.lock().await;
            s.detail = format!("Using installed model {}.", resolved_model);
        }

        serve_model_override = Some(resolved_model.clone());

        // Persist only first-run/default resolution. If the user explicitly
        // configured a model, do not overwrite that choice with a temporary
        // fallback selected just to keep startup nonfatal.
        if should_persist_resolved_model(&cfg) {
            let mut persisted = cfg.clone();
            persisted.model = Some(resolved_model);
            if write_inference_config(&persisted).is_ok() {
                cfg = persisted;
            }
        }

        {
            let mut s = status.lock().await;
            s.model_ready = true;
            s.detail = "Model ready.".into();
        }
    } else {
        // Custom OpenAI-compatible endpoint: never start Ollama, never download.
        let host = plan
            .engine_host
            .as_ref()
            .map(|(_, v)| v.clone())
            .unwrap_or_default();
        {
            let mut s = status.lock().await;
            s.phase = "model".into();
            s.detail = format!("Connecting to {}...", host);
        }
        // A guest's door may be off (the owner's computer asleep): the app opens and
        // waits for it, so only an own server's absence stops setup.
        if host.is_empty()
            || (!endpoint_reachable(&host, Duration::from_secs(15)).await && !plan.door_optional)
        {
            let mut s = status.lock().await;
            s.error = Some(format!(
                "Could not reach your custom inference server at {}. \
                 Start the server (e.g. LM Studio), or choose Change inference source below.",
                if host.is_empty() {
                    "(no URL set)"
                } else {
                    host.as_str()
                }
            ));
            return;
        }
        // Point `jarvis serve` at the user's endpoint by writing the engine
        // host into the engine home's config.toml (the env var alone is shadowed by
        // the engine's non-empty default host in the Python layer).
        if let Some((engine, host)) = &plan.engine_host {
            if let Err(e) = set_engine_host_in_config(engine, host) {
                let mut s = status.lock().await;
                s.error = Some(format!("Could not write engine config: {}", e));
                return;
            }
        }
        {
            let mut s = status.lock().await;
            s.ollama_ready = true;
            s.model_ready = true;
            s.detail = "Connected to custom endpoint.".into();
        }
    }

    // Phase 3: Start jarvis serve
    {
        let mut s = status.lock().await;
        s.phase = "server".into();
        s.detail = "Starting API server...".into();
    }

    let uv_bin = resolve_bin("uv");

    // Verify uv is actually installed. Concrete per-OS instructions —
    // the generic "install it from astral.sh" was the #1 source of
    // confusion on the Discord support thread; users couldn't tell whether
    // to use winget, scoop, pip, or the official installer.
    if !std::path::Path::new(&uv_bin).exists() && uv_bin == "uv" {
        let mut s = status.lock().await;
        #[cfg(target_os = "windows")]
        let msg = "Could not find 'uv' (Python package manager). \
                   To install on Windows, open PowerShell and run:\n\n\
                   powershell -ExecutionPolicy Bypass -c \"irm https://astral.sh/uv/install.ps1 | iex\"\n\n\
                   Then close and relaunch this app. \
                   (If the install completes but the app still can't find uv, \
                   you may need to log out and back in so PATH refreshes.)";
        #[cfg(target_os = "macos")]
        let msg = "Could not find 'uv' (Python package manager). \
                   To install on macOS, open Terminal and run:\n\n\
                   curl -LsSf https://astral.sh/uv/install.sh | sh\n\n\
                   Then relaunch this app.";
        #[cfg(target_os = "linux")]
        let msg = "Could not find 'uv' (Python package manager). \
                   To install on Linux, open a terminal and run:\n\n\
                   curl -LsSf https://astral.sh/uv/install.sh | sh\n\n\
                   Then relaunch this app.";
        #[cfg(not(any(target_os = "windows", target_os = "macos", target_os = "linux")))]
        let msg = "Could not find 'uv' (Python package manager). \
                   Install it from https://astral.sh/uv then relaunch.";
        s.error = Some(msg.into());
        return;
    }

    let mut project_root = find_project_root();

    // A guest installer carries the engine source: copy it in (or refresh a copy
    // an older installer made) instead of cloning, so staff need no git.
    let target_path = std::path::PathBuf::from(home_dir()).join("OpenJarvis");
    let bundle_dir = self::bundle_dir().map(|p| p.join("engine"));
    let bundle_stamp = bundle_dir.as_deref().and_then(read_stamp);
    if let (Some(bundle), Some(_)) = (bundle_dir.as_deref(), bundle_stamp.as_deref()) {
        // A checkout found elsewhere (OPENJARVIS_ROOT, a dev tree) is the owner's, not ours.
        if project_root.is_none() || project_root.as_deref() == Some(target_path.as_path()) {
            let nonempty = std::fs::read_dir(&target_path).is_ok_and(|mut rd| rd.next().is_some());
            let installed_stamp = read_stamp(&target_path);
            let action = bundle_action_with_research(
                bundle_action(bundle_stamp.as_deref(), installed_stamp.as_deref(), nonempty),
                read_research_stamp(bundle).as_deref(),
                read_research_stamp(&target_path).as_deref(),
                installed_stamp.is_some(),
            );
            if matches!(action, BundleAction::Copy | BundleAction::Refresh) {
                {
                    let mut s = status.lock().await;
                    s.detail = "Installing OpenJarvis (first launch)...".into();
                }
                let refresh = action == BundleAction::Refresh;
                if let Err(e) = install_bundle(bundle, &target_path, refresh) {
                    let mut s = status.lock().await;
                    s.error = Some(format!(
                        "Could not install OpenJarvis into {}: {e}",
                        target_path.display()
                    ));
                    return;
                }
                project_root = Some(target_path.clone());
            }
        }
    }

    if project_root.is_none() {
        // Auto-clone on first launch
        let git_bin = resolve_bin("git");

        // Check that git is installed (a bundled engine needs none)
        if bundle_stamp.is_none()
            && !std::path::Path::new(&git_bin).exists()
            && git_bin == "git"
        {
            let mut s = status.lock().await;
            s.error = Some(
                "Could not find 'git'. \
                 Install it from https://git-scm.com then relaunch."
                    .into(),
            );
            return;
        }

        let clone_target = target_path.display().to_string();

        // If the directory exists but is not a valid project, don't overwrite
        if target_path.exists() && !target_path.join("pyproject.toml").exists() {
            let mut s = status.lock().await;
            s.error = Some(format!(
                "{} exists but is not a valid OpenJarvis project. \
                 Remove it and relaunch, or set OPENJARVIS_ROOT to the correct path.",
                clone_target,
            ));
            return;
        }

        {
            let mut s = status.lock().await;
            s.detail = "Downloading OpenJarvis (first launch)...".into();
        }

        let plan = engine_clone_plan(
            option_env!("OPENJARVIS_ENGINE_REPO"),
            option_env!("OPENJARVIS_ENGINE_BRANCH"),
            &clone_target,
        );
        let mut clone_cmd = tokio::process::Command::new(&git_bin);
        clone_cmd
            .args(&plan.args)
            // Keep the user's Git credential helpers and SSH configuration,
            // but don't wait for input from a terminal the desktop app lacks.
            .env("GIT_TERMINAL_PROMPT", "0")
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            // Git helpers and redirects can mention credentials in diagnostics.
            .stderr(std::process::Stdio::null());
        prepare_subprocess_for_appimage(&mut clone_cmd);
        let clone_result = spawn_owned_child(&mut clone_cmd);

        match clone_result {
            Ok(mut child) => match child.wait().await {
                Ok(exit) if exit.success() => {
                    project_root = Some(target_path);
                }
                Ok(exit) => {
                    let mut s = status.lock().await;
                    s.error = Some(format!(
                        "Failed to download OpenJarvis ({exit}). {}",
                        plan.manual_clone_hint(&clone_target),
                    ));
                    return;
                }
                Err(e) => {
                    let mut s = status.lock().await;
                    s.error = Some(format!(
                        "Failed to download OpenJarvis: {e}. {}",
                        plan.manual_clone_hint(&clone_target),
                    ));
                    return;
                }
            },
            Err(e) => {
                let mut s = status.lock().await;
                s.error = Some(format!(
                    "Could not run git: {}. \
                     Install git from https://git-scm.com then relaunch.",
                    e,
                ));
                return;
            }
        }
    }

    // If something is already serving on our port, decide what to do based
    // on what it actually responds with — don't blindly kill it (#455).
    //
    // The OLD behaviour was: any HTTP response (even 404) → `fuser -k 8000/tcp`
    // / `taskkill /PID /F`. That broke the legitimate case where a user had
    // already started `jarvis serve` in a terminal and then launched the
    // desktop app — the app killed their server, then raced to spawn its
    // own, sometimes losing the race and hanging.
    //
    // New behaviour, by response shape:
    //   * 2xx /health        — healthy jarvis serve. Attach to it; skip the
    //                          uv-sync + spawn dance entirely. Done.
    //   * 503                — server is up but engine isn't ready. Surface
    //                          an actionable message; don't kill (matches
    //                          our wait_for_jarvis_health 503 contract).
    //   * any other status   — something else is listening on the port. Tell
    //                          the user via the error banner instead of
    //                          force-killing a foreign service.
    //   * Err (conn refused) — nothing is listening. Proceed to spawn.
    //
    // TODO(#455 follow-up): validate /health response body before attaching
    // so a multi-user host can't trivially spoof us. Also accept a port
    // override from config instead of hard-coding the port.
    {
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs(2))
            .build()
            .unwrap();
        match client
            .get(format!("http://127.0.0.1:{}{}", jarvis_port(), ready_path(&plan)))
            .send()
            .await
        {
            Ok(resp) if resp.status().is_success() => {
                // Confirm with a second probe — the first might have caught
                // a flickering server (engine half-loaded, dying mid-stop,
                // etc.) and we don't want to claim ready off a 2-second
                // snapshot. Small sleep between to give the server room.
                tokio::time::sleep(Duration::from_millis(500)).await;
                let confirm = client
                    .get(format!("http://127.0.0.1:{}{}", jarvis_port(), ready_path(&plan)))
                    .send()
                    .await
                    .map(|r| r.status().is_success())
                    .unwrap_or(false);
                if !confirm {
                    // First probe was 2xx but the second wasn't — fall
                    // through to the spawn path. The server probably went
                    // away between probes.
                    // (No early return — we want to spawn our own.)
                } else {
                    // A newly staged key may only enter a child process that
                    // this desktop instance launched. A listener that merely
                    // answers /health could be a port squatter; never POST or
                    // otherwise disclose the pending secret to it.
                    match pending_rollback.staged_credential_present() {
                        Ok(true) => {
                            let mut s = status.lock().await;
                            s.error = Some(format!(
                                "An API server is already running on port {}, but OpenJarvis cannot securely apply your new inference API key to a server it did not start. Stop that server, then try setup again.",
                                jarvis_port(),
                            ));
                            return;
                        }
                        Err(err) => {
                            let mut s = status.lock().await;
                            s.error = Some(format!(
                                "Could not verify the staged inference API key: {}",
                                err
                            ));
                            return;
                        }
                        Ok(false) => {}
                    }
                    // Attach to the existing healthy server. Mark every
                    // pre-spawn step done so the setup UI doesn't show a
                    // half-progress bar (model_ready / ollama_ready stay
                    // false otherwise because we skipped those steps).
                    if let Err(err) = pending_rollback.confirm(&mut cfg) {
                        let mut s = status.lock().await;
                        s.error = Some(format!("Could not confirm inference setup: {}", err));
                        return;
                    }
                    let mut s = status.lock().await;
                    s.phase = "ready".into();
                    s.detail =
                        format!("Connected to existing API server on port {}.", jarvis_port(),);
                    s.server_ready = true;
                    s.model_ready = true;
                    s.ollama_ready = true;
                    return;
                }
            }
            Ok(resp) if resp.status() == reqwest::StatusCode::SERVICE_UNAVAILABLE => {
                let mut s = status.lock().await;
                s.error = Some(format!(
                    "An API server is already running on port {} but its \
                     inference engine isn't ready (HTTP 503). If this is your \
                     `jarvis serve`, wait for it to finish loading and relaunch. \
                     Otherwise, stop that service or change the port.",
                    jarvis_port(),
                ));
                return;
            }
            Ok(resp) => {
                // Something else (a different web server, a stale process,
                // a 4xx-returning instance) is on our port. Don't kill it —
                // give the user actionable info instead.
                let mut s = status.lock().await;
                s.error = Some(format!(
                    "Port {} is already in use by another service (it answered \
                     /health with HTTP {}). Stop that service or change the \
                     OpenJarvis port, then relaunch.\n\nTo identify it:\n  {}",
                    jarvis_port(),
                    resp.status(),
                    port_owner_hint(),
                ));
                return;
            }
            Err(_) => {
                // Nothing listening — proceed to the normal spawn path.
            }
        }
    }

    if let Err(err) = check_jarvis_port_available() {
        let mut s = status.lock().await;
        s.error = Some(err);
        return;
    }

    let root = project_root.as_ref().unwrap();

    // A bundled prebuilt wheel means nothing is compiled, so no Rust is needed.
    let cargo_bin = resolve_bin("cargo");
    if exe_wheel_args().is_empty()
        && !std::path::Path::new(&cargo_bin).exists()
        && cargo_bin == "cargo"
    {
        let mut s = status.lock().await;
        s.error = Some(format_missing_rust_toolchain());
        return;
    }

    // Install dependencies automatically (handles fresh clones).
    //
    // Previously we ran `uv sync` with both stdout AND stderr piped to
    // /dev/null and discarded the exit code (`let _ = …`). When `uv sync`
    // failed — Windows path issues, network problems, lockfile conflicts —
    // the user saw no error, the boot continued, `uv run jarvis serve`
    // then ran in an under-provisioned venv, and the user waited the full
    // 600s health-check window before getting "Jarvis server did not
    // become healthy in time" with no actionable detail (issue #331).
    //
    // Now: capture stderr, check the exit status, surface a useful error
    // to the user BEFORE the long server-start wait. The status detail
    // message also indicates this can take a couple of minutes on first
    // boot so users don't restart the app thinking it's stuck.
    {
        let mut s = status.lock().await;
        s.detail = progress_detail(INSTALL_DETAIL, "", Duration::ZERO);
    }
    let mut sync_cmd = tokio::process::Command::new(&uv_bin);
    sync_cmd
        .args([
            "sync",
            "--extra",
            "desktop",
            "--extra",
            "inference-cloud",
            "--extra",
            "inference-google",
            // openjarvis_rust lives in a uv dependency group (not the published
            // `desktop` extra) so pip installs from PyPI don't require it (#584).
            "--group",
            "desktop-native",
            // Install what is missing while retaining unrelated packages.
            // Optional features are opt-in installs on top of
            // this set: spoken replies need `uv sync --inexact --extra voice`,
            // and Kokoro downloads its spaCy English model at first use. An
            // exact sync would uninstall both on every app launch, so voice
            // output would silently disappear again after each restart.
            "--inexact",
        ])
        .args(research_sync_args(research_vendor_dir(root).is_some()))
        .args(exe_wheel_args())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::piped())
        .current_dir(root);
    // Avoid LD_LIBRARY_PATH leak when running inside an AppImage (#455).
    prepare_subprocess_for_appimage(&mut sync_cmd);
    prepare_backend_python(&mut sync_cmd);
    add_cargo_bin_to_path(&mut sync_cmd);
    sync_cmd.kill_on_drop(true);
    let mut child = match sync_cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            let mut s = status.lock().await;
            s.error = Some(format_uv_sync_spawn_error(root, &uv_bin, &e.to_string()));
            return;
        }
    };
    // Read uv's stderr as it comes, so the step shows what is downloading and for
    // how long; the whole text is kept for the failure message.
    let mut stderr_all = String::new();
    if let Some(pipe) = child.stderr.take() {
        use tokio::io::AsyncBufReadExt;
        let mut lines = tokio::io::BufReader::new(pipe).split(b'\n');
        let started = tokio::time::Instant::now();
        let mut latest = String::new();
        let mut tick = tokio::time::interval(Duration::from_secs(1));
        loop {
            tokio::select! {
                line = lines.next_segment() => match line {
                    Ok(Some(bytes)) => {
                        let line = String::from_utf8_lossy(&bytes);
                        stderr_all.push_str(&line);
                        stderr_all.push('\n');
                        if let Some(p) = uv_progress_line(&line) {
                            latest = p;
                        }
                    }
                    _ => break,
                },
                _ = tick.tick() => {}
            }
            status.lock().await.detail =
                progress_detail(INSTALL_DETAIL, &latest, started.elapsed());
        }
    }
    match child.wait().await {
        Ok(code) if !code.success() => {
            let mut s = status.lock().await;
            s.error = Some(format_uv_sync_failure(root, code.code(), &stderr_all));
            return;
        }
        Err(e) => {
            let mut s = status.lock().await;
            s.error = Some(format_uv_sync_spawn_error(root, &uv_bin, &e.to_string()));
            return;
        }
        Ok(_) => {} // success — fall through
    }

    {
        let mut s = status.lock().await;
        s.detail = "Verifying Rust extension (openjarvis_rust)...".into();
    }
    if let Err(err) = verify_openjarvis_rust_extension(root, &uv_bin).await {
        let mut s = status.lock().await;
        s.error = Some(err);
        return;
    }

    {
        let mut s = status.lock().await;
        s.detail = progress_detail(START_DETAIL, "", Duration::ZERO);
    }

    let mut cmd = tokio::process::Command::new(&uv_bin);
    let mut serve_argv = uv_run_args(
        &exe_wheel_args(),
        ["jarvis".into(), "serve".into(), "--port".into(), jarvis_port().to_string()],
    );
    serve_argv.extend(plan.serve_args.iter().cloned());
    // If the Ollama pull fell back to a different tag than planned, serve the
    // tag that is actually present. boot_plan always emits `--model` followed
    // immediately by its value, so `i + 1` is in bounds.
    if let Some(m) = &serve_model_override {
        match serve_argv.iter().position(|a| a == "--model") {
            Some(i) if i + 1 < serve_argv.len() => serve_argv[i + 1] = m.clone(),
            _ => eprintln!(
                "Warning: resolved model {:?} could not be applied; \
                 '--model <value>' not found in serve args {:?}",
                m, serve_argv
            ),
        }
    }
    cmd.args(&serve_argv)
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::piped())
        .current_dir(root);
    // Avoid LD_LIBRARY_PATH leak when running inside an AppImage (#455) —
    // do this BEFORE cmd.env() calls below so our explicit cloud-key env
    // additions aren't accidentally stripped.
    prepare_subprocess_for_appimage(&mut cmd);
    prepare_backend_python(&mut cmd);

    // Inject cloud API keys from secure desktop storage.
    for (key, value) in cloud_keys_for_inference(&cfg) {
        cmd.env(&key, &value);
    }
    // The friend's website sign-in, for the engine's calls that carry no API key of their own
    // (search, speech, images, the door's MCP): `core/door.py` adds it for that one URL, and it is
    // never written into a config file.
    if let Some((token, host)) = door_env_token(&cfg, &SystemInferenceCredentialStore) {
        cmd.env("OPENJARVIS_DOOR_TOKEN", token).env("OPENJARVIS_DOOR_URL", host);
    }
    cmd.envs(google_client_env(
        option_env!("OPENJARVIS_GOOGLE_CLIENT_ID"),
        option_env!("OPENJARVIS_GOOGLE_CLIENT_SECRET"),
    ));
    // Research on the person's own source (no door): config, then the env its subprocess inherits.
    let vendor = research_vendor_dir(root);
    let baked_door = resolve_guest_profile(build_guest_profile(), Some(&cfg)).is_some();
    let standalone = standalone_research(&cfg, baked_door, vendor.as_deref(), serve_model_override.as_deref());
    if let Err(e) = apply_research_mode_at(&config_toml_path(), standalone, cfg.door || baked_door) {
        eprintln!("Warning: could not set up research: {e}");
    }
    if let (true, Some(vendor)) = (standalone, vendor.as_deref()) {
        let keys = cloud_keys_for_inference(&cfg);
        for (key, value) in standalone_research_env(
            &cfg,
            &keys,
            vendor,
            OLLAMA_PORT,
            serve_model_override.as_deref(),
            inheritable_pythonpath(in_appimage(), std::env::var_os("PYTHONPATH")),
        ) {
            cmd.env(&key, &value);
        }
    }
    in_own_group(&mut cmd);
    let jarvis_child = spawn_owned_child(&mut cmd);

    match jarvis_child {
        Ok(mut child) => {
            #[cfg(windows)]
            kill_with_app(&child);
            // Start draining stderr immediately. If we wait until the
            // health check returns we risk filling the 4 KB Windows pipe
            // buffer during startup logging and hanging the child before
            // it can bind its HTTP port — exactly the symptom in #309.
            let stderr_handle = child.stderr.take();
            if let Some(pid) = child.id() {
                if let Err(e) = write_engine_state_at(&engine_state_path(), pid, jarvis_port()) {
                    eprintln!("Warning: {e}");
                }
            }
            let mut mgr = backend.lock().await;
            let tail = mgr.jarvis_stderr_tail.clone();
            mgr.jarvis = Some(ChildHandle { child });
            drop(mgr);
            if let Some(stderr) = stderr_handle {
                spawn_jarvis_stderr_drainer(stderr, tail);
            }
        }
        Err(e) => {
            let mut s = status.lock().await;
            s.error = Some(format!(
                "Could not start jarvis server: {}. \
                 Make sure uv is installed (https://astral.sh/uv) and the OpenJarvis repo is cloned at {}",
                e,
                root.display(),
            ));
            return;
        }
    }

    let server_url = format!("http://127.0.0.1:{}{}", jarvis_port(), ready_path(&plan));
    let health = wait_for_jarvis_health(&server_url, Duration::from_secs(600), &backend);
    tokio::pin!(health);
    let started = tokio::time::Instant::now();
    let mut tick = tokio::time::interval(Duration::from_secs(1));
    let health = loop {
        tokio::select! {
            r = &mut health => break r,
            _ = tick.tick() => {
                status.lock().await.detail =
                    progress_detail(START_DETAIL, "", started.elapsed());
            }
        }
    };
    match health {
        JarvisStartResult::Ready => {}
        JarvisStartResult::ServiceUnavailable(body) => {
            let mut s = status.lock().await;
            s.error = Some(format!(
                "Jarvis server is running but the inference engine is not available \
                 (HTTP 503). This usually means the configured model couldn't be loaded.\n\n\
                 Check the server logs, or run 'uv run jarvis serve --port {}{}' \
                 from {} to see the engine error.\n\n\
                 Server response:\n{}",
                jarvis_port(),
                // Show the args actually passed (after `serve --port <port>`),
                // including any post-fallback `--model` override.
                match serve_argv
                    .iter()
                    .position(|a| a == "--port")
                    .and_then(|i| serve_argv.get(i + 2..))
                {
                    Some(rest) if !rest.is_empty() => format!(" {}", rest.join(" ")),
                    _ => String::new(),
                },
                root.display(),
                body.trim(),
            ));
            return;
        }
        JarvisStartResult::EarlyExit { code, stderr } => {
            // `None` here means the OS didn't expose an exit code — on
            // Unix that's a signal kill (SIGKILL/SIGSEGV/...), on Windows
            // it means the process was terminated externally (Task
            // Manager, parent-of-parent, AV). "unknown" covers both.
            let code_str = code
                .map(|c| c.to_string())
                .unwrap_or_else(|| "unknown".into());
            let mut s = status.lock().await;
            s.error = Some(if stderr.is_empty() {
                format!(
                    "Jarvis server exited (code {}) before becoming ready.\n\n\
                     No stderr output. Check that:\n\
                     1. uv is installed ({})\n\
                     2. The OpenJarvis repo is at {}\n\
                     3. 'uv sync' completes in that directory",
                    code_str,
                    uv_bin,
                    root.display(),
                )
            } else {
                format!(
                    "Jarvis server exited (code {}) before becoming ready.\n\nStderr:\n{}",
                    code_str, stderr,
                )
            });
            return;
        }
        JarvisStartResult::Timeout => {
            let stderr = read_jarvis_stderr_tail(&backend).await;
            let mut s = status.lock().await;
            s.error = Some(if stderr.is_empty() {
                format!(
                    "Jarvis server did not become ready within 10 minutes. Check that:\n\
                     1. uv is installed ({})\n\
                     2. The OpenJarvis repo is at {}\n\
                     3. Run 'uv sync' in that directory",
                    uv_bin,
                    root.display(),
                )
            } else {
                format!(
                    "Jarvis server did not become ready within 10 minutes.\n\nStderr:\n{}",
                    stderr,
                )
            });
            return;
        }
    }

    if let Err(err) = pending_rollback.confirm(&mut cfg) {
        let mut s = status.lock().await;
        s.error = Some(format!("Could not confirm inference setup: {}", err));
        return;
    }

    {
        let mut s = status.lock().await;
        s.server_ready = true;
        s.phase = "ready".into();
        s.detail = "All systems ready.".into();
    }

    // Phase 4: done. We intentionally do NOT auto-pull the rest of the
    // Qwen3.5 ladder here. The previous behavior walked every model that
    // "fit" in RAM (up to qwen3.5:122b ≈ 81 GB) and pulled each one in an
    // un-cancellable background task — so the app silently consumed tens of
    // gigabytes with no way to stop short of deleting it. The startup model
    // pulled in Phase 2 is enough to make the app fully usable; additional
    // models are now opt-in (Settings → "ollama pull <model>", or the
    // `pull_model` command invoked from the UI).
}

// ---------------------------------------------------------------------------
// Tauri commands
// ---------------------------------------------------------------------------

fn api_base() -> String {
    format!("http://127.0.0.1:{}", jarvis_port())
}

#[tauri::command]
async fn get_setup_status(state: tauri::State<'_, SharedStatus>) -> Result<SetupStatus, String> {
    Ok(state.lock().await.clone())
}

#[tauri::command]
fn get_api_base() -> String {
    api_base()
}

#[tauri::command]
async fn start_backend(
    backend: tauri::State<'_, SharedBackend>,
    status: tauri::State<'_, SharedStatus>,
) -> Result<(), String> {
    if read_configured_inference_config().is_none() {
        *status.lock().await = SetupStatus::default();
        return Err("Choose an inference source before starting OpenJarvis.".into());
    }
    let b = backend.inner().clone();
    let s = status.inner().clone();
    start_managed_boot(b, s).await;
    Ok(())
}

#[tauri::command]
async fn stop_backend(backend: tauri::State<'_, SharedBackend>) -> Result<(), String> {
    backend.lock().await.stop_all().await;
    Ok(())
}

/// Whether long-term memory is on, for the Settings switch.
#[tauri::command]
async fn get_memory_enabled() -> Result<bool, String> {
    Ok(guest_memory_enabled(
        &std::fs::read_to_string(config_toml_path()).unwrap_or_default(),
    ))
}

/// The Settings switch: write `[memory] enabled`, then restart the engine,
/// which reads it only at start (automatic memory, recall into prompts).
#[tauri::command]
async fn set_memory_enabled(
    enabled: bool,
    backend: tauri::State<'_, SharedBackend>,
    status: tauri::State<'_, SharedStatus>,
) -> Result<(), String> {
    let path = config_toml_path();
    let existing = std::fs::read_to_string(&path).unwrap_or_default();
    let updated = guest_memory_switch_config(&existing, enabled)?;
    if updated == existing {
        return Ok(());
    }
    std::fs::write(&path, updated).map_err(|e| format!("Failed to write config.toml: {}", e))?;
    let b = backend.inner().clone();
    let s = status.inner().clone();
    b.lock().await.stop_all().await;
    start_managed_boot(b, s).await;
    Ok(())
}

/// Abort startup, stop every child, discard an unworkable source, and return
/// the UI to the inert chooser. This is the recovery path for setup failures.
#[tauri::command]
async fn reset_inference_source(
    backend: tauri::State<'_, SharedBackend>,
    status: tauri::State<'_, SharedStatus>,
) -> Result<(), String> {
    backend.lock().await.stop_all().await;
    discard_pending_inference_setup()?;
    *status.lock().await = SetupStatus::default();
    Ok(())
}

#[tauri::command]
async fn check_health(api_url: String) -> Result<serde_json::Value, String> {
    let url = format!(
        "{}/health",
        if api_url.is_empty() {
            api_base()
        } else {
            api_url
        }
    );
    let resp = reqwest::get(&url)
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    // 503 is the engine up with its model unreachable; the app tells that apart.
    if !resp.status().is_success() {
        return Err(format!("HTTP {}", resp.status().as_u16()));
    }
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_energy(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/telemetry/energy", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_telemetry(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/telemetry/stats", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_traces(api_url: String, limit: u32) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/traces?limit={}", base, limit))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_trace(api_url: String, trace_id: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/traces/{}", base, trace_id))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_learning_stats(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/learning/stats", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_learning_policy(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/learning/policy", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_memory_stats(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/memory/stats", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn search_memory(
    api_url: String,
    query: String,
    top_k: u32,
) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let client = reqwest::Client::new();
    let resp = client
        .post(format!("{}/v1/memory/search", base))
        .json(&serde_json::json!({"query": query, "top_k": top_k}))
        .send()
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_agents(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/agents", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn fetch_models(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/models", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

#[tauri::command]
async fn run_jarvis_command(args: Vec<String>) -> Result<String, String> {
    let uv_bin = resolve_bin("uv");

    let cmd_args = uv_run_args(&exe_wheel_args(), std::iter::once("jarvis".into()).chain(args.iter().cloned()));

    let mut cmd = tokio::process::Command::new(&uv_bin);
    cmd.args(&cmd_args);
    prepare_subprocess_for_appimage(&mut cmd);
    // Run from the project root so `uv run jarvis` resolves the OpenJarvis
    // project regardless of the app's launch cwd. In a packaged install the
    // cwd isn't the checkout, so without this `jarvis` isn't found and the
    // backend never starts — the UI then shows "Failed to get response"
    // (see #531).
    if let Some(ref root) = find_project_root() {
        cmd.current_dir(root);
    }

    let is_serve = args.first().map(|a| a.as_str() == "serve").unwrap_or(false);

    if !is_serve {
        // Short-lived command (e.g. `stop`, `status`): wait for it and return
        // its captured output.
        let output = cmd
            .output()
            .await
            .map_err(|e| format!("Failed to launch jarvis: {}", e))?;
        return if output.status.success() {
            Ok(String::from_utf8_lossy(&output.stdout).to_string())
        } else {
            Err(String::from_utf8_lossy(&output.stderr).to_string())
        };
    }

    // `jarvis serve` is a long-running server that never exits. The old code
    // used `.output()`, which waits for the process to exit and so hung this
    // command forever — the "Start" button never resolved (#531). Spawn it
    // detached instead, drain stderr (a full 4 KB Windows pipe can otherwise
    // stall the child mid-startup, #309), and poll /health for readiness.
    cmd.stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::piped());
    let mut child = cmd
        .spawn()
        .map_err(|e| format!("Failed to launch jarvis serve: {}", e))?;

    let tail: StderrTail = Arc::new(Mutex::new(Vec::new()));
    if let Some(stderr) = child.stderr.take() {
        spawn_jarvis_stderr_drainer(stderr, tail.clone());
    }

    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(2))
        .build()
        .map_err(|e| format!("Failed to build HTTP client: {}", e))?;
    let url = format!("http://127.0.0.1:{}/health", jarvis_port());
    let deadline = tokio::time::Instant::now() + Duration::from_secs(120);

    loop {
        // Surface an early crash (bad venv, missing Rust ext, etc.) right away
        // instead of waiting out the full readiness timeout.
        if let Ok(Some(status)) = child.try_wait() {
            let stderr = String::from_utf8_lossy(tail.lock().await.as_slice()).into_owned();
            return Err(format!(
                "jarvis serve exited (code {:?}) before becoming healthy:\n{}",
                status.code(),
                stderr.trim()
            ));
        }
        if let Ok(resp) = client.get(&url).send().await {
            if resp.status().is_success() {
                // Leave the server running (the Child is detached on drop —
                // kill_on_drop defaults to false); `stop` tears it down.
                return Ok(format!(
                    "jarvis serve is ready on http://127.0.0.1:{}",
                    jarvis_port()
                ));
            }
        }
        if tokio::time::Instant::now() >= deadline {
            return Err(format!(
                "jarvis serve did not become healthy on port {} within 120s.",
                jarvis_port()
            ));
        }
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
}

#[tauri::command]
async fn fetch_savings(api_url: String) -> Result<serde_json::Value, String> {
    let base = if api_url.is_empty() {
        api_base()
    } else {
        api_url
    };
    let resp = reqwest::get(format!("{}/v1/savings", base))
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    resp.json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))
}

/// How long one transcription may run end to end. A meeting recording of an
/// hour or two is transcribed on a laptop CPU, so this is deliberately far
/// above the minutes a spoken note takes; it only ends a request that hangs.
const TRANSCRIBE_TIMEOUT: Duration = Duration::from_secs(4 * 60 * 60);

/// The MIME type to send with an audio file: the one the webview reported for
/// it, else one named by the extension (a file picked from disk can report
/// none), else the recorder's own `audio/webm`.
fn audio_mime(reported: &str, filename: &str) -> String {
    let reported = reported.trim();
    if !reported.is_empty() {
        return reported.to_string();
    }
    let ext = filename.rsplit_once('.').map(|(_, e)| e.to_ascii_lowercase());
    match ext.as_deref() {
        Some("mp3") => "audio/mpeg",
        Some("m4a") => "audio/mp4",
        Some("wav") => "audio/wav",
        Some("ogg") => "audio/ogg",
        _ => "audio/webm",
    }
    .to_string()
}

/// What `transcribe_audio` takes beside the audio and its name.
#[derive(Default, serde::Deserialize)]
#[serde(default, rename_all = "camelCase")]
struct TranscribeOptions {
    hotwords: Option<String>,
    language: Option<String>,
    api_key: Option<String>,
}

/// Transcribe audio via the speech API endpoint. The audio travels as the raw
/// request body, never as a JSON number array: a recording of an hour is tens
/// of megabytes. Metadata rides in ASCII headers: `x-api-url`, `x-filename`
/// (the server reads only its extension), `x-mime` and, when there are any,
/// `x-options`: `TranscribeOptions` as JSON.
#[tauri::command]
async fn transcribe_audio(request: tauri::ipc::Request<'_>) -> Result<serde_json::Value, String> {
    let tauri::ipc::InvokeBody::Raw(audio_data) = request.body() else {
        return Err("Transcription failed: the audio was not sent as raw bytes".to_string());
    };
    let header = |name: &str| -> String {
        request
            .headers()
            .get(name)
            .and_then(|v| v.to_str().ok())
            .map(str::to_string)
            .unwrap_or_default()
    };
    let api_url = header("x-api-url");
    let filename = header("x-filename");
    let mime = audio_mime(&header("x-mime"), &filename);
    let options: TranscribeOptions = match header("x-options").as_str() {
        "" => TranscribeOptions::default(),
        json => serde_json::from_str(json)
            .map_err(|e| format!("Transcription failed: bad options: {}", e))?,
    };
    let url = format!("{}/v1/speech/transcribe", api_url);
    let client = reqwest::Client::builder()
        .timeout(TRANSCRIBE_TIMEOUT)
        .build()
        .map_err(|e| format!("Failed to create client: {}", e))?;

    let part = reqwest::multipart::Part::bytes(audio_data.clone())
        .file_name(filename)
        .mime_str(&mime)
        .map_err(|e| format!("Failed to create multipart: {}", e))?;

    let mut form = reqwest::multipart::Form::new().part("file", part);
    // Optional vocabulary hint, e.g. the wake word in hands-free mode.
    if let Some(words) = options.hotwords.filter(|w| !w.trim().is_empty()) {
        form = form.text("hotwords", words);
    }
    if let Some(lang) = options.language.filter(|l| !l.trim().is_empty()) {
        form = form.text("language", lang);
    }

    let mut request = client.post(&url);
    if let Some(key) = options.api_key.filter(|key| !key.is_empty()) {
        request = request.bearer_auth(key);
    }
    let resp = request
        .multipart(form)
        .send()
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    let status = resp.status();
    let body = resp
        .text()
        .await
        .map_err(|e| format!("Invalid response: {}", e))?;
    if !status.is_success() {
        let detail = serde_json::from_str::<serde_json::Value>(&body)
            .ok()
            .and_then(|value| {
                value
                    .get("detail")
                    .and_then(|detail| detail.as_str())
                    .map(str::to_string)
            })
            .filter(|detail| !detail.is_empty())
            .unwrap_or(body);
        return Err(format!(
            "Transcription failed ({}): {}",
            status.as_u16(),
            detail
        ));
    }
    serde_json::from_str(&body).map_err(|e| format!("Invalid response: {}", e))
}

/// Submit savings to Supabase leaderboard.
#[tauri::command]
async fn submit_savings(
    supabase_url: String,
    supabase_key: String,
    payload: serde_json::Value,
) -> Result<bool, String> {
    if supabase_url.is_empty() || supabase_key.is_empty() {
        return Ok(false);
    }
    let client = reqwest::Client::new();
    let resp = client
        .post(format!(
            "{}/rest/v1/savings_entries?on_conflict=anon_id",
            supabase_url
        ))
        .header("Content-Type", "application/json")
        .header("apikey", &supabase_key)
        .header("Authorization", format!("Bearer {}", supabase_key))
        .header("Prefer", "resolution=merge-duplicates")
        .json(&payload)
        .send()
        .await
        .map_err(|e| format!("Supabase POST failed: {}", e))?;
    Ok(resp.status().is_success())
}

// ---------------------------------------------------------------------------
// Cloud API key management
// ---------------------------------------------------------------------------

const SECURE_KEY_SERVICE: &str = "OpenJarvis Cloud Keys";
// A first-run custom credential is kept in its own secure-storage slot until
// the managed backend has passed every readiness gate.  In particular, do not
// overwrite an existing <ENGINE>_API_KEY while setup can still be cancelled.
const PENDING_INFERENCE_API_KEY: &str = "OPENJARVIS_PENDING_INFERENCE_API_KEY";
const MANAGED_CLOUD_KEY_NAMES: &[&str] = &[
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "ATLASCLOUD_API_KEY",
    "MINIMAX_API_KEY",
    "TAVILY_API_KEY",
];

/// Legacy path used by older desktop builds. New saves never write here.
fn legacy_cloud_keys_path() -> std::path::PathBuf {
    let home = home_dir();
    std::path::PathBuf::from(home)
        .join(".openjarvis")
        .join("cloud-keys.env")
}

fn validate_cloud_key_name(key_name: &str) -> Result<(), String> {
    let valid = !key_name.is_empty()
        && key_name.len() <= 128
        && key_name.ends_with("_API_KEY")
        && key_name
            .chars()
            .all(|ch| ch.is_ascii_uppercase() || ch.is_ascii_digit() || ch == '_');
    if valid {
        Ok(())
    } else {
        Err(format!("Invalid API key name: {}", key_name))
    }
}

fn engine_api_key_name(engine: &str) -> String {
    let normalized: String = engine
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() {
                ch.to_ascii_uppercase()
            } else {
                '_'
            }
        })
        .collect();
    let trimmed = normalized.trim_matches('_');
    let engine_name = if trimmed.is_empty() {
        CUSTOM_FALLBACK_ENGINE.to_ascii_uppercase()
    } else {
        trimmed.to_string()
    };
    format!("{}_API_KEY", engine_name)
}

fn managed_cloud_key_names() -> Vec<String> {
    let mut names: Vec<String> = MANAGED_CLOUD_KEY_NAMES
        .iter()
        .map(|name| (*name).to_string())
        .collect();

    let cfg = read_inference_config();
    if matches!(&cfg.kind, SourceKind::Custom) {
        let engine = cfg
            .engine
            .unwrap_or_else(|| CUSTOM_FALLBACK_ENGINE.to_string());
        let key_name = engine_api_key_name(&engine);
        if validate_cloud_key_name(&key_name).is_ok() {
            names.push(key_name);
        }
    }

    names.sort();
    names.dedup();
    names
}

fn secure_store_get(key_name: &str) -> Result<Option<String>, String> {
    validate_cloud_key_name(key_name)?;
    let entry = keyring::Entry::new(SECURE_KEY_SERVICE, key_name).map_err(|err| {
        format!(
            "Failed to open secure key storage for {}: {}",
            key_name, err
        )
    })?;
    match entry.get_password() {
        Ok(value) => Ok(Some(value)),
        Err(keyring::Error::NoEntry) => Ok(None),
        Err(err) => Err(format!(
            "Failed to read {} from secure key storage: {}",
            key_name, err
        )),
    }
}

fn secure_store_set(key_name: &str, key_value: &str) -> Result<(), String> {
    validate_cloud_key_name(key_name)?;
    let entry = keyring::Entry::new(SECURE_KEY_SERVICE, key_name).map_err(|err| {
        format!(
            "Failed to open secure key storage for {}: {}",
            key_name, err
        )
    })?;
    if key_value.is_empty() {
        return match entry.delete_credential() {
            Ok(()) => Ok(()),
            Err(keyring::Error::NoEntry) => Ok(()),
            Err(err) => Err(format!(
                "Failed to remove {} from secure key storage: {}",
                key_name, err
            )),
        };
    }
    entry
        .set_password(key_value)
        .map_err(|err| format!("Failed to save {} in secure key storage: {}", key_name, err))
}

trait InferenceCredentialStore: Send + Sync {
    fn get(&self, key_name: &str) -> Result<Option<String>, String>;
    fn set(&self, key_name: &str, key_value: &str) -> Result<(), String>;
}

struct SystemInferenceCredentialStore;

impl InferenceCredentialStore for SystemInferenceCredentialStore {
    fn get(&self, key_name: &str) -> Result<Option<String>, String> {
        secure_store_get(key_name)
    }

    fn set(&self, key_name: &str, key_value: &str) -> Result<(), String> {
        secure_store_set(key_name, key_value)
    }
}

fn read_legacy_cloud_keys() -> Vec<(String, String)> {
    let path = legacy_cloud_keys_path();
    let mut keys = Vec::new();
    if let Ok(contents) = std::fs::read_to_string(&path) {
        for line in contents.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            if let Some((k, v)) = line.split_once('=') {
                keys.push((k.trim().to_string(), v.trim().to_string()));
            }
        }
    }
    keys
}

fn migrate_legacy_cloud_keys() {
    let path = legacy_cloud_keys_path();
    if !path.exists() {
        return;
    }

    let legacy_keys = read_legacy_cloud_keys();
    if legacy_keys.is_empty() {
        let _ = std::fs::remove_file(&path);
        return;
    }

    let mut migrated_all = true;
    for (key, value) in legacy_keys {
        if value.is_empty() {
            continue;
        }
        if secure_store_set(&key, &value).is_err() {
            migrated_all = false;
        }
    }

    if migrated_all {
        let _ = std::fs::remove_file(path);
    }
}

/// Read cloud keys from secure desktop storage and return key=value pairs.
fn read_cloud_keys() -> Vec<(String, String)> {
    migrate_legacy_cloud_keys();
    managed_cloud_key_names()
        .into_iter()
        .filter_map(|key| match secure_store_get(&key) {
            Ok(Some(value)) if !value.is_empty() => Some((key, value)),
            _ => None,
        })
        .collect()
}

/// A Windows guest installer carries a prebuilt `openjarvis_rust` wheel in
/// `wheels/` beside the exe, so the laptop needs no Rust or Visual Studio.
/// `--no-sources` makes uv ignore the path source (which would build from Rust)
/// and take the package by name from that folder.
/// `--python` follows the wheel's `cpXY` tag, so uv uses (or downloads) that
/// interpreter instead of whatever Python the PC already has.
fn bundled_wheel_args(dir: &std::path::Path) -> Vec<String> {
    let wheel = std::fs::read_dir(dir).ok().and_then(|rd| {
        rd.flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .find(|n| n.starts_with("openjarvis_rust-") && n.ends_with(".whl"))
    });
    let Some(wheel) = wheel else {
        return Vec::new();
    };
    let mut args = vec![
        "--no-sources".into(),
        "--find-links".into(),
        dir.display().to_string(),
    ];
    // Name: openjarvis_rust-<ver>-cp312-cp312-<platform>.whl; an abi3 wheel
    // (cp310-abi3) runs on any later Python, so the PC's own one is kept.
    let parts: Vec<&str> = wheel.split('-').collect();
    if parts.get(3) != Some(&"abi3") {
        if let Some(tag) = parts.get(2).and_then(|t| t.strip_prefix("cp3")) {
            args.extend(["--python".into(), format!("3.{tag}")]);
        }
    }
    args
}

/// `bundled_wheel_args` for the bundle's `wheels/` folder.
fn exe_wheel_args() -> Vec<String> {
    bundle_dir()
        .map(|p| bundled_wheel_args(&p.join("wheels")))
        .unwrap_or_default()
}

/// `uv run` re-locks before it runs, so it needs the same wheel source as the
/// sync: without it uv looks for the Rust crate's path source, which a bundled
/// engine does not carry, and fails (or builds from source with cargo).
fn uv_run_args(wheel_args: &[String], rest: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut a = vec!["run".to_string()];
    a.extend(wheel_args.iter().cloned());
    a.extend(rest);
    a
}

/// What first launch does about the engine folder. A guest installer carries the
/// engine source in `engine/` beside the exe, stamped with its commit; an upstream
/// build carries none and clones.
#[derive(Debug, PartialEq)]
enum BundleAction {
    /// No bundle: today's clone path.
    Clone,
    /// Folder absent or empty: copy the bundle in.
    Copy,
    /// Folder made by an older bundle: replace its files, keep `.venv`.
    Refresh,
    /// Same stamp, or a folder the bundle never made: do not touch.
    Leave,
}

fn bundle_action(
    bundle_stamp: Option<&str>,
    target_stamp: Option<&str>,
    target_exists_nonempty: bool,
) -> BundleAction {
    match (bundle_stamp, target_stamp) {
        (None, _) => BundleAction::Clone,
        (Some(_), None) if !target_exists_nonempty => BundleAction::Copy,
        (Some(_), None) => BundleAction::Leave,
        (Some(b), Some(t)) if b != t => BundleAction::Refresh,
        (Some(_), Some(_)) => BundleAction::Leave,
    }
}

const ENGINE_STAMP: &str = ".engine-bundle";
const RESEARCH_STAMP: &str = "vendor/research/.research-commit";

/// The research commit an engine folder carries (`scripts/bundle-research.sh`), if any.
fn read_research_stamp(dir: &std::path::Path) -> Option<String> {
    let s = std::fs::read_to_string(dir.join(RESEARCH_STAMP)).ok()?;
    Some(s.trim().to_string()).filter(|s| !s.is_empty())
}

/// An installed engine with the bundle's own stamp still refreshes when the bundle carries
/// another research commit (or one where the install had none, or the reverse): a new pin
/// reaches an installed app though the engine stamp did not change.
fn bundle_action_with_research(
    action: BundleAction,
    bundle_research: Option<&str>,
    installed_research: Option<&str>,
    installed_is_ours: bool,
) -> BundleAction {
    if action == BundleAction::Leave && installed_is_ours && bundle_research != installed_research {
        BundleAction::Refresh
    } else {
        action
    }
}

fn read_stamp(dir: &std::path::Path) -> Option<String> {
    let s = std::fs::read_to_string(dir.join(ENGINE_STAMP)).ok()?;
    Some(s.trim().to_string()).filter(|s| !s.is_empty())
}

fn copy_tree(src: &std::path::Path, dst: &std::path::Path) -> std::io::Result<()> {
    std::fs::create_dir_all(dst)?;
    for e in std::fs::read_dir(src)? {
        let e = e?;
        let to = dst.join(e.file_name());
        if e.file_type()?.is_dir() {
            copy_tree(&e.path(), &to)?;
        } else {
            std::fs::copy(e.path(), to)?;
        }
    }
    Ok(())
}

/// Puts the bundle's files in `target`. A refresh first removes everything but
/// `.venv` (uv's environment, expensive to rebuild). The stamp is written last, so
/// an interrupted copy reads as unstamped, never as a finished bundle.
fn install_bundle(
    bundle: &std::path::Path,
    target: &std::path::Path,
    refresh: bool,
) -> std::io::Result<()> {
    if refresh {
        for e in std::fs::read_dir(target)? {
            let e = e?;
            if e.file_name() == ".venv" {
                continue;
            }
            if e.file_type()?.is_dir() {
                std::fs::remove_dir_all(e.path())?;
            } else {
                std::fs::remove_file(e.path())?;
            }
        }
    }
    std::fs::create_dir_all(target)?;
    for e in std::fs::read_dir(bundle)? {
        let e = e?;
        if e.file_name() == ENGINE_STAMP {
            continue;
        }
        let to = target.join(e.file_name());
        if e.file_type()?.is_dir() {
            copy_tree(&e.path(), &to)?;
        } else {
            std::fs::copy(e.path(), to)?;
        }
    }
    std::fs::copy(bundle.join(ENGINE_STAMP), target.join(ENGINE_STAMP))?;
    Ok(())
}

// Parsed by build.rs too; compiled here only so its tests run with `cargo test --lib`.
#[cfg(test)]
mod google_client;
mod door_link;

/// The Google OAuth client a guest build carries (read by the engine's
/// `get_client_credentials`). Both values or nothing: Gmail stays unconfigured.
fn google_client_env(id: Option<&str>, secret: Option<&str>) -> Vec<(&'static str, String)> {
    match (id.filter(|v| !v.is_empty()), secret.filter(|v| !v.is_empty())) {
        (Some(i), Some(s)) => vec![
            ("OPENJARVIS_GOOGLE_CLIENT_ID", i.to_string()),
            ("OPENJARVIS_GOOGLE_CLIENT_SECRET", s.to_string()),
        ],
        _ => Vec::new(),
    }
}

/// Overlay a staged first-run credential onto the child-process environment.
/// The durable provider key remains untouched until setup is confirmed.
fn cloud_keys_for_inference(cfg: &InferenceConfig) -> Vec<(String, String)> {
    with_door_token(cloud_keys_with_staged(cfg), cfg, &SystemInferenceCredentialStore)
}

/// The engine's keys with the website sign-in of the saved door, and no other device token: a
/// `pdt_` key belongs to one site, so it goes to the engine only as that site's door source, never
/// as whatever key slot a later source reads.
fn with_door_token(
    mut keys: Vec<(String, String)>,
    cfg: &InferenceConfig,
    store: &dyn InferenceCredentialStore,
) -> Vec<(String, String)> {
    keys.retain(|(_, value)| !value.starts_with(DOOR_TOKEN_PREFIX));
    if let Some(token) = saved_door_token(store, cfg) {
        let name = engine_api_key_name(cfg.engine.as_deref().unwrap_or(CUSTOM_FALLBACK_ENGINE));
        keys.retain(|(k, _)| *k != name);
        keys.push((name, token));
    }
    keys
}

fn cloud_keys_with_staged(cfg: &InferenceConfig) -> Vec<(String, String)> {
    let mut keys = read_cloud_keys();
    let Some(credential) = PendingInferenceCredential::for_config(cfg) else {
        return keys;
    };
    let Ok(Some(staged)) = secure_store_get(PENDING_INFERENCE_API_KEY) else {
        return keys;
    };
    if staged.is_empty() {
        return keys;
    }
    keys.retain(|(name, _)| name != &credential.target_key);
    keys.push((credential.target_key, staged));
    keys
}

async fn reload_cloud_keys_at(reload_url: &str, keys: Vec<(String, String)>) {
    let key_map: serde_json::Map<String, serde_json::Value> = keys
        .into_iter()
        .map(|(key, value)| (key, serde_json::Value::String(value)))
        .collect();
    let _ = reqwest::Client::new()
        .post(reload_url)
        .json(&serde_json::json!({ "keys": key_map }))
        .timeout(std::time::Duration::from_secs(10))
        .send()
        .await;
}

/// Hot-reload only a live server process launched and owned by this desktop
/// process.  A healthy-looking loopback listener is not proof of ownership and
/// must never receive raw credentials.
async fn reload_cloud_keys_for_owned_backend(
    backend: &SharedBackend,
    status: &SharedStatus,
    keys: Vec<(String, String)>,
) {
    let reload_url = format!("http://127.0.0.1:{}/v1/cloud/reload", jarvis_port());
    reload_cloud_keys_for_owned_backend_at(backend, status, keys, &reload_url).await;
}

async fn reload_cloud_keys_for_owned_backend_at(
    backend: &SharedBackend,
    status: &SharedStatus,
    keys: Vec<(String, String)>,
    reload_url: &str,
) {
    if !status.lock().await.server_ready {
        return;
    }

    // Keep the manager lock for the request so stop/reset cannot kill our
    // child and let an unrelated process claim the port between the ownership
    // check and the credential POST.
    let mut manager = backend.lock().await;
    let Some(handle) = manager.jarvis.as_mut() else {
        return;
    };
    if !matches!(handle.child.try_wait(), Ok(None)) {
        return;
    }
    reload_cloud_keys_at(reload_url, keys).await;
}

/// The name the save dialog offers: the file name alone, never a path, so the
/// page cannot pick where the file lands; the person does, in the dialog.
fn save_name(name: &str) -> String {
    let kept: String = name
        .chars()
        .filter(|c| !matches!(c, '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|') && !c.is_control())
        .collect();
    let kept = kept.trim().trim_start_matches('.').trim().to_string();
    if kept.is_empty() { "document".to_string() } else { kept }
}

/// Save bytes the page made (a document, a picture) where the person picks.
/// WebKitGTK drops `<a download>` here (no download handler is set), so the
/// desktop saves through this dialog. `None` when the person cancels.
#[tauri::command]
async fn save_file_as(
    app: tauri::AppHandle,
    name: String,
    bytes: Vec<u8>,
) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let mut dialog = app.dialog().file().set_file_name(save_name(&name));
    // Without a folder the dialog opens in the process's working directory: inside
    // the AppImage mount on Linux, read-only and meaningless to the person. Linux
    // knows Downloads only from user-dirs.dirs, which a minimal desktop lacks.
    if let Ok(folder) = app.path().download_dir().or_else(|_| app.path().home_dir()) {
        dialog = dialog.set_directory(folder);
    }
    let Some(picked) = dialog.blocking_save_file() else {
        return Ok(None);
    };
    let path = picked.into_path().map_err(|e| e.to_string())?;
    std::fs::write(&path, bytes).map_err(|e| format!("could not write {}: {e}", path.display()))?;
    Ok(Some(path.display().to_string()))
}

/// Save a single cloud API key to secure desktop storage.
#[tauri::command]
async fn save_cloud_key(
    key_name: String,
    key_value: String,
    backend: tauri::State<'_, SharedBackend>,
    status: tauri::State<'_, SharedStatus>,
) -> Result<(), String> {
    let key_value = key_value.trim().to_string();
    secure_store_set(&key_name, &key_value)?;

    // Tell only our own ready child to hot-reload its cloud engine.  Posting to
    // a merely responsive port would disclose the raw key to a port squatter.
    reload_cloud_keys_for_owned_backend(
        backend.inner(),
        status.inner(),
        vec![(key_name, key_value)],
    )
    .await;

    Ok(())
}

/// Get which cloud providers have keys configured (without exposing values).
#[tauri::command]
async fn get_cloud_key_status() -> Result<serde_json::Value, String> {
    migrate_legacy_cloud_keys();
    let status: Vec<serde_json::Value> = managed_cloud_key_names()
        .into_iter()
        .map(|key| {
            let set = matches!(secure_store_get(&key), Ok(Some(value)) if !value.is_empty());
            serde_json::json!({ "key": key, "set": set })
        })
        .collect();
    Ok(serde_json::json!(status))
}

/// Return the current inference-source config for the Settings UI.
#[tauri::command]
async fn get_inference_source() -> Result<InferenceConfig, String> {
    Ok(read_inference_config())
}

/// Persist the chosen inference source. `host` is normalized to a bare base
/// URL. For custom endpoints, an optional API key is stored in secure desktop
/// storage under `<ENGINE>_API_KEY`. Applies on next app launch.
#[tauri::command]
async fn set_inference_source(
    kind: String,
    model: Option<String>,
    host: Option<String>,
    engine: Option<String>,
    api_key: Option<String>,
    pending: Option<bool>,
    door: Option<bool>,
) -> Result<(), String> {
    let kind = match kind.as_str() {
        "ollama" => SourceKind::Ollama,
        "custom" => SourceKind::Custom,
        other => return Err(format!("Unknown inference source kind: {:?}", other)),
    };
    let cfg = InferenceConfig {
        kind,
        confirmed: !pending.unwrap_or(false),
        model: model.filter(|m| !m.is_empty()),
        host: host.map(|h| normalize_host(&h)).filter(|h| !h.is_empty()),
        engine: engine.filter(|e| !e.is_empty()),
        door: door.unwrap_or(false) && kind == SourceKind::Custom,
    };
    let store = SystemInferenceCredentialStore;
    let api_key = api_key
        .map(|key| key.trim().to_string())
        .filter(|key| !key.is_empty());
    // A website sign-in just made for this door is kept in the door's own slot, bound to its site
    // (never in the engine's key slot), once the source is saved.
    let parked = match (&api_key, cfg.door, cfg.host.as_deref()) {
        (None, true, Some(host)) => parked_door_token(&store, host),
        _ => None,
    };
    if let SourceKind::Custom = cfg.kind {
        if cfg.host.is_none() {
            return Err("A server URL is required for a custom endpoint.".into());
        }
        if cfg.model.as_deref().unwrap_or("").is_empty() {
            return Err("A model name is required for a custom endpoint.".into());
        }
    }

    let previous = read_inference_config();
    let previous_token = saved_door_token(&store, &previous);
    if cfg.door {
        // A friend's Pronis: the same tool restrictions a guest build starts with.
        let profile = saved_door_profile(&cfg).ok_or("The door address or model is missing.")?;
        write_guest_tools_at(&profile, &config_toml_path())?;
    }
    if cfg.confirmed {
        persist_confirmed_inference_config(&cfg, api_key.as_deref(), &store)?;
    } else {
        stage_pending_inference_config(&cfg, api_key.as_deref(), &store)?;
    }
    // What the slot holds after this save decides what is signed out: a token this save keeps is
    // never revoked.
    let plan = plan_door_save(&previous, previous_token, &cfg, parked);
    if let (Some(token), Some(host)) = (&plan.store_token, cfg.host.as_deref()) {
        secure_store_set(DOOR_TOKEN_KEY, &format!("{host} {token}"))?;
        let _ = secure_store_set(DOOR_LINK_KEY, "");
    } else if plan.clear_slot {
        let _ = secure_store_set(DOOR_TOKEN_KEY, "");
    }
    if let (Some(token), Some(old_host)) = (&plan.sign_out, previous.host.as_deref()) {
        sign_out_of_door(old_host, token).await;
    }
    // A sign-in parked for another address, or left behind by a save that is no door, is not kept.
    if let Some((site, token)) = take_bound(&store, DOOR_LINK_KEY) {
        sign_out_of_door(&site, &token).await;
    }
    // Leaving a friend's door (for another door, a local model or a key): what names that door goes,
    // so searches, speech and pages stop reaching it. Done only once the new choice is saved, and
    // never for the door a build was made for, whose seed is not written again.
    let baked = build_guest_profile().map(|p| p.door);
    if let Some(old) = previous.host.as_deref().filter(|_| previous.kind == SourceKind::Custom && previous.host != cfg.host) {
        if baked.as_deref() != Some(normalize_host(old).as_str()) {
            let path = config_toml_path();
            if let Ok(existing) = std::fs::read_to_string(&path) {
                let updated = leave_door_config(&existing, old)?;
                if updated != existing {
                    std::fs::write(&path, updated).map_err(|e| format!("Failed to write config.toml: {}", e))?;
                }
            }
        }
    }
    Ok(())
}

/// What the friend step shows when a friend's website wants a sign-in. The setup card tells this
/// text apart (`door.ts`, `needsSignIn`), so the two move together.
const SIGN_IN_NEEDED: &str = "Your friend's Pronis has a website. Sign in there to connect this computer.";
const SIGNED_OUT: &str = "Signed out of your friend's Pronis: sign in again.";

/// The first model a door lists on `/v1/models`, or a plain-English reason it could not be read.
/// `site` is a friend's website (no `*.ts.net`, no port): there a refusal means "sign in", not
/// "Tailscale". Pure, so tests pass the status and body explicitly.
fn door_model_from(status: u16, body: &str, site: bool) -> Result<String, String> {
    match status {
        200 => {}
        401 if site && body.contains("signed_out") => return Err(SIGNED_OUT.into()),
        403 if body.contains("owner_on_web") => return Err("That is your own Pronis: it is not reached through its website. Use Tailscale, or sign in with a friend's address.".into()),
        301 | 302 | 303 | 307 | 308 | 401 | 403 if site => return Err(SIGN_IN_NEEDED.into()),
        401 => return Err("Tailscale is not signed in on this computer. Sign in with the account your friend added, then try again.".into()),
        403 => return Err("This computer is not on your friend's list yet. Ask them to add your Tailscale account on their Sharing panel.".into()),
        503 => return Err("Your friend has turned sharing off for now. Ask them to turn it on.".into()),
        404 => return Err("That address does not look like a Pronis. Check it on your friend's Sharing panel.".into()),
        other => return Err(format!("Your friend's Pronis answered with an error ({other}). Try again in a moment.")),
    }
    let value: serde_json::Value = match serde_json::from_str(body) {
        Ok(v) => v,
        // A website behind sign-in answers 200 with its login page.
        Err(_) if site && body.trim_start().starts_with('<') => return Err(SIGN_IN_NEEDED.into()),
        Err(_) => return Err("That address answered, but not like a Pronis. Check it on your friend's Sharing panel.".into()),
    };
    value["data"]
        .as_array()
        .and_then(|models| models.iter().find_map(|m| m["id"].as_str()))
        .filter(|id| !id.trim().is_empty())
        .map(str::to_string)
        .ok_or_else(|| "Your friend's Pronis is reachable but offers no model right now. Ask them to check it.".to_string())
}

/// Where a friend's website sign-in parks its token until the source is saved (a cancelled setup
/// keeps nothing): `"<site> <token>"`, so a token made for one site is never saved for another.
const DOOR_LINK_KEY: &str = "OPENJARVIS_DOOR_LINK_API_KEY";
/// Where the saved friend's Pronis keeps its sign-in, in the same `"<site> <token>"` form and in a
/// slot of its own: no other source reads it, and it is handed out only for the site it names.
const DOOR_TOKEN_KEY: &str = "OPENJARVIS_DOOR_TOKEN_API_KEY";
/// Device tokens a friend's website hands out.
const DOOR_TOKEN_PREFIX: &str = door_link::TOKEN_PREFIX;

/// The token a `"<site> <token>"` slot holds, only when it is for `host`.
fn bound_token(store: &dyn InferenceCredentialStore, key: &str, host: &str) -> Option<String> {
    let value = store.get(key).ok().flatten()?;
    let (site, token) = value.split_once(' ')?;
    (site == host && token.starts_with(DOOR_TOKEN_PREFIX)).then(|| token.to_string())
}

fn parked_door_token(store: &dyn InferenceCredentialStore, host: &str) -> Option<String> {
    bound_token(store, DOOR_LINK_KEY, host)
}

/// The device token for the door at `host`: one just parked by a sign-in, else the saved door's
/// own when this source already is that door.
fn door_token_for(store: &dyn InferenceCredentialStore, cfg: &InferenceConfig, host: &str) -> Option<String> {
    parked_door_token(store, host).or_else(|| saved_door_token(store, cfg).filter(|_| cfg.host.as_deref() == Some(host)))
}

/// The token the saved source (a friend's Pronis) sends: only the one made for that source's site.
fn saved_door_token(store: &dyn InferenceCredentialStore, cfg: &InferenceConfig) -> Option<String> {
    if !cfg.door || cfg.kind != SourceKind::Custom {
        return None;
    }
    bound_token(store, DOOR_TOKEN_KEY, cfg.host.as_deref()?)
}

/// The device token and door URL the engine's own env gets.
fn door_env_token(cfg: &InferenceConfig, store: &dyn InferenceCredentialStore) -> Option<(String, String)> {
    Some((saved_door_token(store, cfg)?, cfg.host.clone()?))
}

/// What a save does with the website sign-ins.
#[derive(Debug, PartialEq, Eq)]
struct DoorSavePlan {
    /// The parked token the door slot is to hold.
    store_token: Option<String>,
    /// The door slot is emptied.
    clear_slot: bool,
    /// The previous door's token that no longer stays, to end at its site.
    sign_out: Option<String>,
}

fn plan_door_save(
    previous: &InferenceConfig,
    previous_token: Option<String>,
    next: &InferenceConfig,
    parked: Option<String>,
) -> DoorSavePlan {
    // The same site saved again with no new sign-in keeps the token it has.
    let keeps = next.door && next.kind == SourceKind::Custom && next.host == previous.host && parked.is_none();
    DoorSavePlan {
        clear_slot: parked.is_none() && !keeps,
        sign_out: previous_token.filter(|old| !keeps && parked.as_deref() != Some(old.as_str())),
        store_token: parked,
    }
}

/// Empty a `"<site> <token>"` slot and hand back what it held.
fn take_bound(store: &dyn InferenceCredentialStore, key: &str) -> Option<(String, String)> {
    let value = store.get(key).ok().flatten()?;
    let _ = store.set(key, "");
    let (site, token) = value.split_once(' ')?;
    token.starts_with(DOOR_TOKEN_PREFIX).then(|| (site.to_string(), token.to_string()))
}

/// Every website sign-in this computer holds (parked or saved), forgotten; the caller ends them at the sites.
fn take_door_sign_ins(store: &dyn InferenceCredentialStore) -> Vec<(String, String)> {
    [DOOR_LINK_KEY, DOOR_TOKEN_KEY].into_iter().filter_map(|k| take_bound(store, k)).collect()
}

/// End sign-ins at their sites without waiting (best effort), from code that cannot await.
fn spawn_sign_outs(list: Vec<(String, String)>) {
    #[cfg(not(test))]
    for (host, token) in list {
        tauri::async_runtime::spawn(async move { sign_out_of_door(&host, &token).await });
    }
    #[cfg(test)]
    let _ = list;
}

fn door_https(door: &str) -> Result<String, String> {
    let host = normalize_host(door);
    if host.starts_with("https://") {
        Ok(host)
    } else {
        Err("The address must start with https://".into())
    }
}

/// Read the model a friend's Pronis offers (the first on its `/v1/models`). Done here, not in
/// the webview: the door sets no cross-origin headers on that route. Carries the device token
/// when this computer has signed in to the friend's website.
#[tauri::command]
async fn door_model(door: String) -> Result<String, String> {
    let host = door_https(&door)?;
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        // A website behind sign-in answers with a redirect: that is the signal, not a page to follow.
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|e| e.to_string())?;
    let mut req = client.get(format!("{host}/v1/models"));
    if let Some(token) = door_token_for(&SystemInferenceCredentialStore, &read_inference_config(), &host) {
        req = req.bearer_auth(token);
    }
    let resp = req
        .send()
        .await
        .map_err(|_| "Could not reach that address. Check it, and that Tailscale is on, then try again.".to_string())?;
    let status = resp.status().as_u16();
    let body = resp.text().await.unwrap_or_default();
    door_model_from(status, &body, !door_link::is_tailnet_door(&host))
}

/// Sign in to a friend's website: the system browser, then a token parked in the keychain for
/// `set_inference_source` to keep. Returns who signed in and the device's name there.
#[tauri::command]
#[allow(deprecated)] // shell open: the desktop has no opener plugin and the capability is already granted
async fn link_door(app: tauri::AppHandle, door: String) -> Result<serde_json::Value, String> {
    use tauri_plugin_shell::ShellExt;
    let site = door_https(&door)?;
    if door_link::is_tailnet_door(&site) {
        return Err("That is a Tailscale address: it needs no website sign-in.".into());
    }
    let linked = door_link::link(
        &site,
        |url| app.shell().open(url, None).map_err(|e| format!("Could not open your browser: {e}")),
        door_link::WAIT,
    )
    .await?;
    secure_store_set(DOOR_LINK_KEY, &format!("{site} {}", linked.token))?;
    Ok(serde_json::json!({ "login": linked.login, "device": linked.device }))
}

/// The Cancel and Back buttons of the friend step: stops a sign-in still waiting for the browser,
/// and ends one already made but not saved (the token is revoked at the site and forgotten).
#[tauri::command]
async fn cancel_link_door() {
    door_link::cancel();
    if let Some((site, token)) = take_bound(&SystemInferenceCredentialStore, DOOR_LINK_KEY) {
        sign_out_of_door(&site, &token).await;
    }
}

/// The saved friend's Pronis device token, for the webview's own calls to it (reviews, queue).
/// None on every other source: no other key leaves the keychain this way.
#[tauri::command]
fn door_token() -> Option<(String, String)> {
    door_env_token(&read_inference_config(), &SystemInferenceCredentialStore).map(|(token, site)| (site, token))
}

/// End this computer's sign-in at the friend's website: tell it, then forget the token. The
/// server call may fail (offline, already revoked); the token goes either way.
async fn sign_out_of_door(host: &str, token: &str) {
    if let Ok(client) = reqwest::Client::builder().timeout(Duration::from_secs(5)).build() {
        let _ = client.delete(format!("{host}/app/token")).bearer_auth(token).send().await;
    }
}

/// Pull a model via Ollama (called from frontend download button).
#[tauri::command]
async fn pull_ollama_model(model_name: String) -> Result<serde_json::Value, String> {
    pull_model(&model_name)
        .await
        .map_err(|e| format!("Failed to pull {}: {}", model_name, e))?;
    Ok(serde_json::json!({"status": "ok", "model": model_name}))
}

/// Delete a model from Ollama.
#[tauri::command]
async fn delete_ollama_model(model_name: String) -> Result<serde_json::Value, String> {
    let url = format!("http://127.0.0.1:{}/api/delete", OLLAMA_PORT);
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(30))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client
        .delete(&url)
        .json(&serde_json::json!({"name": model_name}))
        .send()
        .await
        .map_err(|e| format!("Delete failed: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Delete returned status {}", resp.status()));
    }
    Ok(serde_json::json!({"status": "deleted", "model": model_name}))
}

// ---------------------------------------------------------------------------
// Inference-source selection (<engine home>/inference.json)
// ---------------------------------------------------------------------------

#[derive(serde::Serialize, serde::Deserialize, Clone, Copy, Debug, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
enum SourceKind {
    Ollama,
    Custom,
}

impl Default for SourceKind {
    fn default() -> Self {
        SourceKind::Ollama
    }
}

#[derive(serde::Serialize, serde::Deserialize, Clone, Debug, Default)]
struct InferenceConfig {
    #[serde(default)]
    kind: SourceKind,
    /// First-run choices stay pending until the complete backend reaches
    /// ready. Legacy configs predate this field and remain trusted.
    #[serde(default = "legacy_config_is_confirmed")]
    confirmed: bool,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    model: Option<String>,
    /// Bare base URL (no trailing `/v1`), custom only.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    host: Option<String>,
    /// OpenAI-compatible engine key (e.g. "lmstudio"), custom only.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    engine: Option<String>,
    /// The source is a friend's Pronis door chosen at first run (a build with no door
    /// compiled in): the app then behaves as a guest build does. Custom only.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    door: bool,
}

fn legacy_config_is_confirmed() -> bool {
    true
}

/// Path to the inference-source config (`inference.json` in the app's engine home).
fn inference_config_path() -> std::path::PathBuf {
    app_engine_home().join("inference.json")
}

fn remove_inference_config_at(path: &std::path::Path) -> Result<(), String> {
    match std::fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(err) => Err(format!("Failed to clear inference config: {}", err)),
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct PendingInferenceCredential {
    target_key: String,
}

impl PendingInferenceCredential {
    fn for_config(cfg: &InferenceConfig) -> Option<Self> {
        if cfg.confirmed || !matches!(cfg.kind, SourceKind::Custom) {
            return None;
        }
        let engine = cfg.engine.as_deref().unwrap_or(CUSTOM_FALLBACK_ENGINE);
        Some(Self {
            target_key: engine_api_key_name(engine),
        })
    }
}

fn restore_credential(
    store: &dyn InferenceCredentialStore,
    key_name: &str,
    previous: Option<&str>,
) -> Result<(), String> {
    store.set(key_name, previous.unwrap_or(""))
}

/// Persist a returning-user source and its optional credential as one logical
/// transaction. If the config write fails, restore the exact prior key.
fn persist_confirmed_inference_config(
    cfg: &InferenceConfig,
    api_key: Option<&str>,
    store: &dyn InferenceCredentialStore,
) -> Result<(), String> {
    persist_confirmed_inference_config_at(cfg, api_key, store, inference_config_path().as_path())
}

fn persist_confirmed_inference_config_at(
    cfg: &InferenceConfig,
    api_key: Option<&str>,
    store: &dyn InferenceCredentialStore,
    path: &std::path::Path,
) -> Result<(), String> {
    let Some(api_key) = api_key else {
        return write_inference_config_at(cfg, path);
    };
    let Some(target_key) = (matches!(cfg.kind, SourceKind::Custom))
        .then(|| engine_api_key_name(cfg.engine.as_deref().unwrap_or(CUSTOM_FALLBACK_ENGINE)))
    else {
        return write_inference_config_at(cfg, path);
    };

    let previous = store
        .get(&target_key)
        .map_err(|err| format!("Could not read the existing API key: {}", err))?;
    store
        .set(&target_key, api_key)
        .map_err(|err| format!("Could not store the API key: {}", err))?;
    if let Err(config_err) = write_inference_config_at(cfg, path) {
        return match restore_credential(store, &target_key, previous.as_deref()) {
            Ok(()) => Err(config_err),
            Err(restore_err) => Err(format!(
                "{}; additionally could not restore the previous API key: {}",
                config_err, restore_err
            )),
        };
    }
    Ok(())
}

/// Stage a first-run key in a dedicated secure slot. The real provider key is
/// not touched until the managed server is healthy and setup is confirmed.
fn stage_pending_inference_config(
    cfg: &InferenceConfig,
    api_key: Option<&str>,
    store: &dyn InferenceCredentialStore,
) -> Result<(), String> {
    stage_pending_inference_config_at(cfg, api_key, store, inference_config_path().as_path())
}

fn stage_pending_inference_config_at(
    cfg: &InferenceConfig,
    api_key: Option<&str>,
    store: &dyn InferenceCredentialStore,
    path: &std::path::Path,
) -> Result<(), String> {
    // A new choice supersedes any interrupted prior attempt. Fail closed if
    // secure storage cannot clear it: otherwise a stale secret could be bound
    // to the wrong engine when boot begins.
    store
        .set(PENDING_INFERENCE_API_KEY, "")
        .map_err(|err| format!("Could not clear a pending API key: {}", err))?;
    if matches!(cfg.kind, SourceKind::Custom) {
        if let Some(api_key) = api_key {
            store
                .set(PENDING_INFERENCE_API_KEY, api_key)
                .map_err(|err| format!("Could not stage the API key: {}", err))?;
        }
    }

    if let Err(config_err) = write_inference_config_at(cfg, path) {
        return match store.set(PENDING_INFERENCE_API_KEY, "") {
            Ok(()) => Err(config_err),
            Err(cleanup_err) => Err(format!(
                "{}; additionally could not discard the staged API key: {}",
                config_err, cleanup_err
            )),
        };
    }
    Ok(())
}

fn discard_pending_inference_setup() -> Result<(), String> {
    discard_pending_inference_setup_at(
        inference_config_path().as_path(),
        &SystemInferenceCredentialStore,
    )
}

fn discard_pending_inference_setup_at(
    path: &std::path::Path,
    store: &dyn InferenceCredentialStore,
) -> Result<(), String> {
    // The source goes, so its website sign-in goes with it: never left for the next source to find.
    spawn_sign_outs(take_door_sign_ins(store));
    let key_result = store.set(PENDING_INFERENCE_API_KEY, "");
    let config_result = remove_inference_config_at(path);
    match (key_result, config_result) {
        (Ok(()), Ok(())) => Ok(()),
        (Err(key_err), Ok(())) => Err(format!("Failed to discard pending API key: {}", key_err)),
        (Ok(()), Err(config_err)) => Err(config_err),
        (Err(key_err), Err(config_err)) => Err(format!(
            "{}; additionally failed to discard pending API key: {}",
            config_err, key_err
        )),
    }
}

/// Rolls a first-run choice back whenever boot exits before confirmation.
/// Confirmed returning-user configs are never removed by a transient outage.
struct PendingInferenceRollback {
    path: Option<std::path::PathBuf>,
    credential: Option<PendingInferenceCredential>,
    credential_store: Option<Arc<dyn InferenceCredentialStore>>,
}

impl PendingInferenceRollback {
    fn new(cfg: &InferenceConfig) -> Self {
        Self {
            path: (!cfg.confirmed).then_some(inference_config_path()),
            credential: PendingInferenceCredential::for_config(cfg),
            credential_store: (!cfg.confirmed).then(|| {
                Arc::new(SystemInferenceCredentialStore) as Arc<dyn InferenceCredentialStore>
            }),
        }
    }

    #[cfg(test)]
    fn at_path(cfg: &InferenceConfig, path: std::path::PathBuf) -> Self {
        Self {
            path: (!cfg.confirmed).then_some(path),
            credential: None,
            credential_store: None,
        }
    }

    #[cfg(test)]
    fn at_path_with_store(
        cfg: &InferenceConfig,
        path: std::path::PathBuf,
        credential_store: Arc<dyn InferenceCredentialStore>,
    ) -> Self {
        Self {
            path: (!cfg.confirmed).then_some(path),
            credential: PendingInferenceCredential::for_config(cfg),
            credential_store: (!cfg.confirmed).then_some(credential_store),
        }
    }

    fn disarm(&mut self) {
        self.path = None;
        self.credential = None;
        self.credential_store = None;
    }

    fn staged_credential_present(&self) -> Result<bool, String> {
        let (Some(_), Some(store)) = (&self.credential, &self.credential_store) else {
            return Ok(false);
        };
        Ok(matches!(
            store.get(PENDING_INFERENCE_API_KEY)?,
            Some(value) if !value.is_empty()
        ))
    }

    /// Commit a staged first-run choice only after every readiness gate has
    /// succeeded.  Keeping this operation on the rollback guard makes all
    /// successful exits use the same write-then-disarm ordering: if the write
    /// fails (or the future is cancelled), `Drop` removes the staged file.
    fn confirm(&mut self, cfg: &mut InferenceConfig) -> Result<(), String> {
        if cfg.confirmed {
            self.disarm();
            return Ok(());
        }

        let path = self
            .path
            .as_ref()
            .ok_or_else(|| "Pending inference setup lost its rollback path.".to_string())?;
        let mut confirmed = cfg.clone();
        confirmed.confirmed = true;

        let mut promoted: Option<(String, Option<String>)> = None;
        if let (Some(credential), Some(store)) = (&self.credential, &self.credential_store) {
            if let Some(staged) = store.get(PENDING_INFERENCE_API_KEY)? {
                if !staged.is_empty() {
                    let previous = store.get(&credential.target_key)?;
                    store.set(&credential.target_key, &staged)?;
                    if let Err(cleanup_err) = store.set(PENDING_INFERENCE_API_KEY, "") {
                        let restore_result = restore_credential(
                            store.as_ref(),
                            &credential.target_key,
                            previous.as_deref(),
                        );
                        return match restore_result {
                            Ok(()) => Err(cleanup_err),
                            Err(restore_err) => Err(format!(
                                "{}; additionally could not restore the previous API key: {}",
                                cleanup_err, restore_err
                            )),
                        };
                    }
                    promoted = Some((credential.target_key.clone(), previous));
                }
            }
        }

        if let Err(config_err) = write_inference_config_at(&confirmed, path) {
            if let (Some((target_key, previous)), Some(store)) = (promoted, &self.credential_store)
            {
                return match restore_credential(store.as_ref(), &target_key, previous.as_deref()) {
                    Ok(()) => Err(config_err),
                    Err(restore_err) => Err(format!(
                        "{}; additionally could not restore the previous API key: {}",
                        config_err, restore_err
                    )),
                };
            }
            return Err(config_err);
        }
        *cfg = confirmed;
        self.disarm();
        Ok(())
    }
}

impl Drop for PendingInferenceRollback {
    fn drop(&mut self) {
        if let Some(path) = self.path.take() {
            let _ = std::fs::remove_file(path);
        }
        // A first-run boot that did not reach ready: its staged key and its website sign-in go.
        let store = self.credential_store.take();
        if let Some(store) = store {
            if self.credential.take().is_some() {
                let _ = store.set(PENDING_INFERENCE_API_KEY, "");
            }
            spawn_sign_outs(take_door_sign_ins(store.as_ref()));
        }
    }
}

/// Parse only an explicitly persisted source choice. Missing/invalid config is
/// intentionally `None`: callers on the boot path must wait for setup rather
/// than silently falling back to Ollama.
fn parse_configured_inference_config(text: &str) -> Option<InferenceConfig> {
    let value = serde_json::from_str::<serde_json::Value>(text).ok()?;
    if !value.as_object()?.contains_key("kind") {
        return None;
    }
    serde_json::from_value::<InferenceConfig>(value).ok()
}

fn read_configured_inference_config() -> Option<InferenceConfig> {
    std::fs::read_to_string(inference_config_path())
        .ok()
        .and_then(|text| parse_configured_inference_config(&text))
}

/// Read the on-disk inference config, or the Ollama default if absent.
fn read_inference_config() -> InferenceConfig {
    read_configured_inference_config().unwrap_or_default()
}

/// Write the inference config to disk (pretty JSON).
fn write_inference_config(cfg: &InferenceConfig) -> Result<(), String> {
    let path = inference_config_path();
    write_inference_config_at(cfg, &path)
}

fn write_inference_config_at(cfg: &InferenceConfig, path: &std::path::Path) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let json = serde_json::to_string_pretty(cfg).map_err(|e| e.to_string())?;
    std::fs::write(path, json + "\n").map_err(|e| format!("Failed to save inference config: {}", e))
}

/// Upsert `[engine.<engine>] host = "<host>"` into an existing config.toml
/// string, preserving all other content/formatting. Pure: string in, string out.
fn upsert_engine_host(existing: &str, engine: &str, host: &str) -> Result<String, String> {
    upsert_toml_value(existing, &["engine", engine, "host"], host.into(), true)
}

/// Set the value at `path` (tables created on the way) in a config.toml
/// string, preserving all other content/formatting. With `overwrite` false a
/// key that is already there is left as the user wrote it. A path that runs
/// through something other than a table is an error, never a panic.
fn upsert_toml_value(
    existing: &str,
    path: &[&str],
    value: toml_edit::Value,
    overwrite: bool,
) -> Result<String, String> {
    let mut doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    let (leaf, parents) = path.split_last().ok_or("Empty config.toml path")?;
    let mut table = doc.as_table_mut();
    for key in parents {
        table = table
            .entry(key)
            .or_insert_with(|| toml_edit::Item::Table(toml_edit::Table::new()))
            .as_table_mut()
            .ok_or_else(|| format!("config.toml: `{}` is not a table", key))?;
    }
    if overwrite || !table.contains_key(leaf) {
        table.insert(leaf, toml_edit::Item::Value(value));
    }
    Ok(doc.to_string())
}

// ---------------------------------------------------------------------------
// Guest profile (compile-time opt-in; default = upstream)
// ---------------------------------------------------------------------------

/// The tools a guest build offers. `[tools] enabled` REPLACES the engine's
/// defaults, so everything wanted is named. Every name here must be a tool in
/// `ToolRegistry` (`openjarvis/tools/__init__.py`) or one an MCP server in
/// `[tools.mcp]` offers under exactly that name (the engine filters MCP tools
/// by the same list and never prefixes them): the engine drops an unknown name
/// silently.
const GUEST_TOOLS: &[&str] = &[
    "think",
    // An earlier attachment read again word for word (server/long_input.py).
    "read_document",
    // Two attached versions of a document compared in code; only the
    // differences come back (tools/compare_documents.py).
    "compare_documents",
    "calculator",
    "web_search",
    // A picture made on the owner's box through the door's `/v1/images/generations`
    // (`[speech] api_base`, no cloud), shown in the chat (tools/image_tool.py).
    "image_generate",
    // A short video made on the owner's box through the door's
    // `/v1/videos/generations`, shown in the chat (tools/video_tool.py).
    "video_generate",
    // A document the person saves as Word, PDF or Markdown, made from the
    // model's Markdown by this engine (tools/document_tool.py).
    "document_write",
    "gmail_search_emails",
    "gmail_get_thread",
    "gmail_list_unread",
    "gmail_move",
    "gmail_draft",
    // Drive, Calendar and Contacts: reads, plus five writes that cannot
    // delete (a new Doc, text added to or one passage replaced in a Doc, a
    // file into the bin folder, a guest-less event).
    "gdrive_search_files",
    "gdrive_get_document",
    "gdrive_list_recent",
    "gdrive_save",
    "gdrive_bin",
    "gdocs_append",
    "gdocs_replace",
    "calendar_get_events_today",
    "calendar_search_events",
    "calendar_next_meeting",
    "calendar_add_event",
    "contacts_find",
    "contacts_get_info",
    // The owner's read-only pages and his research method, served by the
    // door's MCP endpoint.
    "pages_search",
    "pages_read",
    "research",
    // A fact the person asks to keep, into the same store automatic memory
    // fills (`[memory] enabled`), which Settings lists and deletes from.
    // `memory_manage` is left out: its MEMORY.md is a second memory that
    // Settings would not show.
    "remember",
];

/// Name of the guest build's MCP server in `[tools.mcp] servers`.
const OWNER_PAGES_SERVER: &str = "owner-pages";

/// The tools taken from that server. The engine drops any other it offers.
const OWNER_PAGES_TOOLS: &[&str] = &["pages_search", "pages_read", "research"];

/// Seconds the engine waits on one call to that server. An extended research
/// runs up to 1500 s at the door, which then answers with its own message; a
/// minute more lets that message arrive instead of a transport timeout.
const OWNER_PAGES_TIMEOUT_S: u64 = 1560;

/// What a build made for staff of one owner is preconfigured with: the owner's
/// "guest door" (an OpenAI-compatible server on his tailnet) and the model he
/// serves there. Both are set at compile time (`OPENJARVIS_GUEST_DOOR`,
/// `OPENJARVIS_GUEST_MODEL`); nothing about them is in the repository.
#[derive(Debug, Clone, PartialEq, Eq)]
struct GuestProfile {
    /// Bare door URL, no trailing `/v1` (the engine re-appends its prefix).
    door: String,
    model: String,
}

/// Guest mode is both settings present and non-empty. Pure, so tests pass
/// the values explicitly.
fn guest_profile(door: Option<&str>, model: Option<&str>) -> Option<GuestProfile> {
    let door = normalize_host(door?);
    let model = model?.trim();
    if door.is_empty() || model.is_empty() {
        return None;
    }
    Some(GuestProfile {
        door,
        model: model.to_string(),
    })
}

/// The one place the guest settings are read from the build.
fn build_guest_profile() -> Option<GuestProfile> {
    guest_profile(
        option_env!("OPENJARVIS_GUEST_DOOR"),
        option_env!("OPENJARVIS_GUEST_MODEL"),
    )
}

/// A friend's Pronis chosen at first run (a build with no door compiled in) counts as a
/// door when the saved source says so: a Custom source marked `door`, with host and model.
fn saved_door_profile(cfg: &InferenceConfig) -> Option<GuestProfile> {
    if !cfg.door || cfg.kind != SourceKind::Custom {
        return None;
    }
    guest_profile(cfg.host.as_deref(), cfg.model.as_deref())
}

/// The door this run talks to: the build's own door wins, else the saved choice.
fn resolve_guest_profile(
    baked: Option<GuestProfile>,
    saved: Option<&InferenceConfig>,
) -> Option<GuestProfile> {
    baked.or_else(|| saved.and_then(saved_door_profile))
}

/// `resolve_guest_profile` over the saved source on disk.
fn guest_profile_now() -> Option<GuestProfile> {
    resolve_guest_profile(build_guest_profile(), read_configured_inference_config().as_ref())
}

/// The inference source a guest build starts on: the generic OpenAI-compatible
/// engine (`CUSTOM_FALLBACK_ENGINE`) at the door. Confirmed up front because
/// the build itself is the owner's consent; there is no model to download.
fn guest_inference_config(profile: &GuestProfile) -> InferenceConfig {
    InferenceConfig {
        kind: SourceKind::Custom,
        confirmed: true,
        model: Some(profile.model.clone()),
        host: Some(profile.door.clone()),
        engine: Some(CUSTOM_FALLBACK_ENGINE.to_string()),
        door: false,
    }
}

/// Whether the saved source still points at the build's door.
fn on_guest_door(cfg: &InferenceConfig, profile: &GuestProfile) -> bool {
    cfg.kind == SourceKind::Custom
        && cfg.host.as_deref().map(normalize_host).as_deref() == Some(profile.door.as_str())
}

/// The saved source moved onto the build's model, when it is still the build's
/// door with another model: a newer installer for the same door changes what an
/// existing install runs (the seed only runs on a first start). A source the
/// user moved elsewhere is left alone.
fn guest_model_update(cfg: &InferenceConfig, profile: &GuestProfile) -> Option<InferenceConfig> {
    if !on_guest_door(cfg, profile) || cfg.model.as_deref() == Some(profile.model.as_str()) {
        return None;
    }
    Some(InferenceConfig {
        model: Some(profile.model.clone()),
        ..cfg.clone()
    })
}

/// Speech through the door's `/v1/audio/speech` and `/v1/audio/transcriptions`,
/// so no speech model is downloaded on the laptop; the door picks its own
/// voice. The backends are written only when absent, so a user's own pick
/// stands; `api_base` follows the build's door.
fn guest_speech_config(existing: &str, profile: &GuestProfile) -> Result<String, String> {
    let out = upsert_toml_value(existing, &["speech", "backend"], "openai".into(), false)?;
    let out = upsert_toml_value(&out, &["speech", "tts_backend"], "openai_tts".into(), false)?;
    let out = upsert_toml_value(&out, &["speech", "voice_id"], "".into(), false)?;
    let base = format!("{}/v1", profile.door);
    upsert_toml_value(&out, &["speech", "api_base"], base.as_str().into(), true)
}

/// An install that still runs on the build's door gets the speech keys on every
/// launch, like its model; a source the user moved elsewhere is left alone.
fn ensure_guest_speech_at(
    config_toml: &std::path::Path,
    profile: &GuestProfile,
    cfg: &InferenceConfig,
) -> Result<(), String> {
    if !on_guest_door(cfg, profile) {
        return Ok(());
    }
    let existing = std::fs::read_to_string(config_toml).unwrap_or_default();
    let updated = guest_speech_config(&existing, profile)?;
    if updated == existing {
        return Ok(());
    }
    if let Some(parent) = config_toml.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    std::fs::write(config_toml, updated).map_err(|e| format!("Failed to write config.toml: {}", e))
}

/// Add the guest tool tables to a config.toml string. Each key is written
/// only when absent, so a later edit by the user is never overwritten.
fn guest_tools_config(existing: &str, profile: &GuestProfile) -> Result<String, String> {
    let tools: toml_edit::Array = GUEST_TOOLS.iter().copied().collect();
    let out = upsert_toml_value(existing, &["tools", "enabled"], tools.into(), false)?;
    let out = upsert_toml_value(
        &out,
        &["tools", "web_search", "engine"],
        "searxng".into(),
        false,
    )?;
    // The door answers `GET /v1/search`; the engine appends `/search`.
    let url = format!("{}/v1", profile.door);
    let out = upsert_toml_value(
        &out,
        &["tools", "web_search", "searxng_url"],
        url.as_str().into(),
        false,
    )?;
    // Staff test the page-reading `web_search`; one edit back to "snippets" undoes it.
    let out = upsert_toml_value(
        &out,
        &["tools", "web_search", "reading"],
        "pages".into(),
        false,
    )?;
    // `servers` is one JSON string (the engine's format). Written only when
    // absent, so a user's own MCP servers are never replaced; `include_tools`
    // keeps the guest side to the named tools whatever the door adds.
    let servers = serde_json::json!([{
        "name": OWNER_PAGES_SERVER,
        "url": format!("{}/mcp", profile.door),
        "include_tools": OWNER_PAGES_TOOLS,
        "timeout": OWNER_PAGES_TIMEOUT_S,
    }])
    .to_string();
    let out = upsert_toml_value(
        &out,
        &["tools", "mcp", "servers"],
        servers.as_str().into(),
        false,
    )?;
    // Deep Research runs the owner's research at the door, not the local
    // agent over a knowledge store staff never fill.
    let out = upsert_toml_value(
        &out,
        &["deep_research", "tool"],
        "research".into(),
        false,
    )?;
    // Staff transcribe meeting recordings on a laptop CPU: the engine's
    // base/float16 default is for a GPU.
    let out = upsert_toml_value(&out, &["speech", "model"], "small".into(), false)?;
    let out = upsert_toml_value(&out, &["speech", "compute_type"], "int8".into(), false)?;
    let out = guest_speech_config(&out, profile)?;
    let out = guest_security_config(&out)?;
    // Written at the seed, so guest_v105_config leaves a fresh install alone.
    let out = upsert_toml_value(&out, &["analytics", "enabled"], false.into(), false)?;
    // Likewise for guest_v109_config: GUEST_TOOLS already names compare_documents.
    let out = upsert_toml_value(&out, &[COMPARE_MARKER[0], COMPARE_MARKER[1]], true.into(), false)?;
    // Memory stays on the person's computer, so it is on unless they turn it off.
    let out = upsert_toml_value(&out, &["memory", "enabled"], true.into(), false)?;
    let out = guest_memory_explicit_config(&out)?;
    let out = upsert_toml_value(&out, &[MEMORY_MARKER[0], MEMORY_MARKER[1]], true.into(), false)?;
    let out = upsert_toml_value(&out, &[DOCUMENTS_MARKER[0], DOCUMENTS_MARKER[1]], true.into(), false)?;
    upsert_toml_value(&out, &[VIDEOS_MARKER[0], VIDEOS_MARKER[1]], true.into(), false)
}

/// The key that marks memory as lent: `[guest] memory_lent`.
const MEMORY_MARKER: [&str; 2] = ["guest", "memory_lent"];

/// Installs seeded before memory was lent: add `remember` and turn
/// `[memory] enabled` on, once. Keyed on the marker, as guest_v109_config is,
/// so a person who turned memory off in Settings keeps it off.
fn guest_memory_lent_config(existing: &str) -> Result<String, String> {
    match lend_tool_once(existing, "remember", MEMORY_MARKER)? {
        None => Ok(existing.to_string()),
        Some(out) => guest_memory_explicit_config(&guest_memory_switch_config(&out, true)?),
    }
}

/// Lend `tool` once to an install seeded before it was lent: added to
/// `[tools] enabled` and `marker` written, so a person who later takes the
/// tool out keeps it out (keying on the tool's absence instead would put it
/// back on every launch). None when `marker` is already there; a config with
/// no `[tools] enabled` list (the user removed it) is only marked.
fn lend_tool_once(existing: &str, tool: &str, marker: [&str; 2]) -> Result<Option<String>, String> {
    let mut doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    if doc.get(marker[0]).and_then(|g| g.get(marker[1])).is_some() {
        return Ok(None);
    }
    if let Some(enabled) = doc
        .get_mut("tools")
        .and_then(|t| t.get_mut("enabled"))
        .and_then(|e| e.as_array_mut())
    {
        if !enabled.iter().any(|t| t.as_str() == Some(tool)) {
            enabled.push(tool);
        }
    }
    upsert_toml_value(&doc.to_string(), &[marker[0], marker[1]], true.into(), false).map(Some)
}

/// The key that marks `document_write` as lent: `[guest] documents_lent`.
const DOCUMENTS_MARKER: [&str; 2] = ["guest", "documents_lent"];

/// Installs seeded before documents were made in the chat (1.0.18): lend
/// `document_write` once.
fn guest_documents_lent_config(existing: &str) -> Result<String, String> {
    Ok(lend_tool_once(existing, "document_write", DOCUMENTS_MARKER)?
        .unwrap_or_else(|| existing.to_string()))
}

/// The key that marks `video_generate` as lent: `[guest] videos_lent`.
const VIDEOS_MARKER: [&str; 2] = ["guest", "videos_lent"];

/// Installs seeded before the Video chip: lend `video_generate` once.
fn guest_videos_lent_config(existing: &str) -> Result<String, String> {
    Ok(lend_tool_once(existing, "video_generate", VIDEOS_MARKER)?
        .unwrap_or_else(|| existing.to_string()))
}

/// Only what the person asks to remember: automatic extraction would make a
/// model call per exchange on the host's box, and the door runs one request per
/// login at a time, so it could refuse the person's next message (owner's
/// choice, 2026-11-12).
fn guest_memory_explicit_config(existing: &str) -> Result<String, String> {
    upsert_toml_value(existing, &["memory", "extract"], false.into(), false)
}

/// The Settings switch: `[memory] enabled`, the one key the engine reads for
/// automatic memory, recall into prompts and the `remember` tool.
fn guest_memory_switch_config(existing: &str, enabled: bool) -> Result<String, String> {
    upsert_toml_value(existing, &["memory", "enabled"], enabled.into(), true)
}

/// Whether `[memory] enabled` is on; missing reads as off, the engine's default.
fn guest_memory_enabled(existing: &str) -> bool {
    existing
        .parse::<toml_edit::DocumentMut>()
        .ok()
        .and_then(|d| d.get("memory").and_then(|m| m.get("enabled")).and_then(|v| v.as_bool()))
        .unwrap_or(false)
}

/// The key that marks `compare_documents` as lent: `[guest] compare_documents_lent`.
/// The engine ignores it (it reads only keys it knows).
const COMPARE_MARKER: [&str; 2] = ["guest", "compare_documents_lent"];

/// Installs seeded before 1.0.9: lend `compare_documents` once. Keyed on
/// `[guest] compare_documents_lent` missing: written here (and at the seed,
/// where the tool is already in the list), it marks the step done, so a user
/// who later takes the tool out of `[tools] enabled` keeps it out. Keying on
/// the tool's absence from the list instead would put it back on every launch.
/// A config with no `[tools] enabled` list (the user removed it) is only marked.
fn guest_v109_config(existing: &str) -> Result<String, String> {
    Ok(lend_tool_once(existing, "compare_documents", COMPARE_MARKER)?
        .unwrap_or_else(|| existing.to_string()))
}

/// Installs seeded before 1.0.5: lend `read_document` (W5-4) and turn
/// upstream's usage analytics off, as the owner's own engine has them (its
/// PostHog server is a third party). Keyed on `[analytics]` missing: written
/// here, it marks the step done, so a later edit by the user stands.
fn guest_v105_config(existing: &str) -> Result<String, String> {
    let mut doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    if doc.get("analytics").is_some() {
        return Ok(existing.to_string());
    }
    if let Some(enabled) = doc
        .get_mut("tools")
        .and_then(|t| t.get_mut("enabled"))
        .and_then(|e| e.as_array_mut())
    {
        if !enabled.iter().any(|t| t.as_str() == Some("read_document")) {
            enabled.push("read_document");
        }
    }
    upsert_toml_value(&doc.to_string(), &["analytics", "enabled"], false.into(), false)
}

/// The engine's own injection defences, on for staff: outside content (mail,
/// a shared Doc, a page) is stamped, and a risky action after it, or a
/// sink-policy hit, is put to the staff member as an approval card. No
/// `[security] always_ask_approvers`: this engine runs without auth and only
/// always-ask tools check it, which staff do not have. The PII scanner is off:
/// the model is the host's, it already reads whole mails, and masking addresses
/// and phone numbers only broke replies and drafts to contacts; the secret
/// scanner stays on. Written only when absent so a user's edit stands; run on
/// every launch so an install that predates the keys gets them.
fn guest_security_config(existing: &str) -> Result<String, String> {
    let out = upsert_toml_value(existing, &["security", "taint_tracking"], true.into(), false)?;
    let out = upsert_toml_value(&out, &["security", "pii_scanner"], false.into(), false)?;
    upsert_toml_value(&out, &["security", "sink_policy_asks"], true.into(), false)
}

/// An install seeded before the door lent `research`: its owner-pages server
/// takes only the page tools and times out at the transport's 60 s. Once, keyed
/// on `research` missing from that server's `include_tools`: add it there and
/// to `[tools] enabled`, and set the server's timeout. After that the config
/// is the user's again, so removing `research` from `enabled` stands. A config
/// with no owner-pages server (the user replaced it) is left alone.
fn guest_research_config(existing: &str) -> Result<String, String> {
    let mut doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    let Some(raw) = doc
        .get("tools")
        .and_then(|t| t.get("mcp"))
        .and_then(|m| m.get("servers"))
        .and_then(|s| s.as_str())
    else {
        return Ok(existing.to_string());
    };
    let Ok(mut servers) = serde_json::from_str::<serde_json::Value>(raw) else {
        return Ok(existing.to_string());
    };
    let Some(server) = servers
        .as_array_mut()
        .and_then(|list| list.iter_mut().find(|s| s["name"] == OWNER_PAGES_SERVER))
    else {
        return Ok(existing.to_string());
    };
    let Some(include) = server["include_tools"].as_array_mut() else {
        return Ok(existing.to_string());
    };
    if include.iter().any(|t| t == "research") {
        return Ok(existing.to_string());
    }
    include.push("research".into());
    if server.get("timeout").is_none() {
        server["timeout"] = OWNER_PAGES_TIMEOUT_S.into();
    }
    doc["tools"]["mcp"]["servers"] = toml_edit::value(servers.to_string());
    if let Some(enabled) = doc["tools"]
        .get_mut("enabled")
        .and_then(|e| e.as_array_mut())
    {
        if !enabled.iter().any(|t| t.as_str() == Some("research")) {
            enabled.push("research");
        }
    }
    upsert_toml_value(
        &doc.to_string(),
        &["deep_research", "tool"],
        "research".into(),
        false,
    )
}

/// Every launch of a guest build: add the `[security]` keys an older
/// `config.toml` lacks, and lend `research`, `read_document`,
/// `compare_documents` and memory to an install seeded before them.
/// Nothing is written when there is nothing to add.
fn ensure_guest_security_at(config_toml: &std::path::Path) -> Result<(), String> {
    let existing = std::fs::read_to_string(config_toml).unwrap_or_default();
    let updated = guest_videos_lent_config(&guest_documents_lent_config(&guest_memory_lent_config(
        &guest_v109_config(&guest_v105_config(&guest_research_config(&guest_security_config(&existing)?)?)?)?,
    )?)?)?;
    if updated == existing {
        return Ok(());
    }
    if let Some(parent) = config_toml.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    std::fs::write(config_toml, updated).map_err(|e| format!("Failed to write config.toml: {}", e))
}

/// The guest tool tables, written to `config.toml` (the guest build's first start and a
/// friend's Pronis chosen at first run both go through here).
/// The settings a friend's door wrote that name the door itself (`guest_tools_config`), taken out
/// once the person leaves that door. Only a value still pointing at `old_door` goes, so a key the
/// person changed by hand stays. Pure: string in, string out.
fn leave_door_config(existing: &str, old_door: &str) -> Result<String, String> {
    let old = normalize_host(old_door);
    let mut doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    let v1 = format!("{}/v1", old);
    if let Some(ws) = doc.get_mut("tools").and_then(|t| t.get_mut("web_search")).and_then(|t| t.as_table_mut()) {
        if ws.get("searxng_url").and_then(|v| v.as_str()) == Some(v1.as_str()) {
            ws.remove("searxng_url");
            if ws.get("engine").and_then(|v| v.as_str()) == Some("searxng") {
                ws.remove("engine");
            }
            // Deep Research's `research` tool runs at the door; without it the local agent does the work.
            if let Some(dr) = doc.get_mut("deep_research").and_then(|t| t.as_table_mut()) {
                if dr.get("tool").and_then(|v| v.as_str()) == Some("research") {
                    dr.remove("tool");
                }
            }
        }
    }
    if let Some(sp) = doc.get_mut("speech").and_then(|t| t.as_table_mut()) {
        if sp.get("api_base").and_then(|v| v.as_str()) == Some(v1.as_str()) {
            for key in ["api_base", "backend", "tts_backend", "voice_id"] {
                sp.remove(key);
            }
        }
    }
    if let Some(mcp) = doc.get_mut("tools").and_then(|t| t.get_mut("mcp")).and_then(|t| t.as_table_mut()) {
        let pages = format!("{}/mcp", old);
        if let Some(text) = mcp.get("servers").and_then(|v| v.as_str()) {
            if let Ok(serde_json::Value::Array(list)) = serde_json::from_str::<serde_json::Value>(text) {
                let kept: Vec<serde_json::Value> = list
                    .into_iter()
                    .filter(|server| server.get("url").and_then(|u| u.as_str()) != Some(pages.as_str()))
                    .collect();
                if kept.is_empty() {
                    mcp.remove("servers");
                } else {
                    mcp.insert("servers", toml_edit::value(serde_json::Value::Array(kept).to_string()));
                }
            }
        }
    }
    Ok(doc.to_string())
}

/// The module the app on its own loads so Deep Research can run Pronis's research (bundled
/// under `vendor/research` by `scripts/bundle-research.sh`).
const RESEARCH_PLUGIN: &str = "research.plugin";

/// The extra `uv sync` pulls for research's one missing dependency, only when the bundle carries research.
fn research_sync_args(bundled: bool) -> Vec<String> {
    if bundled { vec!["--extra".into(), "research".into()] } else { Vec::new() }
}

/// The folder holding the bundled `research` package, when this install carries it.
fn research_vendor_dir(root: &std::path::Path) -> Option<std::path::PathBuf> {
    let dir = root.join("vendor").join("research");
    dir.join("research").join("plugin.py").is_file().then_some(dir)
}

/// With no door, load the research plugin and point Deep Research at its `research` tool, which
/// the engine runs in the shape a friend's box lends it (web only, nothing saved, no critic).
/// `tools.enabled` stays as it is: setting it would shrink the chat's default tools. Deep Research
/// finds the tool in-process (`serve` adds it), and the chat reaches it as it does through a door.
/// A tool the person already chose is kept. Pure.
fn standalone_research_config(existing: &str) -> Result<String, String> {
    let doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    let mut modules: Vec<String> = doc
        .get("plugins")
        .and_then(|p| p.get("modules"))
        .and_then(|m| m.as_array())
        .map(|a| a.iter().filter_map(|v| v.as_str().map(String::from)).collect())
        .unwrap_or_default();
    if !modules.iter().any(|m| m == RESEARCH_PLUGIN) {
        modules.push(RESEARCH_PLUGIN.into());
    }
    let list: toml_edit::Array = modules.iter().map(String::as_str).collect();
    let out = upsert_toml_value(&doc.to_string(), &["plugins", "modules"], list.into(), true)?;
    upsert_toml_value(&out, &["deep_research", "tool"], RESEARCH_PLUGIN_TOOL.into(), false)
}

const RESEARCH_PLUGIN_TOOL: &str = "research";

/// Undo `standalone_research_config` once the person uses a door or the install carries no
/// research: the plugin module goes. The tool name stays for a door (its MCP server lends the
/// tool of that name) and goes otherwise, only when this plugin's presence shows we wrote it.
fn leave_standalone_research_config(existing: &str, door: bool) -> Result<String, String> {
    let mut doc = existing
        .parse::<toml_edit::DocumentMut>()
        .map_err(|e| format!("Invalid config.toml: {}", e))?;
    let mut ours = false;
    if let Some(modules) = doc
        .get_mut("plugins")
        .and_then(|p| p.get_mut("modules"))
        .and_then(|m| m.as_array_mut())
    {
        let before = modules.len();
        modules.retain(|v| v.as_str() != Some(RESEARCH_PLUGIN));
        ours = modules.len() != before;
        if modules.is_empty() {
            if let Some(plugins) = doc.get_mut("plugins").and_then(|p| p.as_table_mut()) {
                plugins.remove("modules");
            }
        }
    }
    if ours && !door {
        if let Some(dr) = doc.get_mut("deep_research").and_then(|t| t.as_table_mut()) {
            if dr.get("tool").and_then(|v| v.as_str()) == Some(RESEARCH_PLUGIN_TOOL) {
                dr.remove("tool");
            }
        }
    }
    Ok(doc.to_string())
}

/// Whether this launch runs research itself: no door (chosen or built in), a bundle that
/// carries it, and an endpoint to run it against.
fn standalone_research(
    cfg: &InferenceConfig,
    baked_door: bool,
    vendor: Option<&std::path::Path>,
    served_model: Option<&str>,
) -> bool {
    // No endpoint (an old custom config with no host) has nowhere to send the key; no model
    // would make research ask for a name the endpoint does not serve. Either way the stock agent runs.
    let set = |v: Option<&str>| v.is_some_and(|v| !v.trim().is_empty());
    let has_endpoint = match cfg.kind {
        SourceKind::Ollama => true,
        SourceKind::Custom => set(cfg.host.as_deref()),
    };
    let has_model = set(served_model) || set(cfg.model.as_deref());
    !cfg.door && !baked_door && vendor.is_some() && has_endpoint && has_model
}

/// Write the config of the launch's research mode (`config.toml`, only when it changes).
fn apply_research_mode_at(
    config_toml: &std::path::Path,
    standalone: bool,
    door: bool,
) -> Result<(), String> {
    let existing = std::fs::read_to_string(config_toml).unwrap_or_default();
    let updated = if standalone {
        standalone_research_config(&existing)?
    } else {
        leave_standalone_research_config(&existing, door)?
    };
    if updated == existing {
        return Ok(());
    }
    if let Some(parent) = config_toml.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    std::fs::write(config_toml, updated).map_err(|e| format!("Failed to write config.toml: {}", e))
}

/// The environment the research subprocess inherits from the engine, from the person's own source:
/// base URL, model and key as the app already holds them (the key never reaches a file). Ollama
/// takes no key, so a placeholder makes research send a bearer instead of looking for a token file.
fn standalone_research_env(
    cfg: &InferenceConfig,
    keys: &[(String, String)],
    vendor: &std::path::Path,
    ollama_port: u16,
    served_model: Option<&str>,
    inherited_pythonpath: Option<std::ffi::OsString>,
) -> Vec<(String, String)> {
    let (base, key) = match cfg.kind {
        SourceKind::Ollama => (format!("http://127.0.0.1:{ollama_port}"), "ollama".to_string()),
        SourceKind::Custom => {
            let name = engine_api_key_name(cfg.engine.as_deref().unwrap_or(CUSTOM_FALLBACK_ENGINE));
            let key = keys
                .iter()
                .find(|(k, _)| *k == name)
                .map(|(_, v)| v.clone())
                .unwrap_or_else(|| "none".into());
            // Research appends "/v1/chat/completions" itself; the form's example base ends in "/v1".
            let host = cfg.host.as_deref().unwrap_or_default().trim_end_matches('/');
            (host.strip_suffix("/v1").unwrap_or(host).to_string(), key)
        }
    };
    let mut paths = vec![vendor.to_path_buf()];
    if let Some(existing) = inherited_pythonpath {
        paths.extend(std::env::split_paths(&existing));
    }
    // Ollama's OpenAI endpoint takes no per-request window, so research asks the native chat
    // for one; a system Ollama on this port would otherwise answer with its small default.
    let num_ctx = (cfg.kind == SourceKind::Ollama).then(|| ENGINE_NUM_CTX.to_string());
    let mut env = vec![
        ("PRONIS_RESEARCH_STANDALONE".to_string(), "1".to_string()),
        ("PRONIS_RESEARCH_PROXY".to_string(), base),
        ("PRONIS_RESEARCH_API_KEY".to_string(), key),
        // Where research finds its NAME file (the bundle writes one there).
        ("PRONIS_RESEARCH_ROOT".to_string(), vendor.to_string_lossy().into_owned()),
        (
            "PYTHONPATH".to_string(),
            std::env::join_paths(paths).map(|p| p.to_string_lossy().into_owned()).unwrap_or_default(),
        ),
    ];
    if let Some(model) = served_model.or(cfg.model.as_deref()) {
        env.push(("PRONIS_RESEARCH_MODEL".to_string(), model.to_string()));
    }
    if let Some(window) = num_ctx {
        env.push(("PRONIS_RESEARCH_NUM_CTX".to_string(), window));
    }
    env
}

fn write_guest_tools_at(profile: &GuestProfile, config_toml: &std::path::Path) -> Result<(), String> {
    let existing = std::fs::read_to_string(config_toml).unwrap_or_default();
    let updated = guest_tools_config(&existing, profile)?;
    if let Some(parent) = config_toml.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    std::fs::write(config_toml, updated).map_err(|e| format!("Failed to write config.toml: {}", e))
}

/// First start of a guest build: write the tool tables, then the inference
/// choice (written last, since its presence is what marks the start as done).
fn seed_guest_profile_at(
    profile: &GuestProfile,
    config_toml: &std::path::Path,
    inference_json: &std::path::Path,
) -> Result<InferenceConfig, String> {
    write_guest_tools_at(profile, config_toml)?;
    let cfg = guest_inference_config(profile);
    write_inference_config_at(&cfg, inference_json)?;
    Ok(cfg)
}

/// Whether this build is a guest build, for the frontend.
#[tauri::command]
fn get_guest_mode() -> bool {
    guest_profile_now().is_some()
}

/// The guest build's door, for the frontend's anonymous reviews; `None` outside a guest build.
#[tauri::command]
fn guest_door() -> Option<String> {
    guest_profile_now().map(|p| p.door)
}

/// Path to the engine config: the file `jarvis serve` reads, so the same
/// precedence as the engine's `get_config_dir()` (core/paths.py):
/// `$OPENJARVIS_HOME` > `$XDG_DATA_HOME/openjarvis` > `~/.openjarvis`.
fn config_toml_path() -> std::path::PathBuf {
    engine_config_dir(
        std::env::var("OPENJARVIS_HOME").ok().as_deref(),
        std::env::var("XDG_DATA_HOME").ok().as_deref(),
        &home_dir(),
    )
    .join("config.toml")
}

/// Pure, so tests pass the variables explicitly. An empty variable counts as
/// unset, as in the engine.
fn engine_config_dir(
    openjarvis_home: Option<&str>,
    xdg_data_home: Option<&str>,
    home: &str,
) -> std::path::PathBuf {
    if let Some(dir) = openjarvis_home.filter(|d| !d.is_empty()) {
        return std::path::PathBuf::from(dir);
    }
    if let Some(dir) = xdg_data_home.filter(|d| !d.is_empty()) {
        return std::path::PathBuf::from(dir).join("openjarvis");
    }
    std::path::PathBuf::from(home).join(".openjarvis")
}

/// Write the custom-endpoint host into the engine home's config.toml so
/// `jarvis serve` (which reads that file via load_config) points at it.
/// The `<ENGINE>_HOST` env var is unreliable — it is shadowed by the engine's
/// non-empty default host in the Python layer — so config.toml is the override.
fn set_engine_host_in_config(engine: &str, host: &str) -> Result<(), String> {
    let path = config_toml_path();
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let existing = std::fs::read_to_string(&path).unwrap_or_default();
    let updated = upsert_engine_host(&existing, engine, host)?;
    std::fs::write(&path, updated).map_err(|e| format!("Failed to write config.toml: {}", e))
}

/// Normalize a user-entered server URL to a bare base host: trim whitespace,
/// drop a trailing `/v1` segment (the engine re-appends its own api prefix),
/// then drop any trailing slash.
fn normalize_host(raw: &str) -> String {
    let s = raw.trim().trim_end_matches('/');
    let s = s.strip_suffix("/v1").unwrap_or(s);
    s.trim_end_matches('/').to_string()
}

/// Check speech backend health.
#[tauri::command]
async fn speech_health(api_url: String) -> Result<serde_json::Value, String> {
    let url = format!("{}/v1/speech/health", api_url);
    let resp = reqwest::get(&url)
        .await
        .map_err(|e| format!("Connection failed: {}", e))?;
    let body: serde_json::Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))?;
    Ok(body)
}

// ---------------------------------------------------------------------------
// Native macOS overlay — NSPanel + WKWebView, entirely bypassing Tauri's
// window management so we get proper always-on-top, transparency, non-
// activating panel behaviour and cross-Space support.
// ---------------------------------------------------------------------------

#[cfg(target_os = "macos")]
mod native_overlay {
    use objc::declare::ClassDecl;
    use objc::runtime::{Class, Object, Sel, BOOL, NO, YES};
    use objc::{class, msg_send, sel, sel_impl};
    use std::sync::atomic::{AtomicUsize, Ordering};

    /// Raw pointer to the NSPanel, stored as usize for atomicity.
    static PANEL_PTR: AtomicUsize = AtomicUsize::new(0);
    /// Raw pointer to the WKWebView inside the panel.
    static WEBVIEW_PTR: AtomicUsize = AtomicUsize::new(0);
    /// Raw pointer to the previously-frontmost NSRunningApplication.
    static PREV_APP: AtomicUsize = AtomicUsize::new(0);

    // CoreGraphics geometry types expected by AppKit.
    #[repr(C)]
    #[derive(Copy, Clone)]
    struct CGPoint {
        x: f64,
        y: f64,
    }
    #[repr(C)]
    #[derive(Copy, Clone)]
    struct CGSize {
        width: f64,
        height: f64,
    }
    #[repr(C)]
    #[derive(Copy, Clone)]
    struct CGRect {
        origin: CGPoint,
        size: CGSize,
    }

    /// Create an autoreleased NSString from a Rust &str.
    unsafe fn nsstring(s: &str) -> *mut Object {
        let obj: *mut Object = msg_send![class!(NSString), alloc];
        msg_send![obj,
            initWithBytes: s.as_ptr()
            length: s.len()
            encoding: 4usize  // NSUTF8StringEncoding
        ]
    }

    // ------------------------------------------------------------------
    // Conversation persistence
    // ------------------------------------------------------------------

    fn conversation_path() -> std::path::PathBuf {
        super::app_engine_home().join("overlay-conversation.json")
    }

    pub fn load_conversation() -> String {
        std::fs::read_to_string(conversation_path()).unwrap_or_else(|_| "[]".into())
    }

    /// Read cloud API keys and return a JSON array of model IDs
    /// whose provider has a key configured.
    fn cloud_models_json() -> String {
        let keys = super::read_cloud_keys();
        let mut models: Vec<&str> = Vec::new();
        for (name, value) in &keys {
            if value.is_empty() {
                continue;
            }
            match name.as_str() {
                "OPENAI_API_KEY" => models.extend(["gpt-4o", "gpt-4o-mini"]),
                "ANTHROPIC_API_KEY" => {
                    models.extend(["claude-sonnet-4-20250514", "claude-haiku-4-20250414"])
                }
                "GEMINI_API_KEY" | "GOOGLE_API_KEY" => {
                    models.extend(["gemini-2.5-flash", "gemini-2.5-pro"])
                }
                _ => {}
            }
        }
        serde_json::to_string(&models).unwrap_or_else(|_| "[]".into())
    }

    fn save_conversation(json: &str) {
        let path = conversation_path();
        if let Some(parent) = path.parent() {
            let _ = std::fs::create_dir_all(parent);
        }
        let _ = std::fs::write(&path, json);
    }

    /// Apply every transparency trick to the WKWebView.
    /// Called once at creation and again after the page finishes loading.
    unsafe fn force_transparent(wv: *mut Object) {
        let clear: *mut Object = msg_send![class!(NSColor), clearColor];
        let _: () = msg_send![wv, _setDrawsBackground: NO];
        let no_num: *mut Object = msg_send![class!(NSNumber), numberWithBool: NO];
        let _: () = msg_send![wv, setValue: no_num forKey: nsstring("drawsBackground")];
        let _: () = msg_send![wv, setUnderPageBackgroundColor: clear];
        // Also inject CSS to nuke any remaining background
        let js = nsstring(
            "document.documentElement.style.background='transparent';\
             document.body.style.background='transparent';",
        );
        let nil: *mut Object = std::ptr::null_mut();
        let _: () = msg_send![wv, evaluateJavaScript: js completionHandler: nil];
    }

    // ------------------------------------------------------------------
    // Public API (must be called on the main thread)
    // ------------------------------------------------------------------

    /// Build the native overlay panel.  Call once during app setup.
    pub unsafe fn create(html: &str, api_port: u16) {
        // --- Custom NSPanel subclass that accepts keyboard input ------
        if Class::get("JarvisOverlayPanel").is_none() {
            let sup = Class::get("NSPanel").unwrap();
            let mut decl = ClassDecl::new("JarvisOverlayPanel", sup).unwrap();
            extern "C" fn yes(_: &Object, _: Sel) -> BOOL {
                YES
            }
            decl.add_method(
                sel!(canBecomeKeyWindow),
                yes as extern "C" fn(&Object, Sel) -> BOOL,
            );
            decl.register();
        }

        // --- WKNavigationDelegate — re-apply transparency after load --
        if Class::get("JarvisOverlayNavDelegate").is_none() {
            let sup = Class::get("NSObject").unwrap();
            let mut decl = ClassDecl::new("JarvisOverlayNavDelegate", sup).unwrap();
            extern "C" fn did_finish(_: &Object, _: Sel, wv: *mut Object, _nav: *mut Object) {
                unsafe {
                    force_transparent(wv);
                }
            }
            decl.add_method(
                sel!(webView:didFinishNavigation:),
                did_finish as extern "C" fn(&Object, Sel, *mut Object, *mut Object),
            );
            decl.register();
        }

        // --- WKScriptMessageHandler so JS can call hide() ------------
        if Class::get("JarvisOverlayMsgHandler").is_none() {
            let sup = Class::get("NSObject").unwrap();
            let mut decl = ClassDecl::new("JarvisOverlayMsgHandler", sup).unwrap();
            extern "C" fn on_msg(_: &Object, _: Sel, _ctrl: *mut Object, msg: *mut Object) {
                unsafe {
                    let body: *mut Object = msg_send![msg, body];
                    if body.is_null() {
                        return;
                    }
                    let c: *const std::os::raw::c_char = msg_send![body, UTF8String];
                    if c.is_null() {
                        return;
                    }
                    if let Ok(s) = std::ffi::CStr::from_ptr(c).to_str() {
                        if s == "hide" {
                            hide();
                        } else if let Some(json) = s.strip_prefix("save:") {
                            save_conversation(json);
                        } else if let Some(coords) = s.strip_prefix("drag:") {
                            drag(coords);
                        }
                    }
                }
            }
            decl.add_method(
                sel!(userContentController:didReceiveScriptMessage:),
                on_msg as extern "C" fn(&Object, Sel, *mut Object, *mut Object),
            );
            decl.register();
        }

        // --- Create the NSPanel --------------------------------------
        let frame = CGRect {
            origin: CGPoint { x: 0.0, y: 0.0 },
            size: CGSize {
                width: 560.0,
                height: 400.0,
            },
        };
        // NSWindowStyleMaskNonactivatingPanel = 1 << 7
        let style: u64 = 1 << 7;

        let cls = Class::get("JarvisOverlayPanel").unwrap();
        let panel: *mut Object = msg_send![cls, alloc];
        let panel: *mut Object = msg_send![panel,
            initWithContentRect: frame
            styleMask: style
            backing: 2u64       // NSBackingStoreBuffered
            defer: NO
        ];

        // Window level — NSFloatingWindowLevel (3).
        let _: () = msg_send![panel, setLevel: 3_i64];
        // canJoinAllSpaces (1) | fullScreenAuxiliary (1<<8)
        let _: () = msg_send![panel, setCollectionBehavior: 257_u64];
        let _: () = msg_send![panel, setHidesOnDeactivate: NO];
        let _: () = msg_send![panel, setOpaque: NO];
        let _: () = msg_send![panel, setHasShadow: NO];
        let _: () = msg_send![panel, setMovableByWindowBackground: YES];

        let clear: *mut Object = msg_send![class!(NSColor), clearColor];
        let _: () = msg_send![panel, setBackgroundColor: clear];
        let _: () = msg_send![panel, center];

        // --- WKWebView -----------------------------------------------
        let cfg: *mut Object = msg_send![class!(WKWebViewConfiguration), alloc];
        let cfg: *mut Object = msg_send![cfg, init];

        // Attach message handler ("overlay" channel)
        let hcls = Class::get("JarvisOverlayMsgHandler").unwrap();
        let handler: *mut Object = msg_send![hcls, alloc];
        let handler: *mut Object = msg_send![handler, init];
        let uc: *mut Object = msg_send![cfg, userContentController];
        let _: () = msg_send![uc,
            addScriptMessageHandler: handler
            name: nsstring("overlay")
        ];

        let wv: *mut Object = msg_send![class!(WKWebView), alloc];
        let wv: *mut Object = msg_send![wv,
            initWithFrame: frame
            configuration: cfg
        ];

        // ---- Make the webview fully transparent ----
        force_transparent(wv);

        // Set navigation delegate so we re-apply after page loads
        let nav_cls = Class::get("JarvisOverlayNavDelegate").unwrap();
        let nav_del: *mut Object = msg_send![nav_cls, alloc];
        let nav_del: *mut Object = msg_send![nav_del, init];
        let _: () = msg_send![wv, setNavigationDelegate: nav_del];

        let _: () = msg_send![panel, setContentView: wv];
        WEBVIEW_PTR.store(wv as usize, Ordering::SeqCst);

        // Inject saved conversation into the HTML template, then load it.
        // Use the API server as the base URL so fetch() is same-origin.
        // Escape "</" so the JSON can't prematurely close the <script> tag.
        // ("\/" is valid JSON — resolves back to "/" when parsed.)
        let saved = load_conversation().replace("</", "<\\/");
        let cloud = cloud_models_json();
        let filled = html
            .replace("__SAVED_MESSAGES__", &saved)
            .replace("__CLOUD_MODELS__", &cloud);
        let base_str = nsstring(&format!("http://127.0.0.1:{}", api_port));
        let base_url: *mut Object = msg_send![class!(NSURL), URLWithString: base_str];
        let _: () = msg_send![wv,
            loadHTMLString: nsstring(&filled)
            baseURL: base_url
        ];

        PANEL_PTR.store(panel as usize, Ordering::SeqCst);
    }

    pub unsafe fn toggle() {
        let ptr = PANEL_PTR.load(Ordering::SeqCst);
        if ptr == 0 {
            return;
        }
        let panel = ptr as *mut Object;
        let vis: BOOL = msg_send![panel, isVisible];
        if vis != NO {
            hide();
        } else {
            show();
        }
    }

    pub unsafe fn show() {
        let ptr = PANEL_PTR.load(Ordering::SeqCst);
        if ptr == 0 {
            return;
        }
        let panel = ptr as *mut Object;

        // Re-apply transparency every time (the webview can reset it)
        let wv_ptr = WEBVIEW_PTR.load(Ordering::SeqCst);
        if wv_ptr != 0 {
            force_transparent(wv_ptr as *mut Object);
        }

        // Remember the currently-frontmost app so we can restore it.
        let ws: *mut Object = msg_send![class!(NSWorkspace), sharedWorkspace];
        let front: *mut Object = msg_send![ws, frontmostApplication];
        if !front.is_null() {
            let _: () = msg_send![front, retain];
            let old = PREV_APP.swap(front as usize, Ordering::SeqCst);
            if old != 0 {
                let _: () = msg_send![(old as *mut Object), release];
            }
        }

        // Activate our process so the panel receives keyboard input.
        let app: *mut Object = msg_send![class!(NSApplication), sharedApplication];
        let _: () = msg_send![app, activateIgnoringOtherApps: YES];
        let nil: *mut Object = std::ptr::null_mut();
        let _: () = msg_send![panel, makeKeyAndOrderFront: nil];

        // Focus the text field inside the webview.
        let wv: *mut Object = msg_send![panel, contentView];
        let js = nsstring("document.getElementById('input').focus()");
        let _: () = msg_send![wv, evaluateJavaScript: js completionHandler: nil];
    }

    /// Move the panel by a screen-space delta (called from JS drag handler).
    unsafe fn drag(coords: &str) {
        let ptr = PANEL_PTR.load(Ordering::SeqCst);
        if ptr == 0 {
            return;
        }
        let panel = ptr as *mut Object;
        let Some((dxs, dys)) = coords.split_once(',') else {
            return;
        };
        let Ok(dx) = dxs.parse::<f64>() else { return };
        let Ok(dy) = dys.parse::<f64>() else { return };
        // NSWindow frame origin is bottom-left; screen Y increases upward,
        // but mouse screenY increases downward, so invert dy.
        let frame: CGRect = msg_send![panel, frame];
        let origin = CGPoint {
            x: frame.origin.x + dx,
            y: frame.origin.y - dy,
        };
        let _: () = msg_send![panel, setFrameOrigin: origin];
    }

    pub unsafe fn hide() {
        let ptr = PANEL_PTR.load(Ordering::SeqCst);
        if ptr == 0 {
            return;
        }
        let panel = ptr as *mut Object;
        let nil: *mut Object = std::ptr::null_mut();
        let _: () = msg_send![panel, orderOut: nil];

        // Give focus back to whatever app was frontmost before.
        let prev = PREV_APP.swap(0, Ordering::SeqCst);
        if prev != 0 {
            let prev_app = prev as *mut Object;
            let _: BOOL = msg_send![prev_app, activateWithOptions: 2_u64];
            let _: () = msg_send![prev_app, release];
        }
    }
}

/// Dispatch a closure onto the main thread via GCD.
#[cfg(target_os = "macos")]
fn on_main_thread(f: impl FnOnce() + Send + 'static) {
    dispatch::Queue::main().exec_async(f);
}

// ---------------------------------------------------------------------------
// Overlay Tauri commands (thin wrappers that dispatch to the main thread)
// ---------------------------------------------------------------------------

#[tauri::command]
async fn get_overlay_conversation() -> Result<String, String> {
    #[cfg(target_os = "macos")]
    {
        return Ok(native_overlay::load_conversation());
    }
    #[cfg(not(target_os = "macos"))]
    Ok("[]".into())
}

#[tauri::command]
async fn toggle_overlay() -> Result<(), String> {
    #[cfg(target_os = "macos")]
    on_main_thread(|| unsafe { native_overlay::toggle() });
    Ok(())
}

#[tauri::command]
async fn hide_overlay() -> Result<(), String> {
    #[cfg(target_os = "macos")]
    on_main_thread(|| unsafe { native_overlay::hide() });
    Ok(())
}

// ---------------------------------------------------------------------------
// App entry point
// ---------------------------------------------------------------------------

#[cfg_attr(mobile, tauri::mobile_entry_point)]
/// Delete the WebView2 service worker an older build registered. Builds up to
/// 1.0.1 shipped a PWA worker that cached every interface file, so an install
/// over them kept showing the old interface; this build ships none. The rest
/// of the profile (local storage, cookies) is kept.
#[cfg_attr(not(windows), allow(dead_code))]
fn clear_service_workers(webview_data: &std::path::Path) {
    let worker = webview_data.join("Default").join("Service Worker");
    match std::fs::remove_dir_all(&worker) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => {
            eprintln!("Warning: could not clear {}: {e}", worker.display());
        }
        _ => {}
    }
}

pub fn run() {
    // The app owns its engine home: a machine that already runs its own engine may export
    // OPENJARVIS_HOME (or use ~/.openjarvis), and the engine child inherits this.
    #[cfg(not(any(target_os = "android", target_os = "ios")))]
    {
        let engine_home = app_engine_home();
        let _ = std::fs::create_dir_all(&engine_home);
        std::env::set_var("OPENJARVIS_HOME", &engine_home);
        if let Err(e) = migrate_legacy_inference_at(&std::path::Path::new(&home_dir()).join(".openjarvis"), &engine_home) {
            eprintln!("Warning: could not carry the earlier source over: {e}");
        }
    }
    let context = tauri::generate_context!();
    // Before any webview exists, so the old worker cannot hold its files open.
    #[cfg(windows)]
    if let Ok(local) = std::env::var("LOCALAPPDATA") {
        clear_service_workers(
            &std::path::Path::new(&local)
                .join(&context.config().identifier)
                .join("EBWebView"),
        );
    }
    let backend: SharedBackend = Arc::new(Mutex::new(BackendManager::default()));
    let configured_at_launch = match read_configured_inference_config() {
        Some(cfg) if cfg.confirmed => {
            // A confirmed source never consumes a staging slot. Clear any
            // remnant from a prior interrupted config write.
            let _ = secure_store_set(PENDING_INFERENCE_API_KEY, "");
            Some(cfg)
        }
        Some(_) => {
            // A prior first-run boot was interrupted or failed before it
            // reached ready. Never replay that unvalidated choice on launch.
            let _ = discard_pending_inference_setup();
            None
        }
        None => {
            // Clean up a stage left behind if the process exited between the
            // secure-store write and the pending config write.
            let _ = secure_store_set(PENDING_INFERENCE_API_KEY, "");
            None
        }
    };
    let configured_at_launch = configured_at_launch.map(|cfg| {
        match build_guest_profile().and_then(|p| guest_model_update(&cfg, &p)) {
            Some(followed) => match write_inference_config(&followed) {
                Ok(()) => followed,
                Err(e) => {
                    eprintln!("Warning: could not move to the build's model: {e}");
                    cfg
                }
            },
            None => cfg,
        }
    });
    // A guest build starts on its owner's door instead of the chooser. Only
    // when nothing confirmed exists: a source the user picked later stays.
    let configured_at_launch = configured_at_launch.or_else(|| {
        let profile = build_guest_profile()?;
        seed_guest_profile_at(&profile, &config_toml_path(), &inference_config_path())
            .map_err(|e| eprintln!("Warning: could not set up the guest profile: {e}"))
            .ok()
    });
    if let Some(profile) = resolve_guest_profile(build_guest_profile(), configured_at_launch.as_ref()) {
        let _ = ensure_guest_security_at(&config_toml_path())
            .map_err(|e| eprintln!("Warning: could not enable the staff safety checks: {e}"));
        if let Some(cfg) = &configured_at_launch {
            let _ = ensure_guest_speech_at(&config_toml_path(), &profile, cfg)
                .map_err(|e| eprintln!("Warning: could not lend the door's speech: {e}"));
        }
    }
    let initial_status = configured_at_launch
        .as_ref()
        .map(SetupStatus::starting)
        .unwrap_or_default();
    let status: SharedStatus = Arc::new(Mutex::new(initial_status));

    let boot_backend_ref = backend.clone();
    let boot_status_ref = status.clone();

    let builder = with_updater(
        tauri::Builder::default(),
        option_env!("OPENJARVIS_ENGINE_REPO"),
        option_env!("OPENJARVIS_GUEST_UPDATES"),
    );
    builder
        .manage(backend.clone())
        .manage(status.clone())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .plugin(tauri_plugin_autostart::init(
            MacosLauncher::LaunchAgent,
            Some(vec!["--hidden"]),
        ))
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.set_focus();
            }
        }))
        .setup(move |app| {
            // System tray
            let show = MenuItemBuilder::with_id("show", "Show / Hide").build(app)?;
            let health = MenuItemBuilder::with_id("health", "Health: starting...")
                .enabled(false)
                .build(app)?;
            let quit = MenuItemBuilder::with_id("quit", "Quit OpenJarvis").build(app)?;

            let menu = MenuBuilder::new(app)
                .item(&show)
                .separator()
                .item(&health)
                .separator()
                .item(&quit)
                .build()?;

            let _tray = TrayIconBuilder::with_id("main")
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("OpenJarvis")
                .menu(&menu)
                .on_menu_event(move |app, event| match event.id().as_ref() {
                    "show" => {
                        if let Some(window) = app.get_webview_window("main") {
                            if window.is_visible().unwrap_or(false) {
                                let _ = window.hide();
                            } else {
                                let _ = window.show();
                                let _ = window.set_focus();
                            }
                        }
                    }
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;

            // Create native macOS overlay panel
            #[cfg(target_os = "macos")]
            unsafe {
                native_overlay::create(include_str!("overlay.html"), jarvis_port());
            }

            // Register Cmd+Shift+Space to toggle the overlay
            {
                use tauri_plugin_global_shortcut::{
                    Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState,
                };
                let sc = Shortcut::new(Some(Modifiers::META | Modifiers::SHIFT), Code::Space);
                if let Err(e) = app.global_shortcut().on_shortcut(sc, |_app, _sc, ev| {
                    if ev.state == ShortcutState::Pressed {
                        #[cfg(target_os = "macos")]
                        unsafe {
                            native_overlay::toggle();
                        }
                    }
                }) {
                    eprintln!("Warning: could not register Cmd+Shift+Space: {e}");
                }
            }

            // Returning users keep automatic startup after they have persisted
            // a source. Fresh installs stay inert until the setup UI records
            // explicit consent and invokes `start_backend`.
            if configured_at_launch.is_some() {
                tauri::async_runtime::spawn(start_managed_boot(boot_backend_ref, boot_status_ref));
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_setup_status,
            door_model,
            link_door,
            cancel_link_door,
            door_token,
            get_api_base,
            start_backend,
            stop_backend,
            get_memory_enabled,
            set_memory_enabled,
            reset_inference_source,
            check_health,
            fetch_energy,
            fetch_telemetry,
            fetch_traces,
            fetch_trace,
            fetch_learning_stats,
            fetch_learning_policy,
            fetch_memory_stats,
            search_memory,
            fetch_agents,
            fetch_models,
            run_jarvis_command,
            fetch_savings,
            submit_savings,
            transcribe_audio,
            speech_health,
            pull_ollama_model,
            delete_ollama_model,
            save_cloud_key,
            save_file_as,
            get_cloud_key_status,
            get_inference_source,
            set_inference_source,
            get_guest_mode,
            guest_door,
            toggle_overlay,
            hide_overlay,
            get_overlay_conversation,
        ])
        .build(context)
        .expect("error while building OpenJarvis Desktop")
        .run(move |_app, event| {
            if let tauri::RunEvent::ExitRequested { .. } = event {
                // Blocks: the runtime may exit before a spawned stop finishes, orphaning the engine.
                let b = backend.clone();
                tauri::async_runtime::block_on(async move {
                    b.lock().await.stop_all().await;
                });
            }
        });
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {

    #[test]
    fn a_saved_file_is_offered_under_its_own_name_and_never_a_path() {
        assert_eq!(super::save_name("Lettre à Marie.docx"), "Lettre à Marie.docx");
        assert_eq!(super::save_name("../../.bashrc"), "bashrc");
        assert_eq!(super::save_name("a/b\\c:d.pdf"), "abcd.pdf");
        assert_eq!(super::save_name("  \n "), "document");
    }

    #[test]
    fn a_service_worker_left_by_an_older_build_is_cleared_and_storage_kept() {
        // An older build shipped a PWA service worker; installed over, it kept
        // serving the old interface from its cache (staff feedback 2026-11-08).
        let webview = std::env::temp_dir().join(format!("oj-ebwebview-{}", std::process::id()));
        let worker = webview.join("Default").join("Service Worker");
        let storage = webview.join("Default").join("Local Storage");
        std::fs::create_dir_all(worker.join("CacheStorage")).unwrap();
        std::fs::create_dir_all(&storage).unwrap();
        std::fs::write(storage.join("leveldb"), "chats").unwrap();

        crate::clear_service_workers(&webview);

        assert!(!worker.exists(), "the stale service worker is gone");
        assert_eq!(std::fs::read_to_string(storage.join("leveldb")).unwrap(), "chats");
        crate::clear_service_workers(&webview); // nothing left to clear: no panic
        std::fs::remove_dir_all(&webview).unwrap();
    }

    #[test]
    fn resolve_bin_finds_a_tool_bundled_beside_the_exe() {
        use crate::resolve_bin;
        let name = format!("oj-bundled-probe-{}", std::process::id());
        let dir = std::env::current_exe()
            .unwrap()
            .parent()
            .unwrap()
            .join("bin");
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join(if cfg!(target_os = "windows") {
            format!("{name}.exe")
        } else {
            name.clone()
        });
        assert_eq!(resolve_bin(&name), name, "nothing bundled yet: falls through to the bare name");
        std::fs::write(&file, b"").unwrap();
        let found = resolve_bin(&name);
        std::fs::remove_file(&file).unwrap();
        assert_eq!(found, file.to_string_lossy());
    }
    #[test]
    #[cfg(target_os = "linux")]
    fn resolve_bin_prefers_the_bundled_ollama() {
        use crate::resolve_bin;
        let dir = crate::bundle_dir().unwrap().join("ollama").join("bin");
        let file = dir.join("ollama");
        assert!(!file.exists(), "a leftover bundled ollama from an earlier run");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(&file, b"").unwrap();
        let found = resolve_bin("ollama");
        std::fs::remove_dir_all(dir.parent().unwrap()).unwrap();
        assert_eq!(found, file.to_string_lossy(), "the bundled ollama beats one on PATH");
    }
    use super::{
        bundle_action, bundled_wheel_args, google_client_env, install_bundle, read_stamp,
        uv_run_args, BundleAction,
        audio_mime, boot_plan, TRANSCRIBE_TIMEOUT, default_local_model, discard_pending_inference_setup_at, engine_clone_plan,
        format_extension_import_failure, format_missing_rust_toolchain, format_port_unavailable,
        format_uv_sync_failure, format_uv_sync_spawn_error, guest_inference_config,
        guest_tools_config, managed_cloud_key_names, matching_installed_model, model_names_match,
        normalize_host, parse_configured_inference_config, parse_ollama_model_names,
        persist_confirmed_inference_config_at, preferred_installed_model,
        bundled_engine_root, project_root_near_executable, reload_cloud_keys_for_owned_backend_at,
        seed_guest_profile_at, should_persist_resolved_model, spawn_owned_child,
        stage_pending_inference_config_at, startup_installed_model, upsert_engine_host,
        upsert_toml_value, uv_sync_stderr_tail, windows_total_memory_kb, BackendManager,
        InferenceConfig, InferenceCredentialStore, PendingInferenceRollback, SetupStatus,
        SourceKind, DESKTOP_UV_SYNC_COMMAND, PENDING_INFERENCE_API_KEY,
    };
    use std::collections::HashMap;
    use std::path::Path;
    use std::sync::Mutex as StdMutex;

    #[test]
    fn google_client_env_needs_both_values() {
        assert!(google_client_env(None, Some("s")).is_empty());
        assert!(google_client_env(Some("i"), Some("")).is_empty());
        let e = google_client_env(Some("i"), Some("s"));
        assert_eq!(e[0], ("OPENJARVIS_GOOGLE_CLIENT_ID", "i".to_string()));
        assert_eq!(e[1], ("OPENJARVIS_GOOGLE_CLIENT_SECRET", "s".to_string()));
    }

    #[test]
    fn bundled_wheel_is_used_only_when_present() {
        let d = std::env::temp_dir().join(format!("wheels-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        assert!(bundled_wheel_args(&d).is_empty());
        assert!(bundled_wheel_args(&d.join("absent")).is_empty());
        std::fs::write(d.join("openjarvis_rust-0.1.0-cp312-cp312-win_amd64.whl"), b"").unwrap();
        let a = bundled_wheel_args(&d);
        assert_eq!(a[..2], ["--no-sources", "--find-links"]);
        assert_eq!(a[2], d.display().to_string());
        // The wheel's ABI tag picks the interpreter: a PC whose own Python is 3.13
        // otherwise resolves against 3.13 and finds no wheel.
        assert_eq!(a[3..], ["--python", "3.12"]);
        std::fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn setup_progress_shows_uv_downloads_and_the_clock() {
        use crate::{progress_detail, uv_progress_line};
        assert_eq!(
            uv_progress_line(" Downloading torch (110.2MiB)").as_deref(),
            Some("Downloading torch (110.2MiB)")
        );
        assert_eq!(uv_progress_line(" + httpx==0.28.1"), None);
        assert_eq!(uv_progress_line("warning: something"), None);
        let d = std::time::Duration::from_secs(125);
        assert_eq!(
            progress_detail("Installing.", "", d),
            "Installing.\n2:05 elapsed"
        );
        assert_eq!(
            progress_detail("Installing.", "Prepared 11 packages in 376ms", d),
            "Installing.\nPrepared 11 packages in 376ms · 2:05 elapsed"
        );
    }

    #[test]
    fn abi3_wheel_keeps_the_pcs_python() {
        let d = std::env::temp_dir().join(format!("wheels-abi3-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        std::fs::write(
            d.join("openjarvis_rust-0.1.0-cp310-abi3-win_amd64.whl"),
            b"",
        )
        .unwrap();
        assert_eq!(
            bundled_wheel_args(&d),
            ["--no-sources", "--find-links", &d.display().to_string()]
        );
        std::fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn uv_run_puts_the_wheel_source_before_the_command() {
        let w: Vec<String> = vec!["--no-sources".into(), "--find-links".into(), "W".into()];
        assert_eq!(
            uv_run_args(&w, ["jarvis".to_string(), "serve".to_string()]),
            ["run", "--no-sources", "--find-links", "W", "jarvis", "serve"]
        );
        assert_eq!(uv_run_args(&[], ["jarvis".to_string()]), ["run", "jarvis"]);
    }

    #[test]
    fn bundle_action_covers_every_branch() {
        assert_eq!(bundle_action(None, None, false), BundleAction::Clone);
        assert_eq!(bundle_action(None, Some("a"), true), BundleAction::Clone);
        assert_eq!(bundle_action(Some("a"), None, false), BundleAction::Copy);
        assert_eq!(bundle_action(Some("a"), None, true), BundleAction::Leave);
        assert_eq!(bundle_action(Some("b"), Some("a"), true), BundleAction::Refresh);
        assert_eq!(bundle_action(Some("a"), Some("a"), true), BundleAction::Leave);
    }

    fn bundle_fixture(name: &str, stamp: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("oj-bundle-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(d.join("bundle/src/pkg")).unwrap();
        std::fs::write(d.join("bundle/pyproject.toml"), "x").unwrap();
        std::fs::write(d.join("bundle/src/pkg/mod.py"), "new").unwrap();
        std::fs::write(d.join("bundle/.engine-bundle"), format!("{stamp}\n")).unwrap();
        d
    }

    #[test]
    fn install_bundle_copies_tree_and_stamp() {
        let d = bundle_fixture("copy", "abc");
        let target = d.join("OpenJarvis");
        install_bundle(&d.join("bundle"), &target, false).unwrap();
        assert_eq!(std::fs::read_to_string(target.join("src/pkg/mod.py")).unwrap(), "new");
        assert!(target.join("pyproject.toml").exists());
        assert_eq!(read_stamp(&target).as_deref(), Some("abc"));
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn install_bundle_refresh_keeps_venv_and_drops_stale_files() {
        let d = bundle_fixture("refresh", "new");
        let target = d.join("OpenJarvis");
        std::fs::create_dir_all(target.join(".venv")).unwrap();
        std::fs::write(target.join(".venv/marker"), "keep").unwrap();
        std::fs::create_dir_all(target.join("src/gone")).unwrap();
        std::fs::write(target.join("src/gone/old.py"), "old").unwrap();
        std::fs::write(target.join("stale.txt"), "old").unwrap();
        std::fs::write(target.join(".engine-bundle"), "old\n").unwrap();
        install_bundle(&d.join("bundle"), &target, true).unwrap();
        assert_eq!(std::fs::read_to_string(target.join(".venv/marker")).unwrap(), "keep");
        assert!(!target.join("stale.txt").exists());
        assert!(!target.join("src/gone").exists());
        assert_eq!(std::fs::read_to_string(target.join("src/pkg/mod.py")).unwrap(), "new");
        assert_eq!(read_stamp(&target).as_deref(), Some("new"));
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn engine_clone_plan_uses_upstream_default_branch() {
        let p = engine_clone_plan(None, Some(""), "/t");
        assert!(p.manual_clone_hint("/t").contains("the repository's default branch"));
        assert_eq!(
            p.args,
            [
                "clone",
                "--depth",
                "1",
                "https://github.com/open-jarvis/OpenJarvis.git",
                "/t"
            ]
        );
    }

    #[test]
    fn engine_clone_plan_uses_configured_repo_and_branch() {
        let url = "https://git.example/o/r.git";
        let target = r"C:\Users\Test User\OpenJarvis";
        let p = engine_clone_plan(Some(url), Some("guest"), target);
        assert_eq!(p.repo, url);
        assert!(p.manual_clone_hint(target).contains(&format!(
            "Clone branch ‘guest’ from {url} into ‘{target}’"
        )));
        assert_eq!(
            p.args,
            [
                "clone",
                "--depth",
                "1",
                "--branch",
                "guest",
                "--single-branch",
                url,
                target
            ]
        );
    }

    #[test]
    fn atlas_cloud_key_is_loaded_with_managed_desktop_keys() {
        assert!(managed_cloud_key_names().contains(&"ATLASCLOUD_API_KEY".to_string()));
    }

    #[derive(Default)]
    struct MemoryCredentialStore {
        values: StdMutex<HashMap<String, String>>,
    }

    impl MemoryCredentialStore {
        fn put(&self, key_name: &str, key_value: &str) {
            self.values
                .lock()
                .unwrap()
                .insert(key_name.to_string(), key_value.to_string());
        }

        fn value(&self, key_name: &str) -> Option<String> {
            self.values.lock().unwrap().get(key_name).cloned()
        }
    }

    impl InferenceCredentialStore for MemoryCredentialStore {
        fn get(&self, key_name: &str) -> Result<Option<String>, String> {
            Ok(self.value(key_name))
        }

        fn set(&self, key_name: &str, key_value: &str) -> Result<(), String> {
            let mut values = self.values.lock().unwrap();
            if key_value.is_empty() {
                values.remove(key_name);
            } else {
                values.insert(key_name.to_string(), key_value.to_string());
            }
            Ok(())
        }
    }

    fn unique_test_root(label: &str) -> std::path::PathBuf {
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        std::env::temp_dir().join(format!(
            "openjarvis-{}-{}-{}",
            label,
            std::process::id(),
            nonce
        ))
    }

    #[test]
    fn project_root_installed_desktop_finds_checkout_beside_executable() {
        let root = unique_test_root("installed-desktop-root");
        let install_dir = root.join("localappdata").join("Pronis");
        let bundled_checkout = install_dir.join("src");
        let unrelated_clone = root.join("home").join("OpenJarvis");
        std::fs::create_dir_all(&bundled_checkout).unwrap();
        std::fs::create_dir_all(&unrelated_clone).unwrap();
        std::fs::write(bundled_checkout.join("pyproject.toml"), "[project]\n").unwrap();
        std::fs::write(unrelated_clone.join("pyproject.toml"), "[project]\n").unwrap();

        let exe = install_dir.join("pronis-app.exe");
        assert_eq!(project_root_near_executable(&exe), Some(bundled_checkout));

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn project_root_development_executable_still_finds_ancestor_checkout() {
        let root = unique_test_root("development-desktop-root");
        let exe_dir = root.join("frontend").join("src-tauri").join("target");
        std::fs::create_dir_all(&exe_dir).unwrap();
        std::fs::write(root.join("pyproject.toml"), "[project]\n").unwrap();

        let exe = exe_dir.join("pronis-app");
        assert_eq!(project_root_near_executable(&exe), Some(root.clone()));

        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn bundled_build_ignores_an_openjarvis_clone_elsewhere() {
        let home = std::env::temp_dir().join(format!("oj-bundle-root-{}", std::process::id()));
        let clone = home.join("Documents/GitHub/OpenJarvis");
        std::fs::create_dir_all(&clone).unwrap();
        std::fs::write(clone.join("pyproject.toml"), "").unwrap();
        let home_str = home.to_str().unwrap();
        assert_eq!(bundled_engine_root(home_str), None);

        let own = home.join("OpenJarvis");
        std::fs::create_dir_all(&own).unwrap();
        std::fs::write(own.join("pyproject.toml"), "").unwrap();
        assert_eq!(bundled_engine_root(home_str), Some(own));

        std::fs::remove_dir_all(home).unwrap();
    }

    #[test]
    fn tail_returns_whole_string_when_shorter_than_limit() {
        assert_eq!(uv_sync_stderr_tail("short error", 800), "short error");
    }

    #[test]
    fn tail_keeps_the_end_not_the_beginning() {
        // uv's actionable line is at the end; the spinner noise is at the start.
        let s = format!("{}ACTUAL ERROR HERE", "spinner-noise ".repeat(200));
        let tail = uv_sync_stderr_tail(&s, 40);
        assert!(tail.ends_with("ACTUAL ERROR HERE"), "tail was: {tail:?}");
        assert!(!tail.contains("spinner-noise spinner-noise spinner-noise"));
        assert!(tail.chars().count() <= 40);
    }

    #[test]
    fn tail_trims_surrounding_whitespace() {
        assert_eq!(uv_sync_stderr_tail("  \n padded \n  ", 800), "padded");
    }

    #[test]
    fn tail_never_splits_a_multibyte_codepoint() {
        // Each "é" is 2 bytes / 1 char. A byte-based slice could panic or
        // produce invalid UTF-8; the char-based tail must not.
        let s = "é".repeat(500);
        let tail = uv_sync_stderr_tail(&s, 100);
        assert_eq!(tail.chars().count(), 100);
        assert!(tail.chars().all(|c| c == 'é'));
    }

    #[test]
    fn failure_message_includes_exit_code_and_tail_and_hint() {
        let msg = format_uv_sync_failure(
            Path::new("/home/u/.openjarvis/src"),
            Some(2),
            "error: failed to resolve numpy==2.1.3",
        );
        assert!(msg.contains("exit 2"));
        assert!(msg.contains("/home/u/.openjarvis/src"));
        assert!(msg.contains("failed to resolve numpy==2.1.3"));
        assert!(msg.contains(DESKTOP_UV_SYNC_COMMAND)); // actionable next step
    }

    #[test]
    fn failure_message_renders_missing_exit_code_as_unknown() {
        // Process killed by signal → no exit code. Must not show a misleading -1.
        let msg = format_uv_sync_failure(Path::new("/x"), None, "boom");
        assert!(msg.contains("exit unknown"));
        assert!(!msg.contains("exit -1"));
    }

    #[test]
    fn spawn_error_names_the_binary_and_root() {
        let msg = format_uv_sync_spawn_error(
            Path::new("/repo"),
            "C:\\Users\\me\\.local\\bin\\uv.exe",
            "No such file or directory (os error 2)",
        );
        assert!(msg.contains("C:\\Users\\me\\.local\\bin\\uv.exe"));
        assert!(msg.contains("/repo"));
        assert!(msg.contains("No such file or directory"));
    }

    #[test]
    fn missing_rust_toolchain_message_names_cargo_and_installer() {
        let msg = format_missing_rust_toolchain();
        assert!(msg.contains("cargo"));
        assert!(msg.contains("https://rustup.rs"));
        assert!(msg.contains("openjarvis_rust"));
        assert!(msg.contains("Visual Studio Build Tools"));
    }

    #[test]
    fn uv_sync_rust_failure_mentions_toolchain() {
        let msg = format_uv_sync_failure(
            Path::new("C:\\Users\\me\\OpenJarvis"),
            Some(1),
            "maturin failed: linker `link.exe` not found while building openjarvis-rust",
        );
        assert!(msg.contains("exit 1"));
        assert!(msg.contains("link.exe"));
        assert!(msg.contains("https://rustup.rs"));
        assert!(msg.contains("Visual Studio Build Tools"));
    }

    #[test]
    fn extension_import_failure_names_verification_command() {
        let msg = format_extension_import_failure(
            Path::new("C:\\Users\\me\\OpenJarvis"),
            "ModuleNotFoundError: No module named 'openjarvis_rust'",
        );
        assert!(msg.contains("openjarvis_rust"));
        assert!(msg.contains(DESKTOP_UV_SYNC_COMMAND));
        assert!(msg.contains("uv run python -c \"import openjarvis_rust\""));
        assert!(msg.contains("ModuleNotFoundError"));
    }

    #[test]
    fn port_unavailable_message_names_port_and_owner_hint() {
        let msg = format_port_unavailable(8000, "address already in use");
        assert!(msg.contains("Port 8000 is not available"));
        assert!(msg.contains("address already in use"));
        assert!(msg.contains("To identify it"));
        assert!(msg.contains("8000"));
    }

    #[test]
    fn windows_memory_probe_reads_the_first_whole_number() {
        assert_eq!(windows_total_memory_kb("16624252\r\n"), Some(16_624_252));
        assert_eq!(
            windows_total_memory_kb("\r\nWindows PowerShell\r\n  33228036  \r\n"),
            Some(33_228_036)
        );
        assert_eq!(windows_total_memory_kb(""), None);
        assert_eq!(
            windows_total_memory_kb("Get-CimInstance : Access denied\r\n"),
            None
        );
        assert_eq!(windows_total_memory_kb("0\r\n"), None);
    }

    #[test]
    fn default_local_model_picks_second_largest_that_fits() {
        // QWEN35_MODELS min_ram ladder: 4,6,8,12,24,32,96 GB
        assert_eq!(default_local_model(4.0), "qwen3.5:0.8b"); // only one fits
        assert_eq!(default_local_model(8.0), "qwen3.5:2b"); // fits 0.8/2/4 → 2nd-largest
        assert_eq!(default_local_model(16.0), "qwen3.5:4b"); // fits ..9b → 2nd-largest
        assert_eq!(default_local_model(32.0), "qwen3.5:27b"); // fits 0.8/2/4/9/27/35b → 2nd-largest is 27b
        assert_eq!(default_local_model(128.0), "qwen3.5:35b"); // fits all → 2nd-largest
    }

    #[test]
    fn default_local_model_falls_back_when_nothing_fits() {
        assert_eq!(default_local_model(1.0), super::FALLBACK_MODEL);
    }

    #[test]
    fn parse_ollama_model_names_reads_nonempty_names() {
        let body = serde_json::json!({
            "models": [
                {"name": "llama3.2:latest"},
                {"name": ""},
                {"name": "qwen3.5:4b"},
                {"model": "mistral:latest"}
            ]
        });
        assert_eq!(
            parse_ollama_model_names(&body),
            vec![
                "llama3.2:latest".to_string(),
                "qwen3.5:4b".to_string(),
                "mistral:latest".to_string()
            ]
        );
    }

    #[test]
    fn model_names_match_treats_latest_as_optional() {
        assert!(model_names_match("llama3.2:latest", "llama3.2"));
        assert!(model_names_match("llama3.2", "llama3.2:latest"));
        assert!(model_names_match("qwen3.5:4b", "qwen3.5:4b"));
        assert!(!model_names_match("llama3.2:latest", "qwen3.5:4b"));
    }

    #[test]
    fn installed_model_helpers_pick_matching_or_first_model() {
        let models = vec!["llama3.2:latest".to_string(), "qwen3.5:4b".to_string()];
        assert_eq!(
            matching_installed_model(&models, "llama3.2"),
            Some("llama3.2:latest".to_string())
        );
        assert_eq!(
            preferred_installed_model(&models),
            Some("llama3.2:latest".to_string())
        );
    }

    #[test]
    fn preferred_installed_model_skips_embedding_names_when_chat_model_exists() {
        let models = vec![
            "nomic-embed-text:latest".to_string(),
            "llama3.2:latest".to_string(),
        ];
        assert_eq!(
            preferred_installed_model(&models),
            Some("llama3.2:latest".to_string())
        );
    }

    #[test]
    fn startup_installed_model_uses_existing_model_for_defaults() {
        let models = vec!["llama3.2:latest".to_string()];
        assert_eq!(
            startup_installed_model("qwen3.5:4b", &models),
            Some("llama3.2:latest".to_string())
        );
    }

    #[test]
    fn startup_installed_model_uses_existing_model_when_configured_model_missing() {
        let models = vec!["llama3.2:latest".to_string()];
        assert_eq!(
            startup_installed_model("qwen3.5:4b", &models),
            Some("llama3.2:latest".to_string())
        );
    }

    #[test]
    fn resolved_model_is_only_persisted_when_no_model_was_configured() {
        let default_cfg = InferenceConfig {
            kind: SourceKind::Ollama,
            ..Default::default()
        };
        assert!(should_persist_resolved_model(&default_cfg));

        let empty_cfg = InferenceConfig {
            kind: SourceKind::Ollama,
            model: Some(" ".into()),
            ..Default::default()
        };
        assert!(should_persist_resolved_model(&empty_cfg));

        let user_cfg = InferenceConfig {
            kind: SourceKind::Ollama,
            model: Some("qwen3.5:9b".into()),
            ..Default::default()
        };
        assert!(!should_persist_resolved_model(&user_cfg));
    }

    #[test]
    fn startup_requires_an_explicit_valid_source_config() {
        assert!(parse_configured_inference_config("").is_none());
        assert!(parse_configured_inference_config("not json").is_none());
        assert!(parse_configured_inference_config("{}").is_none());

        let ollama = parse_configured_inference_config(r#"{"kind":"ollama"}"#).unwrap();
        assert!(matches!(ollama.kind, SourceKind::Ollama));
        assert!(ollama.confirmed, "legacy explicit configs remain trusted");

        let custom = parse_configured_inference_config(
            r#"{"kind":"custom","model":"m","host":"http://localhost:1234"}"#,
        )
        .unwrap();
        assert!(matches!(custom.kind, SourceKind::Custom));
        assert!(custom.confirmed);

        let pending = parse_configured_inference_config(
            r#"{"kind":"custom","confirmed":false,"model":"m","host":"http://localhost:1234"}"#,
        )
        .unwrap();
        assert!(!pending.confirmed);
    }

    #[test]
    fn initial_setup_status_is_inert_until_a_source_is_chosen() {
        let status = SetupStatus::default();
        assert!(status.requires_source);
        assert_eq!(status.phase, "awaiting_source");
        assert_eq!(status.source, "unconfigured");
        assert!(!status.ollama_ready);
        assert!(!status.model_ready);
        assert!(!status.server_ready);
    }

    #[test]
    fn persisted_source_status_can_enter_startup() {
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };
        let status = SetupStatus::starting(&cfg);
        assert!(!status.requires_source);
        assert_eq!(status.phase, "starting");
        assert_eq!(status.source, "custom");
    }

    #[test]
    fn parse_reads_custom_endpoint() {
        let cfg = parse_configured_inference_config(
            r#"{"kind":"custom","model":"qwen2.5-7b","host":"http://localhost:1234","engine":"lmstudio"}"#,
        )
        .unwrap();
        assert!(matches!(cfg.kind, SourceKind::Custom));
        assert_eq!(cfg.model.as_deref(), Some("qwen2.5-7b"));
        assert_eq!(cfg.host.as_deref(), Some("http://localhost:1234"));
        assert_eq!(cfg.engine.as_deref(), Some("lmstudio"));
    }

    #[test]
    fn normalize_host_strips_trailing_slash_and_v1() {
        assert_eq!(
            normalize_host("http://localhost:1234/v1"),
            "http://localhost:1234"
        );
        assert_eq!(
            normalize_host("http://localhost:1234/v1/"),
            "http://localhost:1234"
        );
        assert_eq!(
            normalize_host("http://localhost:1234/"),
            "http://localhost:1234"
        );
        assert_eq!(normalize_host("http://host:8000"), "http://host:8000");
    }

    #[test]
    fn boot_plan_ollama_launches_and_pulls_one_model() {
        let cfg = InferenceConfig {
            kind: SourceKind::Ollama,
            ..Default::default()
        };
        let plan = boot_plan(&cfg, 16.0, false);
        assert!(plan.launch_ollama);
        assert_eq!(plan.model_to_pull.as_deref(), Some("qwen3.5:4b"));
        assert!(plan.engine_host.is_none());
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--engine", "ollama"]));
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--model", "qwen3.5:4b"]));
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--agent", "orchestrator"]));
    }

    #[test]
    fn boot_plan_ollama_respects_pinned_model() {
        let cfg = InferenceConfig {
            kind: SourceKind::Ollama,
            model: Some("qwen3.5:9b".into()),
            ..Default::default()
        };
        let plan = boot_plan(&cfg, 16.0, false);
        assert_eq!(plan.model_to_pull.as_deref(), Some("qwen3.5:9b"));
    }

    #[test]
    fn boot_plan_custom_skips_ollama_and_sets_engine_host() {
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("qwen2.5-7b".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };
        let plan = boot_plan(&cfg, 16.0, false);
        assert!(!plan.launch_ollama);
        assert!(plan.model_to_pull.is_none());
        assert_eq!(
            plan.engine_host,
            Some(("lmstudio".to_string(), "http://localhost:1234".to_string()))
        );
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--engine", "lmstudio"]));
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--model", "qwen2.5-7b"]));
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--agent", "orchestrator"]));
    }

    #[test]
    fn boot_plan_custom_defaults_engine_to_lmstudio() {
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("m".into()),
            host: Some("http://h:1".into()),
            engine: None,
            door: false,
        };
        let plan = boot_plan(&cfg, 16.0, false);
        assert_eq!(plan.engine_host.as_ref().unwrap().0, "lmstudio");
        assert!(plan
            .serve_args
            .windows(2)
            .any(|w| w == ["--engine", "lmstudio"]));
    }

    /// A Windows GUI app's child console program opens a console window unless the
    /// spawn sets CREATE_NO_WINDOW; staff saw consoles flash while the app loaded and
    /// one stay open beside it. Every spawn that can run on Windows must set it.
    #[test]
    fn every_windows_spawn_hides_its_console() {
        let src = include_str!("lib.rs");
        let code = &src[..src.find("#[cfg(test)]\nmod tests").unwrap()];
        let lines: Vec<&str> = code.lines().collect();
        let mut checked = 0;
        let mut bare = Vec::new();
        for (i, line) in lines.iter().enumerate() {
            if !line.contains("Command::new(") {
                continue;
            }
            let before = lines[i.saturating_sub(4)..i].join("\n");
            if before.contains("cfg(target_os = \"macos\")")
                || before.contains("cfg(not(target_os = \"windows\"))")
            {
                continue;
            }
            checked += 1;
            let after = lines[i..(i + 30).min(lines.len())].join("\n");
            if !after.contains("prepare_subprocess_for_appimage(")
                && !after.contains("creation_flags(")
            {
                bare.push(i + 1);
            }
        }
        assert!(
            checked >= 7,
            "found only {checked} spawns: the scan no longer sees them"
        );
        assert!(
            bare.is_empty(),
            "spawns without CREATE_NO_WINDOW at lib.rs lines {bare:?}"
        );
    }

    #[test]
    fn boot_plan_guest_leaves_the_agent_to_config() {
        // `--agent simple` overrides `[server] agent`, and SimpleAgent sends the
        // model no tools: a staff chat had no web search, mail or calendar.
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("m".into()),
            host: Some("http://h:1".into()),
            engine: None,
            door: false,
        };
        assert!(!boot_plan(&cfg, 16.0, true)
            .serve_args
            .contains(&"--agent".to_string()));
        assert!(boot_plan(&cfg, 16.0, false)
            .serve_args
            .windows(2)
            .any(|w| w == ["--agent", "orchestrator"]));
    }

    #[test]
    fn boot_plan_guest_opens_while_the_owners_computer_is_off() {
        // The door is another person's computer: off for the night, the app must
        // still open and wait for it, not stop at "Could not reach".
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("m".into()),
            host: Some("http://h:1".into()),
            engine: None,
            door: false,
        };
        let guest = boot_plan(&cfg, 16.0, true);
        assert!(guest.door_optional);
        assert!(guest.serve_args.contains(&"--allow-engine-down".to_string()));
        assert_eq!(super::ready_path(&guest), "/livez");
        let own = boot_plan(&cfg, 16.0, false);
        assert!(!own.door_optional);
        assert!(!own.serve_args.contains(&"--allow-engine-down".to_string()));
        assert_eq!(super::ready_path(&own), "/health");
    }

    #[test]
    fn boot_plan_custom_omits_engine_host_when_no_host() {
        // No configured host → don't set engine_host (no override to write).
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("m".into()),
            host: None,
            engine: Some("lmstudio".into()),
            door: false,
        };
        let plan = boot_plan(&cfg, 16.0, false);
        assert!(plan.engine_host.is_none());
    }

    #[test]
    fn pending_config_rolls_back_unless_boot_confirms_it() {
        let root = std::env::temp_dir().join(format!(
            "openjarvis-pending-inference-{}",
            std::process::id()
        ));
        std::fs::create_dir_all(&root).unwrap();
        let pending_path = root.join("pending.json");
        std::fs::write(&pending_path, "pending").unwrap();
        let pending = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: false,
            model: Some("m".into()),
            host: Some("http://localhost:1".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };

        {
            let _rollback = PendingInferenceRollback::at_path(&pending, pending_path.clone());
        }
        assert!(!pending_path.exists());

        let confirmed_path = root.join("confirmed.json");
        std::fs::write(&confirmed_path, "confirmed").unwrap();
        let mut confirmed = pending;
        confirmed.confirmed = true;
        {
            let _rollback = PendingInferenceRollback::at_path(&confirmed, confirmed_path.clone());
        }
        assert!(confirmed_path.exists());

        let committed_path = root.join("committed.json");
        std::fs::write(&committed_path, "pending").unwrap();
        let mut staged = InferenceConfig {
            kind: SourceKind::Ollama,
            confirmed: false,
            model: Some("qwen3.5:4b".into()),
            host: None,
            engine: None,
            door: false,
        };
        {
            let mut rollback = PendingInferenceRollback::at_path(&staged, committed_path.clone());
            rollback.confirm(&mut staged).unwrap();
        }
        assert!(staged.confirmed);
        assert!(committed_path.exists());
        let committed: InferenceConfig =
            serde_json::from_str(&std::fs::read_to_string(&committed_path).unwrap()).unwrap();
        assert!(committed.confirmed);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn pending_custom_key_is_staged_without_overwriting_existing_key() {
        let root = unique_test_root("stage-inference-key");
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("inference.json");
        let store = MemoryCredentialStore::default();
        store.put("LMSTUDIO_API_KEY", "existing-key");
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: false,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };

        stage_pending_inference_config_at(&cfg, Some("new-key"), &store, &path).unwrap();

        assert_eq!(
            store.value("LMSTUDIO_API_KEY").as_deref(),
            Some("existing-key")
        );
        assert_eq!(
            store.value(PENDING_INFERENCE_API_KEY).as_deref(),
            Some("new-key")
        );
        let staged: InferenceConfig =
            serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        assert!(!staged.confirmed);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn cancelled_pending_setup_discards_stage_and_preserves_existing_key() {
        let root = unique_test_root("cancel-inference-key");
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("inference.json");
        let store = std::sync::Arc::new(MemoryCredentialStore::default());
        store.put("LMSTUDIO_API_KEY", "existing-key");
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: false,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };
        stage_pending_inference_config_at(&cfg, Some("new-key"), store.as_ref(), &path).unwrap();

        {
            let _rollback =
                PendingInferenceRollback::at_path_with_store(&cfg, path.clone(), store.clone());
        }

        assert!(!path.exists());
        assert_eq!(store.value(PENDING_INFERENCE_API_KEY), None);
        assert_eq!(
            store.value("LMSTUDIO_API_KEY").as_deref(),
            Some("existing-key")
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn successful_pending_setup_promotes_stage_only_at_confirmation() {
        let root = unique_test_root("confirm-inference-key");
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("inference.json");
        let store = std::sync::Arc::new(MemoryCredentialStore::default());
        store.put("LMSTUDIO_API_KEY", "existing-key");
        let mut cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: false,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };
        stage_pending_inference_config_at(&cfg, Some("new-key"), store.as_ref(), &path).unwrap();

        {
            let mut rollback =
                PendingInferenceRollback::at_path_with_store(&cfg, path.clone(), store.clone());
            rollback.confirm(&mut cfg).unwrap();
        }

        assert!(cfg.confirmed);
        assert_eq!(store.value(PENDING_INFERENCE_API_KEY), None);
        assert_eq!(store.value("LMSTUDIO_API_KEY").as_deref(), Some("new-key"));
        let confirmed: InferenceConfig =
            serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        assert!(confirmed.confirmed);
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_confirmation_restores_existing_key_and_leaves_no_stage() {
        let root = unique_test_root("failed-confirm-inference-key");
        let path = root.join("config-is-a-directory");
        std::fs::create_dir_all(&path).unwrap();
        let store = std::sync::Arc::new(MemoryCredentialStore::default());
        store.put("LMSTUDIO_API_KEY", "existing-key");
        store.put(PENDING_INFERENCE_API_KEY, "new-key");
        let mut cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: false,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };

        let result = {
            let mut rollback =
                PendingInferenceRollback::at_path_with_store(&cfg, path.clone(), store.clone());
            rollback.confirm(&mut cfg)
        };

        assert!(result.is_err());
        assert!(!cfg.confirmed);
        assert_eq!(store.value(PENDING_INFERENCE_API_KEY), None);
        assert_eq!(
            store.value("LMSTUDIO_API_KEY").as_deref(),
            Some("existing-key")
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_pending_config_write_discards_new_stage() {
        let root = unique_test_root("failed-stage-inference-key");
        let path = root.join("config-is-a-directory");
        std::fs::create_dir_all(&path).unwrap();
        let store = MemoryCredentialStore::default();
        store.put("LMSTUDIO_API_KEY", "existing-key");
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: false,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };

        let result = stage_pending_inference_config_at(&cfg, Some("new-key"), &store, &path);

        assert!(result.is_err());
        assert_eq!(store.value(PENDING_INFERENCE_API_KEY), None);
        assert_eq!(
            store.value("LMSTUDIO_API_KEY").as_deref(),
            Some("existing-key")
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn failed_confirmed_config_write_restores_existing_key() {
        let root = unique_test_root("failed-confirmed-inference-key");
        let path = root.join("config-is-a-directory");
        std::fs::create_dir_all(&path).unwrap();
        let store = MemoryCredentialStore::default();
        store.put("LMSTUDIO_API_KEY", "existing-key");
        let cfg = InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some("m".into()),
            host: Some("http://localhost:1234".into()),
            engine: Some("lmstudio".into()),
            door: false,
        };

        let result = persist_confirmed_inference_config_at(&cfg, Some("new-key"), &store, &path);

        assert!(result.is_err());
        assert_eq!(
            store.value("LMSTUDIO_API_KEY").as_deref(),
            Some("existing-key")
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn reset_discards_pending_config_and_stage_without_touching_existing_key() {
        let root = unique_test_root("reset-inference-key");
        std::fs::create_dir_all(&root).unwrap();
        let path = root.join("inference.json");
        std::fs::write(&path, "pending").unwrap();
        let store = MemoryCredentialStore::default();
        store.put("LMSTUDIO_API_KEY", "existing-key");
        store.put(PENDING_INFERENCE_API_KEY, "new-key");

        discard_pending_inference_setup_at(&path, &store).unwrap();

        assert!(!path.exists());
        assert_eq!(store.value(PENDING_INFERENCE_API_KEY), None);
        assert_eq!(
            store.value("LMSTUDIO_API_KEY").as_deref(),
            Some("existing-key")
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[tokio::test]
    async fn ready_port_squatter_never_receives_cloud_key_without_owned_child() {
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        listener.set_nonblocking(true).unwrap();
        let reload_url = format!("http://{}/v1/cloud/reload", listener.local_addr().unwrap());
        let backend = std::sync::Arc::new(tokio::sync::Mutex::new(BackendManager::default()));
        let mut setup_status = SetupStatus::default();
        setup_status.server_ready = true;
        let status = std::sync::Arc::new(tokio::sync::Mutex::new(setup_status));

        reload_cloud_keys_for_owned_backend_at(
            &backend,
            &status,
            vec![("OPENAI_API_KEY".into(), "must-not-leak".into())],
            &reload_url,
        )
        .await;

        let error = listener.accept().unwrap_err();
        assert_eq!(error.kind(), std::io::ErrorKind::WouldBlock);
    }

    #[cfg(unix)]
    #[test]
    fn group_signal_args_name_the_whole_group() {
        assert_eq!(crate::group_signal_args("TERM", 123), ["-TERM", "--", "-123"]);
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn stopping_a_group_ends_the_shell_and_its_grandchild() {
        use tokio::io::AsyncBufReadExt;
        let mut cmd = tokio::process::Command::new("sh");
        cmd.args(["-c", "sleep 30 & echo $!; wait"]).stdout(std::process::Stdio::piped());
        crate::in_own_group(&mut cmd);
        let mut child = crate::spawn_owned_child(&mut cmd).unwrap();
        let shell = child.id().unwrap();
        let mut line = String::new();
        tokio::io::BufReader::new(child.stdout.take().unwrap()).read_line(&mut line).await.unwrap();
        let sleeper: u32 = line.trim().parse().unwrap();
        let gone = |pid: u32| match std::fs::read_to_string(format!("/proc/{pid}/stat")) {
            Err(_) => true,
            Ok(stat) => stat.rsplit(')').next().unwrap_or("").trim_start().starts_with('Z'),
        };
        assert!(!gone(sleeper), "the grandchild runs before the stop");
        crate::ChildHandle { child }.stop_group(std::time::Duration::from_secs(5)).await;
        for _ in 0..40 {
            if gone(sleeper) {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        }
        assert!(gone(sleeper), "grandchild {sleeper} of shell {shell} survived");
    }

    #[tokio::test]
    async fn stopping_backend_aborts_the_tracked_boot_task() {
        use std::sync::atomic::{AtomicBool, Ordering};
        use std::sync::Arc;

        struct DropSignal(Arc<AtomicBool>);
        impl Drop for DropSignal {
            fn drop(&mut self) {
                self.0.store(true, Ordering::SeqCst);
            }
        }

        let dropped = Arc::new(AtomicBool::new(false));
        let signal = DropSignal(dropped.clone());
        let task = tokio::spawn(async move {
            let _signal = signal;
            std::future::pending::<()>().await;
        });
        tokio::task::yield_now().await;

        let mut manager = BackendManager::default();
        manager.boot_task = Some(tauri::async_runtime::JoinHandle::Tokio(task));
        manager.stop_all().await;

        assert!(manager.boot_task.is_none());
        assert!(
            dropped.load(Ordering::SeqCst),
            "stop_all must not return before the aborted boot future is dropped"
        );
    }

    #[test]
    fn owned_child_process_helper() {
        let Some(started) = std::env::var_os("OPENJARVIS_OWNED_CHILD_STARTED") else {
            return;
        };
        let completed = std::env::var_os("OPENJARVIS_OWNED_CHILD_COMPLETED").unwrap();
        std::fs::write(started, "started").unwrap();
        std::thread::sleep(std::time::Duration::from_millis(500));
        std::fs::write(completed, "completed").unwrap();
    }

    #[tokio::test]
    async fn aborting_boot_kills_child_before_manager_registration() {
        let unique = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let root = std::env::temp_dir().join(format!(
            "openjarvis-owned-child-{}-{unique}",
            std::process::id()
        ));
        std::fs::create_dir_all(&root).unwrap();
        let started = root.join("started");
        let completed = root.join("completed");

        let (spawned_tx, spawned_rx) = tokio::sync::oneshot::channel();
        let started_for_child = started.clone();
        let completed_for_child = completed.clone();
        let task = tokio::spawn(async move {
            let mut cmd = tokio::process::Command::new(std::env::current_exe().unwrap());
            cmd.args([
                "--exact",
                "tests::owned_child_process_helper",
                "--nocapture",
            ])
            .env("OPENJARVIS_OWNED_CHILD_STARTED", started_for_child)
            .env("OPENJARVIS_OWNED_CHILD_COMPLETED", completed_for_child)
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null());
            let child = spawn_owned_child(&mut cmd).unwrap();
            spawned_tx.send(()).unwrap();
            let _unregistered_child = child;
            std::future::pending::<()>().await;
        });
        spawned_rx.await.unwrap();

        for _ in 0..100 {
            if started.exists() {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        assert!(started.exists(), "helper process did not start");

        task.abort();
        let _ = task.await;
        tokio::time::sleep(std::time::Duration::from_millis(700)).await;

        assert!(
            !completed.exists(),
            "an aborted boot task left its not-yet-registered child running"
        );
        std::fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn boot_plan_ollama_uses_fallback_model_on_low_ram() {
        // Below the smallest model's min_ram → default_local_model → FALLBACK_MODEL.
        let cfg = InferenceConfig {
            kind: SourceKind::Ollama,
            ..Default::default()
        };
        let plan = boot_plan(&cfg, 1.0, false);
        assert_eq!(plan.model_to_pull.as_deref(), Some(super::FALLBACK_MODEL));
    }

    #[test]
    fn upsert_engine_host_writes_into_empty_config() {
        let out = upsert_engine_host("", "lmstudio", "http://localhost:1234").unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(
            doc["engine"]["lmstudio"]["host"].as_str(),
            Some("http://localhost:1234")
        );
    }

    #[test]
    fn upsert_engine_host_preserves_existing_content() {
        let existing = "[intelligence]\ndefault_model = \"keep-me\"\n";
        let out = upsert_engine_host(existing, "vllm", "http://host:8000").unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(
            doc["intelligence"]["default_model"].as_str(),
            Some("keep-me")
        );
        assert_eq!(
            doc["engine"]["vllm"]["host"].as_str(),
            Some("http://host:8000")
        );
    }

    #[test]
    fn upsert_engine_host_updates_existing_host() {
        let existing = "[engine.lmstudio]\nhost = \"http://old:1\"\n";
        let out = upsert_engine_host(existing, "lmstudio", "http://new:2").unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(
            doc["engine"]["lmstudio"]["host"].as_str(),
            Some("http://new:2")
        );
    }

    // -----------------------------------------------------------------
    // Guest profile
    // -----------------------------------------------------------------

    const DOOR: &str = "https://box.example.ts.net:18710";

    fn profile() -> super::GuestProfile {
        super::guest_profile(Some(DOOR), Some("some-model")).unwrap()
    }

    #[test]
    fn guest_profile_needs_both_settings_non_empty() {
        let p = super::guest_profile(Some(DOOR), Some("some-model")).unwrap();
        assert_eq!(p.door, DOOR);
        assert_eq!(p.model, "some-model");
        assert!(super::guest_profile(Some(DOOR), None).is_none());
        assert!(super::guest_profile(None, Some("some-model")).is_none());
        assert!(super::guest_profile(Some(""), Some("some-model")).is_none());
        assert!(super::guest_profile(Some(DOOR), Some("  ")).is_none());
        assert!(super::guest_profile(None, None).is_none());
    }

    #[test]
    fn an_install_on_the_door_follows_the_build_model() {
        // A newer installer that changes the door's model must reach a laptop
        // that already ran an older one; the seed only runs on a first start.
        let old = super::guest_inference_config(
            &super::guest_profile(Some(DOOR), Some("old-model")).unwrap(),
        );
        let followed = super::guest_model_update(&old, &profile()).unwrap();
        assert_eq!(followed.model.as_deref(), Some("some-model"));
        assert_eq!(followed.host, old.host);
        assert!(super::guest_model_update(&followed, &profile()).is_none(), "already on it");

        let mut elsewhere = old.clone();
        elsewhere.host = Some("http://localhost:1234".into());
        assert!(super::guest_model_update(&elsewhere, &profile()).is_none(), "a source the user picked stays");
        let mut slashed = old.clone();
        slashed.host = Some(format!("{DOOR}/v1/"));
        assert!(super::guest_model_update(&slashed, &profile()).is_some(), "same door, other spelling");
    }

    #[test]
    fn an_install_on_the_door_gets_the_door_speech() {
        let dir = std::env::temp_dir().join(format!("ej-speech-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let toml = dir.join("config.toml");
        std::fs::write(&toml, "[speech]\nmodel = \"small\"\n").unwrap();

        let on_door = super::guest_inference_config(&profile());
        super::ensure_guest_speech_at(&toml, &profile(), &on_door).unwrap();
        let text = std::fs::read_to_string(&toml).unwrap();
        let doc: toml_edit::DocumentMut = text.parse().unwrap();
        assert_eq!(doc["speech"]["backend"].as_str(), Some("openai"));
        assert_eq!(doc["speech"]["tts_backend"].as_str(), Some("openai_tts"));
        assert_eq!(doc["speech"]["api_base"].as_str(), Some(&*format!("{DOOR}/v1")));
        assert_eq!(doc["speech"]["voice_id"].as_str(), Some(""));
        assert_eq!(doc["speech"]["model"].as_str(), Some("small"), "existing keys stay");

        // A fresh seed carries the same keys.
        let seeded = super::guest_tools_config("", &profile()).unwrap();
        assert!(seeded.contains("tts_backend = \"openai_tts\""));

        // A source the user moved elsewhere keeps its speech.
        let mut elsewhere = on_door.clone();
        elsewhere.host = Some("http://localhost:1234".into());
        std::fs::write(&toml, "").unwrap();
        super::ensure_guest_speech_at(&toml, &profile(), &elsewhere).unwrap();
        assert_eq!(std::fs::read_to_string(&toml).unwrap(), "");
        let _ = std::fs::remove_dir_all(&dir);
    }

    fn own_source(kind: super::SourceKind, host: Option<&str>, model: &str) -> super::InferenceConfig {
        super::InferenceConfig {
            kind,
            confirmed: true,
            model: Some(model.into()),
            host: host.map(String::from),
            engine: Some("openrouter".into()),
            door: false,
        }
    }

    fn modules_of(text: &str) -> Vec<String> {
        let doc: toml_edit::DocumentMut = text.parse().unwrap();
        doc.get("plugins")
            .and_then(|p| p.get("modules"))
            .and_then(|m| m.as_array())
            .map(|a| a.iter().filter_map(|v| v.as_str().map(String::from)).collect())
            .unwrap_or_default()
    }

    #[test]
    fn own_source_loads_the_research_plugin_and_names_the_tool() {
        let out = super::standalone_research_config("[plugins]\nmodules = [\"other.mod\"]\n").unwrap();
        assert_eq!(modules_of(&out), ["other.mod", "research.plugin"]);
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(doc["deep_research"]["tool"].as_str(), Some("research"));
        // `tools.enabled` is not touched: the chat keeps its default tools.
        assert!(doc.get("tools").is_none());
        // Idempotent, and a tool the person chose stays.
        assert_eq!(super::standalone_research_config(&out).unwrap(), out);
        let chosen = super::standalone_research_config("[deep_research]\ntool = \"mine\"\n").unwrap();
        assert!(chosen.contains("tool = \"mine\""));
    }

    #[test]
    fn a_launch_is_standalone_only_without_a_door_and_with_research_bundled() {
        let own = own_source(super::SourceKind::Custom, Some("https://api.example"), "m");
        let vendor = std::path::Path::new("/v");
        assert!(super::standalone_research(&own, false, Some(vendor), None));
        assert!(!super::standalone_research(&own, true, Some(vendor), None), "a door");
        assert!(!super::standalone_research(&own, false, None, None), "research not bundled");
        let mut door = own.clone();
        door.door = true;
        assert!(!super::standalone_research(&door, false, Some(vendor), None));
    }

    #[test]
    fn a_vendor_dir_counts_only_with_the_plugin_in_it() {
        let root = unique_test_root("research-vendor");
        assert!(super::research_vendor_dir(&root).is_none());
        std::fs::create_dir_all(root.join("vendor/research/research")).unwrap();
        assert!(super::research_vendor_dir(&root).is_none(), "folder without plugin.py");
        std::fs::write(root.join("vendor/research/research/plugin.py"), "").unwrap();
        assert_eq!(super::research_vendor_dir(&root), Some(root.join("vendor/research")));
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn research_env_comes_from_the_source_and_keeps_the_key_out_of_files() {
        let vendor = std::path::Path::new("/app/vendor/research");
        let keys = vec![("OPENROUTER_API_KEY".to_string(), "sk-test".to_string())];
        let own = own_source(super::SourceKind::Custom, Some("https://openrouter.example/api"), "vendor/model");
        let env: std::collections::HashMap<_, _> =
            super::standalone_research_env(&own, &keys, vendor, 11434, None, None).into_iter().collect();
        assert_eq!(env["PRONIS_RESEARCH_PROXY"], "https://openrouter.example/api");
        // Typed the way OpenRouter documents it: research must not request "/v1/v1/...".
        for typed in ["https://openrouter.example/api/v1", "https://openrouter.example/api/v1/"] {
            let own = own_source(super::SourceKind::Custom, Some(typed), "vendor/model");
            let env: std::collections::HashMap<_, _> =
                super::standalone_research_env(&own, &keys, vendor, 11434, None, None).into_iter().collect();
            assert_eq!(env["PRONIS_RESEARCH_PROXY"], "https://openrouter.example/api", "{typed}");
        }
        assert_eq!(env["PRONIS_RESEARCH_MODEL"], "vendor/model");
        assert_eq!(env["PRONIS_RESEARCH_API_KEY"], "sk-test");
        assert_eq!(env["PRONIS_RESEARCH_STANDALONE"], "1");
        assert_eq!(env["PRONIS_RESEARCH_ROOT"], "/app/vendor/research");
        assert_eq!(env["PYTHONPATH"], "/app/vendor/research");
        // No stored key (a local server): a placeholder, never an empty bearer.
        let none = super::standalone_research_env(&own, &[], vendor, 11434, None, None);
        assert!(none.contains(&("PRONIS_RESEARCH_API_KEY".to_string(), "none".to_string())));
        // Ollama: its local OpenAI endpoint, the tag actually served, and the old PYTHONPATH kept.
        let ollama = own_source(super::SourceKind::Ollama, None, "planned");
        let env: std::collections::HashMap<_, _> = super::standalone_research_env(
            &ollama, &keys, vendor, 11434, Some("served:latest"), Some("/x".into()),
        )
        .into_iter()
        .collect();
        assert_eq!(env["PRONIS_RESEARCH_PROXY"], "http://127.0.0.1:11434");
        assert_eq!(env["PRONIS_RESEARCH_MODEL"], "served:latest");
        assert_eq!(env["PRONIS_RESEARCH_API_KEY"], "ollama");
        assert_eq!(env["PRONIS_RESEARCH_NUM_CTX"], "16384");
        // A custom endpoint is sent no window: only Ollama's native chat takes one.
        assert!(!super::standalone_research_env(&own, &keys, vendor, 11434, None, None)
            .iter()
            .any(|(k, _)| k == "PRONIS_RESEARCH_NUM_CTX"));
        assert_eq!(env["PYTHONPATH"], format!("/app/vendor/research{}/x", if cfg!(windows) { ';' } else { ':' }));
    }

    #[test]
    fn a_custom_source_with_no_host_wires_no_research() {
        let vendor = std::path::Path::new("/app/vendor/research");
        for host in [None, Some(""), Some("   ")] {
            let own = own_source(super::SourceKind::Custom, host, "m");
            assert!(!super::standalone_research(&own, false, Some(vendor), None), "host {host:?}");
        }
        let ok = own_source(super::SourceKind::Custom, Some("https://api.example"), "m");
        assert!(super::standalone_research(&ok, false, Some(vendor), None));
        let ollama = own_source(super::SourceKind::Ollama, None, "m");
        assert!(super::standalone_research(&ollama, false, Some(vendor), None));
    }

    #[test]
    fn a_source_with_no_model_wires_no_research() {
        let vendor = std::path::Path::new("/app/vendor/research");
        for model in ["", "  "] {
            let custom = own_source(super::SourceKind::Custom, Some("https://api.example"), model);
            assert!(!super::standalone_research(&custom, false, Some(vendor), None), "custom {model:?}");
            let ollama = own_source(super::SourceKind::Ollama, None, model);
            assert!(!super::standalone_research(&ollama, false, Some(vendor), None), "ollama {model:?}");
            // The tag Ollama actually serves stands in for a model the config never named.
            assert!(super::standalone_research(&ollama, false, Some(vendor), Some("served:latest")));
        }
        let mut no_model = own_source(super::SourceKind::Custom, Some("https://api.example"), "m");
        no_model.model = None;
        assert!(!super::standalone_research(&no_model, false, Some(vendor), None));
    }

    #[test]
    fn a_bundle_with_another_research_commit_refreshes_an_installed_engine() {
        use super::{bundle_action_with_research as f, BundleAction as A};
        // Same engine stamp, but a new pin, or research arriving, or leaving: refresh.
        assert_eq!(f(A::Leave, Some("new"), Some("old"), true), A::Refresh);
        assert_eq!(f(A::Leave, Some("new"), None, true), A::Refresh);
        assert_eq!(f(A::Leave, None, Some("old"), true), A::Refresh);
        // Same pin, or both without: left alone.
        assert_eq!(f(A::Leave, Some("a"), Some("a"), true), A::Leave);
        assert_eq!(f(A::Leave, None, None, true), A::Leave);
        // A folder the bundle did not make is not ours to replace; other actions pass through.
        assert_eq!(f(A::Leave, Some("a"), None, false), A::Leave);
        assert_eq!(f(A::Copy, Some("a"), None, false), A::Copy);
        assert_eq!(f(A::Refresh, Some("a"), Some("a"), true), A::Refresh);
    }

    #[test]
    fn the_research_stamp_is_read_from_the_vendor_folder() {
        let d = unique_test_root("research-stamp");
        assert_eq!(super::read_research_stamp(&d), None);
        std::fs::create_dir_all(d.join("vendor/research")).unwrap();
        std::fs::write(d.join("vendor/research/.research-commit"), "abc123\n").unwrap();
        assert_eq!(super::read_research_stamp(&d).as_deref(), Some("abc123"));
        let _ = std::fs::remove_dir_all(&d);
    }

    #[test]
    fn inside_an_appimage_the_injected_pythonpath_is_not_passed_on() {
        let v = Some(std::ffi::OsString::from("/tmp/.mount_x/usr/lib/python"));
        assert_eq!(super::inheritable_pythonpath(true, v.clone()), None);
        assert_eq!(super::inheritable_pythonpath(false, v.clone()), v);
        assert_eq!(super::inheritable_pythonpath(false, None), None);
    }

    #[test]
    fn the_ollama_this_app_starts_gets_the_engines_window() {
        let env: std::collections::HashMap<_, _> = super::ollama_serve_env(11434, None).into_iter().collect();
        assert_eq!(env["OLLAMA_HOST"], "127.0.0.1:11434");
        assert_eq!(env["OLLAMA_CONTEXT_LENGTH"], "16384");
        // The engine's own override (JARVIS_NUM_CTX) is followed; junk falls back.
        let env: std::collections::HashMap<_, _> = super::ollama_serve_env(11434, Some("32768")).into_iter().collect();
        assert_eq!(env["OLLAMA_CONTEXT_LENGTH"], "32768");
        for junk in ["abc", "0", ""] {
            let env: std::collections::HashMap<_, _> = super::ollama_serve_env(11434, Some(junk)).into_iter().collect();
            assert_eq!(env["OLLAMA_CONTEXT_LENGTH"], "16384", "{junk:?}");
        }
    }

    #[test]
    fn the_research_extra_is_synced_only_with_a_bundle() {
        assert_eq!(super::research_sync_args(true), ["--extra", "research"]);
        assert!(super::research_sync_args(false).is_empty());
    }

    #[test]
    fn switching_between_a_door_and_an_own_key_leaves_each_clean() {
        // An installed 1.0.0-pre app: a door config, no research plugin.
        let door_cfg = super::guest_tools_config("", &profile()).unwrap();
        assert!(modules_of(&door_cfg).is_empty());
        assert!(door_cfg.contains("tool = \"research\""));
        // Door -> own key: the door's names go, then the plugin comes in.
        let left = super::leave_door_config(&door_cfg, DOOR).unwrap();
        let own = super::standalone_research_config(&left).unwrap();
        assert_eq!(modules_of(&own), ["research.plugin"]);
        assert!(own.contains("tool = \"research\""));
        assert!(!own.contains(&format!("{DOOR}/mcp")), "the door's MCP server is gone");
        // Own key -> door: the plugin goes, the door's server and the tool name are back.
        let back = super::leave_standalone_research_config(&own, true).unwrap();
        assert!(modules_of(&back).is_empty());
        let on_door = super::guest_tools_config(&back, &profile()).unwrap();
        assert!(on_door.contains(&format!("{DOOR}/mcp")));
        assert!(on_door.contains("tool = \"research\""));
        // Own key, then research missing from a newer bundle: the plugin and the tool go.
        let missing = super::leave_standalone_research_config(&own, false).unwrap();
        assert!(modules_of(&missing).is_empty());
        assert!(!missing.contains("tool = \"research\""));
        // A plugin list the person keeps for other modules survives both ways.
        let mixed = super::standalone_research_config("[plugins]\nmodules = [\"other.mod\"]\n").unwrap();
        let cleaned = super::leave_standalone_research_config(&mixed, false).unwrap();
        assert_eq!(modules_of(&cleaned), ["other.mod"]);
        // Nothing of ours present: nothing removed (a person's own tool setting stays).
        let untouched = "[deep_research]\ntool = \"research\"\n";
        assert_eq!(super::leave_standalone_research_config(untouched, false).unwrap(), untouched);
    }

    #[test]
    fn apply_research_mode_writes_only_changes() {
        let dir = unique_test_root("research-mode");
        std::fs::create_dir_all(&dir).unwrap();
        let toml = dir.join("config.toml");
        super::apply_research_mode_at(&toml, true, false).unwrap();
        let first = std::fs::read_to_string(&toml).unwrap();
        assert_eq!(modules_of(&first), ["research.plugin"]);
        super::apply_research_mode_at(&toml, true, false).unwrap();
        assert_eq!(std::fs::read_to_string(&toml).unwrap(), first);
        super::apply_research_mode_at(&toml, false, false).unwrap();
        assert!(modules_of(&std::fs::read_to_string(&toml).unwrap()).is_empty());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn guest_profile_door_is_a_bare_host() {
        let p = super::guest_profile(Some(" https://box.example.ts.net:18710/v1/ "), Some("m"))
            .unwrap();
        assert_eq!(p.door, DOOR);
    }

    #[test]
    fn a_guest_build_keeps_the_updater_only_with_the_owners_endpoint() {
        assert!(super::keeps_updater(None, None));
        assert!(super::keeps_updater(Some(""), None));
        assert!(!super::keeps_updater(Some("https://forge/engine.git"), None));
        assert!(!super::keeps_updater(Some("https://forge/engine.git"), Some("")));
        assert!(super::keeps_updater(Some("https://forge/engine.git"), Some("1")));
    }

    fn saved_door(host: &str, model: &str) -> InferenceConfig {
        InferenceConfig {
            kind: SourceKind::Custom,
            confirmed: true,
            model: Some(model.into()),
            host: Some(host.into()),
            engine: Some(super::CUSTOM_FALLBACK_ENGINE.into()),
            door: true,
        }
    }

    #[test]
    fn a_saved_door_is_a_guest_profile_when_no_door_is_compiled_in() {
        let saved = saved_door("https://friend-box.example:18710/", "friend-model");
        let p = super::resolve_guest_profile(None, Some(&saved)).unwrap();
        assert_eq!(p.door, "https://friend-box.example:18710");
        assert_eq!(p.model, "friend-model");
    }

    #[test]
    fn a_pending_saved_door_counts_too() {
        let mut saved = saved_door("https://friend-box.example:18710", "friend-model");
        saved.confirmed = false;
        assert!(super::resolve_guest_profile(None, Some(&saved)).is_some());
    }

    #[test]
    fn the_compiled_in_door_wins_over_a_saved_one() {
        let saved = saved_door("https://other.example:1", "other-model");
        let baked = super::guest_profile(Some(DOOR), Some("baked-model"));
        let p = super::resolve_guest_profile(baked.clone(), Some(&saved)).unwrap();
        assert_eq!(Some(p), baked);
    }

    #[test]
    fn a_baked_build_stays_a_guest_with_nothing_saved() {
        let baked = super::guest_profile(Some(DOOR), Some("baked-model"));
        assert!(super::resolve_guest_profile(baked, None).is_some());
    }

    #[test]
    fn a_saved_source_that_is_not_a_door_is_not_a_guest() {
        let mut own = saved_door("https://friend-box.example:18710", "m");
        own.door = false;
        assert!(super::resolve_guest_profile(None, Some(&own)).is_none());
        assert!(super::resolve_guest_profile(None, None).is_none());
        let mut ollama = saved_door("https://friend-box.example:18710", "m");
        ollama.kind = SourceKind::Ollama;
        assert!(super::resolve_guest_profile(None, Some(&ollama)).is_none());
        let mut no_model = saved_door("https://friend-box.example:18710", "m");
        no_model.model = None;
        assert!(super::resolve_guest_profile(None, Some(&no_model)).is_none());
    }

    #[test]
    fn the_door_flag_round_trips_and_an_older_file_reads_as_not_a_door() {
        let saved = saved_door("https://friend-box.example:18710", "m");
        let text = serde_json::to_string(&saved).unwrap();
        assert!(text.contains("\"door\":true"));
        let back: InferenceConfig = serde_json::from_str(&text).unwrap();
        assert!(back.door);
        let old: InferenceConfig =
            serde_json::from_str(r#"{"kind":"custom","confirmed":true,"model":"m","host":"http://h"}"#).unwrap();
        assert!(!old.door);
        assert!(!serde_json::to_string(&old).unwrap().contains("door"));
    }

    #[test]
    fn door_model_reads_the_first_listed_model() {
        let body = r#"{"object":"list","data":[{"id":"first-model"},{"id":"second"}]}"#;
        assert_eq!(super::door_model_from(200, body, false).unwrap(), "first-model");
    }

    #[test]
    fn a_friends_website_asks_for_a_sign_in_and_a_tailnet_door_still_says_tailscale() {
        for status in [301, 302, 401, 403] {
            assert_eq!(super::door_model_from(status, "", true).unwrap_err(), super::SIGN_IN_NEEDED, "{status}");
        }
        // The website's login page, answered 200.
        assert_eq!(super::door_model_from(200, "<!doctype html>", true).unwrap_err(), super::SIGN_IN_NEEDED);
        let signed_out = r#"{"error":{"type":"signed_out"}}"#;
        assert!(super::door_model_from(401, signed_out, true).unwrap_err().starts_with("Signed out"));
        assert!(super::door_model_from(403, r#"{"error":{"type":"owner_on_web"}}"#, true).unwrap_err().contains("your own"));
        assert!(super::door_model_from(401, signed_out, false).unwrap_err().contains("Tailscale"));
        assert!(super::door_model_from(302, "", false).is_err());
    }

    #[test]
    fn the_sign_in_card_recognises_both_sign_in_messages() {
        // door.ts `needsSignIn` matches these two openings.
        assert!(super::SIGN_IN_NEEDED.starts_with("Your friend's Pronis has a website"));
        assert!(super::SIGNED_OUT.starts_with("Signed out of your friend's Pronis"));
    }

    const SITE: &str = "https://friend.example";

    const B: &str = "https://other.example";

    fn slot(store: &MemoryCredentialStore, site: &str, token: &str) {
        store.put(super::DOOR_TOKEN_KEY, &format!("{site} {token}"));
    }

    #[test]
    fn a_parked_token_is_for_its_site_only_and_a_saved_door_keeps_its_own() {
        let store = MemoryCredentialStore::default();
        let cfg = saved_door(SITE, "m");
        assert_eq!(super::door_token_for(&store, &cfg, SITE), None);
        store.put(super::DOOR_LINK_KEY, &format!("{SITE} pdt_new"));
        assert_eq!(super::door_token_for(&store, &cfg, SITE).as_deref(), Some("pdt_new"));
        assert_eq!(super::door_token_for(&store, &cfg, B), None);
        store.put(super::DOOR_LINK_KEY, "");
        slot(&store, SITE, "pdt_saved");
        assert_eq!(super::door_token_for(&store, &cfg, SITE).as_deref(), Some("pdt_saved"));
        assert_eq!(super::saved_door_token(&store, &cfg).as_deref(), Some("pdt_saved"));
    }

    #[test]
    fn only_a_door_source_holding_a_device_token_for_its_site_hands_it_out() {
        let store = MemoryCredentialStore::default();
        slot(&store, SITE, "pdt_saved");
        let mut own = saved_door(SITE, "m");
        own.door = false;
        assert_eq!(super::saved_door_token(&store, &own), None, "a custom source is not a door");
        assert_eq!(super::saved_door_token(&store, &saved_door(B, "m")), None, "another site's door");
        store.put(super::DOOR_TOKEN_KEY, &format!("{SITE} sk-not-a-device-token"));
        assert_eq!(super::saved_door_token(&store, &saved_door(SITE, "m")), None);
        // A custom source's own key slot is never read as a sign-in.
        store.put("LMSTUDIO_API_KEY", "pdt_other");
        store.put(super::DOOR_TOKEN_KEY, "");
        assert_eq!(super::saved_door_token(&store, &saved_door(SITE, "m")), None);
    }

    #[test]
    fn link_a_reset_then_choose_b_no_token_reaches_b_anywhere() {
        let store = MemoryCredentialStore::default();
        slot(&store, SITE, "pdt_A");
        store.put("LMSTUDIO_API_KEY", "pdt_A"); // what an earlier build left in the engine's slot
        let b = saved_door(B, "m");
        let keys = super::with_door_token(vec![("LMSTUDIO_API_KEY".into(), "pdt_A".into())], &b, &store);
        assert!(keys.iter().all(|(_, v)| !v.contains("pdt_A")), "engine key env: {keys:?}");
        assert_eq!(super::door_env_token(&b, &store), None, "OPENJARVIS_DOOR_TOKEN");
        assert_eq!(super::saved_door_token(&store, &b), None, "door_token() for the webview");
        assert_eq!(super::door_token_for(&store, &b, B), None, "door_model");
        // The reset itself forgets A's sign-in.
        let dropped = super::take_door_sign_ins(&store);
        assert_eq!(dropped, vec![(SITE.to_string(), "pdt_A".to_string())]);
        assert!(store.value(super::DOOR_TOKEN_KEY).unwrap_or_default().is_empty());
    }

    #[test]
    fn the_engine_env_gets_the_token_and_door_only_for_the_saved_door_of_that_site() {
        let store = MemoryCredentialStore::default();
        let cfg = saved_door(SITE, "m");
        assert_eq!(super::door_env_token(&cfg, &store), None);
        slot(&store, SITE, "pdt_x");
        assert_eq!(super::door_env_token(&cfg, &store), Some(("pdt_x".into(), SITE.into())));
        let keys = super::with_door_token(vec![("OPENAI_API_KEY".into(), "sk-1".into())], &cfg, &store);
        assert!(keys.contains(&("LMSTUDIO_API_KEY".into(), "pdt_x".into())));
        assert!(keys.contains(&("OPENAI_API_KEY".into(), "sk-1".into())));
        let mut own = saved_door(SITE, "m");
        own.door = false;
        assert_eq!(super::door_env_token(&own, &store), None);
    }

    #[test]
    fn saving_the_same_site_again_never_revokes_the_token_it_keeps() {
        let a = saved_door(SITE, "m");
        // Re-saved with no new sign-in: kept, slot untouched, nothing signed out.
        assert_eq!(
            super::plan_door_save(&a, Some("pdt_old".into()), &a, None),
            super::DoorSavePlan { store_token: None, clear_slot: false, sign_out: None }
        );
        // A fresh sign-in replaces it: the old one is ended, the new one is kept.
        assert_eq!(
            super::plan_door_save(&a, Some("pdt_old".into()), &a, Some("pdt_new".into())),
            super::DoorSavePlan { store_token: Some("pdt_new".into()), clear_slot: false, sign_out: Some("pdt_old".into()) }
        );
        // The same token parked again is never revoked.
        assert_eq!(super::plan_door_save(&a, Some("pdt_x".into()), &a, Some("pdt_x".into())).sign_out, None);
        // Another door, or leaving doors: the old one is ended and its slot emptied.
        let other = saved_door(B, "m");
        assert_eq!(
            super::plan_door_save(&a, Some("pdt_old".into()), &other, None),
            super::DoorSavePlan { store_token: None, clear_slot: true, sign_out: Some("pdt_old".into()) }
        );
        let mut own = saved_door(SITE, "m");
        own.door = false;
        assert_eq!(super::plan_door_save(&a, Some("pdt_old".into()), &own, None).sign_out.as_deref(), Some("pdt_old"));
    }

    #[test]
    fn a_sign_in_parked_for_another_address_is_taken_for_revoking_when_a_save_keeps_none() {
        let store = MemoryCredentialStore::default();
        store.put(super::DOOR_LINK_KEY, &format!("{SITE} pdt_parked"));
        // Saving door B: nothing parked for B, so no token is stored for it...
        assert_eq!(super::parked_door_token(&store, B), None);
        // ...and what is still parked for the old address is handed back to be signed out, once.
        assert_eq!(super::take_bound(&store, super::DOOR_LINK_KEY), Some((SITE.to_string(), "pdt_parked".to_string())));
        assert_eq!(super::take_bound(&store, super::DOOR_LINK_KEY), None);
    }

    #[test]
    fn a_failed_first_run_boot_forgets_its_website_sign_in() {
        let store = std::sync::Arc::new(MemoryCredentialStore::default());
        slot(&store, SITE, "pdt_new");
        store.put(super::DOOR_LINK_KEY, &format!("{SITE} pdt_parked"));
        let mut cfg = saved_door(SITE, "m");
        cfg.confirmed = false;
        drop(PendingInferenceRollback::at_path_with_store(&cfg, std::env::temp_dir().join("pending-door-rollback.json"), store.clone()));
        assert_eq!(super::saved_door_token(store.as_ref(), &cfg), None);
        assert_eq!(super::parked_door_token(store.as_ref(), SITE), None);
    }

    #[test]
    fn a_confirmed_first_run_keeps_its_website_sign_in() {
        let store = std::sync::Arc::new(MemoryCredentialStore::default());
        slot(&store, SITE, "pdt_new");
        let mut cfg = saved_door(SITE, "m");
        cfg.confirmed = false;
        let path = std::env::temp_dir().join("pending-door-confirm.json");
        let mut guard = PendingInferenceRollback::at_path_with_store(&cfg, path.clone(), store.clone());
        guard.confirm(&mut cfg).unwrap();
        drop(guard);
        let _ = std::fs::remove_file(path);
        assert_eq!(super::saved_door_token(store.as_ref(), &cfg).as_deref(), Some("pdt_new"));
    }

    #[test]
    fn discarding_the_setup_forgets_every_website_sign_in() {
        let store = MemoryCredentialStore::default();
        slot(&store, SITE, "pdt_a");
        store.put(super::DOOR_LINK_KEY, &format!("{B} pdt_b"));
        let path = std::env::temp_dir().join("discard-door.json");
        super::discard_pending_inference_setup_at(&path, &store).unwrap();
        assert_eq!(super::saved_door_token(&store, &saved_door(SITE, "m")), None);
        assert_eq!(super::parked_door_token(&store, B), None);
    }

    #[test]
    fn door_model_says_why_in_plain_words() {
        for (status, word) in [(401, "Tailscale"), (403, "list"), (503, "off"), (404, "Pronis"), (500, "error")] {
            let err = super::door_model_from(status, "", false).unwrap_err();
            assert!(err.contains(word), "{status}: {err}");
        }
        assert!(super::door_model_from(200, "<html>", false).unwrap_err().contains("not like a Pronis"));
        assert!(super::door_model_from(200, r#"{"data":[]}"#, false).unwrap_err().contains("no model"));
        assert!(super::door_model_from(200, r#"{"data":[{"id":" "}]}"#, false).is_err());
    }

    #[test]
    fn this_test_build_is_not_a_guest_build() {
        // Default = upstream: no setting at compile time, no guest mode.
        assert!(super::build_guest_profile().is_none());
        assert!(super::guest_door().is_none());
    }

    #[test]
    fn guest_inference_is_the_custom_engine_at_the_door_with_no_download() {
        let cfg = guest_inference_config(&profile());
        assert!(cfg.confirmed);
        let plan = boot_plan(&cfg, 16.0, false);
        assert!(!plan.launch_ollama);
        assert!(plan.model_to_pull.is_none());
        assert_eq!(
            plan.engine_host,
            Some(("lmstudio".to_string(), DOOR.to_string()))
        );
        assert!(plan.serve_args.contains(&"some-model".to_string()));
    }

    #[test]
    fn engine_config_dir_follows_the_engines_precedence() {
        // A desktop that sets XDG_DATA_HOME (Omarchy) made the engine read
        // ~/.local/share/openjarvis/config.toml while the app wrote the door
        // host into ~/.openjarvis: the guest engine never found the door.
        let p = std::path::PathBuf::from;
        assert_eq!(crate::engine_config_dir(Some("/oj"), Some("/xdg"), "/h"), p("/oj"));
        assert_eq!(crate::engine_config_dir(None, Some("/xdg"), "/h"), p("/xdg/openjarvis"));
        assert_eq!(crate::engine_config_dir(Some(""), Some(""), "/h"), p("/h/.openjarvis"));
        assert_eq!(crate::engine_config_dir(None, None, "/h"), p("/h/.openjarvis"));
    }

    fn own_tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!(
            "oj-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn app_engine_home_is_the_apps_own_data_dir_per_os() {
        let p = std::path::PathBuf::from;
        let id = "com.openjarvis.desktop";
        assert_eq!(
            crate::app_engine_home_for("linux", Some("/xdg"), None, "/h"),
            p("/xdg").join(id).join("engine")
        );
        assert_eq!(
            crate::app_engine_home_for("linux", Some(""), None, "/h"),
            p("/h/.local/share").join(id).join("engine")
        );
        assert_eq!(
            crate::app_engine_home_for("macos", Some("/xdg"), None, "/h"),
            p("/h/Library/Application Support").join(id).join("engine")
        );
        assert_eq!(
            crate::app_engine_home_for("windows", None, Some("C:\\U\\AppData\\Roaming"), "C:\\U"),
            p("C:\\U\\AppData\\Roaming").join(id).join("engine")
        );
        // Never the machine's own engine home.
        assert_ne!(
            crate::app_engine_home_for("linux", None, None, "/h"),
            p("/h/.openjarvis")
        );
    }

    #[test]
    fn port_decision_follows_our_own_engine_else_8000_else_a_free_port() {
        let live = r#"{"pid": 42, "port": 8123}"#;
        let alive = |pid: u32| pid == 42;
        let dead = |_: u32| false;
        // Our earlier engine is still running: its port, even when 8000 is free.
        assert_eq!(crate::decide_port(Some(live), alive, true, || 9999), 8123);
        // Dead pid, junk or no file: 8000 when it binds.
        assert_eq!(crate::decide_port(Some(live), dead, true, || 9999), 8000);
        assert_eq!(crate::decide_port(Some("{nope"), alive, true, || 9999), 8000);
        assert_eq!(crate::decide_port(None, alive, true, || 9999), 8000);
        // 8000 is foreign: a free port instead.
        assert_eq!(crate::decide_port(None, alive, false, || 9999), 9999);
        assert_eq!(crate::decide_port(Some(live), dead, false, || 9999), 9999);
        // Port 0 in the file is no port.
        let zero = r#"{"pid": 42, "port": 0}"#;
        assert_eq!(crate::decide_port(Some(zero), alive, true, || 9999), 8000);
    }

    #[test]
    fn only_a_jarvis_serve_command_line_is_our_engine() {
        assert!(crate::is_engine_cmdline("/home/u/.local/bin/uv run --no-sources jarvis serve --port 8123"));
        assert!(!crate::is_engine_cmdline("/usr/bin/firefox --new-window"));
        assert!(!crate::is_engine_cmdline("python -m jarvis"));
        assert!(!crate::is_engine_cmdline(""));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_pid_running_something_else_is_not_our_engine() {
        // This test process is alive but is not `jarvis serve`: a recycled pid must read as gone.
        assert!(!crate::engine_pid_alive(std::process::id()));
        assert!(!crate::engine_pid_alive(u32::MAX));
    }

    #[test]
    fn a_macos_ps_line_matches_the_engine_home_with_its_space() {
        let want = "OPENJARVIS_HOME=/Users/x/Library/Application Support/com.openjarvis.desktop/engine";
        let line = format!("/u/uv run jarvis serve --port 8123 PATH=/bin {want} HOME=/Users/x\n");
        assert!(crate::has_env_word(&line, want));
        assert!(crate::has_env_word(&format!("uv run jarvis serve {want}"), want));
        assert!(!crate::has_env_word(&format!("uv run jarvis serve {want}2 HOME=/x"), want));
        assert!(!crate::has_env_word("uv run jarvis serve OPENJARVIS_HOME=/Users/x/.openjarvis", want));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn a_jarvis_serve_is_ours_only_with_this_apps_engine_home() {
        let home = std::path::Path::new("/tmp/app-home-test/engine");
        let spawn = |h: &str| {
            std::process::Command::new("sh")
                .args(["-c", "sleep 5; true", "jarvis", "serve"])
                .env("OPENJARVIS_HOME", h)
                .spawn()
                .unwrap()
        };
        let mut ours = spawn("/tmp/app-home-test/engine");
        let mut theirs = spawn("/home/someone/.openjarvis");
        std::thread::sleep(std::time::Duration::from_millis(100));
        assert!(crate::engine_pid_alive_in(ours.id(), home));
        assert!(!crate::engine_pid_alive_in(theirs.id(), home));
        let _ = ours.kill();
        let _ = theirs.kill();
        let _ = ours.wait();
        let _ = theirs.wait();
    }

    #[test]
    fn the_engine_record_is_written_atomically_and_round_trips() {
        let dir = own_tmp("engine-state");
        let path = dir.join("desktop-engine.json");
        crate::write_engine_state_at(&path, 42, 8123).unwrap();
        crate::write_engine_state_at(&path, 43, 8124).unwrap();
        let text = std::fs::read_to_string(&path).unwrap();
        assert_eq!(crate::decide_port(Some(&text), |p| p == 43, true, || 1), 8124);
        assert_eq!(crate::decide_port(Some(&text), |p| p == 42, true, || 1), 8000);
        let names: Vec<_> = std::fs::read_dir(&dir).unwrap().map(|e| e.unwrap().file_name()).collect();
        assert_eq!(names.len(), 1, "no temp file left: {names:?}");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn legacy_inference_json_is_copied_once_and_nothing_else() {
        let root = own_tmp("migrate");
        let (old, new) = (root.join("old"), root.join("new"));
        std::fs::create_dir_all(&old).unwrap();
        std::fs::write(old.join("inference.json"), "{\"kind\":\"ollama\",\"model\":\"m\"}").unwrap();
        for private in ["memory.db", "knowledge.db", "config.toml", "cloud-keys.env"] {
            std::fs::write(old.join(private), "owner private").unwrap();
        }
        assert!(crate::migrate_legacy_inference_at(&old, &new).unwrap());
        assert_eq!(
            std::fs::read_to_string(new.join("inference.json")).unwrap(),
            "{\"kind\":\"ollama\",\"model\":\"m\"}"
        );
        let mut names: Vec<_> = std::fs::read_dir(&new)
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .collect();
        names.sort();
        assert_eq!(names, vec!["inference.json"]);
        assert!(old.join("inference.json").exists(), "the old file stays");
        // A later choice in the new home is never overwritten.
        std::fs::write(new.join("inference.json"), "{\"kind\":\"custom\"}").unwrap();
        assert!(!crate::migrate_legacy_inference_at(&old, &new).unwrap());
        assert_eq!(
            std::fs::read_to_string(new.join("inference.json")).unwrap(),
            "{\"kind\":\"custom\"}"
        );
        // Nothing old: nothing happens.
        let empty = root.join("none");
        let fresh = root.join("fresh");
        assert!(!crate::migrate_legacy_inference_at(&empty, &fresh).unwrap());
        assert!(!fresh.exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn migrating_a_door_source_writes_the_guest_tools_into_the_new_home() {
        let root = own_tmp("migrate-door");
        let (old, new) = (root.join("old"), root.join("new"));
        std::fs::create_dir_all(&old).unwrap();
        let door = format!(
            "{{\"kind\":\"custom\",\"host\":\"{DOOR}\",\"model\":\"some-model\",\"door\":true}}"
        );
        std::fs::write(old.join("inference.json"), door).unwrap();
        assert!(crate::migrate_legacy_inference_at(&old, &new).unwrap());
        let toml = std::fs::read_to_string(new.join("config.toml")).unwrap();
        assert!(toml.contains("[tools"), "{toml}");
        assert!(!old.join("config.toml").exists());
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn leaving_a_door_takes_out_what_names_it_and_keeps_the_rest() {
        let other = "https://other.example:1";
        let mine = serde_json::json!({"name": "mine", "url": "http://127.0.0.1:9/mcp"});
        let start = guest_tools_config("", &profile()).unwrap();
        // The person added a server of their own beside the door's pages.
        let mut doc: toml_edit::DocumentMut = start.parse().unwrap();
        let servers: serde_json::Value = serde_json::from_str(doc["tools"]["mcp"]["servers"].as_str().unwrap()).unwrap();
        let mut list = servers.as_array().unwrap().clone();
        assert!(!list.is_empty());
        list.push(mine.clone());
        doc["tools"]["mcp"]["servers"] = toml_edit::value(serde_json::Value::Array(list).to_string());
        let out = super::leave_door_config(&doc.to_string(), DOOR).unwrap();
        assert!(!out.contains(DOOR.trim_end_matches('/')), "the door is still named:\n{out}");
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert!(doc["tools"]["web_search"].get("searxng_url").is_none());
        assert!(doc["tools"]["web_search"].get("engine").is_none());
        assert!(doc["speech"].get("api_base").is_none());
        assert!(doc["speech"].get("backend").is_none());
        assert!(doc["deep_research"].get("tool").is_none());
        let kept: serde_json::Value = serde_json::from_str(doc["tools"]["mcp"]["servers"].as_str().unwrap()).unwrap();
        assert_eq!(kept, serde_json::json!([mine]));
        // Unrelated keys the door wrote stay (the tool list, the speech model).
        assert!(doc["tools"].get("enabled").is_some());
        assert_eq!(doc["speech"]["model"].as_str(), Some("small"));
        // Another door's values, or a key the person changed, are left alone.
        assert_eq!(super::leave_door_config(&start, other).unwrap(), start);
    }

    #[test]
    fn guest_tools_config_names_the_short_list_and_the_door_search() {
        let out = guest_tools_config("", &profile()).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, super::GUEST_TOOLS);
        // No [tools] core: every tool goes in full (9j eval, deferral picked worse).
        assert!(doc["tools"].get("core").is_none());
        for name in [
            "think",
            "compare_documents",
            "calculator",
            "web_search",
            "gmail_move",
            "gmail_draft",
            "gdrive_search_files",
            "gdrive_get_document",
            "gdrive_list_recent",
            "gdrive_save",
            "gdrive_bin",
            "gdocs_append",
            "gdocs_replace",
            "calendar_get_events_today",
            "calendar_search_events",
            "calendar_next_meeting",
            "calendar_add_event",
            "contacts_find",
            "contacts_get_info",
        ] {
            assert!(enabled.contains(&name), "{name}");
        }
        // Nothing that deletes, trashes or edits is ever offered to staff.
        for name in &enabled {
            for word in ["delete", "trash", "update", "edit", "share"] {
                assert!(!name.contains(word), "{name}");
            }
        }
        assert_eq!(
            doc["tools"]["web_search"]["engine"].as_str(),
            Some("searxng")
        );
        assert_eq!(
            doc["tools"]["web_search"]["searxng_url"].as_str(),
            Some("https://box.example.ts.net:18710/v1")
        );
        assert_eq!(
            doc["tools"]["web_search"]["reading"].as_str(),
            Some("pages")
        );
        // Speech runs on a laptop CPU.
        assert_eq!(doc["speech"]["model"].as_str(), Some("small"));
        assert_eq!(doc["speech"]["compute_type"].as_str(), Some("int8"));
    }

    #[test]
    fn guest_tools_config_turns_the_engines_security_on() {
        let out = guest_tools_config("", &profile()).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(doc["security"]["taint_tracking"].as_bool(), Some(true));
        assert_eq!(doc["security"]["sink_policy_asks"].as_bool(), Some(true));
        // Addresses and phone numbers reach the model; secrets stay redacted.
        assert_eq!(doc["security"]["pii_scanner"].as_bool(), Some(false));
        assert!(doc["security"].get("secret_scanner").is_none());
        // A user's own choice stands.
        let off = "[security]\ntaint_tracking = false\npii_scanner = true\n";
        let kept: toml_edit::DocumentMut =
            guest_tools_config(off, &profile()).unwrap().parse().unwrap();
        assert_eq!(kept["security"]["taint_tracking"].as_bool(), Some(false));
        assert_eq!(kept["security"]["pii_scanner"].as_bool(), Some(true));
        assert_eq!(kept["security"]["sink_policy_asks"].as_bool(), Some(true));
    }

    #[test]
    fn an_install_that_predates_the_security_keys_gets_them_on_launch() {
        let dir = std::env::temp_dir().join(format!(
            "oj-guest-sec-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");
        std::fs::write(&path, "[tools]\nenabled = [\"think\"]\n").unwrap();
        super::ensure_guest_security_at(&path).unwrap();
        let doc: toml_edit::DocumentMut =
            std::fs::read_to_string(&path).unwrap().parse().unwrap();
        assert_eq!(doc["security"]["taint_tracking"].as_bool(), Some(true));
        assert_eq!(doc["security"]["sink_policy_asks"].as_bool(), Some(true));
        assert_eq!(doc["security"]["pii_scanner"].as_bool(), Some(false));
        // Only read_document, compare_documents, remember and document_write are lent; the short list is otherwise kept.
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "read_document", "compare_documents", "remember", "document_write", "video_generate"]);
        assert_eq!(doc["analytics"]["enabled"].as_bool(), Some(false));
    }

    #[test]
    fn guest_tools_config_adds_the_owners_pages_over_mcp() {
        let out = guest_tools_config("", &profile()).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        // The engine filters MCP tools by these exact, unprefixed names.
        assert!(enabled.contains(&"pages_search"));
        assert!(enabled.contains(&"pages_read"));
        // `servers` is one JSON string in the engine's format.
        let servers: serde_json::Value =
            serde_json::from_str(doc["tools"]["mcp"]["servers"].as_str().unwrap()).unwrap();
        let list = servers.as_array().unwrap();
        assert_eq!(list.len(), 1);
        assert_eq!(list[0]["name"], "owner-pages");
        assert_eq!(list[0]["url"], format!("{DOOR}/mcp"));
        assert_eq!(
            list[0]["include_tools"],
            serde_json::json!(["pages_search", "pages_read", "research"])
        );
        // An extended research runs for minutes: longer than the 60 s default.
        assert_eq!(list[0]["timeout"], 1560);
        // The Deep Research switch runs it, extended.
        assert_eq!(doc["deep_research"]["tool"].as_str(), Some("research"));
        assert!(enabled.contains(&"research"));
        // The MCP tools are not secrets-bearing: no token in the entry.
        assert!(list[0].get("token").is_none());
    }

    #[test]
    fn an_install_seeded_before_research_gets_it_once_on_launch() {
        let old = "[tools]\nenabled = [\"think\", \"pages_search\", \"pages_read\"]\n\n[tools.mcp]\nservers = '[{\"name\": \"owner-pages\", \"url\": \"http://door/mcp\", \"include_tools\": [\"pages_search\", \"pages_read\"]}, {\"name\": \"mine\", \"url\": \"http://x\"}]'\n";
        let out = super::guest_research_config(old).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "pages_search", "pages_read", "research"]);
        let servers: serde_json::Value =
            serde_json::from_str(doc["tools"]["mcp"]["servers"].as_str().unwrap()).unwrap();
        assert_eq!(
            servers[0]["include_tools"],
            serde_json::json!(["pages_search", "pages_read", "research"])
        );
        assert_eq!(servers[0]["timeout"], 1560);
        assert_eq!(doc["deep_research"]["tool"].as_str(), Some("research"));
        assert_eq!(
            servers[1],
            serde_json::json!({"name": "mine", "url": "http://x"})
        );
        // Once only: research taken out of `enabled` afterwards stays out.
        let removed = out.replace(", \"research\"]", "]");
        let doc: toml_edit::DocumentMut = removed.parse().unwrap();
        assert_eq!(doc["tools"]["enabled"].as_array().unwrap().len(), 3);
        assert_eq!(super::guest_research_config(&removed).unwrap(), removed);
        // A fresh seed and a config without the owner's server are left alone.
        let fresh = guest_tools_config("", &profile()).unwrap();
        assert_eq!(super::guest_research_config(&fresh).unwrap(), fresh);
        let mine = "[tools.mcp]\nservers = '[{\"name\": \"mine\", \"url\": \"http://x\"}]'\n";
        assert_eq!(super::guest_research_config(mine).unwrap(), mine);
    }

    #[test]
    fn an_install_seeded_before_1_0_5_gets_read_document_and_analytics_off_once() {
        let old = "[tools]\nenabled = [\"think\", \"web_search\"]\n";
        let out = super::guest_v105_config(old).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "web_search", "read_document"]);
        assert_eq!(doc["analytics"]["enabled"].as_bool(), Some(false));
        // Once only: read_document taken out afterwards stays out.
        let removed = out.replace(", \"read_document\"]", "]");
        assert_eq!(super::guest_v105_config(&removed).unwrap(), removed);
        // A fresh seed has both already, and the openjarvis engine reads it off.
        let fresh = guest_tools_config("", &profile()).unwrap();
        assert_eq!(super::guest_v105_config(&fresh).unwrap(), fresh);
        let doc: toml_edit::DocumentMut = fresh.parse().unwrap();
        assert_eq!(doc["analytics"]["enabled"].as_bool(), Some(false));
    }

    #[test]
    fn an_install_seeded_before_1_0_9_gets_compare_documents_once() {
        let old = "[tools]\nenabled = [\"think\", \"read_document\"]\n[analytics]\nenabled = false\n";
        let out = super::guest_v109_config(old).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "read_document", "compare_documents"]);
        assert_eq!(doc["guest"]["compare_documents_lent"].as_bool(), Some(true));
        // Once only: taken out afterwards, it stays out; running again changes nothing.
        let removed = out.replace(", \"compare_documents\"]", "]");
        assert!(!removed.contains("\"compare_documents\""));
        assert_eq!(super::guest_v109_config(&removed).unwrap(), removed);
        assert_eq!(super::guest_v109_config(&out).unwrap(), out);
        // A fresh seed already lists it and carries the marker.
        let fresh = guest_tools_config("", &profile()).unwrap();
        assert!(super::GUEST_TOOLS.contains(&"compare_documents"));
        assert_eq!(super::guest_v109_config(&fresh).unwrap(), fresh);
        // The launch chain applies it to an old install and then leaves it alone.
        let dir = std::env::temp_dir().join(format!("g109-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");
        std::fs::write(&path, old).unwrap();
        super::ensure_guest_security_at(&path).unwrap();
        let first = std::fs::read_to_string(&path).unwrap();
        assert!(first.contains("compare_documents"));
        super::ensure_guest_security_at(&path).unwrap();
        assert_eq!(std::fs::read_to_string(&path).unwrap(), first);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn an_install_seeded_before_documents_gets_the_tool_once() {
        let old = "[tools]\nenabled = [\"think\"]\n[guest]\ncompare_documents_lent = true\nmemory_lent = true\n";
        let out = super::guest_documents_lent_config(old).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "document_write"]);
        assert_eq!(doc["guest"]["documents_lent"].as_bool(), Some(true));
        // Taken out by the person, it stays out.
        let removed = out.replace(", \"document_write\"", "");
        assert_eq!(super::guest_documents_lent_config(&removed).unwrap(), removed);
        // A fresh seed lends it and carries the marker.
        assert!(super::GUEST_TOOLS.contains(&"document_write"));
        let fresh = guest_tools_config("", &profile()).unwrap();
        assert_eq!(super::guest_documents_lent_config(&fresh).unwrap(), fresh);
        // The launch chain applies it to an old install.
        let dir = std::env::temp_dir().join(format!("gdoc-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");
        std::fs::write(&path, old).unwrap();
        super::ensure_guest_security_at(&path).unwrap();
        assert!(std::fs::read_to_string(&path).unwrap().contains("document_write"));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn an_install_seeded_before_videos_gets_the_tool_once() {
        let old = "[tools]\nenabled = [\"think\"]\n[guest]\ndocuments_lent = true\n";
        let out = super::guest_videos_lent_config(old).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "video_generate"]);
        assert_eq!(doc["guest"]["videos_lent"].as_bool(), Some(true));
        // Once only: running again changes nothing.
        assert_eq!(super::guest_videos_lent_config(&out).unwrap(), out);
        // Taken out by the person, it stays out.
        let removed = out.replace(", \"video_generate\"", "");
        assert!(!removed.contains("video_generate\""));
        assert_eq!(super::guest_videos_lent_config(&removed).unwrap(), removed);
        // A fresh seed lends it and carries the marker.
        assert!(super::GUEST_TOOLS.contains(&"video_generate"));
        let fresh = guest_tools_config("", &profile()).unwrap();
        assert!(fresh.contains("video_generate"));
        assert!(fresh.contains("videos_lent = true"));
        assert_eq!(super::guest_videos_lent_config(&fresh).unwrap(), fresh);
        // The launch chain applies it to an old install and then leaves it alone.
        let dir = std::env::temp_dir().join(format!("gvid-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");
        std::fs::write(&path, old).unwrap();
        super::ensure_guest_security_at(&path).unwrap();
        let first = std::fs::read_to_string(&path).unwrap();
        assert!(first.contains("video_generate"));
        super::ensure_guest_security_at(&path).unwrap();
        assert_eq!(std::fs::read_to_string(&path).unwrap(), first);
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn an_install_seeded_before_memory_gets_it_on_once() {
        let old = "[tools]\nenabled = [\"think\"]\n[guest]\ncompare_documents_lent = true\n";
        let out = super::guest_memory_lent_config(old).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        let enabled: Vec<&str> = doc["tools"]["enabled"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap())
            .collect();
        assert_eq!(enabled, ["think", "remember"]);
        assert_eq!(doc["memory"]["enabled"].as_bool(), Some(true));
        assert_eq!(doc["memory"]["extract"].as_bool(), Some(false));
        assert_eq!(doc["guest"]["memory_lent"].as_bool(), Some(true));
        // Once only: the person's switch to off stays off on every later launch.
        let off = super::guest_memory_switch_config(&out, false).unwrap();
        assert!(off.contains("enabled = false"));
        assert_eq!(super::guest_memory_lent_config(&off).unwrap(), off);
        // A fresh seed already has it on and carries the marker.
        let fresh = guest_tools_config("", &profile()).unwrap();
        assert!(super::GUEST_TOOLS.contains(&"remember"));
        let seeded: toml_edit::DocumentMut = fresh.parse().unwrap();
        assert_eq!(seeded["memory"]["enabled"].as_bool(), Some(true));
        assert_eq!(seeded["memory"]["extract"].as_bool(), Some(false));
        assert_eq!(super::guest_memory_lent_config(&fresh).unwrap(), fresh);
        // The launch chain applies it to an old install.
        let dir = std::env::temp_dir().join(format!("gmem-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.toml");
        std::fs::write(&path, old).unwrap();
        super::ensure_guest_security_at(&path).unwrap();
        assert!(std::fs::read_to_string(&path).unwrap().contains("memory_lent = true"));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_memory_switch_writes_the_one_engine_key_both_ways() {
        let on = super::guest_memory_switch_config("[memory]\nenabled = false\n", true).unwrap();
        let doc: toml_edit::DocumentMut = on.parse().unwrap();
        assert_eq!(doc["memory"]["enabled"].as_bool(), Some(true));
        let off = super::guest_memory_switch_config(&on, false).unwrap();
        let doc: toml_edit::DocumentMut = off.parse().unwrap();
        assert_eq!(doc["memory"]["enabled"].as_bool(), Some(false));
        assert_eq!(super::guest_memory_enabled(&off), false);
        assert_eq!(super::guest_memory_enabled(&on), true);
        assert_eq!(super::guest_memory_enabled(""), false);
    }

    #[test]
    fn transcribe_options_read_what_the_page_sends() {
        // As `asciiJson` in api.ts writes it: unset keys absent, non-ASCII escaped.
        let json = r#"{"hotwords":"Zo\u00e9","apiKey":"k"}"#;
        let options: super::TranscribeOptions = serde_json::from_str(json).unwrap();
        assert_eq!(options.hotwords.as_deref(), Some("Zo\u{e9}"));
        assert_eq!(options.api_key.as_deref(), Some("k"));
        assert!(options.language.is_none());
    }

    #[test]
    fn audio_mime_prefers_the_reported_type_then_the_extension() {
        assert_eq!(audio_mime("audio/ogg", "x.mp3"), "audio/ogg");
        for (name, mime) in [
            ("Meeting.MP3", "audio/mpeg"),
            ("a.m4a", "audio/mp4"),
            ("a.wav", "audio/wav"),
            ("a.ogg", "audio/ogg"),
            ("a.webm", "audio/webm"),
            ("noext", "audio/webm"),
        ] {
            assert_eq!(audio_mime("", name), mime, "{name}");
            assert_eq!(audio_mime("  ", name), mime, "{name}");
        }
    }

    #[test]
    fn a_transcription_may_run_for_at_least_two_hours() {
        assert!(TRANSCRIBE_TIMEOUT >= std::time::Duration::from_secs(2 * 60 * 60));
    }

    #[test]
    fn guest_tools_config_keeps_a_users_own_mcp_servers_and_speech() {
        let edited = "[tools.mcp]\nservers = '[{\"name\": \"mine\", \"url\": \"http://x\"}]'\n\n[speech]\nmodel = \"large-v3\"\n";
        let out = guest_tools_config(edited, &profile()).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert!(doc["tools"]["mcp"]["servers"]
            .as_str()
            .unwrap()
            .contains("\"mine\""));
        assert!(!out.contains("owner-pages"));
        assert_eq!(doc["speech"]["model"].as_str(), Some("large-v3"));
        // The key the user did not set is still filled in.
        assert_eq!(doc["speech"]["compute_type"].as_str(), Some("int8"));
    }

    #[test]
    fn guest_tools_config_twice_changes_nothing_and_keeps_other_content() {
        let existing = "[intelligence]\ndefault_model = \"keep-me\"\n";
        let once = guest_tools_config(existing, &profile()).unwrap();
        let twice = guest_tools_config(&once, &profile()).unwrap();
        assert_eq!(once, twice);
        assert_eq!(once.matches("[tools]").count(), 1);
        assert_eq!(once.matches("[tools.web_search]").count(), 1);
        assert!(once.contains("default_model = \"keep-me\""));
    }

    #[test]
    fn guest_tools_config_leaves_a_users_edit_alone() {
        let edited = "[tools]\nenabled = [\"think\"]\n\n[tools.web_search]\nengine = \"duckduckgo\"\nsearxng_url = \"http://mine\"\nreading = \"snippets\"\n";
        let out = guest_tools_config(edited, &profile()).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(doc["tools"]["enabled"].as_array().unwrap().len(), 1);
        assert_eq!(
            doc["tools"]["web_search"]["engine"].as_str(),
            Some("duckduckgo")
        );
        assert_eq!(
            doc["tools"]["web_search"]["searxng_url"].as_str(),
            Some("http://mine")
        );
        assert_eq!(
            doc["tools"]["web_search"]["reading"].as_str(),
            Some("snippets")
        );
        // A key the user did not set is still filled in.
        let partial = "[tools.web_search]\nengine = \"duckduckgo\"\n";
        let out = guest_tools_config(partial, &profile()).unwrap();
        let doc: toml_edit::DocumentMut = out.parse().unwrap();
        assert_eq!(
            doc["tools"]["web_search"]["searxng_url"].as_str(),
            Some("https://box.example.ts.net:18710/v1")
        );
    }

    #[test]
    fn upsert_toml_value_refuses_a_path_through_a_non_table() {
        let err =
            upsert_toml_value("tools = 3\n", &["tools", "enabled"], "x".into(), false).unwrap_err();
        assert!(err.contains("not a table"), "{err}");
    }

    #[test]
    fn seeding_writes_both_files_and_a_boot_then_finds_the_door() {
        let root = std::env::temp_dir().join(format!(
            "oj-guest-seed-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let config = root.join(".openjarvis").join("config.toml");
        let inference = root.join(".openjarvis").join("inference.json");
        let cfg = seed_guest_profile_at(&profile(), &config, &inference).unwrap();
        assert!(cfg.confirmed);
        let saved =
            parse_configured_inference_config(&std::fs::read_to_string(&inference).unwrap())
                .unwrap();
        assert_eq!(saved.host.as_deref(), Some(DOOR));
        assert_eq!(saved.model.as_deref(), Some("some-model"));
        assert_eq!(saved.engine.as_deref(), Some("lmstudio"));
        // The boot's own host write lands in the same file without a second table.
        let after_boot =
            upsert_engine_host(&std::fs::read_to_string(&config).unwrap(), "lmstudio", DOOR)
                .unwrap();
        let doc: toml_edit::DocumentMut = after_boot.parse().unwrap();
        assert_eq!(doc["engine"]["lmstudio"]["host"].as_str(), Some(DOOR));
        assert!(doc["tools"]["enabled"].is_array());
        // Seeding again (a reset, then a start) does not duplicate a table.
        seed_guest_profile_at(&profile(), &config, &inference).unwrap();
        let again = std::fs::read_to_string(&config).unwrap();
        assert_eq!(again.matches("[tools]").count(), 1);
        assert_eq!(again.matches("[tools.web_search]").count(), 1);
        let _ = std::fs::remove_dir_all(&root);
    }

    // -----------------------------------------------------------------
    // #455 — AppImage subprocess env-strip helper
    // -----------------------------------------------------------------
    //
    // `prepare_subprocess_for_appimage` strips LD_LIBRARY_PATH (and the
    // related AppImage runtime variables) from a child `Command` ONLY
    // when the parent process is itself running inside an AppImage —
    // detected by the presence of the `APPIMAGE` env variable that the
    // AppImage runtime sets to the original .AppImage path. We can't
    // observe the env_remove calls directly through tokio's Command
    // API (it doesn't expose its env map publicly), so these tests
    // exercise the documented contract on each platform:
    //
    //   * on macOS / Windows: the function is a no-op regardless of env.
    //   * on Linux without $APPIMAGE: also a no-op.
    //   * on Linux with $APPIMAGE: it doesn't panic, doesn't return an
    //     error, and the calling code that follows succeeds. The
    //     observable behaviour test is the integration repro on a real
    //     AppImage build (covered in PR test plan).
    //
    // The Mutex serialises any test that touches the process-wide
    // `APPIMAGE` env var so cargo test's parallel runner can't race two
    // tests setting and unsetting it concurrently. `static Mutex` works
    // on a const path since Rust 1.63 (and Tauri's MSRV is well above).

    static APPIMAGE_ENV_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

    // Pick a binary that exists on every test target so the test body is
    // doing something other than constructing an obviously-broken command
    // path on Windows.
    #[cfg(target_os = "windows")]
    const HARMLESS_BIN: &str = "cmd";
    #[cfg(not(target_os = "windows"))]
    const HARMLESS_BIN: &str = "/bin/true";

    #[test]
    fn prepare_subprocess_for_appimage_no_appimage_is_safe() {
        let _guard = APPIMAGE_ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let prev = std::env::var_os("APPIMAGE");
        // SAFETY: APPIMAGE_ENV_LOCK serialises every test that touches
        // this env var, so the mutation is single-threaded for the
        // duration of the lock. The 2024-edition env mutation rules
        // require the `unsafe` block but the guard makes it sound.
        unsafe {
            std::env::remove_var("APPIMAGE");
        }
        let mut cmd = tokio::process::Command::new(HARMLESS_BIN);
        super::prepare_subprocess_for_appimage(&mut cmd);
        if let Some(v) = prev {
            unsafe {
                std::env::set_var("APPIMAGE", v);
            }
        }
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn prepare_subprocess_for_appimage_with_appimage_set_is_safe() {
        let _guard = APPIMAGE_ENV_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let prev = std::env::var_os("APPIMAGE");
        unsafe {
            std::env::set_var("APPIMAGE", "/tmp/test.AppImage");
        }
        let mut cmd = tokio::process::Command::new(HARMLESS_BIN);
        super::prepare_subprocess_for_appimage(&mut cmd);
        let removed: Vec<_> = cmd
            .as_std()
            .get_envs()
            .filter(|(_, v)| v.is_none())
            .map(|(k, _)| k.to_string_lossy().into_owned())
            .collect();
        for var in ["PYTHONHOME", "PYTHONPATH", "LD_LIBRARY_PATH"] {
            assert!(removed.iter().any(|k| k == var), "{var} not stripped");
        }
        unsafe {
            if let Some(v) = prev {
                std::env::set_var("APPIMAGE", v);
            } else {
                std::env::remove_var("APPIMAGE");
            }
        }
    }
}
