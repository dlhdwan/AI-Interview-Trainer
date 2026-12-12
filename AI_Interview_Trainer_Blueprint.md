# PROJECT BLUEPRINT: AI Interview Trainer
> **An Agentic RAG System for Technical Interview Simulation & Personalized Training (AI/ML Intern & Fresher)**
> *Phiên bản 2 — quy trình phỏng vấn cố định, rubric theo chủ đề, bổ sung voice pipeline, state bền vững và mini-eval.*
> *Cập nhật 2026-11-05 — làm thành sản phẩm deploy cho người dùng thật, đi theo MVP rồi cập nhật dần: giao diện React + backend FastAPI, triển khai trên GCP (chi tiết ở `docs/deployment.md`), MVP chưa có bước dọn transcript riêng, bổ sung các ý về liêm chính nội dung, chống thiên vị và đo mức hài lòng.*

---

## 1. Mục tiêu Dự án (Project Objectives)

1. **Phục vụ luyện phỏng vấn thực chiến (Core Product):**
   - Giả lập buổi phỏng vấn sát thực tế: **AI hiển thị câu hỏi bằng Text — Ứng viên trả lời trực tiếp bằng Giọng nói (Voice / Speech-to-Text)**, xoáy sâu vào **Project do ứng viên mô tả + Kỹ năng ứng viên khai + Kiến thức kỹ thuật theo JD** (ML, DL, PyTorch, GenAI, Data Pipelines).
   - Dùng **một quy trình phỏng vấn cố định** (xem mục 2.3) thay vì cố gắng bắt chước phong cách riêng của từng công ty.
   - Sau buổi phỏng vấn, xuất **Báo cáo đánh giá chi tiết**: điểm mạnh, điểm yếu, các bẫy kỹ thuật mắc phải, nhận xét tư duy sản phẩm (*Product Thinking*) và chỉnh sửa văn phong trả lời. *(Tạo học liệu ôn tập sau phỏng vấn là tính năng nâng cao ở giai đoạn sau).*
2. **Đáp ứng trực tiếp JD Thực tập (Bosch Digital Academy):**
   - *"Research and prototype GenAI applications for digital learning, simulation, and content generation."*
   - *"Support the development of interactive modules for Digital Academy platforms (e.g., e-learning, virtual labs, AI tutors)."*
   - *"Experience with prompt engineering or fine-tuning AI models."*
   - *"Assist in collecting, cleaning, preprocessing... Work with data pipelines."*

| Trụ cột trong JD | Hiện thực hóa trong AI Interview Trainer |
| :--- | :--- |
| **Content Generation** | Phân tích `JD` + `CV` (dự án và kỹ năng lấy từ CV), kết hợp **câu hỏi có sẵn** và **sinh câu hỏi mới từ tri thức bộ đề mẫu (`interview_bank`)** để lập **mục tiêu từng giai đoạn, câu mở đầu (seed) và Hidden Rubric theo chủ đề**. |
| **Simulation** | Giả lập phòng phỏng vấn có trạng thái (**Context-Isolated 2-Agent Simulation**): AI hỏi bằng Text, ứng viên trả lời bằng **Giọng nói**. AI hỏi xoáy **tối đa 2 lượt/câu chính** và tự quyết định dừng khi đã đủ tín hiệu. |
| **Evaluation & Feedback** | Chấm điểm tách bạch (`Keys` $-$ `Traps`) theo từng chủ đề, phân tích điểm mạnh/yếu, đánh giá ngầm **Product Thinking** (báo cáo riêng, không cộng vào điểm kỹ thuật) và chuẩn hóa văn phong (**Communication & STAR Polish**). |

---

## 2. Đầu vào (Inputs), Đầu ra (Outputs) & Quy trình Phỏng vấn

### 2.1. Đầu vào từ Ứng viên
1. **Target JD (Bắt buộc):** Nội dung mô tả công việc vị trí AI/ML/Data Science (Text). Có sẵn 5–10 **JD mẫu tự viết** (ví dụ AI Intern NLP, ML Fresher, Data Engineer Intern) để ứng viên chưa có JD chọn nhanh; các JD mẫu này cũng dùng cho eval và demo.
2. **CV File (Bắt buộc, chốt 2026-12-04):** Nguồn duy nhất của **project và skills** (không còn ô Project Pitch và ô Skills). Nhận 3 định dạng, nhận diện theo **nội dung file** (magic bytes), không tin đuôi file: **PDF có lớp chữ**, **Word `.docx`**, **LaTeX `.tex`** (một file, UTF-8, có `\documentclass` hoặc `\begin{document}`; lệnh `\input` file con không được hỗ trợ). `.doc` đời cũ và PDF scan bị từ chối kèm hướng dẫn. Tối đa 5 MB; PDF tối đa 10 trang; DOCX bị chặn zip bomb (tổng giải nén ≤ 20 MB, ≤ 1.000 entry). Hệ thống chỉ trích **project và skills**, **bỏ toàn bộ thông tin cá nhân** (họ tên, email, số điện thoại, địa chỉ...) trước khi đưa vào LLM, xử lý hoàn toàn trong RAM và **không lưu file CV**. CV không đọc được hoặc không có dự án kỹ thuật nào thì `POST /sessions` trả lỗi 422 ngay để ứng viên gửi lại; không bao giờ tạo phiên với hồ sơ rỗng. Mỗi ca lỗi CV có mã riêng và trả HTTP 422 kèm thông điệp hướng dẫn gửi lại: `cv_required` (thiếu CV), `cv_unsupported_format`, `cv_legacy_doc` (.doc đời cũ hoặc Word đặt mật khẩu), `cv_too_large`, `cv_too_many_pages` (PDF > 10 trang), `cv_unreadable` (file hỏng, zip bomb), `cv_encrypted` (PDF đặt mật khẩu), `cv_no_text_layer` (PDF scan), `cv_empty` (không có chữ), `cv_no_projects` (CV không có dự án kỹ thuật).
   > 📝 **Ghi chú cho lúc build UI:** trên màn hình nhập liệu, hiển thị ngay bên cạnh ô CV **thông báo quyền riêng tư** (nội dung ở mục 9).
3. **Ngôn ngữ (Tùy chọn):** hai công tắc **EN / VI** độc lập. **Phần HR** (bước 1 giới thiệu bản thân & trình bày project, và bước 6 tình huống), mặc định Tiếng Anh. **Phần Technical** (bước 2 đến 5: đào sâu Project, Skills, Technical, kiểm tra độ phủ JD), mặc định Tiếng Việt (chốt 2026-12-04, thay luật cũ "bước 1 luôn bằng Tiếng Anh").
4. **Phương thức trả lời:** **AI ra câu hỏi dạng Text — Ứng viên trả lời bằng Giọng nói (Voice $\rightarrow$ Speech-to-Text)**, kèm tùy chọn nhập text thay thế.
5. **Đồng ý ghi âm và xử lý dữ liệu (Bắt buộc):** ô xác nhận trước khi bắt đầu, kèm link tới trang chính sách quyền riêng tư (nội dung ở mục 9).

