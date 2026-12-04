savedcmd_steamos_wled.mod := printf '%s\n'   steamos_wled.o | awk '!x[$$0]++ { print("./"$$0) }' > steamos_wled.mod
