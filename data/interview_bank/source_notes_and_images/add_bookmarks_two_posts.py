import os
import glob
import re
from PIL import Image
from reportlab.pdfgen import canvas

base_dir = r"C:\Users\GIGABYTE\.gemini\antigravity\scratch\ai-engineer-interview-notes"

def build_pdf_with_bookmarks(folder_name, pdf_filename, pdf_title, pdf_subject, bookmarks_by_page):
    img_dir = os.path.join(base_dir, folder_name)
    files = sorted(glob.glob(os.path.join(img_dir, "page_*.jpg")))
    pdf_path = os.path.join(base_dir, pdf_filename)

    c = canvas.Canvas(pdf_path)
    c.setTitle(pdf_title)
    c.setAuthor("Việt Nguyễn AI")
    c.setSubject(pdf_subject)

    for idx, img_path in enumerate(files, start=1):
        with Image.open(img_path) as im:
            w, h = im.size
        page_w = w * 72.0 / 150.0
        page_h = h * 72.0 / 150.0
        c.setPageSize((page_w, page_h))
        c.drawImage(img_path, 0, 0, width=page_w, height=page_h)
        if idx in bookmarks_by_page:
            for bm_idx, title in enumerate(bookmarks_by_page[idx]):
                key = f"bm_{idx}_{bm_idx}"
                c.bookmarkPage(key)
                c.addOutlineEntry(title, key, level=0, closed=False)
        c.showPage()

    c.save()
    print(f"Updated PDF with bookmarks: {pdf_path} ({os.path.getsize(pdf_path)//1024} KB)")

if __name__ == "__main__":
    bm_50 = {
        1: ["Câu 1–4: LLM, Token, Tokenization, Embedding"],
        2: ["Câu 5–8: Transformer, Self-attention, Q/K/V"],
        3: ["Câu 9–11: Multi-head Attention, Positional Encoding, Encoder/Decoder"],
        4: ["Câu 12–15: Context Window, Parameters, Feed-Forward Network"],
        5: ["Câu 16–18: Residual Connections, LayerNorm/RMSNorm, Softmax"],
        6: ["Câu 19–21: Logits, Next-Token Generation, Pretraining"],
        7: ["Câu 22–25: Overfitting, Bias vs Variance, Dropout, Learning Rate"],
        8: ["Câu 26–28: Label Smoothing, Transfer Learning, Knowledge Distillation"],
        9: ["Câu 29–31: Batch Normalization, Gradient Clipping, Reinforcement Learning"],
        10: ["Câu 32–34: Confusion Matrix, Bias-Variance Tradeoff, Cross-Validation"],
        11: ["Câu 35–37: Classification vs Regression, Decision Tree, Ensemble Learning"],
        12: ["Câu 38–40: Regularization (L1/L2), Bias-Variance Decomposition, SVM"],
        13: ["Câu 41–43: KNN, Naive Bayes, PCA"],
        14: ["Câu 44–47: Overfitting, Confusion Matrix, Bagging vs Boosting, Gradient Descent"],
        15: ["Câu 48–50: Dimensionality Reduction, Bias-Variance Chart, Cross-Validation Types"],
    }
    build_pdf_with_bookmarks(
        folder_name="images_50_cau_hoi_ai_ml",
        pdf_filename="Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf",
        pdf_title="Cẩm Nang Phỏng Vấn AI/ML Tiếng Việt Với 50 Câu Hỏi & Khái Niệm Cốt Lõi",
        pdf_subject="Cẩm nang tổng hợp 50 câu hỏi phỏng vấn AI/ML thường gặp nhất",
        bookmarks_by_page=bm_50,
    )

    bm_26 = {
        1: ["Câu 1–2: Giới thiệu bản thân & Biết đến vị trí qua đâu"],
        2: ["Câu 3–4: Hiểu biết về công ty & Vì sao ứng tuyển"],
        3: ["Câu 5–7: Vì sao nên tuyển bạn, Lý do rời công ty cũ, Điểm mạnh"],
        4: ["Câu 8–9: Xử lý thử thách/xung đột & Mức lương mong muốn"],
        5: ["Câu 10–11: Vì sao muốn làm việc ở đây & Công việc mơ ước"],
        6: ["Câu 12–13: Vì sao nghỉ việc trước đây & Đang phỏng vấn ở đâu khác"],
        7: ["Câu 14–15: Điểm yếu lớn nhất & Môi trường làm việc yêu thích"],
        8: ["Câu 16–17: Bất đồng quan điểm trong công việc & Mục tiêu 5 năm tới"],
        9: ["Câu 18–19: Lý do chuyển hướng sự nghiệp & Kể về một lần thất bại"],
        10: ["Câu 20: Sếp và đồng nghiệp miêu tả bạn như thế nào"],
        11: ["Câu 21–23: Xử lý áp lực, Câu hỏi tính cách, Đề xuất cải thiện cho công ty"],
        12: ["Câu 24–25: Dự định cá nhân & Sở thích ngoài công việc"],
        13: ["Câu 26: Thương lượng mức lương mong muốn"],
    }
    build_pdf_with_bookmarks(
        folder_name="images_26_cau_hoi_phong_van",
        pdf_filename="Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf",
        pdf_title="Top 26 Câu Hỏi Phỏng Vấn Xin Việc Thường Gặp Và Câu Trả Lời Mẫu",
        pdf_subject="Bộ tài liệu tổng hợp 26 câu hỏi phỏng vấn xin việc thường gặp và câu trả lời mẫu",
        bookmarks_by_page=bm_26,
    )
