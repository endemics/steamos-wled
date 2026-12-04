# steamos-wled

English | [简体中文](README.zh-CN.md)

An adaptation of Valve's Steam Machine LED strip kernel driver
(`drivers/leds/rgb/leds-valve.c` in `evlaV/linux-integration`) for
driving a DIY replica strip of arbitrary length via WLED. This is a
derivative work, not an independent reimplementation - see "License
and attribution" below before assuming otherwise.

```
steamos-wled/
├── install.sh                  # one-click installer
├── uninstall.sh
├── load-module.sh              # build-if-needed + insmod at service start
├── steamos-wled.service
├── kernel/
│   ├── steamos_wled.h          # shared kernel<->userspace wire format
│   ├── steamos_wled.c          # the kernel module itself
│   ├── Kbuild                   # kernel module build definition
│   ├── 99-steamos-wled.rules   # udev rule for non-root sysfs access
│   └── Makefile
├── manager/
│   ├── steamos_wled_manager.py # desktop settings and uninstall GUI
│   ├── admin_helper.py        # privileged operations via polkit
│   └── i18n.py                # manager language selection and messages
├── lib/
│   └── platform.sh             # shared distro detection and header selection
├── tests/
│   └── test_installer_platform.sh
├── bridge/
│   ├── steamos_wled_bridge.py
│   ├── output.py               # fanout, one worker thread per output leg
│   ├── usb_serial.py           # Adalight/JSON serial output, hot-plug safe
│   ├── steamos-wled.conf       # config template filled in by install.sh
│   ├── test_steamos_wled_bridge.py
│   ├── test_output.py
│   └── test_usb_serial.py
├── spoof/
│   ├── os-release              # SteamOS identity presented via LD_PRELOAD
│   └── steamos-os-release.c
└── tools/
    └── led_watch.py            # diagnostic: print the raw frame stream
```

## License and attribution

`kernel/steamos_wled.c` is GPL-2.0+, same as the file it's adapted
from. The `led-class-multicolor` registration loop and the custom
sysfs attribute group shape (`effect`, `delay`, `breath_*`,
`patrol_num`, `color_shift`, `brightness_scale`, `enabled`) are
adapted directly from:

> `drivers/leds/rgb/leds-valve.c`, "Valve LEDs driver"
> Copyright (C) 2025 Valve Corporation
> Author: Robert Beckett \<bob.beckett@collabora.com\>
> https://github.com/evlaV/linux-integration (GPL-2.0+)

What's actually original is the userspace-backed part: the in-memory frame
buffer, the misc character device, the wire format, and `steamos_wled_bridge.py`,
none of which has a real-hardware equivalent to derive from, since the real
driver talks to an EC over I/O ports instead.

## Architecture

```
 sysfs (led-class-multicolor)          /dev/steamos_wled           WLED device
 /sys/class/leds/valve-leds[0..N]      (misc char device)          (ESP32, DNRGB
       ↑ effect, delay, patrol_num,          ↓ blocking read()       UDP :21324)
       breath_*, color_shift,          steamos_wled_bridge.py  ─────────────────→
       brightness_scale, enabled       (userspace, this repo)
              ↑
    kernel module (this repo)
    steamos_wled.c
```

Note the two different names in play: the LED classdevs are named
`valve-leds[N]`, matching the real `leds-valve.c` exactly, since
there's no collision risk (the real driver only binds via a DMI
match that non-Valve hardware will never satisfy) and matching gives
any SteamOS component that looks for that name by hardcoded path a
shot at finding this instead. The misc bridge device stays named
`steamos_wled`, since it has no real-hardware counterpart to match -
that part really is our own invention.

**Running on genuine SteamOS (or convincing the client you are) is a
hard requirement for Steam's own UI to touch this at all.** Confirmed:
the Steam client gates a large surface of OS-specific functionality,
this included, behind `Plat_IsSteamOS()` - which just checks
`/etc/os-release`'s `ID=` field, not any DMI/hardware identity. On
non-SteamOS hardware (Bazzite, in testing), Steam's Customization UI
never writes to `valve-leds[N]` at all, no matter how correct the
naming/permissions are - but temporarily presenting as SteamOS (see
"Confirmed against the real Steam client" below for exactly how) makes
it work fully: effect selection, per-LED color control, all of it. The
classdev naming match is free and safe to keep regardless, but on its
own it is NOT sufficient for Settings-UI-level compatibility - the
`Plat_IsSteamOS()` gate has to pass first.

