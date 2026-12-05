#!/usr/bin/env bash
# Run the DEAD v2.0 cost campaign (E12 to E19) in daily sittings.
#
#   tools/run_campaign.sh --until 22:30 [--poweroff]
#   tools/run_campaign.sh --hours 12
#   tools/run_campaign.sh --status
#
# Runs the steps below in order until the deadline, then stops; the next
# sitting picks up where this one left off. The long experiments checkpoint
# each run (experiments/cost_common.py, Checkpoint) and pause before a run that
# would not finish by the deadline, so at most one run is lost if a sitting is
# cut short. A finished step leaves results/v2_cost/campaign/<step>.done and is
# skipped from then on; delete the marker to run it again.
#
# Stop early, at the next run boundary: touch results/v2_cost/STOP
# Options:
#   --until HH:MM   finish by this time (today, or tomorrow if already past)
#   --hours N       finish within N hours
#   --poweroff      shut the VM down when the sitting ends
#   --dry-run       print what would run and exit
#   --steps FILE    read steps from FILE instead (for testing): name|gate_min|command
#   --status        print each step's state and exit
set -u

cd "$(dirname "$0")/.." || exit 1
RESULTS=${OFRHM_COST_RESULTS:-results/v2_cost}
STATE=$RESULTS/campaign
PIN_DEAD=${PIN_DEAD:-2}
PIN_CLIENT=${PIN_CLIENT:-4-7}

# name|gate_min|command. gate_min: do not start the step with less time left
# than this; for the checkpointed steps it is about one run, for the others the
# whole step. Order as V2_COST_EXTENSION.md step 4 (E13 writes b4_mix.json for E15).
STEPS=(
  "e12_local|30|python3 experiments/cost_e12_dead_endpoints.py --where local --pin-dead $PIN_DEAD --pin-client $PIN_CLIENT"
  "e12_link|20|sudo -E python3 experiments/cost_e12_dead_endpoints.py --where link --skip-emn"
  "e13|8|sudo -E python3 experiments/cost_e13_mutation_breakdown.py --mix-out $RESULTS/b4_mix.json"
  "e14|25|sudo -E python3 experiments/cost_e14_steady_state.py"
  "e15_scaling|6|sudo -E python3 experiments/cost_e15_scaling.py"
  "e15_capacity_1|30|python3 experiments/cost_e15_capacity.py --mix $RESULTS/b4_mix.json --pin-dead $PIN_DEAD --pin-gen $PIN_CLIENT"
  "e15_capacity_2|30|python3 experiments/cost_e15_capacity.py --mix $RESULTS/b4_mix.json --instances 2 --pin-dead '2;3' --pin-gen $PIN_CLIENT"
  "e16|18|sudo -E python3 experiments/cost_e16_membership.py"
  "e17|20|sudo -E python3 experiments/cost_e17_client.py"
  "e18|8|sudo -E python3 experiments/cost_e18_failure.py"
  "e19|12|sudo -E python3 experiments/s2_network_coordinated.py"
)

deadline= poweroff=0 dry=0 status=0
while [ $# -gt 0 ]; do
  case $1 in
    --until) deadline=$(date -d "$2" +%s) || exit 2
             [ "$deadline" -le "$(date +%s)" ] && deadline=$(date -d "tomorrow $2" +%s); shift ;;
    --hours) deadline=$(( $(date +%s) + $(awk -v h="$2" 'BEGIN { printf "%d", h * 3600 }') )); shift ;;
    --poweroff) poweroff=1 ;;
    --dry-run) dry=1 ;;
    --status) status=1 ;;
    --steps) mapfile -t STEPS < <(grep -v '^\s*\(#\|$\)' "$2"); shift ;;
    *) sed -n '2,23p' "$0"; exit 2 ;;
  esac
  shift
done

