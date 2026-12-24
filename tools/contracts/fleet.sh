#!/bin/sh
# Records the behaviour of the Go parts and the wire protocol of thermoctl-fleet
# as contract fixtures.
# Usage: tools/contracts/fleet.sh --write | --check
# FLEET_REPO overrides the clone source (URL or local path); the commit is fixed.
# Needs git, go (1.24 or newer) and uv (which fetches Python 3.13 if missing).
set -eu

PINNED_SHA=d627d8bdbcbacab61f311b9daf36b0072982dc6d
FLEET_REPO=${FLEET_REPO:-https://github.com/MagicalWig34653/thermoctl-fleet.git}

mode=${1:-}
case "$mode" in
--write | --check) ;;
*)
	echo "usage: $0 --write | --check" >&2
	exit 2
	;;
esac

here=$(cd "$(dirname "$0")" && pwd)
contracts=$(cd "$here/../.." && pwd)/contracts
work=$(mktemp -d "${TMPDIR:-/tmp}/fleet-contracts.XXXXXX")
trap 'rm -rf "${work:?}"' EXIT

git clone --quiet --no-checkout "$FLEET_REPO" "$work/src"
git -C "$work/src" checkout --quiet --detach "$PINNED_SHA"
mkdir -p "$work/out/watchdog" "$work/out/fleet"

# generate <package dir> <package name> <generator file>
generate() {
	dir=$work/src/watchdog/$1
	sed "s/^package PACKAGE\$/package $2/" "$here/fleet/helper.go" >"$dir/zz_contract_helper_test.go"
	cp "$here/fleet/$3" "$dir/zz_contract_test.go"
	(cd "$work/src/watchdog" && CONTRACTS_OUT="$work/out/watchdog" GOWORK=off go test -count=1 -run '^TestWriteContracts$' "./$1")
}

generate . main watchdog_test.go
generate cmd/thermoctl-leds main leds_test.go
generate internal/ledsysfs ledsysfs ledsysfs_test.go
generate cmd/thermoctl-restore-mover main mover_test.go

# Dependencies are resolved as of a fixed date so the recorded schemas do not move.
uv venv --quiet --python 3.13 "$work/venv"
VIRTUAL_ENV="$work/venv" uv pip install --quiet --exclude-newer 2026-12-23T00:00:00Z \
	"$work/src[fleet,agent]"
(cd "$work" && "$work/venv/bin/python" -I "$here/fleet/protocol_contracts.py" "$work/src" "$work/out/fleet")

status=0
for part in watchdog fleet; do
	target=$contracts/$part
	if [ "$mode" = --write ]; then
		mkdir -p "$target"
		rm -f "${target:?}"/*.json
		cp "$work/out/$part"/*.json "${target:?}/"
	elif diff -ru "$target" "$work/out/$part"; then
		echo "contracts/$part: no drift"
	else
		echo "contract drift in contracts/$part (regenerate with $0 --write)" >&2
		status=1
	fi
done
exit $status