The kernel module's only job is to *present the interface* (the
classdevs + custom sysfs attributes, byte-for-byte matching
leds-valve.c's shape) and hand state changes to userspace. It does
zero networking and zero animation - that's `steamos_wled_bridge.py`'s
job. This keeps the kernel side small, auditable, and safe to leave
loaded.

### Why not just leds-valve.c's approach, minus the hardware?

leds-valve.c talks to real registers over I/O ports. There's nothing
to substitute that with here - no hardware, so no regmap. Instead,
every classdev write (`brightness_set_blocking`) and every custom
sysfs write just updates an in-memory struct and bumps a generation
counter, waking anyone blocked on `read()`. That's architecturally the
same pattern the kernel's own `uleds` driver uses (`/dev/uleds`) -
except `uleds` only supports the simple monochrome LED class, not
`led-class-multicolor`, which is why a custom module was necessary at
all.

### Wire format

See `kernel/steamos_wled.h` for the exact struct - short version:
every `read()` on `/dev/steamos_wled` returns one full frame: an
8-byte header (enabled, effect_index, delay, breath_offset,
breath_level, patrol_num, color_shift, brightness_scale) + a 2-byte
LE `num_leds`, followed by `num_leds * 3` bytes of R,G,B - the current
per-LED colors (only meaningful in "manual" mode; see below).

`num_leds` is also independently readable from
`/sys/module/steamos_wled/parameters/num_leds`, which is how
`steamos_wled_bridge.py` sizes its read buffer *before* it ever opens
the character device.

### Effects: what's real vs. what's guessed

`effect_index` and its parameters (`delay`, `patrol_num`,
`breath_offset`, `breath_level`, `color_shift`) are named and shaped
identically to the real driver. But the actual curve math for
"patrol"/"breath"/"rainbow"/"demo" likely lives inside Valve's EC firmware as
compiled machine code. So:

- **`manual`** is a genuine, exact passthrough - whatever you write to
  an individual LED's `brightness`/`multi_intensity` sysfs files comes
  out the other end unmodified.
- **`patrol` / `breath` / `rainbow`** are *our* reimplementations in
  `steamos_wled_bridge.py`, tuned by eye against Valve's promo photo
  and the general vibe of what the parameter names imply. Good enough
  to look right, not something to assume is byte-identical to the
  original. They now also use each LED's own color as written by
  Steam's "Control LED strip colors individually" (confirmed via dmesg
  that Steam writes real per-LED colors through `brightness_set` even
  for named effects, not just `manual`), falling back to a hardcoded
  guess color only when nothing's been set yet.
- **`factory` / `demo`** have no implementation yet (the bridge logs a
  warning and goes dark) - we have no reference for what these even
  look like beyond the name existing in the sysfs enum.

**`delay`'s direction and range**, both confirmed empirically (Steam's
speed slider + `dmesg`, and cross-checked against the real
`leds-valve.c` source - see `SW_DELAY_RANGE_MIN`/`MAX` in
`steamos_wled.c`):

- Native range is **0 to 20**, not the 1-100 originally guessed from a
  `steamui.so` strings-table hit - that figure is almost certainly a
  UI-facing "Speed" percentage that the client scales down to this
  native range before writing to sysfs.
- Patrol and rainbow both get **slower as `delay` increases**. Breathe
  was confirmed to do the **opposite** on real hardware (higher delay
  = faster) - plausibly because each named effect was its own firmware
  routine, free to interpret the shared register however was
  convenient. `steamos_wled_bridge.py` deliberately standardizes all
  three on the patrol/rainbow direction anyway: predictable, consistent
  behavior across effects matters more for this reimplementation than
  faithfully reproducing what looks like a firmware inconsistency.
- The bridge maps `delay` to speed/period with a straight linear
  interpolation across the 0-20 range (`linear_from_delay()`), not a
  `speed = k / delay` curve - the latter is steep near `delay=0` and
  flat near `delay=20`, which felt like "nothing happens until near the
  end of the slider, then it changes fast."

### Effects in the Steam UI: why only four (plus off)?

The `effect` attribute accepts all eight names above, but Steam's
Settings > Customization panel only ever offers four, plus off:

