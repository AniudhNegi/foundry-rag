"""Exact staging name policy; historical run namespaces remain unchanged.

D12 is the only run that opts into meaningful-v1. Its global-name suffix is
the first five lower hex characters of sha256(subscription:run:profile).
No caller-supplied name, suffix, or profile can expand the approved scope.
"""
from dataclasses import dataclass
import re

D12_RUN = "c41f23d12"
D12_PREFIX = "foundry-rag-stg-d12"
D12_GLOBAL_SUFFIX = "64010"
_RUN = re.compile(r"[a-z0-9]{8,12}")
_IDENTITIES = {"api": "api", "worker": "worker", "reader": "acr-reader",
               "writer": "acr-writer", "publish-gh": "publish-gh", "teardown-gh": "teardown-gh"}
_JOBS = frozenset(("publish", "readback", "bootstrap", "git-fixture"))
_APPS = frozenset(("api", "reranker"))
_ENDPOINTS = frozenset(("registry", "search", "cosmos", "blob", "bus", "func-blob",
                       "func-queue", "func-table", "func-scm", "speech", "ocr", "vi",
                       "github-vault", "input-queue"))
_STAGES = frozenset(("foundation", "function-storage", "publisher", "functions", "runtime",
                    "events", "providers", "github-network", "access", "recovery-data"))

@dataclass(frozen=True)
class StagingNames:
    run_id: str
    def __post_init__(self):
        if not isinstance(self.run_id, str) or not _RUN.fullmatch(self.run_id):
            raise ValueError("invalid exact staging run ID")
    @property
    def meaningful(self): return self.run_id == D12_RUN
    @property
    def profile(self): return "meaningful-v1" if self.meaningful else "legacy-v1"
    @property
    def prefix(self): return D12_PREFIX if self.meaningful else "fdrt40-" + self.run_id
    @property
    def resource_group(self): return self.prefix + "-proof"
    @property
    def managed_group(self): return self.prefix + "-infra"
    @property
    def vnet(self): return self.prefix + "-vnet" if self.meaningful else self.prefix
    @property
    def registry(self): return "fdragstgd12acr" + D12_GLOBAL_SUFFIX if self.meaningful else "fdrt40" + self.run_id
    @property
    def storage(self): return "fdragstgd12docs" + D12_GLOBAL_SUFFIX if self.meaningful else "fdrt40" + self.run_id
    @property
    def host_storage(self): return "fdragstgd12func" + D12_GLOBAL_SUFFIX if self.meaningful else "fdrt40fn" + self.run_id
    def _global(self, label, legacy):
        return self.prefix + "-" + label + "-" + D12_GLOBAL_SUFFIX if self.meaningful else legacy
    @property
    def search(self): return self._global("search", self.prefix)
    @property
    def cosmos(self): return self._global("cosmos", self.prefix)
    @property
    def bus(self): return self._global("bus", self.prefix)
    @property
    def topic(self): return self.prefix + ("-blob-events" if self.meaningful else "-blob")
    @property
    def aca_env(self): return self.prefix + "-apps" if self.meaningful else self.prefix
    @property
    def relay(self): return self._global("relay", self.prefix + "-relay")
    @property
    def function_plan(self): return self.prefix + ("-fn-plan" if self.meaningful else "-fn")
    @property
    def function_app(self): return self._global("worker-fn", self.prefix + "-fn")
    @property
    def vault(self): return "frg-stg-d12-kv-" + D12_GLOBAL_SUFFIX if self.meaningful else "fdrt41kv" + self.run_id
    @property
    def speech(self): return self._global("speech", self.prefix + "-speech")
    @property
    def ocr(self): return self._global("ocr", self.prefix + "-ocr")
    @property
    def dns_link(self): return self.prefix + "-vnet-link" if self.meaningful else self.prefix
    @property
    def video_storage(self):
        if self.meaningful: raise ValueError("video not in D12 release")
        return "fdrt41vi" + self.run_id
    @property
    def video(self):
        if self.meaningful: raise ValueError("video not in D12 release")
        return self.prefix + "-vi"
    def identity(self, kind):
        if kind not in _IDENTITIES: raise ValueError("unknown staging identity")
        return self.prefix + "-" + _IDENTITIES[kind] + "-id" if self.meaningful else self.prefix + "-" + kind
    def app(self, kind):
        if kind not in _APPS: raise ValueError("unknown staging app")
        return self.prefix + "-" + kind
    def job(self, kind):
        if kind not in _JOBS: raise ValueError("unknown staging job")
        return self.prefix + "-" + kind
    def private_endpoint(self, label):
        if label not in _ENDPOINTS or (self.meaningful and label == "vi"):
            raise ValueError("unknown staging private endpoint")
        return self.prefix + ("-pe-" if self.meaningful else "-") + label
    def stack(self, stage):
        if stage not in _STAGES: raise ValueError("unknown staging stack")
        return self.prefix + "-" + stage

def names_for(run_id: str) -> StagingNames:
    return StagingNames(run_id)
