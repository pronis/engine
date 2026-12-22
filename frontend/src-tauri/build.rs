#[path = "src/google_client.rs"]
mod google_client;

// Only Git transport addresses with no userinfo (other than the literal SSH
// account `git`) and no query or fragment are safe to compile into the app.
fn credential_free_repo(repo: &str) -> bool {
    if repo.is_empty() {
        return true;
    }
    if repo.contains(['?', '#', '%', '\\'])
        || repo.chars().any(|c| c.is_whitespace() || c.is_control())
    {
        return false;
    }
    if let Some((scheme, address)) = repo.split_once("://") {
        let address = match scheme {
            "http" | "https" => address,
            "ssh" => address.strip_prefix("git@").unwrap_or(address),
            _ => return false,
        };
        return address.split_once('/').is_some_and(|(host, path)| {
            valid_host(host) && !path.trim_matches('/').is_empty() && !path.contains('@')
        });
    }
    repo.strip_prefix("git@")
        .and_then(|address| address.split_once(':'))
        .is_some_and(|(host, path)| {
            valid_host(host) && !path.trim_matches('/').is_empty() && !path.contains('@')
        })
}

fn valid_host(host: &str) -> bool {
    let tail = if let Some(ipv6) = host.strip_prefix('[') {
        let Some((ip, tail)) = ipv6.split_once(']') else {
            return false;
        };
        if ip.parse::<std::net::Ipv6Addr>().is_err() {
            return false;
        }
        tail
    } else {
        let end = host.find(':').unwrap_or(host.len());
        let name = &host[..end];
        if name.is_empty()
            || !name
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-'))
        {
            return false;
        }
        &host[end..]
    };
    tail.is_empty()
        || tail
            .strip_prefix(':')
            .is_some_and(|p| p.parse::<u16>().is_ok())
}

fn main() {
    println!("cargo:rerun-if-env-changed=OPENJARVIS_ENGINE_REPO");
    match std::env::var("OPENJARVIS_ENGINE_REPO") {
        Ok(repo) if credential_free_repo(&repo) => (),
        Err(std::env::VarError::NotPresent) => (),
        _ => panic!(
            "OPENJARVIS_ENGINE_REPO must be a credential-free HTTP(S) or SSH clone URL \
             without encoded characters, a query, or a fragment. Configure Git credentials at runtime."
        ),
    }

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
