#!/usr/bin/env bash
# serve.sh: Qwen4-35B-A3B on a 12 GB RTX 3060 with the patched llama.cpp from rtx-3060/build.sh, MTP on. The experts
# live in system RAM and the MoE cache keeps the ones in use on the card, so it needs about 32 GB of RAM.
#
#   ./rtx-3060/serve.sh           serve the uncensored model with the default preset (first row of rtx-3060/presets.conf)
#   ./rtx-3060/serve.sh PRESET    serve a preset from rtx-3060/presets.conf (listed by --help)
#   ./rtx-3060/serve.sh --uncensored   the uncensored model with any preset (the default; ./rtx-3060/download.sh --uncensored gets it)
#   ./rtx-3060/serve.sh --official    the official model with any preset (./rtx-3060/download.sh gets it)
#   ./rtx-3060/serve.sh --stock   the same preset with every switch off (LLAMA_SERVER=<stock llama-server> runs stock)
#   ./rtx-3060/serve.sh --fast-prefill  use the fast-prefill MoE cache and batch size on a preset that supports it
#   ./rtx-3060/serve.sh --dry-run  print the resolved settings and full command, then exit without starting
#   ./rtx-3060/serve.sh --dry-run --json  same settings as one JSON object for scripts
#
# Options: --uncensored, --official, --stock, --no-mtp, --n-max N, --threads N (default min(nproc, 8)), --no-bs, --cache MIB (the MoE cache on
#          the card, sized to the free VRAM by default), --fast-prefill (on presets with a fast-prefill cache: that base cache
#          shrinks with free VRAM unless --cache is given, plus the fast-prefill batch size before extra args), --dry-run, --json (with --dry-run),
#          --start-timeout SECS (default 1800), --api-key-file PATH, --api-key-env VAR, --log-keep N (default 10),
#          --host H (default 127.0.0.1), --port N (default 8080), --model PATH (a quant's folder or its first .gguf shard),
#          -- <more llama-server args>
# Env: LLAMA_SERVER (default ./llama.cpp-3060/build/bin/Release/llama-server.exe),
#      QWEN4_MODEL (same as --model), QWEN4_LOG_DIR (default ~/.cache/qwen4-35b-mtp), QWEN4_LOG_KEEP (default 10),
#      QWEN4_PRESETS_FILE (default rtx-3060/presets.conf)
#
# The reference cache sizes are for a headless RTX 3060 12 GB with the reference free VRAM in rtx-3060/card.conf. With less
# free, and the MoE cache shrinks by the difference. After the start it waits for /health and sends one real request.
# When the card runs out of memory the cache steps down 512 MiB (to 256 MiB), then the window 16,384 tokens (down to 16,384).
set -u -o pipefail

die() { printf 'serve.sh: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }
trim() {
  local s=$1
  s=${s#"${s%%[![:space:]]*}"}
  s=${s%"${s##*[![:space:]]}"}
  printf '%s' "$s"
}
json_string() { printf '"%s"' "$(json_escape "$1")"; }
json_bool() { [ "$1" = 1 ] && printf 'true' || printf 'false'; }
in_range() {
  local name=$1 val=$2 min=$3 max=$4
  case $val in ''|*[!0-9]*) die "$name takes a whole number, not '$val'" ;; esac
  if [ "$val" != 0 ]; then
    case $val in 0*) die "$name must not have a leading zero, not $val" ;; esac
  fi
  [ "$val" -ge "$min" ] && [ "$val" -le "$max" ] || die "$name must be $min to $max, not $val"
}
need_opt() { # FLAG HAVE VALUE WHAT
  local flag=$1 have=$2 val=${3-} what=$4
  if [ "$have" -lt 2 ] || [ -z "$val" ] || [[ $val == -* ]]; then
    die "$flag needs $what"
  fi
}

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
LIB="$HERE/lib.sh"
[ -r "$LIB" ] || die "can't read $LIB"
# shellcheck source=rtx-3060/lib.sh
source "$LIB" || die "can't read $LIB"
CARD_FILE="$HERE/card.conf"
[ -r "$CARD_FILE" ] || die "can't read $CARD_FILE"
load_card_conf "$CARD_FILE" || exit 2
CACHE_LIB="$HERE/moe-cache.sh"
[ -r "$CACHE_LIB" ] || die "can't read $CACHE_LIB"
# shellcheck source=rtx-3060/moe-cache.sh
source "$CACHE_LIB" || die "can't read $CACHE_LIB"
PRESET='' STOCK=0 MTP=1 NMAX='' CACHE='' THREADS='' BSAMP=1 FAST=0 DRYRUN=0 JSONOUT=0 HOST=127.0.0.1 PORT=8080
MODEL_KIND=uncensored PICKED='' START_TIMEOUT=1800 API_KEY_FILE='' API_KEY_ENV=''
LOG_KEEP=${QWEN4_LOG_KEEP:-10}
LOAD_REPORT=${QWEN4_LOAD_REPORT_SECS:-15}
EXTRA=()
LOGDIR=${QWEN4_LOG_DIR:-$HOME/.cache/qwen4-35b-mtp}

