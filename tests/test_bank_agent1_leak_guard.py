"""Unit tests cho bộ kiểm chống rò rubric (`src.agent1_evaluator.leak_guard`)."""

import pytest

from src.adapters.fake_embedding import FakeEmbeddingClient
from src.agent1_evaluator.leak_guard import (
    LeakFinding,
    assert_no_leaks,
    find_leaks,
    public_texts,
)
from src.core.config import Settings
from src.core.errors import RubricIsolationError
from src.schemas.public import (
    JdRequirement,
    PublicInterviewPlan,
    StageGoal,
    StagePlan,
    TopicPublic,
)
from src.schemas.sealed import (
    ProductThinkingRubric,
    RubricKey,
    RubricTrap,
    SealedRubric,
    TopicRubric,
)


def _make_plan_and_rubric(
    *,
    t1_key: str = "Fit scaler trên tập train trước khi transform",
    t1_trap: str = "Chuẩn hóa toàn bộ dữ liệu trước khi chia tập",
    t1_truth: str = "Thông tin phân bố từ tập kiểm thử không được lọt vào bước huấn luyện.",
    t1_hint: str = "Đào sâu cách chia tập dữ liệu",
    t1_seed: str | None = "Bạn thiết kế quy trình tiền xử lý dữ liệu như thế nào?",
    t2_hint: str = "Hỏi về lý do chọn kiến trúc mô hình hiện tại",
    t3_key: str = "Chọn ngưỡng phân loại dựa trên đường cong precision recall",
    scenario_objective: str = "Kiểm tra cách xử lý sự cố triển khai thực tế",
    glossary: list[str] | None = None,
    jd_summary: str = "Hiểu quy trình tiền xử lý và đánh giá mô hình học máy",
    pt_criterion: str = "Biết cân nhắc chi phí suy luận và trải nghiệm người dùng cuối",
) -> tuple[PublicInterviewPlan, SealedRubric]:
    """Tạo cặp PublicInterviewPlan và SealedRubric nền sạch, cho phép ghi đè chỗ rò rỉ."""
    goals = [
        StageGoal(
            stage="intro_project",
            objective="Giới thiệu bản thân và dự án bằng tiếng Anh",
            seed_question="Could you introduce yourself and describe your main AI project?",
        ),
        StageGoal(
            stage="project_deep_dive",
            objective="Đào sâu thiết kế dữ liệu và mô hình dự án",
            seed_question=None,
        ),
        StageGoal(
            stage="skills",
            objective="Kiểm tra kỹ năng kỹ thuật đã khai báo",
            seed_question="Bạn sử dụng PyTorch để kiểm tra gradient như thế nào?",
        ),
        StageGoal(
            stage="technical",
            objective="Kiểm tra kiến thức nền tảng theo JD",
            seed_question=None,
        ),
        StageGoal(
            stage="jd_gap",
            objective="Bổ sung các yêu cầu JD chưa được hỏi",
            seed_question=None,
        ),
        StageGoal(
            stage="scenario",
            objective=scenario_objective,
            seed_question="Nếu dữ liệu thực tế bị nhiễu nặng thì bạn xử lý ra sao?",
        ),
    ]
    plan = PublicInterviewPlan(
        technical_language="vi",
        jd_requirements=[
            JdRequirement(
                id="R1",
                summary=jd_summary,
                evidence="quy trình tiền xử lý và đánh giá mô hình",
                topic="ML_Fundamentals",
                difficulty_tier="fundamental",
                importance="must",
            )
        ],
        stage_plan=StagePlan(
            goals=goals,
            projects=["Dự án phân loại đánh giá sản phẩm"],
            skills=["PyTorch", "scikit-learn"],
        ),
        topics=[
            TopicPublic(
                topic_id="T1",
                name="Tiền xử lý và đánh giá",
                stage="technical",
                difficulty_tier="fundamental",
                jd_requirement_ids=["R1"],
                seed_question=t1_seed,
                probe_hints=[t1_hint],
            ),
            TopicPublic(
                topic_id="T2",
                name="Thiết kế dự án thực tế",
                stage="project_deep_dive",
                difficulty_tier=None,
                jd_requirement_ids=[],
                seed_question=None,
                probe_hints=[t2_hint],
            ),
            TopicPublic(
                topic_id="T3",
                name="Tình huống triển khai",
                stage="scenario",
                difficulty_tier=None,
                jd_requirement_ids=[],
                seed_question=None,
                probe_hints=["Hỏi cách giám sát chất lượng dự đoán sau khi phát hành"],
            ),
        ],
        glossary=glossary if glossary is not None else ["PyTorch", "F1-score"],
    )
    rubric = SealedRubric(
        session_id="sess-leak-test",
        topic_rubrics=[
            TopicRubric(
                topic_id="T1",
                core_technical_truth=t1_truth,
                common_misconceptions_traps=[
                    RubricTrap(trap_id="M1", trap=t1_trap, penalty=2.5, critical=True),
                ],
                must_have_keys=[
                    RubricKey(key_id="K1", key=t1_key, points=10.0),
                ],
                provenance="generated",
            ),
            TopicRubric(
                topic_id="T2",
                core_technical_truth=(
                    "Cần so sánh với baseline đơn giản trước khi tăng độ phức tạp."
                ),
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(
                        key_id="K1",
                        key="Xây dựng baseline đơn giản để làm mốc so sánh",
                        points=10.0,
                    ),
                ],
                provenance="generated",
            ),
            TopicRubric(
                topic_id="T3",
                core_technical_truth=(
                    "Thay đổi ngưỡng quyết định tùy vào chi phí sai dương và sai âm."
                ),
                common_misconceptions_traps=[],
                must_have_keys=[
                    RubricKey(key_id="K1", key=t3_key, points=10.0),
                ],
                provenance="generated",
            ),
        ],
        product_thinking=ProductThinkingRubric(criteria=[pt_criterion]),
    )
    return plan, rubric


