#!/usr/bin/env bash
# Shared Bash helpers for rtx-3060/doctor.sh, rtx-3060/serve.sh and tests.

num() {
  local n=${1:-} out=''
  while [ ${#n} -gt 3 ]; do out=",${n:${#n}-3}$out"; n=${n:0:${#n}-3}; done
  printf '%s' "$n$out"
}

version_ge() { # VERSION MIN
  local v=${1:-} min=${2:-} i x y
  local IFS=.
  local -a a b
  read -r -a a <<< "$v"
  read -r -a b <<< "$min"
  for i in 0 1 2 3 4 5; do
    x=${a[i]:-0}
    y=${b[i]:-0}
    case $x in ''|*[!0-9]*) x=0 ;; esac
    case $y in ''|*[!0-9]*) y=0 ;; esac
    x=$((10#$x))
    y=$((10#$y))
    if ((x > y)); then return 0; fi
    if ((x < y)); then return 1; fi
  done
  return 0
}

ram_available_mib() { # [MEMFILE]
  # QWEN4_MEMINFO is a test-only override; users rely on /proc/meminfo or the Windows fallback.
  local default_file=${QWEN4_MEMINFO:-/proc/meminfo}
  local mem_file=${1:-$default_file}
  local kib='' out='' readable=0
  if [ -r "$mem_file" ]; then
    readable=1
    kib=$(awk '/^MemAvailable:/ {print $2; exit}' "$mem_file" 2>/dev/null || true)
  fi
  case $kib in ''|*[!0-9]*) kib='' ;; esac
  if [ -z "$kib" ] && { [ "$readable" = 1 ] || [ "$mem_file" = "/proc/meminfo" ]; }; then
    if command -v powershell.exe >/dev/null 2>&1; then
      out=$(powershell.exe -NoProfile -NonInteractive -Command \
        '(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory' 2>/dev/null || true)
      out=${out//$'\r'/}
      out=${out//[[:space:]]/}
      case $out in ''|*[!0-9]*) ;; *) kib=$out ;; esac
    fi
    if [ -z "$kib" ] && command -v wmic.exe >/dev/null 2>&1; then
      out=$(wmic.exe OS get FreePhysicalMemory /Value 2>/dev/null || true)
      out=${out//$'\r'/}
      if [[ $out =~ FreePhysicalMemory=([0-9]+) ]]; then kib=${BASH_REMATCH[1]}; fi
    fi
  fi
  case $kib in ''|*[!0-9]*) return 0 ;; esac
  printf '%s' "$((10#$kib / 1024))"
}

load_card_conf() { # FILE
  local file=${1:-} key value line known
  local -A seen=()
  local keys='REF_FREE_MIB MIN_FREE_VRAM_MIB WARN_FREE_VRAM_MIB MIN_RAM_AVAIL_MIB MIN_FREE_DISK_GB'
  if [ -z "$file" ] || [ ! -r "$file" ]; then
    printf 'rtx-3060/card.conf: cannot read %s\n' "$file" >&2
    return 1
  fi
  while IFS= read -r line || [ -n "$line" ]; do
    line=${line%$'\r'}
    if [[ $line =~ ^[[:space:]]*(#|$) ]]; then continue; fi
    if [[ ! $line =~ ^[[:space:]]*([A-Z_][A-Z0-9_]*)=([^[:space:]]*)[[:space:]]*$ ]]; then
      printf 'rtx-3060/card.conf: bad line: %s\n' "$line" >&2
      return 1
    fi
    key=${BASH_REMATCH[1]}
    value=${BASH_REMATCH[2]}
    case " $keys " in *" $key "*) ;; *)
      printf 'rtx-3060/card.conf: unknown key %s\n' "$key" >&2
      return 1 ;;
    esac
    if [[ ! $value =~ ^(0|[1-9][0-9]*)$ ]]; then
      printf 'rtx-3060/card.conf: %s must be a whole number\n' "$key" >&2
      return 1
    fi
    seen[$key]=$value
  done < "$file"
  for key in $keys; do
    if [ -z "${seen[$key]+x}" ]; then
      printf 'rtx-3060/card.conf: %s must be a whole number\n' "$key" >&2
      return 1
    fi
  done
  for key in $keys; do printf -v "$key" '%s' "${seen[$key]}"; done
  return 0
}

json_escape() { # TEXT
  local s=${1-} out='' ch code esc i
  local LC_ALL=C
  for ((i = 0; i < ${#s}; i++)); do
    ch=${s:i:1}
    case $ch in
      '\') out+='\\' ;;
      '"') out+='\"' ;;
      *)
        printf -v code '%d' "'$ch"
        if [ "$code" -lt 32 ]; then
          case $code in
            8) out+='\b' ;;
            9) out+='\t' ;;
            10) out+='\n' ;;
            12) out+='\f' ;;
            13) out+='\r' ;;
            *) printf -v esc '\\u%04x' "$code"; out+=$esc ;;
          esac
        else
          out+=$ch
        fi ;;
    esac
  done
  printf '%s' "$out"
}
