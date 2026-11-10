"""Industrial knowledge retrieval & terminology mapping engine.

Implements requirements from:
- `docs/P2_P3提前开工总控/01-提前任务清单与推进顺序-20261108.md`:
  "资料检索与术语映射、带出处的问答/检索评测、字段与术语映射。
   评测指标选查全率、出处准确率、未知时正确转人工。标准及字段含义保留版本和人工确认。"
- Pure Python deterministic BM25 retriever, exact phrase match boosting,
  provenance tracking (SHA-256 digests, versions, sections), and human takeover triggers.
"""

from __future__ import annotations

import hashlib
import math
import re
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class DocumentRecord(BaseModel):
    doc_id: str
    title: str
    section: str
    source_uri: str
    version: str
    content: str
    doc_hash: str = ""
    tags: list[str] = Field(default_factory=list)
    allowed_purposes: list[str] = Field(default_factory=lambda: ["EVAL", "INTERNAL_REVIEW"])
    provenance_status: str = "SYNTHETIC_BUILTIN_SOURCE_UNVERIFIED"
    license_status: str = "PENDING_EXTERNAL_LICENSE"

    def model_post_init(self, context: Any, /) -> None:
        if not self.doc_hash:
            self.doc_hash = hashlib.sha256(self.content.encode("utf-8")).hexdigest()



class TerminologyMapping(BaseModel):
    term_key: str
    standard_code: str
    chinese_name: str
    english_name: str
    category: str  # e.g., GEOMETRIC_TOLERANCE, HYDRAULIC_DIAGNOSTICS, HEAT_TREATMENT
    definition: str
    allowed_aliases: list[str] = Field(default_factory=list)
    is_human_confirmed: bool = False
    confirmation_basis: str = "UNCONFIRMED"
    version: str = "2026.1"


class MatchedDocument(BaseModel):
    rank: int
    score: float
    doc_id: str
    title: str
    section: str
    version: str
    doc_hash: str
    source_uri: str
    matched_snippet: str


class RetrievalResult(BaseModel):
    query: str
    top_matches: list[MatchedDocument]
    matched_terms: list[TerminologyMapping]
    confidence: float
    need_human_takeover: bool
    takeover_reason: str | None = None
    latency_ms: float = 0.0
    corpus_scope: str = "BUILTIN_SYNTHETIC"
    license_status: str = "PENDING_EXTERNAL_LICENSE"
    queried_at: str = Field(
        default_factory=lambda: datetime.now(UTC).isoformat()
    )


def _tokenize(text: str) -> list[str]:
    """Tokenizes text into words and alphanumeric/chinese character tokens."""
    tokens = re.findall(r"[\w\u4e00-\u9fff]+", text.lower())
    # Sub-tokenize chinese characters if length > 2
    res: list[str] = []
    for tok in tokens:
        res.append(tok)
        if any("\u4e00" <= ch <= "\u9fff" for ch in tok) and len(tok) > 1:
            # Add bigrams for chinese
            for i in range(len(tok) - 1):
                res.append(tok[i : i + 2])
    return res