# presets.conf: whitespace-separated rows; comments and blank lines are ignored; the first row is the default
if [ -n "${QWEN4_PRESETS_FILE:-}" ]; then
  PRESETS_FILE=$QWEN4_PRESETS_FILE
  PRESETS_LABEL=$QWEN4_PRESETS_FILE
else
  PRESETS_FILE="$HERE/presets.conf"
  PRESETS_LABEL=rtx-3060/presets.conf
fi
[ -r "$PRESETS_FILE" ] || die "can't read $PRESETS_FILE"
PRESET_NAMES=() PRESET_CTX=() PRESET_KV=() PRESET_NMAX=() PRESET_BATCH=()
PRESET_CACHE=() PRESET_DUB=() PRESET_FAST=() PRESET_FBATCH=()
read_presets() {
  local line=0 name ctx kv nmax batch cache dub fast fbatch rest seen=' ' v
  while IFS=$' \t\r' read -r name ctx kv nmax batch cache dub fast fbatch rest || [ -n "$name$ctx$kv$nmax$batch$cache$dub$fast$fbatch$rest" ]; do
    line=$((line + 1))
    case $name in ''|\#*) continue ;; esac
    fbatch=${fbatch%$'\r'}
    if [ -z "$ctx" ] || [ -z "$kv" ] || [ -z "$nmax" ] || [ -z "$batch" ] || [ -z "$cache" ] || [ -z "$dub" ] || [ -z "$fast" ] || [ -z "$fbatch" ]; then
      die "$PRESETS_LABEL: line $line: expected 9 columns (name ctx kv nmax batch cache draft_ub fast_cache fast_batch)"
    fi
    case $rest in '') ;; *) die "$PRESETS_LABEL: line $line: expected 9 columns" ;; esac
    case $name in *[!A-Za-z0-9_.-]*|[!A-Za-z0-9]*) die "$PRESETS_LABEL: line $line: bad preset name $name" ;; esac
    case " $seen " in *" $name "*) die "$PRESETS_LABEL: line $line: duplicate preset $name" ;; esac
    seen="$seen$name "
    case $kv in ''|*[!A-Za-z0-9_.-]*) die "$PRESETS_LABEL: line $line: bad kv value $kv for $name" ;; esac
    for v in "$ctx" "$nmax" "$batch" "$cache" "$dub" "$fast" "$fbatch"; do
      case $v in ''|*[!0-9]*) die "$PRESETS_LABEL: line $line: expected 9 columns and whole numbers" ;; esac
      if [ "$v" != 0 ]; then
        case $v in 0*) die "$PRESETS_LABEL: line $line: whole numbers must not have leading zeros" ;; esac
      fi
      [ ${#v} -le 10 ] || die "$PRESETS_LABEL: line $line: number too large (max 2147483647)"
    done
    for v in "$ctx" "$nmax" "$batch" "$cache" "$dub" "$fast" "$fbatch"; do
      [ "$v" -le 2147483647 ] || die "$PRESETS_LABEL: line $line: number too large (max 2147483647)"
    done
    [ "$ctx" -gt 0 ] && [ "$nmax" -gt 0 ] || die "$PRESETS_LABEL: line $line: ctx and nmax must be greater than 0"
    if [ "$fast" -gt 0 ]; then
      [ "$fbatch" -gt 0 ] || die "$PRESETS_LABEL: line $line: fast_cache and fast_batch must both be 0 or greater than 0 for $name"
    else
      [ "$fbatch" -eq 0 ] || die "$PRESETS_LABEL: line $line: fast_cache and fast_batch must both be 0 or greater than 0 for $name"
    fi
    PRESET_NAMES+=("$name") PRESET_CTX+=("$ctx") PRESET_KV+=("$kv") PRESET_NMAX+=("$nmax")
    PRESET_BATCH+=("$batch") PRESET_CACHE+=("$cache") PRESET_DUB+=("$dub") PRESET_FAST+=("$fast")
    PRESET_FBATCH+=("$fbatch")
  done < "$PRESETS_FILE"
  [ "${#PRESET_NAMES[@]}" -gt 0 ] || die "$PRESETS_LABEL has no presets"
}
read_presets
preset_exists() {
  local want=$1 name
  for name in "${PRESET_NAMES[@]}"; do
    [ "$name" = "$want" ] && return 0
  done
  return 1
}
load_preset() {
  local want=$1 i
  for i in "${!PRESET_NAMES[@]}"; do
    [ "${PRESET_NAMES[$i]}" = "$want" ] || continue
    CTX=${PRESET_CTX[$i]} KV=${PRESET_KV[$i]} DEF_NMAX=${PRESET_NMAX[$i]}
    DEF_CACHE=${PRESET_CACHE[$i]} FAST_CACHE=${PRESET_FAST[$i]} FAST_BATCH=${PRESET_FBATCH[$i]}
    [ "${PRESET_BATCH[$i]}" = 0 ] && UB='' || UB=${PRESET_BATCH[$i]}
    [ "${PRESET_DUB[$i]}" = 0 ] && DRAFT_UB='' || DRAFT_UB=${PRESET_DUB[$i]}
    return 0
  done
  die "$PRESETS_LABEL: unknown preset $want"
}
fast_preset_info() {
  local i
  for i in "${!PRESET_NAMES[@]}"; do
    if [ "${PRESET_FAST[$i]}" -gt 0 ]; then
      FAST_PRESET_NAME=${PRESET_NAMES[$i]} FAST_PRESET_CACHE=${PRESET_FAST[$i]}
      return 0
    fi
  done
  return 1
}
show_help() {
  sed -n '2,/^set -u -o pipefail$/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'
  printf '\nPresets from %s (first row is the default):\n' "$PRESETS_LABEL"
  printf '  %-6s %-8s %-5s %-6s %-7s %-10s %s\n' preset window KV n-max batch 'MoE cache' fast-prefill
  local i batch fast
  for i in "${!PRESET_NAMES[@]}"; do
    [ "${PRESET_BATCH[$i]}" = 0 ] && batch=default || batch=${PRESET_BATCH[$i]}
    if [ "${PRESET_FAST[$i]}" -gt 0 ]; then
      fast="$(num "${PRESET_FAST[$i]}") MiB, batch $(num "${PRESET_FBATCH[$i]}")"
    else
      fast=-
    fi
    printf '  %-6s %-8s %-5s %-6s %-7s %-10s %s' "${PRESET_NAMES[$i]}" "$(num "${PRESET_CTX[$i]}")" "${PRESET_KV[$i]}" "${PRESET_NMAX[$i]}" "$batch" "$(num "${PRESET_CACHE[$i]}")" "$fast"
    [ "${PRESET_NAMES[$i]}" = "$DEFAULT_PRESET" ] && printf ' (default)'
    printf '\n'
  done
}
DEFAULT_PRESET=${PRESET_NAMES[0]}
PRESET=$DEFAULT_PRESET

while [ $# -gt 0 ]; do
  case $1 in
    --stock) STOCK=1 ;;
    --uncensored) MODEL_KIND=uncensored ;;
    --official) MODEL_KIND=official ;;
    --no-mtp) MTP=0 ;;
    --no-bs) BSAMP=0 ;;
    --fast-prefill) FAST=1 ;;
    --dry-run) DRYRUN=1 ;;
    --json) JSONOUT=1 ;;
    --start-timeout) need_opt "$1" $# "${2-}" seconds; START_TIMEOUT=$2; shift ;;
    --api-key-file) need_opt "$1" $# "${2-}" "a path"; API_KEY_FILE=$2; shift ;;
    --api-key-env) need_opt "$1" $# "${2-}" "a variable name"; API_KEY_ENV=$2; shift ;;
    --log-keep) need_opt "$1" $# "${2-}" "a number"; LOG_KEEP=$2; shift ;;
    --n-max) need_opt "$1" $# "${2-}" "a number"; NMAX=$2; shift ;;
    --cache) need_opt "$1" $# "${2-}" MiB; CACHE=$2; shift ;;
    --threads) need_opt "$1" $# "${2-}" "a number"; THREADS=$2; shift ;;
    --host) need_opt "$1" $# "${2-}" "an address"; HOST=$2; shift ;;
    --port) need_opt "$1" $# "${2-}" "a number"; PORT=$2; shift ;;
    --model) need_opt "$1" $# "${2-}" "a path"; PICKED=$2; shift ;;
    -h|--help) show_help; exit 0 ;;
    --) shift; EXTRA=("$@"); break ;;
    *)
      if preset_exists "$1"; then PRESET=$1
      else die "unknown argument: $1 (see ./rtx-3060/serve.sh --help)"
      fi ;;
  esac
  shift
