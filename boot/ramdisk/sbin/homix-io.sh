#!/system/bin/sh
# HomixBridge: servicio root de E/S del hub. Lo lanza init como HomixIO.
# - ToF VL53L0 (input event3): publica la distancia (cm) en /dev/homix/tof
# - Boton de mute (gpio-keys, event5, tecla 0xF0): al pulsar invierte /dev/homix/mic_mute
# - LED RGB: rojo fijo cuando mic_mute=1. Se maneja por /proc/rgb con "led R G B"
#   (255 = fijo, 0 = apagado). La app tambien escribe en mic_mute desde Home Assistant.
# La app (sin root) lee /dev/homix/*; mic_mute es el unico archivo escribible por ella (666).
# NOTA: no se toca el GPIO /sys/class/leds/mic-mute (es el pin 'audiomute' del chip de audio;
# se desconoce su polaridad). Tampoco boot-led/rest-led: son nBOOT/nRESET del NCP Zigbee.
D=/dev/homix
BB=/system/bin/busybox
umask 022
mkdir -p $D; chmod 755 $D
echo 1 > /sys/class/input/input3/enable_ps_sensor
[ -f $D/mic_mute ] || echo 0 > $D/mic_mute
chmod 666 $D/mic_mute

tof() {
  while true; do
    /system/bin/getevent /dev/input/event3 | while read t c v; do
      if [ "$t" = "0003" ] && [ "$c" = "0019" ]; then echo $((0x$v)) > $D/tof; fi
    done
    sleep 2
  done
}

btn() {
  # getevent en tuberia usa buffer completo y no entrega la pulsacion; con -c 1 vuelca al salir.
  while true; do
    o=$(/system/bin/getevent -c 1 /dev/input/event5)
    if [ "$o" = "0001 00f0 00000001" ]; then
      read m < $D/mic_mute
      if [ "$m" = "1" ]; then echo 0 > $D/mic_mute; else echo 1 > $D/mic_mute; fi
    fi
  done
}

led() {
  last=""
  while true; do
    read m < $D/mic_mute
    if [ "$m" != "$last" ]; then
      if [ "$m" = "1" ]; then echo "led 255 0 0" > /proc/rgb; else echo "led 0 0 0" > /proc/rgb; fi
      last=$m
    fi
    $BB usleep 300000
  done
}

tof &
btn &
led &
wait
