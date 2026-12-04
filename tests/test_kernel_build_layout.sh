#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf -- "$TEST_ROOT"' EXIT

FAKE_KDIR="$TEST_ROOT/fake-kernel"
BUILD_DIR="$TEST_ROOT/module-build"
mkdir -p "$FAKE_KDIR"
cat > "$FAKE_KDIR/Makefile" <<'EOF'
.PHONY: modules clean

modules:
	test -f "$(M)/Kbuild"
	test -f "$(M)/steamos_wled.c"
	test -f "$(M)/steamos_wled.h"
	touch "$(M)/steamos_wled.ko"

clean:
	rm -f "$(M)/steamos_wled.ko"
EOF

make -C "$ROOT/kernel" KDIR="$FAKE_KDIR" BUILD_DIR="$BUILD_DIR"
test -f "$BUILD_DIR/steamos_wled.ko"
test ! -e "$ROOT/kernel/steamos_wled.ko"

make -C "$ROOT/kernel" KDIR="$FAKE_KDIR" BUILD_DIR="$BUILD_DIR" clean
test ! -e "$BUILD_DIR"

echo "Kernel build layout tests passed."
