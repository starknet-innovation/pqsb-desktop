//! Which levels have a Lean-checked forgery bound. The table is `lean/coverage.json`, built in.
//!
//! "Lean-checked" is about the level's parameters and their bound, in upstream's `pqsb-lean`.
//! It is never about the Bitcoin scripts, the solvers or this app.

use serde::{Deserialize, Serialize};

pub const COVERAGE_JSON: &str = include_str!("../../../lean/coverage.json");

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Level {
    pub lock: String,
    pub level: u32,
    /// "lean" or "none"
    pub status: String,
    #[serde(default)]
    pub theorems: Vec<String>,
    #[serde(default)]
    pub note: String,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Optimized {
    pub status: String,
    #[serde(default)]
    pub note: String,
}

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Coverage {
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub what_is_checked: String,
    pub levels: Vec<Level>,
    pub optimized: Optimized,
    /// anything else the file carries (pinned commits, how it was checked)
    #[serde(flatten)]
    pub extra: serde_json::Map<String, serde_json::Value>,
}

impl Coverage {
    pub fn lookup(&self, lock: &str, level: u32) -> Option<&Level> {
        self.levels.iter().find(|l| l.lock == lock && l.level == level)
    }
    /// True only for a level the table marks "lean". An unknown level is not covered.
    pub fn is_lean(&self, lock: &str, level: u32) -> bool {
        self.lookup(lock, level).is_some_and(|l| l.status == "lean")
    }
}

pub fn coverage() -> crate::Result<Coverage> {
    serde_json::from_str(COVERAGE_JSON).map_err(|e| format!("lean/coverage.json: {e}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn table_loads_and_is_conservative() {
        let c = coverage().unwrap();
        assert!(c.is_lean("segwit", 80));
        assert!(c.is_lean("legacy", 124));
        assert!(!c.is_lean("segwit", 77));
        assert!(!c.is_lean("segwit", 81), "an unknown level is not covered");
        assert!(!c.is_lean("optimized", 80));
        assert_ne!(c.optimized.status, "lean");
        for l in &c.levels {
            assert!(l.status == "lean" || l.status == "none", "{l:?}");
            assert_eq!(l.status == "lean", !l.theorems.is_empty(), "a covered level names its theorems: {l:?}");
        }
    }
}