| Steam UI label | written to `effect` |
| --- | --- |
| Solid color | `normal` |
| Breathing | `breath` |
| Rainbow | `rainbow` |
| Patrol | `patrol` |
| Off / Cancel | `off` |

That shortlist is hardcoded in the client (`steamui.so`'s
`CLEDController` / `CLEDDeviceSysfs` pair and the `LEDManager` RPC on top
of it), not derived from whatever `effect_index` reports - so no change
to this module can add a fifth button. `factory` and `demo` are OEM /
internal states and `manual` is the mode the client uses to write
individual colors itself (see the download bar below); none of the three
is ever offered as a user-facing choice. Any extra effect has to be
rendered by the bridge from outside the Steam UI.

### Download progress: it is not an effect

Steam's progress bar never arrives as an `effect` value, and there is no
progress number anywhere in this interface. What the client does is
switch its own LED manager mode - `SetManagerMode` takes `2` (idle),
`3` (download) or `4` (customize) - and, while the download mode is
active, write each LED of the strip individually (`multi_intensity` plus
`brightness`) several hundred times per second in `manual` mode,
advancing a partly lit bar along the strip. Two independent projects
built on real Steam Machines (`couchside`, `SteamOS-Utility-Center`)
describe the same behaviour, and both ended up yielding the device to
Steam rather than repainting it.

For this project that means:

- Neither the kernel module nor the bridge needs download-specific
  code: those per-LED writes land in `sw_set_brightness()`, turn into
  ordinary `manual` frames, and are forwarded to WLED/USB like any other
  color.
- What gates it is the client. If Steam never selects its download mode,
  nothing is written and the bridge has nothing to forward. Only the OS
  identity check described below is known to unlock the Customization
  panel itself; its download mode has been observed on genuine Steam
  Machines, has not been verified on other hardware, and cannot be
  triggered from the bridge.

So when the strip shows no progress while downloading, the question is
"is Steam writing frames at all" - answered by the frame summary line or
by `tools/led_watch.py`, both covered under Debugging below.

## One-click installation

Run the installer as root on SteamOS 3.x, Bazzite (or another rpm-ostree
Fedora image), Nobara, or CachyOS:

```sh
sudo ./install.sh --wled 192.168.1.50 --num-leds 8
```

The installer detects the distribution and prepares the kernel build
environment before asking configuration questions:

| Distribution | What the installer does |
| --- | --- |
| **SteamOS** | Temporarily disables `steamos-readonly`, installs `base-devel`, the matching `linux-neptune-*-headers`, Tkinter, and polkit, then re-enables the read-only rootfs on exit. The Steam compatibility launcher is skipped because Steam already sees `ID=steamos`. |
| **Bazzite / rpm-ostree** | Layers only the missing `kernel-devel`, `gcc`, `make`, Python/Tkinter, and polkit packages with `rpm-ostree`. If anything had to be layered, it exits and asks you to reboot, then run the same command again. |
| **CachyOS / Arch** | Finds the package that owns the running kernel (`linux-cachyos`, `linux-cachyos-lts`, ...) and installs its matching `*-headers` package, `base-devel`, Tkinter, and polkit. If the running kernel was built with Clang, it detects that from the kernel configuration and uses/installs Clang and LLVM for the module build. |
| **Nobara / Fedora** | Installs `kernel-devel-uname-r == $(uname -r)`, falling back to the default `kernel-devel`, plus `gcc`, `make`, Python/Tkinter, and polkit. |

### Automated compatibility checks

The [compatibility workflow](.github/workflows/compatibility.yml) runs the
Python tests and shell checks, exercises the SteamOS/Bazzite/Nobara/CachyOS
detection branches, and tests SteamOS/CachyOS kernel-header selection with
a mocked `pacman`. A separate shell test verifies that kernel build outputs
stay under `kernel/.build/` and are removed by `make clean`. It also installs
the manager's build/runtime packages in
Fedora and Arch containers, validating the package names and Tkinter/polkit
availability without installing those operating systems on your machine.

These checks do not load a kernel module or fully reproduce each system's
booted kernel, Secure Boot, systemd, or Steam session. Those still require
testing on a matching machine or disposable VM; the CI checks catch common
installer and package regressions earlier, but are not a guarantee of
complete hardware compatibility.

