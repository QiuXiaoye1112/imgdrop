#!/bin/sh
set -eu

IMG_ROOT=/srv/img/files
SOFT_KIB=2516582
CRITICAL_KIB=2831155
HARD_KIB=3145728
STATE_FILE=/run/img-quota-check.state

USED_KIB="$(du -skx "$IMG_ROOT" 2>/dev/null | awk 'NR == 1 {print $1}')"

if [ -z "$USED_KIB" ]; then
    logger -p user.err -t img-quota "unable to read image usage for $IMG_ROOT"
    exit 1
fi

if [ "$USED_KIB" -ge "$HARD_KIB" ]; then
    STATUS=critical
    MESSAGE="hard limit reached: ${USED_KIB} KiB used of ${HARD_KIB} KiB"
elif [ "$USED_KIB" -ge "$CRITICAL_KIB" ]; then
    STATUS=critical
    MESSAGE="critical threshold reached: ${USED_KIB} KiB used of ${CRITICAL_KIB} KiB"
elif [ "$USED_KIB" -ge "$SOFT_KIB" ]; then
    STATUS=warning
    MESSAGE="warning threshold reached: ${USED_KIB} KiB used of ${SOFT_KIB} KiB"
else
    STATUS=ok
    MESSAGE="usage normal: ${USED_KIB} KiB"
fi

PREVIOUS=""
if [ -r "$STATE_FILE" ]; then
    PREVIOUS="$(sed -n '1p' "$STATE_FILE")"
fi

if [ "$STATUS" != "$PREVIOUS" ]; then
    case "$STATUS" in
        critical) logger -p user.crit -t img-quota "$MESSAGE" ;;
        warning) logger -p user.warning -t img-quota "$MESSAGE" ;;
        ok) logger -p user.info -t img-quota "$MESSAGE" ;;
    esac
    printf '%s\n' "$STATUS" > "$STATE_FILE"
fi