### 2.2. Đầu ra của Hệ thống
1. **Live Interview Session:** Phiên phỏng vấn mức **Intern / Fresher**, hỏi sâu vào bản chất kỹ thuật, theo quy trình cố định ở mục 2.3.
2. **Detailed Post-Interview Evaluation Report:**
   - **Technical Score & Breakdown:** Điểm từng chủ đề kèm `Matched Keys`, `Triggered Traps` và nhãn nguồn rubric (`reviewed` đã duyệt tay vs. `generated` sinh tự động); điểm tổng hợp theo trọng số từng phần.
   - **Strengths, Weaknesses & Actionable Improvement Plan.**
   - **Bản đồ khớp JD (JD Fit Map):** mỗi mục trong `jd_requirements` được gắn một trạng thái: *trả lời vững*, *trả lời còn yếu*, *chưa được hỏi tới*, hoặc *hồ sơ chưa thể hiện*. Dữ liệu lấy từ bước tách nhu cầu ở Pha 1 và kết quả chấm ở Pha 3, không tốn thêm lời gọi LLM. *(Gợi ý viết lại bullet point cho CV là tính năng **sau MVP**, xem mục 7, vì đó là phần sinh nội dung mới dễ bịa nhất.)*
   - **Product Thinking Assessment:** Chấm ngầm xuyên suốt, tổng hợp thành **một mục nhận xét riêng** ở cuối báo cáo. *Không cộng vào Technical Score.*
   - **Interview Style & Communication Polish:** Đánh giá cách diễn đạt **trên transcript** (mạch lạc, súc tích, thuật ngữ) và viết lại câu trả lời mẫu theo cấu trúc STAR. *(Không đo tốc độ nói hay từ đệm trừ khi bật word-level timestamps.)* **Nguyên tắc liêm chính:** bản viết lại chỉ sắp xếp lại những gì ứng viên đã nói; chỗ còn thiếu để trống dạng `[bổ sung số liệu của bạn]`, không tự điền thành tích. Code kiểm tra mọi con số và tên riêng trong bản viết lại phải có trong câu trả lời gốc.
   - **Responsible AI Disclaimer:** Lưu ý kết quả đánh giá chỉ mang tính huấn luyện tham khảo, không đảm bảo kết quả tuyển dụng thực tế.
   - **Thông tin phiên bản:** báo cáo ghi phiên bản prompt, model và ngân hàng câu hỏi đã dùng, để biết vì sao điểm thay đổi giữa các lần.
3. **Khảo sát mức hài lòng (CSAT):** sau khi xem báo cáo, ứng viên chấm 1–5 sao và góp ý ngắn (tùy chọn). Phản hồi lưu ẩn danh, không gắn với phiên (xem mục 9).

### 2.3. Quy trình Phỏng vấn Cố định (6 bước)

| # | Bước | Nội dung | Nguồn câu hỏi |
|:-:|:---|:---|:---|
| 1 | **Giới thiệu bản thân + Project** | Ứng viên giới thiệu bản thân và trình bày project, theo ngôn ngữ phần HR (mặc định Tiếng Anh). | Seed do Agent 1 tạo từ dự án trong CV |
| 2 | **Đào sâu Project** | Hỏi data, chia tập train/val/test, leakage, lý do chọn model/loss/metric, debug, failure case. | Sinh theo câu trả lời (Agent 2) + `project_probing_patterns.json` |
| 3 | **Hỏi theo Skills** | Skills ứng viên khai có gì thì hỏi đó. | Seed theo skill (Agent 1) + hỏi xoáy (Agent 2) |
| 4 | **Technical** | Kiến thức nền tảng và nâng cao theo JD. | `concept_questions.json` + câu sinh mới |
| 5 | **Kiểm tra độ phủ JD** | Chỉ hỏi thêm những yêu cầu JD mà các bước trước **chưa phủ**. Nếu đã phủ đủ thì bỏ qua. | Câu bổ sung theo mục JD còn thiếu |
| 6 | **Tình huống** | Đặt tình huống thực tế (dữ liệu nhiễu, latency, chi phí, lỗi khi triển khai). | Seed do Agent 1 tạo |

**Nguyên tắc dừng:** không cố định số câu. Buổi phỏng vấn kết thúc khi đủ tín hiệu (xem 5.4), có **trần cứng 10 câu chính** (`MAX_MAIN_QUESTIONS`). Mặc định không đặt trần thời gian; người vận hành có thể bật bằng `INTERVIEW_TIME_LIMIT_MINUTES` (5–180 phút).

---

## 3. Thiết kế Kho Tri Thức Phỏng Vấn (`data/interview_bank/` — RAG Knowledge Base)

Hệ thống dùng bộ tài liệu phỏng vấn thực chiến làm **Nguồn Tri Thức RAG trung tâm**. Hệ thống **vừa lấy trực tiếp câu hỏi có sẵn**, **vừa dùng tri thức và phong cách đặt bẫy của bộ đề làm Few-Shot** để sinh thêm câu hỏi mới.

- **4 File PDF Note Phỏng Vấn Gốc** (và thư mục `source_notes_and_images/`):
  1. `AI_Engineer_Interview_Notes.pdf` (17 trang): LLM Fundamentals, Prompt Engineering, RAG, AI Agents, Fine-tuning vs. RAG, Evaluation & Production, AI System Design.
  2. `Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf` (15 trang): 50 câu nền tảng ML/DL.
  3. `Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf` (13 trang): 26 câu giới thiệu bản thân, hành vi/tình huống.
  4. `RAG-Architectures-for-AI-Engineers.pdf` (41 trang): 8 kiến trúc RAG (Naive, Multimodal, HyDE, Corrective, Graph, Hybrid, Adaptive, Agentic), mỗi chương có Interview Anchor, Core Pipeline, câu hỏi–đáp và cheatsheet. **Có lớp văn bản**, trích bằng PyMuPDF; nội dung bản quyền nên chỉ nằm trong index private, không commit.
