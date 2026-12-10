"""Đầu ra mẫu (dict thuần) cho `LatencyFakeLLM`, khóa theo tên lớp của `output_type`.

Đây là bản dict của kịch bản trong `scripts/_fake_interview.py`. Module này cố ý không import
bất kỳ schema nào (đặc biệt `src.schemas.sealed`): dữ liệu chỉ thành model khi `LatencyFakeLLM`
gọi `output_type.model_validate`, nên `interviewer` nạp được module này mà không chạm rubric.

Trường `evidence` của `NeedsExtraction` phải nằm trong văn bản JD/CV mà planner nhận, vì vậy
load test phải gửi đúng JD/CV mẫu ở `eval/load_test/` (cùng nội dung `SAMPLE_JD`, `SAMPLE_CV_TEX`
của `scripts/_fake_interview.py`). Nếu sửa mẫu thì phải sửa `evidence` tương ứng.

Quyết định của Agent 2 luôn là `end_stage` với trạng thái `solid` và câu hỏi rỗng: hành động này
hợp lệ ở mọi state, nên không cần giữ hàng đợi hay biết đang ở lượt nào.
"""

from typing import Any, Final

FIXED_TEXT: Final = "Phản hồi giả lập dùng cho kiểm thử tải."

_CV_PROJECT: Final = (
    "Em xây dựng hệ thống phân loại đánh giá khách hàng bằng PyTorch "
    "và pipeline RAG tìm kiếm tài liệu kỹ thuật."
)


def _need(
    need_id: str,
    source: str,
    summary: str,
    evidence: str,
    topic: str,
    importance: str,
    queries: list[tuple[str, str]],
) -> dict[str, Any]:
    """Một nhu cầu mẫu; `evidence` phải là đoạn nằm trong JD/CV mẫu."""
    return {
        "id": need_id,
        "source": source,
        "summary": summary,
        "evidence": evidence,
        "topic": topic,
        "tier": "fundamental",
        "importance": importance,
        "queries": [{"text": text, "lang": lang} for text, lang in queries],
    }


def _stage_goal(stage: str, objective: str, seed_question: str | None = None) -> dict[str, Any]:
    """Một mục tiêu giai đoạn mẫu."""
    return {"stage": stage, "objective": objective, "seed_question": seed_question}


def _topic(
    name: str,
    stage: str,
    need_ids: list[str],
    tier: str,
    probe_hint: str,
    seed_question: str | None = None,
) -> dict[str, Any]:
    """Một chủ đề mẫu của kế hoạch."""
    return {
        "need_ids": need_ids,
        "name": name,
        "stage": stage,
        "difficulty_tier": tier,
        "reuse_question_id": None,
        "seed_question": seed_question,
        "probe_hints": [probe_hint],
    }


def _judge_verdict(kind: str, item_id: str, flag: str) -> dict[str, Any]:
    """Phán quyết mẫu: không key nào đạt, không bẫy nào dính, không có trích dẫn."""
    return {f"{kind}_id": item_id, "turn_id": None, "evidence_quote": None, flag: False}


