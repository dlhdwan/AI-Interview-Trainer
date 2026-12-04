"""Kịch bản chạy thử không tốn API cho `scripts/run_interview.py --fake` và test của CLI.

Dữ liệu mẫu (JD, CV) hoàn toàn là văn bản tự viết, không có thông tin cá nhân. Đầu ra
của `FakeLLM` được xếp sẵn theo thứ tự lời gọi nên bằng chứng (`evidence`) trong đó khớp mờ với
chính văn bản mẫu này; nếu sửa mẫu thì phải sửa bằng chứng tương ứng.

Đây là công cụ dev: mọi điểm số trong báo cáo chạy thử đều là 0 vì phán quyết giả không trích dẫn
được câu trả lời thật của người dùng. Chỉ dùng để kiểm đường đi của CLI, không phản ánh năng lực.

Module này import thẳng `ProductThinkingRubric` từ `src.schemas.sealed` để dựng đầu ra giả của
Agent 1; được miễn TID251 tường minh trong `pyproject.toml`. Không có đường nào đưa rubric sang
Agent 2: kịch bản chỉ trả đối tượng cho `FakeLLM` của vai Agent 1.
"""

from typing import Final

from pydantic import BaseModel

from src.adapters.fake_llm import FakeLLM
from src.adapters.fake_stt import FakeSpeechToText
from src.agent1_evaluator.evaluation_schemas import (
    AssignmentOutput,
    FeedbackDraft,
    JudgeOutput,
    ProductThinkingDraft,
    StyleDraft,
)
from src.agent1_evaluator.planning_schemas import (
    Need,
    NeedsExtraction,
    PlanningDraft,
    SearchQuery,
    TopicDraft,
    TopicRubricDraft,
)
from src.agent2_interviewer.schemas import ForcedQuestion, InterviewerDecision
from src.core.config import Settings
from src.intake.cv_extractor import CvExtraction
from src.schemas.public import StageGoal
from src.schemas.sealed import ProductThinkingRubric

SAMPLE_JD: Final[str] = (
    "Tuyển thực tập sinh AI/ML: nắm vững kiểm soát data leakage khi tiền xử lý dữ liệu, "
    "biết xây dựng pipeline RAG và xử lý mất cân bằng lớp."
)
# Dự án và kỹ năng mà extractor giả "trích" ra từ CV mẫu.
SAMPLE_CV_PROJECT: Final[str] = (
    "Em xây dựng hệ thống phân loại đánh giá khách hàng bằng PyTorch "
    "và pipeline RAG tìm kiếm tài liệu kỹ thuật."
)
SAMPLE_CV_SKILLS: Final[list[str]] = ["PyTorch", "RAG"]
# CV mẫu dạng LaTeX, đi qua đúng bộ đọc CV thật (đủ dài để vượt ngưỡng ký tự tối thiểu).
SAMPLE_CV_TEX: Final[bytes] = (
    "\\documentclass{article}\n"
    "\\begin{document}\n"
    "\\section*{Projects}\n"
    f"{SAMPLE_CV_PROJECT} Mô hình đạt kết quả tốt trên tập đánh giá riêng, "
    "có pipeline huấn luyện, đánh giá và triển khai thử nghiệm bằng API.\n"
    "\\section*{Skills}\n"
    f"{', '.join(SAMPLE_CV_SKILLS)}, Python, Docker\n"
    "\\end{document}\n"
).encode()

# Email giả nằm trong câu trả lời bằng giọng nói để thấy bộ ẩn PII chạy (phải thành `[EMAIL]`).
_STT_CANARY_ANSWER: Final = (
    "Em dùng PyTorch để huấn luyện mô hình, tách riêng tập kiểm thử, "
    "chi tiết em gửi qua canary.stt@example.com."
)

_FAKE_STAGE_BUDGET: Final = 1
_FAKE_MAX_MAIN_QUESTIONS: Final = 6
_SPARE_DECISIONS: Final = 12
_SPARE_FORCED_QUESTIONS: Final = 6
_RUBRIC_TOPIC_COUNT: Final = 4
_SPARE_JUDGE_OUTPUTS: Final = 6
_STT_RESPONSES: Final = 12