done
# model profile: uncensored is the default, --official selects the official model; --model or QWEN4_MODEL overrides the path
case $MODEL_KIND in
  official)
    UNCENSORED=0 NAME=qwen4-35b-a3b GET='./rtx-3060/download.sh'
    DEFAULT_MODEL=$ROOT/qwen4/UD-IQ4_XS ;;
  *)
    UNCENSORED=1 NAME=qwen4-35b-a3b-uncensored GET='./rtx-3060/download.sh --uncensored'
    DEFAULT_MODEL=$ROOT/qwen4-uncensored ;;
esac
MODEL=${PICKED:-${QWEN4_MODEL:-$DEFAULT_MODEL}}

# preset: window, K/V type, n-max, batch, MoE cache MiB on a card with REF_FREE_MIB free, draft ubatch past 32K
load_preset "$PRESET"
if [ "$FAST" = 1 ]; then
  if [ "$FAST_CACHE" -le 0 ]; then
    if fast_preset_info; then
      die "--fast-prefill is tuned for the $FAST_PRESET_NAME preset (base cache $FAST_PRESET_CACHE MiB and -b/-ub $FAST_BATCH); for other presets pass --cache and -- directly"
    else
      die "--fast-prefill isn't available: no preset in $PRESETS_LABEL has a fast-prefill cache"
    fi
  fi
  DEF_CACHE=$FAST_CACHE
