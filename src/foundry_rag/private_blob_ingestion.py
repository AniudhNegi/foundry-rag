"""Publish bounded private Blob versions using the existing immutable source fence."""
from datetime import datetime, timezone
import re

from azure.core import MatchConditions

from .blob_ingress import source_id, ingestion_job_id
from .extractors.chunking import text_chunks
from .contracts import Modality, SourceVersion, digest
from .operations import metric, operation
from .extractors.private_formats import VIDEO, TEXT_MAX, AUDIO_MAX, IMAGE_MAX, VIDEO_MAX, from_name, text_lines

_MAX_CHUNKS = 3000


def _publish_uploaded(job, entry, *, blobs, catalog_for, modality, maximum, process):
    name = job["name"]
    if from_name(name, VIDEO, prefix=entry.prefix) is not modality:
        return "outside_browser_profile"
    source = SourceVersion(entry.tenant, source_id(blobs.account_name, name),
                           job["version"], entry.policy, modality)
    partition = digest("source", entry.tenant, source.source_id)
    epoch = job.get("reconcile_epoch")
    if (job["account"], job["container"], job["tenant"], job["collection"], job["policy"],
            job["source"], job["sourceKey"], job["id"]) != (
            blobs.account_name, "inputs", entry.tenant, entry.collection, entry.policy,
            source.source_id, partition,
            ingestion_job_id(source.tenant_id, source.source_id, source.version, job["pipeline"], epoch)):
        raise ValueError("media job does not match its registered source")
    catalog = catalog_for(source)
    if epoch is not None:
        if type(epoch) is not int or epoch < 1 or not catalog.permits(source, epoch):
            raise ValueError("obsolete reconciled media job")
        catalog.fence_epoch = epoch
    if not catalog.permits(source, epoch):
        raise ValueError("private source is no longer authorized for processing")
    active = catalog.active_source()
    if active is not None:
        if (active.key, active.access_policy_id, active.modality) == (
                source.key, source.access_policy_id, source.modality):
            return "already_published"
        if epoch is None:
            raise ValueError("cannot replace an immutable browser upload")
    etag = job["etag"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", etag):
        raise ValueError("invalid Blob ETag")
    expected = '"' + etag + '"'
    blob = blobs.get_blob_client("inputs", name, version_id=source.version)
    props = blob.get_blob_properties()
    if (props.etag != expected or props.version_id != source.version or type(props.size) is not int
            or not 1 <= props.size <= maximum):
        raise ValueError("Blob version or size does not match the registered job")
    data = blob.download_blob(etag=expected, match_condition=MatchConditions.IfNotModified,
                              length=props.size, offset=0, max_concurrency=1).readall()
    if not isinstance(data, bytes) or len(data) != props.size:
        raise ValueError("private Blob read was incomplete")
    if not catalog.permits(source, epoch):
        raise ValueError("private source authorization changed before extraction")
    process(source, data, catalog)
    committed = catalog.active_source()
    if committed is None or (committed.key, committed.access_policy_id, committed.modality) != (
            source.key, source.access_policy_id, source.modality):
        raise RuntimeError("private Blob publication was not confirmed")
    modified = getattr(props, "last_modified", None)
    if isinstance(modified, datetime) and modified.tzinfo is not None:
        elapsed = int((datetime.now(timezone.utc) - modified).total_seconds() * 1000)
        if 0 <= elapsed <= 10**12:
            metric("freshness", freshness_ms=elapsed)
    return "published"


def publish_uploaded_text(job, entry, *, blobs, catalog_for, publish):
    def process(source, data, catalog):
        with operation("extract", version=source.key):
            lines = text_lines(data)
        with operation("chunk", version=source.key):
            chunks = tuple(text_chunks(source, lines, limit=1200, extractor_version="utf8", chunker_version="lines-v1"))
        if not 1 <= len(chunks) <= _MAX_CHUNKS:
            raise ValueError("text chunk count outside bound")
        publish(source, chunks, catalog)
    return _publish_uploaded(job, entry, blobs=blobs, catalog_for=catalog_for, modality=Modality.TEXT,
                             maximum=TEXT_MAX, process=process)


def publish_uploaded_audio(job, entry, *, blobs, catalog_for, publish):
    return _publish_uploaded(job, entry, blobs=blobs, catalog_for=catalog_for, modality=Modality.AUDIO,
                             maximum=AUDIO_MAX, process=publish)


def publish_uploaded_image(job, entry, *, blobs, catalog_for, publish):
    return _publish_uploaded(job, entry, blobs=blobs, catalog_for=catalog_for, modality=Modality.IMAGE,
                             maximum=IMAGE_MAX, process=publish)


def publish_uploaded_video(job, entry, *, blobs, catalog_for, publish):
    return _publish_uploaded(job, entry, blobs=blobs, catalog_for=catalog_for, modality=Modality.VIDEO,
                             maximum=VIDEO_MAX, process=publish)
