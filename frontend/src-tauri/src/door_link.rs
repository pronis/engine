//! Signing the desktop app in to a friend's Pronis website (decision D.212): the system browser
//! opens the site's `/app/link`, the person signs in with Google and presses Allow, the browser
//! lands on a one-shot listener on 127.0.0.1, and the code it carries is exchanged (PKCE, S256)
//! for a device token at `/app/token`. Pure helpers are separate so tests drive each piece; the
//! browser is injected so no test opens one.

use base64::Engine as _;
use rand::RngCore;
use sha2::{Digest, Sha256};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

/// How long the person has to finish in the browser.
pub const WAIT: Duration = Duration::from_secs(300);
/// What the site's `/app/link` shows the person; never a hostname.
pub fn device_name() -> &'static str {
    if cfg!(windows) {
        "Pronis on Windows"
    } else if cfg!(target_os = "macos") {
        "Pronis on Mac"
    } else {
        "Pronis on Linux"
    }
}

/// The flag of the sign-in now waiting, if any: each `link` makes its own, so a Cancel pressed
/// for an earlier one can never end the next.
static CURRENT: Mutex<Option<Arc<AtomicBool>>> = Mutex::new(None);

/// Stop the `link` that waits for the browser (the Cancel button).
pub fn cancel() {
    if let Some(flag) = CURRENT.lock().unwrap().as_ref() {
        flag.store(true, Ordering::SeqCst);
    }
}

/// What a friend's site hands out: device tokens start with this.
pub const TOKEN_PREFIX: &str = "pdt_";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Linked {
    pub token: String,
    pub login: String,
    pub device: String,
}

fn b64url(bytes: &[u8]) -> String {
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(bytes)
}

/// 32 random bytes as base64url: 43 characters, the shortest verifier the site accepts.
pub fn random_token() -> String {
    let mut bytes = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    b64url(&bytes)
}

/// `base64url(SHA-256(verifier))`, RFC 7636 S256.
pub fn challenge_for(verifier: &str) -> String {
    b64url(&Sha256::digest(verifier.as_bytes()))
}

fn percent_encode(s: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
            out.push(b as char);
        } else {
            out.push_str(&format!("%{b:02X}"));
        }
    }
    out
}

pub fn percent_decode(s: &str) -> String {
    let bytes = s.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        let hex = |c: u8| (c as char).to_digit(16).map(|d| d as u8);
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            if let (Some(h), Some(l)) = (hex(bytes[i + 1]), hex(bytes[i + 2])) {
                out.push(h * 16 + l);
                i += 3;
                continue;
            }
        }
        out.push(if bytes[i] == b'+' { b' ' } else { bytes[i] });
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

/// The page the system browser opens. `site` is a bare `https://host` base.
pub fn link_url(site: &str, challenge: &str, redirect: &str, state: &str, device: &str) -> String {
    format!(
        "{site}/app/link?challenge={}&method=S256&redirect={}&state={}&device={}",
        percent_encode(challenge),
        percent_encode(redirect),
        percent_encode(state),
        percent_encode(device)
    )
}

/// A tailnet or local door: a `*.ts.net` host, `localhost`, a private, loopback, link-local,
/// 100.64.0.0/10 or 0.0.0.0/8 address, an IPv6 literal, or any explicit port other than 443 (the
/// door's own :18710). A friend's website has none of these, so it is the one the browser sign-in
/// is for. Agrees with `isSiteDoor` in `door.ts`; both read `frontend/src/lib/doorCases.json`.
pub fn is_tailnet_door(host: &str) -> bool {
    let rest = host.split_once("://").map_or(host, |(_, r)| r);
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    // Credentials before the `@` are not part of the host.
    let authority = authority.rsplit_once('@').map_or(authority, |(_, a)| a);
    if authority.starts_with('[') {
        return true; // an IPv6 literal is never a public website's address
    }
    let (name, port) = match authority.rsplit_once(':') {
        Some((h, p)) => (h, Some(p)),
        None => (authority, None),
    };
    if port.is_some_and(|p| !p.is_empty() && p != "443") {
        return true;
    }
    let name = name.to_ascii_lowercase();
    let own_network = match name.parse::<std::net::Ipv4Addr>() {
        // 100.64.0.0/10 is Tailscale's CGNAT range.
        Ok(ip) => {
            let o = ip.octets();
            ip.is_private() || ip.is_loopback() || ip.is_link_local() || o[0] == 0 || (o[0] == 100 && (64..128).contains(&o[1]))
        }
        Err(_) => name == "localhost" || name.ends_with(".localhost"),
    };
    name == "ts.net" || name.ends_with(".ts.net") || own_network
}

