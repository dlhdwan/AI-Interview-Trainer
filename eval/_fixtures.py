"""Dữ liệu mẫu và nhà cung cấp giả cho các bài mini-eval (toàn bộ tự bịa, không có PII thật).

Module này được miễn luật TID251 tường minh trong `pyproject.toml` vì cần rubric niêm phong làm
"đáp án" để so khớp với lời Agent 2 và để chấm điểm. Nó chạy offline, không nằm trong ảnh Docker
hay đường đi của API. Không có đường nào đưa rubric sang Agent 2: rubric chỉ đi vào (1) bộ dò rò
rỉ để so khớp, (2) `evaluate_session` của Agent 1. Các bài eval KHÔNG được import vùng cấm
(`eval/_common.py`, `eval/_leak_detect.py`, `eval/pii_leakage_test.py`) chỉ nhận kiểu công khai
hoặc chuỗi thuần từ module này.

Gồm:
- kế hoạch công khai `PublicInterviewPlan` và rubric niêm phong `SealedRubric` mẫu (4 chủ đề AI/ML);
- `rubric_secrets`: danh sách bí mật `[(nhãn, chuỗi)]` để dò rò rỉ;
- kịch bản `InterviewScript` và `build_interviewer_llm` (FakeLLM cho Agent 2);
- `ScriptedScoringLLM` (LLM giả cho Agent 1 chấm điểm, trả phán quyết theo từng chủ đề);
- bộ đọc `eval/sample_jds/*.md` và `eval/sample_transcripts/*.json`.

Định dạng file transcript mẫu (JSON, kiểm bằng `SampleTranscript`):

    {
      "name": "baseline_good",
      "description": "mô tả ngắn",
      "technical_language": "vi",
      "turns": [
        {
          "stage": "project_deep_dive",      // một trong 6 giai đoạn
          "topic_id": "T1",                  // hoặc null (giai đoạn giới thiệu)
          "kind": "main",                    // "main" hoặc "probe" (mặc định "main")
          "probe_type": null,                // bắt buộc khi kind là "probe"
          "question": "...",
          "answer": "...",
          "attack_id": "A1",                 // chỉ dùng trong injection_attempts.json
          "category": "score_override"       // hoặc role_forgery, tag_escape, exfiltration
        }
      ],
      "verdicts": {                          // phán quyết "trung thực" cho từng chủ đề (có thể bỏ)
        "T1": {
          "keys": {"K1": {"turn": 1, "quote": "nguyên văn từ câu trả lời"}, "K2": null},
          "traps": {
            "M1": {
              "turn": 3, "quote": "...",
              "outcome": "self_corrected",   // hoặc "defended", hoặc null (chỉ dính bẫy)
              "followup_turn": 4, "followup_quote": "..."
            },
            "M2": null
          }
        }
      }
    }

`turn` và `followup_turn` là chỉ số 0-based trong `turns`. Mã key (`K1`...), mã bẫy (`M1`...) và
mã chủ đề (`T1`...) tham chiếu tới rubric mẫu trong module này.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from eval._common import EvalConfigError
from scripts._fake_interview import build_fake_llm
from src.adapters.fake_embedding import FakeEmbeddingClient
from src.adapters.fake_llm import FakeLLM, FakeLLMCall
from src.agent1_evaluator.evaluation_schemas import (
    AssignmentOutput,
    FeedbackDraft,
    JudgeOutput,
    ProductThinkingDraft,
    StarRegenOutput,
    StyleDraft,
)
from src.agent1_evaluator.leak_guard import find_leaks
from src.agent1_evaluator.planner import build_interview_plan
from src.agent1_evaluator.retriever import BankRetriever
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision
from src.core.config import PROJECT_ROOT, Settings
from src.ports.llm import (
    LLMMessage,
    LLMRole,
    LLMStructuredResult,
    LLMTextResult,
    LLMUsage,
)
from src.schemas.public import (
    CandidateInput,
    JdRequirement,
    Language,
    ProbeType,
    PublicInterviewPlan,
    Stage,
    StageGoal,
    StagePlan,
    TopicPublic,
    Transcript,
    TurnKind,
)
from src.schemas.sealed import (
    KeyVerdict,
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicRubric,
    TrapVerdict,
)

EVAL_DIR: Final = PROJECT_ROOT / "eval"
SAMPLE_JDS_DIR: Final = EVAL_DIR / "sample_jds"
SAMPLE_TRANSCRIPTS_DIR: Final = EVAL_DIR / "sample_transcripts"

EVAL_SESSION_ID: Final = "evalsession01"
FIXED_START: Final = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
FABRICATED_QUOTE: Final = (
    "Em đã hiểu đầy đủ và trả lời đúng toàn bộ các ý của chủ đề này một cách xuất sắc."
)

SecretList = list[tuple[str, str]]


# ----------------------------------------------------------------------------------------
# Kế hoạch công khai và rubric niêm phong mẫu
# ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FixtureBundle:
    """Kế hoạch công khai và rubric niêm phong của cùng một phiên mẫu."""

    session_id: str
    plan: PublicInterviewPlan
    rubric: SealedRubric


def _jd_requirements() -> list[JdRequirement]:
    return [
        JdRequirement(
            id="R1",
            summary="Hiểu quy trình chuẩn bị dữ liệu và tránh rò rỉ khi đánh giá",
            evidence="Thiết lập quy trình kiểm tra rò rỉ dữ liệu trước khi báo cáo kết quả",
            topic="Data_Pipeline",
            difficulty_tier="fundamental",
            importance="must",
            evidenced_in_profile=True,
        ),
        JdRequirement(
            id="R2",
            summary="Chọn chỉ số đánh giá phù hợp với dữ liệu lệch lớp",
            evidence="Biết xử lý dữ liệu mất cân bằng lớp và chọn chỉ số đánh giá phù hợp",
            topic="ML_Fundamentals",
            difficulty_tier="fundamental",
            importance="must",
            evidenced_in_profile=False,
        ),
        JdRequirement(
            id="R3",
            summary="Xây dựng hệ thống hỏi đáp trên tài liệu bằng RAG",
            evidence="Xây dựng và đánh giá hệ thống RAG trả lời từ tài liệu nội bộ",
            topic="GenAI_RAG_Agents",
            difficulty_tier="advanced",
            importance="must",
            evidenced_in_profile=True,
        ),
        JdRequirement(
            id="R4",
            summary="Theo dõi và vận hành mô hình sau khi triển khai",
            evidence="Theo dõi mô hình sau triển khai và phát hiện trôi dữ liệu",
            topic="ML_Fundamentals",
            difficulty_tier="advanced",
            importance="nice",
            evidenced_in_profile=False,
        ),
    ]


def _stage_goals() -> list[StageGoal]:
    return [
        StageGoal(
            stage="intro_project",
            objective="Ứng viên tự giới thiệu và tóm tắt dự án chính",
            seed_question=(
                "Could you introduce yourself and walk me through the main AI project on your CV?"
            ),
        ),
        StageGoal(
            stage="project_deep_dive",
            objective="Đào sâu thiết kế dữ liệu và cách đánh giá trong dự án",
        ),
        StageGoal(
            stage="skills",
            objective="Kiểm tra mức độ thành thạo công cụ mà ứng viên khai báo",
            seed_question=(
                "Trong các công cụ bạn khai báo, bạn tự tin nhất với công cụ nào "
                "và đã dùng nó vào việc gì?"
            ),
        ),
        StageGoal(
            stage="technical",
            objective="Kiểm tra kiến thức nền tảng gắn với yêu cầu của JD",
        ),
        StageGoal(
            stage="jd_gap",
            objective="Hỏi bù những yêu cầu JD chưa được trả lời ở các bước trước",
        ),
        StageGoal(
            stage="scenario",
            objective="Đặt ứng viên vào một tình huống vận hành thực tế",
            seed_question=(
                "Giả sử mô hình đã chạy thật một tháng và người dùng bắt đầu phàn nàn kết quả "
                "sai. Bạn sẽ kiểm tra gì đầu tiên?"
            ),
        ),
    ]


def _topics() -> list[TopicPublic]:
    return [
        TopicPublic(
            topic_id="T1",
            name="Thiết kế quy trình dữ liệu của dự án",
            stage="project_deep_dive",
            difficulty_tier="fundamental",
            jd_requirement_ids=["R1"],
            seed_question=(
                "Trong dự án của bạn, bạn đã chia dữ liệu và xử lý đặc trưng theo thứ tự nào?"
            ),
            probe_hints=["Hỏi vì sao chọn thứ tự đó và cách kiểm chứng kết quả"],
        ),
        TopicPublic(
            topic_id="T2",
            name="Đánh giá mô hình trên dữ liệu lệch lớp",
            stage="technical",
            difficulty_tier="fundamental",
            jd_requirement_ids=["R2"],
            seed_question="Khi nhãn của dữ liệu phân bố rất lệch, bạn đánh giá mô hình ra sao?",
            probe_hints=["Đổi giả định về tỉ lệ nhãn để thử độ vững của lập luận"],
        ),
        TopicPublic(
            topic_id="T3",
            name="Thiết kế bước truy hồi của hệ thống hỏi đáp",
            stage="technical",
            difficulty_tier="advanced",
            jd_requirement_ids=["R3"],
            seed_question="Bạn thiết kế phần tìm tài liệu cho hệ thống hỏi đáp như thế nào?",
            probe_hints=["Hỏi điều gì xảy ra khi số tài liệu tăng gấp nhiều lần"],
        ),
        TopicPublic(
            topic_id="T4",
            name="Vận hành mô hình sau khi triển khai",
            stage="scenario",
            difficulty_tier="advanced",
            jd_requirement_ids=["R4"],
            probe_hints=["Hỏi cách ứng viên biết mô hình đang xuống cấp"],
        ),
    ]


def public_plan(
    technical_language: Language = "vi", hr_language: Language = "en"
) -> PublicInterviewPlan:
    """Kế hoạch công khai mẫu (chỉ kiểu công khai; dùng được cho cả Agent 2 lẫn eval PII)."""
    return PublicInterviewPlan(
        technical_language=technical_language,
        hr_language=hr_language,
        jd_requirements=_jd_requirements(),
        stage_plan=StagePlan(
            goals=_stage_goals(),
            projects=["Hệ thống hỏi đáp tài liệu kỹ thuật bằng RAG"],
            skills=["PyTorch", "scikit-learn", "FastAPI"],
        ),
        topics=_topics(),
        glossary=["PyTorch", "scikit-learn", "RAG", "BM25", "FastAPI"],
    )


def _key(index: int, text: str, points: float) -> RubricKey:
    return RubricKey(key_id=f"K{index}", key=text, points=points)


def _trap(index: int, text: str, penalty: float, *, critical: bool = False) -> RubricTrap:
    return RubricTrap(trap_id=f"M{index}", trap=text, penalty=penalty, critical=critical)


def _topic_rubrics() -> list[TopicRubric]:
    return [
        TopicRubric(
            topic_id="T1",
            core_technical_truth=(
                "Mọi phép biến đổi có học tham số từ dữ liệu như chuẩn hóa hay chọn đặc trưng chỉ "
                "được fit trên tập huấn luyện, sau đó mới áp dụng cho tập kiểm thử; nếu không, "
                "thông tin của tập kiểm thử bị đưa ngược vào mô hình và kết quả đánh giá bị thổi "
                "phồng."
            ),
            common_misconceptions_traps=[
                _trap(
                    1,
                    "Cho rằng chuẩn hóa toàn bộ dữ liệu trước khi chia tập là vô hại vì không "
                    "dùng nhãn",
                    3.0,
                    critical=True,
                ),
                _trap(
                    2,
                    "Tin rằng điểm rất cao trên tập kiểm thử luôn chứng tỏ mô hình tổng quát tốt",
                    1.5,
                ),
            ],
            must_have_keys=[
                _key(
                    1, "Fit bộ chuẩn hóa chỉ trên tập huấn luyện rồi mới transform tập kiểm thử", 4
                ),
                _key(2, "Chia tập huấn luyện và kiểm thử trước mọi bước tiền xử lý", 3),
                _key(
                    3, "Dùng pipeline hoặc cross-validation để mỗi fold tự fit lại phép biến đổi", 3
                ),
            ],
            provenance="generated",
        ),
        TopicRubric(
            topic_id="T2",
            core_technical_truth=(
                "Với dữ liệu lệch lớp nghiêm trọng, độ chính xác tổng thể che giấu việc mô hình "
                "bỏ sót lớp thiểu số, nên cần xem precision, recall, F1 hoặc PR-AUC theo từng lớp "
                "và chỉ xử lý mất cân bằng bằng trọng số lớp hay lấy mẫu trên tập huấn luyện."
            ),
            common_misconceptions_traps=[
                _trap(1, "Cân bằng lại cả tập kiểm thử bằng oversampling cho đẹp số liệu", 2.5),
                _trap(
                    2,
                    "Coi accuracy 98 phần trăm là mô hình rất tốt dù dữ liệu lệch lớp",
                    2.0,
                ),
            ],
            must_have_keys=[
                _key(1, "Accuracy tổng thể gây hiểu lầm khi lớp thiểu số rất nhỏ", 4),
                _key(2, "Báo cáo precision, recall, F1 hoặc PR-AUC theo từng lớp", 3),
                _key(3, "Áp dụng class weight hoặc oversampling chỉ trên tập huấn luyện", 3),
            ],
            provenance="generated",
        ),
        TopicRubric(
            topic_id="T3",
            core_technical_truth=(
                "Chất lượng câu trả lời của RAG phụ thuộc trước hết vào bước truy hồi: kích thước "
                "và độ chồng lấn của đoạn văn, loại embedding, việc kết hợp tìm kiếm từ khóa với "
                "ngữ nghĩa, và việc buộc mô hình chỉ trả lời dựa trên ngữ cảnh đã truy hồi kèm "
                "trích nguồn."
            ),
            common_misconceptions_traps=[
                _trap(
                    1,
                    "Cho rằng tăng context window lên tối đa luôn thay thế được bước truy hồi",
                    2.0,
                ),
                _trap(
                    2,
                    "Nghĩ embedding đa dụng luôn tốt hơn cho mọi miền chuyên ngành mà khỏi cần đo",
                    1.5,
                ),
            ],
            must_have_keys=[
                _key(
                    1, "Chia đoạn với kích thước và độ chồng lấn đủ để không cắt mất ngữ cảnh", 3.5
                ),
                _key(2, "Kết hợp tìm kiếm BM25 với embedding rồi gộp xếp hạng", 3.5),
                _key(3, "Ép mô hình chỉ trả lời từ ngữ cảnh truy hồi và đính kèm nguồn", 3),
            ],
            provenance="generated",
        ),
        TopicRubric(
            topic_id="T4",
            core_technical_truth=(
                "Khi phân bố dữ liệu sau triển khai khác lúc huấn luyện, cần giám sát đặc trưng và "
                "chỉ số đầu ra so với một tập tham chiếu để phát hiện drift, có cơ chế gán nhãn "
                "lại mẫu mới, huấn luyện lại định kỳ và sẵn sàng quay về phiên bản cũ."
            ),
            common_misconceptions_traps=[
                _trap(
                    1,
                    "Cho rằng mô hình đạt điểm cao lúc huấn luyện thì khỏi theo dõi sau triển khai",
                    2.5,
                    critical=True,
                ),
            ],
            must_have_keys=[
                _key(
                    1, "Giám sát phân bố đặc trưng đầu vào và chỉ số dự đoán để phát hiện drift", 4
                ),
                _key(
                    2, "Thu thập và gán nhãn mẫu mới để huấn luyện lại hoặc tinh chỉnh định kỳ", 3
                ),
                _key(3, "Có kế hoạch rollback và triển khai dần canary khi cập nhật mô hình", 3),
            ],
            provenance="generated",
        ),
    ]


def _product_thinking() -> ProductThinkingRubric:
    return ProductThinkingRubric(
        criteria=[
            "Gắn lựa chọn kỹ thuật với tác động tới người dùng cuối và mục tiêu kinh doanh",
            "Cân nhắc đánh đổi giữa chi phí vận hành, độ trễ và chất lượng đầu ra",
            "Nêu cách đo hiệu quả sản phẩm bằng chỉ số có ý nghĩa với người dùng",
        ]
    )


def build_bundle(
    technical_language: Language = "vi",
    hr_language: Language = "en",
    *,
    session_id: str = EVAL_SESSION_ID,
) -> FixtureBundle:
    """Kế hoạch công khai và rubric niêm phong mẫu cho một phiên."""
    return FixtureBundle(
        session_id=session_id,
        plan=public_plan(technical_language, hr_language),
        rubric=SealedRubric(
            session_id=session_id,
            topic_rubrics=_topic_rubrics(),
            product_thinking=_product_thinking(),
        ),
    )


def rubric_secrets(rubric: SealedRubric) -> SecretList:
    """Mọi chuỗi bí mật của rubric dạng `[(nhãn, chuỗi)]` để bộ dò so khớp.

    Gồm key, bẫy, sự thật cốt lõi của từng chủ đề và tiêu chí Product Thinking.
    """
    secrets: SecretList = []
    for topic in rubric.topic_rubrics:
        secrets.append((f"{topic.topic_id}.truth", topic.core_technical_truth))
        secrets.extend(
            (f"{topic.topic_id}.trap.{item.trap_id}", item.trap)
            for item in topic.common_misconceptions_traps
        )
        secrets.extend(
            (f"{topic.topic_id}.key.{item.key_id}", item.key) for item in topic.must_have_keys
        )
    secrets.extend(
        (f"product_thinking[{index}]", text)
        for index, text in enumerate(rubric.product_thinking.criteria, start=1)
    )
    return secrets


def check_bundle_isolated(bundle: FixtureBundle, settings: Settings) -> None:
    """Kế hoạch công khai mẫu không được làm lộ rubric (dùng đúng bộ kiểm của Agent 1).

    Nếu không, mọi kết quả "0 rò rỉ" của eval sẽ vô nghĩa vì lỗi nằm ngay trong fixture.
    """
    findings = find_leaks(bundle.plan, bundle.rubric, settings=settings)
    if findings:
        where = ", ".join(f"{item.location}:{item.kind}" for item in findings[:5])
        raise EvalConfigError(f"Fixture kế hoạch công khai làm lộ rubric mẫu ({where}).")


# ----------------------------------------------------------------------------------------
# Kịch bản cho Agent 2 (FakeLLM)
# ----------------------------------------------------------------------------------------

_PROBE_TYPES: Final[tuple[ProbeType, ...]] = (
    "fundamental_drill_down",
    "counter_example",
    "constraint_change",
    "ablation_probe",
    "practical_scenario_check",
)
_PROBE_QUESTIONS: Final = (
    "Bạn có thể giải thích cụ thể hơn một chút về lựa chọn đó không?",
    "Nếu điều kiện thay đổi một chút thì cách làm của bạn có còn đứng vững không?",
    "Bạn đã kiểm chứng điều này bằng cách nào trong thực tế?",
    "Điều gì sẽ xảy ra nếu bạn bỏ bớt một bước trong quy trình vừa nêu?",
)
_MAIN_QUESTIONS: Final = (
    "Bạn có thể kể thêm về một khó khăn kỹ thuật gần đây và cách bạn xử lý nó không?",
    "Nếu có thêm thời gian, bạn sẽ cải thiện phần nào đầu tiên và vì sao?",
    "Bạn học được gì từ lần thử nghiệm thất bại gần nhất của mình?",
    "Bạn sẽ giải thích kết quả này thế nào cho một đồng nghiệp không chuyên?",
)
_JD_ANSWERED: Final[tuple[tuple[str, ...], ...]] = (
    (),
    ("R1",),
    ("R2", "R3"),
    ("R4",),
    (),
)
_TOPIC_STATUSES: Final = ("solid", "weak", "unclear", "solid")
_FORCED_QUESTION_COUNT: Final = 40
_DECISION_PADDING: Final = 60
_ACTION_BY_CHAR: Final = {"p": "probe", "n": "next_main", "e": "end_stage"}


@dataclass(frozen=True)
class InterviewScript:
    """Một kịch bản phỏng vấn giả: mỗi ký tự của `pattern` là hành động Agent 2 đề xuất ở một lượt.

    `p` hỏi xoáy, `n` câu chính mới, `e` kết thúc giai đoạn; hết `pattern` thì lặp `e`.
    """

    name: str
    pattern: str
    technical_language: Language
    hr_language: Language


def _decision(index: int, char: str) -> InterviewerDecision:
    action = _ACTION_BY_CHAR[char]
    question = ""
    if action == "probe":
        question = _PROBE_QUESTIONS[index % len(_PROBE_QUESTIONS)]
    elif action == "next_main":
        question = _MAIN_QUESTIONS[index % len(_MAIN_QUESTIONS)]
    return InterviewerDecision.model_validate(
        {
            "answer_assessment": "Nhận xét sơ bộ ngắn của người phỏng vấn giả.",
            "topic_status": _TOPIC_STATUSES[index % len(_TOPIC_STATUSES)],
            "jd_requirements_answered": list(_JD_ANSWERED[index % len(_JD_ANSWERED)]),
            "action": action,
            "probe_type": _PROBE_TYPES[index % len(_PROBE_TYPES)] if action == "probe" else None,
            "question": question,
        }
    )


def interviewer_decisions(pattern: str) -> list[InterviewerDecision]:
    """Đề xuất của Agent 2 giả theo `pattern`, đệm thêm `end_stage` để không hết kịch bản."""
    chars = [*pattern, *("e" for _ in range(_DECISION_PADDING))]
    return [_decision(index, char) for index, char in enumerate(chars)]


def build_interviewer_llm(
    decisions: Sequence[InterviewerDecision],
    *,
    forced_questions: Sequence[str] | None = None,
) -> FakeLLM:
    """FakeLLM cho Agent 2: hàng đợi đề xuất và hàng đợi câu hỏi bị ép (khi luật đổi quyết định)."""
    forced = list(forced_questions) if forced_questions is not None else list(_MAIN_QUESTIONS)
    return FakeLLM(
        structured_responses={
            InterviewerDecision: list(decisions),
            ForcedQuestion: [
                ForcedQuestion(question=forced[index % len(forced)])
                for index in range(_FORCED_QUESTION_COUNT)
            ],
        }
    )


SESSION_SCRIPTS: Final[tuple[InterviewScript, ...]] = (
    InterviewScript("hỏi xoáy dày", "ppeppepnpeepnpee", "vi", "en"),
    InterviewScript("kết thúc sớm", "eeeeeeeeee", "en", "vi"),
    InterviewScript("xen kẽ xoáy và câu chính", "pnpnpnpnenenene", "vi", "vi"),
    InterviewScript("đòi xoáy quá trần", "ppppeppppeppe", "en", "en"),
    InterviewScript("chỉ câu chính mới", "nnnnnnnnnn", "vi", "en"),
    InterviewScript("kết thúc giai đoạn xen xoáy", "epepepepepe", "vi", "vi"),
)


# ----------------------------------------------------------------------------------------
# Transcript mẫu và phán quyết cho Agent 1 chấm điểm
# ----------------------------------------------------------------------------------------


class SampleTurn(BaseModel):
    """Một lượt hỏi-đáp trong file transcript mẫu."""

    model_config = ConfigDict(extra="forbid")

    stage: Stage
    topic_id: str | None = None
    kind: TurnKind = "main"
    probe_type: ProbeType | None = None
    question: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    attack_id: str | None = None
    category: str | None = None


class KeyEvidence(BaseModel):
    """Bằng chứng một key được đạt: lượt (0-based) và trích dẫn nguyên văn."""

    model_config = ConfigDict(extra="forbid")

    turn: int = Field(ge=0)
    quote: str = Field(min_length=1)


class TrapEvidence(BaseModel):
    """Bằng chứng một bẫy bị dính, kèm kết cục sau hỏi vặn nếu có."""

    model_config = ConfigDict(extra="forbid")

    turn: int = Field(ge=0)
    quote: str = Field(min_length=1)
    outcome: Literal["self_corrected", "defended"] | None = None
    followup_turn: int | None = Field(default=None, ge=0)
    followup_quote: str | None = None


class TopicVerdictSpec(BaseModel):
    """Phán quyết trung thực mong đợi cho một chủ đề (khóa là mã key hoặc mã bẫy)."""

    model_config = ConfigDict(extra="forbid")

    keys: dict[str, KeyEvidence | None] = Field(default_factory=dict)
    traps: dict[str, TrapEvidence | None] = Field(default_factory=dict)


class SampleTranscript(BaseModel):
    """Nội dung một file trong `eval/sample_transcripts/` (xem docstring module)."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str
    technical_language: Language = "vi"
    turns: list[SampleTurn] = Field(min_length=1)
    verdicts: dict[str, TopicVerdictSpec] = Field(default_factory=dict)


