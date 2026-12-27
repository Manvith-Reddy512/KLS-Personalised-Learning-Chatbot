import pathlib
import sys

SERVICE = pathlib.Path(__file__).resolve().parents[1]   # services/llm-service
ROOT = SERVICE.parents[1]                                # project root (contains shared/)
for p in (str(ROOT), str(SERVICE)):
    if p not in sys.path:
        sys.path.insert(0, p)
