[🇬🇧 English](../en/CLEAN_IMAGE.md) · 🇪🇸 Español

# Imagen de sistema limpia

Objetivo: un `/system` Android 6.0 con barra de estado, navegación y ajustes **originales de AOSP**, sin el software de Viva,
y con todo lo que hoy funciona en el hub: la app HomixBridge, Alexa y el puente Zigbee.

Reparto de lo que hace funcionar el hub (para saber qué lleva cada pieza):

| Pieza | Dónde vive | Cómo llega |
|---|---|---|
| adb por USB, servicios Homix, Zigbee→TCP | ramdisk del **boot** | `dist/boot.img` ([BOOT.md](BOOT.md)) |
| SystemUI, Ajustes, Launcher3 (AOSP 6.0) y HomixBridge | `/system/priv-app` | `dist/android_clean.img` |
| Alexa (`viva-alexa`, SDK AVS, modelos, `mosquitto`) | `/data/local/avs` | `dist/alexa_payload.tar` + `python homix.py data` |
| Certificados TLS y token de Alexa | `/data` | ya están en el hub, no se tocan |

Todo el proceso (comprobar herramientas y drivers, backup, construcción, flasheo) lo hace `python homix.py`. Esta página explica
qué ocurre en cada paso.

## 1. Backup y originales

Las imágenes se construyen a partir de **tu** sistema original, que no se distribuye con el proyecto.

`homix.py` lee todo el eMMC (3,69 GB) y el preloader (`EMMC_BOOT_1`, 256 KB) del hub por el preloader de MediaTek con mtkclient,
esperando mientras apagas y enciendes el hub. El resultado queda en `backup/` (`homix_boot0_preloader.bin`,
`homix_emmc_full.bin`). **Guárdalo**: es la vuelta
atrás. Si ya tienes un backup, se lo indicas (`--backup <ruta>`).

De ese volcado completo se cortan las dos particiones que se usan (`python homix.py extract <backup>`):

| Fichero en `base/` | Partición | Posición en el volcado | Tamaño |
|---|---|---|---|
| `boot_part.img` | BOOTIMG (`mmcblk0p7`) | `0x1D00000` | 16 MB |
| `android_part.img` | ANDROID (`mmcblk0p19`, ext4) | `0x8000000` | 1 GB |

El boot de fábrica tiene sha1 `01309e94e58fc506176398fc98d53a6cf98a74bf`. El boot construido incluye la clave adb de
tu PC, así que su sha1 es distinto en cada PC. `base/` no se versiona.

## 2. Construir

```bash
python homix.py build     # boot + sistema (--apk también reconstruye la APK)
```

`system` ejecuta `system/build_system.py` según `system/overlay.json`:

1. Copia `base/android_part.img` (la original no se toca).
2. La monta en bucle y **extrae el payload de Alexa** a `dist/alexa_payload.tar`, desde estas rutas de la original:

   | Original | En `/data/local/avs` |
   |---|---|
   | `bin/viva-alexa` | `viva-alexa` |
   | `etc/viva-avs/AlexaClientSDKConfig.json` | `AlexaClientSDKConfig.json` |
   | `etc/viva-avs/lib/` | `lib/` (80 librerías del SDK) |
   | `vendor/viva-avs/` | `models/` (modelos `AM_*.bin`, firmware D5P) |
   | `vendor/viva/mosquitto/bin/mosquitto` | `mosquitto` |
   | `vendor/viva/mosquitto/lib/` | `mlib/` (libssl, libcrypto) |

   El firmware 2019-10 trae en su lugar `bin/SampleApp`: tiene rutas fijas, así que `SampleApp`, `etc/viva-avs` y
   `vendor/viva-avs` se quedan en `/system` (el paso 3 no los borra) y el payload son los dos scripts de `system/sampleapp/`.
   No usa MQTT: ver [ALEXA.md](ALEXA.md).

3. Borra Viva y Dropbear: `VivaGatewayClient`, `VivaLauncher`, los demonios `viva-*` y sus scripts, `vendor/viva*`,
   `etc/viva-avs`, `libviva-dbus*`, `dropbear*`.
   Se conservan porque `viva-alexa` los lee de `/system`: los modelos de voz `vendor/viva-avs/AM_*.bin` y
   `vendor/viva/model.properties`. El fichero de actualización del chip de audio (`D5P*`) se borra, así que Alexa no lo reprograma.