def _need(
    need_id: str,
    source: str,
    summary: str,
    evidence: str,
    topic: str,
    importance: str,
    queries: list[tuple[str, str]],
) -> Need:
    """Dựng một nhu cầu giả; `evidence` phải là đoạn nằm trong văn bản mẫu."""
    return Need.model_validate(
        {
            "id": need_id,
            "source": source,
            "summary": summary,
            "evidence": evidence,
            "topic": topic,
            "tier": "fundamental",
            "importance": importance,
            "queries": [SearchQuery(text=text, lang=lang) for text, lang in queries],  # type: ignore[arg-type]
        }
    )


def _needs_extraction() -> NeedsExtraction:
    """Nhu cầu giả khớp `SAMPLE_JD`, `SAMPLE_CV_PROJECT`, `SAMPLE_CV_SKILLS`: R1-R3, P1, S1."""
    return NeedsExtraction(
        needs=[
            _need(
                "R1",
                "jd",
                "Kiểm soát data leakage khi tiền xử lý",
                "kiểm soát data leakage khi tiền xử lý dữ liệu",
                "ML_Fundamentals",
                "must",
                [("data leakage preprocessing", "en"), ("tránh rò rỉ dữ liệu", "vi")],
            ),
            _need(
                "R2",
                "jd",
                "Xây dựng pipeline RAG tìm kiếm tài liệu",
                "biết xây dựng pipeline RAG",
                "GenAI_RAG_Agents",
                "must",
                [("RAG retrieval pipeline", "en"), ("thiết kế hệ thống RAG", "vi")],
            ),
            _need(
                "R3",
                "jd",
                "Xử lý mất cân bằng lớp trong phân loại",
                "xử lý mất cân bằng lớp",
                "ML_Fundamentals",
                "nice",
                [("class imbalance handling", "en"), ("xử lý mất cân bằng nhãn", "vi")],
            ),
            _need(
                "P1",
                "project",
                "Thiết kế mô hình phân loại đánh giá khách hàng",
                "phân loại đánh giá khách hàng bằng PyTorch",
                "DL_PyTorch",
                "must",
                [("PyTorch text classification", "en"), ("phân loại văn bản bằng PyTorch", "vi")],
            ),
            _need(
                "S1",
                "skill",
                "Thực hành debug và tối ưu bằng PyTorch",
                "PyTorch",
                "DL_PyTorch",
                "must",
                [("PyTorch training debug", "en"), ("gỡ lỗi huấn luyện PyTorch", "vi")],
            ),
        ]
    )


def _stage_goals() -> list[StageGoal]:
    """Đủ 6 mục tiêu giai đoạn; giai đoạn 1, 3, 6 có câu seed."""
    return [
        StageGoal(
            stage="intro_project",
            objective="Giới thiệu bản thân và dự án bằng tiếng Anh",
            seed_question="Could you introduce yourself and explain your main AI project?",
        ),
        StageGoal(
            stage="project_deep_dive",
            objective="Đào sâu thiết kế dữ liệu và mô hình trong dự án",
        ),
        StageGoal(
            stage="skills",
            objective="Kiểm tra kỹ năng kỹ thuật ứng viên đã khai báo",
            seed_question="Bạn thường dùng cơ chế nào của PyTorch để theo dõi gradient?",
        ),
        StageGoal(
            stage="technical",
            objective="Kiểm tra kiến thức nền tảng và chuyên sâu theo JD",
        ),
        StageGoal(
            stage="jd_gap",
            objective="Hỏi bổ sung các yêu cầu JD còn thiếu ở bước trước",
        ),
        StageGoal(
            stage="scenario",
            objective="Giải quyết tình huống thực tế khi triển khai mô hình",
            seed_question="Nếu dữ liệu thực tế có phân bố khác tập huấn luyện thì bạn xử lý sao?",
        ),
    ]