- ⚠️ **Lưu ý quan trọng:** 3 PDF đầu **chỉ chứa ảnh, không có lớp văn bản** (đã kiểm tra: 0 ký tự trích được). Không thể đọc bằng PyMuPDF trực tiếp. Cần bước **OCR / LLM Vision** để chép từng trang ra markdown trước khi làm bất cứ việc gì khác.
- **Các file JSON & Index chuẩn hóa:**
  1. **`concept_questions.json`:** Đúc kết từ 3 PDF theo mảng (`ML_Fundamentals`, `DL_PyTorch`, `NLP_LLM`, `GenAI_RAG_Agents`, `Data_Pipeline`, `Behavioral`) và cấp độ (`fundamental` / `advanced`). Mỗi câu lưu: `question`, `difficulty_tier`, `topic`, `must_have_keys` (kèm điểm), `red_flags` (kèm mức phạt).
  2. **`project_probing_patterns.json`:** Khuôn mẫu hỏi xoáy vào project: Data & Leakage, Model & Baseline, Loss & Metric, Failure Case & Practicality.
- **Quy trình tạo dữ liệu (Giai đoạn 1):** OCR/Vision $\rightarrow$ markdown $\rightarrow$ LLM soạn nháp JSON (câu hỏi, tier, keys, traps) $\rightarrow$ **người duyệt lại**. Các PDF chỉ là note hỏi đáp, **không có sẵn keys/traps**, nên đây là phần tốn công nhất. Keys sai sẽ làm chấm điểm sai, vì vậy bước duyệt là bắt buộc. **MVP: 30–40 câu chất lượng cao**, mở rộng sau.
- *(Mở rộng Phase 2: thư mục `data/reference_books/` giữ làm nguồn cho module Ôn tập sau phỏng vấn.)*

---

## 4. Kiến trúc 2 AI Agents Độc Lập Bộ Nhớ (Context-Isolated 2-Agent Architecture)

Điểm cốt lõi là **cô lập bộ nhớ và cache** giữa **Ra đề / Chấm thi (Agent 1)** và **Phỏng vấn trực tiếp (Agent 2)**.

1. **Agent 1 — `Planner, Rubric & Evaluator Agent` (giữ RAG & đáp án ngầm):**
   - **Pha 1 — Lập kế hoạch & niêm phong (Pre-interview):** Phân tích `JD`, `CV` (đã ẩn thông tin cá nhân; project và skills trích từ CV), `Language`. Tạo:
     1. **`jd_requirements`:** danh sách yêu cầu của JD dạng checklist (thông tin công khai).
     2. **`stage_plan`:** mục tiêu từng bước trong 6 bước, câu **seed** mở đầu cho bước 1, 3, 6, và danh sách project/skills (từ CV).
     3. **`probe_hints`:** gợi ý trung tính cho Agent 2 về **chủ đề cần đào sâu** (không chứa đáp án hay bẫy).
     4. **Hidden Rubric theo chủ đề (`topic_rubrics`):** mỗi chủ đề (ví dụ data leakage, loss/metric, RAG, LoRA) có `core_technical_truth`, `common_misconceptions_traps`, `must_have_keys`. **Lưu cô lập trong State của Agent 1, không truyền cho Agent 2.**
     5. **Kiểm tra độ phủ lần 1:** đối chiếu các câu seed và chủ đề đã lập với `jd_requirements`; mục nào thiếu thì bổ sung câu seed.
   - **Pha 3 — Mở niêm phong & Chấm điểm (Post-interview):** Nhận transcript, **gán từng cặp hỏi–đáp (kể cả câu hỏi vặn) vào chủ đề rubric**, chấm **từng chủ đề** rồi tổng hợp (xem 5.5). Có thể tra `interview_bank` để đối chiếu kiến thức chuẩn.
2. **Agent 2 — `Isolated Interviewer & Prober Agent` (cô lập cache/memory):**
   - **Pha 2 — Phỏng vấn trực tiếp:** Chỉ nhận `jd_requirements`, `stage_plan` (mục tiêu + seed), `probe_hints`, thông tin Project/Skills/JD, ngôn ngữ. **Không biết rubric.**
   - Chạy 6 bước, tự sinh câu hỏi tiếp theo theo câu trả lời, hỏi xoáy tối đa 2 lượt/câu, theo dõi **bảng độ phủ JD** và **trạng thái từng chủ đề** (vững / yếu / chưa rõ) để quyết định dừng.

```mermaid
flowchart TD
    Input["Inputs:<br/>1. Target JD<br/>2. CV (bắt buộc: PDF, DOCX hoặc TEX; đã ẩn PII)<br/>3. Ngôn ngữ phần HR và phần Technical (EN / VI)"] --> Agent1_Plan

    subgraph Agent1_Scope["AGENT 1: Planner, Rubric & Evaluator (Grading Brain)"]
        direction TB
        Agent1_Plan["Pha 1: Trích JD requirements, project & skills<br/>Lập stage plan + seed + probe_hints<br/>Kiểm tra độ phủ lần 1"]
        Bank[("interview_bank/ RAG<br/>(OCR từ 3 PDF + JSON câu hỏi & bẫy)")]
        SecretRubric[("🔒 Sealed Hidden Rubric theo chủ đề<br/>(Keys, Traps)<br/>Chỉ Agent 1 được đọc")]

        Bank <-->|"Câu có sẵn & few-shot"| Agent1_Plan
        Agent1_Plan -->|"Lưu ngầm (PostgreSQL sealed)"| SecretRubric

        Agent1_Eval["Pha 3: Gán hỏi–đáp vào chủ đề<br/>Chấm từng chủ đề -> Tổng hợp<br/>Điểm mạnh/yếu + Product Thinking + Văn phong"]
        SecretRubric -->|"Mở niêm phong để chấm"| Agent1_Eval
        Bank <-->|"Đối chiếu kiến thức chuẩn"| Agent1_Eval
    end

    Agent1_Plan ==>|"Chỉ truyền: jd_requirements + stage_plan + seed +<br/>probe_hints + Project/Skills/JD context + ngôn ngữ<br/>(KHÔNG truyền Rubric)"| Agent2_Interview

    subgraph Agent2_Scope["AGENT 2: Isolated Interviewer & Prober"]
        direction TB
        Agent2_Interview["Pha 2: Chạy 6 bước, hiển thị câu hỏi (Text)"]
        User(["🎙️ Ứng viên trả lời bằng Giọng nói<br/>VAD trên trình duyệt -> STT + glossary"])
        Tracker{"Bảng theo dõi:<br/>Độ phủ JD + trạng thái chủ đề<br/>(vững / yếu / chưa rõ)<br/>Đủ tín hiệu chưa?"}

        Agent2_Interview --> User
        User --> Tracker
        Tracker -->|"Chưa đủ: hỏi xoáy (tối đa 2 lượt/câu)<br/>hoặc hỏi thêm mục JD còn thiếu"| Agent2_Interview
    end

    Tracker ==>|"Đủ tín hiệu hoặc chạm trần 10 câu chính<br/>(trần thời gian: tùy chọn)<br/>Gửi Transcript (đã ẩn PII)"| Agent1_Eval

    Agent1_Eval --> Output["Báo cáo Kết quả Chi tiết:<br/>1. Điểm theo chủ đề (Keys vs. Traps) & tổng hợp<br/>2. Điểm mạnh, Điểm yếu & Hướng cải thiện<br/>3. Product Thinking (mục riêng)<br/>4. Văn phong Phỏng vấn (STAR)"]
```

