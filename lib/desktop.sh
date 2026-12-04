#!/usr/bin/env bash

rewrite_steam_desktop_exec() {
	local source="$1"
	local launcher="$2"

	awk -v launcher="$launcher" '
		/^Exec=/ {
			if ($0 ~ /^Exec=\/usr\/bin\/steam([[:space:]]|$)/) {
				sub(/^Exec=\/usr\/bin\/steam/, "Exec=" launcher)
				changed = 1
			} else if ($0 ~ /^Exec=steam([[:space:]]|$)/) {
				sub(/^Exec=steam/, "Exec=" launcher)
				changed = 1
			}
		}
		{ print }
		END { if (!changed) exit 1 }
	' "$source"
}
