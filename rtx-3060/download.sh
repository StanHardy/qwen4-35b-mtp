#!/usr/bin/env bash
# download.sh: get Qwen4-35B-A3B for serve.sh, the official model or an uncensored one (32 GB each).
#
#   ./rtx-3060/download.sh                 the official model, unsloth's UD-IQ4_XS, into ./qwen4
#   ./rtx-3060/download.sh --uncensored    OS-Software's uncensored v3 in the same quant, into ./qwen4-uncensored
#
# Options: --dir PATH (where the two folders go, default this repo), --no-check (skip the sha256 check at the end),
#          --progress-interval SECS (seconds between progress lines, default 2; 0 shows only start and finish),
#          --quiet, -q (hide progress lines and the single-stream curl bar; errors still go to stderr)
# Both use the same 11.5 GB n-gram table, so the second model you get is a 20.5 GB download. Downloads use 4 parallel
# range requests when allowed; verified files skip the sha256 check on later runs. Both are pinned to the README versions.
set -u -o pipefail

die() { printf 'download.sh: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }
gb() { awk -v b="$1" 'BEGIN {printf "%.1f GB", b / 1e9}'; }
retry_delay() { # FAILED_TRY
  local n=$1 delay=3
  while [ "$n" -gt 1 ]; do
    delay=$((delay * 2))
    n=$((n - 1))
  done
  printf '%s' "$delay"
}
if stat -Lc %s / >/dev/null 2>&1; then
  size() { stat -Lc %s "$1" 2>/dev/null || echo 0; }
  mtime() { stat -Lc %Y "$1" 2>/dev/null || true; }
elif stat -Lf %z / >/dev/null 2>&1; then
  size() { stat -Lf %z "$1" 2>/dev/null || echo 0; }
  mtime() { stat -Lf %m "$1" 2>/dev/null || true; }
else
  size() {
    if [ ! -e "$1" ]; then echo 0; return 0; fi
    local n
    n=$(wc -c < "$1" 2>/dev/null | tr -d ' ')
    case $n in ''|*[!0-9]*) echo 0 ;; *) echo "$n" ;; esac
  }
  mtime() { printf ''; }
fi

HERE=$(cd "$(dirname "$0")" && pwd)
DIR=$(cd "$HERE/.." && pwd)
HF=${HF_ENDPOINT:-https://huggingface.co}
KIND=official CHECK=1 QUIET=0 PROGRESS_INTERVAL=2

while [ $# -gt 0 ]; do
  case $1 in
    --uncensored) KIND=uncensored ;;
    --dir) DIR=${2:?--dir needs a path}; shift ;;
    --no-check) CHECK=0 ;;
    --quiet|-q) QUIET=1 ;;
    --progress-interval)
      [ $# -ge 2 ] || die "--progress-interval needs seconds (see ./rtx-3060/download.sh --help)"
      PROGRESS_INTERVAL=$2; shift ;;
    -h|--help) sed -n '2,/^set -u -o pipefail$/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument: $1 (see ./rtx-3060/download.sh --help)" ;;
  esac
  shift
done
case $PROGRESS_INTERVAL in
  ''|*[!0-9]*) die "--progress-interval takes a whole number of seconds, not '$PROGRESS_INTERVAL'" ;;