The module is always built in `/opt/steamos-wled/kernel` and loaded with
`insmod`; nothing is written to `/lib/modules`. On immutable systems this
is what makes the install possible at all. It also lets the bridge service
rebuild the module automatically at startup when the prebuilt `.ko` does
not match the running kernel and matching headers are installed. If a
kernel update arrives without matching headers, the service logs which
headers are missing; install them and restart `steamos-wled.service` or
re-run `sudo ./install.sh`.

With Secure Boot enabled, the module must be signed with a key the
firmware trusts. The installer signs it with the Fedora `akmods` key when
`/etc/pki/akmods` is present (Nobara and some Bazzite setups); otherwise
sign it with your own enrolled key or disable Secure Boot.

Native Steam at `/usr/bin/steam` is required for the compatibility
launcher; Flatpak Steam runs in a sandbox that cannot access the kernel
device.

Without command-line options, the installer is interactive and displays
editable defaults for:

- output mode (`wled`, `usb`, or `both`)
- WLED IP address and UDP port
- USB serial device, baud rate, and protocol
- physical output LED count

Press Enter to accept a displayed default. Command-line options override
the corresponding prompt. Use `--no-prompt` for unattended/scripted
installation. For example:

```sh
sudo ./install.sh --no-prompt \
  --output-mode usb \
  --usb-device /dev/ttyACM0 \
  --usb-protocol adalight \
  --usb-baud 115200 \
  --num-leds 64
```

The installer enables and starts the LED bridge service immediately.
On Bazzite, Nobara, and CachyOS it installs
`/usr/local/bin/steam-steamos-wled` and a `/usr/local/bin/steam` symlink,
so both Desktop Mode and the Game Mode session (`CLIENTCMD="steam ..."`,
resolved through `PATH`) load Steam with the SteamOS-identity shim. Any
existing `/usr/local/bin/steam` is backed up under
`/var/lib/steamos-wled/launcher-backups` and restored by the uninstaller.
For the detected desktop user, it also creates a per-user override of the
Steam desktop shortcut under `~/.local/share/applications` when the system
shortcut launches `/usr/bin/steam` directly. System package files are left
untouched, and uninstall restores or removes the user override.
It also offers to add Steam to the detected desktop user's autostart
(enabled by default); use `--no-steam-autostart` to opt out or
`--steam-autostart` to enable it without prompting. SteamOS skips the
launcher and autostart. The installer disables the previous
`steamos-led-wled` and `leds-valve-shim` services when present to prevent
duplicate Valve LED devices.

On Desktop Mode, open **SteamOS WLED Settings** from the desktop application
menu to edit the output settings. **Save and Apply** validates the values,
updates the configuration, and restarts the service. On non-SteamOS systems,
the manager also lets you toggle Steam's desktop-login autostart. On
SteamOS, it temporarily unlocks the read-only root filesystem while saving
and restores its previous state afterward. The manager selects Chinese or
English from the desktop language by default; use the language selector to
override it. Your choice is saved for the current desktop user. When Steam
autostart is enabled on other distributions, it opens the regular Steam
window at desktop login rather than starting silently in the tray.

The installer builds and loads `steamos_wled`, installs the udev rule,
service, and bridge. Use `--output-mode usb` or `--output-mode both` for
USB serial output. Run `sudo ./install.sh --help` for all options.

With `--output-mode both` the two legs are independent: if the WLED
device is unreachable, or the USB adapter is missing/unplugged, only that
leg stops receiving frames - the other one keeps working and the service
stays up. The USB leg is opened lazily and retried every 5 seconds, so
it recovers by itself once the adapter is plugged back in; look for
`USB serial device ... unavailable` or `Disabling ... LED output`
warnings in the journal. Frames are also delivered per leg on separate
worker threads (newest frame wins), so a stalled leg cannot slow the
other one down.

To remove the installation:

```sh
sudo ./uninstall.sh
```

The uninstaller stops the bridge and conflicting legacy services, unloads
the virtual LED module, and restores or removes project files according to
the pre-install manifest. It also restores previously recorded enabled and
running states for the legacy services and any `/usr/local/bin/steam` it
replaced.
On SteamOS it temporarily disables `steamos-readonly` so the files can be
removed, then restores the previous read-only state. On new installations,
the manifest restores the configuration and project files to their
pre-install state. Installations from older versions without a manifest
preserve `/etc/steamos-wled.conf` by default; pass `--remove-config` to
delete it.

Uninstallation deliberately leaves system build tools, Python/Tkinter,
polkit, and kernel headers installed.

