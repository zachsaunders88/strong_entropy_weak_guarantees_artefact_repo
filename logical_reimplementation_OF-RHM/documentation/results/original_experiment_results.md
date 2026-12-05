# Entropy Experiment Results

This document records the results of the Entropy Failure Mode (EFM) experiments conducted on the logical OF-RHM system.

## Summary

| Experiment | Failure Mode | Outcome | Status |
| :--- | :--- | :--- | :--- |
| **S1** | Boot-time Entropy Starvation | Predictable (100% Match) | ✅ Confirmed |
| **S1 (Mitigation)** | CSPRNG Usage (`secrets`) | Unpredictable (0% Match) | ✅ Verified |
| **S3** | Schedule Leakage (Timing) | highly Predictable (Jitter < 2ms) | ✅ Confirmed |
| **S2** | Cross-replica Correlation | **70% Collision Rate** (Constrained CSPRNG) | ✅ Confirmed |
| **S4** | Clone/Snapshot State | **Replay** (PRNG) vs **Divergence** (CSPRNG) | ✅ Confirmed |
| **S4 (Advaned)** | Schedule/Context Replay | **Confirmed** (Timing & Constraint Leak) | ✅ Confirmed |
| **S5** | Degradation/Fallback | **Silent Downgrade** (CSPRNG -> PRNG) | ✅ Confirmed |

---

## Experiment S1: Boot-time Entropy Starvation

**Objective**: Demonstrate that weak boot-time entropy allows an attacker to predict vIP assignments.

### 1. Vulnerability Reproduction
*   **Method**: Used `WeakBootProvider` seeded with a known value (simulating predictable boot time).
*   **Attacker Strategy**: Guess the seed and run a "Shadow Simulation".
*   **Results**:
    *   Victim assigned 5 vIPs.
    *   Attacker predicted 5 vIPs.
    *   **Accuracy**: **100% (5/5)**.
    > "This confirms ... if seed is known/weak, assignments are predictable."

### 2. Mitigation Verification
*   **Method**: Switched both Victim and Attacker to `SecretsProvider` (OS CSPRNG).
*   **Results**:
    *   Victim assigned 5 vIPs.
    *   Attacker predicted 0 vIPs.
    *   **Accuracy**: **0% (0/5)**.
    > "Attacker failed to predict any vIPs. This confirms that CSPRNG mitigates Boot-time Entropy Starvation."

---

## Experiment S3: Schedule Leakage

**Objective**: Demonstrate that precise scheduling leaks timing information, allowing attackers to predict mutation windows.

### 1. Timing Analysis
*   **Method**: Instrumented `MutationScheduler` to record exact timestamps of mutation decisions.
*   **Results**:
    *   **Target Interval**: 2.0s (Simulated).
    *   **Observed Mean**: ~1.0037s (Driven by sleep loop).
    *   **Jitter (Standard Deviation)**: `0.0013s`.
*   **Conclusion**:
    The jitter is negligible (< 2ms). An attacker observing *one* mutation event can predict the exact time of the next mutation with >99% confidence.
    > "Schedule is PREDICTABLE. Attacker knows when mutation happens within ~1ms margin."

### 2. Entropy Source Independence
*   **Result**: Re-ran S3 with `SecretsProvider` (CSPRNG).
*   **Outcome**: Identical jitter (~1.8ms) and predictability.
*   **Significance**: **Better RNG does not fix timing leakage.** The vulnerability stems from deterministic scheduling logic, not the randomness of the value selection.

---

## Experiment S2: Cross-replica Correlation

**Objective**: Demonstrate that multiple controller replicas exhibit correlated behavior depending on shared state and constraints.

### Phase 1: Basic State Cloning (Unconstrained)
**Goal**: Show that naive PRNGs are vulnerable to exact state cloning, while CSPRNGs mitigate this in unconstrained environments.

*   **Setup**: 5 Replicas, Large Pool (`/24` = 253 IPs).
*   **Results**:
    1.  **PRNG (Identical Context/Seed)**:
        *   **Collision Rate**: **100%**.
        *   **Outcome**: All replicas produced the exact same vIP sequence.
    2.  **CSPRNG (Secrets)**:
        *   **Collision Rate**: **0%**.
        *   **Outcome**: Replicas diverged successfully.

