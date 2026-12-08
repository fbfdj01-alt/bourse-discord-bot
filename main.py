import os
import subprocess
import sys

venv_python = "/tmp/venv/bin/python"
py_bin = venv_python if os.path.exists(venv_python) else sys.executable

log_file = open("/tmp/dashboard.log", "ab", buffering=0)
subprocess.Popen(
    [py_bin, "dashboard.py"],
    stdout=log_file,
    stderr=subprocess.STDOUT,
)

os.execv(py_bin, [py_bin, "bourse.py"])
