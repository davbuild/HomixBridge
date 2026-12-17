# Homix Bridge

![GitHub Downloads](https://img.shields.io/github/downloads/davbuild/HomixBridge/total?style=for-the-badge)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Buy%20me%20a%20coffee-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/davbuild/?amount=1)

🇬🇧 English · [🇪🇸 Español](README.es.md)

Turn the Sercomm/Viva smart hub (MediaTek MT7623N, Android 6.0, kernel 3.18.22) into an open home-automation bridge:

- **Zigbee**: the hub's built-in Silicon Labs EZSP antenna is exposed over TCP (`:6638`) so **Zigbee2MQTT** can use it.
- **Sensors** (time-of-flight distance, mute button, LED) are published to **MQTT / Home Assistant** by the `HomixBridge` app.
- **Alexa** (the original AVS client, kept from the stock system) is bridged to MQTT on the 2022 firmware. **On the 2019 firmware
  it does not work completely well** ([known problems](docs/en/ALEXA.md#known-problems-on-2019-10)).
- Viva's cloud software and Dropbear are removed; `adb` works **over USB only**.

> ⚠️ **This flashes your hub's eMMC.** You need a full **backup** of your own hub first. The images are built from *your*
> original system (the manufacturer's files are not distributed here). Use at your own risk: a hub can be bricked.
> Keep the backup safe: it is your way back.

## Quick start

You need **Python 3.8+**, Docker and a USB cable. Run one command; the script does everything by itself, explaining each step as
it goes. It works the same on **Windows and Linux**:

```
python homix.py        # Windows: py homix.py
```

It only asks you to **switch the hub off and on when needed** (to put it in preloader mode) and it **waits** until you do:

1. **Checks your computer**: Python, Docker (it starts it if stopped), adb, free disk space and USB access to the MediaTek
   preloader (libusb driver on Windows; libusb, udev rule and ModemManager on Linux). It installs what it can
   (`winget`, `apt`, `dnf`, `pacman`, `brew`).
2. **Backs up your hub** (read only) into `backup/`: the whole eMMC and the preloader. It uses
   [mtkclient](https://github.com/bkerler/mtkclient), an open-source MediaTek tool that the script installs **once** with pip (from its GitHub release) into
   `.tools/`. An existing `backup/` is reused, or pass your own with `--backup <path>`.
3. **Extracts** the original boot and system partitions from the backup (`base/`).
4. **Builds** `dist/boot.img`, `dist/android_clean.img` and `dist/alexa_payload.tar`.
5. **Flashes** only the boot and system partitions through the preloader, after a 10 s countdown (Ctrl+C cancels). Your data and
   your backup are not touched.
6. **First boot**: it waits for the hub on adb (the new boot provides root over USB), and installs the Alexa payload. Every restart is done by you, by hand.

If the tool keeps printing *Handshake failed*, fully unplug the hub's power, connect USB first and power it afterwards; the script already retries by itself through the
serial (COM/tty) port of the preloader after repeated failures; you can force that with `--serial` (`--serial COM6` picks a port).
Add `--interactive` to be asked before each decision. The only downloads are mtkclient (once) and Docker's small
`debian:stable-slim` image (system build).

You can also run the steps by hand:

```
python homix.py doctor            # only check the computer
python homix.py backup [dir]      # only back up the hub -> backup/
python homix.py extract <backup>  # backup -> base/boot_part.img, base/android_part.img
python homix.py build [--apk]     # build the images (--apk also rebuilds the app)
python homix.py flash             # flash the built images (uses backup/)
python homix.py data              # Alexa payload -> /data/local/avs
```

### Requirements

| Needed for | Windows | Linux / macOS |
|---|---|---|
| everything | Python 3.8+ (with `venv`) | Python 3.8+ (`python3-venv`) |
| system image | Docker Desktop (running, WSL2) | Docker, or run as root |
| backup and flash (preloader mode) | a libusb-compatible driver for the hub (UsbDk) | `libusb-1.0`, udev rule (the script can add it), ModemManager stopped |
| Alexa payload after the flash | `adb` (Android platform-tools) | `adb` |
| rebuilding the app (optional) | JDK 17, Android SDK (platform 23 + build-tools), Git Bash | JDK 17, Android SDK |

About 8 GB of free disk space. A prebuilt `system/apps/HomixBridge.apk` is included, so the JDK/SDK are only needed if you change
the app.

## After flashing

1. Open the **Homix Bridge** app on the hub and set your MQTT broker (Home Assistant discovery is automatic).
2. Point Zigbee2MQTT at the hub: `serial: { port: tcp://<hub-ip>:6638, adapter: ezsp, baudrate: 115200, rtscts: false }`
   (details in [docs/en/ZIGBEE2MQTT.md](docs/en/ZIGBEE2MQTT.md)).
3. Sign in to Alexa with the code shown in the app, and pick its language ([docs/en/ALEXA.md](docs/en/ALEXA.md)).

## Layout

```
homix.py        the installer: checks, backup, build, flash (the only thing you run)
backup/         your hub backup (created by homix.py, never committed)
base/           your original partitions (cut from the backup, never committed)
boot/           build_boot.py + overlay.json + ramdisk/    -> dist/boot.img
system/         build_system.py + overlay.json + apps/     -> dist/android_clean.img + dist/alexa_payload.tar
apk/            HomixBridge app (plain Java, no Gradle)
alexa/          mosquitto.conf for the Alexa TLS bridge
docs/en, docs/es  ALEXA, BOOT, CLEAN_IMAGE (IMAGEN_LIMPIA), ZIGBEE2MQTT
```

The boot build is reproducible on the same PC. It includes that PC's adb public key, so its sha1 differs from one PC to another.
The factory boot has sha1 `01309e94e58fc506176398fc98d53a6cf98a74bf`.

## Firmware versions

The images are built by patching **your own** backup, so the firmware version does not have to match the author's.

| Firmware (build date) | Images build | Booted on a hub | Alexa |
|---|---|---|---|
| 2022-03 | yes | yes (boot) | yes |
| 2019-10 | yes | yes (flashed with this program) | **partly**: Amazon's `SampleApp`; login code, language and mute from the app, with [known problems](docs/en/ALEXA.md#known-problems-on-2019-10) |

Other versions are patched the same way but are untested. The build stops if the manufacturer's Zigbee service is missing.

### Giving a hub the 2022 firmware

A hub with older firmware (same board) can get the complete 2022-03 system, with Alexa over MQTT, if you have the full dump of
a 2022 hub. The flash is built on the target hub's own dump, so its other partitions are kept:

```bash
python homix.py extract <2022 backup>
python homix.py build
python homix.py flash --backup <this hub's backup> --firmware <2022 backup>
```

Not yet tested on a hub. The audio chip is not reflashed, and Alexa's TLS certificates are created on the hub if missing.

## Status

Running on the author's hub (2019-10 firmware, flashed with this program): app 0.17, AOSP SystemUI/Settings/Launcher3 and Alexa
answering in Spanish, but not reliably: it sometimes misses the wake word and restarts on every unmute
([known problems](docs/en/ALEXA.md#known-problems-on-2019-10)). Not tested yet: the installer on Linux, and a hub flashed with the 2022-03 clean image.

## License

The project's own code and scripts are released under [GPL-3.0-or-later](LICENSE), without warranty. You may use, modify
and share them, but modified versions that you distribute must be open source under the same license and must name
**davbuild** as the original author (see [NOTICE](NOTICE)).

The Android system, the Alexa/AVS SDK and the Viva files belong to their respective owners and are never included: they come from your own device backup.
