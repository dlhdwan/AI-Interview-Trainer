"""Tách nhu cầu kiểm tra từ hồ sơ ứng viên (Decompose-then-Retrieve), bước đầu của Agent 1.

Đầu vào `CandidateInput` được giả định ĐÃ ẩn PII (việc của task `intake`); module này không
tự ẩn. Một lời gọi LLM (vai `extractor`) tách nhu cầu kèm truy vấn song ngữ, sau đó code hậu
kiểm: loại nhu cầu có bằng chứng bịa, gộp trùng, giới hạn số yêu cầu JD và đánh số lại.
Log chỉ ghi số đếm, model và token; không ghi JD, pitch, skills, CV hay đầu ra LLM.
"""

import logging
import re
import time
import unicodedata
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from rapidfuzz import fuzz

from src.agent1_evaluator.planning_schemas import Need, NeedsExtraction
from src.agent1_evaluator.prompts import build_needs_prompt
from src.core.config import Settings
from src.core.errors import LLMOutputError
from src.ports.llm import LLMClient, LLMUsage
from src.schemas.public import CandidateInput, JdRequirement

logger = logging.getLogger(__name__)

_SOURCE_PREFIX = {"jd": "R", "project": "P", "skill": "S"}
_NUMBER_RE = re.compile(r"\d+")


@dataclass(frozen=True)
class NeedsResult:
    """Kết quả tách nhu cầu đã hậu kiểm."""

    needs: list[Need]  # đã đánh số lại R1.., P1.., S1..
    jd_requirements: list[JdRequirement]  # từ need source="jd", cùng id R*
    dropped_unsupported: int
    merged_duplicates: int
    dropped_over_cap: int
    model_id: str
    usage: LLMUsage


def _normalize(text: str) -> str:
    """NFC, casefold và gộp khoảng trắng để so khớp mờ."""
    folded = unicodedata.normalize("NFC", text).casefold()
    return " ".join(folded.split())


def evidence_supported(evidence: str, source_text: str, *, min_ratio: float) -> bool:
    """Bằng chứng có nằm (gần đúng) trong văn bản nguồn không; so khớp mờ trên bản chuẩn hóa."""
    needle = _normalize(evidence)
    if not needle:
        return False
    haystack = _normalize(source_text)
    # Bằng chứng dài hơn cả văn bản nguồn thì chắc chắn có phần bịa, không để partial_ratio
    # đảo vai (lấy nguồn làm chuỗi cần tìm) cho qua.
    if len(needle) > len(haystack):
        return False
    return fuzz.partial_ratio(needle, haystack) >= min_ratio


def _source_text(candidate: CandidateInput, source: str) -> str:
    """Văn bản nguồn dùng để đối chiếu bằng chứng theo loại nhu cầu."""
    profile = [candidate.project_pitch, *candidate.cv_projects]
    if source == "jd":
        return candidate.jd_text
    if source == "project":
        return "\n".join(profile)
    return "\n".join([*candidate.skills, *profile, candidate.jd_text])


def _is_duplicate(first: Need, second: Need, *, min_ratio: float) -> bool:
    """Hai nhu cầu trùng khi summary gần như giống nhau (bỏ qua thứ tự từ).

    Hai summary khác nhau ở các con số (ví dụ "Kỹ năng 01" và "Kỹ năng 02", "Python 2" và
    "Python 3") không bị coi là trùng dù chỉ khác một ký tự.
    """
    left, right = _normalize(first.summary), _normalize(second.summary)
    if sorted(_NUMBER_RE.findall(left)) != sorted(_NUMBER_RE.findall(right)):
        return False
    return fuzz.token_sort_ratio(left, right) >= min_ratio


def dedupe_needs(needs: Sequence[Need], *, min_ratio: float) -> tuple[list[Need], set[str], int]:
    """Gộp nhu cầu trùng; trả `(needs đã gộp, tập id need JD có minh chứng trong hồ sơ, số bị gộp)`.

    Trùng giữa JD và hồ sơ (project/skill): giữ nhu cầu JD và đánh dấu id đó "có minh chứng trong
    hồ sơ". Trùng cùng nguồn (hoặc hai nguồn hồ sơ với nhau): giữ cái xuất hiện trước.
    """
    kept: list[Need] = []
    evidenced: set[str] = set()
    merged = 0
    for need in needs:
        match = next(
            (i for i, other in enumerate(kept) if _is_duplicate(need, other, min_ratio=min_ratio)),
            None,
        )
        if match is None:
            kept.append(need)
            continue
        merged += 1
        existing = kept[match]
        if need.source == "jd" and existing.source != "jd":
            kept[match] = need
            evidenced.add(need.id)
        elif existing.source == "jd" and need.source != "jd":
            evidenced.add(existing.id)
    return kept, evidenced, merged


