"""Legacy import path for :mod:`foundry_rag.github.github_snapshot_api`."""

from importlib import import_module
import sys

sys.modules[__name__] = import_module("foundry_rag.github.github_snapshot_api")
