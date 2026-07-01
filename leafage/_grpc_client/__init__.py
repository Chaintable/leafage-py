import os as _os
import sys as _sys

_GEN_DIR = _os.path.join(_os.path.dirname(__file__), "proto", "_generated")
if _os.path.isdir(_GEN_DIR) and _GEN_DIR not in _sys.path:
    _sys.path.insert(0, _GEN_DIR)