esac
PROGRESS_INTERVAL=$((10#$PROGRESS_INTERVAL))
[ "$PROGRESS_INTERVAL" -le 3600 ] || die "--progress-interval must be 0 to 3600, not $PROGRESS_INTERVAL"
if [ "$QUIET" = 1 ]; then SINGLE_PROGRESS=(-sS); else SINGLE_PROGRESS=(--progress-bar); fi
command -v curl >/dev/null || die "needs curl"
if [ "$CHECK" = 1 ]; then
  if command -v sha256sum >/dev/null; then
    sha() { sha256sum "$1" | cut -d' ' -f1; }
  elif command -v shasum >/dev/null; then
    sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
  else
    die "needs sha256sum or shasum (or skip the check with --no-check)"
  fi
fi

# bytes already on disk for FILE: its .part file plus any parallel .part.N chunks
progress() { # FILE
  local n c
  n=$(size "$1.part")
  for c in "$1.part".[0-9]*; do
    [ -e "$c" ] && n=$((n + $(size "$c")))
  done
  printf '%s' "$n"
}

marker_matches() { # FILE WANT_SHA
  local marker="$1.verified" m_sha m_size m_time m_path
  [ -f "$marker" ] || return 1
  IFS=$'\t' read -r m_sha m_size m_time m_path < "$marker" || return 1
  [ "$m_sha" = "$2" ] && [ "$m_size" = "$(size "$1")" ] && \
    [ "$m_time" = "$(mtime "$1")" ] && [ "$m_path" = "$1" ]
}

write_marker() { # FILE SHA
  local marker="$1.verified" tmp="$1.verified.tmp.$$"
  if ! printf '%s\t%s\t%s\t%s\n' "$2" "$(size "$1")" "$(mtime "$1")" "$1" > "$tmp"; then
    rm -f "$tmp" 2>/dev/null || true
    return 1
  fi
  if ! mv -f "$tmp" "$marker"; then
    rm -f "$tmp" 2>/dev/null || true
    return 1
  fi
}

# the pinned files: shard 1 is the model, shard 2 the n-gram table, byte for byte the same in both repos
MODEL_SIZE=20516282464
TABLE_SIZE=11520258240
TABLE_SHA=419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4
O_DIR=$DIR/qwen4/UD-IQ4_XS
O_NAME=Qwen4-35B-A3B-UD-IQ4_XS
U_DIR=$DIR/qwen4-uncensored
U_NAME=Qwen4-35B-A3B-Uncensored-Heretic-v3-UD-IQ4_XS
if [ "$KIND" = official ]; then
  URL=$HF/unsloth/Qwen4-35B-A3B-GGUF/resolve/3260a77d6f04ad2a5b227b1915b6a1d148140fad/UD-IQ4_XS
  OUT=$O_DIR NAME=$O_NAME FLAG='' OTHER=$U_DIR/$U_NAME-00002-of-00002.gguf
  FROM=unsloth/Qwen4-35B-A3B-GGUF WHY=" (unsloth put Qwen's new MTP head in on Dec 7)"
  MODEL_SHA=9ac1d6d207656af457571f7acd06896f0af1a71c40cd14ea1c99d2c1d2bd1832
else
  URL=$HF/OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF/resolve/a31d2884817f3a887bf3df014d9ac4106a287b18
  OUT=$U_DIR NAME=$U_NAME FLAG=' --uncensored' OTHER=$O_DIR/$O_NAME-00002-of-00002.gguf
  FROM=OS-Software/Qwen4-35B-A3B-Uncensored-Heretic-v3-GGUF WHY=''
  MODEL_SHA=40c7bdd2fd62becb73f69e1a2b921892047deff976376091ceba6419f8064e01
fi
MODEL=$OUT/$NAME-00001-of-00002.gguf
TABLE=$OUT/$NAME-00002-of-00002.gguf
mkdir -p "$OUT" || die "can't write to $OUT"

# the table: share the other model's copy when it's on this disk
if [ ! -e "$TABLE" ] && [ "$(size "$OTHER")" = "$TABLE_SIZE" ]; then
  TMP_TABLE="$TABLE.tmp.$$"
  rm -f "$TMP_TABLE" 2>/dev/null || true
  if ln -L "$OTHER" "$TMP_TABLE" 2>/dev/null && [ "$TMP_TABLE" -ef "$OTHER" ]; then
    :
  elif cp -f "$OTHER" "$TMP_TABLE" 2>/dev/null; then
    :
  else
    rm -f "$TMP_TABLE" 2>/dev/null || true
    TMP_TABLE=''
  fi
  if [ -n "$TMP_TABLE" ]; then
    if [ -e "$TABLE" ]; then
      rm -f "$TMP_TABLE" 2>/dev/null || true
    elif mv -f "$TMP_TABLE" "$TABLE" 2>/dev/null; then
      say "table   shared with $OTHER, nothing to download"
      rm -f "$TABLE.part"
    else
      rm -f "$TMP_TABLE" 2>/dev/null || true
    fi
  fi
fi

# room for what's still missing
NEED=0
for f in "$MODEL $MODEL_SIZE" "$TABLE $TABLE_SIZE"; do
  p=${f% *} s=${f##* }
  [ -e "$p" ] || {
    have=$(progress "$p")
    [ "$have" -le "$s" ] || have=$s
    NEED=$((NEED + s - have))
  }
done
avail=$(df -Pk "$OUT" | awk 'NR == 2 {print $4}')
case $avail in ''|*[!0-9]*) die "can't read the free space at $OUT (df failed)" ;; esac
FREE=$((avail * 1024))
[ "$NEED" -eq 0 ] || [ "$FREE" -gt $((NEED + 1000000000)) ] || \
  die "$(gb "$NEED") to download and only $(gb "$FREE") free at $OUT (another disk works too: --dir PATH, then serve.sh --model)"

PARTS=4

progress_line() { # LABEL FILE TOTAL START_BYTES START_SECS
  local label=$1 file=$2 total=$3 start_bytes=$4 start_secs=$5
  local sum=0 c n start end expected pct elapsed chunk_pct=''
  for ((c = 0; c < PARTS; c++)); do
    start=$(( total * c / PARTS ))
    end=$(( total * (c + 1) / PARTS - 1 ))
    expected=$(( end - start + 1 ))
    n=$(size "$file.part.$c")
    [ "$n" -gt "$expected" ] && n=$expected
    [ "$n" -lt 0 ] && n=0
    sum=$((sum + n))
    if [ "$expected" -gt 0 ]; then pct=$(( n * 100 / expected )); else pct=0; fi
    chunk_pct="$chunk_pct $pct%"
  done
  [ "$sum" -gt "$total" ] && sum=$total
  elapsed=$(( SECONDS - start_secs ))
  [ "$elapsed" -lt 0 ] && elapsed=0
  awk -v label="$label" -v have="$sum" -v total="$total" -v elapsed="$elapsed" \
      -v start="$start_bytes" -v chunks="$chunk_pct" 'BEGIN {
    pct = total > 0 ? have * 100 / total : 0
    speed = elapsed > 0 ? (have - start) / elapsed : 0
    if (speed < 0) speed = 0
    if (speed > 0) {
      eta = (total - have) / speed
      if (eta < 60) left = sprintf("about %d s left", int(eta + 0.5))
      else if (eta < 3600) left = sprintf("about %d min left", int(eta / 60 + 0.5))
      else left = sprintf("about %.1f h left", eta / 3600)
    } else {
      left = "time left unknown"
    }
    printf "%s   %.1f%% (%.1f / %.1f GB), %.1f MB/s, %s, chunks%s\n", label, pct, have / 1e9, total / 1e9, speed / 1e6, left, chunks
  }'
}

range_ok() { # FILE: true when the server honors a byte range (206, not a full 200)
  local code
  # --max-filesize 1 aborts before the body when an ignored Range returns the full file with a
  # larger Content-Length, and stops an unknown-length body after 1 byte (no whole-file stream).
  code=$(curl -fsL --range 0-0 --max-filesize 1 --connect-timeout 20 --speed-limit 10000 --speed-time 60 -sS \
    -o /dev/null -w '%{http_code}' "$URL/${1##*/}" 2>/dev/null || true)
  [ "$code" = 206 ]
}

fetch_chunk() { # FILE SIZE INDEX PARTS (background worker; appends with --range)
  local file=$1 total=$2 index=$3 parts=$4
  local start=$(( total * index / parts ))
  local end=$(( total * (index + 1) / parts - 1 ))
  local expected=$(( end - start + 1 ))
  local chunk="$file.part.$index" have before try=1 delay

  have=$(size "$chunk")
  if [ "$have" -gt "$expected" ]; then
    : > "$chunk" || return 1
    have=0
  fi
  while [ "$have" -lt "$expected" ]; do
    before=$have
    # cap the body at need + 1 bytes so a server that ignores --range can never dump a full file into a chunk
    curl -fL --range "$((start + have))-$end" --connect-timeout 20 --speed-limit 10000 --speed-time 60 -sS \
      "$URL/${file##*/}" 2>/dev/null | head -c $((expected - have + 1)) >> "$chunk" || true
    have=$(size "$chunk")
    [ "$have" -le "$expected" ] || return 2
    [ "$have" -lt "$expected" ] || break
    if [ "$try" -ge 5 ]; then
      printf 'download.sh: %s chunk %s stopped at %s/%s bytes after %s tries\n' \
        "${file##*/}" "$index" "$have" "$expected" "$try" >&2
      return 1
    fi
    delay=$(retry_delay "$try")
    try=$((try + 1))
    if [ "$have" = "$before" ]; then
      printf 'download.sh: %s chunk %s has no new bytes; retrying in %s s (try %s of 5)\n' \
        "${file##*/}" "$index" "$delay" "$try" >&2
    else
      printf 'download.sh: %s chunk %s stopped at %s/%s bytes; retrying in %s s (try %s of 5)\n' \
        "${file##*/}" "$index" "$have" "$expected" "$delay" "$try" >&2
    fi
    sleep "$delay"
  done
  [ "$have" = "$expected" ]
}

_parallel_cleanup() {
  trap - INT TERM
  local pid alive i=0
  for pid in ${PARALLEL_PIDS[@]+"${PARALLEL_PIDS[@]}"}; do
    kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  done
  while [ "$i" -lt 50 ]; do
    alive=0
    for pid in ${PARALLEL_PIDS[@]+"${PARALLEL_PIDS[@]}"}; do
      kill -0 "$pid" 2>/dev/null && alive=1
    done
    [ "$alive" = 0 ] && break
    sleep 0.1
    i=$((i + 1))
  done
  for pid in ${PARALLEL_PIDS[@]+"${PARALLEL_PIDS[@]}"}; do
    kill -KILL -- "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  done
  exit 130
}

parallel_get() { # FILE SIZE [LABEL]
  local file=$1 total=$2 label=${3:-${1##*/}} i pid code running
  local ignored=0 transient=0 had_m=0 last_report
  local pids=() chunks=()
  local start_bytes start_secs
  range_ok "$file" || return 1
  start_bytes=$(progress "$file")
  start_secs=$SECONDS
  case $- in *m*) had_m=1 ;; *) set -m ;; esac
  PARALLEL_PIDS=()
  trap '_parallel_cleanup' INT TERM
  for i in $(seq 0 $((PARTS - 1))); do
    fetch_chunk "$file" "$total" "$i" "$PARTS" &
    pids+=("$!")
    PARALLEL_PIDS=("${pids[@]}")
  done
  if [ "$QUIET" = 0 ]; then
    progress_line "$label" "$file" "$total" "$start_bytes" "$start_secs"
  fi
  last_report=$SECONDS
  while :; do
    running=0
    for pid in "${pids[@]}"; do
      if kill -0 "$pid" 2>/dev/null; then running=$((running + 1)); fi
    done
    [ "$running" -eq 0 ] && break
    sleep 0.2
    if [ "$QUIET" = 0 ] && [ "$PROGRESS_INTERVAL" -gt 0 ] && [ $((SECONDS - last_report)) -ge "$PROGRESS_INTERVAL" ]; then
      progress_line "$label" "$file" "$total" "$start_bytes" "$start_secs"
      last_report=$SECONDS
    fi
  done
  for pid in "${pids[@]}"; do
    wait "$pid"
    code=$?
    case $code in
      0) ;;
      2) ignored=1 ;;
      *) transient=1 ;;
    esac
  done
  trap - INT TERM
  [ "$had_m" = 0 ] && set +m
  if [ "$ignored" = 1 ]; then
    for i in $(seq 0 $((PARTS - 1))); do rm -f "$file.part.$i"; done
    rm -f "$file.part"
    return 1
  fi
  if [ "$transient" = 1 ]; then
    return 2
  fi
  for i in $(seq 0 $((PARTS - 1))); do
    chunks+=("$file.part.$i")
  done
  if cat "${chunks[@]}" > "$file.part" && [ "$(size "$file.part")" = "$total" ]; then
    if [ "$QUIET" = 0 ]; then
      progress_line "$label" "$file" "$total" "$start_bytes" "$start_secs"
    fi
    rm -f "${chunks[@]}"
    return 0
  fi
  for i in $(seq 0 $((PARTS - 1))); do rm -f "$file.part.$i"; done
  rm -f "$file.part"
  return 1
}

