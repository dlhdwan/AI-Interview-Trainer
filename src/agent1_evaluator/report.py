"""Dựng `EvaluationReport` từ kết quả chấm (Pha 3 của Agent 1).

- Điểm, nhóm, bản đồ khớp JD do code tính (`scoring.py`); LLM chỉ viết nhận xét, đánh giá Product
  Thinking (kèm trích dẫn được code kiểm) và các bản viết lại STAR (được code kiểm liêm chính).
- Báo cáo CHỈ chứa văn bản các key ĐÃ ĐẠT và các bẫy ĐÃ DÍNH (sau kiểm chứng); key chưa đạt chỉ
  có số lượng; không có `core_technical_truth`.
- Product Thinking báo cáo riêng, không đi vào công thức điểm.
Log chỉ ghi số đếm; không ghi nội dung báo cáo hay đầu ra LLM.
"""

import asyncio
import re
import unicodedata
from collections.abc import Awaitable, Callable, Sequence
from typing import Final

from pydantic import BaseModel

from src.agent1_evaluator.evaluation_schemas import (
    FeedbackDraft,
    ProductThinkingDraft,
    StarRegenOutput,
    StarRewriteDraft,
    StyleDraft,
)
from src.agent1_evaluator.llm_utils import UsageTally, gather_or_cancel, run_limited
from src.agent1_evaluator.prompts import (
    EVALUATION_PROMPT_KEYS,
    PROMPT_VERSIONS,
    STAR_PLACEHOLDER_EN,
    STAR_PLACEHOLDER_VI,
    build_feedback_prompt,
    build_product_thinking_eval_prompt,
    build_star_regen_prompt,
    build_style_prompt,
)
from src.agent1_evaluator.quotes import is_answered, verify_quote
from src.agent1_evaluator.scoring import group_for_stage
from src.core.config import Settings
from src.ports.llm import LLMClient, LLMMessage, LLMStructuredResult
from src.schemas.public import InterviewTurn, PublicInterviewPlan, Stage, Transcript
from src.schemas.report import (
    EvaluationReport,
    GroupScore,
    JdMatchEntry,
    ProductThinkingCriterionResult,
    ProductThinkingReport,
    ReportVersions,
    StarRewrite,
    StyleReport,
    TopicReport,
    TrapNote,
)
from src.schemas.sealed import SealedRubric, TopicJudgement, TopicScoreResult

DISCLAIMER_VI: Final = (
    "Kết quả này chỉ mang tính huấn luyện và tham khảo, do AI chấm tự động, không đảm bảo "
    "kết quả tuyển dụng thực tế."
)
DISCLAIMER_EN: Final = (
    "These results are for practice and reference only, scored automatically by AI, and do not "
    "guarantee any real hiring outcome."
)

# Chỉ đúng hai chuỗi giữ chỗ đã quy định được bỏ trước khi kiểm liêm chính; mọi đoạn trong ngoặc
# vuông khác vẫn bị kiểm số và tên riêng như văn bản thường.
PLACEHOLDER_PATTERN: Final = re.compile(
    "|".join(re.escape(item) for item in (STAR_PLACEHOLDER_VI, STAR_PLACEHOLDER_EN)),
    re.IGNORECASE,
)
# Giai đoạn mà bằng chứng Product Thinking được phép nằm trong đó.
_PRODUCT_THINKING_STAGES: Final[frozenset[Stage]] = frozenset(
    {"intro_project", "project_deep_dive", "scenario"}
)

_NUMBER_RE: Final = re.compile(r"\d+(?:[.,]\d+)*")
_TOKEN_RE: Final = re.compile(r"[^\W\d_][\w\-.+#]*")
_SENTENCE_END_CHARS: Final = ".!?:\n"
_BULLET_CHARS: Final = "-*•–—"

_FEEDBACK_CALL: Final = "report_feedback"
_PT_CALL: Final = "product_thinking_eval"
_STYLE_CALL: Final = "report_style"
_STAR_REGEN_CALL: Final = "star_regen"


# ----------------------------------------------------------------------------------------
# Kiểm liêm chính bản viết lại STAR
# ----------------------------------------------------------------------------------------


def extract_numbers(text: str) -> set[str]:
    """Các số trong văn bản, chuẩn hóa dấu phẩy thập phân thành dấu chấm."""
    return {match.replace(",", ".") for match in _NUMBER_RE.findall(text)}


def _fold(token: str) -> str:
    return unicodedata.normalize("NFC", token).casefold()


