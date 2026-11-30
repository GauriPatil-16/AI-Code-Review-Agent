"""Isolate native vector indexing from the API process; source travels on stdin."""

import json
import sys

from app.rag.rag_service import index_documents, retrieve


def main():
    payload = json.load(sys.stdin)
    if payload["documents"]:
        index_documents(payload["repository_id"], payload["documents"])
    result = retrieve(payload["repository_id"], payload["query"])
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
