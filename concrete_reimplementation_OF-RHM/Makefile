.PHONY: v2-report test-v2 sync-v2 run-v2-topo run-v2-smoke run-e12 run-e13 run-e14 run-e15 run-e16 run-e17 run-e18 run-e19 run-v2-campaign run-v2-all run-dead-v11 install verify-env run-controller run-topo run-s3-prng-fixed run-s3-csprng-fixed run-s3-dead-jitter run-s3-prng-jitter run-s3-all run-s2 run-s2-quick run-s2-mininet run-s4c run-s1 run-all-experiments run-phase3-verify run-s5 run-s4d run-clo7-overhead run-clo7-partition run-week3-all clean clean-mininet

# --- Setup ---

install:
	pip3 install --break-system-packages os-ken flask pydantic requests pyyaml fastapi uvicorn cryptography psutil httpx pytest

verify-env:
	@echo "=== Checking OVS ==="
	sudo ovs-vsctl show
	@echo ""
	@echo "=== Checking Mininet ==="
	sudo mn --test pingall
	@echo ""
	@echo "=== Checking Ryu/os-ken ==="
	ryu-manager --version
	@echo ""
	@echo "=== All checks passed ==="

# --- Services ---

run-controller:
	OFRHM_REUSE_TIMEOUT=10 ryu-manager controller/ofrhm_app.py --verbose

run-topo:
	sudo python3 -m topology.ofrhm_topo --n 3

run-dead:
	DEAD_LEASE_FRESH=1 python3 -m uvicorn dead.server:app --host 127.0.0.1 --port 8000

# v1.1 daemon behind the published S1-S5 network results
run-dead-v11:
	python3 -m uvicorn dead_v11.server:app --host 127.0.0.1 --port 8000

# --- Phase 3 Verification ---

run-phase3-verify:
	sudo python3 experiments/phase3_verify.py

# --- S3 Network Timing Experiments (Enhanced: fixed + jitter conditions) ---

run-s3-prng-fixed:
	sudo python3 experiments/s3_network_timing.py --provider prng --no-jitter --mutations 100

run-s3-csprng-fixed:
	sudo python3 experiments/s3_network_timing.py --provider csprng --no-jitter --mutations 100

run-s3-dead-jitter:
	sudo python3 experiments/s3_network_timing.py --provider dead --use-jitter --mutations 100

run-s3-prng-jitter:
	sudo python3 experiments/s3_network_timing.py --provider prng --use-jitter --mutations 100

run-s3-all:
	sudo python3 experiments/s3_network_timing.py --run-all-conditions --mutations 100

# --- S2 Collision Experiments ---

run-s2:
	python3 experiments/s2_network_collision.py --replicas 5 --steps 1000

run-s2-quick:
	python3 experiments/s2_network_collision.py --replicas 5 --steps 500

run-s2-mininet:
	sudo python3 experiments/s2_network_collision.py --run-in-mininet --replicas 5 --steps 500

# --- S4c Clone Schedule Timing Experiments ---

run-s4c:
	python3 experiments/s4c_network_timing.py --run-all --trials 50

# --- Week 3 Experiments ---

run-s5:
	sudo python3 experiments/s5_network_silent_degradation.py --run-all-conditions

run-s4d:
	sudo python3 experiments/s4d_network_constrained_clone.py --trials 50

run-clo7-overhead:
	python3 experiments/clo7_dead_overhead.py --part a --start-dead

run-clo7-partition:
	sudo python3 experiments/clo7_dead_overhead.py --part b

run-week3-all: run-s5 run-s4d run-clo7-overhead run-clo7-partition
	@echo "=== Week 3 experiments complete ==="

# --- S1 Boot-Time Entropy Prediction Experiments ---

run-s1:
	python3 experiments/s1_network_prediction.py --run-all --hosts 5 --rounds 3 --trials 10

# --- Run All Experiments ---

run-all-experiments: run-s2 run-s4c run-s1
	@echo ""
	@echo "=== S3 requires Mininet (sudo) — run separately: make run-s3-all ==="
	@echo "=== All non-Mininet experiments complete ==="

# --- Cleanup ---