#[derive(Debug, PartialEq, Eq)]
pub enum Callback {
    Code(String),
    Denied,
    /// Not our callback (a favicon, a probe, a wrong state): keep listening.
    Ignore,
}

fn plain(s: &str) -> bool {
    !s.is_empty() && s.len() <= 256 && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"_.~-".contains(&b))
}

/// Read `GET /callback?code=..&state=..` (or `error=..&state=..`); anything else, or another state, is ignored.
pub fn parse_callback(request_line: &str, state: &str) -> Callback {
    let mut parts = request_line.split_whitespace();
    let (Some("GET"), Some(target)) = (parts.next(), parts.next()) else {
        return Callback::Ignore;
    };
    let Some(("/callback", query)) = target.split_once('?') else {
        return Callback::Ignore;
    };
    let (mut code, mut error, mut got_state) = (None, None, None);
    for pair in query.split('&') {
        let Some((k, v)) = pair.split_once('=') else { continue };
        let v = percent_decode(v);
        match k {
            "code" => code = Some(v),
            "error" => error = Some(v),
            "state" => got_state = Some(v),
            _ => {}
        }
    }
    if got_state.as_deref() != Some(state) {
        return Callback::Ignore;
    }
    match (code, error) {
        (Some(c), _) if plain(&c) => Callback::Code(c),
        (None, Some(_)) => Callback::Denied,
        _ => Callback::Ignore,
    }
}