def _planning_draft() -> PlanningDraft:
    """Kế hoạch giả: mỗi giai đoạn có chấm một chủ đề (T1 đến T4), phủ R1-R3 ở chủ đề kỹ thuật."""
    return PlanningDraft(
        stage_goals=_stage_goals(),
        projects=["Hệ thống phân loại đánh giá khách hàng"],
        inferred_skills=["PyTorch", "RAG"],
        glossary=["PyTorch", "RAG"],
        topics=[
            TopicDraft(
                need_ids=["P1", "R2"],
                name="Thiết kế pipeline dự án phân loại",
                stage="project_deep_dive",
                difficulty_tier="fundamental",
                seed_question="How did you split the data and test the pipeline in your project?",
                probe_hints=["Đào sâu cách chia tập dữ liệu"],
            ),
            TopicDraft(
                need_ids=["S1"],
                name="Thực hành PyTorch và gỡ lỗi huấn luyện",
                stage="skills",
                difficulty_tier="fundamental",
                probe_hints=["Hỏi cách theo dõi loss và kiểm tra quá khớp"],
            ),
            TopicDraft(
                need_ids=["R1", "R2", "R3"],
                name="Kiểm soát chất lượng dữ liệu và RAG",
                stage="technical",
                difficulty_tier="fundamental",
                seed_question="Làm sao tránh rò rỉ dữ liệu khi tiền xử lý tập huấn luyện?",
                probe_hints=["Kiểm tra hiểu biết về thứ tự xử lý dữ liệu"],
            ),
            TopicDraft(
                need_ids=[],
                name="Xử lý sự cố dữ liệu thực tế",
                stage="scenario",
                difficulty_tier="advanced",
                probe_hints=["Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế"],
            ),
        ],
    )


def _rubric_draft(label: str) -> TopicRubricDraft:
    """Rubric giả sạch (2 key, 1 bẫy) không trùng từ với văn bản công khai của kế hoạch."""
    return TopicRubricDraft.model_validate(
        {
            "core_technical_truth": (
                f"Nguyên tắc chuẩn mực dành riêng cho {label} giúp đánh giá đúng năng lực."
            ),
            "common_misconceptions_traps": [
                {
                    "trap": f"Sai lầm kinh điển không nói rõ ở {label}",
                    "penalty": 2.0,
                    "critical": False,
                }
            ],
            "must_have_keys": [
                {"key": f"Khía cạnh chuyên môn thứ nhất của {label}", "points": 5.0},
                {"key": f"Khía cạnh chuyên môn thứ hai của {label}", "points": 5.0},
            ],
        }
    )


def _decision(
    action: str,
    *,
    status: str = "solid",
    jd_answered: tuple[str, ...] = (),
    probe_type: str | None = None,
    question: str = "",
) -> InterviewerDecision:
    """Một đề xuất giả của Agent 2 cho một lượt."""
    return InterviewerDecision.model_validate(
        {
            "answer_assessment": "Câu trả lời đủ ý để chạy thử kịch bản.",
            "topic_status": status,
            "jd_requirements_answered": list(jd_answered),
            "action": action,
            "probe_type": probe_type,
            "question": question,
        }
    )


def _interviewer_decisions() -> list[InterviewerDecision]:
    """Đề xuất theo thứ tự lượt trả lời: một lượt hỏi xoáy ở giai đoạn 2, còn lại kết thúc.

    Đường đi cố định (mỗi giai đoạn một câu chính): intro, deep dive (+1 hỏi xoáy), skills,
    technical, scenario. Luật trong `interview_flow` quyết định thật; phần dư để không hết kịch bản.
    """
    scripted = [
        _decision("end_stage"),
        _decision(
            "probe",
            status="weak",
            jd_answered=("R2",),
            probe_type="fundamental_drill_down",
            question="Could you explain why you chose that way of splitting the data?",
        ),
        _decision("end_stage"),
        _decision("end_stage"),
        _decision("end_stage", jd_answered=("R1", "R3")),
    ]
    padding = [_decision("end_stage") for _ in range(_SPARE_DECISIONS - len(scripted))]
    return [*scripted, *padding]


