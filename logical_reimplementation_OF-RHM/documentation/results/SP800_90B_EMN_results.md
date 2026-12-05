# NIST SP 800-90B estimation of DEAD's EMN output (EV-14)

**Date:** 2026-10-19. **Command:** `python3 tests/run_sp800_90b.py --tool-dir <SP800-90B_EntropyAssessment>/cpp` (651 s). **Data:** `sp800_90b_emn.json`. **Tool:** NIST SP800-90B_EntropyAssessment, commit 87c104d0 (2026-05-26), built on macOS arm64 with Apple clang and Homebrew libraries (flags in the script's docstring). The build reproduces the tool's own reference output for `bin/rand8_short.bin` (H_original 6.636441, H_bitstring 0.732612, `cpp/selftest/refdata/rand8_short.res`).

## Why

FB-D7 and JX-D ask for an SP 800-90B assessment of the EMN, not only the SP 800-22 battery (Appendix, EV-14). 800-22 tests whether output looks random; 800-90B estimates min-entropy, which is the quantity an attacker's guessing cost depends on. The box also asks for per-estimator results rather than the suite minimum, and for the known underestimation of the compression and collision estimators to be addressed.

## Protocol

Three sources, 10 independent captures of 1,000,000 bytes each (the 800-90B minimum), 8 bits per symbol:

- **dead_http**: DEAD v2.0 as controllers consume it, `/entropy` over HTTP with the reseeder running.
- **emn**: the EMN alone, in-process, no reseeding.
- **urandom**: `os.urandom`, the reference.

Each capture goes through the IID track (`ea_iid`: permutation tests and the IID estimate), the non-IID initial entropy estimate (`ea_non_iid -i`, Section 3.1.3: every estimator on the symbols and on the bitstring), and the conditioned-output estimate (`ea_non_iid -c`, Section 3.1.5.2, the bitstring estimate h'; the EMN output is HMAC-derived, so this is the track its output belongs to). The restart test (`ea_restart`, Section 3.1.4) is run 10 times per source: 1,000 freshly started EMN instances (each seeded from the OS, as DEAD is at start-up) give 1,000 bytes each, against 1,000 x 1,000 bytes of `os.urandom`.

**Addressing the estimator bias.** The collision and compression estimators, and the local bound of the predictors, underestimate the entropy of full-entropy data at this sample size: `os.urandom` itself scores about 0.95 and 0.90 bits per bit on collision and compression. A low absolute value is therefore not evidence against the EMN. Every estimator is reported for the EMN and `os.urandom` side by side, with a 95% t-interval of the per-capture difference; the comparison is the result. (The predictors' local bound also makes H_original discrete: a capture whose longest run of correct predictions is three scores 6.638 bits per byte whatever the source, one with a run of two scores near 7.88. This is why per-capture H_original swings between those values for all three sources.)

## Results

**IID track.** Permutation tests passed in 10/10 captures for dead_http and emn and 9/10 for `os.urandom` (one false rejection is within the tests' design rate). IID estimate (most common value): 7.883, 7.881 and 7.883 bits per byte; 0.998 bits per bit on the bitstring for all three.

**Non-IID track, per estimator** (mean over 10 captures, 95% t-interval):

| Estimator | dead_http | emn | urandom |
|---|---|---|---|
| Collision (bit) | 0.9411 (0.9353, 0.9469) | 0.9502 (0.9435, 0.9569) | 0.9525 (0.9489, 0.9562) |
| Markov (bit) | 0.9991 (0.9989, 0.9994) | 0.9995 (0.9994, 0.9996) | 0.9993 (0.9991, 0.9996) |
| Compression (bit) | 0.9028 (0.8920, 0.9135) | 0.9058 (0.8935, 0.9182) | 0.9019 (0.8926, 0.9111) |
| t-Tuple (bit) | 0.9307 (0.9284, 0.9331) | 0.9326 (0.9308, 0.9343) | 0.9309 (0.9286, 0.9332) |
| LRS (bit) | 0.9905 (0.9837, 0.9973) | 0.9885 (0.9793, 0.9977) | 0.9767 (0.9632, 0.9902) |
| MultiMCW (bit) | 0.9985 (0.9982, 0.9988) | 0.9960 (0.9917, 1.0003) | 0.9988 (0.9983, 0.9992) |
| Lag (bit) | 0.9971 (0.9940, 1.0003) | 0.9988 (0.9985, 0.9990) | 0.9971 (0.9940, 1.0003) |
| MultiMMC (bit) | 0.9986 (0.9982, 0.9989) | 0.9990 (0.9987, 0.9993) | 0.9985 (0.9979, 0.9991) |
| LZ78Y (bit) | 0.9987 (0.9983, 0.9990) | 0.9988 (0.9984, 0.9992) | 0.9985 (0.9981, 0.9988) |
| t-Tuple (symbol) | 7.609 (7.401, 7.817) | 7.507 (7.321, 7.693) | 7.615 (7.412, 7.817) |
| LRS (symbol) | 7.867 (7.768, 7.966) | 7.791 (7.653, 7.929) | 7.822 (7.719, 7.926) |
| MultiMCW (symbol) | 7.813 (7.517, 8.109) | 7.821 (7.524, 8.119) | 7.939 (7.927, 7.951) |
| Lag (symbol) | 7.941 (7.924, 7.959) | 7.950 (7.931, 7.970) | 7.817 (7.520, 8.113) |
| MultiMMC (symbol) | 7.937 (7.925, 7.950) | 7.809 (7.515, 8.104) | 7.804 (7.511, 8.097) |
| LZ78Y (symbol) | 7.938 (7.925, 7.950) | 7.809 (7.514, 8.104) | 7.804 (7.511, 8.097) |
| **H_bitstring** | 0.9028 | 0.9045 | 0.9019 |
| **H_original** | 7.484 (7.195, 7.773) | 7.328 (7.025, 7.630) | 7.332 (7.034, 7.631) |
| **H_I = min(H_original, 8 H_bitstring)** | **7.155 (7.001, 7.310)** | **7.102 (6.915, 7.289)** | **7.093 (6.910, 7.277)** |

**Conditioned track.** h' = 0.903, 0.905 and 0.902 bits per bit (the minimum of the bitstring estimators above; compression in most captures, collision in some).

**Differences from os.urandom.** Of the 14 distinct estimators and summaries, the interval of the difference excludes zero for two with dead_http (collision -0.011 (-0.018, -0.005); LRS +0.014 (+0.002, +0.026), opposite signs) and one with emn (t-Tuple +0.0016 (+0.0001, +0.0031), EMN higher). At 95% about one in 14 is expected by chance; none is larger than 0.014 bits per bit, the directions are mixed, and the one that favours `os.urandom` is the collision estimator, which is known to underestimate. H_I, H_bitstring, H_original and h' are indistinguishable for both EMN sources.

**Restart test.** 10/10 passed for both sources (sanity check and validation). H_r (rows: the same output position across restarts) 7.347 (7.082, 7.612) for the EMN against 7.441 (7.100, 7.781); H_c (columns) 7.506 (7.225, 7.787) against 7.404 (7.159, 7.648); both differences include zero. A freshly started EMN carries no detectable correlation across restarts, which is the 800-90B counterpart of the S1 and S4 claims about start-up state.

## Reading

DEAD's output, over HTTP as controllers consume it and from the EMN alone, is indistinguishable from `os.urandom` under every SP 800-90B estimator, track and the restart test, at the same 1,000,000-sample size. The assessed min-entropy (H_I about 7.1 bits per byte, h' about 0.90 bits per bit) is the estimators' floor for full-entropy data at this size, as the reference shows, not a property of the EMN. This supports the paper's position that DEAD neither adds nor removes entropy relative to its OS source; its contribution is governance, not generation.

## Caveats

- 800-90B estimates are lower bounds by design. With 10 captures the intervals are about +-0.005 to 0.013 bits per bit on the bitstring estimators and +-0.1 to 0.3 bits per byte on the symbol estimators (wide where the discrete local bound switches between captures), so smaller differences would not show.
- The EMN is HMAC-SHA256 over OS randomness, so equivalence is expected; the assessment rules out an implementation fault (state reuse, a degenerate output path) more than it tests the construction.
- The restart test uses in-process EMN instances; restarting the DEAD daemon itself 1,000 times was not run.
- macOS build of the NIST tool; it matches the tool's reference output on the shipped sample, and the estimators are deterministic given the data.
