import pytest
from pydantic import ValidationError

from app.intelligence.llm_extractor import parse_json_object
from app.intelligence.schemas import CompanyIntelligence, LLMExtraction


def test_valid_payload():
    ex = LLMExtraction.model_validate({"company_name": "Acme", "confidence_score": 0.8,
                                       "leadership": [{"name": "Jane Doe", "role": "CEO"}]})
    assert ex.leadership[0].linkedin_url is None
    assert ex.emails == []


def test_confidence_bounds_enforced():
    with pytest.raises(ValidationError):
        LLMExtraction.model_validate({"confidence_score": 1.7 * 1000})
    with pytest.raises(ValidationError):
        LLMExtraction.model_validate({"confidence_score": -0.2})
    with pytest.raises(ValidationError):
        LLMExtraction.model_validate({})  # score is mandatory


def test_percent_scores_are_normalised():
    assert LLMExtraction.model_validate({"confidence_score": 85}).confidence_score == 0.85
    assert LLMExtraction.model_validate({"confidence_score": "70%"}).confidence_score == 0.7


def test_nullish_strings_become_none_and_scalars_become_lists():
    ex = LLMExtraction.model_validate({
        "company_name": "N/A", "industry": "unknown", "target_audience": "Developers",
        "products_and_services": None, "emails": "unknown", "confidence_score": 0.5,
    })
    assert ex.company_name is None and ex.industry is None
    assert ex.target_audience == ["Developers"]
    assert ex.products_and_services == [] and ex.emails == []


def test_leaders_without_names_are_dropped_not_fatal():
    ex = LLMExtraction.model_validate({"confidence_score": 0.5, "leadership": [
        {"name": "", "role": "CEO"}, {"role": "CTO"}, "garbage", {"name": "Bob Ray", "role": "N/A"}]})
    assert [l.name for l in ex.leadership] == ["Bob Ray"]
    assert ex.leadership[0].role is None


def test_wrong_types_fail_validation():
    with pytest.raises(ValidationError):
        LLMExtraction.model_validate({"confidence_score": 0.5, "leadership": "Jane Doe"})
    with pytest.raises(ValidationError):
        LLMExtraction.model_validate({"confidence_score": "high"})


def test_final_schema_defaults_are_safe():
    r = CompanyIntelligence(domain="a.com")
    assert r.scraping_status == "failed" and r.leadership == [] and r.contact_information.emails == []
    dumped = r.model_dump(mode="json")
    for key in ("company_name", "domain", "company_overview", "industry", "products_and_services",
                "target_audience", "ideal_customer_profile", "contact_information", "leadership",
                "confidence_score", "confidence_explanation", "sources", "scraping_status", "errors"):
        assert key in dumped  # every mandatory field from the assignment is present


def test_parse_json_object_variants():
    assert parse_json_object('{"a": 1}') == {"a": 1}
    assert parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_object('Sure! Here you go: {"a": {"b": 2}} Hope that helps') == {"a": {"b": 2}}
    for bad in ("", "no json here", "[1,2]", '{"a": '):
        with pytest.raises(ValueError):
            parse_json_object(bad)
