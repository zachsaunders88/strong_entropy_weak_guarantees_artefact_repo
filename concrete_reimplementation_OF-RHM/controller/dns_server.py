#!/usr/bin/env python3
"""
Lightweight DNS resolution HTTP server for OF-RHM.
Runs inside the gateway Mininet node's network namespace.
Reads VIP state from a shared JSON file written by the controller.
"""

import glob
import json
import os
import sys
import threading
import time
from flask import Flask, request, jsonify
import logging

STATE_FILE = os.environ.get('OFRHM_STATE_FILE', '/tmp/ofrhm_vip_state.json')
# v2 testbed: one state file per replica (e.g. /tmp/ofrhm_vip_state_r*.json), merged.
STATE_GLOB = os.environ.get('OFRHM_STATE_GLOB', '')
# E17: count resolutions; written to this file every second when set.
COUNT_FILE = os.environ.get('OFRHM_DNS_COUNT_FILE', '')
_count = {'resolve': 0, 'miss': 0}

app = Flask('ofrhm_dns')

# Suppress request logging
logging.getLogger('werkzeug').setLevel(logging.WARNING)


def read_state():
    """Read current VIP state from shared file (or merge the per-replica files)."""
    if STATE_GLOB:
        return read_merged(STATE_GLOB)
    try:
        with open(STATE_FILE, 'r') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {'hosts': {}, 'mutation_interval_s': 2.0, 'entropy_provider': 'unknown'}


def read_merged(pattern):
    """Hosts from every replica's file; a vIP listed twice is a collision."""
    merged = {'hosts': {}, 'mutation_interval_s': 2.0, 'entropy_provider': 'unknown'}
    for path in sorted(glob.glob(pattern)):
        try:
            with open(path) as f:
                state = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        merged['hosts'].update(state.get('hosts', {}))
        merged['mutation_interval_s'] = state.get('mutation_interval_s', 2.0)
        merged['entropy_provider'] = state.get('entropy_provider', 'unknown')
    return merged


def _count_loop():
    while True:
        time.sleep(1.0)
        tmp = COUNT_FILE + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(dict(_count, ts=time.time()), f)
        os.replace(tmp, COUNT_FILE)


@app.route('/dns_resolve')
def dns_resolve():
    name = request.args.get('name', '')
    state = read_state()
    host = state.get('hosts', {}).get(name)
    if not host or not host.get('current_vip'):
        _count['miss'] += 1
        return jsonify({'error': f'Unknown host: {name}'}), 404
    _count['resolve'] += 1
    return jsonify({
        'vip': host['current_vip'],
        'name': name,
        'ttl': int(state.get('mutation_interval_s', 2)),
    })


@app.route('/hosts')
def list_hosts():
    state = read_state()
    return jsonify(state.get('hosts', {}))


@app.route('/status')
def status():
    state = read_state()
    return jsonify({
        'status': 'ok',
        'entropy_provider': state.get('entropy_provider', 'unknown'),
        'mutation_interval_s': state.get('mutation_interval_s', 0),
        'hosts': len(state.get('hosts', {})),
    })


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    if COUNT_FILE:
        threading.Thread(target=_count_loop, daemon=True).start()
    app.run(host='0.0.0.0', port=port, threaded=True)
