import os

# Same reason as tools/osken_manager.py: eventlet's greendns breaks on import
# when the system dnspython pulls in trio, which takes os-ken down with it.
os.environ.setdefault("EVENTLET_NO_GREENDNS", "yes")
