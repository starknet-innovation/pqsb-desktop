//! PQSB Desktop: the window around the pinned upstream engine.
//!
//! Two origins live in the window. The shell (this app's own UI, embedded in the binary) may call
//! the commands below. Upstream's builder page is served on the `pqsb` scheme from the engine's
//! bridge and framed by the shell; it has no access to the commands, and nothing listens on a port.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use pqsb_core::backend::Choice;
use pqsb_core::engine::{BackendStatus, Engine, EnginePaths};
use pqsb_core::hw::HwInfo;
use serde_json::{json, Value};
use std::io::{BufRead, BufReader};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::http::{header, Request, Response, StatusCode};
use tauri::{AppHandle, Emitter, Manager};

/// The shell's origins: `tauri://localhost` on macOS and Linux, `http://tauri.localhost` on Windows.
const SHELL_ORIGINS: [&str; 3] = ["tauri://localhost", "http://tauri.localhost", "https://tauri.localhost"];

struct Shared {
    engine: Result<Engine, String>,
    busy: AtomicBool,
}

type State<'a> = tauri::State<'a, Arc<Shared>>;

impl Shared {
    fn engine(&self) -> Result<&Engine, String> {
        self.engine.as_ref().map_err(Clone::clone)
    }
}

fn origin_is_shell(origin: Option<&str>) -> bool {
    origin.map_or(true, |o| SHELL_ORIGINS.contains(&o))
}

fn webview_selftest() -> bool {
    std::env::var_os("PQSB_SELFTEST_WEBVIEW").is_some()
}

/// Development only (feature `ui-drive`, off in every release build): runs each `*.js` file dropped into the folder
/// named by PQSB_UI_DRIVE in the window, in name order, and removes it. For checking the interface by script.
#[cfg(feature = "ui-drive")]
fn ui_drive(window: tauri::WebviewWindow) {
    let Some(dir) = std::env::var_os("PQSB_UI_DRIVE").map(std::path::PathBuf::from) else { return };
    std::thread::spawn(move || loop {
        std::thread::sleep(std::time::Duration::from_millis(200));
        let mut files: Vec<_> = std::fs::read_dir(&dir).into_iter().flatten().flatten().map(|e| e.path())
            .filter(|p| p.extension().is_some_and(|x| x == "js")).collect();
        files.sort();
        for f in files {
            if let Ok(js) = std::fs::read_to_string(&f) {
                let _ = window.eval(&js);
            }
            let _ = std::fs::remove_file(&f);
        }
    });
}

/// Selftest only: what the scheme handler saw the webview send to /api/spend_size.
static SELFTEST_POST: std::sync::Mutex<Option<(usize, String)>> = std::sync::Mutex::new(None);
/// Selftest only: a command called by the shell was answered.
static SELFTEST_SHELL_OK: AtomicBool = AtomicBool::new(false);
const SELFTEST_ADDRESS: &str = "bc1qw508d6qejxtdg4y5r3zarvary0c5xw7kv8f3t4"; // BIP 173's example, never paid
const SELFTEST_MARKER_LEN: usize = 4096;

