#!/usr/bin/env bash
# Remove steamos-wled while preserving its editable configuration by default.
set -euo pipefail

REMOVE_CONFIG=0
case "${1:-}" in
	"") ;;
	--remove-config) REMOVE_CONFIG=1 ;;
	-h|--help)
		cat <<'EOF'
Usage: sudo ./uninstall.sh [--remove-config]
  --remove-config  Also remove /etc/steamos-wled.conf
EOF
		exit 0
		;;
	*)
		echo "Unknown option: $1"
		echo "Usage: sudo ./uninstall.sh [--remove-config]"
		exit 2
		;;
esac

if [[ $EUID -ne 0 ]]; then
	echo "Run as root: sudo $0"
	exit 1
fi

INSTALL_DIR="/opt/steamos-wled"
STATE_DIR="/var/lib/steamos-wled"
DESKTOP_BACKUP_DIR="$STATE_DIR/desktop-backups"
MANIFEST_DIR="$STATE_DIR/restore-manifest"
BACKUP_DIR="$STATE_DIR/restore-backups"
LAUNCHER="/usr/local/bin/steam-steamos-wled"
STEAM_WRAPPER="/usr/local/bin/steam"
LOADER="/usr/local/bin/steamos-wled-load-module"
REL="$(uname -r)"
HAS_RESTORE_MANIFEST=0
[[ -f "$STATE_DIR/restore-manifest-version" ]] && HAS_RESTORE_MANIFEST=1

restore_manifest() {
	local marker relative target backup state
	[[ "$HAS_RESTORE_MANIFEST" == "1" ]] || return 0
	while IFS= read -r -d '' marker; do
		relative="${marker#"$MANIFEST_DIR"/}"
		target="/$relative"
		backup="$BACKUP_DIR/$relative"
		state="$(<"$marker")"
		case "$state" in
			present)
				if [[ ! -e "$backup" && ! -L "$backup" ]]; then
					echo "ERROR: Missing saved original for $target" >&2
					return 1
				fi
				install -d "$(dirname "$target")"
				if [[ -d "$target" && ! -L "$target" ]]; then
					rm -rf -- "$target"
				else
					rm -f -- "$target"
				fi
				cp -a -- "$backup" "$target"
				;;
			absent)
				if [[ -d "$target" && ! -L "$target" ]]; then
					rm -rf -- "$target"
				else
					rm -f -- "$target"
				fi
				;;
			*)
				echo "ERROR: Invalid restore record for $target" >&2
				return 1
				;;
		esac
	done < <(find "$MANIFEST_DIR" -type f -print0)
}

restore_legacy_service_states() {
	local service enabled active
	[[ -f "$STATE_DIR/legacy-service-states" ]] || return 0
	while IFS=$'\t' read -r service enabled active; do
		[[ -n "$service" ]] || continue
		case "$enabled" in
			enabled) systemctl enable "$service" ||
				echo "WARNING: Could not re-enable $service." >&2 ;;
			enabled-runtime) systemctl enable --runtime "$service" ||
				echo "WARNING: Could not restore runtime enablement for $service." >&2 ;;
			disabled) systemctl disable "$service" 2>/dev/null ||
				echo "WARNING: Could not restore disabled state for $service." >&2 ;;
		esac
		if [[ "$active" == "active" ]]; then
			systemctl start "$service" ||
				echo "WARNING: Could not restart previously active $service." >&2
		else
			systemctl stop "$service" 2>/dev/null || true
		fi
	done < "$STATE_DIR/legacy-service-states"
}

module_is_loaded() {
	awk -v module="$1" '$1 == module { found=1 } END { exit !found }' \
		/proc/modules
}

# SteamOS mounts its root filesystem read-only. Unlock it before removing
# anything from /etc or /opt, and restore the previous state on exit.
IS_STEAMOS=0
if [[ -r /etc/os-release ]]; then
	. /etc/os-release
	if [[ "${ID:-}" == "steamos" || " ${ID_LIKE:-} " == *" steamos "* ]]; then
		IS_STEAMOS=1
	fi
fi
ROOTFS_WAS_READONLY=0
restore_readonly() {
	if [[ "$ROOTFS_WAS_READONLY" == "1" ]]; then
		steamos-readonly enable ||
			echo "WARNING: Could not restore SteamOS read-only mode." >&2
	fi
}
if [[ "$IS_STEAMOS" == "1" ]] && command -v steamos-readonly >/dev/null 2>&1; then
	if steamos-readonly status 2>/dev/null | grep -qi enabled; then
		echo "Temporarily making the SteamOS root filesystem writable..."
		steamos-readonly disable
		ROOTFS_WAS_READONLY=1
		trap restore_readonly EXIT
	fi
fi

for service in steamos-wled.service steamos-led-wled.service leds-valve-shim.service; do
	systemctl stop "$service" 2>/dev/null || true
	if systemctl list-unit-files "$service" --no-legend 2>/dev/null |
		grep -q "^${service}"; then
		systemctl disable "$service"
	fi
done

if module_is_loaded steamos_wled; then
	if ! rmmod steamos_wled; then
		if module_is_loaded steamos_wled; then
			echo "ERROR: Could not unload steamos_wled. Check which process is using it and retry."
			exit 1
		fi
	fi
fi