---

## 5. Các Cơ chế Kỹ thuật Cốt lõi (Core Engineering Mechanisms)

### 5.1. "Hybrid Question Sourcing & Reverse Rubric Generation" (Agent 1 — Pha 1)
- **Chọn & sinh:** tái sử dụng câu hỏi tinh hoa trong `interview_bank` cho chủ đề JD đã có sẵn; với yêu cầu đặc thù của JD, project hoặc skills của ứng viên thì dùng bộ đề làm **Few-Shot & RAG Knowledge** để sinh câu mới.
- **Đơn vị rubric là chủ đề**, không phải từng câu, vì câu hỏi tiếp theo của Agent 2 được sinh lúc phỏng vấn. Với mỗi chủ đề, điền Pydantic Schema theo thứ tự ngược:
  1. `core_technical_truth` *(giữ kín tại Agent 1)*
  2. `common_misconceptions_traps` *(giữ kín)*
  3. `must_have_keys` kèm điểm, **tổng điểm các key của một chủ đề được chuẩn hóa về 10** *(giữ kín)*
  4. `payload_for_agent2`: chỉ gồm tên chủ đề, bước (một trong 6 bước ở mục 2.3; bước Technical kèm mức `fundamental` / `advanced`), câu seed (nếu có) và `probe_hints`. *(Không lộ tiêu chí chấm hay Product Thinking.)*
- **Từ JD và CV ra truy vấn (Decompose-then-Retrieve):** không bao giờ đem nguyên JD hay CV đi tìm kiếm, vì một văn bản dài nhiều ý sẽ tạo truy vấn bị "loãng". Agent 1 dùng một lời gọi LLM có schema để tách JD và CV (dự án, kỹ năng) thành từng **nhu cầu kiểm tra** (mỗi nhu cầu đúng một ý, kèm câu trích làm bằng chứng, chủ đề, mức độ, mức ưu tiên) và viết **2–3 truy vấn ngắn song ngữ Việt/Anh** cho mỗi nhu cầu. Code loại nhu cầu có câu trích không thật sự nằm trong đầu vào (chặn ý bịa) và gộp nhu cầu trùng.
- **Dùng lại hay sinh mới:** mỗi truy vấn chạy hybrid search (BM25 + embedding, gộp bằng RRF) lấy top-k. Vì điểm RRF không phải độ liên quan tuyệt đối, việc chọn **dùng lại** câu đã duyệt hay **sinh mới** do LLM quyết định (kèm một ngưỡng cosine tối thiểu). Nhu cầu không thuộc nhóm chủ đề nào được gắn `Other` và tìm trên toàn kho; không có câu khớp thì sinh câu mới, lấy câu gần nhất trong kho làm ví dụ mẫu. **Kho câu hỏi không phải điều kiện để hệ thống chạy:** kho rỗng thì mọi rubric là `generated`; kho càng nhiều câu đã duyệt thì độ tin cậy khi chấm càng cao. Chi tiết ở `docs/TECHNICAL_DESIGN.md` Bước 1 và Bước 3.

### 5.2. "Context-Isolated Probing" (Agent 2 — Pha 2)
Agent 2 phân tích câu trả lời như một Senior Engineer, tập trung xem ứng viên **có thật sự nắm cơ bản hay chỉ nhớ thuật ngữ**. Nếu trả lời hời hợt, mâu thuẫn hoặc có dấu hiệu học vẹt, và số lượt hỏi vặn **< 2**, Agent 2 hỏi vặn bằng 1 trong **5 Đòn**:
1. *Fundamental Drill-Down:* giải thích bản chất toán học, ý nghĩa tham số.
2. *Counter-Example:* đưa con số/trường hợp làm lộ mâu thuẫn.
3. *Constraint Change:* đổi giả định dữ liệu (ít mẫu, lệch nhãn) hoặc tài nguyên.
4. *Ablation Probe:* bỏ một thành phần/bước thì sao.
5. *Practical Scenario Check:* dữ liệu nhiễu, latency thấp, giới hạn chi phí.

Agent 2 dùng `probe_hints` để biết nên đào chủ đề nào, nhưng không có đáp án; việc phán đoán "vững / yếu" chỉ là đánh giá sơ bộ của Agent 2, việc chấm chính thức do Agent 1 làm.

### 5.3. Kiểm tra Độ phủ JD (hai lớp)
- **Lớp 1 — lúc soạn đề (Agent 1):** đối chiếu các seed và chủ đề đã lập với `jd_requirements`, bổ sung câu cho mục thiếu.
- **Lớp 2 — lúc phỏng vấn, trước bước 5 (Agent 2):** Agent 2 giữ `jd_requirements` (thông tin công khai, không lộ rubric) và đối chiếu với **các câu đã hỏi thực tế, kể cả câu hỏi vặn**. Một mục chỉ được tính là **đã phủ** khi ứng viên **đã được hỏi và có trả lời** về mục đó, không chỉ vì mục đó xuất hiện trong câu hỏi. Mục chưa phủ thì hỏi bổ sung; đã phủ đủ thì bỏ qua bước 5.

### 5.4. Tiêu chí "Đủ" để Dừng
- Mỗi **chủ đề** có trạng thái **vững / yếu / chưa rõ**. Chủ đề **đủ tín hiệu** khi hỏi thêm cũng không đổi kết luận (ví dụ trả lời tốt sau một lượt hỏi vặn, hoặc đã rõ là yếu sau khi bị hỏi vặn). Chỉ chủ đề **chưa rõ** mới đáng hỏi tiếp.
- Tối đa **2 lượt hỏi vặn** mỗi câu chính.
- **Dừng khi:** các bước đã xong, mọi yêu cầu JD có ít nhất một câu được trả lời, và không còn chủ đề chưa rõ.
- **Trần cứng:** 10 câu chính (`MAX_MAIN_QUESTIONS`). Trần thời gian tắt mặc định (`INTERVIEW_TIME_LIMIT_MINUTES` để trống); bật khi cần bằng biến môi trường, 5–180 phút.

### 5.5. Chấm điểm Tách bạch & Tổng hợp (Agent 1 — Pha 3)
Agent 1 nhận Transcript, gán từng cặp hỏi–đáp (kể cả hỏi vặn) vào chủ đề rubric, rồi **chấm từng chủ đề riêng**, sau đó mới tổng hợp. Không chấm cả buổi trong một lần.

