"""Bounded Azure management-stage T43 rehearsal; no automatic live entrypoint.

A caller must inject the independently verified cleanup/maintenance checks and
an authenticated command runner. Only exact reviewed combined staging paths
are allowed. This covers real Container Apps revision rollback, not Functions
package upgrade, Cosmos restore, or Search rebuild. No raw Azure payloads or
credential values are returned as evidence.
"""
from datetime import datetime, timezone
import re

from foundry_rag.staging_recovery import RecoveryError, QueueState
from foundry_rag.staging_names import names_for
from t22_deadline import utc
from t40_teardown import same_expiration
from t41_inventory import reviewed


_DIGEST = re.compile(r"sha256:[a-f0-9]{64}")
_SUFFIX = "t43-candidate"


class RevisionStage:
    def __init__(self, manifest, manifest_pin, *, command, cleanup_verified,
                 private_observe, now=lambda: datetime.now(timezone.utc)):
        self.run, stages = reviewed(manifest, manifest_pin)
        if not self.run.run_id.startswith("c41"):
            raise RecoveryError("T43 requires exact combined run inventory")
        self.command, self.cleanup_verified = command, cleanup_verified
        self.private_observe, self.now = private_observe, now
        self.base = (f"/subscriptions/{self.run.subscription}/resourceGroups/"
                     f"{self.run.resource_group}/providers/")
        self.names = names_for(self.run.run_id)
        self.app = self.names.app("api")
        self.function = self.names.function_app
        self.app_id = self.base + "Microsoft.App/containerApps/" + self.app
        self.function_id = self.base + "Microsoft.Web/sites/" + self.function
        self.queue_id = (self.base + "Microsoft.ServiceBus/namespaces/"
                         + self.names.bus + "/queues/blob-ingest")
        resources = {r["id"].casefold() for entries in stages.values() for r in entries}
        if not all(r.casefold() in resources for r in
                   (self.app_id, self.function_id, self.queue_id)):
            raise RecoveryError("required management targets absent from reviewed inventory")
        self.candidate = self.app + "--" + _SUFFIX
        self.actions = []

    def _time(self):
        now = utc(self.now())
        if self.run.phase(now) != "test":
            raise RecoveryError("outside protected test window")

    def _cli(self, *args, write=False):
        self._time()
        if write:
            if self.cleanup_verified(self.run) is not True:
                raise RecoveryError("exact independent teardown unavailable")
            self._isolation()
        argv = ["az", *args, "--subscription", self.run.subscription,
                "--only-show-errors", "--output", "json"]
        result = self.command(argv)
        if write:
            # only operation labels, never dump full CLI arguments/responses
            self.actions.append(" ".join(args[:3]))
        return result

    def _app_cli(self, *args, write=False):
        return self._cli("containerapp", *args, "--name", self.app,
                         "--resource-group", self.run.resource_group, write=write)

    def _scope_resource(self, resource, row):
        tags = row.get("tags", {})
        if (row.get("id", "").casefold() != resource.casefold()
                or tags.get("smokeRun") != self.run.run_id
                or tags.get("purpose") != "foundry-rag-synthetic-t40"
                or not same_expiration(tags.get("expiresUtc"), self.run.expires)):
            raise RecoveryError("resource ownership differs from approved scope")

    def _app(self):
        row = self._app_cli("show")
        self._scope_resource(self.app_id, row)
        props = row["properties"]
        if props["configuration"]["ingress"].get("external") is not False:
            raise RecoveryError("app ingress is not private")
        return props

    def _worker_stopped(self):
        row = self._cli("resource", "show", "--ids", self.function_id,
                        "--api-version", "2024-04-01")
        self._scope_resource(self.function_id, row)
        if row["properties"].get("state") != "Stopped":
            raise RecoveryError("old Functions worker must already be stopped")

    def _isolation(self):
        # A separately authenticated provider observer must verify the write
        # gates and private probe routing, not merely relay client idleness.
        ev = self.private_observe(self.run)
        if (ev.get("run") != self.run.run_id
                or ev.get("fixture_only_read_route") is not True
                or ev.get("producer_writes_blocked") is not True
                or ev.get("replay_dispatch_blocked") is not True
                or type(ev.get("durable_inflight")) is not int
                or ev["durable_inflight"] != 0
                or type(ev.get("worker_generation")) is not int
                or ev["worker_generation"] < 1):
            raise RecoveryError("private maintenance/drain evidence missing")
        return ev

    def _queue(self):
        ev = self._isolation()
        row = self._cli("resource", "show", "--ids", self.queue_id,
                        "--api-version", "2024-01-01")
        if row.get("id", "").casefold() != self.queue_id.casefold():
            raise RecoveryError("queue readback target differs")
        counts = row["properties"]["countDetails"]
        fields = ("activeMessageCount", "scheduledMessageCount", "deadLetterMessageCount")
        if any(type(counts.get(field)) is not int or counts[field] < 0 for field in fields):
            raise RecoveryError("queue counts unavailable")
        # Transfer DLQ/messages must also be empty; do not purge any queue.
        for field in ("transferMessageCount", "transferDeadLetterMessageCount"):
            if type(counts.get(field)) is not int or counts[field] != 0:
                raise RecoveryError("unexpected transfer messages")
        return QueueState(*(counts[field] for field in fields), ev["durable_inflight"])

    def _revision(self, name, digest, index):
        if not isinstance(name, str) or not re.fullmatch(re.escape(self.app) + r"--[a-z0-9-]+", name):
            raise RecoveryError("invalid scoped revision")
        row = self._app_cli("revision", "show", "--revision", name)
        if row.get("id", "").casefold() != (self.app_id + "/revisions/" + name).casefold():
            raise RecoveryError("revision readback target differs")
        p = row["properties"]
        containers = p["template"]["containers"]
        if len(containers) != 1 or containers[0]["name"] != "api":
            raise RecoveryError("unexpected revision containers")
        container = containers[0]
        expected_image = f"{self.names.registry}.azurecr.io/foundry-api@{digest}"
        index_values = [e.get("value") for e in container.get("env", [])
                        if e.get("name") == "FOUNDRY_SEARCH_INDEX"]
        if (container.get("image") != expected_image or index_values != [index]
                or p.get("active") is not True or p.get("healthState") != "Healthy"
                or p.get("provisioningState") != "Provisioned"):
            raise RecoveryError("revision not healthy or immutable image/index differs")
        return p

    def _recovery_env(self, old_revision_props):
        # CLI only receives allowlisted non-secret metadata and the existing
        # named secret reference. No plaintext token or historical ACL settings.
        env = old_revision_props["template"]["containers"][0].get("env", [])
        required = {"FOUNDRY_BLOB_ENDPOINT", "FOUNDRY_COSMOS_ENDPOINT",
                    "FOUNDRY_SEARCH_ENDPOINT", "FOUNDRY_EMBEDDING_DIMENSIONS",
                    "AZURE_CLIENT_ID", "ENTRA_TENANT_ID", "ENTRA_API_CLIENT_ID",
                    "ENTRA_ALLOWED_CLIENT_IDS", "FOUNDRY_OPENAI_ENDPOINT",
                    "FOUNDRY_EMBEDDING_DEPLOYMENT", "FOUNDRY_ANSWER_DEPLOYMENT",
                    "FOUNDRY_EMBEDDING_VERSION", "FOUNDRY_RERANK_ORIGIN"}
        optional = {"FOUNDRY_API_LISTEN", "FOUNDRY_API_PORT", "FOUNDRY_STAGE_OPERATION_LOGS"}
        selected = {}
        for item in env:
            name = item.get("name")
            if name in required | optional:
                value = item.get("value")
                if (name in selected or not isinstance(value, str)
                        or not re.fullmatch(r"[A-Za-z0-9_.,:/-]{1,512}", value)):
                    raise RecoveryError("invalid recovery environment metadata")
                selected[name] = value
            elif name == "FOUNDRY_RERANK_TOKEN":
                if item.get("secretRef") != "reranker-token" or name in selected:
                    raise RecoveryError("unexpected recovery secret reference")
                selected[name] = "secretref:reranker-token"
        if not required <= selected.keys() or "FOUNDRY_RERANK_TOKEN" not in selected:
            raise RecoveryError("recovery environment missing pinned settings")
        selected.update(FOUNDRY_COSMOS_DATABASE="foundry-recovery-" + self.run.run_id,
                        FOUNDRY_T43_RECOVERY_RUN=self.run.run_id,
                        FOUNDRY_SEARCH_INDEX="synthetic-t43-" + self.run.run_id,
                        FOUNDRY_T41_PRIVATE_BLOB_FORMATS="pdf")
        from foundry_rag.cosmos_scope import database_from_settings
        database_from_settings(selected)
        return [f"{key}={value}" for key, value in sorted(selected.items())]

    def _traffic(self, name):
        props = self._app()
        entries = props["configuration"]["ingress"].get("traffic", [])
        # An unpinned latestRevision flag is not a verified rollback target.
        routes = [entry for entry in entries if entry.get("weight", 0) != 0]
        if len(routes) != 1 or routes[0].get("revisionName") != name or routes[0].get("weight") != 100:
            raise RecoveryError("exact revision traffic readback not confirmed")

    def _set_traffic(self, name):
        self._app_cli("ingress", "traffic", "set", "--revision-weight", f"{name}=100", write=True)
        self._traffic(name)

    def rollback(self, *, known_good_revision, known_good_digest, candidate_digest,
                 compatibility_verified, answer_probe, recovery_target_verified=None):
        """Prove one real revision traffic rollback; candidate may be same digest.

        Candidate readiness or ARM eventual-consistency failure stops the stage;
        do not retry an ambiguous revision creation. Operator can read current
        state, then rely on independent cleanup. Never switch mode back to Single
        (which could route to the latest candidate unexpectedly).
        """
        if (compatibility_verified is not True
                or not _DIGEST.fullmatch(known_good_digest)
                or not _DIGEST.fullmatch(candidate_digest)
                or known_good_revision == self.candidate):
            raise RecoveryError("reviewed immutable revisions and compatibility required")
        self._time()
        if self.cleanup_verified(self.run) is not True:
            raise RecoveryError("independent teardown unavailable")
        self._isolation()
        initial_queue = self._queue()
        if not initial_queue.drained():
            raise RecoveryError("queue not drained")
        self._worker_stopped()
        self._app()
        prior = self._revision(known_good_revision, known_good_digest, "synthetic-t22")
        recovery_index = "synthetic-t22"
        env_args = []
        if recovery_target_verified is not None:
            if recovery_target_verified(self.run) is not True:
                raise RecoveryError("isolated recovery target not independently verified")
            env_args = ["--replace-env-vars", *self._recovery_env(prior)]
            recovery_index = "synthetic-t43-" + self.run.run_id
        self._app_cli("revision", "set-mode", "--mode", "multiple", write=True)
        self._set_traffic(known_good_revision)
        candidate_image = f"{self.names.registry}.azurecr.io/foundry-api@{candidate_digest}"
        self._app_cli("revision", "copy", "--from-revision", known_good_revision,
                      "--revision-suffix", _SUFFIX, "--image", candidate_image, *env_args, write=True)
        candidate_props = self._revision(self.candidate, candidate_digest, recovery_index)
        if env_args:
            cfg = {e["name"]:e.get("value") for e in candidate_props["template"]["containers"][0]["env"]}
            from foundry_rag.cosmos_scope import database_from_settings
            if database_from_settings(cfg) != "foundry-recovery-" + self.run.run_id:
                raise RecoveryError("candidate recovery database readback differs")
        self._set_traffic(self.candidate)
        if answer_probe(self.run, self.candidate, recovery_index).valid(recovery_index) is not True:
            raise RecoveryError("candidate answer/citation/access evidence missing")
        self._set_traffic(known_good_revision)
        if answer_probe(self.run, known_good_revision, "synthetic-t22").valid("synthetic-t22") is not True:
            raise RecoveryError("rollback answer/citation/access evidence missing")
        self._worker_stopped()
        if self._queue() != initial_queue:
            raise RecoveryError("queue state changed across rollback")
        self._app_cli("revision", "deactivate", "--revision", self.candidate, write=True)
        self._traffic(known_good_revision)
        self._time()
        return {
            "run": self.run.run_id, "prior_revision": known_good_revision,
            "candidate_revision": self.candidate, "prior_digest": known_good_digest,
            "candidate_digest": candidate_digest, "traffic_rolled_back": True,
            "queue_drained": True, "dead_letter_count": initial_queue.dead_letter,
            "worker_stopped": True, "actions": tuple(self.actions),
            "candidate_index": recovery_index, "recovery_target_routed": bool(env_args),
            "worker_upgrade_proved": False, "logical_restore_proved": False,
            "index_rebuild_proved": False, "staging_validated": False,
        }