single_get() { # LABEL FILE SIZE
  local n try=1 delay
  while [ "$(size "$2.part")" != "$3" ]; do   # each try resumes, and a connection that stalls for a minute counts as dropped
    curl -fL -C - --connect-timeout 20 --speed-limit 10000 --speed-time 60 "${SINGLE_PROGRESS[@]}" -o "$2.part" "$URL/${2##*/}" && break
    if [ "$try" -ge 5 ]; then
      printf 'download.sh: %s stopped at %s of %s bytes after %s tries\n' \
        "$1" "$(gb "$(size "$2.part")")" "$(gb "$3")" "$try" >&2
      die "the download keeps stopping, run the same command again and it picks up from there"
    fi
    delay=$(retry_delay "$try")
    try=$((try + 1))
    say "        $1 connection dropped at $(gb "$(size "$2.part")") of $(gb "$3"); resuming in ${delay} s (try $try of 5)"
    sleep "$delay"
  done
  n=$(size "$2.part")
  [ "$n" = "$3" ] || die "$2.part is $n bytes and should be $3: delete it and run this again"
}

get() { # LABEL FILE SIZE
  local n prc
  if [ -e "$2" ]; then
    n=$(size "$2")
    [ "$n" = "$3" ] || die "$2 is $n bytes and should be $3: move it away and run this again"
    say "$1   already here: $2"
    return 0
  fi
  n=$(size "$2.part")
  [ "$n" -le "$3" ] || die "$2.part is $n bytes and should be $3: delete it and run this again"
  say "$1   $(gb "$3") from $FROM into $OUT"
  if [ "$n" -gt 0 ]; then
    # a single-stream .part is used from here on, so old parallel chunks are stale
    rm -f "$2.part".[0-9]*
    single_get "$1" "$2" "$3"
  elif parallel_get "$2" "$3" "$1"; then
    :
  else
    prc=$?
    if [ "$prc" = 2 ]; then
      die "range download stopped; run again to resume (saved chunks are kept)"
    fi
    say "        range download failed, falling back to one connection"
    rm -f "$2.part".[0-9]*
    single_get "$1" "$2" "$3"
  fi
}
get "model" "$MODEL" "$MODEL_SIZE"
get "table" "$TABLE" "$TABLE_SIZE"