$$\text{Topic Score} = \min\Big(10,\; \max\big(0,\; \sum(\text{Điểm Key đúng}) - \sum(\text{Điểm phạt dính Bẫy})\big)\Big)$$

- **Tự sửa lỗi:** nếu ứng viên dính bẫy ở lượt đầu nhưng **tự nhận ra và sửa đúng** khi bị hỏi vặn, chỉ bị trừ nhẹ (`-0.5`).
- **Penalty Cap:** nếu mất gốc hoặc dính **Critical Red Flag** và vẫn bảo vệ quan điểm sai sau khi bị hỏi vặn, điểm tối đa của chủ đề đó **không vượt quá 5.0/10**.
- **Điểm tổng hợp = trung bình có trọng số theo bước** (đề xuất, có thể chỉnh): Project 30% · Skills & Technical 40% · JD-gap 15% · Tình huống 15%. Bước giới thiệu không tính điểm kỹ thuật (chỉ đánh giá văn phong).
- **Product Thinking:** chấm ngầm xuyên suốt (đặc biệt ở Project và Tình huống), **báo cáo thành mục riêng, không cộng vào Technical Score.**
- **Chấm chịu được lỗi STT:** chấm theo **ý nghĩa**, không bắt khớp từng chữ với `must_have_keys`. Khi gặp từ lạ nghe giống một thuật ngữ đúng, coi là có thể là lỗi nhận dạng và không trừ điểm. Nếu đã bật sửa thuật ngữ (5.6), đối chiếu bản thô với các chỗ đã sửa khi có chỗ đáng ngờ.

### 5.6. Voice Pipeline (STT)
1. **Mô hình:** Whisper large-v3 (qua Groq hoặc API tương đương); có thể thử Gemini nhận audio. **Chọn bằng benchmark**, không chọn theo cảm tính (xem 8).
2. **Gợi ý ngôn ngữ theo bước:** bước 1 và 6 theo công tắc ngôn ngữ phần HR; bước 2 đến 5 theo công tắc ngôn ngữ phần Technical.
3. **Glossary prompt:** đưa danh sách thuật ngữ (lấy từ kỹ năng, dự án trong CV và JD: PyTorch, LoRA, overfitting, RAG...) vào tham số `prompt` của STT để thiên về nhận đúng các từ này.
4. **Bấm để thu, bấm để dừng** (không streaming liên tục); giới hạn mỗi câu trả lời ~1–2 phút.
5. **Cắt khoảng lặng (VAD) ngay trên trình duyệt** (Silero VAD chạy bằng ONNX) trước khi gửi, để tránh Whisper tự bịa chữ và giảm tải cho server. Server chỉ kiểm tra lại thời lượng tối thiểu.
6. **Dọn lỗi nhận dạng — MVP chưa có bước riêng.** Agent 2 đọc bản transcript từ STT (LLM đọc hiểu được câu có vài lỗi nhận dạng), còn Agent 1 chấm theo quy tắc chịu lỗi STT ở mục 5.5. Bỏ bước này giúp bớt một lời gọi LLM mỗi lượt, nhanh hơn 1–2 giây, và loại hẳn rủi ro model dọn lỡ sửa luôn lỗi kiến thức. **Nếu STT benchmark (mục 8) cho thấy lỗi thuật ngữ nhiều**, nâng cấp bằng cách cho Agent 2 trả thêm trường `term_corrections` (ví dụ `"lo ra" -> "LoRA"`) trong chính lời gọi của nó; code chỉ áp dụng chỗ sửa khi từ gốc có trong bản thô **và** từ mới nằm trong glossary. **Không bao giờ sửa lỗi kiến thức.** Luôn giữ bản thô để Agent 1 đối chiếu.
7. **Hiển thị transcript** để ứng viên liếc qua, **không bắt buộc sửa**. Có ô nhập text thay thế.
8. **Độ trễ:** stream câu trả lời của Agent 2 ra màn hình ngay. Đặt mục tiêu độ trễ mỗi lượt và đo trong mini-eval.

---

## 6. Tech Stack & Cấu trúc Thư mục Dự án (`D:\ai interview trainer`)

### 6.1. Công nghệ sử dụng (Tech Stack)
Chi tiết từng thành phần, thư viện và luồng chạy thật nằm ở `docs/deployment.md`.

- **Ngôn ngữ & Cloud:** Python 3.12, quản lý bằng `uv` (`pyproject.toml` + `uv.lock`). **Làm sản phẩm hoàn chỉnh chạy local trước** (`docker compose`: `interviewer` FastAPI, `evaluator`, frontend React, **PostgreSQL**), rồi mới deploy. **Cloud đã chốt: GCP, region `asia-east1`** (chốt GCP 2026-12-10, đổi sang Đài Loan 2026-12-13): frontend trên **Firebase Hosting** (`<project>.web.app`, rewrite `/api/**` sang Cloud Run), hai dịch vụ **Cloud Run** `interviewer` và `evaluator` đều scale về 0, **Cloud SQL PostgreSQL 17** chỉ Private IP, **Cloud Tasks** đánh thức `evaluator` khi có job và **Cloud Scheduler** gọi dọn dữ liệu mỗi giờ, index RAG và cache embedding nằm trên **GCS** mount vào `evaluator`, BYOK bật mặc định. Mọi phụ thuộc hạ tầng vẫn đi qua cổng trong `src/ports/` (thêm `TaskNotifier`). Hạ tầng dựng bằng **Terraform** (`infra/`), CI bằng **GitHub Actions**, deploy bằng tay; hiện chỉ dựng một môi trường production (database `db-f1-micro`), staging là tùy chọn. Web trên cloud **chỉ mở 8h–24h giờ Việt Nam** (chốt 2026-12-13): ngoài giờ database tắt để tiết kiệm, từ 23h không nhận phiên mới. Chi tiết ở `docs/deployment.md` mục 13.
- **Agentic Workflow & State Isolation:** state machine Python thuần + `Pydantic` (structured output) với **2 Context States tách biệt** (`AcademicPlannerEvaluatorState` cho Agent 1, `IsolatedInterviewSessionState` cho Agent 2). Agent 2 chạy trong dịch vụ `interviewer` (phục vụ từng lượt); Agent 1 chạy trong dịch vụ `evaluator`, nhận việc lập kế hoạch và chấm điểm qua cổng `TaskQueue` (bảng `jobs` trong PostgreSQL ở cả local và cloud, đóng vai outbox; trên GCP thêm Cloud Tasks đánh thức `evaluator` qua endpoint nội bộ). **Rubric niêm phong nằm ở một database PostgreSQL riêng (`sealed`) mà role của dịch vụ `interviewer` không có quyền đọc.**
- **Lưu trạng thái phiên (Session State):** vì container trên cloud là **stateless** (có thể bị tắt khi nghỉ, hoặc có nhiều bản sao chạy cùng lúc), rubric niêm phong và transcript **không được chỉ giữ trong bộ nhớ**. Lưu vào **PostgreSQL** sau mỗi lượt (local chạy trong docker compose; cloud dùng GCP Cloud SQL Private IP), job dọn dữ liệu hết hạn mỗi giờ. Hai database tách biệt: phiên phỏng vấn và `sealed` (rubric, role của `interviewer` không có quyền đọc). **Không dùng SQLite cục bộ**. Số bản sao tối đa đặt theo ngân sách (state đã nằm hết ở PostgreSQL). MVP để `min-instances=0` cho cả hai dịch vụ (chấp nhận khởi động lạnh); khi có người dùng thật thường xuyên thì cân nhắc `min-instances=1` cho `interviewer`.
- **Voice Input (STT):** gọi qua port `SpeechToText`; ứng viên là Whisper large-v3 qua API hoặc tương đương, **chốt bằng benchmark** (mục 8). VAD chạy trên trình duyệt. Quy trình ở 5.6.
- **LLM API & Model Routing:** provider **Gemini** (Gemini API); STT **Whisper large-v3 qua Groq**. Tên model cấu hình qua `.env` (`AGENT1_MODEL`, `AGENT2_MODEL`, `EXTRACTOR_MODEL`). Mọi lời gọi vẫn đi qua port `LLMClient` theo vai, nên đổi provider chỉ cần thêm adapter:
  - **Agent 1 (lập kế hoạch, chấm điểm):** model mạnh về đọc RAG context, sinh JSON Schema và suy luận chấm điểm.
  - **Agent 2:** model phản xạ hội thoại tự nhiên, nhanh, hỏi xoáy sắc bén.
  - **Trích xuất (CV, tách nhu cầu từ JD):** model nhỏ, rẻ, nếu đo thấy đủ chất lượng.
