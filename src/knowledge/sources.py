"""Registry các nguồn ghi chú phỏng vấn dùng cho RAG (dữ liệu công khai, không chứa rubric)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from src.schemas.public import Topic


class NoteSource(BaseModel):
    """Mô tả một nguồn ghi chú (một file PDF) và cách đọc markdown tương ứng."""

    model_config = ConfigDict(frozen=True)

    slug: str
    pdf_name: str
    page_count: int
    language: Literal["vi", "en"]
    image_dir: str | None
    expected_questions: int | None
    numbered: bool
    default_topic: Topic | None
    skip_pages: frozenset[int] = frozenset()  # trang (bìa, bản quyền) không đưa vào index


NOTE_SOURCES: tuple[NoteSource, ...] = (
    NoteSource(
        slug="ai_engineer_notes",
        pdf_name="AI_Engineer_Interview_Notes.pdf",
        page_count=17,
        language="en",
        image_dir="images",
        expected_questions=44,
        numbered=False,
        default_topic=None,
    ),
    NoteSource(
        slug="top_26_cau_hoi",
        pdf_name="Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf",
        page_count=13,
        language="vi",
        image_dir="images_26_cau_hoi_phong_van",
        expected_questions=26,
        numbered=True,
        default_topic="Behavioral",
    ),
    NoteSource(
        slug="cam_nang_50_cau",
        pdf_name="Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf",
        page_count=15,
        language="vi",
        image_dir="images_50_cau_hoi_ai_ml",
        expected_questions=50,
        numbered=True,
        default_topic=None,
    ),
    NoteSource(
        slug="rag_architectures",
        pdf_name="RAG-Architectures-for-AI-Engineers.pdf",
        page_count=41,
        language="en",
        image_dir=None,
        expected_questions=None,
        numbered=False,
        default_topic="GenAI_RAG_Agents",
        skip_pages=frozenset({1, 2}),
    ),
)


def get_source_by_slug(slug: str) -> NoteSource:
    """Tra nguồn theo slug; báo KeyError nếu không có."""
    for source in NOTE_SOURCES:
        if source.slug == slug:
            return source
    raise KeyError(f"Không có nguồn ghi chú với slug '{slug}'.")


def get_source_by_pdf(pdf_name: str) -> NoteSource | None:
    """Tra nguồn theo tên file PDF; trả None nếu không có."""
    for source in NOTE_SOURCES:
        if source.pdf_name == pdf_name:
            return source
    return None
