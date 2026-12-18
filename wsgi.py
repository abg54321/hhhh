import os
import sys

# Ensure project directory is on sys.path (required for PythonAnywhere WSGI)
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from app import app as application  # noqa: E402, F401