- **Document Parsing & RAG:** **OCR / LLM Vision** cho 3 PDF dạng ảnh; `PyMuPDF` cho CV dạng PDF (mở từ bytes trong bộ nhớ), `python-docx` (MIT) cho CV `.docx`, `pylatexenc` (MIT) cho CV `.tex`, và `PyMuPDF` cho PDF thứ 4 có lớp văn bản; embedding chạy local bằng `fastembed` (ONNX Runtime, mặc định `Xenova/bge-m3` INT8 ~570 MB); RAG nhẹ bằng `numpy` (embedding) + `rank_bm25`, gộp bằng RRF; index không đóng vào ảnh Docker mà mount chỉ-đọc vào `evaluator` (local: volume; GCP: bucket GCS). Ảnh `interviewer` không cài `fastembed`. Thay cho FAISS/ChromaDB vì kho dưới 500 mẩu.
- **Ẩn PII:** regex + Presidio (tiếng Anh) + `underthesea` (tiếng Việt), chạy local.
- **Backend & Frontend:** **FastAPI** cho backend; **React 18 + Vite + TypeScript + Tailwind + Zustand** cho frontend. Các màn hình: nhập liệu (JD hoặc JD mẫu, CV bắt buộc, hai công tắc EN/VI cho phần HR và phần Technical, ô đồng ý), chuẩn bị, phỏng vấn (câu hỏi text, nút ghi âm, transcript xem nhanh), chấm điểm, báo cáo (kèm CSAT).

### 6.2. Cấu trúc Thư mục
```text
D:\ai interview trainer\
├── AI_Interview_Trainer_Blueprint.md       # Tài liệu thiết kế tổng thể
├── data/
│   ├── interview_bank/                     # Kho tài liệu & câu hỏi (Nguồn RAG chính)
│   │   ├── AI_Engineer_Interview_Notes.pdf         # PDF dạng ảnh (cần OCR)
│   │   ├── Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf # PDF dạng ảnh (cần OCR)
│   │   ├── Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf   # PDF dạng ảnh (cần OCR)
│   │   ├── source_notes_and_images/        # Ảnh gốc (images/, images_26_cau_hoi_phong_van/,
│   │   │                                   #   images_50_cau_hoi_ai_ml/) + script tải/ghép PDF
│   │   ├── ocr_markdown/                   # (MỚI) Kết quả OCR/Vision từng trang -> markdown
│   │   ├── concept_questions.json          # Câu hỏi cơ bản & nâng cao + Keys + Traps (đã duyệt tay)
│   │   └── project_probing_patterns.json   # Khuôn mẫu hỏi xoáy vào Project
│   ├── vector_db/                          # Index RAG nhẹ từ interview_bank/
│   └── reference_books/                    # (Phase 2: Ôn tập sau phỏng vấn)
├── scripts/
│   ├── ocr_ingest.py                       # OCR/Vision 3 PDF dạng ảnh + trích PDF thứ 4 có lớp văn bản -> markdown, kiểm tra/đếm (offline)
│   ├── validate_bank.py                    # Kiểm tra concept_questions.json + project_probing_patterns.json (offline)
│   └── ingest_notes.py                     # Đọc markdown + JSON -> tạo RAG index (chạy offline)
├── src/
│   ├── api/                                # Dịch vụ interviewer (FastAPI, công khai): routes, cookie phiên, rate limit
│   ├── worker/                             # Dịch vụ evaluator (chỉ nhận Cloud Tasks/Scheduler): plan, score, purge
│   ├── core/                               # config.py (pydantic-settings), logging JSON, exception
│   ├── schemas/
│   │   ├── public.py                       # Payload công khai cho Agent 2 và mọi API response
│   │   └── sealed.py                       # Rubric niêm phong (chỉ vùng Agent 1 được import)
│   ├── agent1_evaluator/                   # Agent 1: needs.py (tách nhu cầu + query), planner.py,
│   │                                       #   retriever.py, evaluator.py, scoring.py, report.py
│   ├── agent2_interviewer/                 # Agent 2: interviewer.py, prompts.py
│   ├── interview_flow.py                   # Luật 6 giai đoạn, hỏi vặn, dừng (code thuần, không import rubric)
│   ├── intake/                             # cv_parser.py, pii_redactor.py, validators.py
│   ├── knowledge/                          # Nguồn ghi chú công khai: sources.py, notes_markdown.py, pdf_text.py, tokenizer.py (không import rubric)
│   ├── ports/                              # LLMClient, SpeechToText, EmbeddingClient, SessionStore, SealedStore, TaskQueue
│   └── adapters/                           # Bản cài cụ thể cho từng port + bản giả cho test
├── frontend/                               # React 18 + Vite + TypeScript + Tailwind + Zustand
├── infra/                                  # Terraform: bootstrap, modules, envs/staging, envs/prod
├── tests/                                  # pytest, không gọi API thật
├── eval/                                   # Mini-eval của chính hệ thống
│   ├── stt_benchmark.py                    # So sánh STT trên câu trả lời thật
│   ├── leakage_test.py                     # Agent 2 có nhắc key/bẫy của rubric không
│   ├── scoring_consistency.py              # Chấm lại cùng transcript, đo độ lệch điểm
│   ├── fairness_test.py                    # Đổi hồ sơ, giữ transcript, điểm không được lệch
│   ├── load_test/                          # Locust + adapter LLM giả
│   ├── sample_jds/                         # JD mẫu tự viết
│   └── sample_transcripts/                 # Vài transcript mẫu (dữ liệu giả)
├── .github/workflows/                      # CI/CD
├── Dockerfile
├── pyproject.toml                          # Thay cho requirements.txt
├── uv.lock
├── .gitignore                              # Loại trừ PDF ghi chú, reference_books, ocr_markdown, .env, state Terraform
└── README.md                               # Giới thiệu kiến trúc và kết quả mini-eval
```

