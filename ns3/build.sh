#!/usr/bin/env bash
# "release" profile (-O3, no -march=native): the binary runs on any x86-64 runner.
# Builds ns-3.32 with LENA-NB (NB-IoT) and the Winner+ propagation model, plus the
# patch-download scenario. Tested target: Ubuntu 20.04 (gcc 9). Run from this folder.
set -euo pipefail
LENA_COMMIT=709a3300c0ff467594d7ad8289b38929312a9c89     # tudo-cni/ns3-lena-nb, 12 May 2025
WINNER_COMMIT=29381fbb96162ef26b525e8fadf161b4495e9c47   # tudo-cni/ns3-propagation-winner-plus, 24 May 2023
HERE="$(cd "$(dirname "$0")" && pwd)"
WORK="${NS3_WORK:-$HERE/work}"
NS3="$WORK/ns-allinone-3.32/ns-3.32"
mkdir -p "$WORK"; cd "$WORK"

if [ ! -d "$NS3" ]; then
  wget -q https://www.nsnam.org/releases/ns-allinone-3.32.tar.bz2
  tar xjf ns-allinone-3.32.tar.bz2
  rm ns-allinone-3.32.tar.bz2
fi

fetch () { # repo commit dest
  rm -rf "$3"; git init -q "$3"; git -C "$3" remote add origin "$1"
  git -C "$3" fetch -q --depth 1 origin "$2"; git -C "$3" checkout -q FETCH_HEAD; rm -rf "$3/.git"
}
if [ ! -f "$NS3/src/lte/.lena-$LENA_COMMIT" ]; then
  fetch https://github.com/tudo-cni/ns3-lena-nb.git "$LENA_COMMIT" "$NS3/src/lte"
  touch "$NS3/src/lte/.lena-$LENA_COMMIT"
fi
if [ ! -f "$NS3/src/propagation/.winner-$WINNER_COMMIT" ]; then
  fetch https://github.com/tudo-cni/ns3-propagation-winner-plus.git "$WINNER_COMMIT" "$NS3/src/propagation"
  touch "$NS3/src/propagation/.winner-$WINNER_COMMIT"
fi

# Local fixes to LENA-NB, each documented at the top of its patch file.
for pf in "$HERE"/patches/*.patch; do
  mark="$NS3/src/lte/.applied-$(basename "$pf")"
  if [ ! -f "$mark" ]; then
    patch -d "$NS3/src/lte" -p1 -s < "$pf"
    touch "$mark"
  fi
done

cp "$HERE/patch-download.cc" "$NS3/scratch/patch-download.cc"
cd "$NS3"
[ -f build/c4che/_cache.py ] || ./waf configure -d release --disable-python --disable-tests --disable-examples --disable-werror
./waf build -j"$(nproc)"
grep -E "^CXXFLAGS" build/c4che/_cache.py || true
echo "BUILD OK: $NS3"
