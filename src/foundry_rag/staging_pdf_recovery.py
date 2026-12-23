"""Legacy import path for :mod:`foundry_rag.recovery.staging_pdf_recovery`."""

from importlib import import_module
import sys

sys.modules[__name__] = import_module("foundry_rag.recovery.staging_pdf_recovery")
