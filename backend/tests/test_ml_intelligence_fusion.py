"""
tests/test_ml_intelligence_fusion.py - Unit tests for app.ml.intelligence_fusion.

The invariant under test throughout: a critical alert may never rest on a
single isolated model prediction.
"""

import pytest

from app.ml import intelligence_fusion as fusion


def _ml(is_anomaly=True, score=0.9):
    return {"is_anomaly": is_anomaly, "anomaly_score": score, "contributing_features": [],
            "model_version": "1"}


def test_no_evidence_at_all_is_severity_none():
    result = fusion.fuse(None, {})
    assert result["fused_severity"] == fusion.SEVERITY_NONE
    assert result["corroborating_sources"] == []
    assert "no anomaly evidence" in result["explanation"].lower()


def test_ml_alone_is_capped_at_low_and_flagged_uncorroborated():
    result = fusion.fuse(_ml(score=0.99), {})

    assert result["fused_severity"] == fusion.SEVERITY_LOW
    assert result["ml_only_signal"] is True
    assert result["corroborating_sources"] == [fusion.SOURCE_ML]
    assert "corroborates" in result["explanation"].lower()


def test_extreme_ml_score_alone_still_cannot_reach_high():
    """However confident the model is, confidence is not corroboration."""
    for score in (0.9, 0.99, 1.0):
        result = fusion.fuse(_ml(score=score), {})
        assert result["fused_severity"] == fusion.SEVERITY_LOW


def test_statistical_anomaly_alone_is_low():
    result = fusion.fuse(None, {"anomalous_metrics": ["cpu_percent"]})
    assert result["fused_severity"] == fusion.SEVERITY_LOW
    assert result["ml_only_signal"] is False


def test_ml_plus_statistical_is_medium():
    result = fusion.fuse(_ml(), {"anomalous_metrics": ["cpu_percent"]})
    assert result["fused_severity"] == fusion.SEVERITY_MEDIUM
    assert result["corroboration_count"] == 2


def test_ml_plus_statistical_plus_persistence_is_high():
    result = fusion.fuse(
        _ml(),
        {"anomalous_metrics": ["ram_percent"], "sustained_metrics": ["ram_percent"]},
    )
    assert result["fused_severity"] == fusion.SEVERITY_HIGH
    assert result["corroboration_count"] == 3


def test_all_five_sources_report_high_with_full_corroboration():
    result = fusion.fuse(
        _ml(),
        {
            "anomalous_metrics": ["ram_percent"],
            "sustained_metrics": ["ram_percent"],
            "fired_rule_ids": ["B"],
            "fired_event_ids": [42],
            "attributed_process": "Some App",
        },
    )

    assert result["fused_severity"] == fusion.SEVERITY_HIGH
    assert result["corroboration_count"] == 5
    assert set(result["corroborating_sources"]) == {
        fusion.SOURCE_ML, fusion.SOURCE_STATISTICAL, fusion.SOURCE_PERSISTENCE,
        fusion.SOURCE_DIAGNOSIS_RULE, fusion.SOURCE_ATTRIBUTION,
    }
    assert result["fused_with_event_id"] == 42


def test_statistical_evidence_can_reach_high_without_the_ml_layer():
    """ML being untrained must not suppress the existing Phase 3 diagnosis."""
    result = fusion.fuse(
        None,
        {
            "anomalous_metrics": ["cpu_percent"],
            "sustained_metrics": ["cpu_percent"],
            "fired_rule_ids": ["A"],
        },
    )
    assert result["fused_severity"] == fusion.SEVERITY_HIGH
    assert fusion.SOURCE_ML not in result["corroborating_sources"]


def test_non_anomalous_ml_result_contributes_nothing():
    result = fusion.fuse(_ml(is_anomaly=False, score=0.1), {"anomalous_metrics": ["cpu_percent"]})
    assert fusion.SOURCE_ML not in result["corroborating_sources"]
    assert result["fused_severity"] == fusion.SEVERITY_LOW


def test_explanation_names_each_contributing_source():
    result = fusion.fuse(
        _ml(),
        {
            "anomalous_metrics": ["ram_percent"],
            "sustained_metrics": ["ram_percent"],
            "fired_rule_ids": ["B"],
            "attributed_process": "Some App",
        },
    )
    explanation = result["explanation"].lower()
    assert "ram_percent" in explanation
    assert "sustained" in explanation
    assert "rule b" in explanation
    assert "some app" in explanation


def test_fused_event_id_is_none_without_a_fired_event():
    result = fusion.fuse(_ml(), {"anomalous_metrics": ["cpu_percent"]})
    assert result["fused_with_event_id"] is None


def test_fusion_is_a_pure_function_of_its_inputs():
    context = {"anomalous_metrics": ["cpu_percent"], "sustained_metrics": []}
    first = fusion.fuse(_ml(), context)
    second = fusion.fuse(_ml(), context)
    assert first == second
    # And the caller's dict is not mutated.
    assert context == {"anomalous_metrics": ["cpu_percent"], "sustained_metrics": []}
