# PROJECT BLUEPRINT: AI Interview Trainer
> **An Agentic RAG System for Technical Interview Simulation & Personalized Training (AI/ML Intern & Fresher)**
> *Phiên bản 2 — quy trình phỏng vấn cố định, rubric theo chủ đề, bổ sung voice pipeline, state bền vững và mini-eval.*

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
| **Content Generation** | Phân tích `JD` + `Project Pitch` (+ `CV` nếu ứng viên tự nguyện cung cấp), kết hợp **câu hỏi có sẵn** và **sinh câu hỏi mới từ tri thức bộ đề mẫu (`interview_bank`)** để lập **mục tiêu từng giai đoạn, câu mở đầu (seed) và Hidden Rubric theo chủ đề**. |
| **Simulation** | Giả lập phòng phỏng vấn có trạng thái (**Context-Isolated 2-Agent Simulation**): AI hỏi bằng Text, ứng viên trả lời bằng **Giọng nói**. AI hỏi xoáy **tối đa 2 lượt/câu chính** và tự quyết định dừng khi đã đủ tín hiệu. |
| **Evaluation & Feedback** | Chấm điểm tách bạch (`Keys` $-$ `Traps`) theo từng chủ đề, phân tích điểm mạnh/yếu, đánh giá ngầm **Product Thinking** (báo cáo riêng, không cộng vào điểm kỹ thuật) và chuẩn hóa văn phong (**Communication & STAR Polish**). |

---

## 2. Đầu vào (Inputs), Đầu ra (Outputs) & Quy trình Phỏng vấn

### 2.1. Đầu vào từ Ứng viên
1. **Target JD (Bắt buộc):** Nội dung mô tả công việc vị trí AI/ML/Data Science (Text).
2. **Project Pitch (Bắt buộc):** Đoạn mô tả 1–2 project đã làm (bài toán, dữ liệu, tiền xử lý, mô hình, loss, metric, kết quả). Đây là nguồn chính cho phần giới thiệu và đào sâu project.
3. **Skills (Tùy chọn, nhập tay hoặc lấy từ CV):** Danh sách kỹ năng ứng viên tự khai, dùng cho phần hỏi theo skills. **Nếu không cung cấp, Agent 1 tự suy ra skills từ Project Pitch và JD.**
4. **CV File (Tùy chọn — vì CV chứa thông tin cá nhân):** Nếu ứng viên chọn tải lên, hệ thống chỉ trích **project và skills**, **bỏ toàn bộ thông tin cá nhân** (họ tên, email, số điện thoại, địa chỉ...) trước khi đưa vào LLM, và **không lưu file CV** sau khi trích xong. Không tải CV thì hệ thống vẫn chạy đầy đủ.
   > 📝 **Ghi chú cho lúc build UI (TODO):** trên màn hình nhập liệu, hiển thị lời nhắc **khuyến khích ứng viên gửi CV và JD** để buổi phỏng vấn sát và hiệu quả hơn, kèm ngay bên cạnh **thông báo quyền riêng tư** (nội dung ở mục 9). Lời nhắc chỉ khuyến khích, **không bắt buộc**.
5. **Ngôn ngữ phần Technical (Tùy chọn, mặc định Tiếng Việt):** Một công tắc **EN / VI** cho các phần sau phần Project. *Phần 1 và 2 (giới thiệu & project) luôn bằng Tiếng Anh.*
6. **Phương thức trả lời:** **AI ra câu hỏi dạng Text — Ứng viên trả lời bằng Giọng nói (Voice $\rightarrow$ Speech-to-Text)**, kèm tùy chọn nhập text thay thế.

### 2.2. Đầu ra của Hệ thống
1. **Live Interview Session:** Phiên phỏng vấn mức **Intern / Fresher**, hỏi sâu vào bản chất kỹ thuật, theo quy trình cố định ở mục 2.3.
2. **Detailed Post-Interview Evaluation Report:**
   - **Technical Score & Breakdown:** Điểm từng chủ đề kèm `Matched Keys` và `Triggered Traps`; điểm tổng hợp theo trọng số từng phần.
   - **Strengths, Weaknesses & Actionable Improvement Plan.**
   - **Product Thinking Assessment:** Chấm ngầm xuyên suốt, tổng hợp thành **một mục nhận xét riêng** ở cuối báo cáo. *Không cộng vào Technical Score.*
   - **Interview Style & Communication Polish:** Đánh giá cách diễn đạt **trên transcript** (mạch lạc, súc tích, thuật ngữ) và viết lại câu trả lời mẫu theo cấu trúc STAR. *(Không đo tốc độ nói hay từ đệm trừ khi bật word-level timestamps.)*

