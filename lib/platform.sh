#!/usr/bin/env bash

PACMAN_PYTHON_PACKAGE="python"
PACMAN_TK_PACKAGE="tk"
PACMAN_POLKIT_PACKAGE="polkit"
PACMAN_CLANG_PACKAGE="clang"
PACMAN_LLVM_PACKAGE="llvm"
FEDORA_PYTHON_PACKAGE="python3"
FEDORA_TK_PACKAGE="python3-tkinter"
FEDORA_POLKIT_PACKAGE="polkit"
FEDORA_CLANG_PACKAGE="clang"
FEDORA_LLVM_PACKAGE="llvm"

kernel_build_uses_llvm() {
	local build_dir="$1"
	local config
	for config in \
		"$build_dir/include/config/auto.conf" \
		"$build_dir/.config" \
		"$build_dir/include/generated/autoconf.h"; do
		[[ -r "$config" ]] || continue
		if grep -qE '^(CONFIG_CC_IS_CLANG=y|#define CONFIG_CC_IS_CLANG 1)$' \
			"$config"; then
			return 0
		fi
		return 1
	done
	return 1
}

classify_distribution() {
	DISTRO_ID="${1:-unknown}"
	DISTRO_LIKE="${2:-}"
	IS_OSTREE="${3:-0}"

	IS_STEAMOS=0
	if [[ "$DISTRO_ID" == "steamos" || " $DISTRO_LIKE " == *" steamos "* ]]; then
		IS_STEAMOS=1
	fi

	IS_ARCH_LIKE=0
	case "$DISTRO_ID" in
		cachyos|arch|manjaro|endeavouros|garuda) IS_ARCH_LIKE=1 ;;
	esac
	if [[ " $DISTRO_LIKE " == *" arch "* ]]; then
		IS_ARCH_LIKE=1
	fi

	IS_FEDORA_LIKE=0
	if [[ "$DISTRO_ID" == "nobara" || " $DISTRO_LIKE " == *" fedora "* ]]; then
		IS_FEDORA_LIKE=1
	fi

	DEPENDENCY_BACKEND="unsupported"
	if [[ "$IS_STEAMOS" == "1" || "$IS_ARCH_LIKE" == "1" ]]; then
		DEPENDENCY_BACKEND="pacman"
	elif [[ "$IS_OSTREE" == "1" ]]; then
		DEPENDENCY_BACKEND="rpm-ostree"
	elif [[ "$IS_FEDORA_LIKE" == "1" ]]; then
		DEPENDENCY_BACKEND="dnf"
	fi
}

pacman_kernel_package() {
	local release="$1"
	pacman -Qoq "/usr/lib/modules/$release/vmlinuz" 2>/dev/null | head -n1 || true
}

pacman_headers_package() {
	local release="$1"
	local pkg candidate ver candidates=""

	pkg="$(pacman_kernel_package "$release")"
	if [[ -n "$pkg" ]]; then
		if pacman -Si "${pkg}-headers" >/dev/null 2>&1; then
			printf '%s' "${pkg}-headers"
			return 0
		fi
		return 1
	fi

	if [[ "$release" =~ neptune-([0-9]+) ]]; then
		ver="${BASH_REMATCH[1]}"
		for candidate in "linux-neptune-${ver}-headers" linux-neptune-headers; do
			if pacman -Si "$candidate" >/dev/null 2>&1; then
				printf '%s' "$candidate"
				return 0
			fi
		done
		return 1
	fi

	if [[ "$release" == *neptune* ]]; then
		candidates="linux-neptune-headers"
	else
		case "$release" in
			*cachyos*) candidates="linux-cachyos-headers" ;;
			*zen*) candidates="linux-zen-headers" ;;
			*lts*) candidates="linux-lts-headers" ;;
		esac
	fi
	if [[ -n "$candidates" ]]; then
		for candidate in $candidates; do
			if pacman -Si "$candidate" >/dev/null 2>&1; then
				printf '%s' "$candidate"
				return 0
			fi
		done
		return 1
	fi

	for candidate in linux-headers linux-cachyos-headers linux-zen-headers linux-lts-headers; do
		if pacman -Si "$candidate" >/dev/null 2>&1; then
			printf '%s' "$candidate"
			return 0
		fi
	done
	return 1
}