def _tokens(text: str) -> list[tuple[str, int]]:
    """Các token bắt đầu bằng chữ cái (bỏ `.` và `-` ở cuối) kèm vị trí bắt đầu."""
    normalized = unicodedata.normalize("NFC", text)
    return [(m.group().rstrip(".-"), m.start()) for m in _TOKEN_RE.finditer(normalized)]


def _starts_sentence(text: str, start: int) -> bool:
    """Token đứng đầu văn bản, đầu câu, đầu dòng hoặc sau gạch đầu dòng."""
    prefix = unicodedata.normalize("NFC", text)[:start].rstrip(" \t")
    return not prefix or prefix[-1] in _SENTENCE_END_CHARS or prefix[-1] in _BULLET_CHARS


def extract_proper_nouns(text: str) -> set[str]:
    """Tên riêng (thư viện, thuật ngữ viết hoa) trong văn bản, dạng casefold.

    Một token là tên riêng nếu có chữ hoa ngoài vị trí đầu (`PyTorch`, `LoRA`, `RAG`) hoặc chữ
    đầu viết hoa và token không đứng đầu câu. Bỏ qua token một ký tự (đại từ "I").
    """
    nouns: set[str] = set()
    for token, start in _tokens(text):
        if len(token) <= 1 or token.startswith("I'"):
            continue
        inner_upper = any(char.isupper() for char in token[1:])
        mid_sentence_capital = token[0].isupper() and not _starts_sentence(text, start)
        if inner_upper or mid_sentence_capital:
            nouns.add(_fold(token))
    return nouns


def _token_set(text: str) -> set[str]:
    """Mọi token chữ của văn bản dạng casefold (để so khớp theo token, không theo chuỗi con)."""
    return {_fold(token) for token, _ in _tokens(text) if token}


def integrity_violations(rewrite: StarRewriteDraft, source_texts: Sequence[str]) -> list[str]:
    """Số và tên riêng của bản STAR mà câu trả lời gốc không có (sau khi bỏ chỗ giữ chỗ).

    Trả danh sách mô tả vi phạm; chỉ dùng nội bộ (đưa vào prompt sinh lại), không đưa vào log.
    """
    fields = [rewrite.situation, rewrite.task, rewrite.action, rewrite.result]
    cleaned = [PLACEHOLDER_PATTERN.sub(" ", field) for field in fields]
    source_numbers: set[str] = set()
    source_tokens: set[str] = set()
    for source in source_texts:
        source_numbers |= extract_numbers(source)
        source_tokens |= _token_set(source)
    numbers: set[str] = set()
    nouns: set[str] = set()
    for field in cleaned:
        numbers |= extract_numbers(field)
        nouns |= extract_proper_nouns(field)
    violations = [
        f"Số '{item}' không có trong câu trả lời gốc." for item in sorted(numbers - source_numbers)
    ]
    violations.extend(
        f"Tên riêng '{item}' không có trong câu trả lời gốc."
        for item in sorted(nouns - source_tokens)
    )
    return violations


# ----------------------------------------------------------------------------------------
# Báo cáo từng chủ đề và tóm tắt cho prompt
# ----------------------------------------------------------------------------------------


def _folded_with_map(text: str) -> tuple[str, list[int]]:
    """Văn bản NFC, gộp khoảng trắng, casefold từng ký tự; kèm vị trí gốc của từng ký tự đã fold."""
    collapsed = " ".join(unicodedata.normalize("NFC", text).split())
    folded: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(collapsed):
        for piece in char.casefold():
            folded.append(piece)
            origin.append(index)
    return "".join(folded), origin


def _cut_from_answer(item: str, answer: str) -> str | None:
    """Đoạn của `answer` (giữ hoa thường gốc) khớp nguyên văn `item` sau chuẩn hóa, hoặc None."""
    needle = " ".join(unicodedata.normalize("NFC", item).casefold().split())
    if not needle:
        return None
    collapsed = " ".join(unicodedata.normalize("NFC", answer).split())
    folded, origin = _folded_with_map(answer)
    start = folded.find(needle)
    if start < 0:
        return None
    return collapsed[origin[start] : origin[start + len(needle) - 1] + 1]


