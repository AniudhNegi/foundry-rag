from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from unittest import TestCase

import test_cd_private_publish_gate as fixture
from cd_frozen_handoff import handoff


class FrozenHandoffTests(TestCase):
    def setUp(self):
        local = fixture.ProtectedPublisherGateTests()
        local.setUp()
        self.addCleanup(local.doCleanups)
        preset = {key: local.authority[key] for key in (
            "protected_environment", "armed_cleanup_digest", "source_commit", "relay_address",
        )}
        raw = json.dumps(preset)
        self.env = local.env | dict(CD_AUTHORITY=raw, CD_AUTHORITY_SHA=sha256(raw.encode()).hexdigest(),
                                   GITHUB_RUN_ID="32", APPROVAL_ENVIRONMENT_ID="7", SEND_EPOCH="300")
        self.wire = local.wire
        self.pin = sha256(self.wire.read_bytes()).hexdigest()
        self.output = StringIO()
        self.clock = 100

    def execute(self, *, review=None, approval=None, mutate=False):
        def get(endpoint):
            if endpoint.endswith("/approvals"):
                if mutate:
                    self.wire.write_bytes(b"substituted")
                return [dict(state="approved", user={"id": 69972736},
                             environments=[{"name": "t40-private-publish", "id": 7}]) | (approval or {})]
            summary = json.loads(self.output.getvalue().splitlines()[-1])
            run = dict(id=33, display_title=f"CD wire 32 {summary['review_sha256']}",
                       head_sha=self.env["GITHUB_SHA"], head_branch="main", event="workflow_dispatch",
                       status="completed", conclusion="success", run_attempt=1, actor={"login": "github-actions[bot]"})
            return {"workflow_runs": [run | (review or {})]}

        def wait(seconds):
            self.clock += seconds

        with redirect_stdout(self.output):
            return handoff(self.env, get, now=lambda: self.clock, wait=wait)

    def test_independent_review_returns_same_wire_digest(self):
        self.assertEqual(self.execute(), self.pin)

    def test_rejects_wrong_review_expiry_and_mutation(self):
        for review, approval in (
            ({"head_sha": "c" * 40}, None),
            ({"display_title": "unrelated approval"}, None),
            (None, {"environments": [{"id": 8, "name": "t40-private-publish"}]}),
        ):
            self.clock = 100
            with self.assertRaises(ValueError):
                self.execute(review=review, approval=approval)
        self.clock = 100
        with self.assertRaisesRegex(ValueError, "changed"):
            self.execute(mutate=True)

    def test_handoff_and_hash_recheck_precede_live_send(self):
        workflow = (fixture.fixture.root / ".github/workflows/t40-private-publish.yml").read_text()
        review = (fixture.fixture.root / ".github/workflows/cd-wire-review.yml").read_text()
        self.assertLess(workflow.index("scripts/cd_frozen_handoff.py"), workflow.index("uses: azure/login@"))
        self.assertIn('steps.cd_handoff.outputs.wire_sha256', workflow)
        self.assertIn('environment: t40-private-publish', review)
        self.assertNotIn('id-token:', review)
