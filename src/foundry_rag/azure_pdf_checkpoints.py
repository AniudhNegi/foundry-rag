"""Legacy import path for :mod:`foundry_rag.providers.azure_pdf_checkpoints`."""

from importlib import import_module
import sys

sys.modules[__name__] = import_module("foundry_rag.providers.azure_pdf_checkpoints")
