#!/usr/bin/env bash
# Builds the openjarvis_rust wheel for Linux x86_64 (the guest installer bundles it).
# abi3-py310: one wheel (cp310-abi3) for every Python from 3.10 up, so the app uses the PC's own.
# --compatibility linux: no manylinux audit, so the wheel needs a glibc as new as this box's;
# build on the oldest distro you ship to.
# maturin comes from PATH, else `uvx maturin`.
# Usage: scripts/linux/build-wheel.sh [OUT_DIR]   (default: dist/linux-wheel)
set -euo pipefail
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:$PATH"
root="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:-$root/dist/linux-wheel}"
mkdir -p "$out"
cd "$root"
if command -v maturin >/dev/null; then mat=(maturin); else mat=(uvx maturin); fi
"${mat[@]}" build --release --compatibility linux --features pyo3/abi3-py310 \
  --manifest-path rust/crates/openjarvis-python/Cargo.toml --out "$out"
wheel="$(ls -t "$out"/openjarvis_rust-*-abi3-linux_x86_64.whl | head -1)"
unzip -l "$wheel" | grep '\.so$' >/dev/null || { echo "no .so in $wheel" >&2; exit 1; }
echo "$wheel"