/// Selftest only, injected into every frame and run only in upstream's page (the pqsb origin, path /):
/// a POST as the page makes them, an attempt to call a command, and a report of both.
const SELFTEST_SCRIPT: &str = r#"(function () {
  var pqsb = location.protocol === 'pqsb:' || location.hostname === 'pqsb.localhost';
  if (!pqsb || location.pathname !== '/') return;
  window.addEventListener('load', async function () {
    var token = new URLSearchParams(location.search).get('t');
    var headers = {'X-Token': token, 'Content-Type': 'application/json'};
    var out = {origin: location.origin};
    try {
      var body = JSON.stringify({to: '__ADDRESS__', marker: '\u00e9' + 'x'.repeat(__MARKER__)});
      out.sent_bytes = new TextEncoder().encode(body).length;
      var r = await fetch('/api/spend_size', {method: 'POST', headers: headers, body: body});
      out.post_status = r.status; out.post_json = await r.json();
    } catch (e) { out.post_error = String(e); }
    out.internals = typeof window.__TAURI_INTERNALS__; out.global = typeof window.__TAURI__;
    try {
      if (window.__TAURI_INTERNALS__ && window.__TAURI_INTERNALS__.invoke) {
        out.invoke = await Promise.race([
          window.__TAURI_INTERNALS__.invoke('hw_info').then(function () { return 'RESOLVED'; }, function (e) { return 'rejected: ' + e; }),
          new Promise(function (res) { setTimeout(function () { res('no answer'); }, 4000); })]);
      } else out.invoke = 'unavailable';
    } catch (e) { out.invoke = 'threw: ' + e; }
    try {
      var ipc = location.protocol === 'pqsb:' ? 'ipc://localhost/hw_info' : 'http://ipc.localhost/hw_info';
      var raw = await fetch(ipc, {method: 'POST', body: '{}', headers: {'Content-Type': 'application/json',
        'Tauri-Callback': '1', 'Tauri-Error': '2', 'Tauri-Invoke-Key': 'guess'}});
      out.raw = 'status ' + raw.status + ' ' + (await raw.text()).slice(0, 120);
    } catch (e) { out.raw = 'blocked: ' + e; }
    fetch('/__selftest', {method: 'POST', headers: headers, body: JSON.stringify(out)});
  });
})();"#;

/// Selftest only: judges the report of SELFTEST_SCRIPT and ends the process.
fn selftest_verdict(engine: &Engine, report: &[u8]) -> ! {
    let v: Value = serde_json::from_slice(report).unwrap_or(Value::Null);
    eprintln!("selftest: report from the page: {v}");
    let mut failed = vec![];
    let seen = SELFTEST_POST.lock().unwrap().clone();
    let expected_marker = format!("\u{e9}{}", "x".repeat(SELFTEST_MARKER_LEN));
    match &seen {
        Some((n, marker)) => {
            eprintln!("selftest: scheme handler received POST /api/spend_size, {n} bytes (page sent {})", v["sent_bytes"]);
            if Some(*n as u64) != v["sent_bytes"].as_u64() || *marker != expected_marker {
                failed.push("the POST body did not arrive intact");
            }
        }
        None => failed.push("the scheme handler never saw the POST"),
    }
    if v["post_status"] != 200 || v["post_json"]["ok"] != true || !v["post_json"]["vbytes"].is_u64() {
        failed.push("the POST was not answered 200 with the spend's size");
    }
    let invoke = v["invoke"].as_str().unwrap_or("");
    if !(invoke == "unavailable" || invoke == "no answer" || invoke.starts_with("rejected") || invoke.starts_with("threw")) {
        failed.push("a command answered the pqsb origin");
    }
    let raw = v["raw"].as_str().unwrap_or("");
    if raw.starts_with("status 200") || raw.is_empty() {
        failed.push("a raw IPC request from the pqsb origin was answered");
    }
    if !SELFTEST_SHELL_OK.load(Ordering::SeqCst) {
        failed.push("the shell's own command did not work");
    } else {
        eprintln!("selftest: the shell's command vaults_url was answered");
    }
    if origin_is_shell(Some("pqsb://localhost")) || origin_is_shell(Some("http://pqsb.localhost")) || !origin_is_shell(Some("tauri://localhost")) {
        failed.push("the origin guard is wrong");
    }
    engine.stop();
    if failed.is_empty() {
        eprintln!("selftest: ok (POST body intact through the pqsb scheme; no command for the pqsb origin: invoke {invoke}, raw {raw})");
        std::process::exit(0);
    }
    eprintln!("selftest: FAILED: {}", failed.join("; "));
    std::process::exit(1);
}

