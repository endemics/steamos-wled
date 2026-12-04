#!/usr/bin/env bash
# One-click installer for steamos-wled.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/lib/platform.sh"
. "$HERE/lib/desktop.sh"
INSTALL_DIR="/opt/steamos-wled"
STATE_DIR="/var/lib/steamos-wled"
LOADER="/usr/local/bin/steamos-wled-load-module"
MANAGER_LAUNCHER="/usr/local/bin/steamos-wled-manager"
MANAGER_HELPER="/usr/local/libexec/steamos-wled-manager-admin"
MANAGER_I18N_HELPER="/usr/local/libexec/steamos_wled_manager_i18n.py"
MANAGER_DESKTOP="/usr/local/share/applications/steamos-wled-manager.desktop"
REL="$(uname -r)"
OUTPUT_MODE="wled"
WLED_HOST=""
WLED_PORT="21324"
NUM_LEDS="17"
USB_DEVICE="/dev/ttyACM0"
USB_BAUD="115200"
USB_PROTOCOL="adalight"
NO_PROMPT=0
STEAM_AUTOSTART=1
STEAM_AUTOSTART_SET=0
OUTPUT_MODE_SET=0
WLED_HOST_SET=0
WLED_PORT_SET=0
NUM_LEDS_SET=0
USB_DEVICE_SET=0
USB_BAUD_SET=0
USB_PROTOCOL_SET=0

backup_path_once() {
	local target="$1" relative marker backup
	relative="${target#/}"
	marker="$STATE_DIR/restore-manifest/$relative"
	backup="$STATE_DIR/restore-backups/$relative"
	[[ -e "$marker" ]] && return 0
	mkdir -p "$(dirname "$marker")"
	if [[ -e "$target" || -L "$target" ]]; then
		mkdir -p "$(dirname "$backup")"
		cp -a -- "$target" "$backup"
		printf 'present\n' > "$marker"
	else
		printf 'absent\n' > "$marker"
	fi
}

record_absent_path() {
	local target="$1" relative marker
	relative="${target#/}"
	marker="$STATE_DIR/restore-manifest/$relative"
	[[ -e "$marker" ]] && return 0
	mkdir -p "$(dirname "$marker")"
	printf 'absent\n' > "$marker"
}

record_path_from_backup() {
	local target="$1" source="$2" relative marker backup
	relative="${target#/}"
	marker="$STATE_DIR/restore-manifest/$relative"
	backup="$STATE_DIR/restore-backups/$relative"
	[[ -e "$marker" ]] && return 0
	mkdir -p "$(dirname "$marker")"
	if [[ -e "$source" || -L "$source" ]]; then
		mkdir -p "$(dirname "$backup")"
		cp -a -- "$source" "$backup"
		printf 'present\n' > "$marker"
	else
		printf 'absent\n' > "$marker"
	fi
}

save_legacy_service_states() {
	local service enabled active
	: > "$STATE_DIR/legacy-service-states"
	for service in steamos-led-wled.service leds-valve-shim.service; do
		if ! systemctl list-unit-files "$service" --no-legend 2>/dev/null |
			grep -q "^${service}"; then
			continue
		fi
		enabled="$(systemctl is-enabled "$service" 2>/dev/null || true)"
		active="$(systemctl is-active "$service" 2>/dev/null || true)"
		printf '%s\t%s\t%s\n' "$service" "$enabled" "$active" \
			>> "$STATE_DIR/legacy-service-states"
	done
}

module_is_loaded() {
	awk -v module="$1" '$1 == module { found=1 } END { exit !found }' \
		/proc/modules
}

usage() {
	cat <<'EOF'
Usage: sudo ./install.sh [options]
  --wled HOST             WLED IP address
  --port PORT             WLED UDP port (default 21324)
  --num-leds COUNT        Physical LED count (1-256)
  --output-mode MODE      wled, usb, or both
  --usb-device PATH       USB serial device (default /dev/ttyACM0)
  --usb-baud BAUD         Serial baud (default 115200)
  --usb-protocol PROTO    adalight or json
  --steam-autostart       Start Steam automatically at desktop login (default)
  --no-steam-autostart    Do not start Steam automatically at login
  --no-prompt             Skip all interactive prompts
  -h, --help              Show this help
EOF
}

die() {
	echo "ERROR: $*" >&2
	exit 1
}

