fn main() {
    // Every command is named here, so each needs a permission in capabilities/: nothing is callable by default.
    let commands = &[
        "hw_info",
        "backend_status",
        "backend_set",
        "backend_benchmark",
        "lean_coverage",
        "build_info",
        "vaults_url",
        "opt_info",
        "opt_run",
        "opt_vaults",
        "opt_wallet",
    ];
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(commands)),
    )
    .expect("tauri-build failed");
}
