#!/bin/bash
# One platform's wheel, for .github/workflows/workflow.yml: the reader built against openpilot $OPENPILOT_REF, with
# that release's opendbc bundled, packed into a py3-none-<platform> wheel in dist/. Then installed in a fresh venv,
# away from this checkout and with no openpilot checkout at all, and tried on a public commaCarSegments segment.
#
#   OPENPILOT_REF=v1.0 .github/release-wheel.sh <platform tag> [<c++ compiler>]
set -euo pipefail
PLATFORM=$1
CXX=${2:-g++}
WORK=${RUNNER_TEMP:-$(mktemp -d)}

# the openpilot the reader is built against, with its opendbc
git clone -q --depth 1 --branch "$OPENPILOT_REF" https://github.com/commaai/openpilot.git "$WORK/openpilot"
git -C "$WORK/openpilot" submodule update -q --init --depth 1 opendbc_repo
export OPENPILOT_ROOT=$WORK/openpilot

# the reader, then the wheel, straight from the source tree (an sdist leaves the reader out), retagged: it holds a
# compiled library for this platform, but no Python extension, so any Python 3 can use it
uv sync
.venv/bin/rlogscan build --shipped --cxx "$CXX"
rm -rf dist && uv build --wheel --out-dir dist
uvx wheel tags --python-tag py3 --abi-tag none --platform-tag "$PLATFORM" --remove dist/*.whl
ls dist

# the wheel as a user gets it: a fresh venv, run from elsewhere, with nothing but pip
uv venv -q --python 3.12 "$WORK/try"
uv pip install -q --python "$WORK/try" dist/*.whl
cd "$WORK"
unset OPENPILOT_ROOT
try/bin/rlogscan info | tee info.txt
grep -q "prebuilt, from the PyPI wheel, against openpilot $OPENPILOT_REF:" info.txt
grep -q "opendbc:   bundled, openpilot $OPENPILOT_REF's" info.txt
try/bin/rlogscan ccs download ffb6de6f9b0bfadf/0000000a--5aa760d83e/20 --root "$WORK/ccs"
try/bin/rlogscan check "$WORK/ccs/segments/ffb6de6f9b0bfadf/0000000a--5aa760d83e/20/rlog.zst" --msg CRZ_INFO --src 0 \
  | tee check.txt
grep -q "3000 frames" check.txt
