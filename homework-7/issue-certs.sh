#!/usr/bin/env bash
set -euo pipefail
umask 077
directory=${1:?Укажите путь к новому каталогу для сертификатов}
mkdir "$directory"
cd "$directory"

openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 365 \
  -subj '/CN=slot-booking homework-7 CA' \
  -addext 'basicConstraints=critical,CA:TRUE,pathlen:0' \
  -addext 'keyUsage=critical,keyCertSign,cRLSign' \
  -out ca.crt -keyout ca.key

issue() {
  local name=$1 san=$2 usage=$3
  openssl req -new -newkey rsa:2048 -nodes -subj "/CN=$name" -out "$name.csr" -keyout "$name.key"
  openssl x509 -req -in "$name.csr" -CA ca.crt -CAkey ca.key -CAcreateserial \
    -out "$name.crt" -days 30 -sha256 -extfile <(printf '%s\n' \
      'basicConstraints=critical,CA:FALSE' 'keyUsage=critical,digitalSignature' \
      "extendedKeyUsage=$usage" "subjectAltName=$san")
  rm "$name.csr"
}

issue localhost 'DNS:localhost,IP:127.0.0.1' serverAuth
issue booking-api 'DNS:booking-api' serverAuth
issue booking-gateway 'DNS:booking-gateway' clientAuth
cat localhost.crt localhost.key > server.pem
cat booking-gateway.crt booking-gateway.key > client.pem
