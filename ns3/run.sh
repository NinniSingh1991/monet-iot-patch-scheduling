#!/usr/bin/env bash
# Runs one patch-download scenario. Usage: ./run.sh <tag> [ns-3 arguments...]
# Output goes to results/ns3/<tag>_patch.csv and <tag>_Energy.log (+ RRC/MAC logs).
# GDB=1 runs it under gdb and prints a backtrace if it crashes.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
NS3="${NS3_WORK:-$HERE/work}/ns-allinone-3.32/ns-3.32"
OUT="$(cd "$HERE/.." && pwd)/results/ns3"
mkdir -p "$OUT"
tag="$1"; shift
cd "$NS3"   # LENA-NB reads src/lte/csv/*.csv relative to the ns-3 root
start=$(date +%s)
BIN="$NS3/build/scratch/patch-download"
export LD_LIBRARY_PATH="$NS3/build/lib:${LD_LIBRARY_PATH:-}"
if [ "${GDB:-0}" = "1" ]; then
  gdb -q -batch -ex run -ex bt -ex quit --args "$BIN" --outDir="$OUT" --tag="$tag" "$@" 2>&1 | tail -60
  rc=0
else
  # WRAP: optional command prefix (setarch -R, valgrind) set by the workflow.
  ${WRAP:-} "$BIN" --outDir="$OUT" --tag="$tag" "$@"; rc=$?
fi
# Per-subframe spectral logs are not used and run to millions of lines.
rm -f "$OUT/${tag}_Spectral_Downlink.log" "$OUT/${tag}_Spectral_Uplink.log"
echo "$tag,$(( $(date +%s) - start )),$rc,$*" >> "$OUT/wallclock.csv"
exit $rc
