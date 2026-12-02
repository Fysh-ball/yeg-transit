#!/bin/sh
# Alert for the CT's motis refresh: motis-refresh-alert.sh <bad|clear> [text]   (rule-tree case 3 style: a missed refresh is silent otherwise)
# Runs in home-b container A from bramble-motis-refresh-fail.service (OnFailure= of bramble-motis-refresh.service) and, with "clear", from its ExecStartPost.
# Same route as the Library jobs: one JSON line into the CT outbox through media-stack's netctl-alert (home-a's pull job carries it to its
# netctl-alert), plus one line in the estate's alerts-local.log. Condition names are lowercase letters, digits, dashes (MOTIS_COND overrides, for a test).
set -u
COND=${MOTIS_COND:-motis-refresh}
WHAT=${1:?bad|clear}
TEXT=${2:-"Bramble planner timetable refresh failed, or a timetable ends within 7 days. See motis/refresh.status and journalctl -u bramble-motis-refresh in container A."}
/srv/appdata/media-stack/jobs/netctl-alert "$COND" "$WHAT" "$TEXT" || exit 2
[ "$WHAT" = bad ] && echo "$(date '+%F %T') [bramble-motis-refresh] $TEXT" >> /srv/appdata/fysh-gateway/estate/alerts-local.log
exit 0