print_status() {
  for s in "${STEPS[@]}"; do
    name=${s%%|*}
    if [ -f "$STATE/$name.done" ]; then st="done   $(cat "$STATE/$name.done")"
    elif [ -f "$STATE/$name.paused" ]; then st="paused $(cat "$STATE/$name.paused")"
    elif [ -f "$STATE/$name.failed" ]; then st="FAILED $(cat "$STATE/$name.failed")"
    else st="pending"; fi
    printf '  %-16s %s\n' "$name" "$st"
  done
}

if [ $status = 1 ]; then print_status; exit 0; fi
[ -n "$deadline" ] || { echo "give --until HH:MM or --hours N"; exit 2; }
echo "Sitting ends by $(date -d @"$deadline" '+%a %H:%M')"

if [ $dry = 1 ]; then
  for s in "${STEPS[@]}"; do
    IFS='|' read -r name gate cmd <<<"$s"
    if [ -f "$STATE/$name.done" ]; then echo "  skip  $name (done)"
    else echo "  run   $name (needs >= $gate min): $cmd"; fi
  done
  exit 0
fi

mkdir -p "$STATE"
rm -f "$RESULTS/STOP"

# sudo once now, kept fresh for the sitting, so no step stalls at a password prompt.
sudo -v || exit 1
sudo modprobe sch_netem || { echo "sch_netem will not load (E18 needs it)"; exit 1; }   # not kept across reboots
( while sleep 50; do sudo -n -v 2>/dev/null || exit; done ) &
keepalive=$!

cleanup() {
  sudo -n mn -c >/dev/null 2>&1
  sudo -n pkill -f "ofp-listen-host|uvicorn dead.server|dns_server.py|backend_server.py|cost_prober|iperf3"
  sleep 2
}

finish() {
  kill "$keepalive" 2>/dev/null
  echo; echo "Campaign state:"; print_status
  if [ $poweroff = 1 ]; then echo "Powering off in 60 s (Ctrl-C to cancel)"; sleep 60 && sudo -n poweroff; fi
}
trap 'echo; echo "Interrupted"; cleanup; finish; exit 130' INT TERM

paused=0
for s in "${STEPS[@]}"; do
  IFS='|' read -r name gate cmd <<<"$s"
  [ -f "$STATE/$name.done" ] && continue
  left=$(( deadline - $(date +%s) ))
  if [ $left -lt $(( gate * 60 )) ]; then
    echo "Stopping before $name: $(( left / 60 )) min left, it needs $gate"; paused=1; break
  fi
  [ -f "$RESULTS/STOP" ] && { echo "Stopping before $name: STOP file"; paused=1; break; }
  log=$STATE/${name}_$(date -u +%Y%m%dT%H%M%SZ).log
  echo; echo "=== $name  $(date '+%a %H:%M')  log $log"
  # Checkpointed steps stop themselves at OFRHM_STOP_AT; the timeout (45 min
  # past the deadline) only catches a step that hangs.
  OFRHM_STOP_AT=$deadline timeout -s INT -k 120 $(( left + 2700 )) bash -c "$cmd" 2>&1 | tee "$log"
  rc=${PIPESTATUS[0]}
  cleanup
  rm -f "$STATE/$name.paused" "$STATE/$name.failed"
  case $rc in
    0)  date '+%F %H:%M' > "$STATE/$name.done" ;;
    75) date '+%F %H:%M' > "$STATE/$name.paused"; paused=1; break ;;
    124|137) echo "rc $rc (timed out) $(date '+%F %H:%M')" > "$STATE/$name.failed"; paused=1; break ;;
    *)  echo "rc $rc $(date '+%F %H:%M'), see $log" > "$STATE/$name.failed"
        echo "$name failed (rc $rc); going on with the next step" ;;
  esac
done

finish
if [ $paused = 0 ] && ! ls "$STATE"/*.failed >/dev/null 2>&1; then
  echo "All steps done: make v2-report"; exit 0
fi
exit 75