clean:
	rm -rf results/*.json results/*.pcap
	rm -f /tmp/ofrhm_vip_state.json /tmp/ryu_*.log /tmp/dead*.log /tmp/dns_server.log
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name '*.pyc' -delete 2>/dev/null || true

clean-mininet:
	sudo mn -c

# --- DEAD v2.0 cost extension ---
# Order: tests, smoke, then E12 to E19. Raw data and JSON under results/v2_cost/.
# Long targets print their own progress; durations are the scripts' defaults.

V2_SMOKE = OFRHM_COST_RESULTS=results/v2_cost/smoke

test-v2:
	python3 tools/sync_v2.py --check
	python3 -m pytest tests/ -q

sync-v2:
	python3 tools/sync_v2.py

run-v2-topo:
	sudo -E python3 -m topology.ofrhm_multi_topo --k 2 --m 2 --interval 10

run-v2-smoke:
	$(V2_SMOKE) python3 experiments/cost_e12_dead_endpoints.py --where local --runs 1 --requests 200 --concurrency 1,10
	$(V2_SMOKE) python3 experiments/cost_e15_capacity.py --hosts 1000,4000 --step-s 5 --runs 1 --refine 0
	sudo -E $(V2_SMOKE) python3 experiments/cost_e12_dead_endpoints.py --where link --runs 1 --requests 200 --concurrency 1 --skip-emn
	sudo -E $(V2_SMOKE) python3 experiments/cost_e13_mutation_breakdown.py --configs B1,B4 --intervals 2 --runs 1 --duration 20 --overhead-runs 1
	sudo -E $(V2_SMOKE) python3 experiments/cost_e14_steady_state.py --configs B1,B3 --k 2 --m 2 --runs 1 --duration 30
	sudo -E $(V2_SMOKE) python3 experiments/cost_e15_scaling.py --configs B3 --k 1,2 --m 1 --intervals 2 --runs 1 --duration 20
	sudo -E $(V2_SMOKE) python3 experiments/cost_e16_membership.py --configs B4 --runs 1 --interval 5
	sudo -E $(V2_SMOKE) python3 experiments/cost_e17_client.py --configs B3 --k 2 --m 2 --runs 1 --duration 30 --long-hosts 2
	sudo -E $(V2_SMOKE) python3 experiments/cost_e18_failure.py --configs B4 --scenarios one_drop,restart --k 2 --m 2 --runs 1 --interval 2 --hold 5
	sudo -E $(V2_SMOKE) python3 experiments/s2_network_coordinated.py --configs B1,B3 --pools 25 --runs 1 --intervals 20
	@echo "=== smoke done: results/v2_cost/smoke ==="

# Pin DEAD and the clients on separate cores; adjust to the machine (NET-0).
PIN_DEAD ?= 2
PIN_CLIENT ?= 4-7

run-e12:
	python3 experiments/cost_e12_dead_endpoints.py --where local --pin-dead $(PIN_DEAD) --pin-client $(PIN_CLIENT)
	sudo -E python3 experiments/cost_e12_dead_endpoints.py --where link --skip-emn

run-e13:
	sudo -E python3 experiments/cost_e13_mutation_breakdown.py --mix-out results/v2_cost/b4_mix.json

run-e14:
	sudo -E python3 experiments/cost_e14_steady_state.py

run-e15:
	sudo -E python3 experiments/cost_e15_scaling.py
	python3 experiments/cost_e15_capacity.py --mix results/v2_cost/b4_mix.json --pin-dead $(PIN_DEAD) --pin-gen $(PIN_CLIENT)
	python3 experiments/cost_e15_capacity.py --mix results/v2_cost/b4_mix.json --instances 2 --pin-dead "2;3" --pin-gen $(PIN_CLIENT)

run-e16:
	sudo -E python3 experiments/cost_e16_membership.py

run-e17:
	sudo -E python3 experiments/cost_e17_client.py

run-e18:
	sudo -E python3 experiments/cost_e18_failure.py

run-e19:
	sudo -E python3 experiments/s2_network_coordinated.py

# Daily sittings that resume (V2_COST_EXTENSION.md step 4): make run-v2-campaign UNTIL=22:30
UNTIL ?= 22:30
run-v2-campaign:
	tools/run_campaign.sh --until $(UNTIL)

run-v2-all: test-v2 run-e12 run-e13 run-e14 run-e15 run-e16 run-e17 run-e18 run-e19
	@echo "=== DEAD v2.0 cost experiments complete ==="

v2-report:
	python3 experiments/cost_report.py
