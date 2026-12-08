import os
import subprocess
import sys

venv_python = "/tmp/venv/bin/python"
if os.path.exists(venv_python):
    os.execv(venv_python, [venv_python, "bourse.py"])
else:
    os.execv(sys.executable, [sys.executable, "bourse.py"])
