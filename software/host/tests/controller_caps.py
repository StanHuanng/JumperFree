"""Identify optional features of the local test executable, never a serial port."""
from functools import cache
import os
import subprocess
import unittest

from jumperfree.host.jf2 import parse_jf2_response


@cache
def _info(executable):
    run = subprocess.run([executable, "serial"], input=b"JF2 INFO\n",
                         capture_output=True, check=True, timeout=10)
    line, = (row for row in run.stdout.splitlines() if row.startswith(b"JF2 OK INFO "))
    return parse_jf2_response(line + b"\n", 1024).kv


def require_controller_feature(feature, field="ext"):
    info = _info(os.environ["JF_CONTROLLER"])
    if feature not in info[field].split(","):
        raise unittest.SkipTest(f"local controller does not advertise {feature}")
