/** 5 JD mẫu tự viết cho vị trí AI/ML Intern/Fresher (mỗi JD 600–1500 ký tự, không tên công ty thật). */

export interface SampleJd {
  id: string;
  title: string;
  roleTag: string;
  content: string;
}

export const SAMPLE_JDS: readonly SampleJd[] = [
  {
    id: "ml-engineer",
    title: "AI/ML Engineer Intern",
    roleTag: "Học máy ứng dụng",
    content: `Vị trí: AI/ML Engineer Intern (Fresher)

Mô tả công việc:
- Tham gia xây dựng, huấn luyện và đánh giá các mô hình học máy có giám sát cho bài toán phân loại, hồi quy và xếp hạng trên dữ liệu dạng bảng và văn bản.
- Thực hiện làm sạch dữ liệu, xử lý giá trị thiếu, cân bằng lớp và thiết kế đặc trưng (feature engineering) tránh rò rỉ dữ liệu (data leakage).
- Thiết lập pipeline đánh giá chuẩn bằng cross-validation, theo dõi chỉ số Precision, Recall, F1, ROC-AUC và phân tích lỗi trên tập kiểm thử.
- Tối ưu hóa mô hình nền (baseline) trước khi thử nghiệm các kiến trúc phức tạp hơn bằng PyTorch hoặc scikit-learn.
- Phối hợp đóng gói mô hình thành API phục vụ suy luận thời gian thực.

Yêu cầu:
- Sinh viên năm cuối hoặc mới tốt nghiệp ngành CNTT, Khoa học Dữ liệu, Toán Tin.
- Thành thạo Python, NumPy, Pandas, scikit-learn và có kinh nghiệm cơ bản với PyTorch.
- Hiểu rõ hiện tượng overfitting, regularization, bias-variance tradeoff và cách chọn hàm mất mát phù hợp.
- Biết sử dụng Git, viết code sạch và có ít nhất 1 dự án thực tế về Machine Learning.`,
  },
  {
    id: "nlp-llm",
    title: "NLP / LLM Engineer Intern",
    roleTag: "NLP & RAG",
    content: `Vị trí: NLP / LLM Engineer Intern (Fresher)

Mô tả công việc:
- Nghiên cứu và phát triển hệ thống hỏi đáp tài liệu nội bộ ứng dụng kiến trúc RAG (Retrieval-Augmented Generation).
- Thiết kế chiến lược chia đoạn văn bản (chunking), kết hợp tìm kiếm dày đặc (dense embedding) và từ khóa (BM25), đánh giá chất lượng truy xuất bằng Recall@k và MRR.
- Viết và tinh chỉnh prompt có cấu trúc (structured output JSON), thiết lập kiểm tra đầu ra và hạn chế hiện tượng bịa thông tin (hallucination).
- Thử nghiệm tinh chỉnh nhẹ mô hình ngôn ngữ bằng LoRA/QLoRA trên tập dữ liệu nhỏ và đo độ trễ suy luận.

Yêu cầu:
- Nắm vững kiến thức nền tảng về NLP: tokenization, TF-IDF, word embeddings, kiến trúc Transformer và cơ chế self-attention.
- Có kinh nghiệm lập trình Python, PyTorch và thư viện Hugging Face Transformers.
- Hiểu cách đánh giá mô hình sinh văn bản và phân biệt được khi nào nên dùng prompt engineering, RAG hay fine-tuning.
- Đọc hiểu tài liệu kỹ thuật tiếng Anh tốt, ưu tiên ứng viên từng làm dự án chatbot hoặc tìm kiếm ngữ nghĩa.`,
  },
  {
    id: "computer-vision",
    title: "Computer Vision Engineer Intern",
    roleTag: "Thị giác máy tính",
    content: `Vị trí: Computer Vision Engineer Intern (Fresher)

Mô tả công việc:
- Phát triển mô hình phát hiện vật thể (object detection), phân loại ảnh và OCR cho bài toán kiểm tra chất lượng và trích xuất thông tin từ tài liệu.
- Tiền xử lý ảnh, xây dựng pipeline tăng cường dữ liệu (data augmentation) bằng OpenCV và Albumentations phù hợp với phân bố dữ liệu thực tế.
- Huấn luyện và tinh chỉnh các mô hình CNN hoặc Vision Transformer bằng PyTorch, phân tích đường cong loss và ma trận nhầm lẫn.
- Đo tốc độ suy luận (FPS, latency) và thử nghiệm lượng tử hóa hoặc xuất ONNX để giảm kích thước mô hình khi triển khai.

Yêu cầu:
- Có kiến thức vững về mạng nơ-ron tích chập (CNN): convolution, pooling, residual connection, batch normalization.
- Hiểu các chỉ số đánh giá trong Computer Vision như IoU, mAP, Precision-Recall và hàm mất mát phổ biến (Cross-Entropy, Focal Loss).
- Thành thạo Python, PyTorch, OpenCV; biết xử lý mất cân bằng dữ liệu và tránh rò rỉ dữ liệu giữa tập train và validation.
- Có dự án cá nhân hoặc đồ án về nhận dạng ảnh, phát hiện đối tượng hoặc OCR.`,
  },
  {
    id: "data-scientist",
    title: "Data Scientist Intern",
    roleTag: "Khoa học dữ liệu",
    content: `Vị trí: Data Scientist Intern (Fresher)

Mô tả công việc:
- Thu thập, khám phá dữ liệu (EDA) và phát hiện bất thường từ dữ liệu hành vi người dùng và giao dịch quy mô vừa.
- Xây dựng mô hình dự báo rời bỏ (churn prediction) và phân khúc khách hàng bằng các thuật toán cây quyết định, Gradient Boosting (XGBoost/LightGBM) và clustering.
- Thiết kế và phân tích thử nghiệm A/B testing, kiểm định giả thuyết thống kê và giải thích kết quả bằng ngôn ngữ kinh doanh rõ ràng.
- Phối hợp với nhóm kỹ sư để chuyển đổi chỉ số kỹ thuật thành chỉ số tác động sản phẩm (product metrics).

Yêu cầu:
- Nền tảng tốt về xác suất thống kê: phân phối chuẩn, p-value, khoảng tin cậy, kiểm định giả thuyết và suy luận nhân quả cơ bản.
- Thành thạo SQL để truy vấn tổng hợp dữ liệu phức tạp, cùng Python (Pandas, NumPy, scikit-learn, Matplotlib).
- Hiểu cách tách tập dữ liệu theo thời gian cho bài toán dự báo và tránh rò rỉ thông tin tương lai.
- Có tư duy sản phẩm, biết đặt câu hỏi làm rõ mục tiêu bài toán trước khi chọn thuật toán.`,
  },
  {
    id: "mlops",
    title: "MLOps / AI Platform Intern",
    roleTag: "Vận hành mô hình AI",
    content: `Vị trí: MLOps / AI Platform Intern (Fresher)

Mô tả công việc:
- Xây dựng dịch vụ suy luận mô hình AI bằng FastAPI, tối ưu thời gian phản hồi, quản lý hàng đợi tác vụ nền và kiểm soát bộ nhớ trong môi trường container.
- Thiết lập quy trình đóng gói Docker đa tầng (multi-stage build), quản lý phiên bản dữ liệu/mô hình và tự động hóa kiểm thử qua CI/CD.
- Giám sát sức khỏe dịch vụ AI: độ trễ p95, tỷ lệ lỗi, mức dùng RAM/CPU, phát hiện trôi dữ liệu (data drift) và suy giảm chất lượng đầu ra sau khi phát hành.
- Phối hợp nhóm phát triển chuẩn hóa cấu hình môi trường, bảo mật khóa API và kiểm soát chi phí gọi mô hình.

Yêu cầu:
- Thành thạo Python, có kinh nghiệm viết REST API (FastAPI hoặc Flask) và hiểu cơ bản về lập trình bất đồng bộ (async/await).
- Biết sử dụng Docker, Docker Compose, Linux cơ bản và làm việc với cơ sở dữ liệu quan hệ (PostgreSQL).
- Hiểu vòng đời triển khai mô hình ML: từ huấn luyện, đóng gói, kiểm thử hồi quy đến giám sát sau deploy.
- Có tinh thần cẩn trọng về bảo mật, logging sạch và không để lộ thông tin nhạy cảm trong hệ thống.`,
  },
];