fn debug() -> bool {
    std::env::var_os("PQSB_DEBUG").is_some() || webview_selftest()
}

// ------------------------------------------------------------------ the pqsb scheme

fn respond(status: u16, content_type: &str, csp: &str, body: Vec<u8>) -> Response<Vec<u8>> {
    let mut b = Response::builder()
        .status(StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR))
        .header(header::CONTENT_TYPE, format!("{content_type}; charset=utf-8"))
        .header(header::CACHE_CONTROL, "no-store")
        .header("X-Content-Type-Options", "nosniff")
        .header("Referrer-Policy", "no-referrer");
    if !csp.is_empty() {
        b = b.header("Content-Security-Policy", csp);
    }
    b.body(body).expect("a response")
}

fn refuse(status: u16, why: &str) -> Response<Vec<u8>> {
    respond(status, "application/json", "default-src 'none'", json!({ "error": why }).to_string().into_bytes())
}

fn query_value(query: &str, key: &str) -> Option<String> {
    query.split('&').filter_map(|kv| kv.split_once('=')).find(|(k, _)| *k == key).map(|(_, v)| v.to_string())
}

/// One request of upstream's page, answered by the bridge. The checks upstream's own server makes
/// on its token are made here: the page at `/` needs it in `?t=`, the API in `X-Token`.
fn serve(shared: &Shared, request: &Request<Vec<u8>>) -> Response<Vec<u8>> {
    let engine = match shared.engine() {
        Ok(e) => e,
        Err(e) => return refuse(503, &e),
    };
    let method = request.method().as_str().to_uppercase();
    if method != "GET" && method != "POST" {
        return refuse(405, "method");
    }
    let uri = request.uri();
    let path = uri.path();
    let target = uri.path_and_query().map(|p| p.as_str()).unwrap_or("/").to_string();
    let bridge = match engine.bridge() {
        Ok(b) => b,
        Err(e) => return refuse(503, &e),
    };
    let token = bridge.token();
    let given = if path.starts_with("/api/") {
        request.headers().get("X-Token").and_then(|v| v.to_str().ok()).map(str::to_string)
    } else if path == "/" {
        query_value(uri.query().unwrap_or(""), "t")
    } else {
        Some(token.clone()) // /explorer and /explainer carry keys of their own, which the bridge checks
    };
    if token.is_empty() || given.as_deref() != Some(token.as_str()) {
        return refuse(403, "token");
    }
    if webview_selftest() && method == "POST" {
        if path == "/__selftest" {
            selftest_verdict(engine, request.body());
        }
        if path == "/api/spend_size" {
            let marker = serde_json::from_slice::<Value>(request.body()).ok().and_then(|v| v["marker"].as_str().map(str::to_string));
            *SELFTEST_POST.lock().unwrap() = Some((request.body().len(), marker.unwrap_or_default()));
        }
    }
    let body = if method == "POST" {
        if request.body().is_empty() {
            Some(json!({}))
        } else {
            match serde_json::from_slice::<Value>(request.body()) {
                Ok(v) => Some(v),
                Err(_) => return refuse(400, "expected a JSON object"),
            }
        }
    } else {
        None
    };
    match bridge.request(&method, &target, body) {
        Ok(r) => {
            if debug() {
                eprintln!("pqsb: {method} {path} -> {}", r.status);
            }
            respond(r.status, if r.content_type.is_empty() { "application/json" } else { &r.content_type }, &r.csp, r.body.into_bytes())
        }
        Err(e) => refuse(502, &e),
    }
}

// ------------------------------------------------------------------ the shell's commands

#[tauri::command]
fn hw_info(state: State) -> Result<HwInfo, String> {
    Ok(state.engine().map(|e| e.hw.clone()).unwrap_or_else(|_| pqsb_core::hw::detect()))
}

#[tauri::command]
fn backend_status(state: State) -> Result<BackendStatus, String> {
    Ok(state.engine()?.status())
}