fn page(ok: bool) -> String {
    let (title, text) = if ok {
        ("Signed in", "You can go back to Pronis.")
    } else {
        ("Not signed in", "The sign-in was cancelled. You can go back to Pronis.")
    };
    let body = format!(
        "<!doctype html><meta charset=utf-8><title>{title}</title><body style=\"font-family:system-ui,sans-serif;text-align:center;margin-top:20vh\"><h1>{title}</h1><p>{text}</p></body>"
    );
    format!(
        "HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

/// A request's head: read until the blank line, at most 8 KiB and 2 seconds, so a request split
/// over several packets is read whole and a stalled or oversized one is dropped.
async fn read_head(stream: &mut tokio::net::TcpStream) -> Option<String> {
    let mut buf = Vec::with_capacity(1024);
    let read = async {
        let mut chunk = [0u8; 1024];
        while buf.len() < 8192 && !buf.windows(4).any(|w| w == b"\r\n\r\n") {
            match stream.read(&mut chunk).await {
                Ok(0) | Err(_) => break,
                Ok(n) => buf.extend_from_slice(&chunk[..n]),
            }
        }
    };
    tokio::time::timeout(Duration::from_secs(2), read).await.ok()?;
    Some(String::from_utf8_lossy(&buf).into_owned())
}

/// Wait for the browser's callback on `listener`; answer it with the "go back" page.
async fn wait_for_callback(listener: &TcpListener, state: &str, wait: Duration, cancelled: &AtomicBool) -> Result<String, String> {
    let deadline = tokio::time::Instant::now() + wait;
    loop {
        if cancelled.load(Ordering::SeqCst) {
            return Err("Signing in was cancelled.".into());
        }
        let accepted = tokio::select! {
            r = listener.accept() => Some(r),
            _ = tokio::time::sleep(Duration::from_millis(200)) => None,
        };
        if tokio::time::Instant::now() >= deadline {
            return Err("Signing in timed out. If the browser showed a page not found, your friend's Pronis may be too old for this: use Tailscale instead, or try again.".into());
        }
        let Some(Ok((mut stream, _))) = accepted else { continue };
        let Some(head) = read_head(&mut stream).await else { continue };
        let outcome = parse_callback(head.lines().next().unwrap_or(""), state);
        if outcome == Callback::Ignore {
            let _ = stream.write_all(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await;
            continue;
        }
        let _ = stream.write_all(page(matches!(outcome, Callback::Code(_))).as_bytes()).await;
        let _ = stream.shutdown().await;
        return match outcome {
            Callback::Code(c) => Ok(c),
            _ => Err("Signing in was cancelled in the browser.".into()),
        };
    }
}

/// Trade the code for the device token.
async fn exchange(site: &str, code: &str, verifier: &str) -> Result<Linked, String> {
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(15))
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .map_err(|e| e.to_string())?;
    let resp = client
        .post(format!("{site}/app/token"))
        .json(&serde_json::json!({ "code": code, "verifier": verifier }))
        .send()
        .await
        .map_err(|_| "Could not reach your friend's Pronis to finish signing in. Try again.".to_string())?;
    if resp.status().as_u16() != 200 {
        return Err("Your friend's Pronis did not accept the sign-in (it may have expired). Try again.".into());
    }
    let v: serde_json::Value = resp.json().await.map_err(|_| "Your friend's Pronis answered the sign-in in a way this app cannot read.".to_string())?;
    let field = |k: &str| v[k].as_str().unwrap_or("").to_string();
    let token = field("token");
    if !token.starts_with(TOKEN_PREFIX) {
        return Err("Your friend's Pronis answered with an unexpected key; it may be too old for this. Use Tailscale instead.".into());
    }
    Ok(Linked { token, login: field("login"), device: field("device") })
}

/// Run the whole sign-in against `site` (`https://host`, no trailing slash). `open_browser` gets
/// the link URL; it is a parameter so a test can play the browser.
pub async fn link(
    site: &str,
    open_browser: impl FnOnce(&str) -> Result<(), String>,
    wait: Duration,
) -> Result<Linked, String> {
    let cancelled = Arc::new(AtomicBool::new(false));
    *CURRENT.lock().unwrap() = Some(cancelled.clone());
    let listener = TcpListener::bind("127.0.0.1:0").await.map_err(|e| format!("Could not listen for the browser: {e}"))?;
    let port = listener.local_addr().map_err(|e| e.to_string())?.port();
    let (verifier, state) = (random_token(), random_token());
    let redirect = format!("http://127.0.0.1:{port}/callback");
    let url = link_url(site, &challenge_for(&verifier), &redirect, &state, device_name());
    open_browser(&url)?;
    let code = wait_for_callback(&listener, &state, wait, &cancelled).await?;
    drop(listener);
    let linked = exchange(site, &code, &verifier).await?;
    // Cancel pressed while the token was being made: the person left, so this sign-in ends at once.
    if cancelled.load(Ordering::SeqCst) {
        crate::sign_out_of_door(site, &linked.token).await;
        return Err("Sign-in cancelled.".into());
    }
    Ok(linked)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};

    /// `cancel` reaches the one sign-in now waiting, so the tests that sign in take turns.
    static TURN: std::sync::Mutex<()> = std::sync::Mutex::new(());

    #[test]
    fn the_challenge_of_the_rfc_7636_verifier_is_the_published_one() {
        assert_eq!(
            challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        );
    }

    #[test]
    fn a_random_token_is_43_url_safe_characters_and_never_repeats() {
        let (a, b) = (random_token(), random_token());
        assert_eq!(a.len(), 43);
        assert!(plain(&a));
        assert_ne!(a, b);
    }

    #[test]
    fn the_link_url_carries_every_parameter_encoded() {
        let url = link_url("https://f.example", "CH", "http://127.0.0.1:5000/callback", "ST", "Pronis on Linux");
        assert_eq!(
            url,
            "https://f.example/app/link?challenge=CH&method=S256&redirect=http%3A%2F%2F127.0.0.1%3A5000%2Fcallback&state=ST&device=Pronis%20on%20Linux"
        );
    }

    #[test]
    fn a_site_is_told_from_a_tailnet_door() {
        assert!(!is_tailnet_door("https://friend.example"));
        assert!(!is_tailnet_door("https://friend.example/"));
        assert!(is_tailnet_door("https://box.tail1234.ts.net"));
        assert!(is_tailnet_door("https://friend.example:18710"));
        assert!(is_tailnet_door("https://100.64.0.1:18710"));
    }

    #[test]
    fn a_private_tailnet_or_local_address_is_never_a_site() {
        for host in [
            "https://100.64.0.1", "https://100.127.255.254", "https://10.0.0.5", "https://192.168.1.2", "https://172.16.0.9",
            "https://169.254.1.1", "https://127.0.0.1", "https://localhost", "https://LOCALHOST/", "https://[::1]", "https://box.TS.NET",
        ] {
            assert!(is_tailnet_door(host), "{host}");
        }
        for host in ["https://100.128.0.1", "https://100.63.255.255", "https://8.8.8.8", "https://172.32.0.1", "https://friend.example"] {
            assert!(!is_tailnet_door(host), "{host}");
        }
    }

    #[test]
    fn the_shared_table_of_site_and_tailnet_addresses_agrees_with_the_typescript_side() {
        let table: serde_json::Value = serde_json::from_str(include_str!("../../src/lib/doorCases.json")).unwrap();
        for (key, tailnet) in [("site", false), ("tailnet", true)] {
            let list = table[key].as_array().unwrap();
            assert!(!list.is_empty(), "{key}");
            for url in list {
                let url = url.as_str().unwrap();
                assert_eq!(is_tailnet_door(url), tailnet, "{url}");
            }
        }
    }

    #[test]
    fn a_callback_is_read_only_with_the_right_state() {
        let ok = "GET /callback?code=pdc_abc-1&state=S1 HTTP/1.1";
        assert_eq!(parse_callback(ok, "S1"), Callback::Code("pdc_abc-1".into()));
        assert_eq!(parse_callback(ok, "other"), Callback::Ignore);
        assert_eq!(parse_callback("GET /callback?error=access_denied&state=S1 HTTP/1.1", "S1"), Callback::Denied);
        assert_eq!(parse_callback("GET /callback?error=access_denied&state=x HTTP/1.1", "S1"), Callback::Ignore);
        assert_eq!(parse_callback("GET /favicon.ico HTTP/1.1", "S1"), Callback::Ignore);
        assert_eq!(parse_callback("POST /callback?code=a&state=S1 HTTP/1.1", "S1"), Callback::Ignore);
        assert_eq!(parse_callback("GET /callback?code=a%0d%0ab&state=S1 HTTP/1.1", "S1"), Callback::Ignore);
        assert_eq!(parse_callback("GET /callback?state=S1 HTTP/1.1", "S1"), Callback::Ignore);
    }

    /// Answer each request on `server` with `reply` (status line + JSON), recording the bodies.
    fn fake_door(reply: &'static str) -> (String, std::thread::JoinHandle<String>) {
        let server = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let site = format!("http://127.0.0.1:{}", server.local_addr().unwrap().port());
        let handle = std::thread::spawn(move || {
            let (mut s, _) = server.accept().unwrap();
            let mut buf = vec![0u8; 8192];
            let n = s.read(&mut buf).unwrap();
            let req = String::from_utf8_lossy(&buf[..n]).into_owned();
            s.write_all(reply.as_bytes()).unwrap();
            req
        });
        (site, handle)
    }

    const OK_REPLY: &str = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 81\r\nConnection: close\r\n\r\n{\"token\":\"pdt_x\",\"login\":\"a@b.example\",\"device\":\"Pronis on Linux\",\"idle_days\":30}";

    fn query(url: &str, key: &str) -> String {
        let q = url.split_once('?').unwrap().1;
        let v = q.split('&').find_map(|p| p.strip_prefix(&format!("{key}="))).unwrap();
        percent_decode(v)
    }

    /// The fake browser: read the redirect and state off the link URL, then GET the callback.
    fn browser(path_and_query: impl Fn(&str) -> String + Send + 'static) -> impl FnOnce(&str) -> Result<(), String> {
        move |url: &str| {
            let redirect = query(url, "redirect");
            let target = path_and_query(&query(url, "state"));
            let addr = redirect.trim_start_matches("http://").split('/').next().unwrap().to_string();
            std::thread::spawn(move || {
                let mut s = std::net::TcpStream::connect(addr).unwrap();
                // A stray favicon first: it must not end the wait.
                s.write_all(b"GET /favicon.ico HTTP/1.1\r\n\r\n").unwrap();
                let mut sink = [0u8; 256];
                let _ = s.read(&mut sink);
                let mut s2 = std::net::TcpStream::connect(s.peer_addr().unwrap()).unwrap();
                s2.write_all(format!("GET {target} HTTP/1.1\r\nHost: x\r\n\r\n").as_bytes()).unwrap();
                let mut page = String::new();
                let _ = s2.read_to_string(&mut page);
                assert!(page.contains("go back to Pronis"), "{page}");
            });
            Ok(())
        }
    }

    #[tokio::test]
    async fn a_sign_in_runs_from_browser_callback_to_token() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let (site, door) = fake_door(OK_REPLY);
        let linked = link(&site, browser(|st| format!("/callback?code=pdc_1&state={st}")), Duration::from_secs(10))
            .await
            .unwrap();
        assert_eq!(linked, Linked { token: "pdt_x".into(), login: "a@b.example".into(), device: "Pronis on Linux".into() });
        let req = door.join().unwrap();
        assert!(req.starts_with("POST /app/token"), "{req}");
        assert!(req.contains("\"code\":\"pdc_1\""), "{req}");
        assert_eq!(req.matches("\"verifier\":\"").count(), 1);
    }

    #[tokio::test]
    async fn pressing_cancel_on_the_consent_page_ends_the_wait_without_a_token() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let err = link("http://127.0.0.1:9", browser(|st| format!("/callback?error=access_denied&state={st}")), Duration::from_secs(10))
            .await
            .unwrap_err();
        assert!(err.contains("cancelled"), "{err}");
    }

    #[tokio::test]
    async fn a_code_the_site_refuses_is_reported_plainly() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let (site, _door) = fake_door("HTTP/1.1 400 Bad Request\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}");
        let err = link(&site, browser(|st| format!("/callback?code=pdc_1&state={st}")), Duration::from_secs(10))
            .await
            .unwrap_err();
        assert!(err.contains("did not accept"), "{err}");
    }

    #[tokio::test]
    async fn a_token_without_the_device_prefix_is_an_unexpected_key_not_a_sign_in() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let reply = "HTTP/1.1 200 OK\r\nContent-Length: 18\r\nConnection: close\r\n\r\n{\"token\":\"abcdef\"}";
        let (site, _door) = fake_door(reply);
        let err = link(&site, browser(|st| format!("/callback?code=pdc_1&state={st}")), Duration::from_secs(10)).await.unwrap_err();
        assert!(err.contains("unexpected key") && err.contains("too old"), "{err}");
    }

    #[tokio::test]
    async fn a_request_that_arrives_in_pieces_is_read_whole() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let (site, _door) = fake_door(OK_REPLY);
        let open = |url: &str| {
            let redirect = query(url, "redirect");
            let state = query(url, "state");
            let addr = redirect.trim_start_matches("http://").split('/').next().unwrap().to_string();
            std::thread::spawn(move || {
                let mut s = std::net::TcpStream::connect(addr).unwrap();
                s.write_all(b"GET /callback?code=pdc_1&sta").unwrap();
                std::thread::sleep(Duration::from_millis(150));
                s.write_all(format!("te={state} HTTP/1.1\r\nHost: x\r\n\r\n").as_bytes()).unwrap();
                let mut page = String::new();
                let _ = s.read_to_string(&mut page);
            });
            Ok(())
        };
        assert_eq!(link(&site, open, Duration::from_secs(10)).await.unwrap().token, "pdt_x");
    }

    #[tokio::test]
    async fn a_cancel_pressed_before_this_sign_in_does_not_cancel_it() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        cancel();
        let (site, _door) = fake_door(OK_REPLY);
        let linked = link(&site, browser(|st| format!("/callback?code=pdc_1&state={st}")), Duration::from_secs(10)).await;
        assert!(linked.is_ok(), "{linked:?}");
    }

    #[tokio::test]
    async fn a_cancel_between_the_callback_and_the_token_signs_the_fresh_token_out() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let server = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let site = format!("http://127.0.0.1:{}", server.local_addr().unwrap().port());
        let door = std::thread::spawn(move || {
            let mut serve = |before: fn()| {
                let (mut s, _) = server.accept().unwrap();
                let mut buf = vec![0u8; 8192];
                let n = s.read(&mut buf).unwrap();
                before();
                s.write_all(OK_REPLY.as_bytes()).unwrap();
                String::from_utf8_lossy(&buf[..n]).into_owned()
            };
            (serve(cancel), serve(|| {}))
        });
        let err = link(&site, browser(|st| format!("/callback?code=pdc_1&state={st}")), Duration::from_secs(10)).await.unwrap_err();
        assert!(err.contains("cancelled"), "{err}");
        let (_, second) = door.join().unwrap();
        assert!(second.starts_with("DELETE /app/token") && second.contains("pdt_x"), "{second}");
    }

    #[tokio::test]
    async fn a_cancel_during_the_wait_ends_that_wait() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let waiting = link("http://127.0.0.1:9", |_| { std::thread::spawn(|| { std::thread::sleep(Duration::from_millis(300)); cancel(); }); Ok(()) }, Duration::from_secs(10));
        assert!(waiting.await.unwrap_err().contains("cancelled"));
    }

    #[tokio::test]
    async fn a_browser_that_never_comes_back_times_out_naming_the_old_site() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let err = link("http://127.0.0.1:9", |_| Ok(()), Duration::from_millis(400)).await.unwrap_err();
        assert!(err.contains("too old"), "{err}");
    }

    #[tokio::test]
    async fn a_browser_that_cannot_open_fails_at_once() {
        let _turn = TURN.lock().unwrap_or_else(|e| e.into_inner());
        let err = link("http://127.0.0.1:9", |_| Err("no browser".into()), Duration::from_secs(5)).await.unwrap_err();
        assert_eq!(err, "no browser");
    }
}