### 2.3. Quy trình Phỏng vấn Cố định (6 bước)

| # | Bước | Nội dung | Nguồn câu hỏi |
|:-:|:---|:---|:---|
| 1 | **Giới thiệu bản thân + Project** | Ứng viên giới thiệu bản thân và trình bày project, **bằng Tiếng Anh**. | Seed do Agent 1 tạo từ Project Pitch |
| 2 | **Đào sâu Project** | Hỏi data, chia tập train/val/test, leakage, lý do chọn model/loss/metric, debug, failure case. | Sinh theo câu trả lời (Agent 2) + `project_probing_patterns.json` |
| 3 | **Hỏi theo Skills** | Skills ứng viên khai có gì thì hỏi đó. | Seed theo skill (Agent 1) + hỏi xoáy (Agent 2) |
| 4 | **Technical** | Kiến thức nền tảng và nâng cao theo JD. | `concept_questions.json` + câu sinh mới |
| 5 | **Kiểm tra độ phủ JD** | Chỉ hỏi thêm những yêu cầu JD mà các bước trước **chưa phủ**. Nếu đã phủ đủ thì bỏ qua. | Câu bổ sung theo mục JD còn thiếu |
| 6 | **Tình huống** | Đặt tình huống thực tế (dữ liệu nhiễu, latency, chi phí, lỗi khi triển khai). | Seed do Agent 1 tạo |

**Nguyên tắc dừng:** không cố định số câu. Buổi phỏng vấn kết thúc khi đủ tín hiệu (xem 5.4), có **trần cứng ~30 phút hoặc 8–10 câu chính**.

---

## 3. Thiết kế Kho Tri Thức Phỏng Vấn (`data/interview_bank/` — RAG Knowledge Base)

Hệ thống dùng bộ tài liệu phỏng vấn thực chiến làm **Nguồn Tri Thức RAG trung tâm**. Hệ thống **vừa lấy trực tiếp câu hỏi có sẵn**, **vừa dùng tri thức và phong cách đặt bẫy của bộ đề làm Few-Shot** để sinh thêm câu hỏi mới.

- **3 File PDF Note Phỏng Vấn Gốc** (và thư mục `source_notes_and_images/`):
  1. `AI_Engineer_Interview_Notes.pdf` (17 trang): LLM Fundamentals, Prompt Engineering, RAG, AI Agents, Fine-tuning vs. RAG, Evaluation & Production, AI System Design.
  2. `Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf` (15 trang): 50 câu nền tảng ML/DL.
  3. `Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf` (13 trang): 26 câu giới thiệu bản thân, hành vi/tình huống.
- ⚠️ **Lưu ý quan trọng:** cả 3 PDF **chỉ chứa ảnh, không có lớp văn bản** (đã kiểm tra: 0 ký tự trích được). Không thể đọc bằng PyMuPDF trực tiếp. Cần bước **OCR / LLM Vision** để chép từng trang ra markdown trước khi làm bất cứ việc gì khác.
- **Các file JSON & Index chuẩn hóa:**
  1. **`concept_questions.json`:** Đúc kết từ 3 PDF theo mảng (`ML_Fundamentals`, `DL_PyTorch`, `NLP_LLM`, `GenAI_RAG_Agents`, `Data_Pipeline`, `Behavioral`) và cấp độ (`fundamental` / `advanced`). Mỗi câu lưu: `question`, `difficulty_tier`, `topic`, `must_have_keys` (kèm điểm), `red_flags` (kèm mức phạt).
  2. **`project_probing_patterns.json`:** Khuôn mẫu hỏi xoáy vào project: Data & Leakage, Model & Baseline, Loss & Metric, Failure Case & Practicality.