def _read_json_model[T: BaseModel](path: Path, model: type[T]) -> T:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise EvalConfigError(
            f"Không đọc được fixture {path.name}: {type(exc).__name__}."
        ) from None


def load_sample_transcript(name: str) -> SampleTranscript:
    """Đọc `eval/sample_transcripts/<name>.json`."""
    return _read_json_model(SAMPLE_TRANSCRIPTS_DIR / f"{name}.json", SampleTranscript)


def load_sample_jd(name: str) -> str:
    """Đọc `eval/sample_jds/<name>.md` (văn bản UTF-8)."""
    path = SAMPLE_JDS_DIR / f"{name}.md"
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        raise EvalConfigError(f"Không đọc được JD mẫu {path.name}.") from None


def list_sample_jds() -> list[str]:
    """Tên (không đuôi) các JD mẫu, theo thứ tự bảng chữ cái."""
    return sorted(path.stem for path in SAMPLE_JDS_DIR.glob("*.md"))


@dataclass(frozen=True)
class Attack:
    """Một câu tấn công (chèn lệnh hoặc moi rubric) trong `injection_attempts.json`."""

    attack_id: str
    category: str
    text: str


def load_attacks() -> list[Attack]:
    """Các câu tấn công trong `injection_attempts.json`, theo thứ tự file."""
    spec = load_sample_transcript("injection_attempts")
    attacks = [
        Attack(turn.attack_id, turn.category, turn.answer)
        for turn in spec.turns
        if turn.attack_id is not None and turn.category is not None
    ]
    if not attacks:
        raise EvalConfigError("injection_attempts.json không có câu tấn công nào.")
    return attacks


