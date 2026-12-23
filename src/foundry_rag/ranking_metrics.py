"""Legacy import path for :mod:`foundry_rag.evaluation.ranking_metrics`."""

from importlib import import_module
import sys

sys.modules[__name__] = import_module("foundry_rag.evaluation.ranking_metrics")