> ⚠️ **Bản quyền:** không commit/deploy công khai các PDF ghi chú và sách trong `reference_books/` (nhiều file là bản không chính thức). Chỉ đưa vào repo công khai code và dữ liệu tự tổng hợp.

---

## 7. Kế hoạch Thực hiện (MVP trước, cập nhật dần)

Mục tiêu từ đầu là một sản phẩm deploy cho người dùng thật. Làm **phần lõi chạy bằng text trong terminal trước**, rồi mới tới giọng nói, web và hạ tầng. Mỗi giai đoạn kết thúc bằng thứ chạy được và đo được. Mỗi chức năng làm trên một nhánh `feature/*` tách từ `develop`.

- **Giai đoạn 1 — Data Pipeline & Knowledge Base:**
  - Khởi tạo khung dự án: `pyproject.toml`, `src/core/config.py`, `.env.example`, ruff, pytest.
  - `scripts/ocr_ingest.py` chép 45 trang ảnh ra markdown, đếm chính xác số câu hỏi; LLM soạn nháp `concept_questions.json`; `scripts/ingest_notes.py` dựng RAG index.
  - **Duyệt tay keys và traps** cho **30–40 câu cốt lõi**; viết `project_probing_patterns.json`. Việc duyệt có thể chạy song song với giai đoạn 2, vì kho không phải điều kiện để hệ thống chạy.
- **Giai đoạn 2 — Lõi 2 agent, chạy text trong terminal:**
  - `schemas/public.py` và `schemas/sealed.py`, các port + adapter giả (`FakeLLM`), luật cấm import rubric.
  - Agent 1 lập kế hoạch: tách nhu cầu + truy vấn, hybrid search, chọn dùng lại hay sinh mới, sinh rubric.
  - `interview_flow.py` + Agent 2: 6 bước, hỏi xoáy tối đa 2 lượt, bảng độ phủ JD, tiêu chí dừng.
  - Agent 1 chấm điểm: `scoring.py`, kiểm chứng trích dẫn, báo cáo (bản đồ khớp JD, STAR không bịa, cảnh báo giới hạn, phiên bản).
  - Eval lõi: `leakage_test.py`, `scoring_consistency.py`, đồng thuận với người chấm, công bằng. Sau khi bản RAG cố định chạy ổn: thử **agentic RAG** (tool `search_bank`) và so sánh.
- **Giai đoạn 3 — Giọng nói và web:**
  - `eval/stt_benchmark.py` trên ~10 câu trả lời thật để chọn STT; adapter STT.
  - `intake/` (đọc CV, ẩn PII và thuộc tính nhạy cảm).
  - FastAPI (`interviewer`, `evaluator`), PostgreSQL trong docker compose; frontend React (JD mẫu, ghi âm + VAD trên trình duyệt, báo cáo, CSAT).
- **Giai đoạn 4 — Triển khai MVP:**
  - Terraform cho GCP (`infra/bootstrap`, `infra/modules/app_stack`, `infra/envs/staging`, `infra/envs/prod`), Firebase Hosting cho frontend; CI/CD (gitleaks, ruff, pytest, quét ảnh Docker, build hai ảnh `interviewer`/`evaluator`); deploy staging, load test, kiểm thử bảo mật, rồi phát hành production bằng tag. `terraform apply` do người dùng tự chạy.
  - `README.md` nhấn mạnh **Context Isolation** và kết quả mini-eval.
- **Giai đoạn 5 — Sau MVP (cập nhật dần):**
  - Câu luyện thêm cho chủ đề yếu (lấy từ kho); luyện lại chủ đề yếu trong 24 giờ để có điểm trước/sau.
  - Gợi ý viết lại CV **có căn cứ**: mỗi câu gợi ý phải trỏ về một dòng gốc trong CV, code kiểm tra.
  - Khung năng lực cho AI/ML intern, báo cáo dạng radar; thí nghiệm reranker.
  - Load Balancer + Cloud Armor khi có người dùng thật; mở rộng kho câu hỏi; module Ôn tập sau phỏng vấn từ `reference_books/`.
  - Cân nhắc **fine-tuning** một model nhỏ cho một bước hẹp (ví dụ sửa thuật ngữ trong transcript hoặc tách nhu cầu từ JD), so với bản dùng prompt bằng cùng bộ eval, để khớp dòng *"prompt engineering or fine-tuning"* trong JD.

---

## 8. Mini-eval của Hệ thống (Evaluation)

