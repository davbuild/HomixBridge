[🇬🇧 English](../en/ALEXA.md) · 🇪🇸 Español

# Alexa

Alexa es el cliente de Amazon que ya trae el hub, sacado de tu backup. Cuál te toca depende del firmware; `python homix.py` lo
detecta y no hay que elegir nada.

| | Firmware 2019-10 | Firmware 2022-03 |
|---|---|---|
| Cliente | `SampleApp` de Amazon (modificado por Viva), se queda en `/system` | `viva-alexa`, en `/data/local/avs` |
| Unión con la app | dos tuberías y unos ficheros en `/dev/homix` | MQTT, a través de un `mosquitto` TLS local |
| Probado en un hub | sí, con este programa | con el boot original; no desde los últimos cambios |

> ⚠️ **En el firmware 2019-10 Alexa no termina de funcionar bien.** Ver [Problemas conocidos](#problemas-conocidos-en-2019-10).

## Problemas conocidos en 2019-10

Son problemas solo de Alexa, vistos en el único hub 2019 en el que se ha probado. **No están resueltos.**

- **No siempre oye «Alexa».** Normalmente contesta, pero de vez en cuando no reacciona. En una prueba de diez intentos solo
  detectó el primero; en otra, tres de tres. No se sabe la causa. La detección la hace el chip de audio (versión 2.8) y no se
  ha encontrado ningún ajuste de sensibilidad.
- **Quitar el silencio reinicia Alexa.** `SampleApp` se cierra con un error y vuelve a arrancar: unos 30 segundos sin Alexa.
- **Una orden de silencio puede perderse** sin ningún error. El script la repite hasta tres veces.
- **El volumen propio de Alexa** no se puede cambiar desde la app ni desde Home Assistant.
- El **botón físico de silencio** no se ha probado desde el último cambio del script.

Intentos que no sirvieron y se quitaron: parchear `SampleApp` para evitar el cierre (el hub se quedaba sordo al quitar el
silencio) y reinicializar el chip de audio en cada reactivación (reinicios continuos).

## Iniciar sesión

1. Abre **Homix Bridge** en el hub. En *Alexa* aparece un código (dale un par de minutos tras un reinicio).
2. Escríbelo en [amazon.com/code](https://amazon.com/code). Los códigos caducan a los pocos minutos; el nuevo sustituye al viejo.
3. El estado pasa a `autorizado`.

El estado y el código se publican también en Home Assistant (*Alexa estado*, *Alexa código de login*), con botones para iniciar y
cerrar sesión. **Cerrar sesión borra el token**, así que habrá que introducir otro código.

## Idioma (firmware 2019)

Alexa arranca en inglés de EE. UU.: si le hablas en otro idioma oye «Alexa» y se queda callada. Elige el tuyo en la app
(*Idioma de Alexa*): es-ES, es-MX, es-US, en-US, en-GB, de-DE, fr-FR, it-IT o pt-BR (solo se han probado es-ES y en-US). Alexa
se reinicia, tarda cerca de medio minuto, y la sesión se mantiene. *No molestar* y los sonidos de confirmación vuelven a sus
valores de fábrica. En el firmware 2022 la lista no aparece.

## Silenciar el micrófono

El botón físico y el interruptor de Home Assistant silencian el chip de audio de Alexa, y el piloto se pone rojo.

En el firmware 2019 ese `SampleApp` se cierra con un error cada vez que se **quita** el silencio (fallo suyo, también con el
botón físico) y vuelve a arrancar solo: espera unos 30 segundos antes de hablarle. Si se silencia mientras tanto, se aplica
cuando vuelve. El volumen propio de Alexa no está conectado en 2019.

En el firmware 2022 el silencio va por MQTT y no se ha vuelto a probar desde los últimos cambios.

## Cómo funciona en 2019

`sbin/homix-alexa.sh` (dentro del boot) arranca dos programas de `/data/local/avs`. En este firmware los dos son los scripts de
`system/sampleapp/`:

- `viva-alexa` arranca `/system/bin/SampleApp`, con `/data/local/avs/config.json` si se ha elegido idioma.
- `mosquitto` (el nombre que espera el script del boot; no es un broker) une SampleApp con la app:

| Fichero | Lo escribe | Contenido |
|---|---|---|
| `/dev/homix/alexa_state` | script | `pending`, `authorized` o `closed` |
| `/dev/homix/alexa_code` | script | código de inicio de sesión |
| `/dev/homix/alexa_locale` | app | idioma; el script lo aplica y reinicia SampleApp |
| `/dev/homix/mic_mute` | app, `homix-io.sh`, script | `0`/`1`; el script envía `mt` a SampleApp, o `mf` para quitarlo |

Las órdenes se escriben en `/data/app/avs/toAvs`. El script no debe mantener abierta esa tubería: SampleApp solo recibe la orden
cuando quien escribe la cierra. Los mensajes de SampleApp se guardan en `/data/local/avs/fromavs.log` (contiene códigos de
inicio de sesión; las líneas con tokens se omiten). Cualquier app del hub puede escribir `mic_mute` y `alexa_locale`.

## Actualizar un hub ya flasheado

```bash
python homix.py build                                # necesita base/ y Docker
python homix.py data                                 # copia los scripts de Alexa
adb install -r system/apps/HomixBridge.apk           # la app
```

Después apaga y enciende el hub. No hace falta volver a flashear.

## Si algo falla

| Síntoma | Qué mirar |
|---|---|
| no sale el código | `adb shell su root cat /data/local/avs/fromavs.log` (la última línea `cblcode`) |
| oye «Alexa» pero no contesta | el idioma |
| no reacciona | el silencio (piloto rojo); `adb shell su root cat /data/local/avs/alexa.out` debe mostrar `WAKEWORD_TRIGGERED` |
