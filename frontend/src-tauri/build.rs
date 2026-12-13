#[path = "src/google_client.rs"]
mod google_client;

fn main() {
    // Gmail sign-in for guest builds: embed the owner's OAuth client when its file
    // exists. The values go to rustc through cargo's env channel, never printed.
    println!("cargo:rerun-if-env-changed=OPENJARVIS_GOOGLE_CLIENT_FILE");
    let path = std::env::var("OPENJARVIS_GOOGLE_CLIENT_FILE")
        .ok()
        .map(std::path::PathBuf::from)
        .or_else(|| google_client::default_path(std::env::var("HOME").ok().as_deref()));
    if let Some(path) = path {
        println!("cargo:rerun-if-changed={}", path.display());
        if let Some((id, secret)) = google_client::read_client(&path) {
            println!("cargo:rustc-env=OPENJARVIS_GOOGLE_CLIENT_ID={id}");
            println!("cargo:rustc-env=OPENJARVIS_GOOGLE_CLIENT_SECRET={secret}");
        }
    }
    // The engine repo's read token, from a file so it never sits on a command line
    // or in the caller's environment. An exported OPENJARVIS_ENGINE_TOKEN still wins.
    println!("cargo:rerun-if-env-changed=OPENJARVIS_ENGINE_TOKEN");
    println!("cargo:rerun-if-env-changed=OPENJARVIS_ENGINE_TOKEN_FILE");
    if std::env::var_os("OPENJARVIS_ENGINE_TOKEN").is_none() {
        let path = std::env::var("OPENJARVIS_ENGINE_TOKEN_FILE")
            .ok()
            .map(std::path::PathBuf::from)
            .or_else(|| {
                let home = std::env::var("HOME").ok()?;
                Some(std::path::Path::new(&home).join(".config/pronis/engine-read-token"))
            });
        if let Some(path) = path {
            println!("cargo:rerun-if-changed={}", path.display());
            if let Ok(raw) = std::fs::read_to_string(&path) {
                let token = raw.trim();
                if !token.is_empty() {
                    println!("cargo:rustc-env=OPENJARVIS_ENGINE_TOKEN={token}");
                }
            }
        }
    }
    tauri_build::build();
}
