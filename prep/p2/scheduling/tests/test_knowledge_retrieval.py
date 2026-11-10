"""Tests for deterministic BM25 knowledge retriever and terminology mapping."""

from prep.p2.scheduling.knowledge_retrieval import (
    DeterministicBM25Retriever,
    DocumentRecord,
    TerminologyCatalog,
    TerminologyMapping,
    compute_retrieval_metrics,
)


def test_retriever_hydraulic_query():
    """Tests standard hydraulic troubleshooting query retrieval."""
    retriever = DeterministicBM25Retriever()
    res = retriever.query("注塑机供油回路液压压力骤降比例阀卡滞", top_k=3)

    assert len(res.top_matches) > 0
    top_doc = res.top_matches[0]
    assert top_doc.doc_id == "DOC-HYD-MAINT-REV3"
    assert top_doc.rank == 1
    assert res.confidence >= 0.70
    assert res.need_human_takeover is False
    assert len(res.matched_terms) >= 1
    assert res.latency_ms >= 0.0


def test_retriever_tolerance_query():
    """Tests geometric tolerance and ISO 1101 standard query retrieval."""
    retriever = DeterministicBM25Retriever()
    res = retriever.query("外径尺寸公差超差与淬火保温时间不足", top_k=3)

    matched_ids = [m.doc_id for m in res.top_matches]
    assert "SOP-HEAT-TREAT-H02" in matched_ids or "STD-ISO-1101-2017" in matched_ids
    assert res.need_human_takeover is False
    assert any(t.term_key == "OUTER_DIAMETER_TOLERANCE" for t in res.matched_terms)


def test_retriever_unknown_query_human_takeover():
    """Tests unknown/out-of-domain query triggering human takeover."""
    retriever = DeterministicBM25Retriever()
    res = retriever.query("量子纠缠通信卫星在低地球轨道的引力红移偏差计算")

    assert res.need_human_takeover is True
    assert res.takeover_reason is not None
    assert "UNKNOWN" in res.takeover_reason or "LOW" in res.takeover_reason or "NO_OFFICIAL" in res.takeover_reason


def test_terminology_catalog_mapping():
    """Tests terminology recognition and alias resolution."""
    cat = TerminologyCatalog()
    terms = cat.map_terms("外圆公差超差导致阀芯卡滞，需检查密封圈破损")

    keys = {t.term_key for t in terms}
    assert "OUTER_DIAMETER_TOLERANCE" in keys
    assert "HYD_VALVE_SPOOL_WEAR" in keys
    assert "HIGH_PRESSURE_SEAL_LEAK" in keys


def test_retrieval_metrics_benchmark():
    """Tests precision@1 and MRR computation over ground-truth pairs."""
    retriever = DeterministicBM25Retriever()
    suite = [
        ("比例伺服阀芯磨损卡滞清洗", "DOC-HYD-MAINT-REV3"),
        ("主油路高压密封圈内泄测试", "DOC-HYD-SEAL-SPECS"),
        ("数控机床主轴温度监控与过热停机", "SOP-CNC-SPINDLE-TEMP"),
        ("热处理淬火二区保温时间奥氏体", "SOP-HEAT-TREAT-H02"),
    ]
    metrics = compute_retrieval_metrics(suite, retriever)

    assert metrics["precision_at_1"] == 1.0
    assert metrics["mean_reciprocal_rank"] == 1.0
    assert metrics["total_queries_evaluated"] == 4.0
    assert metrics.get("metric_scope") == "BUILTIN_SYNTHETIC_CORPUS"
    assert metrics.get("real_corpus_status") == "PENDING_INPUT_NOT_RUN"


def test_human_confirmation_and_builtin_sources_are_not_independent_credentials():
    """Defaults and urn:ferx builtin rows must not impersonate an independent review or license."""
    unconfirmed = TerminologyMapping(
        term_key="SYNTHETIC_TERM",
        standard_code="SYN",
        chinese_name="合成术语",
        english_name="Synthetic Term",
        category="TEST",
        definition="synthetic",
    )
    assert unconfirmed.is_human_confirmed is False

    catalog = TerminologyCatalog()
    for term in catalog.terms.values():
        assert term.is_human_confirmed is False
        assert term.model_dump().get("confirmation_basis") != "INDEPENDENT_REVIEW"

    retriever = DeterministicBM25Retriever()
    for document in retriever.corpus:
        assert isinstance(document, DocumentRecord)
        assert document.source_uri.startswith("urn:ferx:")
        assert document.model_dump().get("license_status") == "PENDING_EXTERNAL_LICENSE"
        assert "LICENSED" not in document.model_dump().get("provenance_status", "SYNTHETIC_BUILTIN_NOT_A_LICENSED_SOURCE")
