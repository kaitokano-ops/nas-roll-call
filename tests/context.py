"""Lets the tests find the app and the make-believe NAS."""

import os
import sys

sys.dont_write_bytecode = True
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for place in ("app", "tools", "tests"):
    sys.path.insert(0, os.path.join(ROOT, place))