MODULE_FILE="/lib/modules/$REL/extra/steamos_wled.ko"
if [[ -f "$MODULE_FILE" ]]; then
	rm -f -- "$MODULE_FILE" 2>/dev/null || true
	depmod -a "$REL" 2>/dev/null || true
fi

RULE_FILE="/etc/udev/rules.d/99-steamos-wled.rules"
if [[ -f "$RULE_FILE" ]]; then
	rm -f -- "$RULE_FILE"
	udevadm control --reload-rules 2>/dev/null || true
fi

# Older installs saved only this launcher backup. New installs restore it
# through the complete manifest below.
if [[ "$HAS_RESTORE_MANIFEST" == "0" ]]; then
	REMOVED_WRAPPER=0
	if [[ -L "$STEAM_WRAPPER" ]]; then
		case "$(readlink "$STEAM_WRAPPER")" in
			steam-steamos-wled|/usr/local/bin/steam-steamos-wled)
				rm -f -- "$STEAM_WRAPPER"
				REMOVED_WRAPPER=1
				;;
		esac
	fi
	if [[ -e "$STATE_DIR/launcher-backups/steam" ]] &&
		[[ "$REMOVED_WRAPPER" == "1" || ! -e "$STEAM_WRAPPER" ]]; then
		mv -f -- "$STATE_DIR/launcher-backups/steam" "$STEAM_WRAPPER"
	fi
	rm -f -- "$LAUNCHER"
	rm -f -- "$LOADER"
fi

# Restore original desktop launchers saved by older installers. This only
# applies to mutable systems; /usr/share is read-only on rpm-ostree.
if [[ -d "$DESKTOP_BACKUP_DIR" ]]; then
	if [[ -w /usr/share/applications ]]; then
		while IFS= read -r -d '' backup; do
			relative="${backup#"$DESKTOP_BACKUP_DIR"/}"
			target="/$relative"
			install -d "$(dirname "$target")"
			cp -a -- "$backup" "$target"
		done < <(find "$DESKTOP_BACKUP_DIR" -type f -print0)
	else
		echo "Skipping legacy desktop restore: /usr/share/applications is read-only."
	fi
fi

if [[ -w /usr/share/applications ]]; then
	for desktop in /usr/share/applications/steam.desktop /usr/share/applications/*.desktop; do
		[[ -f "$desktop" ]] || continue
		if grep -q '/usr/local/bin/steam-steamos-wled' "$desktop"; then
			sed -i 's|/usr/local/bin/steam-steamos-wled|/usr/bin/steam|g' "$desktop"
		fi
	done
fi

if [[ "$HAS_RESTORE_MANIFEST" == "0" ]]; then
	while IFS=: read -r _ _ uid _ _ home _; do
		[[ "$uid" =~ ^[0-9]+$ && "$uid" -ge 1000 && "$uid" -lt 60000 ]] || continue
		autostart="$home/.config/autostart/steam-steamos-wled.desktop"
		if [[ -f "$autostart" ]] &&
			grep -q '/usr/local/bin/steam-steamos-wled' "$autostart"; then
			rm -f -- "$autostart"
		fi
	done < <(getent passwd)
fi

if [[ "$HAS_RESTORE_MANIFEST" == "1" ]]; then
	restore_manifest
	udevadm control --reload-rules 2>/dev/null || true
	if [[ -f "/lib/modules/$REL/extra/steamos_wled.ko" ]]; then
		depmod -a "$REL" 2>/dev/null || true
	fi
	if [[ "$REMOVE_CONFIG" == "1" ]]; then
		rm -f -- /etc/steamos-wled.conf
	fi
elif [[ "$REMOVE_CONFIG" == "1" ]]; then
	rm -f -- /etc/steamos-wled.conf
else
	echo "Preserved /etc/steamos-wled.conf. Use --remove-config to delete it."
fi

if [[ "$HAS_RESTORE_MANIFEST" == "1" ]]; then
	systemctl daemon-reload
	if [[ -f "$STATE_DIR/service-state" ]]; then
		PREVIOUS_ENABLED="$(sed -n '1p' "$STATE_DIR/service-state")"
		PREVIOUS_ACTIVE="$(sed -n '2p' "$STATE_DIR/service-state")"
		if [[ "$PREVIOUS_ENABLED" == "enabled" ]]; then
			systemctl enable steamos-wled.service
		else
			systemctl disable steamos-wled.service 2>/dev/null || true
		fi
		if [[ "$PREVIOUS_ACTIVE" == "active" ]]; then
			systemctl restart steamos-wled.service
		else
			systemctl stop steamos-wled.service 2>/dev/null || true
		fi
	fi
	restore_legacy_service_states
else
	rm -f -- /etc/systemd/system/steamos-wled.service
	systemctl daemon-reload
fi

if [[ "$HAS_RESTORE_MANIFEST" == "0" ||
	! -f "$MANIFEST_DIR/opt/steamos-wled" ]]; then
	if [[ -L "$INSTALL_DIR" ]]; then
		echo "ERROR: Refusing to remove symlink at $INSTALL_DIR"
		exit 1
	elif [[ -d "$INSTALL_DIR" ]]; then
		rm -rf -- "$INSTALL_DIR"
	fi
fi

if [[ -d "$STATE_DIR" ]]; then
	rm -rf -- "$STATE_DIR"
fi

systemctl daemon-reload
echo "Uninstalled steamos-wled."
echo "Previously recorded legacy service states have been restored."