- **Quy trình tạo dữ liệu (Giai đoạn 1):** OCR/Vision $\rightarrow$ markdown $\rightarrow$ LLM soạn nháp JSON (câu hỏi, tier, keys, traps) $\rightarrow$ **người duyệt lại**. Các PDF chỉ là note hỏi đáp, **không có sẵn keys/traps**, nên đây là phần tốn công nhất. Keys sai sẽ làm chấm điểm sai, vì vậy bước duyệt là bắt buộc. **MVP: 30–40 câu chất lượng cao**, mở rộng sau.
- *(Mở rộng Phase 2: thư mục `data/reference_books/` giữ làm nguồn cho module Ôn tập sau phỏng vấn.)*

---

## 4. Kiến trúc 2 AI Agents Độc Lập Bộ Nhớ (Context-Isolated 2-Agent Architecture)

Điểm cốt lõi là **cô lập bộ nhớ và cache** giữa **Ra đề / Chấm thi (Agent 1)** và **Phỏng vấn trực tiếp (Agent 2)**.

1. **Agent 1 — `Planner, Rubric & Evaluator Agent` (giữ RAG & đáp án ngầm):**
   - **Pha 1 — Lập kế hoạch & niêm phong (Pre-interview):** Phân tích `JD`, `Project Pitch`, `Skills` (và `CV` đã ẩn thông tin cá nhân, nếu có), `Language`. Tạo:
     1. **`jd_requirements`:** danh sách yêu cầu của JD dạng checklist (thông tin công khai).
     2. **`stage_plan`:** mục tiêu từng bước trong 6 bước, câu **seed** mở đầu cho bước 1, 3, 6, và danh sách project/skills (từ Project Pitch, Skills và CV nếu có).
     3. **`probe_hints`:** gợi ý trung tính cho Agent 2 về **chủ đề cần đào sâu** (không chứa đáp án hay bẫy).
     4. **Hidden Rubric theo chủ đề (`topic_rubrics`):** mỗi chủ đề (ví dụ data leakage, loss/metric, RAG, LoRA) có `core_technical_truth`, `common_misconceptions_traps`, `must_have_keys`. **Lưu cô lập trong State của Agent 1, không truyền cho Agent 2.**
     5. **Kiểm tra độ phủ lần 1:** đối chiếu các câu seed và chủ đề đã lập với `jd_requirements`; mục nào thiếu thì bổ sung câu seed.
   - **Pha 3 — Mở niêm phong & Chấm điểm (Post-interview):** Nhận transcript, **gán từng cặp hỏi–đáp (kể cả câu hỏi vặn) vào chủ đề rubric**, chấm **từng chủ đề** rồi tổng hợp (xem 5.5). Có thể tra `interview_bank` để đối chiếu kiến thức chuẩn.
2. **Agent 2 — `Isolated Interviewer & Prober Agent` (cô lập cache/memory):**
   - **Pha 2 — Phỏng vấn trực tiếp:** Chỉ nhận `jd_requirements`, `stage_plan` (mục tiêu + seed), `probe_hints`, thông tin Project/Skills/JD, ngôn ngữ. **Không biết rubric.**
   - Chạy 6 bước, tự sinh câu hỏi tiếp theo theo câu trả lời, hỏi xoáy tối đa 2 lượt/câu, theo dõi **bảng độ phủ JD** và **trạng thái từng chủ đề** (vững / yếu / chưa rõ) để quyết định dừng.

