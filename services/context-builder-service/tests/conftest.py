import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/context-builder-service
ROOT = SERVICE.parents[1]
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)
