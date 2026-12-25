"""
Unit tests for listing knowledge base files and reading a file's chunks when
the collection is larger than one Qdrant scroll page.

These run in CI against qdrant-client's in-memory mode, so no server, network
or credentials are involved. Settings still have to construct at import time,
hence the placeholder env defaults below.
"""

import os

import pytest
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

for _name, _value in {
    "FRONTEND_URL": "http://localhost:3000",
    "PROVIDER": "local",
    "AZURE_API_VERSION": "x",
    "AZURE_ENDPOINT": "http://azure.invalid",
    "AZURE_API_KEY": "x",
    "AZURE_DEPLOYMENT_NAME": "x",
    "AZURE_EMBEDDING_DEPLOYMENT_NAME": "x",
    "QDRANT_URL": "http://qdrant.invalid",
    "QDRANT_COLLECTION_NAME": "x",
    "LANGFUSE_SECRET_KEY": "x",
    "LANGFUSE_PUBLIC_KEY": "x",
    "LANGFUSE_HOST": "http://langfuse.invalid",
}.items():
    os.environ.setdefault(_name, _value)

from app.services import knowledge_base_service, qdrant_service

COLLECTION = "kb-test"
CHUNKS_PER_FILE = 600
FILES = ["a.txt", "b.txt", "c.txt"]  # 1,800 chunks: more than one page


@pytest.fixture(autouse=True)
def large_collection(monkeypatch):
    client = QdrantClient(":memory:")
    client.create_collection(
        COLLECTION, vectors_config=VectorParams(size=1, distance=Distance.DOT)
    )
    client.upsert(
        COLLECTION,
        [
            PointStruct(
                id=file_number * CHUNKS_PER_FILE + i,
                vector=[1.0],
                payload={
                    "file_name": file_name,
                    "chunk": f"{file_name} {i}",
                    "chunk_index": i,
                    "total_chunks": CHUNKS_PER_FILE,
                },
            )
            for file_number, file_name in enumerate(FILES)
            for i in range(CHUNKS_PER_FILE)
        ],
    )
    monkeypatch.setattr(qdrant_service, "client", client)


def test_lists_files_beyond_the_first_page():
    result = knowledge_base_service.get_knowledge_base_files(COLLECTION)

    assert result["status"] == "success"
    assert sorted(result["files"]) == FILES


@pytest.mark.parametrize("file_name", FILES)
def test_returns_every_chunk_of_a_file_in_order(file_name):
    result = knowledge_base_service.get_file_chunks(file_name, COLLECTION)

    assert result["status"] == "success"
    assert [c["chunk"] for c in result["chunks"]] == [
        f"{file_name} {i}" for i in range(CHUNKS_PER_FILE)
    ]


def test_reads_a_single_file_larger_than_one_page(monkeypatch):
    monkeypatch.setattr(qdrant_service, "SCROLL_PAGE_SIZE", 250)

    result = knowledge_base_service.get_file_chunks("b.txt", COLLECTION)

    assert len(result["chunks"]) == CHUNKS_PER_FILE
