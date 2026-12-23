"""Default-off Git reconciliation assembly for the existing worker."""

import json

from ..providers.azure_blob_writer import AzureBlobWriter
from ..azure_models import FoundryConfig, FoundryModels
from ..providers.azure_search import SearchConfig
from ..azure_search_publication import AzureSearchPublisher
from ..extractors.code_snapshot import load_code_snapshot
from .git_incremental import GitReconciler, connect_source_binding, cosmos_catalog_for
from .github_webhook import _object


class GitSyncRuntime:
    def __init__(self, settings, workflow, identity):
        if settings.get('FOUNDRY_T29_GIT_SYNC') != '1' or settings.get('FOUNDRY_T27_SNAPSHOTS') != '1':
            raise ValueError('incremental Git sync requires enabled snapshots')
        self.dimensions = int(settings.get('FOUNDRY_EMBEDDING_DIMENSIONS', '1536'))
        self.version = settings['FOUNDRY_EMBEDDING_VERSION']
        self.excludes = json.loads(settings.get('FOUNDRY_GIT_EXCLUDES', '[]'))
        self.connections = json.loads(settings['FOUNDRY_GIT_CONNECTIONS'], object_pairs_hook=_object)
        fields = {'installation', 'repository', 'tenant', 'collection', 'policy', 'branch'}
        if (not isinstance(self.connections, list) or not 1 <= len(self.connections) <= 20
                or any(not isinstance(c, dict) or set(c) != fields for c in self.connections)):
            raise ValueError('invalid trusted Git connection inventory')
        self.workflow = workflow

        def token(resource):
            return lambda: identity.get_token(resource + '/.default').token

        self.catalog_for = cosmos_catalog_for(workflow.access)
        self.reconciler = GitReconciler(workflow, self.catalog_for,
                                       stage_binding=lambda pin: connect_source_binding(workflow.access, pin))
        self.writer = AzureSearchPublisher(
            SearchConfig(settings['FOUNDRY_SEARCH_ENDPOINT'], settings['FOUNDRY_SEARCH_INDEX'],
                         self.dimensions, self.version), token('https://search.azure.com'))
        self.models = FoundryModels(FoundryConfig(settings['FOUNDRY_OPENAI_ENDPOINT'],
                                                  settings['FOUNDRY_EMBEDDING_DEPLOYMENT'],
                                                  settings['FOUNDRY_ANSWER_DEPLOYMENT'], self.dimensions),
                                    token('https://ai.azure.com'))
        self.blob = AzureBlobWriter(settings['FOUNDRY_BLOB_ENDPOINT'], 'derived',
                                    token('https://storage.azure.com'))

    def _current(self, pin):
        # Local diff is optional: an earlier snapshot might already have been retired.
        previous = None
        active = self.catalog_for(pin).active_source()
        if active is not None and active.version != pin.commit:
            from dataclasses import replace
            old = replace(pin, commit=active.version)
            if self.workflow.catalog.status(old.key) == (old, 'staged'):
                previous = load_code_snapshot(old.key, workflow=self.workflow, excludes=self.excludes)
        return self.reconciler.apply(pin, blob_writer=self.blob, search_writer=self.writer,
                                     embed=self.models.embed, previous=previous, excludes=self.excludes,
                                     dimensions=self.dimensions, embedding_version=self.version)

    def apply(self, pin):
        for _ in range(3):
            result, detail = self._current(pin)
            if result != 'superseded':
                return result
            pin = detail
        raise RuntimeError('Git head changed repeatedly during reconciliation')

    def inventory(self):
        """Scheduled truth check repairs missed deliveries and force-pushes."""
        failed = False
        for selected in self.connections:
            try:
                self.apply(self.workflow.source.resolve(**selected))
            except Exception:
                failed = True
        if failed:
            raise RuntimeError('One or more Git connections need reconciliation')
