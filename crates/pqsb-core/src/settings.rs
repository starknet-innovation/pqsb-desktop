//! The backend choice and this machine's measured rates, kept between runs.

use crate::backend::{Choice, Measurement};
use serde::{Deserialize, Serialize};
use std::path::PathBuf;

#[derive(Serialize, Deserialize, Clone, Debug, Default, PartialEq)]
pub struct Settings {
    #[serde(default)]
    pub choice: Choice,
    #[serde(default)]
    pub measurement: Option<Measurement>,
}

/// `PQSB_DESKTOP_CONFIG_DIR`, else the OS's config folder for this user.
pub fn config_dir() -> PathBuf {
    if let Some(d) = std::env::var_os("PQSB_DESKTOP_CONFIG_DIR") {
        return PathBuf::from(d);
    }
    let home = || PathBuf::from(std::env::var_os("HOME").or_else(|| std::env::var_os("USERPROFILE")).unwrap_or_default());
    let base = if cfg!(target_os = "macos") {
        home().join("Library").join("Application Support")
    } else if cfg!(target_os = "windows") {
        std::env::var_os("APPDATA").map(PathBuf::from).unwrap_or_else(|| home().join("AppData").join("Roaming"))
    } else {
        std::env::var_os("XDG_CONFIG_HOME").filter(|v| !v.is_empty()).map(PathBuf::from).unwrap_or_else(|| home().join(".config"))
    };
    base.join("pqsb-desktop")
}

/// Where the app keeps the vault files of the fast (unproven) locks: `fast-vaults` in the config folder, made on
/// first use and closed to other users. Vault files hold secrets.
pub fn fast_vaults_dir() -> crate::Result<PathBuf> {
    let d = config_dir().join("fast-vaults");
    std::fs::create_dir_all(&d).map_err(|e| format!("{}: {e}", d.display()))?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&d, std::fs::Permissions::from_mode(0o700)).map_err(|e| format!("{}: {e}", d.display()))?;
    }
    Ok(d)
}

pub fn path() -> PathBuf {
    config_dir().join("settings.json")
}

/// Missing or unreadable settings are the defaults: nothing here is a secret or worth failing for.
pub fn load() -> Settings {
    std::fs::read_to_string(path()).ok().and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
}

pub fn save(s: &Settings) -> crate::Result<()> {
    let p = path();
    std::fs::create_dir_all(p.parent().unwrap()).map_err(|e| format!("{}: {e}", p.display()))?;
    let tmp = p.with_extension("json.tmp");
    let text = serde_json::to_string_pretty(s).map_err(|e| e.to_string())?;
    std::fs::write(&tmp, text).map_err(|e| format!("{}: {e}", tmp.display()))?;
    std::fs::rename(&tmp, &p).map_err(|e| format!("{}: {e}", p.display()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_roundtrip_and_defaults() {
        let s: Settings = serde_json::from_str("{}").unwrap();
        assert!(s.choice.is_auto() && s.measurement.is_none());
        let s = Settings {
            choice: Choice("hybrid".into()),
            measurement: Some(Measurement { gpu: Some(("search_metal".into(), 1.0)), cpu: None, both: None, seconds: 3.0, at: 7 }),
        };
        let back: Settings = serde_json::from_str(&serde_json::to_string(&s).unwrap()).unwrap();
        assert_eq!(s, back);
    }
}
