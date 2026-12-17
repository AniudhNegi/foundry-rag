"""Build an Azure AI Search index definition without making network requests."""

import argparse
import json
import re

PROFILE = "chunk-hnsw-cosine"
ALGORITHM = "chunk-hnsw"


def index_schema(name, dimensions):
    if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,126}[a-z0-9]", name):
        raise ValueError("index name must use lowercase letters, digits and interior hyphens")
    if type(dimensions) is not int or dimensions < 1:
        raise ValueError("pass the exact positive embedding output dimension")

    def field(name, type_="Edm.String", **attributes):
        return {
            "name": name, "type": type_, "searchable": False, "filterable": False,
            "retrievable": True, **attributes,
        }

    fields = [
        field("id", key=True, filterable=True, sortable=True),
        *(field(name, filterable=True) for name in (
            "tenant_id", "source_id", "source_version", "source_key", "access_policy_id",
            "modality", "path", "commit", "embedding_version", "extractor_version",
            "chunker_version", "content_hash",
        )),
        field("title", searchable=True),
        field("text", searchable=True),
        field("identifiers", "Collection(Edm.String)", searchable=True),
        field("locator_json"),
        field("parent_id", filterable=True),
        field("ordinal", "Edm.Int32"),
        field(
            "vector", "Collection(Edm.Single)", searchable=True, dimensions=dimensions,
            vectorSearchProfile=PROFILE,
        ),
    ]
    return {
        "name": name,
        "fields": fields,
        "vectorSearch": {
            "algorithms": [{
                "name": ALGORITHM, "kind": "hnsw", "hnswParameters": {"metric": "cosine"},
            }],
            "profiles": [{"name": PROFILE, "algorithm": ALGORITHM}],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--dimensions", type=int, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(index_schema(args.name, args.dimensions), indent=2))
    except ValueError as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