def _verified_stt_snippets(
    items: Sequence[str], transcript: Transcript, settings: Settings
) -> list[str]:
    """Chỉ giữ đoạn nghi lỗi STT là chuỗi con NGUYÊN VĂN của câu trả lời một lượt đã trả lời.

    So sau chuẩn hóa NFC, casefold, gộp khoảng trắng; không khớp mờ, nên văn bản judge tự viết
    (gợi ý sửa, giải thích, câu có thể chứa nội dung rubric) không lọt vào báo cáo. Giá trị đưa vào
    báo cáo là đoạn cắt từ chính câu trả lời, không phải chuỗi judge viết. Đoạn ngắn hơn
    `evaluator_quote_min_chars` bị bỏ.
    """
    answers = [
        text
        for turn in transcript.turns
        if is_answered(turn)
        for text in (turn.answer_raw, turn.answer_cleaned)
        if text is not None
    ]
    kept: list[str] = []
    for item in items:
        if len(" ".join(unicodedata.normalize("NFC", item).casefold().split())) < (
            settings.evaluator_quote_min_chars
        ):
            continue
        for answer in answers:
            cut = _cut_from_answer(item, answer)
            if cut is not None:
                if cut not in kept:
                    kept.append(cut)
                break
    return kept


def build_topic_reports(
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    judgements: Sequence[TopicJudgement],
    topic_scores: Sequence[TopicScoreResult],
    transcript: Transcript,
    settings: Settings,
) -> list[TopicReport]:
    """Báo cáo từng chủ đề của rubric: đã chấm (kèm key đạt, bẫy dính) hoặc `not_asked`."""
    public_by_id = {topic.topic_id: topic for topic in plan.topics}
    scores = {item.topic_id: item for item in topic_scores}
    judged = {item.topic_id: item for item in judgements}
    reports: list[TopicReport] = []
    for topic_rubric in rubric.topic_rubrics:
        public = public_by_id[topic_rubric.topic_id]
        group = group_for_stage(public.stage)
        if group is None:
            raise ValueError("Chủ đề của rubric thuộc giai đoạn không chấm.")
        result = scores.get(topic_rubric.topic_id)
        common = {
            "topic_id": topic_rubric.topic_id,
            "name": public.name,
            "stage": public.stage,
            "group": group,
            "provenance": topic_rubric.provenance,
        }
        if result is None:
            reports.append(
                TopicReport(
                    **common,
                    status="not_asked",
                    score=None,
                    capped_by_critical=False,
                    matched_keys=[],
                    missed_key_count=0,
                    triggered_traps=[],
                    suspected_stt_errors=[],
                )
            )
            continue
        judgement = judged.get(topic_rubric.topic_id)
        verdicts = {} if judgement is None else {v.trap_id: v for v in judgement.trap_verdicts}
        matched = [k.key for k in topic_rubric.must_have_keys if k.key_id in result.matched_key_ids]
        traps = [
            TrapNote(
                text=trap.trap,
                critical=trap.critical,
                self_corrected=verdicts[trap.trap_id].self_corrected
                if trap.trap_id in verdicts
                else False,
                defended_after_probe=(
                    verdicts[trap.trap_id].defended_after_probe
                    if trap.trap_id in verdicts
                    else False
                ),
            )
            for trap in topic_rubric.common_misconceptions_traps
            if trap.trap_id in result.triggered_trap_ids
        ]
        reports.append(
            TopicReport(
                **common,
                status="scored",
                score=result.score,
                capped_by_critical=result.capped_by_critical,
                matched_keys=matched,
                missed_key_count=len(topic_rubric.must_have_keys) - len(matched),
                triggered_traps=traps,
                suspected_stt_errors=[]
                if judgement is None
                else _verified_stt_snippets(judgement.suspected_stt_errors, transcript, settings),
            )
        )
    return reports


def topic_summary_lines(topic_reports: Sequence[TopicReport]) -> list[str]:
    """Dòng tóm tắt từng chủ đề cho prompt nhận xét; không có nội dung key chưa đạt."""
    lines: list[str] = []
    for report in topic_reports:
        if report.status == "not_asked":
            lines.append(f"{report.topic_id} {report.name}: chưa được hỏi.")
            continue
        score = 0.0 if report.score is None else report.score
        parts = [
            f"{report.topic_id} {report.name}: {score:.1f}/10",
            f"key đạt {len(report.matched_keys)} (" + "; ".join(report.matched_keys) + ")"
            if report.matched_keys
            else "key đạt 0",
            f"key thiếu {report.missed_key_count}",
        ]
        if report.triggered_traps:
            parts.append("bẫy dính: " + "; ".join(trap.text for trap in report.triggered_traps))
        lines.append(", ".join(parts) + ".")
    return lines


# ----------------------------------------------------------------------------------------
# Product Thinking
# ----------------------------------------------------------------------------------------


