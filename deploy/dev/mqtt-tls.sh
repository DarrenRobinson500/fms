#!/bin/sh
# Dev TLS for the broker's robot listener (8883): see mosquitto/mosquitto.conf and docs/WIP-0001.
#
#   deploy/dev/mqtt-tls.sh init [address ...]           the dev CA and the broker's certificate
#   deploy/dev/mqtt-tls.sh sign <manufacturer> <csr>    signs a robot's CSR (CN = its serial), adds its ACL
#
# A robot makes its own private key and sends only a CSR; it gets back its certificate and ca.crt, both public.
# The CA key stays in deploy/dev/ca/ and the broker's files in deploy/dev/mosquitto/certs/, neither committed.
set -e
# The CSR path as given, before moving to this folder.
if [ "$1" = sign ] && [ -f "$3" ]; then set -- "$1" "$2" "$(cd "$(dirname "$3")" && { pwd -W 2>/dev/null || pwd; })/$(basename "$3")"; fi
cd "$(dirname "$0")"
export MSYS2_ARG_CONV_EXCL='*'   # Git Bash on Windows: keep -subj "/CN=..." as written
CA=ca; CERTS=mosquitto/certs; ACL=mosquitto/acl
mkdir -p "$CA" "$CERTS" "$CA/robots"

case "$1" in
init)
  shift
  if [ ! -f "$CA/ca.key" ]; then
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 \
      -keyout "$CA/ca.key" -out "$CA/ca.crt" -subj "/CN=Fleet dev MQTT CA" \
      -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign"
  fi
  san="DNS:localhost,IP:127.0.0.1"
  for a in "$@"; do
    case "$a" in *[!0-9.]*) san="$san,DNS:$a" ;; *) san="$san,IP:$a" ;; esac
  done
  printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\n' "$san" > "$CA/server.ext"
  openssl req -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -keyout "$CERTS/server.key" \
    -out "$CA/server.csr" -subj "/CN=Fleet dev MQTT broker"
  openssl x509 -req -in "$CA/server.csr" -CA "$CA/ca.crt" -CAkey "$CA/ca.key" -CAcreateserial -days 825 \
    -out "$CERTS/server.crt" -extfile "$CA/server.ext"
  cp "$CA/ca.crt" "$CERTS/ca.crt"
  chmod 644 "$CERTS/server.key"   # the broker runs as the mosquitto user in its container
  echo "Broker certificate for: $san"
  ;;
sign)
  manufacturer="$2"; csr="$3"
  [ -n "$manufacturer" ] && [ -f "$csr" ] || { echo "usage: $0 sign <manufacturer> <csr>"; exit 2; }
  openssl req -in "$csr" -noout -verify
  serial=$(openssl req -in "$csr" -noout -subject -nameopt multiline | sed -n 's/^ *commonName *= *//p')
  case "$serial" in ''|*[!A-Za-z0-9._-]*) echo "CN must be the robot's serial (letters, digits, . _ -): '$serial'"; exit 2 ;; esac
  printf 'extendedKeyUsage=clientAuth\nkeyUsage=critical,digitalSignature\n' > "$CA/client.ext"
  openssl x509 -req -in "$csr" -CA "$CA/ca.crt" -CAkey "$CA/ca.key" -CAcreateserial -days 825 \
    -out "$CA/robots/$serial.crt" -extfile "$CA/client.ext"
  if ! grep -q "^user $serial\$" "$ACL"; then
    t="uagv/v2/$manufacturer/$serial"
    printf '\nuser %s\ntopic read %s/order\ntopic read %s/instantActions\ntopic write %s/state\ntopic write %s/visualization\ntopic write %s/connection\ntopic write %s/factsheet\ntopic write %s/mapChanges\ntopic write %s/scanMap\n' \
      "$serial" "$t" "$t" "$t" "$t" "$t" "$t" "$t" "$t" >> "$ACL"
  fi
  echo "Signed $manufacturer/$serial: send back $CA/robots/$serial.crt and $CA/ca.crt, then restart mosquitto for the ACL."
  ;;
*)
  echo "usage: $0 init [address ...] | sign <manufacturer> <csr>"; exit 2 ;;
esac
