#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
if [ $# -ne 2 ]; then
  echo 'Usage: bash scripts/package-linux.sh VERSION OUTPUT.tar.gz' >&2
  exit 2
fi
version=$1
output=$2
if [[ ! "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo 'VERSION must look like v0.2.0' >&2
  exit 2
fi
case "$output" in
  *"$version"-Linux-x64.tar.gz) ;;
  *) echo 'OUTPUT must end in VERSION-Linux-x64.tar.gz' >&2; exit 2 ;;
esac
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
chmod 0755 "$stage"
python3 "$root/scripts/setup_inventory.py" "$stage"
mkdir -p "$(dirname "$output")"
tar -C "$stage" -czf "$output" .
echo "Created $output"