The SteamOS compatibility path is provided by an `LD_PRELOAD` shim:
`/etc/os-release` is never rewritten. The shim only presents SteamOS
identification to Steam and is installed in `/opt/steamos-wled/spoof`.

Standard out-of-tree kbuild module:

```sh
cd kernel
make                                    # builds .build/steamos_wled.ko against the running kernel
sudo modprobe led-class-multicolor      # dependency; not always auto-loaded
sudo insmod .build/steamos_wled.ko num_leds=17
```

Kbuild output is kept under `kernel/.build/` so generated files do not
mix with the source files. Run `make clean` to remove that build directory.

`led-class-multicolor` provides `led_mc_calc_color_components` and
`devm_led_classdev_multicolor_register_ext`, which this module needs.
If it isn't loaded yet, `insmod` fails with `Unknown symbol` errors for
those two symbols (`dmesg` will show them).

Or, using the Makefile's convenience targets, which modprobe the
dependency automatically:

```sh
make load NUM_LEDS=17     # build + insmod in one step
make reload                # rmmod + rebuild + insmod, for iterating
make unload
```

### Permissions: root-only by default

Both `/dev/steamos_wled` and the LED classdev sysfs attributes
(`effect`, `multi_intensity`, `brightness`, etc.) are root-owned by
default - fine for `sudo`-driven manual testing, but it silently
blocks anything running as an ordinary user, including the Steam
client itself and `steamos_wled_bridge.py`. The module sets its own
misc device node to `0444` (read-only is enough - `sw_dev_fops` never
implements `write`), but the classdev sysfs attributes are a mix of
this module's own and ones created by the `led-class-multicolor` core,
so they're handled via a udev rule instead:

```sh
cd kernel
make udev-install
```

One-time setup; the rule persists across reboots and module reloads.

### The SteamOS-specific catch

`KDIR` must point at headers matching the *exact* running kernel -
Valve's `neptune` branch, not a generic Arch `linux-headers` package.
Valve ships matching headers as versioned packages
(`linux-neptune-61-headers`, `linux-neptune-72-headers`, ...), and
`install.sh` detects the running kernel and installs the right one
automatically. Two constraints remain:

- The root filesystem must be unlocked (`sudo steamos-readonly disable`)
  while headers are installed or the module is rebuilt. The installer
  does this and restores the previous state on exit.
- SteamOS updates replace the root filesystem. Re-run `sudo ./install.sh`
  after an OS update so the headers and `/opt/steamos-wled` are recreated
  for the new kernel.

The module is built in `/opt/steamos-wled/kernel` and loaded with
`insmod` by `steamos-wled.service`, so nothing under `/usr/lib` is
modified. The loader itself lives at
`/usr/local/bin/steamos-wled-load-module` and rebuilds the module at
service start when the kernel changed and matching headers are
installed. This covers the same "rebuild on every SteamOS kernel update"
problem the community's `SteamOS-Utils` project solves with DKMS, without
adding a DKMS dependency.

The bridge service runs as root because `ExecStartPre` needs root to load
the module. Steam itself runs as the desktop user and talks to the
udev-chmodded sysfs attributes, so the LED interface remains available to
it.

## Running the bridge

```sh
python3 bridge/steamos_wled_bridge.py --wled 192.168.1.50
```

No dependencies beyond the Python 3 standard library. `--debug` for
verbose logging, `--device`/`--port` if you need non-default paths.
Ctrl+C exits cleanly and blanks the strip on the way out.

### Unit tests

```sh
cd bridge && python3 -m unittest -v
```

Covers only the pure logic (`linear_from_delay()`, `apply_gamma()`,
`dial_response()`, `remap_rgb()`, and `FrameStats`' rate/bar/edge
accounting) - no threads, sockets, or kernel module involved.
Deliberately narrow scope: those functions are where the real bugs found
while testing against actual hardware/Steam lived (a falsy-zero fallback
silently replacing `brightness_scale=0` with full brightness, gamma
applied in the wrong direction for a dial vs. a shape, an envelope curve
steep at the wrong end). The renderer classes and `run()` loop aren't
covered - meaningfully testing those would need real or simulated
hardware either way, for much less payoff.

## Testing without real LEDs yet

Once the module is loaded, you can drive "manual" mode by hand to
sanity-check the whole pipeline before touching WLED at all:

```sh
echo manual | sudo tee /sys/class/leds/valve-leds\[0\]/effect
echo "255 0 0" | sudo tee /sys/class/leds/valve-leds\[0\]/multi_intensity
echo 255 | sudo tee /sys/class/leds/valve-leds\[0\]/brightness
```

With the bridge running and pointed at a real WLED device, LED 0
should go solid red. `effect` is shared across all LED class devices
(same as the real driver - see `sw_attr_group` being added to every
classdev in `steamos_wled.c`), so you only need to set it once.

## Debugging

Two independent layers, each with its own debug switch - a write can
be visible in one without the other, so check both when something
doesn't seem to be taking effect.

**Bridge (userspace, Python):** run with `--debug` for verbose
logging:

```sh
python3 bridge/steamos_wled_bridge.py --debug --wled 192.168.1.50
```

At the default (info) level the bridge logs **one summary line per
second** while frames are arriving, not one per frame:

```
218 frames/s effect=manual lit=7/17 ███████░░░░░░░░░░ - Steam is driving the strip
```

The frame rate and the bar are the only way this interface exposes a
download in progress (see "Download progress" above): `lit` is the
number of LEDs showing a meaningful level, so a bar that grows while the
rate stays in the hundreds is Steam painting its progress bar. The line
is logged at info while frames arrive at animation speed and on the two
transitions between "animating" and "settled"; slower updates are logged
at debug only, so a strip that was set once costs a single line. With
`--debug`, every frame also dumps its full header and a compact hex
RGBA dump (`rrggbb` per LED). Since Python doesn't hot-reload, remember
to actually restart the bridge process after pulling in changes to it -
a stale running process will silently keep executing the old code with
no indication anything's outdated.

**Raw frame stream:** when the question is whether Steam writes
anything at all, skip the bridge and watch the device directly. The misc
device has a single reader, so stop the service first:

```sh
sudo systemctl stop steamos-wled
python3 tools/led_watch.py            # add --raw for every frame, --duration 30 to bound it
sudo systemctl start steamos-wled
```

It prints the same frame rate and bar, plus a line whenever the effect
or its parameters change, which makes a download's per-LED paint obvious
and tells "Steam is not writing" apart from "the bridge dropped it".


**Kernel module:** every write path (`enabled`, `effect`, the generic
byte fields, and per-LED `brightness_set`) has `dev_dbg()` tracing,
gated behind the kernel's dynamic debug so it's silent by default and
costs nothing when off. Enable it per-module:

```sh
echo 'module steamos_wled +p' | sudo tee /sys/kernel/debug/dynamic_debug/control
sudo dmesg -wH
```

This is the most reliable way to confirm whether a write is even
reaching the driver at all - useful for telling apart "nothing wrote
to this attribute" from "it wrote, but something downstream (the
bridge, WLED, permissions) didn't pick it up." It's also what
conclusively proved the Steam client's real Customization panel
doesn't touch `valve-leds[N]` at all unless `Plat_IsSteamOS()` passes
(see below) - as opposed to `-testled`'s stub entries, which never
touch it regardless.

### If the service keeps restarting

Check what systemd actually runs before anything else:

```sh
systemctl cat steamos-wled
journalctl -u steamos-wled -n 40 --no-pager
```

A unit generated by an older installer may pass an empty placeholder as
`--wled` (`... --wled --port 21324 ...`). argparse then aborts with
`argument --wled: expected one argument`, exit code 2, and systemd
restarts it forever - the loop looks like a bridge crash, but nothing in
the bridge ever started. Re-run `sudo ./install.sh` to regenerate the
unit, and prefer keeping the connection details in
`/etc/steamos-wled.conf` with no command-line overrides in the unit.
`--wled ""` now falls back to the config file, but a flag with no value
at all still cannot be recovered.

## Confirmed against the real Steam client (steamui.so strings)

Everything above was reverse-engineered from the kernel side only
(`leds-valve.c`), with no independent confirmation of what actually
consumes that interface. A strings dump of `steamui.so` (from the
bootstrap Steam archive) around a `valve-leds` hit settled several
open questions and corrected one bug.