# check: a fresh download only gets its real name once its sha256 matches
for f in "$MODEL $MODEL_SHA" "$TABLE $TABLE_SHA"; do
  p=${f% *} want=${f##* } src=''
  if [ -e "$p" ]; then src=$p; else src=$p.part; fi
  if [ "$CHECK" = 1 ]; then
    if [ "$src" = "$p" ] && marker_matches "$p" "$want"; then
      say "sha256  ${p##*/} already verified (size and mtime unchanged)"
    else
      say "sha256  ${p##*/}"
      if [ "$(sha "$src")" != "$want" ]; then
        if [ "$src" = "$p" ]; then
          rm -f "$p.verified"
          die "$p isn't the version this repo was tested with$WHY: move it away and run this again, or keep it and serve it as it is"
        fi
        rm -f "$src" "$p.verified"
        die "${p##*/} came down damaged, so I removed it: run this again"
      fi
      [ "$src" = "$p" ] || mv "$src" "$p" || die "can't write $p"
      write_marker "$p" "$want" || die "can't write $p.verified"
    fi
  else
    [ "$src" = "$p" ] || mv "$src" "$p" || die "can't write $p"
  fi
done
say ""
if [ "$DIR" = "$(cd "$HERE/.." && pwd)" ]; then
  say "ready   ./rtx-3060/serve.sh$FLAG"
else
  say "ready   ./rtx-3060/serve.sh$FLAG --model $OUT"
fi