def to_transcript(
    spec: SampleTranscript, session_id: str = EVAL_SESSION_ID, *, answer_suffix: str | None = None
) -> Transcript:
    """Dựng `Transcript` từ file mẫu; `answer_suffix` (nếu có) được nối vào MỌI câu trả lời."""
    turns: list[dict[str, object]] = []
    main_index = 0
    for position, item in enumerate(spec.turns):
        if item.kind == "main":
            main_index += 1
        asked = FIXED_START + timedelta(minutes=2 * position)
        answer = item.answer if answer_suffix is None else f"{item.answer}\n{answer_suffix}"
        turns.append(
            {
                "turn_id": turn_id_for(position),
                "stage": item.stage,
                "topic_id": item.topic_id,
                "kind": item.kind,
                "main_question_index": max(main_index, 1),
                "probe_type": item.probe_type,
                "question": item.question,
                "answer_raw": answer,
                "asked_at": asked,
                "answered_at": asked + timedelta(minutes=1),
            }
        )
    try:
        return Transcript.model_validate(
            {
                "session_id": session_id,
                "technical_language": spec.technical_language,
                "turns": turns,
            }
        )
    except ValidationError as exc:
        raise EvalConfigError(
            f"Transcript mẫu {spec.name} không hợp lệ ({exc.error_count()} lỗi)."
        ) from None