fi
NMAX=${NMAX:-$DEF_NMAX}
if [ -z "$THREADS" ]; then
  THREADS=$(nproc 2>/dev/null || echo 8)
  [ "$THREADS" -gt 8 ] && THREADS=8
fi
in_range --n-max "$NMAX" 1 64
in_range --port "$PORT" 1 65535
in_range --threads "$THREADS" 1 256
in_range --cache "${CACHE:-0}" 0 65536
in_range --start-timeout "$START_TIMEOUT" 1 86400
in_range --log-keep "$LOG_KEEP" 1 1000
in_range QWEN4_LOAD_REPORT_SECS "$LOAD_REPORT" 1 86400
[ "$JSONOUT" = 0 ] || [ "$DRYRUN" = 1 ] || die "--json works only with --dry-run"
if [ -n "$API_KEY_FILE" ] && [ -n "$API_KEY_ENV" ]; then
  die "use either --api-key-file or --api-key-env, not both"
fi
API_ARGS=() API_SECRET='' API_KEY_SOURCE=none
if [ -n "$API_KEY_FILE" ]; then
  [ -f "$API_KEY_FILE" ] || die "--api-key-file not found: $API_KEY_FILE"
  [ -r "$API_KEY_FILE" ] || die "--api-key-file isn't readable: $API_KEY_FILE"
  [ -s "$API_KEY_FILE" ] || die "--api-key-file is empty: $API_KEY_FILE"
  API_ARGS=(--api-key-file "$API_KEY_FILE")
  API_KEY_SOURCE=file
fi
if [ -n "$API_KEY_ENV" ]; then
  case $API_KEY_ENV in ''|[0-9]*|*[!A-Za-z0-9_]*) die "--api-key-env needs an environment variable name, not '$API_KEY_ENV'" ;; esac
  API_SECRET=$(printenv "$API_KEY_ENV" 2>/dev/null || true)
  [ -n "$API_SECRET" ] || die "--api-key-env $API_KEY_ENV is not set or empty"
  API_KEY_SOURCE=env
fi

# engine: the patched llama-server, which stock llama.cpp can stand in for with --stock
SRV=${LLAMA_SERVER:-}
if [ -z "$SRV" ]; then
  for c in "$ROOT/llama.cpp-3060/build/bin/Release/llama-server.exe" \
           "$ROOT/llama.cpp-3060/build/bin/llama-server.exe" "$(command -v llama-server 2>/dev/null)"; do
    if [ -n "$c" ] && [ -x "$c" ]; then SRV=$c; break; fi
  done
fi
command -v curl >/dev/null || die "serve.sh needs curl"
[ -n "$SRV" ] && [ -x "$SRV" ] || die "llama-server not found: run ./rtx-3060/build.sh first, or set LLAMA_SERVER=/path/to/llama-server"
HELP=$("$SRV" --help 2>&1)
grep -q 'draft-mtp' <<<"$HELP" || die "$SRV has no draft-mtp: build the branch with ./rtx-3060/build.sh"
grep -q -- '--moe-cache-mib' <<<"$HELP" || die "$SRV has no --moe-cache-mib: build the branch with ./rtx-3060/build.sh"
BS=()
[ "$BSAMP" = 1 ] && grep -q -- '--backend-sampling' <<<"$HELP" && BS=(-bs)
VER=$("$SRV" --version 2>&1 | grep -m1 -oE 'build [0-9]+, commit [0-9a-f]+' || true)

