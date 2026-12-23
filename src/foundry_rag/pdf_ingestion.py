"""Process immutable browser PDF uploads through the bounded publication flow."""

from datetime import datetime, timezone
from io import BytesIO
import re

from azure.core import MatchConditions
from pypdf import PdfReader, __version__
from pypdf.errors import PdfReadError

from .cosmos_scope import PRIMARY, access_database, database_from_settings
from .azure_blob_writer import AzureBlobWriter
from .azure_demo import container_apps_token_provider
from .azure_models import FoundryConfig, FoundryModels
from .azure_search import SearchConfig
from .azure_search_publication import AzureSearchPublisher
from .blob_ingress import MAX_PDF_BYTES, source_id, ingestion_job_id
from .chunking import pdf_chunks
from .contracts import Modality, SourceVersion, digest
from .cosmos_publication import CosmosPublicationCatalog
from .document_flow import ingest_document
from .pdf_browser import MAX_EXTRACTED, bounded_blocks
from .pdf_probe import layout_pages
from .operations import metric, operation

_MAX_CHUNKS = 3000


def extract_pdf(raw, source, *, checkpoint_store=None):
    try:
        with operation("extract", version=source.key):
            if not isinstance(raw, bytes) or not raw.startswith(b"%PDF-") or len(raw) > MAX_PDF_BYTES:
                raise ValueError("invalid bounded PDF")
            reader = PdfReader(BytesIO(raw))
            if reader.is_encrypted or not 1 <= len(reader.pages) <= 160:
                raise ValueError("expected an unencrypted PDF with up to 160 pages")

            def pages():
                remaining = MAX_EXTRACTED
                for page, text in layout_pages(reader, 8):
                    remaining -= len(text)
                    if remaining < 0:
                        raise ValueError("PDF text exceeds the supported limit")
                    yield page, text

            page_stream = pages()
            if checkpoint_store is not None:
                from .azure_pdf_checkpoints import checkpointed_pages
                page_stream = checkpointed_pages(reader, checkpoint_store)
            raw_pages = tuple(page_stream)
        chunks = []
        with operation("chunk", version=source.key):
            for chunk in pdf_chunks(source, bounded_blocks(raw_pages), limit=4000,
                                    extractor_version=f"pypdf-{__version__}", chunker_version="private-pdf-v1"):
                if len(chunks) >= _MAX_CHUNKS:
                    raise ValueError("PDF exceeds the supported chunk count")
                chunks.append(chunk)
    except PdfReadError:
        raise ValueError("PDF could not be read") from None
    if not chunks:
        raise ValueError("no extractable PDF text")
    return tuple(chunks)


def publish_uploaded_pdf(job, entry, *, blobs, catalog_for, publish, checkpoints_for=None):
    """Handle only create-only browser uploads; never fetch a URL carried by an event."""
    name = job["name"]
    if not re.fullmatch(re.escape(entry.prefix) + r"[a-f0-9]{32}\.pdf", name):
        return "outside_browser_profile"
    source = SourceVersion(entry.tenant, source_id(blobs.account_name, name),
                           job["version"], entry.policy, Modality.PDF)
    partition = digest("source", entry.tenant, source.source_id)
    if (job["account"], job["container"], job["tenant"], job["collection"],
            job["policy"], job["source"], job["sourceKey"], job["id"]) != (
            blobs.account_name, "inputs", entry.tenant, entry.collection, entry.policy,
            source.source_id, partition, ingestion_job_id(source.tenant_id, source.source_id, source.version, job["pipeline"], job.get("reconcile_epoch"))):
        raise ValueError("PDF job does not match its registered source")
    catalog = catalog_for(source)
    epoch = job.get("reconcile_epoch")
    if epoch is not None:
        if type(epoch) is not int or epoch < 1 or not catalog.permits(source, epoch):
            raise ValueError("obsolete reconciled PDF job")
        catalog.fence_epoch = epoch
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
    properties = blob.get_blob_properties()
    if (properties.etag != expected or properties.version_id != source.version
            or not 1 <= properties.size <= MAX_PDF_BYTES):
        raise ValueError("Blob version or size does not match the PDF job")
    data = blob.download_blob(etag=expected, match_condition=MatchConditions.IfNotModified,
                              length=properties.size, offset=0, max_concurrency=1).readall()
    if len(data) != properties.size:
        raise ValueError("PDF read was incomplete")
    checkpoints = checkpoints_for(source, job) if checkpoints_for is not None else None
    publish(source, extract_pdf(data, source, checkpoint_store=checkpoints), catalog)
    committed = catalog.active_source()
    if committed is None or (committed.key, committed.access_policy_id, committed.modality) != (
            source.key, source.access_policy_id, source.modality):
        raise RuntimeError("PDF publication was not confirmed")
    modified = getattr(properties, "last_modified", None)
    if isinstance(modified, datetime) and modified.tzinfo is not None:
        elapsed = int((datetime.now(timezone.utc) - modified).total_seconds() * 1000)
        if 0 <= elapsed <= 10**12:
            metric("freshness", freshness_ms=elapsed)
    return "published"