def verify_product_thinking(
    draft: ProductThinkingDraft,
    criteria: Sequence[str],
    transcript: Transcript,
    *,
    settings: Settings,
) -> tuple[ProductThinkingReport, int]:
    """Kiểm trích dẫn của từng tiêu chí; trả báo cáo và số tiêu chí bị hạ vì trích dẫn sai.

    Bằng chứng phải nằm trong câu trả lời của lượt thuộc `intro_project`, `project_deep_dive`
    hoặc `scenario`. Index ngoài phạm vi bị bỏ, thiếu index thì "chưa thể hiện", trùng index lấy
    mục đầu.
    """
    turns = {turn.turn_id: turn for turn in transcript.turns}
    first_by_index = {}
    for item in draft.assessments:
        if 1 <= item.criterion_index <= len(criteria):
            first_by_index.setdefault(item.criterion_index, item)

    results: list[ProductThinkingCriterionResult] = []
    unverified = 0
    for index, criterion in enumerate(criteria, start=1):
        item = first_by_index.get(index)
        turn = turns.get(item.turn_id) if item is not None and item.turn_id is not None else None
        verified = (
            item is not None
            and item.observed
            and turn is not None
            and turn.stage in _PRODUCT_THINKING_STAGES
            and verify_quote(
                item.evidence_quote,
                turn,
                min_ratio=settings.evaluator_quote_min_ratio,
                min_chars=settings.evaluator_quote_min_chars,
            )
        )
        if item is not None and item.observed and not verified:
            unverified += 1
        results.append(
            ProductThinkingCriterionResult(
                criterion=criterion,
                observed=bool(verified),
                turn_id=item.turn_id if verified and item is not None else None,
                evidence_quote=item.evidence_quote if verified and item is not None else None,
            )
        )
    report = ProductThinkingReport(
        criteria=results,
        observed_count=sum(1 for item in results if item.observed),
        summary=draft.summary,
    )
    return report, unverified


# ----------------------------------------------------------------------------------------
# STAR
# ----------------------------------------------------------------------------------------


def _star_sources(turn: InterviewTurn) -> list[str]:
    return [text for text in (turn.answer_raw, turn.answer_cleaned) if text is not None]


async def _regenerate_star(
    pending: dict[str, tuple[StarRewriteDraft, list[str]]],
    transcript: Transcript,
    llm: LLMClient,
    *,
    tally: UsageTally,
) -> list[StarRewriteDraft]:
    """Một lời gọi sinh lại các bản STAR còn vi phạm; trả các bản mới."""
    system, messages = build_star_regen_prompt(
        transcript, list(pending.values()), transcript.technical_language
    )
    result = await llm.generate_structured(
        role="judge", system=system, messages=messages, output_type=StarRegenOutput
    )
    tally.add(_STAR_REGEN_CALL, result.model_id, result.usage)
    return list(result.parsed.star_rewrites)


async def _finalize_star(
    drafts: Sequence[StarRewriteDraft],
    transcript: Transcript,
    llm: LLMClient,
    *,
    settings: Settings,
    tally: UsageTally,
) -> tuple[list[StarRewrite], dict[str, int]]:
    """Kiểm liêm chính từng bản STAR; bản vi phạm được sinh lại (tối đa theo cấu hình) rồi bỏ."""
    turns = {turn.turn_id: turn for turn in transcript.turns}
    limit = settings.report_star_max_rewrites
    kept: dict[str, StarRewriteDraft] = {}
    pending: dict[str, tuple[StarRewriteDraft, list[str]]] = {}
    counts = {"star_kept": 0, "star_regenerated": 0, "star_dropped": max(0, len(drafts) - limit)}

    for draft in list(drafts)[:limit]:
        turn = turns.get(draft.turn_id)
        if (
            turn is None
            or not is_answered(turn)
            or draft.turn_id in kept
            or draft.turn_id in pending
        ):
            counts["star_dropped"] += 1
            continue
        violations = integrity_violations(draft, _star_sources(turn))
        if violations:
            pending[draft.turn_id] = (draft, violations)
        else:
            kept[draft.turn_id] = draft
            counts["star_kept"] += 1

    for _ in range(settings.report_star_regen_attempts):
        if not pending:
            break
        for new in await _regenerate_star(pending, transcript, llm, tally=tally):
            if new.turn_id not in pending:
                continue
            violations = integrity_violations(new, _star_sources(turns[new.turn_id]))
            if violations:
                pending[new.turn_id] = (new, violations)
            else:
                del pending[new.turn_id]
                kept[new.turn_id] = new
                counts["star_regenerated"] += 1
    counts["star_dropped"] += len(pending)

    order = {draft.turn_id: index for index, draft in enumerate(drafts)}
    rewrites = [
        StarRewrite(**draft.model_dump())
        for draft in sorted(kept.values(), key=lambda item: order[item.turn_id])
    ]
    return rewrites, counts