```mermaid
flowchart TD
    Input["Inputs:<br/>1. Target JD<br/>2. Project Pitch (bắt buộc)<br/>3. Skills (tùy chọn)<br/>4. CV (tùy chọn, đã ẩn PII)<br/>5. Ngôn ngữ technical (EN / VI)"] --> Agent1_Plan

    subgraph Agent1_Scope["AGENT 1: Planner, Rubric & Evaluator (Grading Brain)"]
        direction TB
        Agent1_Plan["Pha 1: Trích JD requirements, project & skills<br/>Lập stage plan + seed + probe_hints<br/>Kiểm tra độ phủ lần 1"]
        Bank[("interview_bank/ RAG<br/>(OCR từ 3 PDF + JSON câu hỏi & bẫy)")]
        SecretRubric[("🔒 Sealed Hidden Rubric theo chủ đề<br/>(Keys, Traps)<br/>Chỉ Agent 1 được đọc")]

        Bank <-->|"Câu có sẵn & few-shot"| Agent1_Plan
        Agent1_Plan -->|"Lưu ngầm (Firestore)"| SecretRubric

        Agent1_Eval["Pha 3: Gán hỏi–đáp vào chủ đề<br/>Chấm từng chủ đề -> Tổng hợp<br/>Điểm mạnh/yếu + Product Thinking + Văn phong"]
        SecretRubric -->|"Mở niêm phong để chấm"| Agent1_Eval
        Bank <-->|"Đối chiếu kiến thức chuẩn"| Agent1_Eval
    end

    Agent1_Plan ==>|"Chỉ truyền: jd_requirements + stage_plan + seed +<br/>probe_hints + Project/Skills/JD context + ngôn ngữ<br/>(KHÔNG truyền Rubric)"| Agent2_Interview

    subgraph Agent2_Scope["AGENT 2: Isolated Interviewer & Prober"]
        direction TB
        Agent2_Interview["Pha 2: Chạy 6 bước, hiển thị câu hỏi (Text)"]
        User(["🎙️ Ứng viên trả lời bằng Giọng nói<br/>STT -> LLM dọn lỗi nhận dạng"])
        Tracker{"Bảng theo dõi:<br/>Độ phủ JD + trạng thái chủ đề<br/>(vững / yếu / chưa rõ)<br/>Đủ tín hiệu chưa?"}

        Agent2_Interview --> User
        User --> Tracker
        Tracker -->|"Chưa đủ: hỏi xoáy (tối đa 2 lượt/câu)<br/>hoặc hỏi thêm mục JD còn thiếu"| Agent2_Interview
    end

    Tracker ==>|"Đủ tín hiệu hoặc chạm trần 30 phút / 8-10 câu<br/>Gửi Transcript (thô + đã dọn)"| Agent1_Eval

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
  4. `payload_for_agent2`: chỉ gồm tên chủ đề, bước (Intro / Project / Skills / Fundamental / Advanced / JD-gap / Scenario), câu seed (nếu có) và `probe_hints`. *(Không lộ tiêu chí chấm hay Product Thinking.)*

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
- **Trần cứng:** ~30 phút hoặc 8–10 câu chính.

### 5.5. Chấm điểm Tách bạch & Tổng hợp (Agent 1 — Pha 3)
Agent 1 nhận Transcript, gán từng cặp hỏi–đáp (kể cả hỏi vặn) vào chủ đề rubric, rồi **chấm từng chủ đề riêng**, sau đó mới tổng hợp. Không chấm cả buổi trong một lần.

$$\text{Topic Score} = \min\Big(10,\; \max\big(0,\; \sum(\text{Điểm Key đúng}) - \sum(\text{Điểm phạt dính Bẫy})\big)\Big)$$

- **Tự sửa lỗi:** nếu ứng viên dính bẫy ở lượt đầu nhưng **tự nhận ra và sửa đúng** khi bị hỏi vặn, chỉ bị trừ nhẹ (`-0.5`).
- **Penalty Cap:** nếu mất gốc hoặc dính **Critical Red Flag** và vẫn bảo vệ quan điểm sai sau khi bị hỏi vặn, điểm tối đa của chủ đề đó **không vượt quá 5.0/10**.
- **Điểm tổng hợp = trung bình có trọng số theo bước** (đề xuất, có thể chỉnh): Project 30% · Skills & Technical 40% · JD-gap 15% · Tình huống 15%. Bước giới thiệu không tính điểm kỹ thuật (chỉ đánh giá văn phong).
- **Product Thinking:** chấm ngầm xuyên suốt (đặc biệt ở Project và Tình huống), **báo cáo thành mục riêng, không cộng vào Technical Score.**
- **Chấm chịu được lỗi STT:** chấm theo **ý nghĩa**, không bắt khớp từng chữ với `must_have_keys`. Khi gặp từ lạ nghe giống một thuật ngữ đúng, coi là có thể là lỗi nhận dạng và không trừ điểm. Đối chiếu bản thô với bản đã dọn khi có chỗ đáng ngờ.

### 5.6. Voice Pipeline (STT)
1. **Mô hình:** Whisper large-v3 (qua Groq hoặc API tương đương); có thể thử Gemini nhận audio. **Chọn bằng benchmark**, không chọn theo cảm tính (xem 8).
2. **Gợi ý ngôn ngữ theo bước:** bước 1–2 đặt Tiếng Anh; các bước sau theo công tắc EN/VI.
3. **Glossary prompt:** đưa danh sách thuật ngữ (lấy từ Project Pitch, Skills và JD: PyTorch, LoRA, overfitting, RAG...) vào tham số `prompt` của STT để thiên về nhận đúng các từ này.
4. **Bấm để thu, bấm để dừng** (không streaming liên tục); giới hạn mỗi câu trả lời ~1–2 phút.
5. **Cắt khoảng lặng (VAD)** trước khi gửi, để tránh Whisper tự bịa chữ.
6. **Dọn lỗi tự động:** một LLM nhỏ sửa lỗi nhận dạng và chính tả thuật ngữ dựa trên glossary và câu hỏi vừa hỏi. **Không được sửa lỗi kiến thức, không đổi ý, không thêm bớt nội dung.** Lưu **cả bản thô và bản đã dọn**.
7. **Hiển thị transcript** để ứng viên liếc qua, **không bắt buộc sửa**. Có ô nhập text thay thế.
8. **Độ trễ:** stream câu trả lời của Agent 2 ra màn hình ngay. Đặt mục tiêu độ trễ mỗi lượt và đo trong mini-eval.

---

## 6. Tech Stack & Cấu trúc Thư mục Dự án (`D:\ai interview trainer`)

### 6.1. Công nghệ sử dụng (Tech Stack)
- **Ngôn ngữ & Cloud:** Python 3.10+, Docker deploy trên **Google Cloud Run (`$300` credit)** hoặc **AWS (`$200` credit)**.
- **Agentic Workflow & State Isolation:** `LangGraph` (hoặc Python State Machine thuần) với **2 Context States tách biệt** (`AcademicPlannerEvaluatorState` cho Agent 1, `IsolatedInterviewSessionState` cho Agent 2) + `Pydantic` (Structured Outputs).
- **Lưu trạng thái phiên (Session State):** vì **Cloud Run là stateless** (container có thể bị tắt khi nghỉ, hoặc có nhiều bản sao chạy cùng lúc), rubric niêm phong và transcript **không được chỉ giữ trong bộ nhớ**. Lưu vào **Firestore** sau mỗi lượt. Ổ đĩa cục bộ của Cloud Run cũng bị xóa khi container tắt nên **không dùng SQLite cục bộ**. Cho MVP, đặt thêm `max-instances=1` (và `min-instances=1` nếu không muốn bị tắt khi nghỉ giữa buổi).
- **Voice Input (STT):** Whisper / Groq Whisper / Gemini audio, theo quy trình ở 5.6.
- **LLM API & Model Routing:**
  - **Agent 1:** model mạnh về đọc RAG context, sinh JSON Schema và suy luận chấm điểm.
  - **Agent 2:** model phản xạ hội thoại tự nhiên, nhanh, hỏi xoáy sắc bén.
  - **Bước dọn transcript:** model nhỏ, rẻ, nhanh.
- **Document Parsing & RAG:** **OCR / LLM Vision** cho 3 PDF dạng ảnh; `PyMuPDF` chỉ dùng cho CV tùy chọn (CV dạng văn bản, ẩn thông tin cá nhân trước khi dùng) + `FAISS` / `ChromaDB` / `SQLite FTS5` cho index RAG đóng gói sẵn trong image.
- **Frontend UI:** `Streamlit` (hoặc FastAPI + Web UI): sidebar nhập JD / Project Pitch / Skills / (tùy chọn) upload CV / công tắc ngôn ngữ; màn hình phỏng vấn (câu hỏi Text, nút thu âm, transcript xem nhanh); tab Báo cáo.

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
├── src/
│   ├── config.py                           # Cấu hình model cho 2 Agents, STT, dọn transcript
│   ├── ocr_ingest.py                       # (MỚI) OCR/Vision 3 PDF dạng ảnh -> markdown
│   ├── ingest_notes.py                     # Đọc markdown + JSON -> tạo RAG Index
│   ├── cv_parser.py                        # (MỚI) CV tùy chọn: trích project & skills, ẩn PII, không lưu file
│   ├── retriever.py                        # Tra cứu interview_bank (chỉ gắn cho Agent 1)
│   ├── voice_stt.py                        # Thu âm, STT, VAD, glossary prompt
│   ├── pii_redactor.py                     # (MỚI) Ẩn thông tin cá nhân trước khi gửi LLM/lưu log
│   ├── transcript_cleaner.py               # (MỚI) LLM dọn lỗi nhận dạng, lưu bản thô + bản sạch
│   ├── session_store.py                    # (MỚI) Lưu/đọc state phiên (Firestore, có TTL tự xóa — xem mục 9)
│   ├── schemas.py                          # Pydantic: Public payload vs. Sealed Rubric (theo chủ đề)
│   ├── agents.py                           # (1) PlannerEvaluator, (2) IsolatedInterviewer
│   └── workflow.py                         # Plan -> Interview (6 bước, theo dõi độ phủ) -> Eval
├── eval/                                   # (MỚI) Mini-eval của chính hệ thống
│   ├── stt_benchmark.py                    # So sánh STT trên câu trả lời thật
│   ├── leakage_test.py                     # Agent 2 có nhắc key/bẫy của rubric không
│   ├── scoring_consistency.py              # Chấm lại cùng transcript, đo độ lệch điểm
│   └── sample_transcripts/                 # Vài transcript mẫu
├── app.py                                  # Giao diện (Text Question <-> Voice Answer + Report)
├── Dockerfile
├── requirements.txt
├── .gitignore                              # (MỚI) Loại trừ PDF ghi chú, reference_books, key API
└── README.md                               # Giới thiệu kiến trúc để gắn vào CV
```

