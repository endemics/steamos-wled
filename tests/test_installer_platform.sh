#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/lib/platform.sh"
. "$ROOT/lib/desktop.sh"
TEST_CONFIG_ROOT="$(mktemp -d)"
trap 'rm -rf -- "$TEST_CONFIG_ROOT"' EXIT

assert_equal() {
	local label="$1" expected="$2" actual="$3"
	if [[ "$actual" != "$expected" ]]; then
		printf 'FAIL: %s: expected "%s", got "%s"\n' \
			"$label" "$expected" "$actual" >&2
		exit 1
	fi
}

classify_distribution steamos "" 0
assert_equal "SteamOS backend" pacman "$DEPENDENCY_BACKEND"
assert_equal "SteamOS flag" 1 "$IS_STEAMOS"

classify_distribution bazzite fedora 1
assert_equal "Bazzite backend" rpm-ostree "$DEPENDENCY_BACKEND"
assert_equal "Bazzite Fedora family" 1 "$IS_FEDORA_LIKE"

classify_distribution nobara fedora 0
assert_equal "Nobara backend" dnf "$DEPENDENCY_BACKEND"
assert_equal "Nobara Fedora family" 1 "$IS_FEDORA_LIKE"

classify_distribution cachyos arch 0
assert_equal "CachyOS backend" pacman "$DEPENDENCY_BACKEND"
assert_equal "CachyOS Arch family" 1 "$IS_ARCH_LIKE"

classify_distribution unknown "" 0
assert_equal "Unknown backend" unsupported "$DEPENDENCY_BACKEND"

mkdir -p "$TEST_CONFIG_ROOT/clang/include/config"
printf 'CONFIG_CC_IS_CLANG=y\n' \
	> "$TEST_CONFIG_ROOT/clang/include/config/auto.conf"
if kernel_build_uses_llvm "$TEST_CONFIG_ROOT/clang"; then
	toolchain=llvm
else
	toolchain=gcc
fi
assert_equal "Clang-built kernel toolchain" llvm "$toolchain"

mkdir -p "$TEST_CONFIG_ROOT/gcc"
printf 'CONFIG_CC_IS_GCC=y\n' > "$TEST_CONFIG_ROOT/gcc/.config"
if kernel_build_uses_llvm "$TEST_CONFIG_ROOT/gcc"; then
	toolchain=llvm
else
	toolchain=gcc
fi
assert_equal "GCC-built kernel toolchain" gcc "$toolchain"

TEST_KERNEL_OWNER=""
TEST_AVAILABLE_PACKAGE=""
pacman() {
	case "$1" in
		-Qoq)
			if [[ -n "$TEST_KERNEL_OWNER" ]]; then
				printf '%s\n' "$TEST_KERNEL_OWNER"
				return 0
			fi
			return 1
			;;
		-Si)
			[[ "${2:-}" == "$TEST_AVAILABLE_PACKAGE" ]]
			;;
		*)
			return 1
			;;
	esac
}

TEST_KERNEL_OWNER="linux-neptune-72"
TEST_AVAILABLE_PACKAGE="linux-neptune-72-headers"
headers="$(pacman_headers_package "6.12.8-valve-neptune-72")"
assert_equal "SteamOS matching headers" "$TEST_AVAILABLE_PACKAGE" "$headers"

TEST_KERNEL_OWNER="linux-cachyos-lts"
TEST_AVAILABLE_PACKAGE="linux-cachyos-lts-headers"
headers="$(pacman_headers_package "6.12.8-cachyos-lts")"
assert_equal "CachyOS owning kernel headers" "$TEST_AVAILABLE_PACKAGE" "$headers"

TEST_KERNEL_OWNER=""
TEST_AVAILABLE_PACKAGE="linux-neptune-73-headers"
headers="$(pacman_headers_package "6.13.1-neptune-73")"
assert_equal "SteamOS versioned fallback headers" "$TEST_AVAILABLE_PACKAGE" "$headers"

TEST_AVAILABLE_PACKAGE="linux-cachyos-headers"
headers="$(pacman_headers_package "6.13.1-cachyos")"
assert_equal "CachyOS fallback headers" "$TEST_AVAILABLE_PACKAGE" "$headers"

TEST_AVAILABLE_PACKAGE="linux-headers"
headers="$(pacman_headers_package "6.13.1-custom")"
assert_equal "Generic Arch fallback headers" "$TEST_AVAILABLE_PACKAGE" "$headers"

STEAM_DESKTOP="$TEST_CONFIG_ROOT/steam.desktop"
REWRITTEN_DESKTOP="$TEST_CONFIG_ROOT/steam-rewritten.desktop"
cat > "$STEAM_DESKTOP" <<'EOF'
[Desktop Entry]
Name=Steam
Exec=/usr/bin/steam %U
EOF
if ! rewrite_steam_desktop_exec \
	"$STEAM_DESKTOP" /usr/local/bin/steam-steamos-wled \
	> "$REWRITTEN_DESKTOP"; then
	echo "FAIL: Did not rewrite the absolute Steam executable path." >&2
	exit 1
fi
grep -q '^Exec=/usr/local/bin/steam-steamos-wled %U$' \
	"$REWRITTEN_DESKTOP" ||
	{
		echo "FAIL: The absolute Steam executable path was not rewritten." >&2
		exit 1
	}

cat > "$STEAM_DESKTOP" <<'EOF'
[Desktop Entry]
Name=Steam
Exec=steam %U
EOF
if ! rewrite_steam_desktop_exec \
	"$STEAM_DESKTOP" /usr/local/bin/steam-steamos-wled \
	> "$REWRITTEN_DESKTOP"; then
	echo "FAIL: Did not rewrite the PATH-resolved Steam command." >&2
	exit 1
fi
grep -q '^Exec=/usr/local/bin/steam-steamos-wled %U$' \
	"$REWRITTEN_DESKTOP" ||
	{
		echo "FAIL: The PATH-resolved Steam command was not rewritten." >&2
		exit 1
	}

cat > "$STEAM_DESKTOP" <<'EOF'
[Desktop Entry]
Name=Steam documentation
Exec=/usr/bin/steam-helper %U
EOF
if rewrite_steam_desktop_exec \
	"$STEAM_DESKTOP" /usr/local/bin/steam-steamos-wled \
	> "$REWRITTEN_DESKTOP"; then
	echo "FAIL: Rewrote a non-Steam executable with a matching prefix." >&2
	exit 1
fi

echo "Installer platform tests passed."
