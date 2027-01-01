#!/usr/bin/env bash
# build.sh: get and build the patched llama.cpp for the RTX 3060 (CUDA).
#
#   ./rtx-3060/build.sh                    clone the qwen4-rtx3060 branch into ./llama.cpp-3060 and build llama-server
#   ./rtx-3060/build.sh --dir PATH         clone or update a clone here (a clone at the wanted commit is reused)
#   ./rtx-3060/build.sh --arch native      CUDA arch: 86 (the default), native, or a list like "86;89"
#   ./rtx-3060/build.sh --jobs N           parallel compile jobs (default: the number of CPUs)
#
# Options: --repo URL (default https://github.com/sudoingX/llama.cpp), --ref BRANCH|COMMIT (default the tested commit)
# Needs git, cmake 3.18+, a C++17 compiler, CUDA 12.4+ (nvcc) and optionally ccache. It prints the path of
# llama-server at the end, and rtx-3060/serve.sh finds it there on its own.
set -u -o pipefail

die() { printf 'build.sh: %s\n' "$*" >&2; exit 1; }
say() { printf '%s\n' "$*"; }

HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/.." && pwd)
LIB=$HERE/lib.sh
[ -r "$LIB" ] || die "can't read $LIB"
# shellcheck source=rtx-3060/lib.sh
. "$LIB" || die "can't read $LIB"
PATCH=$HERE/msvc-fixes.patch
REPO=https://github.com/sudoingX/llama.cpp
BRANCH=qwen4-rtx3060
TESTED=8326b562193de2755c46e908ac4809fec089aa58
REF=''
DIR=$ROOT/llama.cpp-3060
ARCH=86
JOBS=$(nproc 2>/dev/null || echo 4)

while [ $# -gt 0 ]; do
  case $1 in
    --dir|--arch|--jobs|--repo|--ref)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value"
      case $2 in -*) die "$1 needs a value, not $2" ;; esac
      case $1 in
        --dir) DIR=$2 ;;
        --arch) ARCH=$2 ;;
        --jobs) JOBS=$2 ;;
        --repo) REPO=$2 ;;
        --ref) REF=$2 ;;
      esac
      shift ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument: $1 (see ./rtx-3060/build.sh --help)" ;;
  esac
  shift
done
case $JOBS in ''|0*|*[!0-9]*) die "--jobs takes a whole number of at least 1" ;; esac
case $ARCH in
  86|native) ;;
  *) [[ $ARCH =~ ^[0-9]+(\;[0-9]+)*$ ]] || die "--arch takes 86, native or a list like 86;89, not '$ARCH'" ;;
esac

# Windows/MSVC: the pinned commit has two CUDA template expressions that MSVC rejects, msvc-fixes.patch has the fixes
USE_PATCH=0
case $(uname -s 2>/dev/null) in MINGW*|MSYS*|CYGWIN*) [ -f "$PATCH" ] && USE_PATCH=1 ;; esac

command -v git >/dev/null || die "needs git"
command -v cmake >/dev/null || die "needs cmake 3.18 or newer (pip install cmake works)"
CMAKE_VER=$(cmake --version 2>/dev/null | head -n 1 | sed -nE 's/.*version ([0-9]+(\.[0-9]+)+).*/\1/p')
[ -n "$CMAKE_VER" ] || die "cmake: can't read its version: need 3.18 or newer (pip install cmake works)"
version_ge "$CMAKE_VER" 3.18 || die "cmake $CMAKE_VER is too old: need 3.18 or newer (pip install cmake works)"
if [ "$ARCH" = native ]; then
  version_ge "$CMAKE_VER" 3.24 || die "cmake $CMAKE_VER is too old for --arch native: need 3.24 or newer"
fi
if ! command -v nvcc >/dev/null; then
  for d in /usr/local/cuda/bin /usr/local/cuda-*/bin /opt/cuda/bin; do
    [ -x "$d/nvcc" ] && { PATH=$d:$PATH; break; }
  done
fi
command -v nvcc >/dev/null || die "no nvcc: install the CUDA toolkit 12.4 or newer, or put its bin folder on PATH"
NVCC=$(nvcc --version | grep -oE 'release [0-9]+\.[0-9]+' | awk '{print $2}')
case $NVCC in
  ''|[0-9].*|1[01].*|12.[0-3]) die "nvcc ${NVCC:-?} is too old, the branch needs CUDA 12.4 or newer" ;;
esac
if [ "$ARCH" = native ] && ! nvidia-smi >/dev/null 2>&1; then
  die "--arch native needs a working GPU driver (nvidia-smi failed), use --arch 86"
fi