> ⚠️ **Bản quyền:** không commit/deploy công khai các PDF ghi chú và sách trong `reference_books/` (nhiều file là bản không chính thức). Chỉ đưa vào repo công khai code và dữ liệu tự tổng hợp.

---

## 7. Kế hoạch Thực hiện (10–14 Ngày)

- **Giai đoạn 1 (Ngày 1–3) — Data Pipeline & Knowledge Base:**
  - Khởi tạo cấu trúc project.
  - Ngày 1: `ocr_ingest.py` chép 45 trang ảnh ra markdown, đếm chính xác số câu hỏi; LLM soạn nháp `concept_questions.json`; `ingest_notes.py` dựng RAG index.
  - Ngày 2–3: **duyệt tay keys và traps** cho **30–40 câu cốt lõi** (MVP); viết `project_probing_patterns.json`.
- **Giai đoạn 2 (Ngày 4–7) — Core 2-Agent Workflow & Voice:**
  - `schemas.py` (payload công khai vs. rubric niêm phong theo chủ đề), `cv_parser.py`, `session_store.py`.
  - `agents.py`: Agent 1 (lập kế hoạch + rubric chủ đề + `probe_hints` + chấm điểm theo chủ đề), Agent 2 (6 bước, hỏi xoáy tối đa 2 lượt, bảng độ phủ JD, tiêu chí dừng).
  - `voice_stt.py` + `transcript_cleaner.py`; chạy `eval/stt_benchmark.py` trên ~10 câu trả lời thật để chọn STT.