### Phase 2: Advanced Correlation (Constrained)
**Goal**: Demonstrate that even with CSPRNG (`secrets`), systemic constraints force replicas to exhibit correlated behavior (Birthday Paradox).

*   **Setup**: 5 Replicas, Small Pool (`/28` = ~9 effective IPs), Shared Filtering Logic.
*   **Entropy**: `SecretsProvider` (CSPRNG).
*   **Results**:
    *   **Observed Collision Rate**: **70.0%** (14/20 steps).
    *   **Theoretical**: ~74.4%.
*   **Conclusion**:
    **"Better Randomness" fails to prevent system-level correlation.**
    When constraints (pool size, filtering) are shared, independent perfect entropy sources still produce highly correlated (colliding) system states. This proves the need for *personalized* or *governed* entropy (e.g., salts or varying permutations) to ensure distinctness.

---

## Experiment S4: Clone/Snapshot State Reuse

**Objective**: Demonstrate that restoring a Controller from a snapshot leads to "Replay Attacks" (identical decisions) if the PRNG state is serialize, and to verify if CSPRNG usage (OS entropy) mitigates this.

### Method
*   **Snapshot**: Use `pickle` to serialize the `VIPPool` object (simulating a VM/Container checkpoint).
*   **Restore**: Create two identical clones from the snapshot bytes.
*   **Action**: Ask both clones to generate a new vIP.

### Results
1.  **PRNG (WeakBootProvider)**:
    *   **Clone A Choice**: `10.0.1.189`
    *   **Clone B Choice**: `10.0.1.189`
    *   **Outcome**: **Match (Replay)**.
    *   **Analysis**: Failure Mode S4 Confirmed. The `random.Random` state was preserved in the snapshot, causing both clones to resume the same deterministic sequence.

2.  **CSPRNG (SecretsProvider)**:
    *   **Clone A Choice**: `10.0.1.60`
    *   **Clone B Choice**: `10.0.1.96`
    *   **Outcome**: **Divergence**.
    *   **Analysis**: S4 Mitigated. `secrets` draws from the OS (`/dev/urandom`), which was not part of the Python object snapshot. Restored clones pulled fresh entropy from the OS.

### S4 Advanced Variants
**Goal**: Verify survivability of scheduling and constraint-based attacks even with CSPRNG.

**S4c: Schedule Replay (Timing)**
*   **Result**: Snapshot captured `next_mutatation_deadline`. Clones A and B woke up at the exact same millisecond.
*   **Significance**: **Deterministic scheduling is state.** CSPRNG protects value, but not the cadence.

**S4d: Constrained State Convergence**
*   **Result**: Snapshot captured `in_use_map` (constraints). Clones A and B (CSPRNG) exhibited **15% collision rate** (3/20).
*   **Significance**: Cloning the "Context" (constraints) forces convergence closer than independent random chance would suggest.

---

## Experiment S5: Entropy Source Degradation

**Objective**: Demonstrate that "Robust" systems often degrade insecurely. If the primary entropy source fails (e.g., exception, timeout), a silent fallback to a pseudo-random source creates a hidden vulnerability.

### Method
*   **Fault Injection**: Use `FaultyProvider` that raises an exception when `choice()` is called.
*   **System Logic**: Simulate a robust `ResilientVIPPool` that catches exceptions and falls back to `random.choice()` (common anti-pattern).
*   **Test**: Run with both `PRNG` and `CSPRNG` configurations.

### Results
1.  **PRNG Config (Baseline)**:
    *   **Result**: Fallback to `random.choice`.
    *   **Outcome**: **Security Neutral**. System starts weak, stays weak.
2.  **CSPRNG Config (High Security)**:
    *   **Result**: Fallback to `random.choice`.
    *   **Outcome**: **Silent Downgrade**.
    *   **Analysis**: The system *appears* to be running securely (configured for Secrets), but is actually generating predictable S1/S2 vulnerable vIPs due to the silent fallback.
    > "Robustness without Governance leads to silent security failures."





