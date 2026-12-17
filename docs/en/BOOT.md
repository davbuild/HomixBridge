[🇬🇧 English](BOOT.md) · [🇪🇸 Español](../es/BOOT.md)

# Boot image (boot.img)

The boot image is where everything that turns this hub into a bridge lives: it is **not in `/system`**. It is built by
`boot/build_boot.py` from the factory boot image, without touching the kernel.

## Input and output

| | |
|---|---|
| Input | `base/boot_part.img`: the original BOOTIMG partition (16 MB, `/dev/block/mmcblk0p7`, `0x1D00000`) |
| Recipes | `boot/overlay.json`, `boot/homix.rc` and the files in `boot/ramdisk/` |
| Output | `dist/boot.img` |

```bash
python boot/build_boot.py            # or: python homix.py build
```

The output is **reproducible** on the same PC (gzip without timestamp, fixed inodes). It includes that PC's adb public key, so
the sha1 differs from one PC to another. Each firmware keeps its
kernel, `init` and SELinux policy, and only the lines below are changed. An already modified boot is rejected.

## What changes in the ramdisk

`default.prop` and `init.rc` are **patched**, not replaced, following `overlay.json`; `add` lists the new files (with fixed mode
and inode so the result is identical).

| File | Action | Purpose |
|---|---|---|
| `default.prop` | patch | `ro.secure=0`, `ro.debuggable=1`, `ro.adb.secure=0`: root adb; on 2022-03 no key is needed |
| `init.rc` | patch | disables the Viva services that exist (`disable_services`), removes Dropbear and appends `boot/homix.rc`: cancels network adb and starts the three Homix services |
| `adb_keys` | add | adb public key of the PC that builds the image (`~/.android/adbkey.pub`). The 2019-10 `adbd` requires it |
| `sbin/homix-zigbee.sh` | add | serial→TCP bridge |
| `sbin/homix-io.sh` | add | ToF sensor, mute button and LED |
| `sbin/homix-alexa.sh` | add | Alexa and its TLS broker |

On a firmware other than the tested one, the three Homix services also get `seclabel u:r:shell:s0`, because Android refuses to start
a service for which its SELinux policy gives no domain (the bootloader of this hub starts SELinux in permissive mode). Not yet
tested on a hub.

### adb over USB only

`/system/build.prop` sets `service.adb.tcp.port=5555` and cannot be remounted. That is why `init.rc` overrides it
(`on property:service.adb.tcp.port=5555` → `0`, and again on `sys.boot_completed=1` with an `adbd` restart). The clean system
image (see [CLEAN_IMAGE.md](CLEAN_IMAGE.md)) does not carry those properties either, so both sides agree.

### Services (`init.rc`)

- **HomixZigbee**: `/sbin/homix-zigbee.sh serve`: `tcpsvd -c 1 0.0.0.0 6638` to `/dev/ttyS0` at 115200 with XON/XOFF flow control
  (`ixon ixoff`). It accepts **one** connection; Zigbee2MQTT connects with `tcp://<hub>:6638` and `adapter: ezsp`
  (see [ZIGBEE2MQTT.md](ZIGBEE2MQTT.md)).
- **HomixIO**: reads the ToF sensor (`/dev/homix/tof`), the mute button (`gpio-keys`, event 5, key `0xF0`, with
  `getevent -c 1`; in a pipe getevent delivers no events) → `/dev/homix/mic_mute`, and sets the red LED with the mute by writing
  to `/proc/rgb` (`led R G B`). The HomixBridge app reads and writes those files.
- **HomixAlexa**: starts `mosquitto` (TLS 8883, original certificates from `/data/misc/mosquitto/root`) with a bridge to the MQTT
  broker the app uses (it reads the app's `cfg.xml`) and `viva-alexa` (AVS SDK). It handles login/logout through
  `/dev/homix/alexa_cmd`. All the material is in `/data/local/avs` (see `python homix.py data`). On the 2019-10 firmware those
  two program names are scripts that drive Amazon's `SampleApp` instead (see [ALEXA.md](ALEXA.md)).

## Testing a change without flashing blindly

`/sbin` is read-only. To test a script: `adb shell su root setprop ctl.stop HomixAlexa` and run it by hand (init restarts the
service if you kill it). When it works, copy it to `boot/ramdisk/sbin/`, add/adjust `overlay.json` and rebuild.

## Flashing

```bash
python homix.py flash   # writes the boot (and system) through the MediaTek preloader
```

By hand: `adb push dist/boot.img /data/local/tmp/`, `su root busybox dd of=/dev/block/mmcblk0p7 bs=4096`, and read it back with
`adb exec-out` (the normal shell corrupts binaries) comparing the sha1. Then `adb reboot`. If the hub does not boot, flash the
original boot from `base/boot_part.img` or restore the full backup.
