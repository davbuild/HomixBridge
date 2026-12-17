# Homix Bridge

![GitHub Downloads](https://img.shields.io/github/downloads/davbuild/HomixBridge/total?style=for-the-badge)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-Buy%20me%20a%20coffee-FF5E5B?style=for-the-badge&logo=ko-fi&logoColor=white)](https://ko-fi.com/davbuild/?amount=1)

[🇬🇧 English](README.md) · 🇪🇸 Español

Convierte el hub inteligente Sercomm/Viva (MediaTek MT7623N, Android 6.0, kernel 3.18.22) en un puente domótico abierto:

- **Zigbee**: la antena Silicon Labs EZSP del hub se expone por TCP (`:6638`) para que **Zigbee2MQTT** la use.
- **Sensores** (distancia ToF, botón de mute, LED) publicados en **MQTT / Home Assistant** por la app `HomixBridge`.
- **Alexa** (el cliente AVS original del sistema de fábrica), enlazada con MQTT en el firmware 2022. **En el firmware 2019 no
  termina de funcionar bien** ([problemas conocidos](docs/es/ALEXA.md#problemas-conocidos-en-2019-10)).
- Se elimina el software en la nube de Viva y Dropbear; `adb` funciona **solo por USB**.

> ⚠️ **Esto escribe en el eMMC de tu hub.** Necesitas antes un **backup** completo de tu propio hub. Las imágenes se construyen a
> partir de *tu* sistema original (aquí no se distribuyen ficheros del fabricante). Úsalo bajo tu responsabilidad: un hub puede
> quedar inutilizado. Guarda el backup: es tu vuelta atrás.

## Inicio rápido

Necesitas **Python 3.8+**, Docker y un cable USB. Ejecuta un comando; el script lo hace todo solo, explicando cada paso. Funciona
igual en **Windows y Linux**:

```
python homix.py        # Windows: py homix.py
```

Solo te pide que **apagues y enciendas el hub cuando haga falta** (para ponerlo en modo preloader) y **espera** a que lo hagas:

1. **Comprueba tu equipo**: Python, Docker (lo arranca si está parado), adb, espacio libre y acceso USB al preloader de MediaTek
   (driver libusb en Windows; libusb, regla udev y ModemManager en Linux). Instala lo que puede
   (`winget`, `apt`, `dnf`, `pacman`, `brew`).
2. **Hace el backup de tu hub** (solo lectura) en `backup/`: eMMC completa y preloader. Usa
   [mtkclient](https://github.com/bkerler/mtkclient), una herramienta MediaTek de código abierto que el script instala **una sola
   vez** con pip en `.tools/`. Si ya existe `backup/`, lo reutiliza, o pasa el tuyo con `--backup <ruta>`.
3. **Extrae** de él las particiones originales de boot y sistema (`base/`).
4. **Construye** `dist/boot.img`, `dist/android_clean.img` y `dist/alexa_payload.tar`.
5. **Flashea** solo las particiones de boot y sistema por el preloader, tras una cuenta atrás de 10 s (Ctrl+C cancela). Tus datos y
   tu backup no se tocan.
6. **Primer arranque**: espera al hub por adb (el nuevo boot da root por USB), e instala el payload de Alexa. Todos los reinicios los haces tú, a mano.

Si la herramienta repite *Handshake failed*, desenchufa del todo la alimentación del hub, conecta antes el USB y enciéndelo después;
tras varios fallos el script reintenta solo por el puerto
serie (COM/tty) del preloader; puedes forzarlo con `--serial` (`--serial COM6` elige puerto).
Con `--interactive` pregunta antes de cada decisión. Las únicas descargas son mtkclient (una vez) y la imagen pequeña
`debian:stable-slim` de Docker (construir el sistema).

También puedes ejecutar los pasos a mano:

```
python homix.py doctor            # solo comprobar el equipo
python homix.py backup [dir]      # solo el backup del hub -> backup/
python homix.py extract <backup>  # backup -> base/boot_part.img, base/android_part.img
python homix.py build [--apk]     # construir las imágenes (--apk reconstruye también la app)
python homix.py flash             # flashear las imágenes construidas (usa backup/)
python homix.py data              # payload de Alexa -> /data/local/avs
```

### Requisitos

| Para | Windows | Linux / macOS |
|---|---|---|
| todo | Python 3.8+ (con `venv`) | Python 3.8+ (`python3-venv`) |
| imagen de sistema | Docker Desktop (en marcha, WSL2) | Docker, o ejecutar como root |
| backup y flasheo (modo preloader) | un driver compatible con libusb para el hub (UsbDk) | `libusb-1.0`, regla udev (el script la puede añadir), ModemManager parado |
| payload de Alexa tras el flasheo | `adb` (platform-tools de Android) | `adb` |
| reconstruir la app (opcional) | JDK 17, Android SDK (platform 23 + build-tools), Git Bash | JDK 17, Android SDK |

Unos 8 GB libres en disco. Se incluye `system/apps/HomixBridge.apk` ya compilada, así que JDK y SDK solo hacen falta si cambias la
app.

## Después de flashear

1. Abre la app **Homix Bridge** en el hub y configura tu broker MQTT (el descubrimiento de Home Assistant es automático).
2. Apunta Zigbee2MQTT al hub: `serial: { port: tcp://<ip-del-hub>:6638, adapter: ezsp, baudrate: 115200, rtscts: false }`
   (detalles en [docs/es/ZIGBEE2MQTT.md](docs/es/ZIGBEE2MQTT.md)).
3. Inicia sesión en Alexa con el código que muestra la app y elige su idioma ([docs/es/ALEXA.md](docs/es/ALEXA.md)).

## Estructura

```
homix.py        el instalador: comprobaciones, backup, construcción, flasheo (lo único que ejecutas)
backup/         el backup de tu hub (lo crea homix.py, nunca se sube)
base/           tus particiones originales (cortadas del backup, nunca se suben)
boot/           build_boot.py + overlay.json + ramdisk/    -> dist/boot.img
system/         build_system.py + overlay.json + apps/     -> dist/android_clean.img + dist/alexa_payload.tar
apk/            app HomixBridge (Java puro, sin Gradle)
alexa/          mosquitto.conf del puente TLS de Alexa
docs/en, docs/es  ALEXA, BOOT, IMAGEN_LIMPIA (CLEAN_IMAGE), ZIGBEE2MQTT
```

La construcción del boot es reproducible en un mismo PC. Incluye la clave pública de adb de ese PC, así que su sha1 cambia de un PC a otro.
El boot de fábrica tiene sha1 `01309e94e58fc506176398fc98d53a6cf98a74bf`.

## Versiones de firmware

Las imágenes se construyen parcheando **tu propio** backup, así que tu firmware no tiene que coincidir con el del autor.

| Firmware (fecha) | Construye las imágenes | Arrancado en un hub | Alexa |
|---|---|---|---|
| 2022-03 | sí | sí (boot) | sí |
| 2019-10 | sí | sí (flasheado con este programa) | **a medias**: `SampleApp` de Amazon; código, idioma y silencio desde la app, con [problemas conocidos](docs/es/ALEXA.md#problemas-conocidos-en-2019-10) |

Otras versiones se parchean igual pero no están probadas. La construcción se detiene si falta el servicio Zigbee del fabricante.

### Poner el firmware de 2022 a un hub

Un hub con un firmware anterior (misma placa) puede recibir el sistema 2022-03 completo, con Alexa por MQTT, si tienes el volcado
completo de un hub de 2022. El flasheo se prepara sobre el volcado del propio hub, así que conserva sus demás particiones:

```bash
python homix.py extract <backup de 2022>
python homix.py build
python homix.py flash --backup <backup de este hub> --firmware <backup de 2022>
```

Aún sin probar en un hub. No se reprograma el chip de audio, y los certificados TLS de Alexa se crean en el hub si faltan.

## Estado

Funcionando en el hub del autor (firmware 2019-10, flasheado con este programa): app 0.17, SystemUI/Ajustes/Launcher3 de AOSP y
Alexa contestando en español, pero no de forma fiable: a veces no oye la palabra de activación y se reinicia cada vez que se quita
el silencio ([problemas conocidos](docs/es/ALEXA.md#problemas-conocidos-en-2019-10)). Sin probar: el instalador en Linux y un hub flasheado con la imagen limpia de 2022-03.

## Licencia

El código y los scripts propios del proyecto se publican bajo [GPL-3.0 o posterior](LICENSE), sin garantía. Puedes usarlos,
modificarlos y compartirlos, pero las versiones modificadas que distribuyas deben ser de código abierto con la misma licencia
y nombrar a **davbuild** como autor original (ver [NOTICE](NOTICE)).

El sistema Android, el SDK de Alexa/AVS y los ficheros de Viva pertenecen a sus propietarios y nunca se incluyen: salen del backup de tu propio dispositivo.
