//! Which solver build signs on this machine.
//!
//! Upstream ships one search in five builds. A build is *allowed* when its binary is in the
//! engine and this hardware can run it. The plan is then one build, or a GPU build and a CPU
//! build at once (upstream's `--hybrid`). Before anything is measured the plan follows upstream's
//! own measurements; after a benchmark it follows this machine's.

use crate::hw::HwInfo;
use serde::{Deserialize, Serialize};
use std::path::Path;

pub const CUDA: &str = "search";
pub const METAL: &str = "search_metal";
pub const ARM_SHA: &str = "search_armsha_cpu";
pub const X86_SHA: &str = "search_shani_cpu";
pub const CPU: &str = "search_cpu";
/// Upstream's own order of preference (`qsb2/solver.py`, `default_solver`).
pub const BUILDS: [&str; 5] = [METAL, CUDA, ARM_SHA, X86_SHA, CPU];

pub fn is_gpu(name: &str) -> bool {
    name == CUDA || name == METAL
}

pub fn describe(name: &str) -> &'static str {
    match name {
        CUDA => "NVIDIA GPU (CUDA)",
        METAL => "Apple GPU (Metal)",
        ARM_SHA => "CPU with ARMv8 SHA-256 instructions",
        X86_SHA => "CPU with x86 SHA extensions",
        CPU => "CPU, portable build",
        _ => "unknown build",
    }
}

/// Whether this hardware can run the build at all.
pub fn runnable(hw: &HwInfo, name: &str) -> bool {
    match name {
        CUDA => hw.has_nvidia(),
        METAL => hw.os == "macos" && hw.arch == "aarch64" && hw.has_metal(),
        ARM_SHA => hw.arch == "aarch64" && hw.cpu_sha,
        X86_SHA => hw.arch == "x86_64" && hw.cpu_sha,
        CPU => true,
        _ => false,
    }
}

fn binary_present(solver_dir: &Path, name: &str) -> bool {
    solver_dir.join(name).is_file() || solver_dir.join(format!("{name}.exe")).is_file()
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct BuildStatus {
    pub name: String,
    pub what: String,
    pub present: bool,
    pub runnable: bool,
}

pub fn builds(solver_dir: &Path, hw: &HwInfo) -> Vec<BuildStatus> {
    BUILDS
        .iter()
        .map(|n| BuildStatus {
            name: n.to_string(),
            what: describe(n).to_string(),
            present: binary_present(solver_dir, n),
            runnable: runnable(hw, n),
        })
        .collect()
}

pub fn allowed(solver_dir: &Path, hw: &HwInfo) -> Vec<String> {
    builds(solver_dir, hw).into_iter().filter(|b| b.present && b.runnable).map(|b| b.name).collect()
}

/// The user's choice: "auto", "hybrid", or the name of one build.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
#[serde(transparent)]
pub struct Choice(pub String);

impl Default for Choice {
    fn default() -> Self {
        Choice::auto()
    }
}

impl Choice {
    pub fn auto() -> Self {
        Choice("auto".into())
    }
    pub fn is_auto(&self) -> bool {
        self.0.is_empty() || self.0 == "auto"
    }
}

/// SegWit tries a second, measured here by `p2wsh rate`.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq, Default)]
pub struct Measurement {
    pub gpu: Option<(String, f64)>,
    pub cpu: Option<(String, f64)>,
    /// the sum of both builds running at once
    pub both: Option<f64>,
    pub seconds: f64,
    /// seconds since the Unix epoch
    pub at: u64,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Plan {
    /// the builds the engine may use (`PQSB_SOLVERS`)
    pub solvers: Vec<String>,
    /// a GPU build and a CPU build at once (`PQSB_HYBRID`)
    pub hybrid: bool,
    pub reason: String,
}

impl Plan {
    pub fn env(&self) -> Vec<(String, String)> {
        vec![
            ("PQSB_SOLVERS".into(), self.solvers.join(",")),
            ("PQSB_HYBRID".into(), if self.hybrid { "1" } else { "0" }.into()),
        ]
    }
    pub fn label(&self) -> String {
        match (self.solvers.len(), self.hybrid) {
            (0, _) => "no solver build: Python on every core (Legacy only)".into(),
            (_, true) => format!("{} at once", self.solvers.join(" and ")),
            _ => self.solvers[0].clone(),
        }
    }
}

fn first<'a>(allowed: &'a [String], names: &[&str]) -> Option<&'a String> {
    names.iter().find_map(|n| allowed.iter().find(|a| a == n))
}

