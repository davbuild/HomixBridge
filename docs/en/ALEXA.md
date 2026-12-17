[🇬🇧 English](ALEXA.md) · [🇪🇸 Español](../es/ALEXA.md)

# Alexa

Alexa is the hub's own Amazon client, taken from your backup. Which one you get depends on the firmware; `python homix.py`
detects it and nothing has to be chosen.

| | 2019-10 firmware | 2022-03 firmware |
|---|---|---|
| Client | Amazon's `SampleApp` (modified by Viva), stays in `/system` | `viva-alexa`, in `/data/local/avs` |
| Link with the app | two pipes and a few files in `/dev/homix` | MQTT, through a local TLS `mosquitto` |
| Tested on a hub | yes, with this program | with the original boot; not since the last changes |

> ⚠️ **On the 2019-10 firmware Alexa does not work completely well.** See [Known problems](#known-problems-on-2019-10).

## Known problems on 2019-10

These are problems of Alexa only, seen on the one 2019 hub it has been tried on. They are **not solved**.

- **"Alexa" is not always heard.** Usually it answers, but now and then it does not react. In one test of ten tries only the
  first was detected; in another, three out of three. The cause is unknown. The detection is done by the audio chip
  (firmware 2.8), and no setting for its sensitivity has been found.
- **Unmuting restarts Alexa.** `SampleApp` closes with an error and starts again: about 30 seconds without Alexa.
- **A mute order can get lost** without any error. The script repeats it up to three times.
- **Alexa's own volume** cannot be changed from the app or Home Assistant.
- The **physical mute button** has not been tested since the last change to the mute script.

Attempts that did not help and were removed: patching `SampleApp` to stop the crash (the hub then stayed deaf after unmuting)
and reinitialising the audio chip on every unmute (constant restarts).

## Signing in

1. Open **Homix Bridge** on the hub. Under *Alexa*, a code appears (give it a couple of minutes after a restart).
2. Enter it at [amazon.com/code](https://amazon.com/code). Codes expire after a few minutes; a new one replaces the old one.
3. The state changes to `autorizado`.

State and code are also published to Home Assistant (*Alexa estado*, *Alexa código de login*), with buttons to sign in and out.
**Signing out deletes the token**, so you have to enter a new code.

## Language (2019 firmware)

Alexa starts in US English: if you speak another language it hears "Alexa" and stays silent. Pick yours in the app
(*Idioma de Alexa*): es-ES, es-MX, es-US, en-US, en-GB, de-DE, fr-FR, it-IT or pt-BR (only es-ES and en-US have been tried).
Alexa restarts, which takes about half a minute, and you stay signed in. *Do not disturb* and the confirmation sounds go back
to their defaults. The list is not shown on the 2022 firmware.

## Microphone mute

The physical button and the Home Assistant switch both mute Alexa's audio chip, and the LED turns red.

On the 2019 firmware that `SampleApp` closes with an error every time it is **unmuted** (its own bug, also with the hardware
button) and starts again by itself: wait about 30 seconds before talking to it. A mute requested meanwhile is applied when it
is back. Alexa's own volume is not wired on 2019.

On the 2022 firmware the mute goes over MQTT and has not been tested again since the last changes.

## How it works on 2019

`sbin/homix-alexa.sh` (in the boot image) starts two programs from `/data/local/avs`. On this firmware both are the scripts of
`system/sampleapp/`:

- `viva-alexa` starts `/system/bin/SampleApp`, with `/data/local/avs/config.json` if a language was chosen.
- `mosquitto` (the name the boot script expects; it is not a broker) connects SampleApp with the app:

| File | Written by | Content |
|---|---|---|
| `/dev/homix/alexa_state` | script | `pending`, `authorized` or `closed` |
| `/dev/homix/alexa_code` | script | login code |
| `/dev/homix/alexa_locale` | app | language; the script applies it and restarts SampleApp |
| `/dev/homix/mic_mute` | app, `homix-io.sh`, script | `0`/`1`; the script sends `mt` to SampleApp, or `mf` to unmute |

Orders are written to `/data/app/avs/toAvs`. The script must not keep that pipe open: SampleApp only receives an order when the
writer closes it. SampleApp's messages are saved in `/data/local/avs/fromavs.log` (it contains login codes; token lines are
left out). Any app on the hub can write `mic_mute` and `alexa_locale`.

## Updating a hub that is already flashed

```bash
python homix.py build                                # needs base/ and Docker
python homix.py data                                 # copies the Alexa scripts
adb install -r system/apps/HomixBridge.apk           # the app
```

Then power-cycle the hub. No reflash is needed.

## If something fails

| Symptom | Look at |
|---|---|
| no code | `adb shell su root cat /data/local/avs/fromavs.log` (the last `cblcode` line) |
| hears "Alexa" but does not answer | language |
| does not react at all | mute (red LED); `adb shell su root cat /data/local/avs/alexa.out` should show `WAKEWORD_TRIGGERED` |