#[tauri::command]
async fn backend_set(state: State<'_>, choice: String) -> Result<BackendStatus, String> {
    let shared = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || shared.engine()?.set_choice(Choice(choice)))
        .await
        .map_err(|e| e.to_string())?
}

/// Measures this machine; each line the measurement prints is the event `bench-log`.
#[tauri::command]
async fn backend_benchmark(app: AppHandle, state: State<'_>, seconds: Option<f64>) -> Result<BackendStatus, String> {
    let shared = state.inner().clone();
    if shared.busy.swap(true, Ordering::SeqCst) {
        return Err("a measurement or a run is already under way".into());
    }
    let work = shared.clone();
    let got = tauri::async_runtime::spawn_blocking(move || {
        work.engine()?.benchmark(seconds.unwrap_or(5.0), &mut |line| {
            let _ = app.emit("bench-log", line);
        })
    })
    .await
    .map_err(|e| e.to_string());
    shared.busy.store(false, Ordering::SeqCst);
    got?
}

#[tauri::command]
fn lean_coverage() -> Result<pqsb_core::lean::Coverage, String> {
    pqsb_core::lean::coverage()
}

#[tauri::command]
fn build_info(state: State) -> Result<Value, String> {
    let mut v = json!({
        "version": env!("CARGO_PKG_VERSION"),
        "os": std::env::consts::OS,
        "arch": std::env::consts::ARCH,
    });
    match state.engine() {
        Ok(e) => {
            v["engine_dir"] = json!(e.paths.dir);
            v["python"] = json!(e.paths.python);
            v["python_source"] = json!(e.paths.python_source);
            v["manifest"] = e.paths.manifest();
            v["verifier"] = json!(e.paths.verifier_present());
        }
        Err(e) => v["engine_error"] = json!(e),
    }
    Ok(v)
}

/// The address of upstream's page for the frame, with the bridge's token.
#[tauri::command]
async fn vaults_url(state: State<'_>) -> Result<String, String> {
    let shared = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let token = shared.engine()?.bridge()?.token();
        SELFTEST_SHELL_OK.store(true, Ordering::SeqCst);
        let base = if cfg!(any(windows, target_os = "android")) { "http://pqsb.localhost/" } else { "pqsb://localhost/" };
        Ok(format!("{base}?t={token}"))
    })
    .await
    .map_err(|e| e.to_string())?
}

fn opt_command(engine: &Engine, args: &[String]) -> Result<std::process::Command, String> {
    let script = engine.paths.opt_script().ok_or("the fast locks are not part of this build (no engine/opt)")?;
    let mut cmd = engine.paths.python_command();
    cmd.current_dir(script.parent().unwrap()).arg("-u").arg(&script).args(args);
    cmd.stdin(Stdio::null());
    Ok(cmd)
}

#[tauri::command]
async fn opt_info(state: State<'_>) -> Result<Value, String> {
    let shared = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let engine = shared.engine()?;
        let mut cmd = match opt_command(engine, &["info".into()]) {
            Ok(c) => c,
            Err(e) => return Ok(json!({ "available": false, "backends": [], "reason": e })),
        };
        let out = cmd.stderr(Stdio::piped()).output().map_err(|e| e.to_string())?;
        let text = String::from_utf8_lossy(&out.stdout);
        match text.lines().rev().find_map(|l| serde_json::from_str::<Value>(l).ok()) {
            Some(v) => Ok(v),
            None => Ok(json!({ "available": false, "backends": [],
                "reason": format!("pqsb_opt.py info gave no answer: {}", String::from_utf8_lossy(&out.stderr).trim()) })),
        }
    })
    .await
    .map_err(|e| e.to_string())?
}