def _judge_output() -> dict[str, object]:
    """Phán quyết giả cho một chủ đề (K1, K2, M1): không key nào đạt, không bẫy nào dính."""
    return {
        "key_verdicts": [
            {"key_id": key_id, "turn_id": None, "evidence_quote": None, "matched": False}
            for key_id in ("K1", "K2")
        ],
        "trap_verdicts": [
            {"trap_id": "M1", "turn_id": None, "evidence_quote": None, "triggered": False}
        ],
        "suspected_stt_errors": [],
    }


def build_fake_llm() -> FakeLLM:
    """FakeLLM xếp sẵn đủ đầu ra cho lập kế hoạch, phỏng vấn (Agent 2) và chấm điểm.

    Phần xếp dư (quyết định Agent 2, rubric, phán quyết) không được dùng hết thì không sao.
    """
    structured: dict[type[BaseModel], list[BaseModel | dict[str, object]]] = {
        CvExtraction: [CvExtraction(projects=[SAMPLE_CV_PROJECT], skills=SAMPLE_CV_SKILLS)],
        NeedsExtraction: [_needs_extraction()],
        PlanningDraft: [_planning_draft()],
        TopicRubricDraft: [
            _rubric_draft(f"C{index}") for index in range(1, _RUBRIC_TOPIC_COUNT + 1)
        ],
        ProductThinkingRubric: [
            ProductThinkingRubric(
                criteria=["Biết gắn quyết định thuật toán với trải nghiệm người dùng cuối."]
            )
        ],
        InterviewerDecision: list(_interviewer_decisions()),
        ForcedQuestion: [
            ForcedQuestion(
                question="Which part of the data pipeline in your project was the hardest, and why?"
            )
            for _ in range(_SPARE_FORCED_QUESTIONS)
        ],
        # Rỗng để code dùng `topic_id` Agent 2 đã gợi ý cho từng lượt (không cần biết turn_id).
        AssignmentOutput: [AssignmentOutput(assignments=[]) for _ in range(2)],
        JudgeOutput: [_judge_output() for _ in range(_SPARE_JUDGE_OUTPUTS)],
        FeedbackDraft: [
            FeedbackDraft(
                strengths=["Đây là báo cáo chạy thử bằng dữ liệu giả."],
                weaknesses=["Điểm số chạy thử không phản ánh năng lực thật."],
                improvement_plan=["Chạy lại bằng nhà cung cấp thật để nhận xét thật."],
            )
        ],
        ProductThinkingDraft: [
            ProductThinkingDraft(
                assessments=[],
                summary="Bản chạy thử không đánh giá Product Thinking thật.",
            )
        ],
        StyleDraft: [
            StyleDraft(feedback=["Nhận xét văn phong giả khi chạy thử."], star_rewrites=[])
        ],
    }
    return FakeLLM(structured_responses=structured)  # type: ignore[arg-type]


def fake_settings(base: Settings) -> Settings:
    """Bản sao `base` với ngân sách nhỏ (mỗi giai đoạn 1 câu chính) và embedding giả."""
    return base.model_copy(
        update={
            "stage_budget_intro_project": _FAKE_STAGE_BUDGET,
            "stage_budget_project_deep_dive": _FAKE_STAGE_BUDGET,
            "stage_budget_skills": _FAKE_STAGE_BUDGET,
            "stage_budget_technical": _FAKE_STAGE_BUDGET,
            "stage_budget_jd_gap": _FAKE_STAGE_BUDGET,
            "stage_budget_scenario": _FAKE_STAGE_BUDGET,
            "max_main_questions": _FAKE_MAX_MAIN_QUESTIONS,
            "embedding_provider": "fake",
        }
    )


def build_fake_stt() -> FakeSpeechToText:
    """STT giả trả một câu trả lời có email canary để thấy bộ ẩn PII chạy."""
    return FakeSpeechToText([_STT_CANARY_ANSWER] * _STT_RESPONSES)