# the source: a fresh clone, or an existing clone brought to the ref (a commit, or the head of a branch)
WANT=${REF:-$TESTED}
case $WANT in @*) WANT=$BRANCH ;; esac
IS_SHA=0
case $WANT in *[!0-9a-f]*) ;; *) [ ${#WANT} -ge 7 ] && IS_SHA=1 ;; esac
FETCH=$BRANCH
[ "$IS_SHA" = 0 ] && FETCH=$WANT
SKIP_UPDATE=0
if [ -d "$DIR/.git" ]; then
  if [ "$IS_SHA" = 1 ] && git -C "$DIR" cat-file -e "$WANT^{commit}" 2>/dev/null; then
    TARGET=$(git -C "$DIR" rev-parse "$WANT^{commit}" 2>/dev/null || true)
    HEAD=$(git -C "$DIR" rev-parse HEAD 2>/dev/null || true)
    [ -n "$TARGET" ] && [ "$HEAD" = "$TARGET" ] && SKIP_UPDATE=1
  fi
  if [ -n "$(git -C "$DIR" status --porcelain --untracked-files=no)" ]; then
    # only the MSVC patch from an earlier run may be there: undo it, the checkout and patch step below put it back
    if [ "$USE_PATCH" = 1 ] && git -C "$DIR" apply -R --check "$PATCH" 2>/dev/null; then
      git -C "$DIR" apply -R "$PATCH" || die "can't undo $PATCH in $DIR"
      [ -z "$(git -C "$DIR" status --porcelain --untracked-files=no)" ] || die "$DIR has local changes, commit or stash them first"
    else
      die "$DIR has local changes, commit or stash them first"
    fi
  fi
  if [ "$SKIP_UPDATE" = 1 ]; then
    say "commit  already at $WANT in $DIR, skip fetch and checkout"
  else
    say "fetch   $REPO ($FETCH) into $DIR"
    git -C "$DIR" fetch -q "$REPO" "$FETCH" || die "git fetch failed"
  fi
else
  [ -e "$DIR" ] && die "$DIR exists and isn't a git clone, pick another --dir"
  say "clone   $REPO ($FETCH) into $DIR"
  if ! git clone -q --filter=blob:none --branch "$FETCH" "$REPO" "$DIR"; then
    rm -rf "$DIR" 2>/dev/null || true
    die "git clone failed"
  fi
fi
if [ "$SKIP_UPDATE" = 0 ]; then
  if [ "$IS_SHA" = 1 ]; then
    git -C "$DIR" cat-file -e "$WANT^{commit}" 2>/dev/null || die "commit $WANT isn't on $FETCH in $REPO"
    git -C "$DIR" checkout -q --detach "$WANT" || die "git checkout $WANT failed"
  else
    git -C "$DIR" checkout -q --detach FETCH_HEAD || die "git checkout $FETCH failed"
  fi
fi
say "source  $(git -C "$DIR" log -1 --format='%h %cd %s' --date=short)"
[ "$(git -C "$DIR" rev-parse HEAD)" = "$TESTED" ] || say "        (not the tested commit $TESTED)"
if [ "$USE_PATCH" = 1 ]; then
  if git -C "$DIR" apply --check "$PATCH" 2>/dev/null; then
    git -C "$DIR" apply "$PATCH" || die "can't apply $PATCH"
    say "patch   $(basename "$PATCH") (MSVC compile fixes)"
  elif git -C "$DIR" apply -R --check "$PATCH" 2>/dev/null; then
    :
  else
    HEAD_NOW=$(git -C "$DIR" rev-parse HEAD 2>/dev/null || true)
    if [ "$HEAD_NOW" = "$TESTED" ]; then
      die "$PATCH doesn't apply to the tested commit $TESTED in $DIR; fix the patch or pass --ref"
    fi
    say "        $(basename "$PATCH") doesn't apply to this source, building it unpatched"
  fi
fi

# the build: CUDA, static, llama-server only
CCACHE=()
if command -v ccache >/dev/null; then
  CCACHE=(-DCMAKE_C_COMPILER_LAUNCHER=ccache -DCMAKE_CXX_COMPILER_LAUNCHER=ccache -DCMAKE_CUDA_COMPILER_LAUNCHER=ccache)
fi
say "build   CUDA arch $ARCH, nvcc $NVCC, $JOBS jobs (10 to 40 minutes on a desktop CPU)"
LOG=$DIR/build-3060.log
say "log     $LOG"
{ cmake -S "$DIR" -B "$DIR/build" -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES="$ARCH" -DCMAKE_BUILD_TYPE=Release \
    -DGGML_NATIVE=ON -DBUILD_SHARED_LIBS=OFF -DGGML_CUDA_FA=ON -DGGML_CUDA_GRAPHS=ON \
    ${CCACHE[@]+"${CCACHE[@]}"} \
  && cmake --build "$DIR/build" --config Release -j "$JOBS" --target llama-server; } >"$LOG" 2>&1 \
  || { tail -n 30 "$LOG" >&2; die "the build failed, the whole log is $LOG"; }
SRV=$DIR/build/bin/llama-server
[ -x "$SRV" ] || SRV=$DIR/build/bin/Release/llama-server.exe   # Visual Studio generator (Windows)
[ -x "$SRV" ] || SRV=$DIR/build/bin/llama-server.exe
[ -x "$SRV" ] || die "no llama-server after the build, see $LOG"
"$SRV" --help 2>&1 | grep -q 'draft-mtp' || die "$SRV has no draft-mtp, this isn't the right tree"
say ""
say "built   $SRV"
say "next    ./rtx-3060/download.sh"
say "        ./rtx-3060/serve.sh"