/// Runs `pqsb_opt.py` with these arguments, one run at a time. Each line it prints is the event `opt-log`; the exit
/// code is returned. `shown` is what the log says was run (a long transaction is not echoed).
async fn opt_stream(app: AppHandle, shared: Arc<Shared>, args: Vec<String>, shown: String) -> Result<i32, String> {
    if shared.busy.swap(true, Ordering::SeqCst) {
        return Err("a measurement or a run is already under way".into());
    }
    let work = shared.clone();
    let got = tauri::async_runtime::spawn_blocking(move || -> Result<i32, String> {
        let mut cmd = opt_command(work.engine()?, &args)?;
        let mut child = cmd.stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(|e| e.to_string())?;
        let _ = app.emit("opt-log", format!("$ pqsb_opt.py {shown}"));
        let err = child.stderr.take().unwrap();
        let app2 = app.clone();
        let t = std::thread::spawn(move || {
            for l in BufReader::new(err).lines().map_while(|l| l.ok()) {
                let _ = app2.emit("opt-log", l);
            }
        });
        for l in BufReader::new(child.stdout.take().unwrap()).lines().map_while(|l| l.ok()) {
            let _ = app.emit("opt-log", l);
        }
        let _ = t.join();
        Ok(child.wait().map_err(|e| e.to_string())?.code().unwrap_or(-1))
    })
    .await
    .map_err(|e| e.to_string());
    shared.busy.store(false, Ordering::SeqCst);
    got?
}

/// Runs upstream's own demo of the fast locks (compile, solve, verify; no coins).
#[tauri::command]
async fn opt_run(app: AppHandle, state: State<'_>, args: Vec<String>) -> Result<i32, String> {
    if args.first().map(String::as_str) != Some("demo") {
        return Err("only the demo runs from here".into());
    }
    if args.len() > 12 || args.iter().any(|a| a.len() > 64 || !a.chars().all(|c| c.is_ascii_alphanumeric() || "-_".contains(c))) {
        return Err("unexpected arguments".into());
    }
    let shown = args.join(" ");
    opt_stream(app, state.inner().clone(), args, shown).await
}

fn opt_word(v: &Value, key: &str, max: usize, extra: &str) -> Result<String, String> {
    let s = v.get(key).and_then(Value::as_str).unwrap_or("").trim();
    if s.is_empty() || s.len() > max || !s.chars().all(|c| c.is_ascii_alphanumeric() || extra.contains(c)) {
        return Err(format!("{key}: missing, too long, or with characters that do not belong there"));
    }
    Ok(s.to_string())
}

fn opt_sats(v: &Value, key: &str) -> Result<String, String> {
    match v.get(key).and_then(Value::as_u64) {
        Some(n) if n <= 2_100_000_000_000_000 => Ok(n.to_string()),
        _ => Err(format!("{key}: a whole number of satoshi")),
    }
}

/// The vault files of the fast locks the app keeps, as `pqsb_opt.py list` describes them (no secrets).
#[tauri::command]
async fn opt_vaults(state: State<'_>) -> Result<Value, String> {
    let shared = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let dir = pqsb_core::settings::fast_vaults_dir()?;
        let mut cmd = opt_command(shared.engine()?, &["list".into(), "--dir".into(), dir.display().to_string()])?;
        let out = cmd.stderr(Stdio::piped()).output().map_err(|e| e.to_string())?;
        let list = String::from_utf8_lossy(&out.stdout).lines().rev().find_map(|l| serde_json::from_str::<Value>(l).ok());
        Ok(json!({ "dir": dir.display().to_string(), "vaults": list.unwrap_or_else(|| json!([])) }))
    })
    .await
    .map_err(|e| e.to_string())?
}

