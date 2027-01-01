#!/usr/bin/env bash
# MoE cache sizing shared by rtx-3060/serve.sh and rtx-3060/doctor.sh.
# Source rtx-3060/card.conf first so REF_FREE_MIB is set.

if [ -z "${REF_FREE_MIB:-}" ]; then
  printf 'moe-cache.sh: source rtx-3060/card.conf before rtx-3060/moe-cache.sh\n' >&2
  if [ "${BASH_SOURCE[0]}" = "$0" ]; then exit 1; else return 1; fi
fi

moe_cache_shrinks() { # FREE_MIB
  [ "$1" -lt "$REF_FREE_MIB" ]
}

moe_cache_size() { # BASE_MIB FREE_MIB
  local size=$1 free=$2
  if moe_cache_shrinks "$free"; then
    size=$(( (size - (REF_FREE_MIB - free)) / 64 * 64 ))
    [ "$size" -lt 256 ] && size=256
  fi
  printf '%s' "$size"
}
