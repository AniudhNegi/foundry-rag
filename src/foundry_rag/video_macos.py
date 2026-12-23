"""Legacy import path for :mod:`foundry_rag.extractors.video_macos`."""

from importlib import import_module
import sys

sys.modules[__name__] = import_module("foundry_rag.extractors.video_macos")
