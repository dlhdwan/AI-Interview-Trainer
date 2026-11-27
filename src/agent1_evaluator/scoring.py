"""Tính điểm thuần của Pha 3 (Blueprint 5.5): không gọi LLM, không I/O, không async.

- `topic_score`: điểm một chủ đề từ rubric và phán quyết đã kiểm chứng.
- `aggregate_scores`: điểm từng nhóm (trung bình các chủ đề được chấm) và điểm tổng theo trọng số;
  nhóm không có chủ đề nào được chấm thì bỏ khỏi mẫu số, trọng số còn lại chuẩn hóa lại.
- `jd_match_map`: bản đồ khớp yêu cầu JD theo điểm các chủ đề phủ yêu cầu đó.
Không làm tròn ở đây; việc định dạng điểm thuộc về frontend.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Final

from src.schemas.public import PublicInterviewPlan, Stage
from src.schemas.report import GroupScore, JdMatchEntry, JdMatchStatus, ScoreGroup
from src.schemas.sealed import TopicJudgement, TopicRubric, TopicScoreResult

STAGE_GROUPS: Final[Mapping[Stage, ScoreGroup]] = {
    "project_deep_dive": "project",
    "skills": "skills_technical",
    "technical": "skills_technical",
    "jd_gap": "jd_gap",
    "scenario": "scenario",
}
GROUP_WEIGHTS: Final[Mapping[ScoreGroup, float]] = {
    "project": 0.30,
    "skills_technical": 0.40,
    "jd_gap": 0.15,
    "scenario": 0.15,
}
SELF_CORRECTED_PENALTY: Final = 0.5
CRITICAL_DEFENDED_CAP: Final = 5.0

_MAX_SCORE: Final = 10.0
_GROUP_ORDER: Final[tuple[ScoreGroup, ...]] = (
    "project",
    "skills_technical",
    "jd_gap",
    "scenario",
)
_SCORE_EPSILON: Final = 1e-9


def _clamp_score(value: float) -> float:
    """Kẹp về [0, 10] để sai số float (ví dụ 10.000000000000002) không làm hỏng báo cáo."""
    return min(_MAX_SCORE, max(0.0, value))


def group_for_stage(stage: Stage) -> ScoreGroup | None:
    """Nhóm chấm của giai đoạn; `None` cho giai đoạn không chấm kỹ thuật (intro_project)."""
    return STAGE_GROUPS.get(stage)


def topic_score(rubric: TopicRubric, judgement: TopicJudgement) -> TopicScoreResult:
    """Điểm một chủ đề: `clamp(tổng điểm key đúng - tổng phạt bẫy, 0, 10)`, rồi chặn nếu cần.

    - Tự sửa đúng sau hỏi vặn: phạt `min(0.5, mức phạt)` và không chặn 5.0 (kể cả bẫy critical).
    - Bẫy critical được bảo vệ sau hỏi vặn: phạt đủ và điểm chủ đề tối đa 5.0.
    - Key hoặc bẫy không có phán quyết coi như chưa đạt, chưa dính.
    """
    if judgement.topic_id != rubric.topic_id:
        raise ValueError("Phán quyết thuộc chủ đề khác với rubric.")
    key_ids = {item.key_id for item in rubric.must_have_keys}
    trap_ids = {item.trap_id for item in rubric.common_misconceptions_traps}
    if any(item.key_id not in key_ids for item in judgement.key_verdicts):
        raise ValueError("Phán quyết trỏ tới key_id không có trong rubric.")
    if any(item.trap_id not in trap_ids for item in judgement.trap_verdicts):
        raise ValueError("Phán quyết trỏ tới trap_id không có trong rubric.")

    matched = {item.key_id for item in judgement.key_verdicts if item.matched}
    traps = {item.trap_id: item for item in judgement.trap_verdicts if item.triggered}

    matched_key_ids = [item.key_id for item in rubric.must_have_keys if item.key_id in matched]
    gained = sum(item.points for item in rubric.must_have_keys if item.key_id in matched)

    lost = 0.0
    triggered_trap_ids: list[str] = []
    capped = False
    for trap in rubric.common_misconceptions_traps:
        verdict = traps.get(trap.trap_id)
        if verdict is None:
            continue
        triggered_trap_ids.append(trap.trap_id)
        if verdict.self_corrected:
            lost += min(SELF_CORRECTED_PENALTY, trap.penalty)
            continue
        lost += trap.penalty
        if verdict.defended_after_probe and trap.critical:
            capped = True

    score = min(_MAX_SCORE, max(0.0, gained - lost))
    if capped:
        score = min(CRITICAL_DEFENDED_CAP, score)
    return TopicScoreResult(
        topic_id=rubric.topic_id,
        score=score,
        gained=gained,
        lost=lost,
        capped_by_critical=capped,
        matched_key_ids=matched_key_ids,
        triggered_trap_ids=triggered_trap_ids,
        provenance=rubric.provenance,
    )


def aggregate_scores(
    topic_scores: Sequence[TopicScoreResult], topic_stages: Mapping[str, Stage]
) -> tuple[float | None, list[GroupScore]]:
    """Điểm tổng và điểm 4 nhóm (theo thứ tự cố định); trọng số nhóm trống chuẩn hóa lại.

    Điểm nhóm là trung bình cộng điểm các chủ đề được chấm trong nhóm. Không nhóm nào được chấm
    thì điểm tổng là `None`. Raise `ValueError` nếu chủ đề trùng, thiếu giai đoạn hoặc thuộc
    giai đoạn không chấm.
    """
    duplicated = [
        tid for tid, count in Counter(s.topic_id for s in topic_scores).items() if count > 1
    ]
    if duplicated:
        raise ValueError("topic_scores có topic_id bị trùng.")
    by_group: dict[ScoreGroup, list[TopicScoreResult]] = {group: [] for group in _GROUP_ORDER}
    for item in topic_scores:
        stage = topic_stages.get(item.topic_id)
        if stage is None:
            raise ValueError("Chủ đề được chấm nhưng thiếu giai đoạn.")
        group = group_for_stage(stage)
        if group is None:
            raise ValueError("Chủ đề thuộc giai đoạn không chấm kỹ thuật.")
        by_group[group].append(item)

    scored_groups = [group for group in _GROUP_ORDER if by_group[group]]
    total_weight = sum(GROUP_WEIGHTS[group] for group in scored_groups)
    group_scores: list[GroupScore] = []
    overall = 0.0
    for group in _GROUP_ORDER:
        items = by_group[group]
        nominal = GROUP_WEIGHTS[group]
        if not items:
            group_scores.append(
                GroupScore(
                    group=group,
                    nominal_weight=nominal,
                    effective_weight=0.0,
                    score=None,
                    topic_ids=[],
                )
            )
            continue
        mean = _clamp_score(sum(item.score for item in items) / len(items))
        effective = nominal / total_weight
        overall += effective * mean
        group_scores.append(
            GroupScore(
                group=group,
                nominal_weight=nominal,
                effective_weight=effective,
                score=mean,
                topic_ids=[item.topic_id for item in items],
            )
        )
    return (_clamp_score(overall) if scored_groups else None), group_scores


def jd_match_map(
    plan: PublicInterviewPlan,
    topic_scores: Sequence[TopicScoreResult],
    *,
    strong_min_score: float,
) -> list[JdMatchEntry]:
    """Mức khớp từng yêu cầu JD, giữ thứ tự `plan.jd_requirements`.

    Có chủ đề phủ đã chấm: điểm = trung bình các chủ đề đó, `strong` nếu `>= strong_min_score`,
    ngược lại `weak`. Không có: `not_asked` nếu hồ sơ có minh chứng, `not_in_profile` nếu không.
    """
    scores = {item.topic_id: item.score for item in topic_scores}
    entries: list[JdMatchEntry] = []
    for requirement in plan.jd_requirements:
        covering = [
            topic.topic_id
            for topic in plan.topics
            if requirement.id in topic.jd_requirement_ids and topic.topic_id in scores
        ]
        status: JdMatchStatus
        score: float | None
        if covering:
            score = sum(scores[tid] for tid in covering) / len(covering)
            status = "strong" if score >= strong_min_score - _SCORE_EPSILON else "weak"
        else:
            score = None
            status = "not_asked" if requirement.evidenced_in_profile else "not_in_profile"
        entries.append(
            JdMatchEntry(
                jd_requirement_id=requirement.id,
                summary=requirement.summary,
                importance=requirement.importance,
                status=status,
                topic_ids=covering,
                score=score,
            )
        )
    return entries
