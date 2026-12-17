#!/system/bin/sh
# HomixBridge: TLS certificates of Alexa's local broker, for a hub that never created them (never used with the
# original system). Same names, subjects and extensions as Viva's start-mosquitto.sh. Existing ones are never touched.
# Usage (root): sh make_certs.sh openssl.conf
M=/data/misc/mosquitto
R=$M/root
BB=/system/bin/busybox
complete=1
for f in certs/ca.cert.pem certs/mosquitto.cert.pem certs/alexa.cert.pem private/mosquitto.key.pem private/alexa.key.pem crl.pem; do
  [ -s $R/$f ] || complete=0
done
[ $complete = 1 ] && { echo "certificates already there: not touched"; exit 0; }
[ "$($BB date +%Y)" -ge 2024 ] || { echo "the clock is wrong: connect the hub to Wi-Fi (Settings), then run: python homix.py data"; exit 1; }
SER=$($BB dd if=/dev/block/mmcblk0p1 bs=1 skip=116 count=13 2>/dev/null)
[ -n "$SER" ] || SER=homixhub
mkdir -p $R/certs $R/private $R/csr $R/crl $R/newcerts || exit 1
$BB sed "s/SERIAL/$SER/g" "$1" > $M/openssl.conf
echo 1000 > $R/serial
: > $R/index.txt
echo 00 > $R/crl/crlnumber
S="/C=NO/ST=Oslo/L=Oslo/O=Viva Labs/OU=Gateway Certs/CN="
C=$M/openssl.conf
openssl genrsa -out $R/private/ca.key.pem 2048 || exit 1
openssl req -config $C -new -x509 -sha256 -days 7300 -extensions v3_ca -key $R/private/ca.key.pem -out $R/certs/ca.cert.pem -subj "${S}gw_root" || exit 1
for n in alexa:client_cert mosquitto:server_cert; do
  name=${n%:*}
  ext=${n#*:}
  openssl genrsa -out $R/private/$name.key.pem 2048 || exit 1
  openssl req -config $C -key $R/private/$name.key.pem -new -sha256 -out $R/csr/$name.csr -subj "$S$name" || exit 1
  openssl ca -batch -config $C -extensions $ext -days 7300 -notext -md sha256 -in $R/csr/$name.csr -out $R/certs/$name.cert.pem || exit 1
done
openssl ca -batch -config $C -gencrl -crldays 7300 -out $R/crl.pem || exit 1
openssl verify -CAfile $R/certs/ca.cert.pem $R/certs/alexa.cert.pem $R/certs/mosquitto.cert.pem || exit 1
chmod 600 $R/private/*
echo "certificates created for $SER"
