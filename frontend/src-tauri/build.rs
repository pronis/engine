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
    tauri_build::build();
}