**The architecture differs from the initial assumption.** LED control
isn't in `steamos-manager` - its D-Bus interface has nothing
LED-related. It's native to the Steam client itself: a
`CLEDController` / `CLEDDeviceSysfs` pair in `steamui.so` (source:
`steamUI/ledcontroller.cpp` per embedded debug paths), exposing a
`LEDManager` RPC surface to the client's own WebUI layer -
`LEDManager.GetState`, `SetEnabled`, `SetColor`, `SetSpeed`,
`SetEffect`, `SetBrightness`, `NotifyStateChanged`. So "exposed to
SteamOS as a device" was right, but the thing doing the exposing is
the Steam client binary, not a system daemon.

**Path handling confirmed exactly.** The client hardcodes exactly two
known LED devices by sysfs path prefix:
```
#LED_JoystickRing   /sys/class/leds/go_s:rgb:joystick_rings
#LED_FrontBar       /sys/class/leds/valve-leds
```
(plus a generic `/sys/class/leds/*` glob for enumeration - see the
`-led-enumerate-sysfs-all` launch option below). `valve-leds` + the
`%s[%d]` format string is an exact match to what `steamos_wled.c`
already registers. `multi_intensity` shows up verbatim too. No
`sys_vendor`/`product_name`/`Fremont`/`F7F`/DMI strings appear
anywhere near this - not conclusive on its own, but a real point in
favor of "the client just checks the path, no separate hardware gate."

**The user-facing effect names aren't quite the kernel enum.** The UI
layer references `patrol`, `breathe`, `rainbow`, `solid` - noticeably
not identical to `leds-valve.c`'s sysfs enum (`patrol`, `breath`,
`factory`, `normal`, `off`, `rainbow`, `demo`, `manual`). Note `breathe`
(UI) vs. `breath` (kernel enum) specifically.
Most likely explanation: `steamui.so`'s Settings panel shows a curated,
prettier subset of user-facing labels, translated internally to the
lowercase kernel-enum values before they ever get written to the
`effect` sysfs file - `factory`/`off`/`demo` are plausibly
internal/OEM-only states never exposed as UI buttons at all. This
requires no change to `steamos_wled.c`, which just accepts whatever
gets written to `effect` against the real kernel-side name list,
unaffected by whatever the UI chooses to call things.

**Two hidden Steam launch options, straight from the strings table -
now tested, with a conclusive negative result:**
```
-testled                   Create a test LED device
-led-enumerate-sysfs-all   Enumerate all sysfs LED devices
```
Passing both (plus `SteamDeck=1` to spoof Deck identity) makes "Test
LED" and "Test LED Multi" entries appear under Big Picture's
Customization menu. But:

- Those entries **only appear when `-testled` is present.** Dropping
  it - even with `-led-enumerate-sysfs-all` and `SteamDeck=1` still
  set - makes them vanish entirely. `-led-enumerate-sysfs-all` alone
  does not surface `valve-leds[N]` as a controllable entry anywhere in
  the UI.
- Pressing "Test LED Multi" produces **zero writes** to any
  `valve-leds[0]` sysfs attribute. Confirmed conclusively via kernel
  dynamic debug (`dev_dbg()` tracing added to every write path -
  `enabled`, `effect`, the generic byte fields, and per-LED
  `brightness_set`) staying completely silent through the button
  press, with correct sysfs permissions already in place (see
  "Permissions" above) - so this isn't a permissions or polling-window
  artifact.

**`-testled`'s "Test LED"/"Test LED Multi" entries are synthetic,
in-memory test stubs**, not a real enumeration of `/sys/class/leds/*` -
"Create a test LED device" in the strings table turns out to be
literal. Pressing them never touches `valve-leds[N]` at all, confirmed
via kernel dynamic debug (`dev_dbg()` tracing on every write path)
staying completely silent through the button press.

This left the real DMI-check question from the Architecture section
still open, though - so what actually gates whether Steam's real
Customization panel will list and write to a real LED device? Another
`steamui.so` strings pass, this time grepping broadly rather than just
around `valve-leds`, found the answer: **`Plat_IsSteamOS()`** (plus
siblings `Plat_IsSteamOSGameMode`, `Plat_IsGamescope`,
`Plat_IsSteamOSManagementEnabled`), gating a huge surface of
SteamOS-exclusive functionality - not just LEDs. This is *not* a DMI
check; it's almost certainly just `/etc/os-release`'s `ID=` field.

**Tested by temporarily bind-mounting a modified `/etc/os-release`** -
not editing the real file, so nothing needed restoring afterward
beyond a plain `umount`:

