//! pqsbctl: the core without the window, for checks.
//!
//!   pqsbctl hw                  what this machine has
//!   pqsbctl backend             the builds, the ones allowed here, and the plan
//!   pqsbctl set CHOICE          auto | hybrid | a build's name
//!   pqsbctl benchmark [SECS]    measure, keep the figures, take the fastest
//!   pqsbctl state               GET /api/state through the bridge
//!   pqsbctl coverage            the Lean coverage table

use pqsb_core::{backend::Choice, engine::{Engine, EnginePaths}, hw, lean};

fn show<T: serde::Serialize>(v: &T) {
    println!("{}", serde_json::to_string_pretty(v).unwrap());
}

fn run() -> Result<(), String> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let cmd = args.first().map(String::as_str).unwrap_or("");
    match cmd {
        "hw" => show(&hw::detect()),
        "coverage" => show(&lean::coverage()?),
        "backend" | "set" | "benchmark" | "state" => {
            let engine = Engine::new(EnginePaths::locate(None)?, "tauri://localhost");
            match cmd {
                "backend" => {
                    show(&engine.paths);
                    show(&engine.status())
                }
                "set" => show(&engine.set_choice(Choice(args.get(1).cloned().unwrap_or_default()))?),
                "benchmark" => {
                    let secs = args.get(1).and_then(|s| s.parse().ok()).unwrap_or(5.0);
                    let st = engine.benchmark(secs, &mut |l| eprintln!("{l}"))?;
                    show(&st)
                }
                _ => {
                    let b = engine.bridge()?;
                    eprintln!("ready: {}", b.ready);
                    let r = engine.request("GET", "/api/state", None)?;
                    eprintln!("status {} {}", r.status, r.content_type);
                    println!("{}", r.body);
                    if r.status != 200 {
                        return Err(format!("/api/state answered {}", r.status));
                    }
                }
            }
        }
        _ => return Err("usage: pqsbctl hw | backend | set CHOICE | benchmark [SECONDS] | state | coverage".into()),
    }
    Ok(())
}

fn main() {
    if let Err(e) = run() {
        eprintln!("pqsbctl: {e}");
        std::process::exit(1);
    }
}