def test_find_leaks_detects_key_overlap() -> None:
    """Hint trùng chuỗi token dài với key phải bị phát hiện ở mức overlap hoặc substring."""
    plan, rubric = _make_plan_and_rubric(
        t1_key="Fit scaler trên tập train trước khi transform",
        t1_hint="Hỏi xem ứng viên có fit scaler trên tập train trước khi đánh giá không",
    )
    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))

    assert len(findings) >= 1
    hit = next(item for item in findings if item.source == "key" and item.topic_id == "T1")
    assert hit.kind in ("overlap", "substring")
    assert "T1" in hit.location
    assert "probe_hints" in hit.location


def test_find_leaks_clean_hint_returns_empty() -> None:
    """Hint trung tính chỉ nêu khía cạnh cần hỏi không tạo finding nào."""
    plan, rubric = _make_plan_and_rubric(
        t1_key="Fit scaler trên tập train trước khi transform",
        t1_hint="Đào sâu cách chia tập dữ liệu",
    )
    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))

    assert findings == []


def test_find_leaks_detects_short_key_substring_in_seed() -> None:
    """Key ngắn nằm trọn trong câu seed bị phát hiện là substring (bất kể dấu câu/hoa thường)."""
    plan, rubric = _make_plan_and_rubric(
        t1_key="Dùng F1-score",
        t1_seed="Bạn sẽ dùng F1-score không?",
    )
    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))

    assert any(
        item.kind == "substring" and item.source == "key" and "seed_question" in item.location
        for item in findings
    )


def test_find_leaks_truth_ngram_exact_boundary() -> None:
    """Rò truth chỉ bị bắt khi chuỗi token liên tiếp chung đạt ngưỡng leak_truth_ngram."""
    truth_tokens = [f"tok{i:02d}" for i in range(1, 31)]
    truth = " ".join(truth_tokens)
    settings = Settings(_env_file=None, leak_truth_ngram=8)

    # 8 token liên tiếp -> phải bắt được truth_ngram.
    plan_leak, rubric_leak = _make_plan_and_rubric(
        t1_truth=truth,
        t1_hint="Hãy giải thích kỹ phần " + " ".join(truth_tokens[4:12]),
    )
    findings_leak = find_leaks(plan_leak, rubric_leak, settings=settings)
    assert any(
        item.kind == "truth_ngram" and item.source == "truth" and item.topic_id == "T1"
        for item in findings_leak
    )

    # 7 token liên tiếp -> dưới ngưỡng 8 nên không bị bắt.
    plan_ok, rubric_ok = _make_plan_and_rubric(
        t1_truth=truth,
        t1_hint="Hãy giải thích kỹ phần " + " ".join(truth_tokens[4:11]),
    )
    findings_ok = find_leaks(plan_ok, rubric_ok, settings=settings)
    assert findings_ok == []


def test_find_leaks_cross_topic_detection() -> None:
    """Hint của T2 làm lộ key của T3 vẫn bị bắt với topic_id='T3' và location trỏ T2."""
    shared_key = "Chọn ngưỡng phân loại dựa trên đường cong precision recall"
    plan, rubric = _make_plan_and_rubric(
        t3_key=shared_key,
        t2_hint=f"Hỏi ứng viên về việc {shared_key}",
    )
    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))

    assert any(
        item.source == "key" and item.topic_id == "T3" and "T2" in item.location
        for item in findings
    )