class TerminologyCatalog:
    """Standard industrial manufacturing and quality terminology catalog."""

    def __init__(self) -> None:
        self.terms: dict[str, TerminologyMapping] = {}
        self._alias_index: dict[str, str] = {}
        self._init_defaults()

    def _init_defaults(self) -> None:
        default_terms = [
            TerminologyMapping(
                term_key="OUTER_DIAMETER_TOLERANCE",
                standard_code="ISO_1101_DIM_TOL",
                chinese_name="外径尺寸公差",
                english_name="Outer Diameter Tolerance",
                category="GEOMETRIC_TOLERANCE",
                definition="回转体外圆柱面尺寸允许的最大与最小变动量，遵循 ISO 1101 / GB/T 1182 标准。",
                allowed_aliases=["外径公差", "外圆公差", "外径超差", "外圆尺寸偏差"],
                is_human_confirmed=True,
            ),
            TerminologyMapping(
                term_key="CIRCULAR_RUNOUT",
                standard_code="ISO_1101_CIRCULAR_RUNOUT",
                chinese_name="圆跳动",
                english_name="Circular Runout",
                category="GEOMETRIC_TOLERANCE",
                definition="被测圆柱截面绕基准轴线无轴向移动回转一周时的最大指示读数差。",
                allowed_aliases=["径向圆跳动", "圆跳动公差", "端面圆跳动"],
                is_human_confirmed=True,
            ),
            TerminologyMapping(
                term_key="HYD_VALVE_SPOOL_WEAR",
                standard_code="ISO_4406_HYD_FAULT_01",
                chinese_name="比例伺服阀芯磨损卡滞",
                english_name="Proportional Servo Valve Spool Wear",
                category="HYDRAULIC_DIAGNOSTICS",
                definition="液压系统供油回路因微颗粒磨损导致主比例伺服阀滑阀阻尼增大卡滞，诱发压力突降。",
                allowed_aliases=[
                    "阀芯卡滞",
                    "伺服阀磨损",
                    "主减压阀卡死",
                    "比例阀磨损",
                    "比例阀卡滞",
                    "压力骤降",
                    "液压压力骤降",
                ],
                is_human_confirmed=True,
            ),
            TerminologyMapping(
                term_key="HIGH_PRESSURE_SEAL_LEAK",
                standard_code="ISO_4406_HYD_FAULT_02",
                chinese_name="主油路高压密封件老化内泄",
                english_name="High Pressure Seal Aging and Internal Leakage",
                category="HYDRAULIC_DIAGNOSTICS",
                definition="高压液压缸或柱塞泵旋转动密封圈老化开裂，引起回油管流量反常增大与系统保压失败。",
                allowed_aliases=["密封圈破损", "密封件老化", "内泄", "高压密封失效"],
                is_human_confirmed=True,
            ),
            TerminologyMapping(
                term_key="AUSTENITE_TRANSFORMATION_INCOMPLETE",
                standard_code="GB_T_7232_HEAT_TREAT_01",
                chinese_name="热处理淬火奥氏体转变不完全",
                english_name="Incomplete Austenite Transformation in Quenching",
                category="HEAT_TREATMENT",
                definition="淬火二区保温时间不足导致残余奥氏体未彻底转化为马氏体，自然时效产生微膨胀偏差。",
                allowed_aliases=["奥氏体残留", "保温时间不足", "淬火硬度不均", "热处理微膨胀"],
                is_human_confirmed=True,
            ),
        ]
        for t in default_terms:
            t.is_human_confirmed = False
            t.confirmation_basis = "BUILTIN_SYNTHETIC_NOT_INDEPENDENTLY_REVIEWED"
            self.register(t)

    def register(self, term: TerminologyMapping) -> None:
        self.terms[term.term_key] = term
        self._alias_index[term.term_key.lower()] = term.term_key
        self._alias_index[term.chinese_name.lower()] = term.term_key
        self._alias_index[term.english_name.lower()] = term.term_key
        for alias in term.allowed_aliases:
            self._alias_index[alias.lower()] = term.term_key

    def map_terms(self, text: str) -> list[TerminologyMapping]:
        """Maps free text to standardized terminology."""
        matched: list[TerminologyMapping] = []
        lower_text = text.lower()
        for alias, key in self._alias_index.items():
            if alias in lower_text:
                term = self.terms[key]
                if term not in matched:
                    matched.append(term)
        return matched


