from app.services.publications_service import (
    _raw_publication_to_listing,
    extract_biomodel_links,
)


def test_extract_biomodel_links_deduplicates_bm_keys_preserving_order():
    raw = {
        "pubKey": 102336438,
        "biomodelRefs": [
            {"bmKey": "91133993", "name": "Boras_PKA-Dimer", "ownerName": "bboras"},
            {"bmKey": "91134220", "name": "Boras_PKA-CBD-A", "ownerName": "bboras"},
            {"bmKey": 91134220, "name": "Boras_PKA-CBD-A", "ownerName": "bboras"},
            {"bmKey": "91134339", "name": "Boras_PKA-Unconstrained", "ownerName": "bboras"},
        ],
    }

    links = extract_biomodel_links(raw)

    assert [link["bm_key"] for link in links] == [91133993, 91134220, 91134339]


def test_raw_publication_to_listing_has_unique_biomodels():
    raw = {
        "pubKey": 102336438,
        "title": "Test Publication",
        "authors": ["Author A"],
        "year": 2014,
        "biomodelRefs": [
            {"bmKey": "91134220", "name": "Boras_PKA-CBD-A", "ownerName": "bboras"},
            {"bmKey": "91134220", "name": "Boras_PKA-CBD-A", "ownerName": "bboras"},
        ],
    }

    result = _raw_publication_to_listing(raw)
    assert result is not None
    _, listing = result

    assert [m["bmKey"] for m in listing["biomodels"]] == ["91134220"]