pub fn best_gpu(allowed: &[String]) -> Option<&String> {
    first(allowed, &[CUDA, METAL])
}

/// The CPU build that `--hybrid` pairs with a GPU build: one with the SHA-256 instructions.
pub fn sha_cpu(allowed: &[String]) -> Option<&String> {
    first(allowed, &[ARM_SHA, X86_SHA])
}

pub fn best_cpu(allowed: &[String]) -> Option<&String> {
    first(allowed, &[ARM_SHA, X86_SHA, CPU])
}

fn single(name: &str, reason: String) -> Plan {
    Plan { solvers: vec![name.to_string()], hybrid: false, reason }
}

fn hybrid(gpu: &str, cpu: &str, reason: String) -> Plan {
    Plan { solvers: vec![gpu.to_string(), cpu.to_string()], hybrid: true, reason }
}

fn fmt_rate(r: f64) -> String {
    if r >= 1e9 {
        format!("{:.2} billion tries/s", r / 1e9)
    } else {
        format!("{:.1} million tries/s", r / 1e6)
    }
}

/// The plan for these allowed builds, this choice and this measurement (if any).
pub fn plan(allowed: &[String], choice: &Choice, measured: Option<&Measurement>) -> Plan {
    let gpu = best_gpu(allowed);
    let pair = gpu.and_then(|g| sha_cpu(allowed).map(|c| (g, c)));
    if allowed.is_empty() {
        return Plan { solvers: vec![], hybrid: false, reason: "no solver build in the engine runs on this hardware".into() };
    }
    if !choice.is_auto() {
        if choice.0 == "hybrid" {
            if let Some((g, c)) = pair {
                return hybrid(g, c, "chosen by you".into());
            }
        } else if allowed.contains(&choice.0) {
            return single(&choice.0, "chosen by you".into());
        }
        // a choice this machine cannot honour falls through to auto, and says so
        let mut p = plan(allowed, &Choice::auto(), measured);
        p.reason = format!("your choice ({}) is not available here; {}", choice.0, p.reason);
        return p;
    }
    if let Some(m) = measured {
        // only figures of builds still allowed count
        let ok = |x: &Option<(String, f64)>| x.as_ref().filter(|(n, _)| allowed.contains(n)).cloned();
        let (mg, mc) = (ok(&m.gpu), ok(&m.cpu));
        let both = match (&mg, &mc, pair) {
            (Some((g, _)), Some((c, _)), Some((pg, pc))) if g == pg && c == pc => m.both,
            _ => None,
        };
        let mut best: Option<(f64, Plan)> = None;
        let mut offer = |rate: f64, p: Plan| {
            if best.as_ref().map_or(true, |(r, _)| rate > *r) {
                best = Some((rate, p));
            }
        };
        if let Some((g, r)) = &mg {
            offer(*r, single(g, format!("measured here: {}, the fastest", fmt_rate(*r))));
        }
        if let Some((c, r)) = &mc {
            offer(*r, single(c, format!("measured here: {}, the fastest", fmt_rate(*r))));
        }
        if let (Some(r), Some((g, c))) = (both, pair) {
            offer(r, hybrid(g, c, format!("measured here: {} with both at once, the fastest", fmt_rate(r))));
        }
        if let Some((_, p)) = best {
            return p;
        }
    }
    // not measured yet: upstream's measurements stand in
    if let Some(g) = gpu {
        if g == CUDA {
            return single(g, "NVIDIA GPU: far ahead of any CPU in upstream's measurements (not measured here yet)".into());
        }
        if let Some((g, c)) = pair {
            return hybrid(g, c, "Apple silicon: GPU and CPU at once was fastest in upstream's measurements (not measured here yet)".into());
        }
        return single(g, "the GPU build (not measured here yet)".into());
    }
    let c = best_cpu(allowed).expect("allowed is not empty");
    single(c, "no usable GPU: the best CPU build (not measured here yet)".into())
}

