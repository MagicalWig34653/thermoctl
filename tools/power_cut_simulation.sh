#!/usr/bin/env bash
# Simulated power cuts under write load at the block layer (docs/stromunterbrechung-abnahme.md).
#
# Runs as root on a throwaway Linux with dm-flakey (a privileged container is enough):
#   tools/power_cut_simulation.sh [rounds] [OFF|NORMAL]
# Each round cuts the "device" with dm-flakey drop_writes: everything the kernel has not yet
# written to it is lost, unlike a mere SIGKILL. Then ext4 is remounted and the database checked
# by tools/stromunterbrechung_pruefung.py. The second argument weakens `synchronous` for a
# negative control, which must end with findings. It does not model a drive that lies about
# fsync; only the run on the real module does.
set -euo pipefail

rounds=${1:-60}
weaken=${2:-}
repo=$(cd "$(dirname "$0")/.." && pwd)
tool=$repo/tools/stromunterbrechung_pruefung.py
work=$(mktemp -d)   # outside the device under test: image file and external witness
mnt=$work/mnt
name=powercut$$
database=$mnt/probe.sqlite
witness=$work/witness.log
writer=""
loop=""

cleanup() {
    [ -z "$writer" ] || kill -9 "$writer" 2>/dev/null || true
    umount "$mnt" 2>/dev/null || true
    dmsetup remove --noudevsync "$name" 2>/dev/null || true
    [ -z "$loop" ] || losetup -d "$loop" || true
    rm -rf "$work"
}
trap cleanup EXIT

truncate -s 4G "$work/disk.img"
loop=$(losetup -f --show "$work/disk.img")
sectors=$(blockdev --getsz "$loop")
dmsetup create --noudevsync "$name" --table "0 $sectors linear $loop 0"
dmsetup mknodes --noudevsync "$name" 2>/dev/null || dmsetup mknodes "$name"
device=/dev/mapper/$name
mkfs.ext4 -q "$device"
mkdir "$mnt"
mount "$device" "$mnt"

switch() { # switch <table>: replace the device's table without flushing anything first
    dmsetup suspend --noudevsync --noflush --nolockfs "$name"
    dmsetup load "$name" --table "$1"
    dmsetup resume --noudevsync "$name"
}

start_writer() {
    PYTHONPATH=$repo WEAKEN=$weaken python3 -c '
import os, runpy, sys
from thermoctl.db import engine
weaken = os.environ["WEAKEN"]
if weaken:
    engine.SQLITE_PROFILE = tuple(
        f"synchronous={weaken}" if p.startswith("synchronous") else p for p in engine.SQLITE_PROFILE
    )
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
' "$tool" schreiben --datenbank "$database" >"$witness" &
    writer=$!
}

failed=0
for round in $(seq 1 "$rounds"); do
    start_writer
    for _ in $(seq 1 300); do
        [ -s "$witness" ] && break
        sleep 0.1
    done
    [ -s "$witness" ] || { echo "round $round: writer confirmed nothing" >&2; exit 2; }
    sleep "$((RANDOM % 2)).$((RANDOM % 10))"
    # Highest complete line seen *before* the cut: acknowledged, so it has to survive.
    highest=$(head -n "$(wc -l <"$witness")" "$witness" | tail -n 1)
    switch "0 $sectors flakey $loop 0 0 180 1 drop_writes"
    kill -9 "$writer"
    wait "$writer" 2>/dev/null || true
    writer=""
    umount "$mnt"
    switch "0 $sectors linear $loop 0"
    mount "$device" "$mnt"   # replays the ext4 journal, like the first boot after the cut
    status=0
    line=$(PYTHONPATH=$repo python3 "$tool" pruefen --datenbank "$database" \
        --extern-hoechster-stapel "$highest") || status=$?
    echo "round $round external=$highest exit=$status $(echo "$line" | tr -d '\n' | cut -c1-600)"
    [ "$status" -eq 0 ] || failed=$((failed + 1))
    # A negative control has proven its point with the first finding.
    if [ -n "$weaken" ] && [ "$status" -ne 0 ]; then break; fi
done

echo "--- summary (weaken=${weaken:-none})"
PYTHONPATH=$repo python3 "$tool" bericht --datenbank "$database" || true
echo "rounds with a non-zero exit: $failed"
[ -z "${PROTOCOL_OUT:-}" ] || cp "$database.stromprobe-protokoll.jsonl" "$PROTOCOL_OUT"
[ "$failed" -eq 0 ]
