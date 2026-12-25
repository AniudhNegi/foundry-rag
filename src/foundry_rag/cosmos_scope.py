"""Default Cosmos target or an exact, synthetic-only T43 recovery database."""
import re

from .staging_names import names_for
PRIMARY = "foundry-operations"
_RECOVERY = re.compile(r"foundry-recovery-(c41[a-z0-9]{5,9})")


def database_name(endpoint, database=PRIMARY):
    if database == PRIMARY:
        return database
    match = _RECOVERY.fullmatch(database) if isinstance(database, str) else None
    if match is None or endpoint.rstrip("/") != f"https://{names_for(match[1]).cosmos}.documents.azure.com":
        raise ValueError("recovery database must match isolated combined staging account")
    return database


def access_database(access):
    # Legacy test adapters have no database; all real access objects do.
    return database_name(access.endpoint, getattr(access, "database", PRIMARY))


def database_from_settings(settings):
    database = settings.get("FOUNDRY_COSMOS_DATABASE", PRIMARY)
    endpoint = settings["FOUNDRY_COSMOS_ENDPOINT"]
    database_name(endpoint, database)
    if database == PRIMARY:
        if settings.get("FOUNDRY_T43_RECOVERY_RUN"):
            raise ValueError("recovery settings cannot use the original database")
        return database
    run = _RECOVERY.fullmatch(database)[1]
    names = names_for(run)
    if (settings.get("FOUNDRY_T43_RECOVERY_RUN") != run
            or settings.get("FOUNDRY_SEARCH_INDEX") != f"synthetic-t43-{run}"
            or settings.get("FOUNDRY_SEARCH_ENDPOINT", "").rstrip("/") != f"https://{names.search}.search.windows.net"
            or settings.get("FOUNDRY_BLOB_ENDPOINT", "").rstrip("/") != f"https://{names.storage}.blob.core.windows.net"):
        raise ValueError("recovery database, Search index and Blob account must match")
    return database
