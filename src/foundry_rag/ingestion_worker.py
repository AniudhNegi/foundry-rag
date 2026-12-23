"""Run a Blob inventory or consume Event Grid references from the blob-ingest queue."""

import argparse
import json
import os
import re

from azure.identity import ManagedIdentityCredential
from azure.servicebus import ServiceBusClient
from azure.storage.blob import BlobServiceClient

from .providers.azure_blob import _ENDPOINT
from .azure_demo import container_apps_token_provider
from .blob_ingress import BlobDiscovery, CosmosIngressStore, enrollments
from .catalog.source_access import CosmosSourceAccess


def blob_service(settings):
    endpoint = settings["FOUNDRY_BLOB_ENDPOINT"]
    if not _ENDPOINT.fullmatch(endpoint):
        raise ValueError("expected Azure Blob resource endpoint")
    return BlobServiceClient(endpoint, ManagedIdentityCredential(client_id=settings["AZURE_CLIENT_ID"]))


def consume(receiver, discovery):
    for message in receiver:
        body = json.loads(b"".join(message.body))
        includes_delete = False
        for event in body if isinstance(body, list) else [body]:
            if event.get("eventType") == "Microsoft.Storage.BlobDeleted":
                includes_delete = True
            else:
                discovery.event(event)
        if includes_delete:
            receiver.dead_letter_message(message, reason="Deletion reconciliation required")
        else:
            receiver.complete_message(message)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inventory", "consume"))
    args = parser.parse_args(argv)
    settings = os.environ
    from .catalog.cosmos_scope import PRIMARY, database_from_settings
    if database_from_settings(settings) != PRIMARY:
        raise ValueError("ordinary queue consumer must not target recovery database")
    access = CosmosSourceAccess(settings["FOUNDRY_COSMOS_ENDPOINT"],
                               container_apps_token_provider(settings, resource="https://cosmos.azure.com"))
    with blob_service(settings) as service:
        process = None
        if settings.get("FOUNDRY_PROCESS_PRIVATE_PDF") == "1":
            from .pdf_ingestion import private_pdf_processor
            process = private_pdf_processor(settings, service, access)
        discovery = BlobDiscovery(service, enrollments(settings["FOUNDRY_INPUT_ENROLLMENTS"]),
                                  CosmosIngressStore(access), settings["FOUNDRY_PIPELINE_VERSION"], process=process)
        if args.operation == "inventory":
            discovery.inventory()
            return
        namespace = settings["FOUNDRY_SERVICEBUS_NAMESPACE"]
        if not re.fullmatch(r"[a-z0-9-]+\.servicebus\.windows\.net", namespace):
            raise ValueError("expected Service Bus namespace")
        with ManagedIdentityCredential(client_id=settings["AZURE_CLIENT_ID"]) as credential:
            with ServiceBusClient(namespace, credential) as bus:
                with bus.get_queue_receiver("blob-ingest") as receiver:
                    consume(receiver, discovery)


if __name__ == "__main__":
    main()
