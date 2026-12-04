#!/usr/bin/env bash
# Build (if needed) and load the steamos_wled kernel module.
#
# Kept separate from install.sh because the module must be rebuilt after a
# kernel update. The bridge service runs this in ExecStartPre, so a stale or
# missing .ko is rebuilt automatically when matching headers are installed.
set -euo pipefail

SRC_DIR="${STEAMOS_WLED_SRC_DIR:-/opt/steamos-wled/kernel}"
KO="$SRC_DIR/.build/steamos_wled.ko"
PLATFORM_HELPER="${SRC_DIR%/kernel}/lib/platform.sh"
NUM_LEDS=17
REL="$(uname -r)"

log() { echo "steamos-wled: $*" >&2; }

if [[ -r "$PLATFORM_HELPER" ]]; then
	. "$PLATFORM_HELPER"
fi

modprobe led-class-multicolor >/dev/null 2>&1 || true

if [[ -d /sys/module/steamos_wled ]]; then
	exit 0
fi

ko_matches_kernel() {
	[[ -f "$KO" ]] || return 1
	command -v modinfo >/dev/null 2>&1 || return 0
	local vermagic
	vermagic="$(modinfo -F vermagic "$KO" 2>/dev/null || true)"
	[[ "$vermagic" == "$REL "* ]]
}

label_ko() {
	if [[ -d /sys/fs/selinux ]] && command -v chcon >/dev/null 2>&1; then
		chcon -t modules_object_t "$KO" 2>/dev/null || true
	fi
}

sign_ko() {
	local priv pub
	if command -v modinfo >/dev/null 2>&1 &&
		[[ -n "$(modinfo -F signature "$KO" 2>/dev/null || true)" ]]; then
		return 0
	fi
	priv=/etc/pki/akmods/private_key.priv
	pub=/etc/pki/akmods/certs/public_key.der
	if [[ -f "$priv" && -f "$pub" ]] && command -v kmodsign >/dev/null 2>&1; then
		if kmodsign sha512 "$priv" "$pub" "$KO" >/dev/null 2>&1; then
			log "signed module with the akmods key"
		else
			log "warning: could not sign module with the akmods key"
		fi
	fi
	return 0
}

if ! ko_matches_kernel; then
	BUILD_DIR="/lib/modules/$REL/build"
	if [[ ! -d "$BUILD_DIR" ]]; then
		log "kernel headers for $REL are missing ($BUILD_DIR)."
		log "Install the matching headers, then restart steamos-wled.service or re-run install.sh."
		exit 1
	fi
	if [[ ! -d "$SRC_DIR" ]]; then
		log "module sources are missing at $SRC_DIR; re-run install.sh"
		exit 1
	fi
	if ! touch "$SRC_DIR/.steamos-wled-write-test" 2>/dev/null; then
		log "$SRC_DIR is not writable. On SteamOS run: sudo steamos-readonly disable"
		exit 1
	fi
	rm -f "$SRC_DIR/.steamos-wled-write-test"

	KERNEL_MAKE_ARGS=()
	if declare -F kernel_build_uses_llvm >/dev/null &&
		kernel_build_uses_llvm "$BUILD_DIR"; then
		if ! command -v clang >/dev/null 2>&1 ||
			! command -v llvm-ar >/dev/null 2>&1; then
			log "this kernel was built with Clang; install the clang and llvm packages before rebuilding"
			exit 1
		fi
		KERNEL_MAKE_ARGS+=(LLVM=1)
	fi

	jobs="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)"
	log "rebuilding steamos_wled.ko for $REL"
	make -C "$SRC_DIR" "${KERNEL_MAKE_ARGS[@]}" clean >/dev/null 2>&1 || true
	make -C "$SRC_DIR" "${KERNEL_MAKE_ARGS[@]}" -j"$jobs"
fi

if [[ ! -f "$KO" ]]; then
	log "module $KO is missing"
	exit 1
fi

if ! ko_matches_kernel; then
	log "module $KO does not match the running kernel $REL (headers mismatch)"
	exit 1
fi

sign_ko
label_ko

if ! insmod "$KO" num_leds="$NUM_LEDS"; then
	log "insmod failed."
	log "If Secure Boot is enabled, sign the module with an enrolled key (the installer tries /etc/pki/akmods when present)."
	log "If SELinux is enforcing, check for a denial (ausearch -m avc -ts recent)."
	exit 1
fi

log "loaded steamos_wled for $REL"