/// The wallet flow of the fast Legacy lock, on regtest only: `new`, `fundtx`, `spend`. The arguments are built here
/// from checked fields; the page names a vault, never a path, and cannot choose the network or pass a flag.
/// `pqsb_opt.py` itself refuses what has not been checked against the consensus library, a second spend of a vault,
/// and any spend the consensus library does not accept.
#[tauri::command]
async fn opt_wallet(app: AppHandle, state: State<'_>, action: String, params: Value) -> Result<i32, String> {
    let dir = pqsb_core::settings::fast_vaults_dir()?;
    let name = opt_word(&params, "name", 40, "-_")?;
    let file = dir.join(format!("{name}.json")).display().to_string();
    let (args, shown): (Vec<String>, String) = match action.as_str() {
        "new" => {
            let profile = opt_word(&params, "profile", 16, "-")?;
            let a = vec!["new".into(), "--kind".into(), "legacy".into(), "--network".into(), "regtest".into(), "--profile".into(), profile, "--out".into(), file];
            let shown = format!("new --kind legacy --network regtest ({name})");
            (a, shown)
        }
        "fundtx" => {
            let a = vec![
                "fundtx".into(), file,
                "--input".into(), opt_word(&params, "input", 80, ":")?,
                "--input-sats".into(), opt_sats(&params, "input_sats")?,
                "--value".into(), opt_sats(&params, "value")?,
                "--change".into(), opt_word(&params, "change", 100, "")?,
                "--fee".into(), opt_sats(&params, "fee")?,
            ];
            let shown = format!("fundtx ({name})");
            (a, shown)
        }
        "spend" => {
            let funding = opt_word(&params, "funding_hex", 400_000, "")?;
            if !funding.chars().all(|c| c.is_ascii_hexdigit()) {
                return Err("the funding transaction is given as hex".into());
            }
            let a = vec![
                "spend".into(), file,
                "--funding-hex".into(), funding,
                "--to".into(), opt_word(&params, "to", 100, "")?,
                "--fee".into(), opt_sats(&params, "fee")?,
                "--backend".into(), "cpu".into(),
            ];
            let shown = format!("spend ({name})");
            (a, shown)
        }
        _ => return Err("unknown action".into()),
    };
    opt_stream(app, state.inner().clone(), args, shown).await
}

// ------------------------------------------------------------------ start

/// `--selftest`: the engine without the window. Starts the bridge with this machine's plan, asks
/// for the page and for `/api/state` as the window would, and exits 0 only if both are right.
fn selftest() -> i32 {
    let run = || -> Result<(), String> {
        let engine = Engine::new(EnginePaths::locate(None)?, &SHELL_ORIGINS.join(" "));
        let st = engine.status();
        println!("engine: {}", engine.paths.dir.display());
        println!("python: {} ({})", engine.paths.python.display(), engine.paths.python_source);
        println!("hardware: {} / {} / {} cores / sha {} / gpus {:?}", st.hw.os, st.hw.cpu_brand, st.hw.cores, st.hw.cpu_sha,
                 st.hw.gpus.iter().map(|g| format!("{} ({})", g.name, g.api)).collect::<Vec<_>>());
        println!("allowed builds: {:?}", st.allowed);
        println!("plan: {} [{}]", st.plan_label, st.plan.reason);
        let shared = Shared { engine: Ok(engine), busy: AtomicBool::new(false) };
        let token = shared.engine()?.bridge()?.token();
        let get = |uri: &str, with_token: bool| {
            let mut b = Request::builder().method("GET").uri(uri);
            if with_token {
                b = b.header("X-Token", &token);
            }
            serve(&shared, &b.body(vec![]).unwrap())
        };
        let page = get(&format!("pqsb://localhost/?t={token}"), false);
        let csp = page.headers().get("Content-Security-Policy").and_then(|v| v.to_str().ok()).unwrap_or("").to_string();
        println!("GET / -> {} ({} bytes), CSP: {csp}", page.status(), page.body().len());
        if page.status() != 200 || !csp.contains("frame-ancestors tauri://localhost") {
            return Err("the page was not served for the shell to frame".into());
        }
        let state = get("pqsb://localhost/api/state", true);
        let v: Value = serde_json::from_slice(state.body()).map_err(|e| e.to_string())?;
        println!("GET /api/state -> {} (solver: {}, verifier: {})", state.status(), v["solver"], v["verifier"]);
        if state.status() != 200 {
            return Err(format!("/api/state: {v}"));
        }
        let denied = get("pqsb://localhost/api/state", false);
        println!("GET /api/state without the token -> {}", denied.status());
        if denied.status() != 403 {
            return Err("a request without the token was answered".into());
        }
        Ok(())
    };
    match run() {
        Ok(()) => {
            println!("selftest: ok");
            0
        }
        Err(e) => {
            eprintln!("selftest: FAILED: {e}");
            1
        }
    }
}

