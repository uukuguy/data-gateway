#!/bin/sh
# Import the matching prebuilt image; no image registry or Python required.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
arch=${DATA_GATEWAY_ARCH:-$(docker info --format '{{.Architecture}}')}
case "$arch" in
  x86_64|amd64) arch=amd64 ;;
  aarch64|arm64) arch=arm64 ;;
  *) echo "Unsupported Docker architecture: $arch" >&2; exit 1 ;;
esac
image="images/data-gateway-linux-$arch.tar"
test -f "$image" || { echo "Missing $image" >&2; exit 1; }
expected=$(awk -v file="$image" '$2 == file { print $1 }' SHA256SUMS)
if command -v sha256sum >/dev/null 2>&1; then
  actual=$(sha256sum "$image" | awk '{print $1}')
else
  actual=$(shasum -a 256 "$image" | awk '{print $1}')
fi
test -n "$expected" && test "$actual" = "$expected" || { echo 'Image checksum mismatch' >&2; exit 1; }
docker load --input "$image"
if [ ! -f .env ]; then
  image_ref=$(cat image-ref.txt)
  token=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
  umask 077
  public_host=${DATA_GATEWAY_PUBLIC_HOST:-}
  if [ -z "$public_host" ] && command -v ip >/dev/null 2>&1; then
    public_host=$(ip -4 route get 192.0.2.1 2>/dev/null | awk '{for(i=1;i<=NF;i++)if($i=="src"){print $(i+1);exit}}')
  fi
  if [ -z "$public_host" ]; then
    public_host=$(hostname -I 2>/dev/null | awk '{print $1}') || public_host=
  fi
  case "$public_host" in *[!a-zA-Z0-9.-]*) echo 'Invalid DATA_GATEWAY_PUBLIC_HOST' >&2; exit 1 ;; esac
  public_port=${DATA_GATEWAY_PORT:-8000}
  case "$public_port" in ''|*[!0-9]*) echo 'Invalid DATA_GATEWAY_PORT' >&2; exit 1 ;; esac
  sed -e "s|^DATA_GATEWAY_IMAGE=.*|DATA_GATEWAY_IMAGE=$image_ref-$arch|" \
      -e "s|^DATA_GATEWAY_TOKEN=.*|DATA_GATEWAY_TOKEN=$token|" .env.example > .env
  if [ -n "$public_host" ]; then
    sed -e "s|^DATA_GATEWAY_PUBLIC_URL=.*|DATA_GATEWAY_PUBLIC_URL=http://$public_host:$public_port/mcp|" \
        -e "s|^DATA_GATEWAY_ALLOWED_HOSTS=.*|DATA_GATEWAY_ALLOWED_HOSTS=gateway:8000,$public_host:$public_port|" \
        -e "s|^DATA_GATEWAY_PORT=.*|DATA_GATEWAY_PORT=$public_port|" .env > .env.network
    mv .env.network .env
  else
    echo 'Set DATA_GATEWAY_PUBLIC_URL and DATA_GATEWAY_ALLOWED_HOSTS to the server LAN IP/domain in .env.'
  fi
  chmod 600 .env
fi
echo "Imported linux/$arch. Review config/gateway.json, then run: docker compose up -d gateway"
