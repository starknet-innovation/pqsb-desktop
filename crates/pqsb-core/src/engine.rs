//! The engine: upstream's implementation, staged in a folder, and the bridge process that runs it.
//!
//! The bridge is `python -u bridge/pqsb_bridge.py`: one JSON object a line in, one out. It has no
//! listening socket. Every request the app's page makes goes through `Bridge::request`.

use crate::backend::{self, BuildStatus, Choice, Measurement, Plan};
use crate::hw::{self, HwInfo};
use crate::settings::{self, Settings};
use crate::Result;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::Duration;

const READY_TIMEOUT: Duration = Duration::from_secs(60);
/// Some steps ask mempool.space or a regtest node and wait for the answer.
const REQUEST_TIMEOUT: Duration = Duration::from_secs(180);

fn quiet(cmd: &mut Command) -> &mut Command {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    cmd
}

#[derive(Clone, Debug, Serialize)]
pub struct EnginePaths {
    pub dir: PathBuf,
    pub app: PathBuf,
    pub python: PathBuf,
    /// where the Python came from: "bundled", "PQSB_PYTHON" or "PATH"
    pub python_source: String,
}

fn is_engine(dir: &Path) -> bool {
    dir.join("bridge").join("pqsb_bridge.py").is_file() && dir.join("app").join("qsb2").is_dir()
}

fn python_runs(p: &Path) -> bool {
    quiet(Command::new(p).arg("--version").stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()))
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

fn find_python(engine: &Path) -> Result<(PathBuf, String)> {
    let bundled = if cfg!(windows) { engine.join("python").join("python.exe") } else { engine.join("python").join("bin").join("python3") };
    if bundled.is_file() {
        return Ok((bundled, "bundled".into()));
    }
    if let Some(p) = std::env::var_os("PQSB_PYTHON").filter(|v| !v.is_empty()) {
        let p = PathBuf::from(p);
        return if python_runs(&p) { Ok((p, "PQSB_PYTHON".into())) } else { Err(format!("PQSB_PYTHON={} does not run", p.display())) };
    }
    for name in ["python3", "python"] {
        let p = PathBuf::from(name);
        if python_runs(&p) {
            return Ok((p, "PATH".into()));
        }
    }
    Err("no Python found: the engine has no bundled runtime, PQSB_PYTHON is not set, and neither python3 nor python is on the PATH".into())
}

impl EnginePaths {
    /// The engine folder, in this order: `PQSB_ENGINE_DIR`; `<exe dir>/engine` (a portable
    /// folder on Linux and Windows); `<exe dir>/../Resources/engine` (a macOS .app);
    /// `<resource_dir>/engine`; and for a build run from the source tree,
    /// `<exe dir>/../engine`, which is `target/engine`.
    pub fn locate(resource_dir: Option<&Path>) -> Result<Self> {
        let mut tried = vec![];
        let mut candidates: Vec<PathBuf> = vec![];
        if let Some(d) = std::env::var_os("PQSB_ENGINE_DIR").filter(|v| !v.is_empty()) {
            // named explicitly: nothing else is tried, so a wrong path is said rather than passed over
            candidates.push(PathBuf::from(d));
        } else {
            let exe_dir = std::env::current_exe().ok().and_then(|p| p.canonicalize().ok()).and_then(|p| p.parent().map(Path::to_path_buf));
            if let Some(d) = &exe_dir {
                candidates.push(d.join("engine"));
                candidates.push(d.join("..").join("Resources").join("engine"));
            }
            if let Some(r) = resource_dir {
                candidates.push(r.join("engine"));
            }
            if let Some(d) = &exe_dir {
                candidates.push(d.join("..").join("engine"));
            }
        }
        for c in candidates {
            if is_engine(&c) {
                let dir = c.canonicalize().unwrap_or(c);
                let (python, python_source) = find_python(&dir)?;
                return Ok(EnginePaths { app: dir.join("app"), dir, python, python_source });
            }
            tried.push(c.display().to_string());
        }
        Err(format!("the engine was not found (looked in: {}). Build it with engine/build-engine.sh, or set PQSB_ENGINE_DIR.", tried.join(", ")))
    }

    pub fn solver_dir(&self) -> PathBuf {
        self.app.join("solver")
    }

    pub fn solver_path(&self, name: &str) -> PathBuf {
        let exe = self.solver_dir().join(format!("{name}.exe"));
        if exe.is_file() { exe } else { self.solver_dir().join(name) }
    }

    pub fn verifier_present(&self) -> bool {
        let d = self.app.join("verifier").join("target").join("release");
        d.join("qsb_verify").is_file() || d.join("qsb_verify.exe").is_file()
    }