# ----------------------------------------------------------------------------------------
# Dựng báo cáo
# ----------------------------------------------------------------------------------------


def _call[T: BaseModel](
    llm: LLMClient,
    name: str,
    tally: UsageTally,
    system: str,
    messages: Sequence[LLMMessage],
    output_type: type[T],
) -> Callable[[], Awaitable[LLMStructuredResult[T]]]:
    """Thunk gọi LLM một lần (vai `judge`) và ghi vào bộ đếm."""

    async def run() -> LLMStructuredResult[T]:
        result = await llm.generate_structured(
            role="judge", system=system, messages=messages, output_type=output_type
        )
        tally.add(name, result.model_id, result.usage)
        return result

    return run


async def build_report(
    *,
    plan: PublicInterviewPlan,
    rubric: SealedRubric,
    transcript: Transcript,
    judgements: Sequence[TopicJudgement],
    topic_scores: Sequence[TopicScoreResult],
    overall_score: float | None,
    group_scores: Sequence[GroupScore],
    jd_match: Sequence[JdMatchEntry],
    llm: LLMClient,
    settings: Settings,
    tally: UsageTally,
    bank_version: str | None,
) -> tuple[EvaluationReport, dict[str, int]]:
    """Dựng `EvaluationReport`; trả kèm số đếm (`star_kept`, `star_regenerated`, `star_dropped`,
    `pt_unverified`).

    Ba lời gọi (nhận xét, Product Thinking, văn phong/STAR) chạy song song, sau đó tối đa
    `report_star_regen_attempts` lời gọi sinh lại bản STAR vi phạm.
    """
    language = transcript.technical_language
    topic_reports = build_topic_reports(
        plan, rubric, judgements, topic_scores, transcript, settings
    )
    criteria = rubric.product_thinking.criteria
    pt_turn_ids = [
        turn.turn_id
        for turn in transcript.turns
        if is_answered(turn) and turn.stage in _PRODUCT_THINKING_STAGES
    ]
    star_turn_ids = [turn.turn_id for turn in transcript.turns if is_answered(turn)]

    fb_system, fb_messages = build_feedback_prompt(
        transcript, topic_summary_lines(topic_reports), language
    )
    pt_system, pt_messages = build_product_thinking_eval_prompt(
        transcript, criteria, pt_turn_ids, language
    )
    st_system, st_messages = build_style_prompt(
        transcript, star_turn_ids, settings.report_star_max_rewrites, language
    )
    semaphore = asyncio.Semaphore(settings.evaluator_max_concurrency)
    tasks = [
        asyncio.create_task(
            run_limited(
                semaphore,
                _call(llm, _FEEDBACK_CALL, tally, fb_system, fb_messages, FeedbackDraft),
            )
        ),
        asyncio.create_task(
            run_limited(
                semaphore,
                _call(llm, _PT_CALL, tally, pt_system, pt_messages, ProductThinkingDraft),
            )
        ),
        asyncio.create_task(
            run_limited(
                semaphore, _call(llm, _STYLE_CALL, tally, st_system, st_messages, StyleDraft)
            )
        ),
    ]
    feedback_result, pt_result, style_result = await gather_or_cancel(tasks)

    pt_report, pt_unverified = verify_product_thinking(
        pt_result.parsed, criteria, transcript, settings=settings
    )
    rewrites, star_counts = await _finalize_star(
        style_result.parsed.star_rewrites, transcript, llm, settings=settings, tally=tally
    )
    feedback = feedback_result.parsed
    report = EvaluationReport(
        session_id=transcript.session_id,
        language=language,
        overall_score=overall_score,
        group_scores=list(group_scores),
        topics=topic_reports,
        jd_match=list(jd_match),
        strengths=list(feedback.strengths),
        weaknesses=list(feedback.weaknesses),
        improvement_plan=list(feedback.improvement_plan),
        product_thinking=pt_report,
        style=StyleReport(feedback=list(style_result.parsed.feedback), star_rewrites=rewrites),
        disclaimer=DISCLAIMER_VI if language == "vi" else DISCLAIMER_EN,
        versions=ReportVersions(
            prompts={key: PROMPT_VERSIONS[key] for key in EVALUATION_PROMPT_KEYS},
            models=dict(tally.model_ids),
            bank_version=bank_version or "unknown",
        ),
    )
    return report, {**star_counts, "pt_unverified": pt_unverified}