4. Instala en `priv-app` los APK de `system/apps/` (SystemUI, Settings, Launcher3, HomixBridge), con propietario root,
   modo 644 y etiqueta SELinux `u:object_r:system_file:s0`.
5. Añade a `build.prop`: `persist.service.adb.enable=1`, `persist.service.debuggable=1`, `persist.sys.usb.config=adb` y
   `qemu.hw.mainkeys=0` (barra de navegación en pantalla).
6. Desmonta, pasa `e2fsck` y verifica (rutas borradas, hash de cada APK, líneas de `build.prop`). Acepta solo el aviso inocuo
   *"Padding at end of inode bitmap is not set"* que ya trae la imagen original; cualquier otro error aborta.

Montar un ext4 en bucle necesita root. En Windows/macOS se hace dentro de Docker (`debian:stable-slim`, `--privileged`: Docker
debe estar en marcha); en Linux como root se ejecuta directo (`USE_DOCKER=1` fuerza Docker).

## 3. Flashear

```bash
python homix.py flash    # escribe boot y sistema por el preloader (mtkclient); el resto del eMMC no se toca
python homix.py data     # payload de Alexa por adb, cuando el hub ya ha arrancado con el nuevo boot
```

`flash` rechaza imágenes construidas con otro firmware y relee la zona escrita para compararla. `flash` prepara la zona entre las particiones de boot y sistema (tu backup con las imágenes nuevas encima) y escribe solo ese
rango; después se apaga y enciende el hub. Tras el primer arranque, `python homix.py data` copia el payload y `alexa/mosquitto.conf`
a `/data/local/avs`; **no** toca el token, y en el firmware 2022 crea los certificados TLS solo si faltan. Después, inicia
sesión en Alexa (ver [ALEXA.md](ALEXA.md)).

Si el hub ya tiene `/data/local/avs`, flashear la imagen basta: sigue funcionando con lo que hay. Las apps AOSP instaladas en
`/data/app` por adb quedan duplicadas con las de `/system`; la versión instalada manda si es más reciente, y puedes desinstalarlas con
`adb shell pm uninstall -k --user 0 <paquete>` si quieres quedarte solo con las del sistema.

## Las apps de `system/apps/`

| APK | Origen |
|---|---|
| `SystemUI.apk`, `Settings.apk`, `Launcher3.apk` | AOSP 6.0 (imagen `system-images;android-23;default;armeabi-v7a`), desodexadas y firmadas con la clave de plataforma de pruebas |
| `HomixBridge.apk` | `apk/build.sh` (`python homix.py build --apk` la copia sola a `system/apps/`) |

Los APK de AOSP ya están generados y probados en el hub; solo hay que rehacerlos si quieres otra versión:

1. Descargar la imagen de sistema android-23 con `sdkmanager` y sacar de su `system.img` `priv-app/{SystemUI,Settings,Launcher3}` y
   `boot.oat`.
2. Están **odexadas**: desodexar con `baksmali deodex -b boot.oat <app>.odex` (baksmali/smali 2.5.x, más la librería
   `failureaccess` de Guava), reensamblar con `smali` y meter `classes.dex` en el APK.
3. Alinear con `zipalign` y firmar con la clave de plataforma de pruebas de AOSP (`platform.pk8` + `platform.x509.pem`, pública, en el
   repositorio AOSP `build/make/target/product/security/`). Las apps de sistema con `sharedUserId` `android.uid.system` deben ir firmadas con ella.
4. **SystemUI**: cambiar `sharedUserId="android.uid.systemui"` por `android.uid.system` en el manifiesto binario (reescribiendo el
   pool de cadenas del AXML). El hub ya usa uid 1000 para ello y, si no, falla con `INSTALL_FAILED_SHARED_USER_INCOMPATIBLE`.
5. Tras instalar SystemUI por adb hay que arrancarlo: `am startservice -n com.android.systemui/.SystemUIService` (con la imagen, lo
   arranca el sistema).

## Estado de verificación

La imagen se construye y pasa sus comprobaciones **offline** (rutas borradas, hashes, `build.prop`, `e2fsck`). Un hub con
firmware 2019-10 arrancó tras flashearlo con este programa. La imagen de 2022-03 no se ha arrancado en ningún hub.