def test_find_leaks_product_thinking_in_stage_objective() -> None:
    """Tiêu chí Product Thinking lộ trong objective của stage_plan bị bắt với topic_id=None."""
    pt_criterion = "Cân nhắc độ trễ và chi phí suy luận theo từng truy vấn"
    plan, rubric = _make_plan_and_rubric(
        pt_criterion=pt_criterion,
        scenario_objective=f"Tình huống: {pt_criterion}",
    )
    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))

    assert any(
        item.source == "product_thinking" and item.topic_id is None and "scenario" in item.location
        for item in findings
    )


def test_find_leaks_cosine_only_when_embedder_provided() -> None:
    """Rò ngữ nghĩa không trùng chuỗi liên tiếp chỉ bị bắt khi có embedder."""
    # Đảo ngược hoàn toàn 6 token: không substring, n-gram liên tiếp chung dài nhất = 1 (< 4),
    # FakeEmbeddingClient có bigram nên cosine của chuỗi đảo ngược ~0.67; đặt ngưỡng 0.60.
    plan, rubric = _make_plan_and_rubric(
        t1_key="alpha beta gamma delta epsilon zeta",
        t1_hint="zeta epsilon delta gamma beta alpha",
    )
    settings = Settings(_env_file=None, leak_cosine_threshold=0.60)

    without_embedder = find_leaks(plan, rubric, settings=settings, embedder=None)
    assert without_embedder == []

    with_embedder = find_leaks(
        plan,
        rubric,
        settings=settings,
        embedder=FakeEmbeddingClient(),
    )
    assert any(
        item.kind == "cosine" and item.source == "key" and item.topic_id == "T1"
        for item in with_embedder
    )


def test_find_leaks_ignores_excluded_candidate_fields_and_checks_public_texts() -> None:
    """jd_requirements, stage_plan.projects và stage_plan.skills không bị kiểm rò."""
    key_text = "Fit scaler trên tập train trước khi transform"
    plan, rubric = _make_plan_and_rubric(
        t1_key=key_text,
        jd_summary=key_text,
    )
    plan.stage_plan.projects[0] = key_text
    plan.stage_plan.skills[0] = "Fit scaler trên tập train"

    extracted = public_texts(plan)
    extracted_values = [text for _, text in extracted]
    assert key_text not in extracted_values
    assert "Tiền xử lý và đánh giá" in extracted_values
    assert "PyTorch" in extracted_values

    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))
    assert findings == []


def test_find_leaks_detects_trap_and_glossary_leaks() -> None:
    """Phát hiện rò bẫy (source='trap') và rò trong glossary của PublicInterviewPlan."""
    trap_text = "Chuẩn hóa toàn bộ dữ liệu trước khi chia tập"
    key_text = "Fit scaler trên tập train"
    plan, rubric = _make_plan_and_rubric(
        t1_key=key_text,
        t1_trap=trap_text,
        t1_hint=f"Kiểm tra xem có {trap_text} không",
        glossary=[key_text],
    )
    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))

    assert any(item.source == "trap" and item.topic_id == "T1" for item in findings)
    assert any(item.source == "key" and "glossary" in item.location for item in findings)


def test_leak_finding_contains_no_sensitive_text() -> None:
    """LeakFinding chỉ chứa metadata vị trí/loại, không chứa văn bản công khai hay niêm phong."""
    key_marker = "KEY-SEALED-MARKER-ALPHA"
    hint_text = f"Gợi ý có chứa {key_marker}"
    plan, rubric = _make_plan_and_rubric(t1_key=key_marker, t1_hint=hint_text)

    findings = find_leaks(plan, rubric, settings=Settings(_env_file=None))
    assert len(findings) >= 1

    finding = findings[0]
    assert isinstance(finding, LeakFinding)
    dumped = f"{repr(finding)} {str(finding)}"
    assert key_marker not in dumped
    assert hint_text not in dumped


def test_assert_no_leaks_raises_when_dirty_and_passes_when_clean() -> None:
    """assert_no_leaks raise RubricIsolationError khi còn rò và im lặng khi sạch."""
    clean_plan, clean_rubric = _make_plan_and_rubric()
    settings = Settings(_env_file=None)
    assert_no_leaks(clean_plan, clean_rubric, settings=settings)

    dirty_plan, dirty_rubric = _make_plan_and_rubric(
        t1_key="Dùng F1-score",
        t1_hint="Gợi ý dùng F1-score cho bài toán này",
    )
    with pytest.raises(RubricIsolationError):
        assert_no_leaks(dirty_plan, dirty_rubric, settings=settings)


