//! What this machine has: CPU, its SHA-256 instructions, and GPUs a solver build can use.

use serde::{Deserialize, Serialize};
use std::process::{Command, Stdio};

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Gpu {
    pub vendor: String,
    pub name: String,
    /// "metal" or "cuda"
    pub api: String,
    pub memory: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct HwInfo {
    pub os: String,
    pub arch: String,
    pub cpu_brand: String,
    pub cores: usize,
    /// x86-64 SHA extensions or ARMv8 sha2
    pub cpu_sha: bool,
    pub gpus: Vec<Gpu>,
}

impl HwInfo {
    pub fn has_nvidia(&self) -> bool {
        self.gpus.iter().any(|g| g.api == "cuda")
    }
    pub fn has_metal(&self) -> bool {
        self.gpus.iter().any(|g| g.api == "metal")
    }
}

fn run(cmd: &str, args: &[&str]) -> Option<String> {
    let out = Command::new(cmd)
        .args(args)
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&out.stdout).trim().to_string())
}

fn cpu_sha() -> bool {
    #[cfg(target_arch = "x86_64")]
    {
        return std::arch::is_x86_feature_detected!("sha");
    }
    #[cfg(target_arch = "aarch64")]
    {
        return std::arch::is_aarch64_feature_detected!("sha2");
    }
    #[allow(unreachable_code)]
    false
}

fn cpu_brand() -> String {
    if cfg!(target_os = "macos") {
        if let Some(s) = run("sysctl", &["-n", "machdep.cpu.brand_string"]) {
            if !s.is_empty() {
                return s;
            }
        }
    }
    if cfg!(target_os = "linux") {
        if let Ok(text) = std::fs::read_to_string("/proc/cpuinfo") {
            if let Some(b) = brand_from_cpuinfo(&text) {
                return b;
            }
        }
    }
    if cfg!(target_os = "windows") {
        if let Ok(s) = std::env::var("PROCESSOR_IDENTIFIER") {
            return s;
        }
    }
    std::env::consts::ARCH.to_string()
}

pub(crate) fn brand_from_cpuinfo(text: &str) -> Option<String> {
    text.lines()
        .find(|l| l.starts_with("model name") || l.starts_with("Model"))
        .and_then(|l| l.split_once(':'))
        .map(|(_, v)| v.trim().to_string())
        .filter(|v| !v.is_empty())
}

/// `nvidia-smi --query-gpu=name,memory.total --format=csv,noheader`, one card a line.
pub(crate) fn parse_nvidia_smi(out: &str) -> Vec<Gpu> {
    out.lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .map(|l| {
            let (name, mem) = match l.split_once(',') {
                Some((n, m)) => (n.trim(), Some(m.trim().to_string())),
                None => (l, None),
            };
            Gpu { vendor: "NVIDIA".into(), name: name.to_string(), api: "cuda".into(), memory: mem }
        })
        .collect()
}

fn nvidia() -> Vec<Gpu> {
    if cfg!(target_os = "macos") {
        return vec![];
    }
    run("nvidia-smi", &["--query-gpu=name,memory.total", "--format=csv,noheader"])
        .map(|s| parse_nvidia_smi(&s))
        .unwrap_or_default()
}

pub fn detect() -> HwInfo {
    let brand = cpu_brand();
    let mut gpus = vec![];
    if cfg!(all(target_os = "macos", target_arch = "aarch64")) {
        gpus.push(Gpu { vendor: "Apple".into(), name: format!("{brand} GPU"), api: "metal".into(), memory: None });
    }
    gpus.extend(nvidia());
    HwInfo {
        os: std::env::consts::OS.to_string(),
        arch: std::env::consts::ARCH.to_string(),
        cpu_brand: brand,
        cores: std::thread::available_parallelism().map(|n| n.get()).unwrap_or(1),
        cpu_sha: cpu_sha(),
        gpus,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nvidia_lines() {
        let g = parse_nvidia_smi("NVIDIA GeForce RTX 5090, 32607 MiB\n\nTesla T4, 15360 MiB\n");
        assert_eq!(g.len(), 2);
        assert_eq!(g[0].name, "NVIDIA GeForce RTX 5090");
        assert_eq!(g[0].memory.as_deref(), Some("32607 MiB"));
        assert_eq!(g[1].api, "cuda");
        assert!(parse_nvidia_smi("").is_empty());
    }

    #[test]
    fn cpuinfo_brand() {
        let t = "processor\t: 0\nmodel name\t: Intel(R) Xeon(R) CPU @ 2.10GHz\nflags\t: sha_ni\n";
        assert_eq!(brand_from_cpuinfo(t).as_deref(), Some("Intel(R) Xeon(R) CPU @ 2.10GHz"));
        assert_eq!(brand_from_cpuinfo("nothing"), None);
    }

    #[test]
    fn detect_does_not_fail() {
        let h = detect();
        assert!(h.cores >= 1);
        assert!(!h.os.is_empty());
    }
}
