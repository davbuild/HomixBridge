#!/system/bin/sh
# HomixBridge: expone el NCP Zigbee (/dev/ttyS0) en TCP 6638 para Zigbee2MQTT.
# Uso: homix-zigbee.sh serve   (lo lanza init como servicio root)
#      homix-zigbee.sh conn    (lo lanza tcpsvd por cada conexion)
BB=/system/bin/busybox
case "$1" in
  serve)
    while true; do
      $BB tcpsvd -c 1 0.0.0.0 6638 /system/bin/sh /sbin/homix-zigbee.sh conn
      sleep 5
    done ;;
  conn)
    $BB stty -F /dev/ttyS0 115200 raw -echo -crtscts ixon ixoff
    cat /dev/ttyS0 &
    P=$!
    cat > /dev/ttyS0
    kill $P ;;
esac
