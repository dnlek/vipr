"""Gemini REST model id normalization (legacy names → supported ids)."""

from orchestrator.providers.gemini import _normalize_gemini_model_id


def test_maps_deprecated_15_flash() -> None:
    assert _normalize_gemini_model_id("gemini-1.5-flash") == "gemini-2.0-flash"


def test_strips_models_prefix() -> None:
    assert _normalize_gemini_model_id("models/gemini-1.5-flash") == "gemini-2.0-flash"


def test_unknown_passthrough() -> None:
    model_id = "gemini-2.5-pro-preview-03-25"
    assert _normalize_gemini_model_id(model_id) == model_id