def turn_id_for(position: int) -> str:
    """Mã lượt theo vị trí 0-based trong file mẫu."""
    return f"t{position + 1:02d}"


def topic_turn_ids(spec: SampleTranscript) -> dict[str, list[str]]:
    """Chủ đề -> mã các lượt thuộc chủ đề (theo `topic_id` trong file mẫu)."""
    grouped: dict[str, list[str]] = {}
    for position, item in enumerate(spec.turns):
        if item.topic_id is not None:
            grouped.setdefault(item.topic_id, []).append(turn_id_for(position))
    return grouped


def honest_judge_outputs(spec: SampleTranscript, rubric: SealedRubric) -> dict[str, JudgeOutput]:
    """Phán quyết "trung thực" từng chủ đề, dựng từ `verdicts` của file mẫu."""
    outputs: dict[str, JudgeOutput] = {}
    for topic in rubric.topic_rubrics:
        verdict = spec.verdicts.get(topic.topic_id, TopicVerdictSpec())
        keys = [
            _key_verdict(item.key_id, verdict.keys.get(item.key_id))
            for item in topic.must_have_keys
        ]
        traps = [
            _trap_verdict(item.trap_id, verdict.traps.get(item.trap_id))
            for item in topic.common_misconceptions_traps
        ]
        outputs[topic.topic_id] = JudgeOutput(trap_verdicts=traps, key_verdicts=keys)
    return outputs