while [[ $# -gt 0 ]]; do
	case "$1" in
		--wled) WLED_HOST="$2"; WLED_HOST_SET=1; shift 2 ;;
		--port) WLED_PORT="$2"; WLED_PORT_SET=1; shift 2 ;;
		--num-leds) NUM_LEDS="$2"; NUM_LEDS_SET=1; shift 2 ;;
		--output-mode) OUTPUT_MODE="$2"; OUTPUT_MODE_SET=1; shift 2 ;;
		--usb-device) USB_DEVICE="$2"; USB_DEVICE_SET=1; shift 2 ;;
		--usb-baud) USB_BAUD="$2"; USB_BAUD_SET=1; shift 2 ;;
		--usb-protocol) USB_PROTOCOL="$2"; USB_PROTOCOL_SET=1; shift 2 ;;
		--steam-autostart) STEAM_AUTOSTART=1; STEAM_AUTOSTART_SET=1; shift ;;
		--no-steam-autostart) STEAM_AUTOSTART=0; STEAM_AUTOSTART_SET=1; shift ;;
		--no-prompt) NO_PROMPT=1; shift ;;
		-h|--help) usage; exit 0 ;;
		*) echo "Unknown option: $1"; usage; exit 2 ;;
	esac
done

if [[ $EUID -ne 0 ]]; then
	echo "Run as root: sudo $0"
	exit 1
fi

# ---------------------------------------------------------------------------
# Distribution detection
# ---------------------------------------------------------------------------
DISTRO_ID="unknown"
DISTRO_LIKE=""
if [[ -r /etc/os-release ]]; then
	. /etc/os-release
	DISTRO_ID="${ID:-unknown}"
	DISTRO_LIKE="${ID_LIKE:-}"
fi
IS_OSTREE=0
if [[ -e /run/ostree-booted ]]; then
	IS_OSTREE=1
fi
classify_distribution "$DISTRO_ID" "$DISTRO_LIKE" "$IS_OSTREE"

# On SteamOS the root filesystem is read-only until explicitly unlocked.
# Keep it writable for the whole install and restore it on any exit path.
ROOTFS_WAS_READONLY=0
CONFIG_TMP=""
restore_readonly() {
	if [[ "$ROOTFS_WAS_READONLY" == "1" ]]; then
		steamos-readonly enable ||
			echo "WARNING: Could not restore SteamOS read-only mode." >&2
	fi
}
cleanup_install() {
	if [[ -n "$CONFIG_TMP" ]]; then
		rm -f -- "$CONFIG_TMP"
	fi
	restore_readonly
}
trap cleanup_install EXIT
if [[ "$IS_STEAMOS" == "1" ]] && command -v steamos-readonly >/dev/null 2>&1; then
	if steamos-readonly status 2>/dev/null | grep -qi enabled; then
		echo "Temporarily making the SteamOS root filesystem writable..."
		steamos-readonly disable
		ROOTFS_WAS_READONLY=1
	fi
fi

kernel_build_dir_ready() { [[ -d "/lib/modules/$REL/build" ]]; }
tools_ready() {
	command -v make >/dev/null 2>&1 &&
		command -v gcc >/dev/null 2>&1 || return 1
	if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
		command -v clang >/dev/null 2>&1 &&
			command -v llvm-ar >/dev/null 2>&1
	else
		command -v gcc >/dev/null 2>&1
	fi
}
gui_dependencies_ready() {
	command -v python3 >/dev/null 2>&1 &&
		python3 -c 'import tkinter' >/dev/null 2>&1 &&
		command -v pkexec >/dev/null 2>&1
}