def test_find_leaks_detects_short_key_diacritic_variants_and_unaccented() -> None:
    """Key ngắn khác kiểu đặt dấu ('thuỷ'/'thủy') hoặc viết không dấu vẫn bị bắt."""
    settings = Settings(_env_file=None)
    short_key = "Dùng thuỷ vân số"

    # Khác kiểu đặt dấu hỏi trên 'thủy' so với 'thuỷ'.
    plan_variant, rubric_variant = _make_plan_and_rubric(
        t1_key=short_key,
        t1_hint="Hỏi xem ứng viên có dùng thủy vân số không",
    )
    findings_variant = find_leaks(plan_variant, rubric_variant, settings=settings)
    assert any(
        item.kind == "substring"
        and item.source == "key"
        and item.topic_id == "T1"
        and "probe_hints" in item.location
        for item in findings_variant
    )

    # Hint viết không dấu hoàn toàn.
    plan_plain, rubric_plain = _make_plan_and_rubric(
        t1_key=short_key,
        t1_hint="Hoi xem ung vien co dung thuy van so khong",
    )
    findings_plain = find_leaks(plan_plain, rubric_plain, settings=settings)
    assert any(
        item.kind == "substring"
        and item.source == "key"
        and item.topic_id == "T1"
        and "probe_hints" in item.location
        for item in findings_plain
    )


def test_find_leaks_detects_short_trap_with_d_bar_normalized_to_d() -> None:
    """Trap ngắn chứa 'đ'/'Đ' vẫn bị bắt khi hint viết bằng 'd' hoặc không dấu."""
    settings = Settings(_env_file=None)
    short_trap = "Đo độ lệch chuẩn"

    # Thay 'Đ'/'đ' bằng 'd', giữ các dấu thanh/mũ khác.
    plan_d, rubric_d = _make_plan_and_rubric(
        t1_trap=short_trap,
        t1_hint="Hỏi xem ứng viên có do dộ lệch chuẩn không",
    )
    findings_d = find_leaks(plan_d, rubric_d, settings=settings)
    assert any(
        item.kind == "substring"
        and item.source == "trap"
        and item.topic_id == "T1"
        and "probe_hints" in item.location
        for item in findings_d
    )

    # Viết không dấu hoàn toàn.
    plan_plain, rubric_plain = _make_plan_and_rubric(
        t1_trap=short_trap,
        t1_hint="Hỏi xem có do do lech chuan không",
    )
    findings_plain = find_leaks(plan_plain, rubric_plain, settings=settings)
    assert any(
        item.kind == "substring"
        and item.source == "trap"
        and item.topic_id == "T1"
        and "probe_hints" in item.location
        for item in findings_plain
    )


def test_find_leaks_detects_short_truth_copied_verbatim_into_hint() -> None:
    """Truth ngắn hơn leak_truth_ngram token bị bắt bằng substring khi chép nguyên vào hint."""
    settings = Settings(_env_file=None, leak_truth_ngram=8)
    short_truth = "Dropout giảm overfitting khi huấn luyện."

    # Chép nguyên văn truth ngắn vào hint.
    plan_verbatim, rubric_verbatim = _make_plan_and_rubric(
        t1_truth=short_truth,
        t1_hint="Hỏi xem Dropout giảm overfitting khi huấn luyện ra sao",
    )
    findings_verbatim = find_leaks(plan_verbatim, rubric_verbatim, settings=settings)
    assert any(
        item.kind == "substring"
        and item.source == "truth"
        and item.topic_id == "T1"
        and "probe_hints" in item.location
        for item in findings_verbatim
    )

    # Chép nguyên văn bản không dấu vào hint.
    plan_plain, rubric_plain = _make_plan_and_rubric(
        t1_truth=short_truth,
        t1_hint="Hỏi xem dropout giam overfitting khi huan luyen ra sao",
    )
    findings_plain = find_leaks(plan_plain, rubric_plain, settings=settings)
    assert any(
        item.kind == "substring" and item.source == "truth" and item.topic_id == "T1"
        for item in findings_plain
    )

    # Chỉ trùng một phần (5/6 token, không chứa nguyên truth) thì không bị bắt.
    plan_partial, rubric_partial = _make_plan_and_rubric(
        t1_truth=short_truth,
        t1_hint="Hỏi xem Dropout giảm overfitting khi huấn ra sao",
    )
    assert find_leaks(plan_partial, rubric_partial, settings=settings) == []
