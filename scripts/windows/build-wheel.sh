#!/usr/bin/env bash
# Cross-builds the openjarvis_rust wheel for Windows (x86_64-pc-windows-msvc) on Linux.
# maturin hands MSVC targets to cargo-xwin, which fetches the Windows SDK on first use.
# Needs cargo-xwin, maturin, clang, lld and llvm on PATH, and the rustup target installed.
# -i python3.12: maturin cannot find an interpreter for a foreign target.
# abi3-py310: one wheel (cp310-abi3) for every Python from 3.10 up, so the app uses the PC's own.
# Usage: scripts/windows/build-wheel.sh [OUT_DIR]   (default: dist/windows-wheel)
set -euo pipefail
export PATH="$HOME/.cargo/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:-$root/dist/windows-wheel}"
mkdir -p "$out"
cd "$root"
maturin build --release --target x86_64-pc-windows-msvc \
  -i python3.12 --features pyo3/abi3-py310 --manifest-path rust/crates/openjarvis-python/Cargo.toml --out "$out"
wheel="$(ls -t "$out"/openjarvis_rust-*-abi3-win_amd64.whl | head -1)"
unzip -l "$wheel" | grep '\.pyd$' >/dev/null || { echo "no .pyd in $wheel" >&2; exit 1; }
echo "$wheel"
