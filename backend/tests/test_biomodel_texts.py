"""Texts of the VCell API arrive HTML-escaped and have to be shown as their authors wrote them. Offline."""
import httpx
import pytest

import app.services.vcelldb_service as svc


@pytest.mark.asyncio
async def test_fetch_biomodels_unescapes_all_texts(monkeypatch):
    model = {
        "bmKey": "1",
        "name": "R&amp;D",
        "annot": "cloned from &apos;Tutorial_FRAP&apos; owned by user tutorial",
        "savedDate": 1640147498000,
        "privacy": 0,
        "groupUsers": [],
        "applications": [{"name": "3&apos; end", "key": "2"}],
        "simulations": [{"overrides": [{"expression": "x &lt; 5"}], "scanCount": None}],
    }
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=[model])))
    monkeypatch.setattr(svc, "vcell_client", lambda: client)

    result = await svc.fetch_biomodels(svc.BiomodelRequestParams())

    assert result["data"] == [
        {
            "bmKey": "1",
            "name": "R&D",
            "annot": "cloned from 'Tutorial_FRAP' owned by user tutorial",
            "savedDate": 1640147498000,
            "privacy": 0,
            "groupUsers": [],
            "applications": [{"name": "3' end", "key": "2"}],
            "simulations": [{"overrides": [{"expression": "x < 5"}], "scanCount": None}],
        }
    ]
