[🇬🇧 English](CLEAN_IMAGE.md) · [🇪🇸 Español](../es/IMAGEN_LIMPIA.md)

# Clean system image

Goal: an Android 6.0 `/system` with the **stock AOSP** status bar, navigation bar and Settings, without Viva's software, and
with everything that works on the hub today: the HomixBridge app, Alexa and the Zigbee bridge.

What makes the hub work, and where each piece lives:

| Piece | Where it lives | How it gets there |
|---|---|---|
| adb over USB, Homix services, Zigbee→TCP | ramdisk of the **boot** image | `dist/boot.img` ([BOOT.md](BOOT.md)) |
| SystemUI, Settings, Launcher3 (AOSP 6.0) and HomixBridge | `/system/priv-app` | `dist/android_clean.img` |
| Alexa (`viva-alexa`, AVS SDK, models, `mosquitto`) | `/data/local/avs` | `dist/alexa_payload.tar` + `python homix.py data` |
| TLS certificates and the Alexa token | `/data` | already on the hub, left untouched |

`python homix.py` does the whole process (tool and driver checks, backup, build, flash). This page explains what happens at
each step.

## 1. Backup and originals

The images are built from **your** original system, which is not distributed with the project.

`homix.py` reads the whole eMMC (3.69 GB) and the preloader (`EMMC_BOOT_1`, 256 KB) of the hub through the MediaTek preloader with
mtkclient, waiting while you power the hub off and on. The result is in `backup/` (`homix_boot0_preloader.bin`,
`homix_emmc_full.bin`).
**Keep it**: it is your way back. If you already have a backup, pass it with `--backup <path>`.

The two partitions that are used are cut from that full dump (`python homix.py extract <backup>`):

| File in `base/` | Partition | Offset in the dump | Size |
|---|---|---|---|
| `boot_part.img` | BOOTIMG (`mmcblk0p7`) | `0x1D00000` | 16 MB |
| `android_part.img` | ANDROID (`mmcblk0p19`, ext4) | `0x8000000` | 1 GB |

The factory boot has sha1 `01309e94e58fc506176398fc98d53a6cf98a74bf`. The built boot includes your PC's adb
key, so its sha1 is different on every PC. `base/` is not versioned.

## 2. Build

```bash
python homix.py build     # boot + system (--apk also rebuilds the APK)
```

`system` runs `system/build_system.py` following `system/overlay.json`:

1. Copies `base/android_part.img` (the original is never touched).
2. Loop-mounts it and **extracts the Alexa payload** to `dist/alexa_payload.tar`, from these paths of the original:

   | Original | In `/data/local/avs` |
   |---|---|
   | `bin/viva-alexa` | `viva-alexa` |
   | `etc/viva-avs/AlexaClientSDKConfig.json` | `AlexaClientSDKConfig.json` |
   | `etc/viva-avs/lib/` | `lib/` (80 SDK libraries) |
   | `vendor/viva-avs/` | `models/` (`AM_*.bin` models, D5P firmware) |
   | `vendor/viva/mosquitto/bin/mosquitto` | `mosquitto` |
   | `vendor/viva/mosquitto/lib/` | `mlib/` (libssl, libcrypto) |

   The 2019-10 firmware has `bin/SampleApp` instead: it has fixed paths, so `SampleApp`, `etc/viva-avs` and `vendor/viva-avs`
   stay in `/system` (step 3 does not delete them) and the payload is the two scripts of `system/sampleapp/`. It has no MQTT: see
   [ALEXA.md](ALEXA.md).

3. Deletes Viva and Dropbear: `VivaGatewayClient`, `VivaLauncher`, the `viva-*` daemons and their scripts, `vendor/viva*`,
   `etc/viva-avs`, `libviva-dbus*`, `dropbear*`.
   Kept because `viva-alexa` reads them from `/system`: the voice models `vendor/viva-avs/AM_*.bin` and
   `vendor/viva/model.properties`. The audio chip update file (`D5P*`) is removed, so Alexa never reflashes the chip.

4. Installs the APKs of `system/apps/` (SystemUI, Settings, Launcher3, HomixBridge) in `priv-app`, owned by root, mode 644,
   SELinux label `u:object_r:system_file:s0`.
5. Appends to `build.prop`: `persist.service.adb.enable=1`, `persist.service.debuggable=1`, `persist.sys.usb.config=adb` and
   `qemu.hw.mainkeys=0` (on-screen navigation bar).
6. Unmounts, runs `e2fsck` and verifies (deleted paths, hash of each APK, `build.prop` lines). Only the harmless warning
   *"Padding at end of inode bitmap is not set"*, which the original image already has, is accepted; any other error aborts.

Loop-mounting an ext4 image needs root. On Windows/macOS it runs inside Docker (`debian:stable-slim`, `--privileged`: Docker
must be running); on Linux as root it runs directly (`USE_DOCKER=1` forces Docker).

## 3. Flash

```bash
python homix.py flash    # writes boot and system through the preloader (mtkclient); the rest of the eMMC is untouched
python homix.py data     # Alexa payload over adb, once the hub has booted with the new boot image
```

`flash` refuses images built from another hub's firmware, and reads the written area back to compare it. `flash` prepares the area between the boot and system partitions (your backup with the new images on top) and writes just that
range, then the hub is power-cycled. After the first boot, `python homix.py data` copies the payload and `alexa/mosquitto.conf` to
`/data/local/avs`; it does **not** touch the token, and on the 2022 firmware it creates the TLS certificates only if they are
missing. Afterwards, sign in to Alexa (see [ALEXA.md](ALEXA.md)).

If the hub already has `/data/local/avs`, flashing the image is enough: it keeps working with what is there. AOSP apps installed
in `/data/app` through adb end up duplicated with those in `/system`; the installed version wins if it is newer, and you can remove
them with `adb shell pm uninstall -k --user 0 <package>` if you want to keep only the system ones.

## The apps in `system/apps/`

| APK | Origin |
|---|---|
| `SystemUI.apk`, `Settings.apk`, `Launcher3.apk` | AOSP 6.0 (`system-images;android-23;default;armeabi-v7a`), de-odexed and signed with the AOSP test platform key |
| `HomixBridge.apk` | `apk/build.sh` (`python homix.py build --apk` copies it to `system/apps/` by itself) |

The AOSP APKs are already generated and tested on the hub; redo them only if you want another version:

1. Download the android-23 system image with `sdkmanager` and take `priv-app/{SystemUI,Settings,Launcher3}` and `boot.oat` from
   its `system.img`.
2. They are **odexed**: de-odex with `baksmali deodex -b boot.oat <app>.odex` (baksmali/smali 2.5.x plus Guava's `failureaccess`
   library), reassemble with `smali` and put `classes.dex` into the APK.
3. Align with `zipalign` and sign with the AOSP test platform key (`platform.pk8` + `platform.x509.pem`, public, in the AOSP
   repository under `build/make/target/product/security/`). System apps with `sharedUserId` `android.uid.system` must be signed with it.
4. **SystemUI**: change `sharedUserId="android.uid.systemui"` to `android.uid.system` in the binary manifest (rewriting the AXML
   string pool). The hub already uses uid 1000 for it; otherwise it fails with `INSTALL_FAILED_SHARED_USER_INCOMPATIBLE`.
5. After installing SystemUI through adb it has to be started: `am startservice -n com.android.systemui/.SystemUIService` (with the
   image, the system starts it).

## Verification status

The image builds and passes its **offline** checks (deleted paths, hashes, `build.prop`, `e2fsck`). A hub with the 2019-10
firmware booted after being flashed with this program. The 2022-03 image has not been booted on a hub.
