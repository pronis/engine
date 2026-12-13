//! Reads Google's "Desktop app" client download at build time. Shared by
//! `build.rs` (which embeds the values) and, under test, the lib.

use std::path::{Path, PathBuf};

/// Where the owner saves the download; `OPENJARVIS_GOOGLE_CLIENT_FILE` overrides it.
pub fn default_path(home: Option<&str>) -> Option<PathBuf> {
    Some(Path::new(home?).join(".config/pronis/google-client.json"))
}

/// `{"installed":{"client_id":..,"client_secret":..}}` (a "web" block is accepted too).
/// None for a missing, unreadable or incomplete file: Gmail then stays unconfigured.
pub fn read_client(path: &Path) -> Option<(String, String)> {
    let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(path).ok()?).ok()?;
    let block = v.get("installed").or_else(|| v.get("web"))?;
    let get = |k: &str| block.get(k)?.as_str().filter(|s| !s.is_empty()).map(String::from);
    Some((get("client_id")?, get("client_secret")?))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_dir(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("gclient-{tag}-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn reads_desktop_client_file() {
        let d = temp_dir("ok");
        let f = d.join("google-client.json");
        std::fs::write(&f, r#"{"installed":{"client_id":"id-1","client_secret":"sec-1","x":1}}"#)
            .unwrap();
        assert_eq!(read_client(&f), Some(("id-1".into(), "sec-1".into())));
        std::fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn missing_or_incomplete_file_is_none() {
        let d = temp_dir("bad");
        assert_eq!(read_client(&d.join("absent.json")), None);
        let f = d.join("half.json");
        std::fs::write(&f, r#"{"installed":{"client_id":"id-1","client_secret":""}}"#).unwrap();
        assert_eq!(read_client(&f), None);
        std::fs::write(&f, "not json").unwrap();
        assert_eq!(read_client(&f), None);
        std::fs::remove_dir_all(d).unwrap();
    }

    #[test]
    fn default_path_needs_home() {
        assert_eq!(default_path(None), None);
        assert!(default_path(Some("/h")).unwrap().ends_with(".config/pronis/google-client.json"));
    }
}