    /// `manifest.json` of the engine (pinned upstream commits, what was built), or `null`.
    pub fn manifest(&self) -> Value {
        std::fs::read_to_string(self.dir.join("manifest.json")).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null)
    }

    pub fn opt_script(&self) -> Option<PathBuf> {
        Some(self.dir.join("opt").join("pqsb_opt.py")).filter(|p| p.is_file())
    }

    /// Python with the engine's hook and upstream's modules on its path, run in `app/`.
    pub fn python_command(&self) -> Command {
        let sep = if cfg!(windows) { ";" } else { ":" };
        let mut c = Command::new(&self.python);
        c.current_dir(&self.app)
            .env("PYTHONPATH", format!("{}{sep}{}", self.dir.join("hook").display(), self.app.display()))
            .env("PYTHONDONTWRITEBYTECODE", "1")
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .env_remove("PYTHONHOME")
            .env_remove("PYTHONSTARTUP");
        quiet(&mut c);
        c
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct Response {
    pub status: u16,
    #[serde(default)]
    pub content_type: String,
    #[serde(default)]
    pub csp: String,
    #[serde(default)]
    pub body: String,
}

type Pending = Arc<Mutex<HashMap<u64, mpsc::Sender<Response>>>>;

pub struct Bridge {
    child: Mutex<Child>,
    stdin: Mutex<ChildStdin>,
    pending: Pending,
    next: AtomicU64,
    /// the bridge's first line: `{"ready": true, ...}`
    pub ready: Value,
    pub env: Vec<(String, String)>,
}

impl Bridge {
    pub fn spawn(paths: &EnginePaths, env: &[(String, String)]) -> Result<Bridge> {
        let mut cmd = paths.python_command();
        cmd.arg("-u").arg(paths.dir.join("bridge").join("pqsb_bridge.py"));
        cmd.envs(env.iter().cloned());
        cmd.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::inherit());
        let mut child = cmd.spawn().map_err(|e| format!("could not start the engine ({}): {e}", paths.python.display()))?;
        let stdin = child.stdin.take().ok_or("the engine has no stdin")?;
        let stdout = child.stdout.take().ok_or("the engine has no stdout")?;
        let pending: Pending = Arc::new(Mutex::new(HashMap::new()));
        let (ready_tx, ready_rx) = mpsc::channel::<Value>();
        let waiting = pending.clone();
        std::thread::Builder::new()
            .name("pqsb-bridge-reader".into())
            .spawn(move || {
                let mut ready_tx = Some(ready_tx);
                for line in BufReader::new(stdout).lines() {
                    let Ok(line) = line else { break };
                    let Ok(v) = serde_json::from_str::<Value>(&line) else { continue };
                    if let Some(id) = v.get("id").and_then(Value::as_u64) {
                        if let Some(tx) = waiting.lock().unwrap().remove(&id) {
                            let r = serde_json::from_value::<Response>(v).unwrap_or_else(|e| Response {
                                status: 502,
                                content_type: "application/json".into(),
                                csp: String::new(),
                                body: json!({ "error": format!("the engine's answer could not be read: {e}") }).to_string(),
                            });
                            let _ = tx.send(r);
                        }
                    } else if v.get("ready").is_some() {
                        if let Some(tx) = ready_tx.take() {
                            let _ = tx.send(v);
                        }
                    }
                }
                waiting.lock().unwrap().clear(); // the engine ended: every waiting request is told
            })
            .map_err(|e| e.to_string())?;
        let ready = match ready_rx.recv_timeout(READY_TIMEOUT) {
            Ok(v) if v.get("ready").and_then(Value::as_bool) == Some(true) => v,
            Ok(v) => {
                let _ = child.kill();
                return Err(format!("the engine did not start: {}", v.get("error").and_then(Value::as_str).unwrap_or("no reason given")));
            }
            Err(_) => {
                let _ = child.kill();
                let _ = child.wait();
                return Err("the engine did not start (no ready line): see its messages on stderr".into());
            }
        };
        Ok(Bridge { child: Mutex::new(child), stdin: Mutex::new(stdin), pending, next: AtomicU64::new(1), ready, env: env.to_vec() })
    }

    pub fn request(&self, method: &str, path: &str, body: Option<Value>) -> Result<Response> {
        let id = self.next.fetch_add(1, Ordering::Relaxed);
        let (tx, rx) = mpsc::channel();
        self.pending.lock().unwrap().insert(id, tx);
        let line = json!({ "id": id, "method": method, "path": path, "body": body }).to_string();
        let sent = {
            let mut w = self.stdin.lock().unwrap();
            w.write_all(line.as_bytes()).and_then(|_| w.write_all(b"\n")).and_then(|_| w.flush())
        };
        if let Err(e) = sent {
            self.pending.lock().unwrap().remove(&id);
            return Err(format!("the engine is not running: {e}"));
        }
        match rx.recv_timeout(REQUEST_TIMEOUT) {
            Ok(r) => Ok(r),
            Err(mpsc::RecvTimeoutError::Timeout) => {
                self.pending.lock().unwrap().remove(&id);
                Err("the engine did not answer in time".into())
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => Err("the engine stopped".into()),
        }
    }

    pub fn token(&self) -> String {
        self.ready.get("token").and_then(Value::as_str).unwrap_or("").to_string()
    }

    pub fn alive(&self) -> bool {
        matches!(self.child.lock().unwrap().try_wait(), Ok(None))
    }
}

impl Drop for Bridge {
    fn drop(&mut self) {
        // closing stdin lets the bridge stop what it started (its regtest node); then it is ended
        if let Ok(mut c) = self.child.lock() {
            let _ = c.kill();
            let _ = c.wait();
        }
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct BackendStatus {
    pub hw: HwInfo,
    pub builds: Vec<BuildStatus>,
    pub allowed: Vec<String>,
    pub choice: Choice,
    pub plan: Plan,
    pub plan_label: String,
    pub measurement: Option<Measurement>,
    pub verifier: bool,
    /// the plan the running engine was started with, when it differs from `plan`
    pub running_env: Option<Vec<(String, String)>>,
}

struct State {
    settings: Settings,
    bridge: Option<Arc<Bridge>>,
}

/// The engine with its backend plan: starts the bridge with the plan's environment, and starts it
/// again when the plan changes.
pub struct Engine {
    pub paths: EnginePaths,
    pub hw: HwInfo,
    frame_ancestors: String,
    state: Mutex<State>,
}

impl Engine {
    pub fn new(paths: EnginePaths, frame_ancestors: &str) -> Engine {
        Engine { paths, hw: hw::detect(), frame_ancestors: frame_ancestors.to_string(), state: Mutex::new(State { settings: settings::load(), bridge: None }) }
    }

    pub fn allowed(&self) -> Vec<String> {
        backend::allowed(&self.paths.solver_dir(), &self.hw)
    }

    fn plan_of(&self, s: &Settings) -> Plan {
        backend::plan(&self.allowed(), &s.choice, s.measurement.as_ref())
    }

    fn env_of(&self, plan: &Plan) -> Vec<(String, String)> {
        let mut env = plan.env();
        env.push(("PQSB_FRAME_ANCESTORS".into(), self.frame_ancestors.clone()));
        env
    }

    pub fn status(&self) -> BackendStatus {
        let st = self.state.lock().unwrap();
        let plan = self.plan_of(&st.settings);
        let env = self.env_of(&plan);
        BackendStatus {
            hw: self.hw.clone(),
            builds: backend::builds(&self.paths.solver_dir(), &self.hw),
            allowed: self.allowed(),
            choice: st.settings.choice.clone(),
            plan_label: plan.label(),
            plan,
            measurement: st.settings.measurement.clone(),
            verifier: self.paths.verifier_present(),
            running_env: st.bridge.as_ref().filter(|b| b.env != env).map(|b| b.env.clone()),
        }
    }

    /// The running bridge, started (or started again after it ended) with the current plan.
    pub fn bridge(&self) -> Result<Arc<Bridge>> {
        let mut st = self.state.lock().unwrap();
        if let Some(b) = &st.bridge {
            if b.alive() {
                return Ok(b.clone());
            }
        }
        st.bridge = None;
        let env = self.env_of(&self.plan_of(&st.settings));
        let b = Arc::new(Bridge::spawn(&self.paths, &env)?);
        st.bridge = Some(b.clone());
        Ok(b)
    }

    pub fn request(&self, method: &str, path: &str, body: Option<Value>) -> Result<Response> {
        self.bridge()?.request(method, path, body)
    }

    /// Whether a step (a search, a measurement) is running in the engine. Unknown counts as running.
    pub fn job_running(&self) -> bool {
        let running = self.state.lock().unwrap().bridge.clone();
        let Some(b) = running.filter(|b| b.alive()) else { return false };
        match b.request("GET", "/api/state", None) {
            Ok(r) if r.status == 200 => serde_json::from_str::<Value>(&r.body)
                .ok()
                .and_then(|v| v.pointer("/job/running").and_then(Value::as_bool))
                .unwrap_or(true),
            _ => true,
        }
    }

    fn restart_if_changed(&self) -> Result<()> {
        let mut st = self.state.lock().unwrap();
        let env = self.env_of(&self.plan_of(&st.settings));
        if st.bridge.as_ref().is_some_and(|b| b.env != env || !b.alive()) {
            st.bridge = None; // dropped here: the old bridge ends before the new one starts
            st.bridge = Some(Arc::new(Bridge::spawn(&self.paths, &env)?));
        }
        Ok(())
    }

    pub fn set_choice(&self, choice: Choice) -> Result<BackendStatus> {
        let allowed = self.allowed();
        if !choice.is_auto() && choice.0 != "hybrid" && !backend::BUILDS.contains(&choice.0.as_str()) {
            return Err(format!("unknown backend: {}", choice.0));
        }
        if choice.0 == "hybrid" && (backend::best_gpu(&allowed).is_none() || backend::sha_cpu(&allowed).is_none()) {
            return Err("both at once needs a GPU build and a CPU build with the SHA-256 instructions on this machine".into());
        }
        if !choice.is_auto() && choice.0 != "hybrid" && !allowed.contains(&choice.0) {
            return Err(format!("{} is not available on this machine", choice.0));
        }
        if self.job_running() {
            return Err("a step is still running: wait for it before changing the backend".into());
        }
        {
            let mut st = self.state.lock().unwrap();
            st.settings.choice = choice;
            settings::save(&st.settings)?;
        }
        self.restart_if_changed()?;
        Ok(self.status())
    }

    fn run_rate(&self, args: &[String], solvers: &[String], on_line: &mut dyn FnMut(&str)) -> Result<Vec<String>> {
        let mut cmd = self.paths.python_command();
        cmd.args(["-u", "-m", "qsb2", "p2wsh", "rate"]).args(args);
        cmd.env("PQSB_SOLVERS", solvers.join(",")).env("PQSB_HYBRID", "0");
        cmd.stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
        on_line(&format!("$ python -m qsb2 p2wsh rate {}", args.join(" ")));
        let mut child = cmd.spawn().map_err(|e| format!("could not run the measurement: {e}"))?;
        let stderr = child.stderr.take().unwrap();
        let (tx, rx) = mpsc::channel::<(bool, String)>();
        let tx2 = tx.clone();
        std::thread::spawn(move || {
            for l in BufReader::new(stderr).lines().map_while(|l| l.ok()) {
                let _ = tx2.send((false, l));
            }
        });
        let stdout = child.stdout.take().unwrap();
        std::thread::spawn(move || {
            for l in BufReader::new(stdout).lines().map_while(|l| l.ok()) {
                let _ = tx.send((true, l));
            }
        });
        let mut out = vec![];
        for (is_out, l) in rx {
            on_line(&l);
            if is_out {
                out.push(l);
            }
        }
        let status = child.wait().map_err(|e| e.to_string())?;
        if !status.success() {
            return Err(format!("the measurement ended with {status}"));
        }
        Ok(out)
    }

    /// Measures SegWit tries a second with the builds this machine allows, keeps the figures and
    /// takes the fastest plan (unless a build was chosen by hand). Runs for about `seconds` a build.
    pub fn benchmark(&self, seconds: f64, on_line: &mut dyn FnMut(&str)) -> Result<BackendStatus> {
        let seconds = seconds.clamp(1.0, 60.0);
        let allowed = self.allowed();
        if allowed.is_empty() {
            return Err("no solver build in the engine runs on this hardware".into());
        }
        if self.job_running() {
            return Err("a step is still running: wait for it before measuring".into());
        }
        let secs = format!("{seconds}");
        let (gpu, sha) = (backend::best_gpu(&allowed).cloned(), backend::sha_cpu(&allowed).cloned());
        let mut m = if let (Some(g), Some(c)) = (&gpu, &sha) {
            let out = self.run_rate(&["--hybrid".into(), "--seconds".into(), secs.clone()], &[g.clone(), c.clone()], on_line)?;
            backend::parse_hybrid_rate(&out)
        } else {
            let mut m = Measurement::default();
            for name in [gpu.clone(), backend::best_cpu(&allowed).cloned()].into_iter().flatten() {
                let path = self.paths.solver_path(&name).display().to_string();
                let out = self.run_rate(&["--solver".into(), path, "--seconds".into(), secs.clone()], &[name.clone()], on_line)?;
                let rate = backend::parse_single_rate(&out).ok_or_else(|| format!("no rate in the output of {name}"))?;
                if backend::is_gpu(&name) {
                    m.gpu = Some((name, rate));
                } else {
                    m.cpu = Some((name, rate));
                }
            }
            m
        };
        if m.gpu.is_none() && m.cpu.is_none() {
            return Err("the measurement printed no rate".into());
        }
        m.seconds = seconds;
        m.at = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        {
            let mut st = self.state.lock().unwrap();
            st.settings.measurement = Some(m);
            settings::save(&st.settings)?;
        }
        self.restart_if_changed()?;
        Ok(self.status())
    }

    /// Ends the bridge (and what it started). The next request starts it again.
    pub fn stop(&self) {
        self.state.lock().unwrap().bridge = None;
    }
}
