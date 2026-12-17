#!/system/bin/sh
# HomixBridge: Alexa (AVS Device SDK original de Viva) + broker MQTT TLS local.
# Lo lanza init como servicio root HomixAlexa. Todo vive en /data/local/avs (no en /system).
# - mosquitto TLS :8883 con los certificados originales de /data/misc/mosquitto/root
#   (el host "mosquitto" resuelve a 127.0.0.1 por /system/etc/hosts)
# - viva-alexa publica/escucha en gw/<serie>/out|in/alexa; mismo clientId/productId originales.
# Ambos se relanzan si caen. Token de Amazon en /data/app/avs/databases (no borrar).
A=/data/local/avs
BB=/system/bin/busybox
export LD_LIBRARY_PATH=/system/lib:$A/lib

# /data montado y archivos presentes
n=0
while [ ! -x $A/viva-alexa ] || [ ! -x $A/mosquitto ]; do
  n=$((n+1)); [ $n -gt 120 ] && exit 1; sleep 2
done
mkdir -p /data/app/avs/databases /data/misc/mosquitto/root

# Esperar a que el reloj sea correcto (los certificados TLS y AVS lo exigen); maximo ~3 min
n=0
while true; do
  y=$(date +%Y)
  [ "$y" != "1970" ] && [ "$y" != "2010" ] && break
  n=$((n+1)); [ $n -gt 90 ] && break; sleep 2
done

# Puente hacia el MISMO broker MQTT que usa la app HomixBridge (se lee de su cfg.xml en cada
# arranque, asi que si cambias el broker en la app basta con reiniciar el servicio).
# gw/<serie>/out/alexa -> homix/hub/alexa/out/alexa   (estado, codigo CBL, volumen, mute)
# homix/hub/alexa/in/alexa -> gw/<serie>/in/alexa      (comandos: t z k mt mf p o)
mkrun() {
  cp $A/mosquitto.conf $A/mosquitto.run.conf
  # cfg.xml es privado de la app (u0_a28): se lee con su uid
  APPUSER=$(ls -ld /data/data/com.homix.bridge 2>/dev/null | $BB awk '{print $2}')   # u0_aNN, differs between hubs
  CFG=$(/system/xbin/su $APPUSER cat /data/data/com.homix.bridge/shared_prefs/cfg.xml 2>/dev/null)
  [ -n "$CFG" ] || return
  H=$(echo "$CFG" | $BB sed -n 's|.*name="host">\([^<]*\)<.*|\1|p')
  PT=$(echo "$CFG" | $BB sed -n 's|.*name="port" value="\([0-9]*\)".*|\1|p')
  U=$(echo "$CFG" | $BB sed -n 's|.*name="user">\([^<]*\)<.*|\1|p')
  PW=$(echo "$CFG" | $BB sed -n 's|.*name="pass">\([^<]*\)<.*|\1|p')
  [ -n "$H" ] || return
  SER=$($BB dd if=/dev/block/mmcblk0p1 bs=1 skip=116 count=13 2>/dev/null)
  {
    echo "connection homix-broker"
    echo "address $H:${PT:-1883}"
    [ -n "$U" ] && echo "remote_username $U"
    [ -n "$PW" ] && echo "remote_password $PW"
    echo "remote_clientid homix-alexa-bridge"
    echo "bridge_protocol_version mqttv311"
    echo "cleansession true"
    echo "try_private false"
    echo "notifications false"
    echo "topic out/alexa out 1 gw/$SER/ homix/hub/alexa/"
    echo "topic in/alexa in 1 gw/$SER/ homix/hub/alexa/"
  } >> $A/mosquitto.run.conf
  chmod 600 $A/mosquitto.run.conf
}

mosq() {
  while true; do
    mkrun
    LD_LIBRARY_PATH=$A/mlib $A/mosquitto -c $A/mosquitto.run.conf > $A/mosq.out 2>&1
    sleep 5
  done
}
mosq &

# Esperar a que el broker escuche
n=0
until $BB netstat -ln 2>/dev/null | $BB grep -q ':8883 '; do
  n=$((n+1)); [ $n -gt 30 ] && break; sleep 1
done

# ---- sesion de Alexa ----
# Estado persistente: si existe $A/loggedout, viva-alexa NO se lanza (sesion cerrada: no pide codigo).
# La app HomixBridge (HA) escribe ordenes en /dev/homix/alexa_cmd (666):
#   login  -> quita loggedout y lanza viva-alexa (sin token, publica un codigo de login por MQTT)
#   logout -> pone loggedout, detiene viva-alexa y borra su login (/data/app/avs/databases/*.db)
CMD=/dev/homix/alexa_cmd
mkdir -p /dev/homix; [ -f $CMD ] || : > $CMD; chmod 666 $CMD
FIFO=$A/stdin.fifo
[ -p $FIFO ] || $BB mkfifo $FIFO
exec 3<>$FIFO        # stdin siempre abierto para el SDK (sin el, termina)

PID=
LAST=0
stop_alexa() {
  [ -n "$PID" ] && kill $PID 2>/dev/null
  [ -n "$PID" ] && wait $PID 2>/dev/null
  PID=
}
start_alexa() {
  [ -f $A/alexa.out ] && [ $($BB wc -c < $A/alexa.out) -gt 5000000 ] && : > $A/alexa.out
  ( cd $A; exec ./viva-alexa AlexaClientSDKConfig.json WARN <&3 >> alexa.out 2>&1 ) &
  PID=$!
  LAST=$($BB date +%s)
}

while true; do
  if [ -s $CMD ]; then
    c=$(cat $CMD); : > $CMD
    case "$c" in
      logout*) touch $A/loggedout; stop_alexa; rm -f /data/app/avs/databases/*.db ;;
      login*)  rm -f $A/loggedout ;;
    esac
  fi
  if [ -f $A/loggedout ]; then
    [ -n "$PID" ] && stop_alexa
  elif [ -z "$PID" ] || ! kill -0 $PID 2>/dev/null; then
    # reintento con pausa de 5 s si cae
    now=$($BB date +%s)
    if [ -z "$PID" ] || [ $((now - LAST)) -ge 5 ]; then PID=; start_alexa; fi
  fi
  sleep 1
done
