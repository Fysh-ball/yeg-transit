#!/usr/bin/env bash
# Publish the signed Android APK beside latest.json under web/app/ (canadabus.org/app/, Cloudflare Pages from GitHub on push).
# usage: scripts/publish-app.sh [apk]   (default android/build/yeg-arrivals.apk; build it from the same commit with android/build.sh)
# Same manifest shape as the Prometheus app's publish-update.sh. latest.json is written last and atomically.
set -euo pipefail
cd "$(dirname "$0")/.."
apk=${1:-android/build/yeg-arrivals.apk}
code=$("$HOME/Android/Sdk/build-tools/35.0.0/aapt2" dump badging "$apk" | sed -n "s/^package:.* versionCode='\([0-9]*\)'.*/\1/p")
name=$("$HOME/Android/Sdk/build-tools/35.0.0/aapt2" dump badging "$apk" | sed -n "s/^package:.* versionName='\([^']*\)'.*/\1/p")
[ -n "$code" ] && [ -n "$name" ] || { echo "cannot read version from $apk" >&2; exit 1; }
"$HOME/Android/Sdk/build-tools/35.0.0/apksigner" verify --print-certs "$apk" | grep -q 'CN=YEG Bus' || { echo "not signed with the YEG Bus key" >&2; exit 1; }
d=web/app; mkdir -p "$d"
cp "$apk" "$d/canada-bus.apk.tmp" && mv "$d/canada-bus.apk.tmp" "$d/canada-bus.apk"
sha=$(sha256sum "$d/canada-bus.apk" | cut -d' ' -f1)
printf '{"versionCode":%s,"versionName":"%s","apk":"canada-bus.apk","sha256":"%s"}\n' "$code" "$name" "$sha" > "$d/latest.json.tmp"
mv "$d/latest.json.tmp" "$d/latest.json"
echo "published $name ($code) sha256=$sha"