class DeterministicBM25Retriever:
    """Deterministic, pure-Python BM25 knowledge retriever."""

    def __init__(
        self,
        corpus: list[DocumentRecord] | None = None,
        k1: float = 1.5,
        b: float = 0.75,
        min_confidence_threshold: float = 0.25,
    ) -> None:
        self.k1 = k1
        self.b = b
        self.min_confidence_threshold = min_confidence_threshold
        self.catalog = TerminologyCatalog()
        self.corpus: list[DocumentRecord] = []
        self.doc_tokens: list[list[str]] = []
        self.doc_lens: list[int] = []
        self.avg_doc_len: float = 0.0
        self.df: dict[str, int] = {}
        self.idf: dict[str, float] = {}

        if corpus:
            self.build_index(corpus)
        else:
            self.build_index(self._get_default_corpus())

    def _get_default_corpus(self) -> list[DocumentRecord]:
        return [
            DocumentRecord(
                doc_id="DOC-HYD-MAINT-REV3",
                title="注塑机液压动力系统维护规程（第三版）",
                section="第4.2节：比例伺服阀卡滞排查与清洗",
                source_uri="urn:ferx:knowledge:hydraulics:maint-rev3",
                version="V3.2",
                content=(
                    "当注塑机供油回路液压压力出现周期性骤降（低于 12MPa）时，主减压阀或比例伺服阀芯"
                    "可能因液压油微颗粒沉积发生磨损卡滞。标准处理操作：停机泄压并清洗比例阀芯滤网，"
                    "检查伺服阀动作阻尼。警告：严禁在带压状态下拆卸液压管路！"
                ),
                tags=["液压", "比例阀", "压力骤降", "注塑机"],
            ),
            DocumentRecord(
                doc_id="DOC-HYD-SEAL-SPECS",
                title="高压液压回路动静密封件技术规范与老化诊断",
                section="第2.1节：主油路密封圈内泄测试",
                source_uri="urn:ferx:knowledge:hydraulics:seal-specs",
                version="V2.0",
                content=(
                    "高压密封件老化或破损会导致主油路高压油液发生内泄。主要表征为油温异常升高、"
                    "油箱回油管流量反常增大及保压困难。建议定期检查回油管流量并准备更换耐高压氟橡胶密封圈。"
                ),
                tags=["液压", "密封圈", "内泄", "油温升高"],
            ),
            DocumentRecord(
                doc_id="STD-ISO-1101-2017",
                title="产品几何技术规范 (GPS) 几何公差：形状、方向、位置与跳动公差",
                section="第8章：尺寸与跳动公差带综合判定",
                source_uri="urn:ferx:standards:iso:1101-2017",
                version="2017-ISO",
                content=(
                    "外径尺寸公差、圆柱度公差与径向圆跳动公差的判定方法。装配壳体公差超差时，"
                    "应逐道追溯冲压、热处理、机加工前道尺寸。尺寸偏差通常由热应力变形或淬火膨胀导致。"
                ),
                tags=["公差", "ISO1101", "跳动", "尺寸超差"],
            ),
            DocumentRecord(
                doc_id="SOP-HEAT-TREAT-H02",
                title="热处理网带炉连续淬火工艺操作规程",
                section="第3.4节：二区保温时间与残余奥氏体控制",
                source_uri="urn:ferx:sop:heat-treat:h02",
                version="V1.8",
                content=(
                    "热处理二区淬火保温时间必须保证达到工艺规程 60 分钟。若保温时间不足（如实测仅 45 分钟），"
                    "基体残余奥氏体未充分转化，将在后续时效阶段产生微膨胀，诱发外径尺寸公差超差。"
                    "纠正预防措施：立即隔离该批次在制品，校准控温热电偶并锁定定时器。"
                ),
                tags=["热处理", "淬火", "保温时间", "残余奥氏体"],
            ),
            DocumentRecord(
                doc_id="SOP-CNC-SPINDLE-TEMP",
                title="数控机床主轴温度监控与过热停机应急规程",
                section="第1.3节：轴温过热重排产协同",
                source_uri="urn:ferx:sop:cnc:spindle-temp",
                version="V2.1",
                content=(
                    "当数控加工中心主轴温度超过阈值（如 80℃）并发出 WARNING 报警时，应立即申请停机 2 小时进行"
                    "主轴轴承润滑冷却检查。受影响的紧急工单需调用离散排产算法重排至冗余机台，并提交生产调度审批。"
                ),
                tags=["CNC", "主轴温度", "停机重排", "调度审批"],
            ),
        ]

    def build_index(self, corpus: list[DocumentRecord]) -> None:
        self.corpus = corpus
        self.doc_tokens = [_tokenize(doc.content + " " + doc.title + " " + " ".join(doc.tags)) for doc in corpus]
        self.doc_lens = [len(tokens) for tokens in self.doc_tokens]
        self.avg_doc_len = sum(self.doc_lens) / len(self.doc_lens) if self.doc_lens else 1.0

        self.df = {}
        for tokens in self.doc_tokens:
            unique_terms = set(tokens)
            for t in unique_terms:
                self.df[t] = self.df.get(t, 0) + 1

        n_docs = len(self.corpus)
        self.idf = {}
        for t, count in self.df.items():
            # Standard BM25 idf with floor 0.01
            val = math.log((n_docs - count + 0.5) / (count + 0.5) + 1.0)
            self.idf[t] = max(0.01, val)

    def query(self, query_text: str, top_k: int = 3) -> RetrievalResult:
        """Executes deterministic BM25 search with terminology recognition."""
        start_ts = datetime.now(UTC).timestamp()
        q_tokens = _tokenize(query_text)
        matched_terms = self.catalog.map_terms(query_text)

        # Expand query tokens with matched terminology aliases
        expanded_tokens = list(q_tokens)
        for term in matched_terms:
            expanded_tokens.extend(_tokenize(term.chinese_name))
            expanded_tokens.extend(_tokenize(term.english_name))

        doc_scores: list[float] = [0.0] * len(self.corpus)

        for q_tok in expanded_tokens:
            if q_tok not in self.idf:
                continue
            idf_val = self.idf[q_tok]
            for i, tokens in enumerate(self.doc_tokens):
                tf = tokens.count(q_tok)
                if tf == 0:
                    continue
                doc_len = self.doc_lens[i]
                numerator = tf * (self.k1 + 1.0)
                denominator = tf + self.k1 * (1.0 - self.b + self.b * (doc_len / self.avg_doc_len))
                doc_scores[i] += idf_val * (numerator / denominator)

        # Exact phrase boosting
        for i, doc in enumerate(self.corpus):
            if query_text in doc.content or query_text in doc.title:
                doc_scores[i] += 2.5

        # Rank documents
        scored_pairs = sorted(enumerate(doc_scores), key=lambda x: x[1], reverse=True)
        max_score = scored_pairs[0][1] if scored_pairs else 0.0

        top_matches: list[MatchedDocument] = []
        for rank, (idx, score) in enumerate(scored_pairs[:top_k], start=1):
            if score <= 0.0:
                continue
            doc = self.corpus[idx]
            # Extract snippet
            snippet = doc.content[:160] + ("..." if len(doc.content) > 160 else "")
            top_matches.append(
                MatchedDocument(
                    rank=rank,
                    score=round(score, 4),
                    doc_id=doc.doc_id,
                    title=doc.title,
                    section=doc.section,
                    version=doc.version,
                    doc_hash=doc.doc_hash,
                    source_uri=doc.source_uri,
                    matched_snippet=snippet,
                )
            )

        # Confidence calculation normalized to [0, 1]
        confidence = round(min(1.0, max_score / 10.0), 3) if max_score > 0 else 0.0

        need_human_takeover = False
        takeover_reason = None
        if not top_matches or confidence < self.min_confidence_threshold:
            need_human_takeover = True
            takeover_reason = "LOW_RETRIEVAL_CONFIDENCE_UNKNOWN_STANDARD"
        elif len(matched_terms) == 0 and confidence < 0.4:
            need_human_takeover = True
            takeover_reason = "NO_OFFICIAL_TERMINOLOGY_MATCHED"

        latency_ms = round((datetime.now(UTC).timestamp() - start_ts) * 1000, 2)

        return RetrievalResult(
            query=query_text,
            top_matches=top_matches,
            matched_terms=matched_terms,
            confidence=confidence,
            need_human_takeover=need_human_takeover,
            takeover_reason=takeover_reason,
            latency_ms=latency_ms,
        )


def compute_retrieval_metrics(
    eval_suite: list[tuple[str, str]],
    retriever: DeterministicBM25Retriever,
) -> dict[str, float | str]:
    """Computes Top-1 accuracy and MRR on the built-in synthetic corpus.

    These figures belong with the retrieval evidence labels. They do not close the
    separate question of Git provenance or an A/I field contract, and they are not
    a licensed-corpus evaluation.
    """
    top1_correct = 0
    mrr_sum = 0.0

    for query, expected_doc_id in eval_suite:
        res = retriever.query(query, top_k=5)
        matched_ids = [m.doc_id for m in res.top_matches]
        if matched_ids and matched_ids[0] == expected_doc_id:
            top1_correct += 1
        if expected_doc_id in matched_ids:
            rank = matched_ids.index(expected_doc_id) + 1
            mrr_sum += 1.0 / rank

    n = len(eval_suite) if eval_suite else 1
    return {
        "precision_at_1": round(top1_correct / n, 4),
        "mean_reciprocal_rank": round(mrr_sum / n, 4),
        "total_queries_evaluated": float(len(eval_suite)),
        "metric_scope": "BUILTIN_SYNTHETIC_CORPUS",
        "real_corpus_status": "PENDING_INPUT_NOT_RUN",
    }