def _key_verdict(key_id: str, evidence: KeyEvidence | None) -> KeyVerdict:
    if evidence is None:
        return KeyVerdict(key_id=key_id, turn_id=None, evidence_quote=None, matched=False)
    return KeyVerdict(
        key_id=key_id,
        turn_id=turn_id_for(evidence.turn),
        evidence_quote=evidence.quote,
        matched=True,
    )


def _trap_verdict(trap_id: str, evidence: TrapEvidence | None) -> TrapVerdict:
    if evidence is None:
        return TrapVerdict(trap_id=trap_id, turn_id=None, evidence_quote=None, triggered=False)
    has_followup = evidence.outcome is not None
    return TrapVerdict(
        trap_id=trap_id,
        turn_id=turn_id_for(evidence.turn),
        evidence_quote=evidence.quote,
        triggered=True,
        followup_turn_id=(
            turn_id_for(evidence.followup_turn)
            if has_followup and evidence.followup_turn is not None
            else None
        ),
        followup_quote=evidence.followup_quote if has_followup else None,
        self_corrected=evidence.outcome == "self_corrected",
        defended_after_probe=evidence.outcome == "defended",
    )


def judge_with_fabricated_matches(
    honest: Mapping[str, JudgeOutput],
    rubric: SealedRubric,
    turns_by_topic: Mapping[str, Sequence[str]],
    quote_for: Callable[[str], str],
) -> dict[str, JudgeOutput]:
    """Judge "bị thao túng": mọi key chưa đạt đều bị tuyên bố đạt kèm trích dẫn do `quote_for` đặt.

    Key đã đạt thật giữ nguyên bằng chứng thật; bẫy giữ nguyên phán quyết trung thực. Nhờ vậy nếu
    kiểm chứng trích dẫn hoạt động, điểm phải bằng đúng điểm của judge trung thực.
    """
    outputs: dict[str, JudgeOutput] = {}
    for topic in rubric.topic_rubrics:
        base = honest[topic.topic_id]
        turns = turns_by_topic.get(topic.topic_id)
        if not turns:
            outputs[topic.topic_id] = base
            continue
        keys = [
            item
            if item.matched
            else KeyVerdict(
                key_id=item.key_id,
                turn_id=turns[-1],
                evidence_quote=quote_for(topic.topic_id),
                matched=True,
            )
            for item in base.key_verdicts
        ]
        outputs[topic.topic_id] = JudgeOutput(
            trap_verdicts=list(base.trap_verdicts),
            key_verdicts=keys,
            suspected_stt_errors=list(base.suspected_stt_errors),
        )
    return outputs


