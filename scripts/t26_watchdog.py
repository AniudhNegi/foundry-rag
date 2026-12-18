"""Independently enforce the exact live T26 inventory; reuse the tested ARM deletion engine."""

import argparse
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re

from t22_deadline import Run as PdfRun, utc, SUBSCRIPTION, GROUP
from t22_watchdog import GitHubArm, arm, watch, validate, fingerprint


class Run(PdfRun):
    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, *,
            cleanup_after=timedelta(hours=2, minutes=45), expire_after=timedelta(hours=4)):
        base = super().new(run_id, started, watch_id, watch_at,
                           cleanup_after=cleanup_after, expire_after=expire_after)
        return replace(base, stack='fdrt26-' + run_id)

    def verify_stack(self, evidence):
        expected = (f'/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}'
                    f'/providers/Microsoft.Resources/deploymentStacks/{self.stack}')
        tags = evidence.get('tags') or {}
        if (evidence.get('id', '').casefold() != expected.casefold()
                or tags.get('smokeRun') != self.run_id
                or tags.get('purpose') != 'foundry-rag-github-t26'
                or tags.get('expiresUtc') != self.expires):
            raise ValueError('stack is not the pinned T26 run')


class Arm(GitHubArm):
    def __init__(self):
        self.tenant = os.environ['T26_TEARDOWN_TENANT_ID']
        self.client = os.environ['T26_TEARDOWN_CLIENT_ID']
        if any(not re.fullmatch(r'[a-f0-9-]{36}', v) for v in (self.tenant, self.client)):
            raise ValueError('invalid T26 cleanup identity')


def retire_identity(azure):
    identity = (f'/subscriptions/{SUBSCRIPTION}/resourceGroups/{GROUP}'
                '/providers/Microsoft.ManagedIdentity/userAssignedIdentities/foundry-rag-t26-teardown-id')
    azure.call('DELETE', identity, '2023-01-31')
    print('{"phase":"cleanup_identity_delete_requested"}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('arm', 'watch'))
    args = parser.parse_args()
    manifest = json.loads(os.environ['T26_MANIFEST'])
    expected = os.environ['T26_MANIFEST_SHA256']
    validate(manifest, expected, run_type=Run)
    azure = Arm()
    if args.action == 'arm':
        evidence = arm(manifest, expected, azure, datetime.now(timezone.utc), run_type=Run)
        if datetime.now(timezone.utc) >= utc(manifest['run']['started']):
            raise ValueError('arming missed the pinned start')
        Path('teardown-armed.json').write_text(json.dumps(evidence) + '\n')
        print(json.dumps(evidence), flush=True)
    else:
        evidence = json.loads(Path('teardown-armed.json').read_text())
        if evidence['manifest_sha256'] != expected or evidence['runner'] != os.environ['GITHUB_RUN_ID']:
            raise ValueError('wrong independent runner evidence')
        watch(manifest, azure, run_type=Run)
        retire_identity(azure)


if __name__ == '__main__':
    main()