fn number_before(line: &str, marker: &str) -> Option<f64> {
    let head = line[..line.find(marker)?].trim_end();
    let tok = head.rsplit(|c: char| c.is_whitespace()).next()?;
    let digits: String = tok.chars().filter(|c| *c != ',').collect();
    if digits.is_empty() || !digits.chars().all(|c| c.is_ascii_digit()) {
        return None;
    }
    digits.parse().ok()
}

/// Parses `p2wsh rate --hybrid`: each build alone, and the sum of both at once.
pub fn parse_hybrid_rate(lines: &[String]) -> Measurement {
    let mut m = Measurement::default();
    let mut section = "";
    for line in lines {
        if line.contains("each alone") {
            section = "alone";
        } else if line.contains("both at once") {
            section = "both";
        } else if !line.starts_with(' ') {
            section = "";
        }
        let Some(rate) = number_before(line, " tries a second") else { continue };
        let name = line
            .split_whitespace()
            .find(|w| *w == "sum" || BUILDS.contains(w))
            .unwrap_or("");
        match (section, name) {
            ("alone", n) if is_gpu(n) => m.gpu = Some((n.to_string(), rate)),
            ("alone", n) if BUILDS.contains(&n) => m.cpu = Some((n.to_string(), rate)),
            ("both", "sum") => m.both = Some(rate),
            _ => {}
        }
    }
    m
}