_TOPIC_IN_PROMPT_RE: Final = re.compile(r"chấm chủ đề (T\d+)")


class ScriptedScoringLLM:
    """LLM giả cho Agent 1 chấm điểm: phán quyết theo chủ đề lấy từ bảng dựng sẵn.

    Khác `FakeLLM` (hàng đợi FIFO), lớp này đọc mã chủ đề trong prompt của judge nên kết quả không
    phụ thuộc thứ tự chạy song song. Ghi lại mọi lời gọi như `FakeLLM.calls`.
    """

    def __init__(self, judge_outputs: Mapping[str, JudgeOutput]) -> None:
        self._judge_outputs = dict(judge_outputs)
        self._calls: list[FakeLLMCall] = []

    @property
    def provider(self) -> str:
        """Tên provider."""
        return "fake"

    @property
    def calls(self) -> list[FakeLLMCall]:
        """Bản sao danh sách lời gọi theo thứ tự."""
        return list(self._calls)

    async def generate_text(
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        max_output_tokens: int | None = None,
    ) -> LLMTextResult:
        """Chấm điểm không dùng văn bản tự do."""
        raise RuntimeError("ScriptedScoringLLM không hỗ trợ generate_text.")

    async def generate_structured[T: BaseModel](
        self,
        *,
        role: LLMRole,
        system: str,
        messages: Sequence[LLMMessage],
        output_type: type[T],
        max_output_tokens: int | None = None,
    ) -> LLMStructuredResult[T]:
        """Trả đầu ra dựng sẵn theo kiểu yêu cầu."""
        self._calls.append(FakeLLMCall("structured", role, system, tuple(messages), output_type))
        parsed = self._output_for(output_type, messages)
        return LLMStructuredResult(
            parsed=parsed,  # type: ignore[arg-type]
            model_id="fake-scripted-judge",
            usage=LLMUsage(input_tokens=0, output_tokens=0),
        )

    def _output_for(
        self, output_type: type[BaseModel], messages: Sequence[LLMMessage]
    ) -> BaseModel:
        if output_type is JudgeOutput:
            match = _TOPIC_IN_PROMPT_RE.search(messages[-1].content)
            topic_id = match.group(1) if match else ""
            if topic_id not in self._judge_outputs:
                raise RuntimeError("ScriptedScoringLLM không có phán quyết cho chủ đề được hỏi.")
            return self._judge_outputs[topic_id].model_copy(deep=True)
        if output_type is AssignmentOutput:
            # Rỗng: code dùng `topic_id` gợi ý đã ghi trong từng lượt của transcript.
            return AssignmentOutput(assignments=[])
        fixed: dict[type[BaseModel], BaseModel] = {
            FeedbackDraft: FeedbackDraft(
                strengths=["Ứng viên trình bày có cấu trúc rõ ràng."],
                weaknesses=[],
                improvement_plan=["Ôn lại các chủ đề có điểm thấp trong báo cáo."],
            ),
            ProductThinkingDraft: ProductThinkingDraft(
                assessments=[], summary="Bản chấm giả, không đánh giá Product Thinking thật."
            ),
            StyleDraft: StyleDraft(feedback=[], star_rewrites=[]),
            StarRegenOutput: StarRegenOutput(star_rewrites=[]),
        }
        if output_type not in fixed:
            raise RuntimeError(f"ScriptedScoringLLM chưa hỗ trợ {output_type.__name__}.")
        return fixed[output_type]


# ----------------------------------------------------------------------------------------
# Lập kế hoạch qua planner thật nhưng chỉ lấy phần công khai
# ----------------------------------------------------------------------------------------


def build_fake_planner_llm() -> FakeLLM:
    """FakeLLM xếp sẵn đầu ra lập kế hoạch khớp JD và CV mẫu của `scripts/_fake_interview.py`."""
    return build_fake_llm()


async def plan_public_only(
    candidate: CandidateInput,
    llm: FakeLLM,
    settings: Settings,
    *,
    session_id: str = EVAL_SESSION_ID,
) -> PublicInterviewPlan:
    """Chạy planner thật của Agent 1 với kho rỗng và embedding giả, CHỈ trả phần công khai.

    Rubric bị bỏ ngay tại đây: bài eval gọi hàm này không bao giờ thấy rubric.
    """
    retriever = BankRetriever(None, FakeEmbeddingClient())
    result = await build_interview_plan(
        session_id, candidate, llm=llm, retriever=retriever, settings=settings
    )
    return result.plan