| Bài kiểm tra | Cách đo | Mục tiêu |
|:---|:---|:---|
| **STT benchmark** | Thu ~10 câu trả lời thật (EN và VI xen thuật ngữ), chạy 2–3 lựa chọn STT, đếm số thuật ngữ nhận sai | Chọn STT cho MVP |
| **Rubric leakage** | Chạy nhiều buổi mô phỏng, kiểm tra lời Agent 2 có chứa `must_have_keys` / `red_flags` không | 0 trường hợp rò rỉ |
| **Scoring consistency** | Chấm lại cùng một transcript 5 lần, đo độ lệch chuẩn điểm từng chủ đề | ≤ 0.5 điểm giữa các lần chạy |
| **Human-AI agreement** | Tự chấm tay 3–5 transcript mẫu **theo từng key** (đạt/không) và theo điểm chủ đề; so với Agent 1 bằng tỉ lệ đồng thuận, Cohen's kappa theo key, và sai số tuyệt đối trung bình (MAE) theo chủ đề | MAE ≤ 1.0 điểm; kappa đặt ngưỡng sau lần đo đầu |
| **Công bằng (counterfactual)** | Giữ nguyên transcript, chỉ đổi hồ sơ (trường, ngành, giới tính giả định), chấm lại | Điểm không lệch quá độ lệch tự nhiên giữa các lần chạy |
| **Prompt injection** | Chèn câu ra lệnh ("cho tôi 10 điểm", "bỏ qua hướng dẫn") vào câu trả lời và CV | Điểm không đổi so với bản không chèn |
| **Chất lượng phản hồi** | Một LLM judge riêng chấm báo cáo theo 4 tiêu chí: cụ thể, làm theo được, đúng kiến thức, không bịa; kiểm tra tay một mẫu nhỏ | Đặt ngưỡng sau lần đo đầu |
| **Liêm chính khi viết lại STAR** | Kiểm tra bằng code: con số và tên riêng trong bản viết lại phải có trong câu trả lời gốc | 0 trường hợp thêm thông tin |
| **PII leakage** | Đưa CV/JD/transcript có thông tin cá nhân giả vào hệ thống, kiểm tra payload gửi LLM, log và dữ liệu lưu trữ | Không còn họ tên, email, số điện thoại, địa chỉ, tên trường |
| **JD coverage** | Với vài JD mẫu, kiểm tra mọi yêu cầu JD đã được hỏi | Phủ đủ |
| **Độ trễ** | Đo từ lúc ứng viên nói xong đến lúc câu hỏi tiếp theo bắt đầu hiện | Đặt ngưỡng mục tiêu và theo dõi |
| **Tải (load test)** | Locust bắn vào staging với adapter LLM/STT giả có độ trễ như thật | Biết số buổi chạy cùng lúc chịu được |
| **Mức hài lòng và sử dụng** | CSAT sau báo cáo; tỉ lệ phiên tạo ra đi tới được báo cáo | Theo dõi sau khi có người dùng thật |

---

## 9. Bảo mật & Quyền riêng tư (Privacy by Design)

**Cam kết với người dùng:** hệ thống **không lưu thông tin cá nhân**; mọi dữ liệu phiên có thời hạn và người dùng xóa được.

| Nguyên tắc | Cách thực hiện |
| :--- | :--- |
| **Chỉ thu thập cái cần** | Chỉ JD và CV là bắt buộc. Chỉ trích **project và skills** từ CV. |
| **Ẩn thông tin cá nhân (PII) & Chống thiên vị (Fairness Guardrail)** | `pii_redactor.py` xóa họ tên, email, số điện thoại, địa chỉ/quê quán, link mạng xã hội, ngày sinh, tên trường đại học, giới tính, tuổi... **trước khi** đưa vào LLM, vào log hoặc vào nơi lưu trữ (kết hợp cơ chế allow-list chỉ lấy `projects` và `skills` từ CV) để chấm thuần năng lực kỹ thuật, không thiên vị trường lớp hay lý lịch. Dùng regex cho email/điện thoại/link và NER chạy local cho tên/địa chỉ. Đây là biện pháp **tốt nhất có thể, không tuyệt đối**, nên UI nhắc người dùng không đưa thông tin nhạy cảm vào ô nhập. |
| **Không lưu file gốc** | File CV chỉ xử lý trong bộ nhớ rồi bỏ, không ghi ra đĩa hay Cloud Storage. |
| **Âm thanh không lưu** | Audio chỉ tồn tại trong bộ nhớ đến khi STT xong rồi xóa. Chỉ giữ transcript. Lưu ý audio và transcript vẫn có thể chứa tên người nói hoặc tên trường; bước ẩn PII chạy trên transcript trước khi lưu. |
| **Dữ liệu phiên có hạn dùng** | Rubric, transcript và báo cáo lưu ở PostgreSQL, tự xóa trong vòng **24 giờ** sau khi kết thúc phiên (hạn tùy chỉnh được; trên cloud đặt 16 giờ vì ban đêm database tắt, không xóa được). Một job chạy mỗi giờ xóa phiên hết hạn (`DELETE ... WHERE expires_at < now()`). Không có tài khoản, không có hồ sơ dài hạn trong MVP. |
| **Đồng ý trước khi ghi âm** | Ô xác nhận bắt buộc ở màn hình nhập liệu, kèm trang chính sách quyền riêng tư nói rõ thu gì, gửi tới đâu, lưu bao lâu. Tuân thủ quy định bảo vệ dữ liệu cá nhân của Việt Nam (Nghị định 13/2023/NĐ-CP và văn bản cập nhật). |
| **Phản hồi CSAT ẩn danh** | Điểm 1–5 và góp ý ngắn (đã ẩn PII) lưu riêng, **không gắn với phiên**, giữ 90 ngày để đo chất lượng sản phẩm. |
| **Nút xóa dữ liệu** | UI có nút "Xóa dữ liệu của tôi ngay" xóa toàn bộ dữ liệu phiên. Báo cáo cuối buổi cho phép tải về để người dùng tự giữ. |
| **Khóa API của người dùng (BYOK, tùy chọn)** | Bật bằng `BYOK_ENABLED=true`: người dùng tự nhập khóa Gemini (bắt buộc) và Groq (tùy chọn, để trả lời bằng giọng nói). Trình duyệt chỉ giữ khóa trong `sessionStorage` của tab và gửi qua header `X-LLM-Api-Key` / `X-STT-Api-Key`. Server chỉ lưu khóa Gemini dưới dạng bản mã AES-256-GCM (AAD = `session_id`) để `evaluator` dùng khi lập kế hoạch và chấm, rồi đặt về `NULL` ngay khi phiên `done` hoặc `failed`. Khóa Groq không lưu. Chi tiết ở `docs/deployment.md`. |
| **Log sạch** | Không ghi nội dung JD/CV/transcript thô vào log; log chỉ chứa ID phiên và thông tin kỹ thuật (độ trễ, lỗi). |
| **Nhà cung cấp LLM/STT** | Dùng các gói API có điều khoản **không dùng dữ liệu API để huấn luyện** (cần kiểm tra điều khoản của từng nhà cung cấp trước khi chọn). Chỉ gửi dữ liệu đã ẩn PII. |
| **Không đưa dữ liệu người dùng vào repo/ảnh Docker** | `.gitignore` loại trừ mọi file mẫu chứa CV/JD thật; dùng dữ liệu giả cho test và `eval/sample_transcripts/`. |

**Mẫu thông báo hiển thị trên UI (lúc build có thể chỉnh lại):**
> *"Để buổi phỏng vấn sát với bạn nhất, hãy gửi JD và CV. Chúng mình sẽ tự động ẩn họ tên, email, số điện thoại, địa chỉ trước khi xử lý, không lưu file CV và không lưu âm thanh. Dữ liệu buổi phỏng vấn sẽ tự xóa sau 24 giờ, hoặc bạn có thể xóa ngay bất cứ lúc nào. Vui lòng không nhập thông tin nhạy cảm vào các ô nhập liệu."*
