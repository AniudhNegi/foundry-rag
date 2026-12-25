"""Import the single staging naming policy from direct script entry points."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from foundry_rag.staging_names import D12_RUN, D12_PREFIX, D12_GLOBAL_SUFFIX, StagingNames, names_for