# the card: an NVIDIA GPU with about 12 GB free
command -v nvidia-smi >/dev/null || die "needs nvidia-smi (the NVIDIA driver)"
GPUQ=$(nvidia-smi --query-gpu=name,memory.total,memory.free --format=csv,noheader,nounits 2>/dev/null | head -1)
[ -n "$GPUQ" ] || die "nvidia-smi sees no GPU"
IFS=, read -r GPU_NAME GPU_TOTAL FREE <<<"$GPUQ"
GPU_NAME=$(trim "$GPU_NAME")
FREE=$(trim "$FREE")
case $FREE in ''|*[!0-9]*) die "nvidia-smi gave no free VRAM number: $GPUQ" ;; esac
[ "$FREE" -ge "$MIN_FREE_VRAM_MIB" ] || die "only $FREE MiB of VRAM free on $GPU_NAME: the presets need about $(num "$WARN_FREE_VRAM_MIB") MiB (close what holds the card, nvidia-smi shows it)"
if [ -z "$CACHE" ]; then
  CACHE=$(moe_cache_size "$DEF_CACHE" "$FREE")
fi

# model: a folder resolves to the one quant in it (or one folder down), then every shard has to be there
firsts() {
  local f
  for f in "$1"/*.gguf; do
    [ -f "$f" ] || continue
    case ${f##*/} in
      mtp-*|dflash-*|mmproj*) ;;
      *-00001-of-*.gguf) printf '%s\n' "$f" ;;
      *-[0-9][0-9][0-9][0-9][0-9]-of-*.gguf) ;;
      *) printf '%s\n' "$f" ;;
    esac
  done
}
if [ -d "$MODEL" ]; then
  D=${MODEL%/}
  FOUND=$(firsts "$D")
  [ -n "$FOUND" ] || FOUND=$(for sub in "$D"/*/; do firsts "${sub%/}"; done)
  case $(printf '%s' "$FOUND" | grep -c '') in
    0) MODEL=$D ;;
    1) MODEL=$FOUND ;;
    *) die "more than one model under $D, pick one with --model:
$FOUND" ;;
  esac
fi
[ -f "$MODEL" ] || die "no model at $MODEL
  get it with:  $GET
  or point --model (or QWEN4_MODEL) at a quant's folder or its first .gguf shard"
case $MODEL in
  *-00001-of-*.gguf)
    LAST=${MODEL##*-00001-of-}; LAST=${LAST%.gguf}
    case $LAST in ''|*[!0-9]*) die "can't read the shard count from $MODEL" ;; esac
    i=2
    while [ "$i" -le $((10#$LAST)) ]; do
      SHARD=$(printf '%s-%05d-of-%s.gguf' "${MODEL%-00001-of-*}" "$i" "$LAST")
      [ -f "$SHARD" ] || die "shard $i of $((10#$LAST)) isn't next to the first: $SHARD"
      i=$((i + 1))
    done ;;
esac

# RAM: the experts stay in system memory, pinned. The server takes about 19 GB after the start and up to 28 GB after
# long prompts (two 32K starts on Dec 23: 22.3 and 27.7 GiB, the 1M preset 25.2 GiB)
MEM_AVAIL=$(ram_available_mib)
case $MEM_AVAIL in ''|*[!0-9]*) MEM_AVAIL='' ;; esac
WARNINGS=()
if [ -n "$MEM_AVAIL" ] && [ "$MEM_AVAIL" -gt 0 ] && [ "$MEM_AVAIL" -lt "$MIN_RAM_AVAIL_MIB" ]; then
  WARNINGS+=("$(num "$MEM_AVAIL") MiB of RAM available, the server takes about 19 GB after the start and up to 28 GB after long prompts, it may fail or swap")
fi
case $HOST in 127.0.0.1|localhost|::1) ;; *)
  if [ -n "$API_KEY_FILE" ] || [ -n "$API_KEY_ENV" ]; then
    :
  else
    WARNINGS+=("serving on $HOST without a password: anyone who can reach port $PORT can use the model")
  fi ;;
esac

# switches: env.sh for the patched kernels, or none of them for --stock
# Auth comes only from --api-key-file or --api-key-env; inherited llama-server key
# variables must not make the server authenticated while dry-run says "none".
unset LLAMA_API_KEY LLAMA_ARG_API_KEY_FILE
for v in $(env | grep -oE '^(GGML_CUDA_KOPT_|GGML_SCHED_KOPT_|LLAMA_KOPT_|LLAMA_DRAFT_|LLAMA_MTP_TWO|LLAMA_SPEC_PROMPT|LLAMA_KPOOL_)[A-Z0-9_]*'); do
  unset "$v"
done
if [ "$STOCK" = 0 ]; then
  if [ -n "$DRAFT_UB" ]; then
    export QWEN4_DRAFT_UB=$DRAFT_UB
    source "$HERE/env.sh" deep || die "can't source $HERE/env.sh"
  else
    source "$HERE/env.sh" short || die "can't source $HERE/env.sh"
  fi
fi

SPEC=()
[ "$MTP" = 1 ] && SPEC=(--spec-type draft-mtp --spec-draft-n-max "$NMAX")
BATCH=()
if [ "$FAST" = 1 ]; then BATCH=(-b "$FAST_BATCH" -ub "$FAST_BATCH")
elif [ -n "$UB" ]; then BATCH=(-b "$UB" -ub "$UB")
fi
case $HOST in
  0.0.0.0|127.0.0.1|localhost|::) URL=http://127.0.0.1:$PORT ;;
  *:*) URL="http://[$HOST]:$PORT" ;;
  *) URL=http://$HOST:$PORT ;;
esac
build_cmd() {
  CMD=("$SRV" -m "$MODEL" -a "$NAME" -ngl 99 -fa on -c "$CTX" -ctk "$KV" -ctv "$KV" --parallel 1 --fit off --jinja
    ${API_ARGS[@]+"${API_ARGS[@]}"} ${SPEC[@]+"${SPEC[@]}"} ${BS[@]+"${BS[@]}"} ${BATCH[@]+"${BATCH[@]}"} -t "$THREADS"
    -cmoe -lm none --moe-cache-mib "$CACHE" --moe-cache-cpu-share 0
    --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0 --host "$HOST" --port "$PORT" ${EXTRA[@]+"${EXTRA[@]}"})
}
switches_cmd() {
  if [ "$STOCK" = 1 ]; then printf '%s' "stock: no switches"
  elif [ -n "$DRAFT_UB" ]; then printf '%s' "QWEN4_DRAFT_UB=$DRAFT_UB source rtx-3060/env.sh deep"
  else printf '%s' "source rtx-3060/env.sh short"; fi
}
mode_cmd() {
  if [ "$STOCK" = 1 ]; then printf '%s' "stock (every switch off)"
  else printf '%s' "patched (rtx-3060/env.sh $([ -n "$DRAFT_UB" ] && echo deep || echo short))"; fi
}
build_cmd
if [ "$DRYRUN" = 1 ] && [ "$JSONOUT" = 1 ]; then
  :
else
  for w in ${WARNINGS[@]+"${WARNINGS[@]}"}; do say "warning: $w"; done
fi
if [ "$DRYRUN" = 1 ]; then
  if [ "$JSONOUT" = 1 ]; then
    printf '{'
    printf '"engine":'; json_string "$SRV"
    printf ',"version":'; json_string "$VER"
    printf ',"gpu":'; json_string "$GPU_NAME"
    printf ',"free_vram_mib":%s' "$FREE"
    printf ',"model":'; json_string "$MODEL"
    printf ',"url":'; json_string "$URL"
    printf ',"preset":'; json_string "$PRESET"
    printf ',"ctx":%s,"kv":' "$CTX"; json_string "$KV"
    printf ',"mtp":'; json_bool "$MTP"
    printf ',"n_max":%s' "$NMAX"
    printf ',"threads":%s' "$THREADS"
    printf ',"cache_mib":%s' "$CACHE"
    printf ',"fast_prefill":'; json_bool "$FAST"
    printf ',"stock":'; json_bool "$STOCK"
    printf ',"mode":'; json_string "$(mode_cmd)"
    printf ',"switches":'; json_string "$(switches_cmd)"
    printf ',"warnings":['
    jfirst=1
    for w in ${WARNINGS[@]+"${WARNINGS[@]}"}; do
      [ "$jfirst" = 1 ] || printf ','
      jfirst=0
      json_string "$w"
    done
    printf ']'
    printf ',"host":'; json_string "$HOST"
    printf ',"port":%s' "$PORT"
    printf ',"model_name":'; json_string "$NAME"
    printf ',"uncensored":'; json_bool "$UNCENSORED"
    printf ',"api_key_source":'; json_string "$API_KEY_SOURCE"
    printf ',"api_key_path":'; json_string "$API_KEY_FILE"
    printf ',"api_key_env":'; json_string "$API_KEY_ENV"
    printf ',"log_dir":'; json_string "$LOGDIR"
    printf ',"log_keep":%s' "$LOG_KEEP"
    printf ',"command":['
    jfirst=1
    for c in "${CMD[@]}"; do
      [ "$jfirst" = 1 ] || printf ','
      jfirst=0
      json_string "$c"
    done
    printf ']}\n'
    exit 0
  fi
  say "engine  $SRV${VER:+ ($VER)}"
  say "gpu     $GPU_NAME, $(num "$FREE") MiB free"
  say "model   $MODEL"
  say "url     $URL"
  say "preset  $PRESET, window $(num "$CTX"), $KV cache, MTP $([ "$MTP" = 1 ] && echo "on (n-max $NMAX)" || echo off), $THREADS threads"
  say "cache   $(num "$CACHE") MiB MoE cache$([ "$FAST" = 1 ] && echo " (fast prefill: -b $FAST_BATCH -ub $FAST_BATCH)")"
  say "mode    $(mode_cmd)"
  say "switches $(switches_cmd)"
  if [ -n "$API_KEY_FILE" ]; then
    say "api     key file $API_KEY_FILE"
  elif [ -n "$API_KEY_ENV" ]; then
    say "api     key env $API_KEY_ENV"
  fi
  say "command $(printf '%q ' "${CMD[@]}")"
  exit 0
fi
port_in_use() {
  local host=$HOST probe py
  case $host in
    0.0.0.0|'') probe=127.0.0.1 ;;
    ::|'[::]') probe=::1 ;;
    \[*) probe=${host#[} ; probe=${probe%]} ;;
    *) probe=$host ;;
  esac
  [ -n "$probe" ] || return 1
  for py in python3 python; do
    command -v "$py" >/dev/null 2>&1 || continue
    "$py" - "$probe" "$PORT" <<'PY' 2>/dev/null
import socket
import sys
try:
    with socket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=0.3):
        pass
except OSError:
    sys.exit(1)
sys.exit(0)
PY
    return
  done
  return 1
}
port_in_use && die "port $PORT is already taken, pick another with --port"
mkdir -p "$LOGDIR" || die "can't write logs to $LOGDIR"
update_latest() { # LOG: point latest.log at the newest log; prefer a live hard link
  local latest="$LOGDIR/latest.log"
  rm -f "$latest" 2>/dev/null || true
  if ln "$1" "$latest" 2>/dev/null && [ "$latest" -ef "$1" ]; then return 0; fi
  if ln -s "$1" "$latest" 2>/dev/null && [ -L "$latest" ]; then return 0; fi
  rm -f "$latest" 2>/dev/null || true
  if cp -f "$1" "$latest" 2>/dev/null; then
    say "warning: latest.log is a snapshot because hard links and symlinks failed"
    return 0
  fi
  say "warning: can't update $latest"
  return 1
}
prune_logs() { # LOG: keep the newest LOG_KEEP serve3060_*.log files, never this one
  local current=$1 f i=0
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    [ "$f" = "$current" ] && continue
    i=$((i + 1))
    [ "$i" -lt "$LOG_KEEP" ] || rm -f "$f" 2>/dev/null || true
  done < <(ls -1t "$LOGDIR"/serve3060_*.log 2>/dev/null || true)
}
PID='' LOG='' TAILPID='' LOG_SEQ=0
stop_child() { # PID: TERM, wait up to 5 s, then KILL and reap
  local pid=$1 i=0
  [ -n "$pid" ] || return 0
  kill "$pid" 2>/dev/null || true
  while [ "$i" -lt 50 ] && kill -0 "$pid" 2>/dev/null; do
    sleep 0.1
    i=$((i + 1))
  done
  if kill -0 "$pid" 2>/dev/null; then
    kill -9 "$pid" 2>/dev/null || true
  fi
  wait "$pid" 2>/dev/null || true
}
cleanup() {
  if [ -n "${TAILPID:-}" ]; then stop_child "$TAILPID"; TAILPID=''; fi
  if [ -n "${PID:-}" ]; then stop_child "$PID"; PID=''; fi
}
trap 'cleanup; exit 130' INT TERM
trap cleanup EXIT

# one start: 0 = serving, 1 = out of GPU memory (try smaller), 2 = try again without -bs; anything else ends the script
try() {
  local r t0=$SECONDS
  LOG_SEQ=$((LOG_SEQ + 1))
  LOG="$LOGDIR/serve3060_${PRESET}_$([ "$STOCK" = 1 ] && echo stock || echo patched)_$([ "$MTP" = 1 ] && echo "mtp$NMAX" || echo nomtp)_c${CTX}_m${CACHE}_$(date +%Y%m%d_%H%M%S)_$$_${LOG_SEQ}.log"
  build_cmd
  { printf '# %s\n' "$(switches_cmd)"
    printf '%q ' "${CMD[@]}"; printf '\n'; } > "$LOG"
  prune_logs "$LOG"
  update_latest "$LOG" || true
  if [ -n "$API_KEY_ENV" ]; then
    LLAMA_API_KEY="$API_SECRET" "${CMD[@]}" >>"$LOG" 2>&1 &
  else
    "${CMD[@]}" >>"$LOG" 2>&1 &
  fi
  PID=$!
  say "loading waiting for /health, up to $START_TIMEOUT s, log: $LOG"
  local elapsed last next_report=$LOAD_REPORT
  while [ $((SECONDS - t0)) -lt "$START_TIMEOUT" ]; do
    kill -0 "$PID" 2>/dev/null || break
    curl -sf -m 5 "$URL/health" >/dev/null && break
    if [ $((SECONDS - t0)) -lt 5 ]; then sleep 0.2; else sleep 1; fi
    elapsed=$((SECONDS - t0))
    if [ "$elapsed" -ge "$next_report" ]; then
      last=$(grep -v '^[[:space:]]*$' "$LOG" 2>/dev/null | tail -n 1 || true)
      say "loading ${elapsed}s/${START_TIMEOUT}s: ${last:-waiting for log output}"
      next_report=$((elapsed + LOAD_REPORT))
    fi
  done
  if kill -0 "$PID" 2>/dev/null; then
    curl -sf -m 5 "$URL/health" >/dev/null || die "no /health after $START_TIMEOUT seconds, see $LOG"
    r=$(curl -s -m 600 "$URL/v1/chat/completions" -H 'Content-Type: application/json' \
      -d '{"messages":[{"role":"user","content":"Say hi in five words."}],"max_tokens":32,"reasoning_effort":"off"}')
    sleep 1
    if kill -0 "$PID" 2>/dev/null; then
      grep -q '"choices"' <<<"$r" && return 0
      if [ ${#BS[@]} -gt 0 ]; then
        cleanup; BS=(); say "  the first reply with -bs wasn't a chat completion, trying again without -bs"; return 2
      fi
      die "the server is up but its first reply wasn't a chat completion: $r (log: $LOG)"
    fi
  fi
  wait "$PID" 2>/dev/null; PID=''
  grep -qi 'unknown model architecture' "$LOG" && die "this llama.cpp can't load qwen4, build the branch with ./rtx-3060/build.sh (log: $LOG)"
  grep -qiE 'out of memory|failed to allocate|resource allocation failed|cublasCreate|cudaMalloc|OutOfMemory|OutOfDeviceMemory' "$LOG" && return 1
  if [ ${#BS[@]} -gt 0 ]; then
    tail -n 5 "$LOG" >&2; BS=(); say "  llama-server stopped with -bs, trying again without it"; return 2
  fi
  tail -n 20 "$LOG" >&2
  die "llama-server stopped without a memory error, see $LOG"
}

say "engine  $SRV${VER:+ ($VER)}"
say "gpu     $GPU_NAME, $(num "$FREE") MiB free"
say "model   $MODEL"
say "mode    $(mode_cmd)"
while :; do
  say "start   window $(num "$CTX"), $KV cache, MoE cache $(num "$CACHE") MiB, MTP $([ "$MTP" = 1 ] && echo "on (n-max $NMAX)" || echo off), $THREADS threads$([ ${#EXTRA[@]} -gt 0 ] && echo ", extra: ${EXTRA[*]}")"
  try; rc=$?
  if [ "$rc" = 0 ]; then
    if [ "$STOCK" = 0 ] && [ "$MTP" = 1 ] && ! grep -q 'LLAMA_KOPT_DRAFT_RING' "$LOG"; then
      say "warning: $SRV ignored the switches, it looks like stock llama.cpp. Build the branch with ./rtx-3060/build.sh"
    fi
    say ""
    say "serving $NAME at $URL/v1 (OpenAI compatible), window $(num "$CTX")"
    say "  speed check: python3 $ROOT/probe.py $URL"
    say "  log: $LOG"
    say "  latest: $LOGDIR/latest.log"
    say "  Ctrl+C stops it"
    say ""
    tail -n 0 -f "$LOG" &
    TAILPID=$!
    wait "$PID"
    PID=''
    say "llama-server exited, see $LOG"
    exit 0
  fi
  [ "$rc" = 2 ] && continue
  if [ "$CACHE" -gt 256 ]; then
    CACHE=$((CACHE - 512)); [ "$CACHE" -lt 256 ] && CACHE=256
    say "  out of GPU memory, stepping the MoE cache down to $(num "$CACHE") MiB"
  elif [ "$CTX" -gt 16384 ]; then
    CTX=$((CTX - 16384)); [ "$CTX" -lt 16384 ] && CTX=16384
    say "  out of GPU memory, stepping the window down to $(num "$CTX")"
  else
    die "still out of GPU memory: free some VRAM (nvidia-smi shows what holds it) or pick a smaller preset"
  fi
  sleep 2
done
