"""
Unit tests for get_similar_chunks, the search behind the knowledge base tool.

These run in CI: the embedding call and the Qdrant search are replaced with
fakes, so no network or credentials are involved. Settings still have to
construct at import time, hence the placeholder env defaults below.
"""

import os
from types import SimpleNamespace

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

from app.services import knowledge_base_service
from app.services.knowledge_base_service import get_similar_chunks

HELP_URL = "https://vcell.org/webstart/VCell_Tutorials/VCell_Help/index.html"


def _search_returning(monkeypatch, payload):
    """Make the vector search return a single point carrying this payload."""
    point = SimpleNamespace(score=0.9, payload=payload)
    monkeypatch.setattr(knowledge_base_service, "embed_text", lambda text: [0.0])
    monkeypatch.setattr(
        knowledge_base_service,
        "search_qdrant_points",
        lambda **kwargs: {"status": "success", "message": [point]},
    )


def test_returns_source_url_so_the_assistant_can_cite_it(monkeypatch):
    _search_returning(
        monkeypatch,
        {"file_name": "help.txt", "chunk": "text", "source_url": HELP_URL},
    )

    result = get_similar_chunks(query="How do I run a simulation?")

    assert result["results"][0]["source_url"] == HELP_URL


def test_source_url_is_empty_for_chunks_stored_without_one(monkeypatch):
    # Files uploaded before source_url existed have no such key in Qdrant.
    _search_returning(monkeypatch, {"file_name": "old.txt", "chunk": "text"})

    result = get_similar_chunks(query="anything")

    assert result["results"][0]["source_url"] == ""
