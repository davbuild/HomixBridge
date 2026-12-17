[🇬🇧 English](../en/ZIGBEE2MQTT.md) · 🇪🇸 Español

# Conectar Zigbee2MQTT a la antena Zigbee del hub

## 1. Cómo funciona

El radio Zigbee del hub es un coprocesador de red (NCP) Silicon Labs, con protocolo EZSP, soldado a la placa y cableado a un puerto
serie interno del SoC (`/dev/ttyS0`). Zigbee2MQTT (Z2M) no corre en el hub: corre en otro equipo (PC, servidor o Raspberry Pi, normalmente en Docker)
y llega a la antena **por la red**, a través de un pequeño puente serie→TCP que arranca el hub.

```
 Dispositivos Zigbee
        │  radio 2,4 GHz
 ┌──────┴────────────────────────┐          red local            ┌──────────────────────────┐
 │ HUB                           │                               │ PC / servidor            │
 │  Antena (NCP EZSP)            │                               │                          │
 │    └─ /dev/ttyS0  115200      │   TCP 6638 (1 sola conexión)  │  Zigbee2MQTT (Docker)    │
 │         └─ busybox tcpsvd ────┼───────────────────────────────┼──►  adapter: ezsp        │
 │            (homix-zigbee.sh)  │                               │        │ MQTT            │
 └───────────────────────────────┘                               │  Mosquitto / Home Assist.│
                                                                 └──────────────────────────┘
```

## 2. Parámetros de la antena

| Parámetro | Valor |
|---|---|
| Chip / firmware | NCP Silicon Labs, protocolo **EZSP v8**, stack **6.9.1.0** |
| Puerto serie en el hub | `/dev/ttyS0` |
| Velocidad | **115200** baudios, 8N1 |
| Control de flujo | **Software XON/XOFF** (`ixon ixoff`). **Sin** RTS/CTS |
| Puente TCP | puerto **6638**, escucha en `0.0.0.0` |
| Conexiones simultáneas | **1** (`tcpsvd -c 1`); una segunda conexión espera a que se libere la primera |
| Adaptador en Z2M | **`ezsp`** |

> **¿Por qué `ezsp` y no `ember`?** Con Zigbee2MQTT 2.14.3 el adaptador `ember` exige un NCP con EZSP 7.4 o superior.
> Esta antena trae 6.9.1.0, así que hay que usar `ezsp`.

## 3. Configuración en Zigbee2MQTT

Fragmento de `data/configuration.yaml` (sustituye `<IP_DEL_HUB>` por la IP del hub; conviene una **IP fija o reserva DHCP**):

```yaml
serial:
  port: tcp://<IP_DEL_HUB>:6638
  adapter: ezsp
  baudrate: 115200
  rtscts: false

mqtt:
  base_topic: zigbee2mqtt
  server: mqtt://mosquitto:1883
  user: <USUARIO_MQTT>
  password: <CONTRASEÑA_MQTT>

frontend:
  enabled: true
  port: 8080

homeassistant:
  enabled: true
```

Notas:
- `rtscts: false` es obligatorio: la antena no usa control de flujo por hardware.
- La red Zigbee (`pan_id`, `channel`, `network_key`) la genera Z2M la primera vez y queda en `configuration.yaml` y `coordinator_backup.json`.
  **No publiques ni subas esos archivos**: la clave de red permite descifrar el tráfico de tus dispositivos.

## 4. El puente en el hub

Lo ejecuta `init.rc` como servicio root desde el ramdisk (`/sbin/homix-zigbee.sh`). El script
(`boot/ramdisk/sbin/homix-zigbee.sh` en este repositorio):

```sh
#!/system/bin/sh
BB=/system/bin/busybox
case "$1" in
  serve)                       # arranque: escucha en el 6638 y reintenta si cae
    while true; do
      $BB tcpsvd -c 1 0.0.0.0 6638 /system/bin/sh /sbin/homix-zigbee.sh conn
      sleep 5
    done ;;
  conn)                        # una conexión TCP <-> serie
    $BB stty -F /dev/ttyS0 115200 raw -echo -crtscts ixon ixoff
    cat /dev/ttyS0 &
    P=$!
    cat > /dev/ttyS0
    kill $P ;;
esac
```

Como va en el ramdisk (imagen de arranque), sobrevive a reinicios y a un restablecimiento de fábrica.

## 5. Docker Compose (extracto)

```yaml
services:
  zigbee2mqtt:
    image: koenkk/zigbee2mqtt:latest   # probado con 2.14.3
    container_name: homix-z2m
    restart: unless-stopped
    ports:
      - "8080:8080"                    # interfaz web
    volumes:
      - ./z2m-data:/app/data
    environment:
      - TZ=Europe/Madrid
```

Recomendación: fija la versión de la imagen (por ejemplo `koenkk/zigbee2mqtt:2.14.3`) en vez de `latest`, para que una actualización
no cambie el adaptador soportado sin avisar.

## 6. Comprobar que está conectado

1. **Puerto abierto en el hub**, desde el PC (PowerShell):
   ```powershell
   Test-NetConnection <IP_DEL_HUB> -Port 6638
   ```
2. **Conexión establecida**, desde `adb shell` en el hub:
   ```sh
   netstat -n | grep 6638
   ```
   Debe aparecer una línea `ESTABLISHED` con la IP del equipo donde corre Z2M.
3. **Registro de Z2M** (`docker logs homix-z2m`): no debe haber errores de conexión con la antena.
4. **Interfaz web** en `http://<IP_DEL_EQUIPO>:8080`.

Mientras Z2M está conectado, **no abras otra herramienta contra el 6638**: el puente solo admite una conexión.

## 7. Problemas conocidos y límites

| Tema | Detalle |
|---|---|
| **Reinicio del hub** | A veces Z2M se queda con el socket a medias y no se reconecta. Solución: `docker compose restart zigbee2mqtt`. No ocurre siempre (el 2026-11-17 se reconectó solo tras dos reinicios). Mejora prevista: que el puente cierre la conexión vieja al llegar una nueva. |
| **Una sola antena por instancia** | Cada instancia de Z2M soporta un único coordinador y una única red Zigbee. Para dos antenas hacen falta **dos instancias** con `base_topic`, `channel` y puerto web distintos (ver la [FAQ oficial](https://www.zigbee2mqtt.io/guide/faq/)). Para ampliar cobertura de una misma red, usa routers Zigbee, no un segundo coordinador. |
| **Seguridad** | El puente escucha en `0.0.0.0:6638` **sin autenticación**: cualquier equipo de la red local puede hablar con la antena. Mantén el hub en una red de confianza o limita el acceso con el cortafuegos del router. |
| **Relé de la caldera** | No está en el hub: es un relé Zigbee externo (Sercomm SE-RZ11 o Climax PRL), que Z2M soporta de forma nativa. Se empareja con Z2M como cualquier otro dispositivo. |
