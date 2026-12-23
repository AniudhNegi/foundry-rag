"""One guarded synthetic GitHub snapshot reconciliation job; no public webhook."""
import json
import os
import re

from .github.github_snapshot import workflow_from_settings
from .github.git_incremental_runtime import GitSyncRuntime


def run(settings, workflow, runtime):
    """Publish only a browser-reserved, owner-reviewed commit in its exact fixture scope."""
    if (settings.get("FOUNDRY_T41_GIT_JOB") != "1" or settings.get("FOUNDRY_T27_SNAPSHOTS") != "1"
            or settings.get("FOUNDRY_T29_GIT_SYNC") != "1"):
        raise ValueError("T41 Git fixture job is disabled")
    selection, = json.loads(settings["FOUNDRY_GIT_CONNECTIONS"])
    fields = {"installation", "repository", "tenant", "collection", "policy", "branch"}
    if (set(selection) != fields or selection["collection"] != "synthetic-t22"
            or selection["policy"] != "synthetic-t22" or selection["branch"] != "main"):
        raise ValueError("Git job is outside reviewed synthetic collection")
    expected = settings["FOUNDRY_T41_GIT_SHA"]
    job = settings["FOUNDRY_T41_GIT_JOB_ID"]
    if not re.fullmatch(r"[a-f0-9]{40}", expected) or not re.fullmatch(r"[a-f0-9]{64}", job):
        raise ValueError("exact reviewed commit and browser-reserved job required")
    head = workflow.source.resolve(**selection)
    if head.commit != expected or head.key != job:
        raise ValueError("selected Git head or reservation differs from approval")
    saved = workflow.catalog.status(job)
    if not saved or saved[0] != head or saved[1] not in ("queued", "staged"):
        raise ValueError("browser reservation not confirmed")
    # Unlike the normal reconciler, do not follow a superseding branch head
    # during a bounded staging proof. The user must approve the new commit.
    result, _ = runtime._current(head)
    if result == "superseded":
        raise ValueError("Git head changed during the staging proof")
    active = runtime.catalog_for(head).active_source()
    if not active or active.version != expected or active.source_id != head.source_id:
        raise ValueError("exact Git publication not confirmed")
    return {"source": head.source_id, "commit": expected, "result": result}


def main():
    settings = os.environ
    if settings.get("FOUNDRY_T41_GIT_JOB") != "1":
        raise ValueError("T41 Git fixture job is disabled")
    from .github.github_runtime import worker_identity
    with worker_identity(settings["AZURE_CLIENT_ID"]) as identity:
        workflow = workflow_from_settings(settings, identity)
        runtime = GitSyncRuntime(settings, workflow, identity)
        print(json.dumps(run(settings, workflow, runtime)))


if __name__ == "__main__":
    main()
