#!/usr/bin/env bash
# MoE cache sizing shared by rtx-3060/serve.sh and rtx-3060/doctor.sh.
# Source rtx-3060/card.conf first so REF_FREE_MIB is set.

if [ -z "${REF_FREE_MIB:-}" ]; then
  printf 'moe-cache.sh: source rtx-3060/card.conf before rtx-3060/moe-cache.sh\n' >&2
  if [ "${BASH_SOURCE[0]}" = "$0" ]; then exit 1; else return 1; fi
fi

_moe_cache_number() { # NAME VALUE
  local name=$1 val=${2:-}
  case $val in
    ''|*[!0-9]*|0?*)
      printf 'moe-cache.sh: %s must be a whole number\n' "$name" >&2
      return 1 ;;
  esac
}

moe_cache_shrinks() { # FREE_MIB
  _moe_cache_number REF_FREE_MIB "${REF_FREE_MIB:-}" || return 1
  _moe_cache_number FREE_MIB "${1:-}" || return 1
  [ "$1" -lt "$REF_FREE_MIB" ]
}

moe_cache_size() { # BASE_MIB FREE_MIB
  _moe_cache_number REF_FREE_MIB "${REF_FREE_MIB:-}" || return 1
  _moe_cache_number BASE_MIB "${1:-}" || return 1
  _moe_cache_number FREE_MIB "${2:-}" || return 1
  local size=${1:-} free=${2:-}
  if [ "$free" -lt "$REF_FREE_MIB" ]; then
    size=$(( (size - (REF_FREE_MIB - free)) / 64 * 64 ))
    [ "$size" -lt 256 ] && size=256
  fi
  printf '%s' "$size"
}
