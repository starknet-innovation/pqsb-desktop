//! PQSB Desktop core: what this machine can run, which solver build signs, and the bridge to the
//! pinned upstream engine. Nothing here implements PQSB cryptography: the locks, the searches and
//! the checks are upstream's code, run unchanged.

pub mod backend;
pub mod engine;
pub mod hw;
pub mod lean;
pub mod settings;

pub type Result<T> = std::result::Result<T, String>;
