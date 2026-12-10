#!/usr/bin/env bash
# Build only our worker in an existing, pinned upstream akars checkout.
set -euo pipefail
studio_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
akars_root="$(realpath -- "${1:?Usage: build-worker.sh /path/to/akars}")"
expected=fc15c583849a84126a24660e97e983fbf327ff69
actual="$(git -C "$akars_root" rev-parse HEAD)"
[[ "$actual" == "$expected" ]] || { echo 'Upstream commit mismatch' >&2; exit 1; }
destination="$akars_root/src/bin/aka-infer-worker.rs"
mkdir -p "$akars_root/src/bin"
if [[ -f "$destination" ]] && ! cmp -s "$studio_root/worker/aka-infer-worker.rs" "$destination"; then
  echo 'A different worker source exists; preserve it before continuing.' >&2
  exit 1
fi
cp "$studio_root/worker/aka-infer-worker.rs" "$destination"
cd "$akars_root"
# The bundled worker uses the standard musl loader verified on our SD baseline.
export CARGO_TARGET_RISCV64GC_UNKNOWN_LINUX_MUSL_RUSTFLAGS='-C target-feature=-crt-static -C link-arg=-Wl,--dynamic-linker=/lib/ld-musl-riscv64.so.1'
AKARS_LINK_SG2002=1 cargo build --locked --release --target riscv64gc-unknown-linux-musl --bin aka-infer-worker
cp target/riscv64gc-unknown-linux-musl/release/aka-infer-worker "$studio_root/aka-infer-worker"
sha256sum "$studio_root/aka-infer-worker"