def renumber_needs(needs: Sequence[Need]) -> list[Need]:
    """Đánh số lại liền mạch theo nguồn (R1.., P1.., S1..), giữ nguyên thứ tự đầu vào."""
    counters: Counter[str] = Counter()
    result: list[Need] = []
    for need in needs:
        counters[need.source] += 1
        new_id = f"{_SOURCE_PREFIX[need.source]}{counters[need.source]}"
        result.append(need.model_copy(update={"id": new_id}))
    return result


def to_jd_requirements(needs: Sequence[Need], evidenced_ids: set[str]) -> list[JdRequirement]:
    """Chuyển các nhu cầu nguồn JD thành `JdRequirement` (cùng id)."""
    return [
        JdRequirement(
            id=need.id,
            summary=need.summary,
            evidence=need.evidence,
            topic=need.topic,
            difficulty_tier=need.tier,
            importance=need.importance,
            evidenced_in_profile=need.id in evidenced_ids,
        )
        for need in needs
        if need.source == "jd"
    ]


def _cap_jd_needs(needs: Sequence[Need], cap: int) -> tuple[list[Need], int]:
    """Giữ tối đa `cap` nhu cầu JD (ưu tiên `must`, giữ thứ tự gốc); trả `(needs, số bị bỏ)`."""
    jd = [need for need in needs if need.source == "jd"]
    if len(jd) <= cap:
        return list(needs), 0
    must = [need for need in jd if need.importance == "must"][:cap]
    nice = [need for need in jd if need.importance != "must"][: cap - len(must)]
    keep = {id(need) for need in (*must, *nice)}
    kept = [need for need in needs if need.source != "jd" or id(need) in keep]
    return kept, len(jd) - cap


async def extract_needs(
    candidate: CandidateInput, llm: LLMClient, *, settings: Settings
) -> NeedsResult:
    """Tách nhu cầu từ hồ sơ và hậu kiểm; raise `LLMOutputError` nếu không còn nhu cầu JD nào."""
    started = time.perf_counter()
    system, messages = build_needs_prompt(candidate)
    result = await llm.generate_structured(
        role="extractor", system=system, messages=messages, output_type=NeedsExtraction
    )
    # Đánh số lại ngay để id duy nhất, tránh LLM sinh id trùng làm sai việc gộp và đánh dấu.
    raw = renumber_needs(result.parsed.needs)

    supported = [
        need
        for need in raw
        if evidence_supported(
            need.evidence,
            _source_text(candidate, need.source),
            min_ratio=settings.planner_evidence_min_ratio,
        )
    ]
    dropped_unsupported = len(raw) - len(supported)
    deduped, evidenced, merged = dedupe_needs(
        supported, min_ratio=settings.planner_need_dedup_ratio
    )
    capped, dropped_over_cap = _cap_jd_needs(deduped, settings.planner_max_jd_requirements)
    if not any(need.source == "jd" for need in capped):
        raise LLMOutputError("Không còn yêu cầu JD hợp lệ nào sau khi hậu kiểm bằng chứng.")

    final = renumber_needs(capped)
    id_map = {old.id: new.id for old, new in zip(capped, final, strict=True)}
    evidenced_final = {id_map[need_id] for need_id in evidenced if need_id in id_map}

    logger.info(
        "Tách nhu cầu: thô=%d, loại_bịa=%d, gộp=%d, cắt=%d, jd=%d, project=%d, skill=%d",
        len(result.parsed.needs),
        dropped_unsupported,
        merged,
        dropped_over_cap,
        sum(1 for need in final if need.source == "jd"),
        sum(1 for need in final if need.source == "project"),
        sum(1 for need in final if need.source == "skill"),
        extra={
            "call": "needs",
            "model": result.model_id,
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "cached_tokens": result.usage.cached_input_tokens,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        },
    )
    return NeedsResult(
        needs=final,
        jd_requirements=to_jd_requirements(final, evidenced_final),
        dropped_unsupported=dropped_unsupported,
        merged_duplicates=merged,
        dropped_over_cap=dropped_over_cap,
        model_id=result.model_id,
        usage=result.usage,
    )
