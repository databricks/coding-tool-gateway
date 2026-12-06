"""Offline checks for the independent managed-provider metadata oracle."""

import pytest

from tests.integration.utils import provider_catalog as catalog


def _page(*ids, has_more=False, last_id=None):
    return {
        "data": [{"id": model_id, "display_name": model_id} for model_id in ids],
        "has_more": has_more,
        "last_id": last_id,
    }


def test_anthropic_provider_page_preserves_ids_and_labels():
    page = catalog.parse_anthropic_provider_page(_page("claude-a", "claude-b"))
    assert page.models == (("claude-a", "claude-a"), ("claude-b", "claude-b"))
    assert page.has_more is False


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"data": [], "has_more": False},
        {"data": [None], "has_more": False},
        {"data": [{"id": ""}], "has_more": False},
        {"data": [{"id": 7}], "has_more": False},
        {"data": [{"id": "a", "display_name": 7}], "has_more": False},
        _page("a", "a"),
        _page("a", has_more="false"),
        _page("a", has_more=True),
        _page("a", has_more=True, last_id=""),
    ],
)
def test_anthropic_provider_page_rejects_invalid_evidence(payload):
    with pytest.raises(AssertionError):
        catalog.parse_anthropic_provider_page(payload)


def test_codex_provider_catalog_selects_only_list_visible_models():
    payload = {
        "models": [
            {"slug": "gpt-a", "visibility": "list"},
            {"slug": "gpt-hidden", "visibility": "hide"},
            {"slug": "gpt-b", "visibility": "list"},
        ]
    }
    assert catalog.parse_codex_provider_catalog(payload) == ("gpt-a", "gpt-b")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"models": []},
        {"models": [None]},
        {"models": [{"slug": "gpt-a"}]},
        {"models": [{"slug": "gpt-a", "visibility": "hide"}]},
        {"models": [{"slug": "", "visibility": "list"}]},
        {"models": [{"slug": 7, "visibility": "list"}]},
        {"models": [{"slug": "gpt-a", "visibility": "list"}] * 2},
    ],
)
def test_codex_provider_catalog_rejects_invalid_evidence(payload):
    with pytest.raises(AssertionError):
        catalog.parse_codex_provider_catalog(payload)