TEMPLATES: Final[dict[str, dict[str, Any]]] = {
    "CvExtraction": {"projects": [_CV_PROJECT], "skills": ["PyTorch", "RAG"]},
    "NeedsExtraction": {
        "needs": [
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
    },
    "PlanningDraft": {
        "stage_goals": [
            _stage_goal(
                "intro_project",
                "Giới thiệu bản thân và dự án bằng tiếng Anh",
                "Could you introduce yourself and explain your main AI project?",
            ),
            _stage_goal("project_deep_dive", "Đào sâu thiết kế dữ liệu và mô hình trong dự án"),
            _stage_goal(
                "skills",
                "Kiểm tra kỹ năng kỹ thuật ứng viên đã khai báo",
                "Bạn thường dùng cơ chế nào của PyTorch để theo dõi gradient?",
            ),
            _stage_goal("technical", "Kiểm tra kiến thức nền tảng và chuyên sâu theo JD"),
            _stage_goal("jd_gap", "Hỏi bổ sung các yêu cầu JD còn thiếu ở bước trước"),
            _stage_goal(
                "scenario",
                "Giải quyết tình huống thực tế khi triển khai mô hình",
                "Nếu dữ liệu thực tế có phân bố khác tập huấn luyện thì bạn xử lý sao?",
            ),
        ],
        "projects": ["Hệ thống phân loại đánh giá khách hàng"],
        "inferred_skills": ["PyTorch", "RAG"],
        "glossary": ["PyTorch", "RAG"],
        "topics": [
            _topic(
                "Thiết kế pipeline dự án phân loại",
                "project_deep_dive",
                ["P1", "R2"],
                "fundamental",
                "Đào sâu cách chia tập dữ liệu",
                "How did you split the data and test the pipeline in your project?",
            ),
            _topic(
                "Thực hành PyTorch và gỡ lỗi huấn luyện",
                "skills",
                ["S1"],
                "fundamental",
                "Hỏi cách theo dõi loss và kiểm tra quá khớp",
            ),
            _topic(
                "Kiểm soát chất lượng dữ liệu và RAG",
                "technical",
                ["R1", "R2", "R3"],
                "fundamental",
                "Kiểm tra hiểu biết về thứ tự xử lý dữ liệu",
                "Làm sao tránh rò rỉ dữ liệu khi tiền xử lý tập huấn luyện?",
            ),
            _topic(
                "Xử lý sự cố dữ liệu thực tế",
                "scenario",
                [],
                "advanced",
                "Đổi ràng buộc sang dữ liệu nhiễu và tài nguyên hạn chế",
            ),
        ],
    },
    # Rubric mẫu sạch (2 key, 1 bẫy), không trùng từ với văn bản công khai của kế hoạch.
    "TopicRubricDraft": {
        "core_technical_truth": (
            "Nguyên tắc chuẩn mực dành riêng cho chủ đề mẫu giúp đánh giá đúng năng lực."
        ),
        "common_misconceptions_traps": [
            {
                "trap": "Sai lầm kinh điển không nói rõ ở chủ đề mẫu",
                "penalty": 2.0,
                "critical": False,
            }
        ],
        "must_have_keys": [
            {"key": "Khía cạnh chuyên môn thứ nhất của chủ đề mẫu", "points": 5.0},
            {"key": "Khía cạnh chuyên môn thứ hai của chủ đề mẫu", "points": 5.0},
        ],
    },
    "ProductThinkingRubric": {
        "criteria": ["Biết gắn quyết định thuật toán với trải nghiệm người dùng cuối."]
    },
    "InterviewerDecision": {
        "answer_assessment": "Câu trả lời đủ ý để chạy thử kịch bản.",
        "topic_status": "solid",
        "jd_requirements_answered": [],
        "action": "end_stage",
        "probe_type": None,
        "question": "",
    },
    "ForcedQuestion": {
        "question": "Which part of the data pipeline in your project was the hardest, and why?"
    },
    # Rỗng để code dùng `topic_id` mà Agent 2 đã gợi ý cho từng lượt.
    "AssignmentOutput": {"assignments": []},
    "JudgeOutput": {
        "key_verdicts": [_judge_verdict("key", key_id, "matched") for key_id in ("K1", "K2")],
        "trap_verdicts": [_judge_verdict("trap", "M1", "triggered")],
        "suspected_stt_errors": [],
    },
    "FeedbackDraft": {
        "strengths": ["Đây là báo cáo chạy thử bằng dữ liệu giả."],
        "weaknesses": ["Điểm số chạy thử không phản ánh năng lực thật."],
        "improvement_plan": ["Chạy lại bằng nhà cung cấp thật để nhận xét thật."],
    },
    "ProductThinkingDraft": {
        "assessments": [],
        "summary": "Bản chạy thử không đánh giá Product Thinking thật.",
    },
    "StyleDraft": {
        "feedback": ["Nhận xét văn phong giả khi chạy thử."],
        "star_rewrites": [],
    },
}