- **Giai đoạn 3 (Ngày 8–10) — UI, Mini-eval & Deploy:**
  - `app.py`; chạy `leakage_test.py` và `scoring_consistency.py`, ghi kết quả vào README.
  - Đóng gói Docker, deploy Cloud Run với Firestore; hoàn thiện `README.md` nhấn mạnh **Context Isolation** và kết quả mini-eval.
- **Giai đoạn 4 (Future Work):** mở rộng kho câu hỏi; module Ôn tập sau phỏng vấn từ `reference_books/`; cân nhắc **fine-tuning** (ví dụ mô hình nhỏ cho bước dọn transcript hoặc chấm điểm) để khớp dòng *"prompt engineering or fine-tuning"* trong JD.

---

## 8. Mini-eval của Hệ thống (Evaluation)

| Bài kiểm tra | Cách đo | Mục tiêu |
|:---|:---|:---|
| **STT benchmark** | Thu ~10 câu trả lời thật (EN và VI xen thuật ngữ), chạy 2–3 lựa chọn STT, đếm số thuật ngữ nhận sai | Chọn STT cho MVP |
| **Rubric leakage** | Chạy nhiều buổi mô phỏng, kiểm tra lời Agent 2 có chứa `must_have_keys` / `red_flags` không | 0 trường hợp rò rỉ |
| **Scoring consistency** | Chấm lại cùng một transcript nhiều lần, đo độ lệch điểm từng chủ đề | Độ lệch nhỏ, ổn định |
| **PII leakage** | Đưa CV/JD/transcript có thông tin cá nhân giả vào hệ thống, kiểm tra payload gửi LLM, log và dữ liệu lưu trữ | Không còn họ tên, email, số điện thoại, địa chỉ |
| **JD coverage** | Với vài JD mẫu, kiểm tra mọi yêu cầu JD đã được hỏi | Phủ đủ |
| **Độ trễ** | Đo từ lúc ứng viên nói xong đến lúc câu hỏi tiếp theo bắt đầu hiện | Đặt ngưỡng mục tiêu và theo dõi |