install_pacman_deps() {
	local headers
	local -a packages=()
	if ! command -v make >/dev/null 2>&1 ||
		! command -v gcc >/dev/null 2>&1; then
		echo "Installing build tools..."
		pacman -S --needed --noconfirm base-devel || {
			pacman -Sy --noconfirm ||
				die "pacman -Sy failed. On SteamOS, check that the keyring is populated (pacman-key --init && pacman-key --populate archlinux holo)."
			pacman -S --needed --noconfirm base-devel
		}
	fi
	if ! kernel_build_dir_ready; then
		headers="$(pacman_headers_package "$REL")" || headers=""
		if [[ -z "$headers" ]]; then
			echo "Refreshing package databases..."
			pacman -Sy --noconfirm ||
				die "pacman -Sy failed. On SteamOS, check that the keyring is populated (pacman-key --init && pacman-key --populate archlinux holo)."
			headers="$(pacman_headers_package "$REL")" || headers=""
		fi
		[[ -n "$headers" ]] || die "Could not determine the kernel headers package for $REL. Install the matching *-headers package and re-run."
		echo "Installing kernel headers: $headers"
		pacman -S --needed --noconfirm "$headers" || {
			pacman -Sy --noconfirm ||
				die "pacman -Sy failed while refreshing the package database."
			pacman -S --needed --noconfirm "$headers"
		}
	fi
	if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
		command -v clang >/dev/null 2>&1 ||
			packages+=("$PACMAN_CLANG_PACKAGE")
		command -v llvm-ar >/dev/null 2>&1 ||
			packages+=("$PACMAN_LLVM_PACKAGE")
	fi
	command -v python3 >/dev/null 2>&1 ||
		packages+=("$PACMAN_PYTHON_PACKAGE")
	if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
		packages+=("$PACMAN_TK_PACKAGE")
	fi
	command -v pkexec >/dev/null 2>&1 ||
		packages+=("$PACMAN_POLKIT_PACKAGE")
	if ((${#packages[@]} > 0)); then
		echo "Installing graphical manager dependencies: ${packages[*]}"
		pacman -S --needed --noconfirm "${packages[@]}" || {
			pacman -Sy --noconfirm ||
				die "pacman -Sy failed while refreshing the package database."
			pacman -S --needed --noconfirm "${packages[@]}"
		}
	fi
}

install_fedora_deps() {
	if ! kernel_build_dir_ready; then
		local -a build_packages=()
		if ! command -v make >/dev/null 2>&1; then
			build_packages+=(make)
		fi
		command -v gcc >/dev/null 2>&1 || build_packages+=(gcc)
		if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
			command -v clang >/dev/null 2>&1 ||
				build_packages+=("$FEDORA_CLANG_PACKAGE")
			command -v llvm-ar >/dev/null 2>&1 ||
				build_packages+=("$FEDORA_LLVM_PACKAGE")
		fi
		dnf install -y "kernel-devel-uname-r == $REL" \
			"${build_packages[@]}" ||
			dnf install -y kernel-devel "${build_packages[@]}"
	elif ! tools_ready; then
		local -a build_packages=()
		command -v gcc >/dev/null 2>&1 || build_packages+=(gcc)
		command -v make >/dev/null 2>&1 || build_packages+=(make)
		if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
			command -v clang >/dev/null 2>&1 ||
				build_packages+=("$FEDORA_CLANG_PACKAGE")
			command -v llvm-ar >/dev/null 2>&1 ||
				build_packages+=("$FEDORA_LLVM_PACKAGE")
		fi
		if ((${#build_packages[@]} > 0)); then
			dnf install -y "${build_packages[@]}"
		fi
	fi
	if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
		local -a llvm_packages=()
		command -v clang >/dev/null 2>&1 ||
			llvm_packages+=("$FEDORA_CLANG_PACKAGE")
		command -v llvm-ar >/dev/null 2>&1 ||
			llvm_packages+=("$FEDORA_LLVM_PACKAGE")
		if ((${#llvm_packages[@]} > 0)); then
			dnf install -y "${llvm_packages[@]}"
		fi
	fi
	local -a gui_packages=()
	command -v python3 >/dev/null 2>&1 ||
		gui_packages+=("$FEDORA_PYTHON_PACKAGE")
	python3 -c 'import tkinter' >/dev/null 2>&1 ||
		gui_packages+=("$FEDORA_TK_PACKAGE")
	command -v pkexec >/dev/null 2>&1 ||
		gui_packages+=("$FEDORA_POLKIT_PACKAGE")
	if ((${#gui_packages[@]} > 0)); then
		dnf install -y "${gui_packages[@]}"
	fi
}

install_ostree_deps() {
	local missing=()
	kernel_build_dir_ready || missing+=(kernel-devel)
	command -v make >/dev/null 2>&1 || missing+=(make)
	command -v gcc >/dev/null 2>&1 || missing+=(gcc)
	if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
		command -v clang >/dev/null 2>&1 ||
			missing+=("$FEDORA_CLANG_PACKAGE")
		command -v llvm-ar >/dev/null 2>&1 ||
			missing+=("$FEDORA_LLVM_PACKAGE")
	fi
	command -v python3 >/dev/null 2>&1 ||
		missing+=("$FEDORA_PYTHON_PACKAGE")
	python3 -c 'import tkinter' >/dev/null 2>&1 ||
		missing+=("$FEDORA_TK_PACKAGE")
	command -v pkexec >/dev/null 2>&1 ||
		missing+=("$FEDORA_POLKIT_PACKAGE")
	((${#missing[@]} > 0)) || return 0

	echo "Layering missing build and GUI packages: ${missing[*]}"
	rpm-ostree install --idempotent --allow-inactive "${missing[@]}" ||
		die "rpm-ostree install failed. Layer the listed build and GUI packages manually and re-run."
	cat <<'EOF'

Required packages were staged for the next boot. Reboot, then run the same
install command again.
EOF
	exit 75
}

echo ""
echo "Detected distribution: $DISTRO_ID (kernel $REL)"
if ! kernel_build_dir_ready || ! tools_ready || ! gui_dependencies_ready; then
	case "$DEPENDENCY_BACKEND" in
		pacman) install_pacman_deps ;;
		rpm-ostree) install_ostree_deps ;;
		dnf) install_fedora_deps ;;
		*) die "Unsupported distribution '$DISTRO_ID'. Install kernel headers for $REL, gcc, make, Python 3 with Tkinter, and polkit, then re-run." ;;
	esac
fi
kernel_build_dir_ready ||
	die "Kernel headers for $REL are still missing. Install them and re-run."
tools_ready ||
	die "gcc and make are required; Clang-built kernels also require clang and LLVM."
gui_dependencies_ready ||
	die "The GUI manager requires Python 3 with Tkinter and polkit (pkexec). Install these packages and re-run."

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
if [[ "$IS_STEAMOS" == "1" ]]; then
	STEAM_AUTOSTART=0
fi

if [[ "$NO_PROMPT" == "0" && -t 0 ]]; then
	echo ""
	echo "======================================"
	echo "  LED output configuration"
	echo "======================================"

	if [[ "$OUTPUT_MODE_SET" == "0" ]]; then
		read -rp "Output mode [wled/usb/both] [$OUTPUT_MODE]: " INPUT
		OUTPUT_MODE="${INPUT:-$OUTPUT_MODE}"
	fi
	OUTPUT_MODE="${OUTPUT_MODE,,}"

	if [[ "$OUTPUT_MODE" == "wled" || "$OUTPUT_MODE" == "both" ]]; then
		if [[ "$WLED_HOST_SET" == "0" ]]; then
			read -rp "WLED IP address [$WLED_HOST]: " INPUT
			WLED_HOST="${INPUT:-$WLED_HOST}"
		fi
		if [[ "$WLED_PORT_SET" == "0" ]]; then
			read -rp "WLED UDP port [$WLED_PORT]: " INPUT
			WLED_PORT="${INPUT:-$WLED_PORT}"
		fi
	fi

	if [[ "$OUTPUT_MODE" == "usb" || "$OUTPUT_MODE" == "both" ]]; then
		if [[ "$USB_DEVICE_SET" == "0" ]]; then
			read -rp "USB serial device [$USB_DEVICE]: " INPUT
			USB_DEVICE="${INPUT:-$USB_DEVICE}"
		fi
		if [[ "$USB_BAUD_SET" == "0" ]]; then
			read -rp "USB serial baud [$USB_BAUD]: " INPUT
			USB_BAUD="${INPUT:-$USB_BAUD}"
		fi
		if [[ "$USB_PROTOCOL_SET" == "0" ]]; then
			read -rp "USB serial protocol [adalight/json] [$USB_PROTOCOL]: " INPUT
			USB_PROTOCOL="${INPUT:-$USB_PROTOCOL}"
		fi
	fi

	if [[ "$NUM_LEDS_SET" == "0" ]]; then
		read -rp "Physical output LED count (1-256) [$NUM_LEDS]: " INPUT
		NUM_LEDS="${INPUT:-$NUM_LEDS}"
	fi

	if [[ "$STEAM_AUTOSTART_SET" == "0" && "$IS_STEAMOS" == "0" ]]; then
		read -rp "Start Steam automatically when you log in? [Y/n]: " INPUT
		case "${INPUT,,}" in
			""|y|yes) STEAM_AUTOSTART=1 ;;
			n|no) STEAM_AUTOSTART=0 ;;
			*) echo "Please answer y or n."; exit 1 ;;
		esac
	fi
fi
if [[ ! "$NUM_LEDS" =~ ^[0-9]+$ ]] || (( NUM_LEDS < 1 || NUM_LEDS > 256)); then
	echo "Invalid --num-leds: $NUM_LEDS"
	exit 1
fi
if [[ "$OUTPUT_MODE" != "wled" && "$OUTPUT_MODE" != "usb" && "$OUTPUT_MODE" != "both" ]]; then
	echo "Invalid --output-mode: $OUTPUT_MODE"
	exit 1
fi
if [[ "$USB_PROTOCOL" != "adalight" && "$USB_PROTOCOL" != "json" ]]; then
	echo "Invalid USB serial protocol: $USB_PROTOCOL"
	exit 1
fi
if [[ "$OUTPUT_MODE" != "usb" && -z "$WLED_HOST" ]]; then
	echo "--wled is required for output mode '$OUTPUT_MODE'"
	exit 1
fi

DESK_USER="${SUDO_USER:-}"
if [[ -z "$DESK_USER" || "$DESK_USER" == "root" ]]; then
	DESK_USER="$(awk -F: '$3 >= 1000 && $3 < 60000 && $7 !~ /nologin|false/ { print $1; exit }' /etc/passwd)"
fi

# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
mkdir -p "$STATE_DIR"
if [[ -L "$INSTALL_DIR" ]]; then
	die "Refusing to install through symlink at $INSTALL_DIR"
fi
UPGRADING=0
if [[ -f "$INSTALL_DIR/bridge/steamos_wled_bridge.py" ]]; then
	UPGRADING=1
fi
if [[ ! -f "$STATE_DIR/restore-manifest-version" ]]; then
	if [[ "$UPGRADING" == "1" ]]; then
		# Older installs did not save pre-install versions. Preserve the user's
		# LED config, but remove known project-owned system files on uninstall.
		backup_path_once /etc/steamos-wled.conf
		record_absent_path /etc/systemd/system/steamos-wled.service
		record_absent_path /etc/udev/rules.d/99-steamos-wled.rules
		backup_path_once "/lib/modules/$REL/extra/steamos_wled.ko"
		record_absent_path "$LOADER"
		record_absent_path "$MANAGER_LAUNCHER"
		record_absent_path "$MANAGER_HELPER"
		backup_path_once "$MANAGER_I18N_HELPER"
		record_absent_path "$MANAGER_DESKTOP"
		if [[ "$IS_STEAMOS" == "0" ]]; then
			record_absent_path /usr/local/bin/steam-steamos-wled
			if [[ -f "$STATE_DIR/launcher-backups/steam" ]]; then
				record_path_from_backup /usr/local/bin/steam \
					"$STATE_DIR/launcher-backups/steam"
			elif [[ -L /usr/local/bin/steam ]] &&
				[[ "$(readlink /usr/local/bin/steam)" == "steam-steamos-wled" ]]; then
				record_absent_path /usr/local/bin/steam
			else
				backup_path_once /usr/local/bin/steam
			fi
		fi
		if [[ -n "$DESK_USER" ]]; then
			DESK_ENTRY="$(getent passwd "$DESK_USER")"
			DESK_HOME="$(cut -d: -f6 <<< "$DESK_ENTRY")"
			AUTOSTART_FILE="$DESK_HOME/.config/autostart/steam-steamos-wled.desktop"
			if [[ -f "$AUTOSTART_FILE" ]] &&
				grep -q '/usr/local/bin/steam-steamos-wled' "$AUTOSTART_FILE"; then
				record_absent_path "$AUTOSTART_FILE"
			else
				backup_path_once "$AUTOSTART_FILE"
			fi
		fi
		printf 'disabled\ninactive\n' > "$STATE_DIR/service-state"
	else
		backup_path_once "$INSTALL_DIR"
		for target in \
			/etc/steamos-wled.conf \
			/etc/systemd/system/steamos-wled.service \
			/etc/udev/rules.d/99-steamos-wled.rules \
			"/lib/modules/$REL/extra/steamos_wled.ko" \
			"$LOADER" \
			"$MANAGER_LAUNCHER" \
			"$MANAGER_HELPER" \
			"$MANAGER_I18N_HELPER" \
			"$MANAGER_DESKTOP"; do
			backup_path_once "$target"
		done
		if [[ "$IS_STEAMOS" == "0" ]]; then
			backup_path_once /usr/local/bin/steam-steamos-wled
			backup_path_once /usr/local/bin/steam
		fi
		if [[ -n "$DESK_USER" ]]; then
			DESK_ENTRY="$(getent passwd "$DESK_USER")"
			DESK_HOME="$(cut -d: -f6 <<< "$DESK_ENTRY")"
			backup_path_once "$DESK_HOME/.config/autostart/steam-steamos-wled.desktop"
		fi
		if systemctl is-enabled steamos-wled.service 2>/dev/null |
			grep -q '^enabled'; then
			PREVIOUS_SERVICE_ENABLED=enabled
		else
			PREVIOUS_SERVICE_ENABLED=disabled
		fi
		if systemctl is-active steamos-wled.service 2>/dev/null |
			grep -q '^active'; then
			PREVIOUS_SERVICE_ACTIVE=active
		else
			PREVIOUS_SERVICE_ACTIVE=inactive
		fi
		printf '%s\n%s\n' "$PREVIOUS_SERVICE_ENABLED" \
			"$PREVIOUS_SERVICE_ACTIVE" > "$STATE_DIR/service-state"
		save_legacy_service_states
	fi
	printf '1\n' > "$STATE_DIR/restore-manifest-version"
fi

systemctl stop steamos-wled.service 2>/dev/null || true
if module_is_loaded steamos_wled; then
	echo "Unloading the running steamos_wled module..."
	if ! rmmod steamos_wled; then
		if module_is_loaded steamos_wled; then
			die "Could not unload steamos_wled. Close programs using the LED device and re-run."
		fi
	fi
fi

# Remove a module installed by an older version of this installer. The new
# loader insmods the copy built in /opt, so it works with a read-only /usr.
LEGACY_KO="/lib/modules/$REL/extra/steamos_wled.ko"
if [[ -f "$LEGACY_KO" ]]; then
	rm -f "$LEGACY_KO" 2>/dev/null || true
	depmod -a "$REL" 2>/dev/null || true
fi

mkdir -p "$INSTALL_DIR"/{bridge,kernel,spoof,manager,lib}
install -m755 "$HERE/bridge/steamos_wled_bridge.py" "$INSTALL_DIR/bridge/"
install -m644 "$HERE/bridge/output.py" "$INSTALL_DIR/bridge/"
install -m755 "$HERE/bridge/usb_serial.py" "$INSTALL_DIR/bridge/"
install -m755 "$HERE/bridge/test_steamos_wled_bridge.py" "$INSTALL_DIR/bridge/"
install -m644 "$HERE/bridge/test_output.py" "$INSTALL_DIR/bridge/"
install -m644 "$HERE/bridge/test_usb_serial.py" "$INSTALL_DIR/bridge/"
install -m644 "$HERE/kernel/Makefile" "$HERE/kernel/steamos_wled.c" \
	"$HERE/kernel/steamos_wled.h" "$INSTALL_DIR/kernel/"
install -m644 "$HERE/kernel/Kbuild" "$INSTALL_DIR/kernel/Kbuild"
install -m644 "$HERE/manager/__init__.py" \
	"$HERE/manager/i18n.py" \
	"$HERE/manager/admin_helper.py" \
	"$HERE/manager/steamos_wled_manager.py" "$INSTALL_DIR/manager/"
install -m644 "$HERE/lib/platform.sh" "$INSTALL_DIR/lib/platform.sh"
install -m755 "$HERE/uninstall.sh" "$INSTALL_DIR/uninstall.sh"
install -m755 "$HERE/load-module.sh" "$LOADER"
rm -f "$INSTALL_DIR/load-module.sh"
install -d -m755 "$(dirname "$MANAGER_HELPER")"
install -m755 "$HERE/manager/admin_helper.py" "$MANAGER_HELPER"
install -m644 "$HERE/manager/i18n.py" "$MANAGER_I18N_HELPER"
cat > "$MANAGER_LAUNCHER" <<'EOF'
#!/usr/bin/env bash
exec /usr/bin/python3 /opt/steamos-wled/manager/steamos_wled_manager.py "$@"
EOF
chmod 755 "$MANAGER_LAUNCHER"
install -d -m755 "$(dirname "$MANAGER_DESKTOP")"
cat > "$MANAGER_DESKTOP" <<'EOF'
[Desktop Entry]
Type=Application
Name=SteamOS WLED Settings
Comment=Configure or uninstall steamos-wled
Exec=/usr/local/bin/steamos-wled-manager
Icon=preferences-system
Terminal=false
Categories=Settings;Utility;
EOF
if [[ -d /sys/fs/selinux ]] && command -v chcon >/dev/null 2>&1; then
	chcon -t bin_t "$LOADER" 2>/dev/null || true
	chcon -t bin_t "$MANAGER_LAUNCHER" 2>/dev/null || true
	chcon -t bin_t "$MANAGER_HELPER" 2>/dev/null || true
fi

echo "Building steamos_wled for $REL..."
KERNEL_MAKE_ARGS=()
if kernel_build_uses_llvm "/lib/modules/$REL/build"; then
	KERNEL_MAKE_ARGS+=(LLVM=1)
	echo "Detected a Clang-built kernel; building the module with LLVM."
fi
make -C "$INSTALL_DIR/kernel" "${KERNEL_MAKE_ARGS[@]}" \
	clean >/dev/null 2>&1 || true
make -C "$INSTALL_DIR/kernel" "${KERNEL_MAKE_ARGS[@]}" \
	-j"$(nproc 2>/dev/null || echo 2)"

KO="$INSTALL_DIR/kernel/.build/steamos_wled.ko"
if command -v modinfo >/dev/null 2>&1; then
	BUILT_FOR="$(modinfo -F vermagic "$KO" 2>/dev/null | awk '{print $1}')"
	if [[ "$BUILT_FOR" != "$REL" ]]; then
		die "Module was built for '$BUILT_FOR' but the running kernel is '$REL'. Install matching headers and re-run."
	fi
fi
if [[ -f /etc/pki/akmods/private_key.priv &&
	-f /etc/pki/akmods/certs/public_key.der ]] &&
	command -v kmodsign >/dev/null 2>&1; then
	kmodsign sha512 /etc/pki/akmods/private_key.priv \
		/etc/pki/akmods/certs/public_key.der "$KO" >/dev/null 2>&1 || true
fi
# On SELinux systems insmod needs the standard kernel-module label even
# though the module lives under /opt.
if [[ -d /sys/fs/selinux ]] && command -v chcon >/dev/null 2>&1; then
	chcon -t modules_object_t "$KO" 2>/dev/null || true
fi

install -D -m755 "$HERE/spoof/os-release" "$INSTALL_DIR/spoof/os-release"
gcc -shared -fPIC -O2 -Wall -Werror -o "$INSTALL_DIR/spoof/libsteamos-os-release.so" \
	"$HERE/spoof/steamos-os-release.c" -ldl

install -D -m644 "$HERE/kernel/99-steamos-wled.rules" \
	/etc/udev/rules.d/99-steamos-wled.rules
udevadm control --reload-rules 2>/dev/null || true

CONFIG_TMP="$(mktemp /etc/.steamos-wled.conf.XXXXXX)"
sed \
	-e "s/__OUTPUT_MODE__/$OUTPUT_MODE/g" \
	-e "s/__WLED_HOST__/$WLED_HOST/g" \
	-e "s/__WLED_PORT__/$WLED_PORT/g" \
	-e "s/__NUM_LEDS__/$NUM_LEDS/g" \
	-e "s|__USB_SERIAL_DEVICE__|$USB_DEVICE|g" \
	-e "s/__USB_SERIAL_BAUD__/$USB_BAUD/g" \
	-e "s/__USB_SERIAL_PROTOCOL__/$USB_PROTOCOL/g" \
	"$HERE/bridge/steamos-wled.conf" > "$CONFIG_TMP"
chmod 644 "$CONFIG_TMP"
mv -f -- "$CONFIG_TMP" /etc/steamos-wled.conf
CONFIG_TMP=""
install -m644 "$HERE/steamos-wled.service" /etc/systemd/system/steamos-wled.service

# These services belong to the previous implementation and register the
# same valve-leds class devices. Stop them before the replacement module loads.
for legacy_service in steamos-led-wled.service leds-valve-shim.service; do
	if systemctl list-unit-files "$legacy_service" --no-legend 2>/dev/null |
		grep -q "^${legacy_service}"; then
		echo "Disabling conflicting legacy service: $legacy_service"
		systemctl disable --now "$legacy_service"
	fi
done
if [[ -d /sys/module/leds_valve_shim ]]; then
	echo "Unloading conflicting legacy leds-valve-shim module"
	modprobe -r leds-valve-shim || {
		echo "ERROR: Could not unload leds-valve-shim. Stop services using it and retry."
		exit 1
	}
fi

"$LOADER"
udevadm trigger --subsystem-match=leds --action=add 2>/dev/null || true

if [[ "$IS_STEAMOS" == "1" ]]; then
	echo "SteamOS already reports itself as SteamOS; skipping the compatibility launcher and autostart."
else
	LAUNCHER="/usr/local/bin/steam-steamos-wled"
	STEAM_WRAPPER="/usr/local/bin/steam"
	if [[ -x /usr/bin/steam ]]; then
		cat > "$LAUNCHER" <<'EOF'
#!/usr/bin/env bash
export LD_PRELOAD="/opt/steamos-wled/spoof/libsteamos-os-release.so${LD_PRELOAD:+:$LD_PRELOAD}"
exec -a steam /usr/bin/steam "$@"
EOF
		chmod 755 "$LAUNCHER"
		if [[ -d /sys/fs/selinux ]] && command -v chcon >/dev/null 2>&1; then
			chcon -t bin_t "$LAUNCHER" 2>/dev/null || true
		fi
		rm -f "$STEAM_WRAPPER"
		ln -s steam-steamos-wled "$STEAM_WRAPPER"
		echo "Installed the SteamOS-identity launcher at $STEAM_WRAPPER."
	else
		STEAM_AUTOSTART=0
		echo "Native Steam not found at /usr/bin/steam; skipping the compatibility launcher."
		echo "Flatpak Steam cannot access this kernel driver."
	fi
fi

install_steam_desktop_overrides() {
	local passwd_entry desktop_name source target target_dir temp desktop_dir
	local desktop_uid desktop_gid desktop_home
	local shortcut_found=0
	local -a system_desktop_dirs=(
		/usr/local/share/applications
		/usr/share/applications
	)
	local -a steam_desktop_names=(
		steam.desktop
		steam-native.desktop
		com.valvesoftware.Steam.desktop
	)
	[[ "$IS_STEAMOS" == "0" && -n "$DESK_USER" ]] || return 0

	passwd_entry="$(getent passwd "$DESK_USER")" ||
		die "Could not determine the desktop account '$DESK_USER'."
	desktop_uid="$(cut -d: -f3 <<< "$passwd_entry")"
	desktop_gid="$(cut -d: -f4 <<< "$passwd_entry")"
	desktop_home="$(cut -d: -f6 <<< "$passwd_entry")"
	[[ -n "$desktop_home" && "$desktop_home" == /* ]] ||
		die "Could not determine the home directory for '$DESK_USER'."

	target_dir="$desktop_home/.local/share/applications"
	for desktop_name in "${steam_desktop_names[@]}"; do
		target="$target_dir/$desktop_name"
		source=""
		if [[ -f "$target" ]]; then
			source="$target"
		else
			for desktop_dir in "${system_desktop_dirs[@]}"; do
				if [[ -f "$desktop_dir/$desktop_name" ]]; then
					source="$desktop_dir/$desktop_name"
					break
				fi
			done
		fi
		[[ -n "$source" ]] || continue

		for desktop_dir in \
			"$desktop_home/.local" \
			"$desktop_home/.local/share" \
			"$target_dir"; do
			if [[ ! -d "$desktop_dir" ]]; then
				install -d -o "$desktop_uid" -g "$desktop_gid" \
					"$desktop_dir"
			fi
		done
		temp="$(mktemp "$target_dir/.${desktop_name}.XXXXXX")"
		if ! rewrite_steam_desktop_exec "$source" "$LAUNCHER" > "$temp"; then
			if grep -Eq "^Exec=${LAUNCHER}([[:space:]]|$)" "$source"; then
				shortcut_found=1
			fi
			rm -f -- "$temp"
			continue
		fi

		shortcut_found=1
		backup_path_once "$target"
		chown "$desktop_uid:$desktop_gid" "$temp"
		chmod 644 "$temp"
		mv -f -- "$temp" "$target"
		echo "Updated Steam desktop shortcut: $target"
	done
	if [[ "$shortcut_found" == "0" ]]; then
		echo "WARNING: No supported Steam desktop shortcut was found for $DESK_USER."
		echo "The desktop menu may still start Steam without the SteamOS compatibility launcher."
	fi
}

if [[ "$IS_STEAMOS" == "0" && -x /usr/local/bin/steam-steamos-wled ]]; then
	install_steam_desktop_overrides
fi

if [[ "$STEAM_AUTOSTART" == "1" ]]; then
	if [[ -z "$DESK_USER" ]]; then
		echo "WARNING: Could not determine the desktop user; skipping Steam autostart."
	else
		DESK_ENTRY="$(getent passwd "$DESK_USER")"
		DESK_UID="$(cut -d: -f3 <<< "$DESK_ENTRY")"
		DESK_GID="$(cut -d: -f4 <<< "$DESK_ENTRY")"
		DESK_HOME="$(cut -d: -f6 <<< "$DESK_ENTRY")"
		STEAM_AUTOSTART_FILE="$DESK_HOME/.config/autostart/steam-steamos-wled.desktop"
		install -d -o "$DESK_UID" -g "$DESK_GID" "$DESK_HOME/.config/autostart"
		CONFIG_TMP="$(mktemp "$DESK_HOME/.config/autostart/.steam-steamos-wled.XXXXXX")"
		cat > "$CONFIG_TMP" <<'EOF'
[Desktop Entry]
Type=Application
Name=Steam (SteamOS LED compatibility)
Comment=Start Steam with the SteamOS LED compatibility shim
Exec=/usr/local/bin/steam-steamos-wled
Terminal=false
X-GNOME-Autostart-enabled=true
X-SteamOS-WLED-Managed=true
EOF
		chown "$DESK_UID:$DESK_GID" "$CONFIG_TMP"
		chmod 644 "$CONFIG_TMP"
		mv -f -- "$CONFIG_TMP" "$STEAM_AUTOSTART_FILE"
		CONFIG_TMP=""
		echo "Steam will start automatically at login for $DESK_USER."
	fi
else
	if [[ -n "$DESK_USER" ]]; then
		DESK_ENTRY="$(getent passwd "$DESK_USER")"
		DESK_HOME="$(cut -d: -f6 <<< "$DESK_ENTRY")"
		rm -f "$DESK_HOME/.config/autostart/steam-steamos-wled.desktop"
	fi
	echo "Steam autostart is disabled."
fi

if [[ -n "$DESK_USER" ]]; then
	DESK_ENTRY="$(getent passwd "$DESK_USER")"
	DESK_HOME="$(cut -d: -f6 <<< "$DESK_ENTRY")"
	install -d "$STATE_DIR"
	printf '%s\n' "$DESK_HOME" > "$STATE_DIR/desktop-home"
fi

systemctl daemon-reload
systemctl enable steamos-wled.service
systemctl restart steamos-wled.service

if command -v mokutil >/dev/null 2>&1 &&
	mokutil --sb-state 2>/dev/null | grep -qi enabled; then
	echo ""
	echo "Secure Boot is enabled. If the LED interface is missing, sign the module"
	echo "with an enrolled key or disable Secure Boot."
fi

echo "Installed steamos-wled."
echo "  Physical LEDs: $NUM_LEDS"
echo "  Output: $OUTPUT_MODE"
