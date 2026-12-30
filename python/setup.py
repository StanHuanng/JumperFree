"""Keep existing pip install URLs ending in #subdirectory=python working."""
import os
from pathlib import Path

from setuptools import setup

# Resolve metadata, package data and entry points from the canonical Host project.
os.chdir(Path(__file__).resolve().parents[1] / "software" / "host")
setup()