def private_pdf_processor(settings, blobs, access, *, token_for=None):
    """Compose an optional worker path; caller must run inside the trusted network."""
    def token(resource):
        if token_for is not None:
            return token_for(resource)
        return container_apps_token_provider(settings, resource=resource)

    dims = int(settings.get("FOUNDRY_EMBEDDING_DIMENSIONS", "1536"))
    config = SearchConfig(settings["FOUNDRY_SEARCH_ENDPOINT"], settings["FOUNDRY_SEARCH_INDEX"],
                          dims, settings["FOUNDRY_EMBEDDING_VERSION"])
    recovery = access_database(access) != PRIMARY
    # Only the isolated, manually gated T43 recovery target polls visibility
    # inline. Ordinary workers retain existing Durable retry behavior.
    if recovery and database_from_settings(settings) != access_database(access):
        raise ValueError("recovery publication scope differs from pinned settings")
    writer = AzureSearchPublisher(config, token("https://search.azure.com"),
                                  visibility_delays=(1, 2, 4, 8, 15) if recovery else ())
    writer.reconciled = settings.get("FOUNDRY_T25_RECONCILE") == "1"
    derived = AzureBlobWriter(settings["FOUNDRY_BLOB_ENDPOINT"], "derived-t43" if recovery else "derived", token("https://storage.azure.com/"))
    models = FoundryModels(FoundryConfig(settings["FOUNDRY_OPENAI_ENDPOINT"],
                                         settings["FOUNDRY_EMBEDDING_DEPLOYMENT"],
                                         settings["FOUNDRY_ANSWER_DEPLOYMENT"], dims),
                           token("https://ai.azure.com"))

    def catalog_for(source):
        return CosmosPublicationCatalog(access.endpoint, source.tenant_id, source.source_id,
                                        access.get_token, request=access.request, database=access_database(access))

    def publish(source, chunks, catalog):
        ingest_document(source, chunks, catalog=catalog, blob_writer=derived, search_writer=writer,
                        embed=models.embed, expected_revision=catalog.revision())

    checkpoints_for = None
    if settings.get("FOUNDRY_CHECKPOINT_PRIVATE_PDF") == "1":
        from .azure_pdf_checkpoints import AzurePdfCheckpointStore, job_scope

        def checkpoints_for(source, job):
            return AzurePdfCheckpointStore(blobs, job_scope(source, job))

    from .private_formats import admitted, from_name, speech_configuration, image_configuration, video_configuration
    private_formats = admitted(settings)

    speech = None
    if "wav" in private_formats:
        from .azure_speech import AzureSpeech
        from .azure_audio_checkpoints import AzureAudioCheckpoints
        from .audio_ingestion import ingest_audio
        endpoint, provider_version, locale = speech_configuration(settings)
        speech = AzureSpeech(endpoint, token("https://cognitiveservices.azure.com"), locale=locale)

        def publish_audio(source, raw, catalog):
            ingest_audio(source, raw, transcribe=speech.transcribe, checkpoints=AzureAudioCheckpoints(blobs),
                         provider_version=provider_version, catalog=catalog, blob_writer=derived,
                         search_writer=writer, embed=models.embed, expected_revision=catalog.revision())

    ocr = None
    if "png" in private_formats:
        from .azure_document_ocr import AzureDocumentOCR
        from .azure_audio_checkpoints import AzureImageCheckpoints
        from .image_ingestion import checkpointed_visual, ingest_image
        endpoint, vision_deployment, vision_version = image_configuration(settings)
        checkpoints = AzureImageCheckpoints(blobs)
        ocr = AzureDocumentOCR(endpoint, token("https://cognitiveservices.azure.com"), checkpoints)

        def publish_image(source, raw, catalog):
            scope = digest(source.key, source.access_policy_id)
            ingest_image(source, raw, ocr=lambda data: ocr.read(data, source_scope=scope),
                         describe=lambda data: checkpointed_visual(source, data,
                             provider=lambda image: models.describe_image(image, deployment=vision_deployment),
                             provider_version=vision_version, checkpoints=checkpoints),
                         ocr_version="prebuilt-read-2024-11-30", visual_version=vision_version,
                         catalog=catalog, blob_writer=derived, search_writer=writer,
                         embed=models.embed, expected_revision=catalog.revision())

    video_indexer = None
    if "mp4" in private_formats:
        from .azure_video_indexer import AzureVideoIndexer, timeline_chunks
        from .azure_audio_checkpoints import AzureVideoCheckpoints
        resource, account, location, video_version = video_configuration(settings)
        video_indexer = AzureVideoIndexer(resource, account, location, token("https://management.azure.com"),
                                          AzureVideoCheckpoints(blobs))

        def publish_video(source, raw, catalog):
            with operation("extract", version=source.key):
                video_id, payload = video_indexer.read(raw, source_scope=digest(source.key, source.access_policy_id))
                chunks = timeline_chunks(source, payload, video_id, video_version)
            if not chunks:
                raise ValueError("video has no bounded timeline evidence")
            publish(source, chunks, catalog)

    def processor(entry, job):
        modality = from_name(job["name"], private_formats, prefix=entry.prefix)
        if modality is Modality.TEXT:
            from .private_blob_ingestion import publish_uploaded_text
            return publish_uploaded_text(job, entry, blobs=blobs, catalog_for=catalog_for, publish=publish)
        if modality is Modality.AUDIO and speech is not None:
            from .private_blob_ingestion import publish_uploaded_audio
            return publish_uploaded_audio(job, entry, blobs=blobs, catalog_for=catalog_for, publish=publish_audio)
        if modality is Modality.IMAGE and ocr is not None:
            from .private_blob_ingestion import publish_uploaded_image
            return publish_uploaded_image(job, entry, blobs=blobs, catalog_for=catalog_for, publish=publish_image)
        if modality is Modality.VIDEO and video_indexer is not None:
            from .private_blob_ingestion import publish_uploaded_video
            return publish_uploaded_video(job, entry, blobs=blobs, catalog_for=catalog_for, publish=publish_video)
        return publish_uploaded_pdf(job, entry, blobs=blobs, catalog_for=catalog_for, publish=publish,
                                    checkpoints_for=checkpoints_for)

    return processor