/// Parses `p2wsh rate --solver X`: the first `  N tries a second (` line.
pub fn parse_single_rate(lines: &[String]) -> Option<f64> {
    lines
        .iter()
        .filter(|l| l.starts_with(' ') && l.contains(" tries a second ("))
        .find_map(|l| number_before(l, " tries a second ("))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::hw::Gpu;

    fn hw(os: &str, arch: &str, sha: bool, api: Option<&str>) -> HwInfo {
        HwInfo {
            os: os.into(),
            arch: arch.into(),
            cpu_brand: "test".into(),
            cores: 8,
            cpu_sha: sha,
            gpus: api.map(|a| Gpu { vendor: "v".into(), name: "g".into(), api: a.into(), memory: None }).into_iter().collect(),
        }
    }
    fn v(x: &[&str]) -> Vec<String> {
        x.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn runnable_by_hardware() {
        let mac = hw("macos", "aarch64", true, Some("metal"));
        assert!(runnable(&mac, METAL) && runnable(&mac, ARM_SHA) && runnable(&mac, CPU));
        assert!(!runnable(&mac, CUDA) && !runnable(&mac, X86_SHA));
        let lin = hw("linux", "x86_64", true, None);
        assert!(!runnable(&lin, CUDA), "a CUDA build in the bundle must not be used without an NVIDIA GPU");
        assert!(runnable(&lin, X86_SHA) && !runnable(&lin, METAL) && !runnable(&lin, ARM_SHA));
        let old = hw("windows", "x86_64", false, Some("cuda"));
        assert!(runnable(&old, CUDA) && !runnable(&old, X86_SHA) && runnable(&old, CPU));
    }

    #[test]
    fn allowed_needs_the_binary() {
        let d = std::env::temp_dir().join(format!("pqsb-core-test-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        for n in [CUDA, METAL, "search_cpu.exe"] {
            std::fs::write(d.join(n), b"").unwrap();
        }
        let mac = hw("macos", "aarch64", true, Some("metal"));
        assert_eq!(allowed(&d, &mac), v(&[METAL, CPU]));
        std::fs::remove_dir_all(&d).unwrap();
    }

    #[test]
    fn default_plans() {
        let p = plan(&v(&[METAL, ARM_SHA, CPU]), &Choice::auto(), None);
        assert!(p.hybrid && p.solvers == v(&[METAL, ARM_SHA]));
        let p = plan(&v(&[CUDA, X86_SHA, CPU]), &Choice::auto(), None);
        assert!(!p.hybrid && p.solvers == v(&[CUDA]));
        let p = plan(&v(&[X86_SHA, CPU]), &Choice::auto(), None);
        assert!(!p.hybrid && p.solvers == v(&[X86_SHA]));
        let p = plan(&v(&[CPU]), &Choice::auto(), None);
        assert_eq!(p.solvers, v(&[CPU]));
        let p = plan(&[], &Choice::auto(), None);
        assert!(p.solvers.is_empty() && !p.hybrid);
        assert_eq!(p.env()[0], ("PQSB_SOLVERS".to_string(), String::new()));
    }

    #[test]
    fn measured_plan_takes_the_fastest() {
        let a = v(&[METAL, ARM_SHA, CPU]);
        let mut m = Measurement {
            gpu: Some((METAL.into(), 57e6)),
            cpu: Some((ARM_SHA.into(), 85e6)),
            both: Some(141e6),
            seconds: 3.0,
            at: 0,
        };
        let p = plan(&a, &Choice::auto(), Some(&m));
        assert!(p.hybrid);
        m.both = Some(60e6);
        let p = plan(&a, &Choice::auto(), Some(&m));
        assert!(!p.hybrid && p.solvers == v(&[ARM_SHA]));
        // a measurement of a build no longer allowed is ignored
        let p = plan(&v(&[CPU]), &Choice::auto(), Some(&m));
        assert_eq!(p.solvers, v(&[CPU]));
    }

    #[test]
    fn choices() {
        let a = v(&[METAL, ARM_SHA, CPU]);
        let p = plan(&a, &Choice(CPU.into()), None);
        assert!(p.solvers == v(&[CPU]) && !p.hybrid);
        let p = plan(&a, &Choice("hybrid".into()), None);
        assert!(p.hybrid);
        let p = plan(&a, &Choice(CUDA.into()), None);
        assert!(p.hybrid && p.reason.contains("not available"));
        let p = plan(&v(&[CPU]), &Choice("hybrid".into()), None);
        assert!(!p.hybrid && p.solvers == v(&[CPU]));
    }

    const SAMPLE: &str = "search_metal and search_armsha_cpu (14 threads): the search of SegWit PQSB, on the lock of level 80, on this machine [measured]
  p2wsh
    each alone    search_metal         182,542,925 tries a second (491,040,468 tries in 2.69 s in the solver)
                  search_armsha_cpu    107,345,557 tries a second (366,048,349 tries in 3.41 s in the solver)
    both at once  search_metal         154,261,626 tries a second (547,628,774 tries in 3.55 s in the solver, one run; 85% of its rate alone)
                  search_armsha_cpu    115,794,457 tries a second (387,911,432 tries in 3.35 s in the solver, 12 run(s) inside that one, 94% of its time; 108% of its rate alone)
                  sum                  270,056,084 tries a second: 1.48 times search_metal alone, 1.48 times the faster of the two alone
                  search_metal took 0.05 s from its start to the start of its search
Expected time to sign on this machine with search_metal and search_armsha_cpu at once [estimate: the expected tries at the sum of the two rates measured at once]
  level 64   2^11.46 tries: 10 µs";

    #[test]
    fn parses_hybrid_rate() {
        let lines: Vec<String> = SAMPLE.lines().map(String::from).collect();
        let m = parse_hybrid_rate(&lines);
        assert_eq!(m.gpu, Some((METAL.to_string(), 182_542_925.0)));
        assert_eq!(m.cpu, Some((ARM_SHA.to_string(), 107_345_557.0)));
        assert_eq!(m.both, Some(270_056_084.0));
    }

    #[test]
    fn parses_single_rate() {
        let lines = v(&["search_cpu: the search of SegWit PQSB", "  42,100,000 tries a second (1 tries in 1 s)", "  level 64   2^11.46 tries: 10 µs"]);
        assert_eq!(parse_single_rate(&lines), Some(42_100_000.0));
        assert_eq!(parse_single_rate(&v(&["nothing"])), None);
    }
}
