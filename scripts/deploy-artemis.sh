#!/bin/sh
# Deploy the committed HEAD to Artemis CT 200 (the bus site moved there from TrueNAS 2026-12-01): build in the CT from a streamed
# source tree, test in the image, start, check bus.fysh.site serves it. Run from the repo root; the sw.js version must be bumped and committed.
# Access: the agent key through the Proxmox host (`pct exec`); there is no ssh into the CT, and no key is added anywhere.
# Two copies, deploy both: no argument = CT 200 (bus.fysh.site); `231` = bus-pi.fysh.site (moved off the Pi 2026-12-07).
set -e
HOST=${ARTEMIS_HOST:-root@192.168.1.88}; KEY=${ARTEMIS_KEY:-$HOME/.ssh/id_ed25519_claude_agent}
CT=${1:-200}
SHA=$(git rev-parse HEAD)
# D = the compose stack in the CT; it runs image yeg-transit:latest. EXTRA = what CT 231 also takes from the repo (its compose file and check timers).
case $CT in
  200) D=/srv/appdata/yeg-transit; SITE=${SITE:-https://bus.fysh.site}; EXTRA=; INSTALL=true ;;
  231) D=/home/Apollo/stacks/yeg-transit; SITE=${SITE:-https://bus-pi.fysh.site}; EXTRA="compose.yaml scripts/check_live.py scripts/pi"
    INSTALL="cp -r /tmp/yt-$SHA/compose.yaml /tmp/yt-$SHA/scripts $D/ && install -m 755 $D/scripts/pi/spool-notify /usr/local/bin/ && install -m 644 $D/scripts/pi/yeg-check*.service $D/scripts/pi/yeg-check*.timer /etc/systemd/system/ && systemctl daemon-reload" ;;
  *) echo "unknown CT $CT (200 or 231)" >&2; exit 2 ;;
esac
X() { ssh -o IdentitiesOnly=yes -i "$KEY" -o BatchMode=yes -o ConnectTimeout=10 "$HOST" "$@"; }
[ -z "$(git status --porcelain)" ] || { echo "working tree not clean; commit first" >&2; exit 1; }
V=$(grep -oE 'yeg-v[0-9]+' web/sw.js | head -1)
stale=$(grep -rnoE '\?v=[0-9]+' web | grep -v "?v=${V#yeg-v}\$" || true) # a ?v= that differs from the service worker's keeps phones on old files
[ -z "$stale" ] || { echo "version mismatch with $V:" >&2; echo "$stale" >&2; exit 1; }
echo "deploying $SHA ($V) to CT $CT"
T=$(mktemp -d); echo "$SHA" > "$T/VERSION"
# Build as :candidate from the tree on stdin (nothing is left to delete); server/VERSION is not tracked, so it rides in with --add-file.
git archive --prefix=server/ --add-file="$T/VERSION" --prefix= HEAD | X "pct exec $CT -- docker build -q -t yeg-transit:candidate -" >/dev/null
# The tests run in the candidate image (no network); a per-sha dir in the CT's /tmp, so a stale copy is never reused.
git archive HEAD tests $EXTRA | X "pct exec $CT -- sh -c 'mkdir -p /tmp/yt-$SHA && tar -x -C /tmp/yt-$SHA'"
# Only an image that passed becomes :latest, and the running one :prev (rollback: tag :prev as :latest, compose up -d yeg-transit).
X bash -s <<EOF
pct exec $CT -- sh -c 'docker run --rm --network none -v /tmp/yt-$SHA/tests:/app/tests:ro yeg-transit:candidate python -m unittest discover -s /app/tests && \
  { docker tag yeg-transit:latest yeg-transit:prev 2>/dev/null || true; } && docker tag yeg-transit:candidate yeg-transit:latest && \
  $INSTALL && cd $D && docker compose up -d yeg-transit'
EOF
for i in 1 2 3 4 5 6 7 8 9 10; do
  [ "$(curl -s -m 10 "$SITE/sw.js?landed=$SHA" | grep -oE 'yeg-v[0-9]+' | head -1)" = "$V" ] &&
    [ "$(curl -s -m 10 $SITE/api/version | grep -oE '[0-9a-f]{40}')" = "$SHA" ] && { echo "landed: $SHA ($V)"; exit 0; }
  sleep 3
done
echo "NOT landed: live sw.js is not $V or /api/version is not $SHA" >&2
exit 1