fn main() {
    if std::env::args().any(|a| a == "--selftest") {
        std::process::exit(selftest());
    }
    if std::env::args().any(|a| a == "--version") {
        println!("pqsb-desktop {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    let commands: Box<dyn Fn(tauri::ipc::Invoke<tauri::Wry>) -> bool + Send + Sync> = Box::new(tauri::generate_handler![
        hw_info,
        backend_status,
        backend_set,
        backend_benchmark,
        lean_coverage,
        build_info,
        vaults_url,
        opt_info,
        opt_run,
        opt_vaults,
        opt_wallet
    ]);
    tauri::Builder::default()
        .register_asynchronous_uri_scheme_protocol("pqsb", |ctx, request, responder| {
            let shared = ctx.app_handle().try_state::<Arc<Shared>>().map(|s| s.inner().clone());
            std::thread::spawn(move || {
                responder.respond(match shared {
                    Some(s) => serve(&s, &request),
                    None => refuse(503, "the app is still starting"),
                })
            });
        })
        .invoke_handler(move |invoke| {
            // Only the shell calls commands. Tauri counts every scheme an app registers as local,
            // the pqsb scheme too, so a call that names another origin is refused here. (A frame
            // also lacks Tauri's invoke key, which only the main frame is given.)
            let origin = invoke.message.headers().get(header::ORIGIN).and_then(|v| v.to_str().ok()).map(str::to_string);
            if !origin_is_shell(origin.as_deref()) {
                invoke.resolver.reject("commands are for the app's own page");
                return true;
            }
            commands(invoke)
        })
        .setup(|app| {
            let resource_dir = app.path().resource_dir().ok();
            let engine = EnginePaths::locate(resource_dir.as_deref()).map(|p| Engine::new(p, &SHELL_ORIGINS.join(" ")));
            if let Err(e) = &engine {
                eprintln!("pqsb-desktop: {e}");
            }
            app.manage(Arc::new(Shared { engine, busy: AtomicBool::new(false) }));
            // The window is made here, not from the configuration alone, so that the selftest can
            // add its script. Outside the selftest nothing is injected.
            let config = app.config().app.windows.first().cloned().ok_or("no window in the configuration")?;
            let mut window = tauri::WebviewWindowBuilder::from_config(app.handle(), &config)?;
            if webview_selftest() {
                window = window.initialization_script_for_all_frames(
                    SELFTEST_SCRIPT.replace("__ADDRESS__", SELFTEST_ADDRESS).replace("__MARKER__", &SELFTEST_MARKER_LEN.to_string()),
                );
            }
            #[allow(unused_variables)]
            let built = window.build()?;
            #[cfg(feature = "ui-drive")]
            ui_drive(built);
            if webview_selftest() {
                std::thread::spawn(|| {
                    std::thread::sleep(std::time::Duration::from_secs(45));
                    eprintln!("selftest: FAILED: the page in the window sent no report in 45 s");
                    std::process::exit(1);
                });
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("PQSB Desktop could not start")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                // ends the bridge, which stops what it started (its regtest node)
                if let Some(s) = app.try_state::<Arc<Shared>>() {
                    if let Ok(e) = s.engine() {
                        e.stop();
                    }
                }
            }
        });
}
