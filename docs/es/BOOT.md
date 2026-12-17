[🇬🇧 English](../en/BOOT.md) · 🇪🇸 Español

# Imagen de arranque (boot.img)

El boot es donde vive todo lo que hace de este hub un puente: **no está en `/system`**. Se construye con
`boot/build_boot.py` a partir del boot original de fábrica, sin tocar el kernel.

## Entradas y salida

| | |
|---|---|
| Entrada | `base/boot_part.img` — partición BOOTIMG original (16 MB, `/dev/block/mmcblk0p7`, `0x1D00000`) |
| Recetas | `boot/overlay.json`, `boot/homix.rc` y los ficheros de `boot/ramdisk/` |
| Salida | `dist/boot.img` |

```bash
python boot/build_boot.py            # o: python homix.py build
```

La salida es **reproducible** en un mismo PC (gzip sin fecha, inodos fijos). Incluye la clave pública de adb de ese PC, así que
el sha1 cambia de un PC a otro. Cada firmware conserva su
kernel, su `init` y su política SELinux, y solo cambian las líneas de abajo. Un boot ya modificado se rechaza.

## Qué se cambia en el ramdisk

`default.prop` e `init.rc` se **parchean**, no se sustituyen, según `overlay.json`; `add` enumera los ficheros nuevos (con modo
e inodo fijos para que el resultado sea idéntico).

| Fichero | Acción | Para qué |
|---|---|---|
| `default.prop` | parchea | `ro.secure=0`, `ro.debuggable=1`, `ro.adb.secure=0`: adb root; en 2022-03 no hace falta clave |
| `init.rc` | parchea | desactiva los servicios Viva que existan (`disable_services`), quita Dropbear y añade `boot/homix.rc`: anula el adb por red y arranca los tres servicios Homix |
| `adb_keys` | añade | clave pública de adb del PC que construye la imagen (`~/.android/adbkey.pub`). El `adbd` de 2019-10 la exige |
| `sbin/homix-zigbee.sh` | añade | puente serie→TCP |
| `sbin/homix-io.sh` | añade | ToF, botón de mute y LED |
| `sbin/homix-alexa.sh` | añade | Alexa y su broker TLS |

En un firmware distinto del probado, los tres servicios Homix llevan además `seclabel u:r:shell:s0`, porque Android no arranca un
servicio al que su política SELinux no le da dominio (el cargador de este hub arranca SELinux en modo permisivo). Aún no está
probado en un hub.

### adb solo por USB

`/system/build.prop` fija `service.adb.tcp.port=5555` y no se puede remontar. Por eso `init.rc` lo anula
(`on property:service.adb.tcp.port=5555` → `0`, y de nuevo en `sys.boot_completed=1` con un reinicio de `adbd`). La imagen
limpia de sistema (ver [IMAGEN_LIMPIA.md](IMAGEN_LIMPIA.md)) tampoco trae esas propiedades, así que ambos lados coinciden.

### Servicios (`init.rc`)

- **HomixZigbee** — `/sbin/homix-zigbee.sh serve`: `tcpsvd -c 1 0.0.0.0 6638` hacia `/dev/ttyS0` a 115200 con control de flujo
  XON/XOFF (`ixon ixoff`). Admite **una** conexión; Zigbee2MQTT se conecta con `tcp://<hub>:6638` y `adapter: ezsp`
  (ver [ZIGBEE2MQTT.md](ZIGBEE2MQTT.md)).
- **HomixIO** — lee el sensor ToF (`/dev/homix/tof`), el botón de mute (`gpio-keys`, evento 5, tecla `0xF0`, con
  `getevent -c 1`; en una tubería getevent no entrega eventos) → `/dev/homix/mic_mute`, y pone el LED rojo con el mute
  escribiendo en `/proc/rgb` (`led R G B`). La app HomixBridge lee y escribe esos ficheros.
- **HomixAlexa** — lanza `mosquitto` (TLS 8883, certificados originales de `/data/misc/mosquitto/root`) con un puente al
  broker MQTT que usa la app (lee su `cfg.xml`) y `viva-alexa` (SDK de AVS). Gestiona login/logout mediante
  `/dev/homix/alexa_cmd`. Todo el material está en `/data/local/avs` (ver `python homix.py data`). En el firmware 2019-10 esos
  dos nombres de programa son scripts que manejan el `SampleApp` de Amazon (ver [ALEXA.md](ALEXA.md)).

## Probar un cambio sin flashear a ciegas

`/sbin` es de solo lectura. Para probar un script: `adb shell su root setprop ctl.stop HomixAlexa` y lanzarlo a mano (init relanza
el servicio si lo matas). Cuando funcione, cópialo a `boot/ramdisk/sbin/`, añade/ajusta `overlay.json` y reconstruye.

## Flashear

```bash
python homix.py flash   # escribe el boot (y el sistema) por el preloader de MediaTek
```

A mano: `adb push dist/boot.img /data/local/tmp/`, `su root busybox dd of=/dev/block/mmcblk0p7 bs=4096`, y leer de vuelta con
`adb exec-out` (el shell normal corrompe binarios) comparando el sha1. Después `adb reboot`. Si el hub no arranca,
reflashea el boot original de `base/boot_part.img` o usa el respaldo completo.