---

## 9. Bảo mật & Quyền riêng tư (Privacy by Design)

**Cam kết với người dùng:** hệ thống **không lưu thông tin cá nhân**; mọi dữ liệu phiên có thời hạn và người dùng xóa được.

| Nguyên tắc | Cách thực hiện |
| :--- | :--- |
| **Chỉ thu thập cái cần** | Chỉ JD và Project Pitch là bắt buộc. CV, Skills là tùy chọn. Chỉ trích **project và skills** từ CV. |
| **Ẩn thông tin cá nhân (PII) trước khi dùng** | `pii_redactor.py` xóa họ tên, email, số điện thoại, địa chỉ, link mạng xã hội, ngày sinh... **trước khi** đưa vào LLM, vào log hoặc vào nơi lưu trữ. Dùng regex cho email/điện thoại/link và nhận diện tên/địa chỉ bằng NER hoặc một LLM nhỏ. Đây là biện pháp **tốt nhất có thể, không tuyệt đối**, nên UI nhắc người dùng không đưa thông tin nhạy cảm vào ô nhập. |
| **Không lưu file gốc** | File CV chỉ xử lý trong bộ nhớ rồi bỏ, không ghi ra đĩa hay Cloud Storage. |
| **Âm thanh không lưu** | Audio chỉ tồn tại trong bộ nhớ đến khi STT xong rồi xóa. Chỉ giữ transcript đã dọn (và bản thô nếu cần chấm). Lưu ý audio và transcript thô vẫn có thể chứa tên người nói; bước ẩn PII chạy trên transcript trước khi lưu. |
| **Dữ liệu phiên có hạn dùng** | Rubric, transcript và báo cáo lưu ở Firestore kèm **TTL tự xóa** (ví dụ 24 giờ sau khi kết thúc phiên; con số này tùy chỉnh được). Không có tài khoản, không có hồ sơ dài hạn trong MVP. |
| **Nút xóa dữ liệu** | UI có nút "Xóa dữ liệu của tôi ngay" xóa toàn bộ dữ liệu phiên. Báo cáo cuối buổi cho phép tải về để người dùng tự giữ. |
| **Log sạch** | Không ghi nội dung JD/CV/transcript thô vào log; log chỉ chứa ID phiên và thông tin kỹ thuật (độ trễ, lỗi). |
| **Nhà cung cấp LLM/STT** | Dùng các gói API có điều khoản **không dùng dữ liệu API để huấn luyện** (cần kiểm tra điều khoản của từng nhà cung cấp trước khi chọn). Chỉ gửi dữ liệu đã ẩn PII. |
| **Không đưa dữ liệu người dùng vào repo/ảnh Docker** | `.gitignore` loại trừ mọi file mẫu chứa CV/JD thật; dùng dữ liệu giả cho test và `eval/sample_transcripts/`. |

**Mẫu thông báo hiển thị trên UI (lúc build có thể chỉnh lại):**
> *"Để buổi phỏng vấn sát với bạn nhất, hãy gửi JD và CV (CV là tùy chọn). Chúng mình sẽ tự động ẩn họ tên, email, số điện thoại, địa chỉ trước khi xử lý, không lưu file CV và không lưu âm thanh. Dữ liệu buổi phỏng vấn sẽ tự xóa sau 24 giờ, hoặc bạn có thể xóa ngay bất cứ lúc nào. Vui lòng không nhập thông tin nhạy cảm vào các ô nhập liệu."*
