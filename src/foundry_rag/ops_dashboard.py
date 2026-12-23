"""Legacy import path for :mod:`foundry_rag.observability.ops_dashboard`."""

from importlib import import_module
import sys

sys.modules[__name__] = import_module("foundry_rag.observability.ops_dashboard")
