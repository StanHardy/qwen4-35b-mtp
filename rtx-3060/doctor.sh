#!/usr/bin/env bash
# doctor.sh: check this machine for the RTX 3060 Qwen4-35B-A3B recipe before a build or download.
#
#   ./rtx-3060/doctor.sh                   check tools, GPU, VRAM, RAM and disk
#   ./rtx-3060/doctor.sh --json            same checks, one JSON object on stdout (exit 1 if any fail)
#   ./rtx-3060/doctor.sh --preset NAME     also show that preset's settings and how serve.sh would size it
#   ./rtx-3060/doctor.sh --help            show this help
#
# It checks git, curl, Python 3, CMake 3.18+, nvcc (CUDA 12.4+), a C++17 compiler, nvidia-smi against the VRAM
# limits in rtx-3060/card.conf, RAM against the limit there (reads /proc/meminfo, or Windows PowerShell) and free disk at
# the repo root (about 32 GB for the official model; 52.6 GB with the uncensored model too).
# It exits 0 when no check fails, 1 otherwise, and never loads a model or needs a GPU for --help.
set -u -o pipefail

PASS=0 WARN=0 FAIL=0 NOTE=0
JSON=0
PRESET_NAME=''
CHECKS=''

num() { local n=$1 out=''; while [ ${#n} -gt 3 ]; do out=",${n:${#n}-3}$out"; n=${n:0:${#n}-3}; done; printf '%s' "$n$out"; }

json_escape() {
  local s=$1
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\t'/\\t}
  s=${s//$'\r'/\\r}
  s=${s//$'\n'/\\n}
  printf '%s' "$s"
}

record() { # STATUS NAME MESSAGE
  local status=$1 name=$2 message=$3 pad item
  case $status in
    ok)   PASS=$((PASS + 1)); pad='ok    ' ;;
    warn) WARN=$((WARN + 1)); pad='warn  ' ;;
    fail) FAIL=$((FAIL + 1)); pad='fail  ' ;;
    note) NOTE=$((NOTE + 1)); pad='note  ' ;;
  esac
  if [ "$JSON" = 1 ]; then
    item="{\"name\":\"$(json_escape "$name")\",\"status\":\"$status\",\"message\":\"$(json_escape "$message")\"}"
    if [ -n "$CHECKS" ]; then CHECKS="$CHECKS,$item"; else CHECKS=$item; fi
  else
    printf '%s%s\n' "$pad" "$message"
  fi
}
ok()   { record ok "$1" "$2"; }
warn() { record warn "$1" "$2"; }
fail() { record fail "$1" "$2"; }
note() { record note "$1" "$2"; }

trim() {
  local s=$1
  s=${s#"${s%%[![:space:]]*}"}
  s=${s%"${s##*[![:space:]]}"}
  printf '%s' "$s"
}

# ver_ge VERSION MIN: true when VERSION is at least MIN, comparing dotted numbers.
ver_ge() {
  local v=$1 min=$2 x y i
  local IFS=.
  local -a a b
  read -r -a a <<< "$v"
  read -r -a b <<< "$min"
  for i in 0 1 2; do
    x=${a[i]:-0}
    y=${b[i]:-0}
    [[ $x =~ ^[0-9]+$ ]] || x=0
    [[ $y =~ ^[0-9]+$ ]] || y=0
    x=$((10#$x))
    y=$((10#$y))
    if ((x > y)); then return 0; fi
    if ((x < y)); then return 1; fi
  done
  return 0
}

while [ $# -gt 0 ]; do
  case $1 in
    --json) JSON=1 ;;
    --preset)
      [ $# -ge 2 ] && [ -n "$2" ] || { printf 'doctor.sh: --preset needs a name (see ./rtx-3060/doctor.sh --help)\n' >&2; exit 2; }
      PRESET_NAME=$2
      shift ;;
    -h|--help) sed -n '2,/^set -u -o pipefail$/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) printf 'doctor.sh: unknown argument: %s (see ./rtx-3060/doctor.sh --help)\n' "$1" >&2; exit 2 ;;
  esac
  shift
done

src=${BASH_SOURCE[0]//\\//}
case $src in
  */*) here_dir=${src%/*} ;;
  *)   here_dir=. ;;
esac
HERE=$(cd "$here_dir" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
CARD_FILE="$HERE/card.conf"
if [ ! -r "$CARD_FILE" ]; then
  printf "doctor.sh: can't read %s\n" "$CARD_FILE" >&2
  exit 2
fi
# shellcheck source=rtx-3060/card.conf
. "$CARD_FILE"
CACHE_LIB="$HERE/moe-cache.sh"
if [ ! -r "$CACHE_LIB" ]; then
  printf "doctor.sh: can't read %s\n" "$CACHE_LIB" >&2
  exit 2
fi
# shellcheck source=rtx-3060/moe-cache.sh
. "$CACHE_LIB"
WINDOWS=0
case ${OSTYPE:-} in msys*|cygwin*|win32*) WINDOWS=1 ;; esac

# git and curl
if command -v git >/dev/null 2>&1; then
  ok git "git: $(command -v git)"
else
  fail git "git not found: install git and put it on PATH"
fi
if command -v curl >/dev/null 2>&1; then
  ok curl "curl: $(command -v curl)"
else
  fail curl "curl not found: install curl and put it on PATH"
fi

# Python 3: python3 or python
PY='' PY_VER='' PY_SEEN=''
for p in python3 python; do
  if command -v "$p" >/dev/null 2>&1; then
    out=$("$p" --version 2>&1 || true)
    first=${out%%$'\n'*}
    if [[ $first =~ ([0-9]+)\.([0-9]+) ]] && [ "${BASH_REMATCH[1]}" -ge 3 ]; then
      PY=$p
      PY_VER="${BASH_REMATCH[1]}.${BASH_REMATCH[2]}"
      break
    fi
    PY_SEEN="$p reports: $first"
  fi
done
if [ -n "$PY" ]; then
  ok python "python: $PY $PY_VER"
elif [ -n "$PY_SEEN" ]; then
  fail python "Python 3 not found ($PY_SEEN): install Python 3 and put python3 or python on PATH"
else
  fail python "Python 3 not found: install Python 3 and put python3 or python on PATH"
fi

# CMake 3.18 or newer
if command -v cmake >/dev/null 2>&1; then
  out=$(cmake --version 2>&1 || true)
  first=${out%%$'\n'*}
  if [[ $first =~ version\ ([0-9]+(\.[0-9]+)+) ]]; then
    v=${BASH_REMATCH[1]}
    if ver_ge "$v" 3.18; then
      ok cmake "cmake: $v"
    else
      fail cmake "cmake $v is too old: need 3.18 or newer (pip install -U cmake works)"
    fi
  else
    fail cmake "cmake: can't read its version ($first): need 3.18 or newer"
  fi
else
  fail cmake "cmake not found: install CMake 3.18 or newer (pip install cmake works)"
fi

# nvcc: PATH first, then the usual CUDA folders like build.sh
NVCC=''
if command -v nvcc >/dev/null 2>&1; then
  NVCC=$(command -v nvcc)
else
  for d in /usr/local/cuda/bin /usr/local/cuda-*/bin /opt/cuda/bin; do
    if [ -x "$d/nvcc" ]; then NVCC="$d/nvcc"; break; fi
  done
fi
if [ -z "$NVCC" ]; then
  fail nvcc "nvcc not found: install the CUDA toolkit 12.4 or newer, or add its bin folder to PATH"
else
  out=$("$NVCC" --version 2>&1 || true)
  if [[ $out =~ release\ ([0-9]+)\.([0-9]+) ]]; then
    v="${BASH_REMATCH[1]}.${BASH_REMATCH[2]}"
    if ver_ge "$v" 12.4; then
      ok nvcc "nvcc: $v ($NVCC)"
    else
      fail nvcc "nvcc $v is too old: the branch needs CUDA 12.4 or newer ($NVCC)"
    fi
  else
    fail nvcc "nvcc: can't read its release from $NVCC --version (need CUDA 12.4 or newer)"
  fi
fi

# C++ compiler. CMake can find MSVC even when cl is not on PATH on Windows, so also ask vswhere.
CXX=''
for c in c++ g++ clang++ cl cl.exe; do
  if command -v "$c" >/dev/null 2>&1; then CXX=$c; break; fi
done
if [ -n "$CXX" ]; then
  ok compiler "C++ compiler: $CXX ($(command -v "$CXX"))"
else
  VS=''
  check_vswhere() {
    local out
    [ -x "$1" ] || return 1
    out=$("$1" -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath 2>/dev/null || true)
    out=${out//$'\r'/}
    [ -n "$out" ]
  }
  if [ -n "${QWEN4_DOCTOR_VSWHERE:-}" ]; then
    if check_vswhere "$QWEN4_DOCTOR_VSWHERE"; then VS=$QWEN4_DOCTOR_VSWHERE; fi
  elif [ "$WINDOWS" = 1 ]; then
    for v in "/c/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe" \
             "/c/Program Files/Microsoft Visual Studio/Installer/vswhere.exe"; do
      if check_vswhere "$v"; then VS=$v; break; fi
    done
  fi
  if [ -n "$VS" ]; then
    ok compiler "C++ compiler: MSVC (Visual Studio Build Tools found by vswhere; CMake finds it, cl is just not on PATH)"
  elif [ "$WINDOWS" = 1 ]; then
    fail compiler "C++ compiler not found on PATH (c++, g++, clang++, cl): install Visual Studio Build Tools with the C++ workload (CMake finds MSVC via vswhere even when cl is not on PATH), or install MinGW g++"
  else
    fail compiler "C++ compiler not found on PATH (c++, g++, clang++, cl): install a C++17 compiler (build-essential, Xcode command line tools, or your distro's g++)"
  fi
fi

# GPU and free VRAM
GFREE=''
if ! command -v nvidia-smi >/dev/null 2>&1; then
  fail gpu "nvidia-smi not found: install the NVIDIA driver and put nvidia-smi on PATH"
else
  out=$(nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader,nounits 2>/dev/null || true)
  first=${out%%$'\n'*}
  if [ -z "$out" ] || [ -z "$first" ]; then
    fail gpu "nvidia-smi sees no GPU: check the NVIDIA driver (nvidia-smi shows what holds the card)"
  else
    IFS=, read -r gname gtotal gfree _ <<< "$first"
    gname=$(trim "$gname")
    gtotal=${gtotal// /}
    gfree=${gfree// /}
    if ! [[ $gfree =~ ^[0-9]+$ ]] || ! [[ $gtotal =~ ^[0-9]+$ ]]; then
      fail gpu "nvidia-smi gave no usable VRAM numbers: $first"
    else
      GFREE=$gfree
      if [ "$gfree" -lt "$MIN_FREE_VRAM_MIB" ]; then
        fail gpu "GPU: $gname, $gfree MiB free of $gtotal MiB: the presets need about $(num "$WARN_FREE_VRAM_MIB") MiB; close what holds the card (nvidia-smi shows it)"
      elif [ "$gfree" -lt "$WARN_FREE_VRAM_MIB" ]; then
        warn gpu "GPU: $gname, $gfree MiB free of $gtotal MiB: below the $(num "$WARN_FREE_VRAM_MIB") MiB the presets want; serve.sh shrinks the MoE cache and speed drops (a monitor on the card also takes VRAM)"
      else
        ok gpu "GPU: $gname, $gfree MiB free of $gtotal MiB"
      fi
    fi
  fi
fi

# System RAM: /proc/meminfo on Linux, or Windows PowerShell/wmic when MemAvailable is absent
MEMINFO=${QWEN4_DOCTOR_MEMINFO:-/proc/meminfo}
MEM_KB='' MEM_READ=0 MEM_MIB=''
if [ -r "$MEMINFO" ]; then
  MEM_READ=1
  while IFS=: read -r key value; do
    if [ "$key" = "MemAvailable" ]; then
      IFS=' ' read -r MEM_KB _ <<< "$value"
      break
    fi
  done < "$MEMINFO"
fi
if ! [[ ${MEM_KB:-} =~ ^[0-9]+$ ]] && { [ "$MEM_READ" = 1 ] || [ "$MEMINFO" = "/proc/meminfo" ]; }; then
  if command -v powershell.exe >/dev/null 2>&1; then
    out=$(powershell.exe -NoProfile -NonInteractive -Command '(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory' 2>/dev/null || true)
    out=${out//$'\r'/}
    out=${out//[[:space:]]/}
    if [[ $out =~ ^[0-9]+$ ]]; then MEM_KB=$out; fi
  fi
  if ! [[ ${MEM_KB:-} =~ ^[0-9]+$ ]] && command -v wmic.exe >/dev/null 2>&1; then
    out=$(wmic.exe OS get FreePhysicalMemory /Value 2>/dev/null || true)
    out=${out//$'\r'/}
    if [[ $out =~ FreePhysicalMemory=([0-9]+) ]]; then MEM_KB=${BASH_REMATCH[1]}; fi
  fi
fi
if [[ ${MEM_KB:-} =~ ^[0-9]+$ ]]; then
  MEM_MIB=$((MEM_KB / 1024))
  if [ "$MEM_MIB" -lt "$MIN_RAM_AVAIL_MIB" ]; then
    warn ram "RAM: $MEM_MIB MiB available: below $(num "$MIN_RAM_AVAIL_MIB") MiB; the server takes about 19 GB after the start and up to 28 GB after long prompts (32 GB is the floor)"
  else
    ok ram "RAM: $MEM_MIB MiB available"
  fi
elif [ "$MEM_READ" = 1 ]; then
  note ram "RAM skipped: no MemAvailable line in $MEMINFO (32 GB RAM is the floor)"
else
  note ram "RAM skipped: $MEMINFO is not readable (on Windows check 32 GB RAM yourself; the server needs 32 GB)"
fi

# The chosen preset, if any: static settings and how serve.sh would size the MoE cache.
if [ -n "$PRESET_NAME" ]; then
  if [ -z "$PY" ]; then
    fail preset "preset $PRESET_NAME: Python 3 is needed to read presets.conf"
  elif [ ! -f "$ROOT/presets.py" ]; then
    fail preset "preset $PRESET_NAME: presets.py not found in $ROOT"
  else
    info=$("$PY" "$ROOT/presets.py" --json --name "$PRESET_NAME" 2>&1) && info_ok=1 || info_ok=0
    if [ "$info_ok" != 1 ]; then
      fail preset "preset $PRESET_NAME: $(trim "$info")"
    else
      fields=$("$PY" -c 'import json, sys; d = json.loads(sys.argv[1]); print(d["ctx"], d["kv"], d["nmax"], d["batch"], d["cache"], d["fast_cache"], d["fast_batch"])' "$info" 2>/dev/null) || fields=''
      if [ -z "$fields" ]; then
        fail preset "preset $PRESET_NAME: can't read preset data from presets.py"
      else
        read -r pctx pkv pnmax pbatch pcache pfast_cache pfast_batch <<< "$fields"
        preset_status=ok
        if [ "$pbatch" = 0 ]; then pbat="llama.cpp default batch"; else pbat="batch -b/-ub $pbatch"; fi
        preset_msg="preset $PRESET_NAME: $(num "$pctx") window, $pkv KV cache, MTP n-max $pnmax, $pbat, MoE cache $(num "$pcache") MiB"
        if [ "$pfast_cache" -gt 0 ]; then
          preset_msg="$preset_msg, fast-prefill $(num "$pfast_cache") MiB cache with -b/-ub $(num "$pfast_batch")"
        fi
        if [[ ${GFREE:-} =~ ^[0-9]+$ ]]; then
          if [ "$GFREE" -lt "$MIN_FREE_VRAM_MIB" ]; then
            preset_msg="$preset_msg; $(num "$GFREE") MiB free VRAM is below the $(num "$MIN_FREE_VRAM_MIB") MiB minimum so serve.sh will refuse to start"
            preset_status=fail
          elif moe_cache_shrinks "$GFREE"; then
            pcache_adj=$(moe_cache_size "$pcache" "$GFREE")
            preset_msg="$preset_msg; $(num "$GFREE") MiB free VRAM makes serve.sh shrink the MoE cache to $(num "$pcache_adj") MiB (speed drops)"
            if [ "$pfast_cache" -gt 0 ]; then
              pfast_adj=$(moe_cache_size "$pfast_cache" "$GFREE")
              preset_msg="$preset_msg; the fast-prefill cache shrinks to $(num "$pfast_adj") MiB"
            fi
            [ "$preset_status" = ok ] && preset_status=warn
          else
            preset_msg="$preset_msg; $(num "$GFREE") MiB free VRAM keeps the MoE cache at $(num "$pcache") MiB"
            if [ "$pfast_cache" -gt 0 ]; then
              preset_msg="$preset_msg and the fast-prefill cache at $(num "$pfast_cache") MiB"
            fi
          fi
        else
          preset_msg="$preset_msg; free VRAM is unknown so the cache size was not checked"
          [ "$preset_status" = ok ] && preset_status=note
        fi
        if [[ ${MEM_MIB:-} =~ ^[0-9]+$ ]]; then
          if [ "$MEM_MIB" -lt "$MIN_RAM_AVAIL_MIB" ]; then
            preset_msg="$preset_msg; $(num "$MEM_MIB") MiB RAM available is below the $(num "$MIN_RAM_AVAIL_MIB") MiB warning so serve.sh will warn and may swap"
            [ "$preset_status" = fail ] || preset_status=warn
          fi
        else
          preset_msg="$preset_msg; RAM available is unknown"
        fi
        record "$preset_status" preset "$preset_msg"
      fi
    fi
  fi
fi

# Free disk at the repo root: about 32 GB for the official model, 52.6 GB with the uncensored model too.
NEED_KB=$((32000000000 / 1024))
if command -v df >/dev/null 2>&1; then
  df_out=$(df -Pk "$ROOT" 2>/dev/null || true)
  FREE_KB=''
  line_no=0
  while read -r fs blocks used avail cap mount; do
    line_no=$((line_no + 1))
    if [ "$line_no" = 2 ]; then FREE_KB=$avail; break; fi
  done <<< "$df_out"
  if ! [[ ${FREE_KB:-} =~ ^[0-9]+$ ]]; then
    fail disk "disk: can't read free space at $ROOT (df -Pk failed)"
  else
    FREE_GB=$((FREE_KB * 1024 / 1000000000))
    if [ "$FREE_KB" -lt "$NEED_KB" ]; then
      fail disk "disk: ${FREE_GB} GB free at $ROOT: need about 32 GB for the official model plus space for the llama.cpp build (52.6 GB with the uncensored model too)"
    else
      ok disk "disk: ${FREE_GB} GB free at $ROOT (official model needs about 32 GB; both models need 52.6 GB)"
    fi
  fi
else
  fail disk "df not found: check free disk at $ROOT yourself (need about 32 GB; 52.6 GB with the uncensored model too)"
fi

if [ "$JSON" = 1 ]; then
  if [ "$FAIL" -gt 0 ]; then OK=false; else OK=true; fi
  printf '{"ok":%s,"ok_count":%d,"warn_count":%d,"note_count":%d,"fail_count":%d,"checks":[%s]}\n' \
    "$OK" "$PASS" "$WARN" "$NOTE" "$FAIL" "$CHECKS"
  if [ "$FAIL" -gt 0 ]; then exit 1; fi
  exit 0
fi
printf '\n%d ok, %d warning(s), %d failed\n' "$PASS" "$WARN" "$FAIL"
if [ "$FAIL" -gt 0 ]; then
  printf 'doctor.sh: fix the failed checks above, then run ./rtx-3060/doctor.sh again\n' >&2
  exit 1
fi
printf 'doctor.sh: ready for ./rtx-3060/build.sh and ./rtx-3060/download.sh\n'
