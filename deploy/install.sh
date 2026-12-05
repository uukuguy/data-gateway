#!/bin/sh
# Import a checksum-verified image for the Docker host; no Python/registry required.
set -eu
DATA_GATEWAY_CALLER_DIR=$(pwd)
export DATA_GATEWAY_CALLER_DIR
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
if [ "${1:-}" = --help ]; then
  echo 'Usage: ./install.sh [gateway.sh configure options]. Then run ./gateway.sh start.'
  echo 'Docker host architecture is detected automatically; DATA_GATEWAY_ARCH can override it.'
  ./gateway.sh help
  exit 0
fi
docker compose version >/dev/null 2>&1 || { echo 'Docker Engine and Docker Compose V2 are required.' >&2;exit 1; }
arch=${DATA_GATEWAY_ARCH:-$(docker info --format '{{.Architecture}}')}
case "$arch" in x86_64|amd64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) echo "Unsupported Docker architecture: $arch" >&2;exit 1 ;; esac
verify_file() {
  [ -f "$1" ] || { echo "Missing package file $1" >&2;exit 1; }
  expected=$(awk -v file="$1" '$2==file {print $1}' SHA256SUMS)
  if command -v sha256sum >/dev/null 2>&1; then actual=$(sha256sum "$1" | awk '{print $1}')
  else actual=$(shasum -a 256 "$1" | awk '{print $1}');fi
  [ -n "$expected" ] && [ "$expected" = "$actual" ] || { echo "Checksum mismatch: $1" >&2;exit 1; }
}
archive="images/data-gateway-linux-$arch.tar"
echo "Verifying linux/$arch offline image..."
verify_file "$archive"
verify_file image-ref.txt
verify_file source-fingerprint.txt
if [ -d source ] || awk '$2=="source/release.json" {found=1} END{exit !found}' SHA256SUMS; then
  verify_file source/release.json
fi
if awk '$2=="debug-source-v1.zip" {found=1} END{exit !found}' SHA256SUMS; then
  verify_file debug-source-v1.zip
fi
docker load --input "$archive"
tag="$(cat image-ref.txt)-$arch"
actual_arch=$(docker image inspect --format '{{.Architecture}}' "$tag")
[ "$actual_arch" = "$arch" ] || { echo 'Loaded image architecture does not match the package' >&2;exit 1; }
fingerprint=$(docker image inspect --format '{{index .Config.Labels "io.data-gateway.source-fingerprint"}}' "$tag")
[ "$fingerprint" = "$(cat source-fingerprint.txt)" ] || { echo 'Loaded image source fingerprint does not match the package' >&2;exit 1; }
# Public templates must be traversable by the non-root container user.
chmod 755 config config/business
for file in config/gateway.json config/gateway.sqlite.json config/gateway.dameng.json config/scan.json config/dameng-connection.example.json config/business/model-selection.json config/business/model-demo.json; do
  chmod 644 "$file"
done
export DATA_GATEWAY_ARCH="$arch"
./gateway.sh configure "$@"
# Keep credentials/token and user settings; update only the selected release image/platform.
DG_IMAGE="$tag" DG_PLATFORM="linux/$arch" awk '
 BEGIN{i=ENVIRON["DG_IMAGE"];p=ENVIRON["DG_PLATFORM"]}
 /^DATA_GATEWAY_IMAGE=/ {print "DATA_GATEWAY_IMAGE="i;seen_i=1;next}
 /^DATA_GATEWAY_PLATFORM=/ {print "DATA_GATEWAY_PLATFORM="p;seen_p=1;next}
 {print} END{if(!seen_i)print "DATA_GATEWAY_IMAGE="i;if(!seen_p)print "DATA_GATEWAY_PLATFORM="p}' .env > .env.release
chmod 600 .env.release
mv .env.release .env
echo "Imported linux/$arch. Configuration/token retained in .env. Start: ./gateway.sh start"
if [ -f debug-source-v1.zip ]; then
  echo "Debug source is bundled in the image. Configure the authorized MCP service grant as described in README.md."
elif [ -f source/release.json ]; then
  echo "Debug source handoff: import $PWD/source into the persistent Capstone source library."
fi
