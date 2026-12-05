
import logging
import time
import subprocess
import sys
import os
import requests
import pickle
import threading
from controller.dead.emn import EntropyMixingNetwork

# Setup basic logging
logging.basicConfig(level=logging.INFO, format='%(message)s')
logger = logging.getLogger("verify_dead_personalization")

def test_personalization_internal():
    """
    EMN clones, as a snapshot leaves them: identical state and, if the kernel
    generator was cloned too, an identical freshness stream R. A deterministic
    PRNG stands in for that cloned R.
    """
    logger.info("=== 1. Internal EMN Check ===")
    import random
    seed = b"test_seed_32_bytes_long_string!!"

    def clones():
        a, b = EntropyMixingNetwork(initial_seed=seed), EntropyMixingNetwork(initial_seed=seed)
        a.prng, b.prng = random.Random(42), random.Random(42)
        return a, b

    # Clones manage the same hosts, so the host_id context is the same on both.
    a, b = clones()
    same = all(a.next(context=b"host-1") == b.next(context=b"host-1") for _ in range(10))
    logger.info(f"Same host_id context:      outputs identical = {same}")
    # A per-instance tag (VIPPool.instance_tag, from the lease) separates them.
    a, b = clones()
    differ = all(a.next(context=b"host-1|tagA") != b.next(context=b"host-1|tagB") for _ in range(10))
    logger.info(f"Distinct instance tags:    outputs differ = {differ}")
    if same and differ:
        logger.info("host_id alone cannot separate clones; the instance tag does.")
    else:
        logger.error("FAILURE: unexpected clone behaviour")

def test_dead_personalization_integration():
    logger.info("\n=== 2. Integration Test: DEAD + Context ===")
    
    # Start DEAD
    PORT = 8004
    cmd = [sys.executable, "-m", "uvicorn", "controller.dead.server:app", "--port", str(PORT), "--host", "127.0.0.1"]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.getcwd()
    
    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5)
    server_url = f"http://127.0.0.1:{PORT}"
    
    try:
        # We can't easily clone the running daemon process state externally.
        # But we can verify that sending the SAME context vs DIFFERENT context affects the output?
        # No, because output is random anyway.
        
        # Verification Logic:
        # We need to ensure the context IS being used.
        # Ideally, we want to show that if we could force the state to be matching, context would split it.
        # Since we can't force the state of the running daemon from outside without restarting it...
        
        # Let's verify valid parameters first.
        resp = requests.get(f"{server_url}/entropy_int?bits=64&context=host-A")
        assert resp.status_code == 200
        val_a = int(resp.json()["value"])
        logger.info(f"Context 'host-A' -> {val_a}")
        
        resp = requests.get(f"{server_url}/entropy_int?bits=64&context=host-B")
        assert resp.status_code == 200
        val_b = int(resp.json()["value"])
        logger.info(f"Context 'host-B' -> {val_b}")
        
        logger.info("SUCCESS: Server accepts context parameter.")
        
    finally:
        proc.terminate()
        proc.wait()

if __name__ == "__main__":
    test_personalization_internal()
    test_dead_personalization_integration()
