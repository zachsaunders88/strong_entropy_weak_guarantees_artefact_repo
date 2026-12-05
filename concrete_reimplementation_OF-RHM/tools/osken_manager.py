#!/usr/bin/env python3
"""
Minimal ryu-manager stand-in for os-ken 4.x, which ships no manager command:
eventlet patch, load the given apps plus the OpenFlow handler, run the hub.

  python3 tools/osken_manager.py --ofp-tcp-listen-port 6633 controller/ofrhm_v2_app.py

Green DNS is turned off before eventlet loads: with a system dnspython that
imports trio (Kali), eventlet's greendns fails on import ("GreenSocket has no
attribute 'sendmsg'"). os-ken does no DNS lookups, so nothing depends on it.
"""
import os
import sys
os.environ.setdefault("EVENTLET_NO_GREENDNS", "yes")
from os_ken.lib import hub
hub.patch(thread=True)
from os_ken import cfg
from os_ken.base.app_manager import AppManager
CONF = cfg.CONF
args, apps = [], []
for a in sys.argv[1:]:
    (apps if a.endswith('.py') else args).append(a)
CONF(args=args, project='os_ken')
mgr = AppManager.get_instance()
mgr.load_apps(apps + ['os_ken.controller.ofp_handler'])
services = mgr.instantiate_apps(**mgr.create_contexts())
hub.joinall(services)
