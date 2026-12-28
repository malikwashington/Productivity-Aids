# Puts this folder on sys.path, so the test files can `import _libpath` whether discovery's
# top level is the lib folder (`-t libs/<lib>`) or this folder (`-t libs/<lib>/tests`).
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