```sh
steam -shutdown && sleep 3   # Steam may cache the value at cold start

sed 's/^ID=bazzite/ID=steamos/' /etc/os-release | sudo tee /tmp/fake-os-release > /dev/null
sudo mount --bind /tmp/fake-os-release /etc/os-release

# ... test here ...

sudo umount /etc/os-release   # revert - nothing was ever overwritten
steam -shutdown                # restart again so it re-reads the real value
```

Only the `ID=` line is changed from the real file - everything else
(hostname, version, branding fields) stays genuinely accurate, to keep
the blast radius as small as possible while testing. Worth noting this
is **not risk-free**: `/etc/os-release` is read by a lot more than
Steam (`rpm-ostree`, `flatpak`, PackageKit, Bazzite's own tooling all
key off `ID=`), so avoid running any of those while the fake file is
mounted, and prefer a real or namespace-scoped SteamOS identity over
leaving this mounted long-term.

**Result: this fully unlocks real Steam-driven control.** SteamOS-
themed boot/loading assets appeared immediately, and - unlike
`-testled`'s stubs - Customization's actual effect selection and
per-LED "Control LED strip colors individually" started genuinely
writing to `valve-leds[N]` (confirmed via `dmesg`, and end-to-end via
the bridge driving a real WLED strip). So: **running on genuine
SteamOS, or presenting as it via this bind-mount trick, is a hard
requirement for Steam's own Settings UI to drive this project's LEDs
at all** - it's gated behind OS identity, not hardware identity as
originally suspected. This doesn't affect the kernel module or
`steamos_wled_bridge.py` themselves, which work identically regardless
of `/etc/os-release` - it only affects whether *Steam's own UI* will
bother touching the device; direct sysfs writes (manual, or scripted -
see "Testing without real LEDs yet" above) always work no matter what
`ID=` says.

## Alternative backend considered: OpenRGB + motherboard ARGB header

Before settling on ESP32 + WLED as the backend, we looked into
skipping the microcontroller entirely by wiring the strip straight
into a motherboard's onboard 5V ARGB header and driving it with
[OpenRGB](https://openrgb.org) instead. Documenting the findings here
since it's a reasonable thing to reconsider later, but isn't currently
the recommended path.

**The premise holds up:** "ARGB" is purely a PC-industry marketing
term (Asus Aura, MSI Mystic Light, Gigabyte RGB Fusion, ASRock
Polychrome) for the same single-wire WS2812B/WS2811-family protocol
at 5V - a standard WS2812B strip plugs directly into a 3-pin 5V ARGB
header, no translation needed. OpenRGB's own SDK is solid too: a
documented, versioned binary TCP protocol (default port 6742), with
an existing mature Python client (`openrgb-python`) - meaningfully
lower integration risk than hand-rolling a protocol, which is what we
had to do for WLED's DNRGB.

Hardware-wise this would work: the ASUS PRIME B650M-A WIFI II has an
"Addressable Gen 2" header (ASUS's name for exactly this).

**The blocker is Linux-specific, and it's real:** per OpenRGB's own
wiki, ASUS and ASRock motherboards put their RGB controller behind an
SMBus interface that is *not accessible from an unmodified Linux
kernel* - OpenRGB ships its own out-of-tree kernel patch just to
expose the second SMBus interface (the one that actually reaches
motherboard LEDs), and that patch isn't upstreamed into mainline Linux
as of their current docs. Practically, that means this route would
require:

- A **second** out-of-tree kernel patch, separate from and in addition
  to `steamos_wled.c` here, stacked on top of Valve's already-custom
  `neptune` kernel branch - compounding the same "rebuild on every
  SteamOS kernel update" burden discussed above, but for a patch we
  don't own or control.
- No guarantee of a clean result even after doing that work - there
  are real user reports of OpenRGB/amdgpu-DM I²C issues on similar
  current-generation AM5 boards, i.e. this corner of OpenRGB-on-Linux
  isn't fully mature yet.

**Conclusion: ESP32 + WLED stays the primary plan.** It needs exactly
one kernel module (this repo's) and zero additional patches; WLED's
Linux/network story is mature and doesn't depend on motherboard-vendor
SMBus quirks at all. Worth revisiting the OpenRGB route later purely
as a "remove the ESP32" stretch goal, not as a reliability upgrade.

## License

GPL-2.0-or-later. See [LICENSE](LICENSE).
