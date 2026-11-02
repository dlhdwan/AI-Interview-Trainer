# PROJECT BLUEPRINT: AI Interview Trainer
> **An Agentic RAG System for Technical Interview Simulation & Personalized Training (AI/ML Intern & Fresher)**

---

## 1. Mục tiêu Dự án (Project Objectives)

1. **Phục vụ luyện phỏng vấn thực chiến (Core Product):**
   - Giả lập buổi phỏng vấn sát thực tế: **AI hiển thị câu hỏi bằng Text — Ứng viên trả lời trực tiếp bằng Giọng nói (Voice / Speech-to-Text)**, xoáy sâu vào **Project cá nhân + Kiến thức kỹ thuật cơ bản & nâng cao trong JD** (ML, DL, PyTorch, GenAI, Data Pipelines).
   - Tự thiết kế quy trình phỏng vấn theo yêu cầu ngôn ngữ của user: **Ví dụ: Phỏng vấn 100% tiếng Việt về technical nhưng giới thiệu bản thân và project là tiếng Anh (hoặc 100% tiếng Anh / 100% tiếng Việt) tùy theo đặc thù từng công ty**.
   - Sau buổi phỏng vấn, xuất **Báo cáo đánh giá chi tiết** chỉ rõ điểm mạnh, điểm yếu, các bẫy kỹ thuật mắc phải, nhận xét tổng quan về tư duy sản phẩm (*Product Thinking*) và chỉnh sửa văn phong trả lời phỏng vấn. *(Phần tạo học liệu ôn tập sau phỏng vấn là tính năng nâng cao sẽ mở rộng ở giai đoạn sau).*
2. **Đáp ứng trực tiếp JD Thực tập (Bosch Digital Academy):**
   - *"Research and prototype GenAI applications for digital learning, simulation, and content generation."*
   - *"Support the development of interactive modules for Digital Academy platforms (e.g., e-learning, virtual labs, AI tutors)."*
   - *"Experience with prompt engineering or fine-tuning AI models."*
   - *"Assist in collecting, cleaning, preprocessing... Work with data pipelines."*

| Trụ cột trong JD | Hiện thực hóa trong AI Interview Trainer |
| :--- | :--- |
| **Content Generation** | Phân tích `JD` + `Project Pitch` + `CV` + `Language Mode`, kết hợp **bộ câu hỏi có sẵn** và **sinh câu hỏi mới từ tri thức bộ đề mẫu (`interview_bank`)** để lập Kịch bản **10–15 câu hỏi chính** (Giới thiệu, Project, Kỹ thuật Cơ bản & Nâng cao) kèm Đáp án ngầm (**Hidden Rubric**). |
| **Simulation** | Giả lập phòng phỏng vấn có trạng thái (**Context-Isolated 2-Agent Simulation**): AI hỏi bằng Text, ứng viên trả lời bằng **Giọng nói (Voice)** theo chế độ ngôn ngữ (EN / VI / Hybrid). AI kiểm tra sát sao nền tảng Intern/Fresher và hỏi xoáy (**Follow-up Probing 2–3 lượt/câu**). |
| **Evaluation & Feedback** | Chấm điểm tách bạch (`Keys` $-$ `Traps`), phân tích điểm mạnh/yếu, hướng cải thiện, đánh giá ngầm tư duy sản phẩm (**Product Thinking**) và chuẩn hóa văn phong trả lời phỏng vấn (**Communication & STAR Polish**). |

---

## 2. Đầu vào (Inputs) & Đầu ra (Outputs)

### 2.1. Đầu vào từ Ứng viên (Linh hoạt Ngôn ngữ & Tương tác Giọng nói)
1. **Target JD (Bắt buộc):** Nội dung mô tả công việc vị trí AI/ML/Data Science (Text).
2. **Candidate's Project Pitch (Bắt buộc):** Đoạn giới thiệu về 1–2 project ứng viên đã thực hiện (bài toán, nguồn dữ liệu, tiền xử lý, mô hình/thuật toán, hàm loss, metric đánh giá, kết quả đạt được).
3. **CV File (Tùy chọn):** File PDF CV để hệ thống trích xuất thêm thông tin kỹ năng và kinh nghiệm.
4. **Ngôn ngữ phỏng vấn — Language Mode (Tùy chọn):** Linh hoạt cấu hình theo đúng thực tế công ty ứng tuyển:
   - **100% Tiếng Anh** hoặc **100% Tiếng Việt**.
   - **Chế độ Kết hợp (Hybrid EN–VI):** Ví dụ phần giới thiệu bản thân, trình bày Project Pitch và Behavioral bằng **Tiếng Anh**, còn phần hỏi xoáy sâu về Technical (Cơ bản & Nâng cao) bằng **Tiếng Việt** (hoặc ngược lại).
5. **Phương thức trả lời trong buổi phỏng vấn:** **AI ra câu hỏi dạng Text — Ứng viên trả lời bằng Giọng nói (Voice Recording $\rightarrow$ Speech-to-Text)** (kèm tùy chọn sửa/nhập text dự phòng).

### 2.2. Đầu ra của Hệ thống
1. **Live Technical Interview Session (10–15 Câu hỏi chính + 2–3 Lượt hỏi xoáy/câu):**
   Phiên phỏng vấn tương tác ở mức **Intern / Fresher** nhưng hỏi nặng và kỹ về bản chất kỹ thuật mà JD yêu cầu, chia làm **4 phần rõ rệt**:
   - **Phần 1 — Giới thiệu & Hành vi (1–2 câu):** Giới thiệu bản thân, định hướng và xử lý tình huống công việc.
   - **Phần 2 — Đào sâu Project cá nhân (3–4 câu):** Xoáy trực diện vào luồng dữ liệu, cách chia tập train/val/test, chống data leakage, lý do chọn model/loss/metric, và cách debug lỗi sai trên chính project của ứng viên.
   - **Phần 3 — Kỹ thuật Cơ bản / Nền tảng bắt buộc theo JD (4–5 câu):** Kiểm tra thật chắc gốc rễ toán, thống kê, ML/DL căn bản, Python/PyTorch, Data Pipeline mà một Intern/Fresher bắt buộc phải nắm vững.
   - **Phần 4 — Kỹ thuật Nâng cao theo JD (2–4 câu):** Đào sâu cơ chế bên dưới của các kiến trúc hiện đại (Attention, Transformer, RAG, Fine-tuning LoRA, Agents, Evaluation) và bài toán vận hành thực tế.
2. **Detailed Post-Interview Evaluation Report (Báo cáo Kết quả Chi tiết):**
   - **Technical Score & Breakdown:** Điểm từng câu kèm phân tích rõ `Matched Keys` (ý đúng) và `Triggered Traps` (bẫy kỹ thuật mắc phải).
   - **Strengths, Weaknesses & Actionable Improvement Plan:** Tổng hợp rõ những mảng kiến thức ứng viên đã nắm chắc, những lỗ hổng kiến thức cơ bản/nâng cao và lộ trình cần cải thiện để đáp ứng JD.
   - **Product Thinking Assessment (Đánh giá Tư duy Sản phẩm):** AI chấm ngầm xuyên suốt buổi phỏng vấn (không hiển thị lộ liễu ở từng câu khi đang hỏi) và tổng hợp thành **một mục nhận xét ngắn gọn ở báo cáo cuối buổi** về tư duy sản phẩm & góc nhìn engineering thực tế của ứng viên.
   - **Interview Style & Communication Polish (Văn phong Phỏng vấn):** Đánh giá cách diễn đạt qua giọng nói (độ mạch lạc, súc tích, thuật ngữ) và viết lại câu trả lời mẫu chuẩn văn phong phỏng vấn / cấu trúc STAR.
   - *(Ghi chú mở rộng: Tính năng tự động tạo học liệu ôn tập sau phỏng vấn từ kho sách `D:\Ebook` được xếp vào phần Nâng cao / Phase 2, tạm gác lại ở giai đoạn MVP này).*

---

## 3. Thiết kế Kho Tri Thức Phỏng Vấn (`data/interview_bank/` — RAG Knowledge Base)

Hệ thống sử dụng bộ tài liệu phỏng vấn thực chiến bạn đã chuẩn bị sẵn làm **Nguồn Tri Thức RAG trung tâm (`interview_bank`)**. Hệ thống **vừa lấy trực tiếp các câu hỏi chuẩn có sẵn**, **vừa dùng chính tri thức và phong cách đặt bẫy của bộ câu hỏi này làm khuôn mẫu (Few-Shot Knowledge)** để sinh thêm các câu hỏi mới phủ kín mọi yêu cầu cơ bản & nâng cao trong JD:

- **3 File PDF Note Phỏng Vấn Gốc (và thư mục ảnh gốc `source_notes_and_images/`):**
  1. `AI_Engineer_Interview_Notes.pdf`: Tổng hợp trọng tâm phỏng vấn AI Engineer từ cơ bản đến nâng cao (LLM Fundamentals, Prompt Engineering, RAG Systems, AI Agents, Fine-tuning vs. RAG, Evaluation & Production, AI System Design).
  2. `Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf`: 50 câu hỏi phỏng vấn cốt lõi kiểm tra nền tảng ML/DL (Transformer, Self-Attention, Overfitting, Bias-Variance, Regularization, Tree/Ensemble, Cross-Validation...).
  3. `Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf`: 26 câu hỏi phỏng vấn giới thiệu bản thân, hành vi/tình huống và cách trả lời mẫu.
- **Các file JSON & Index chuẩn hóa dùng trực tiếp cho Agent 1:**
  1. **`concept_questions.json`:** Đúc kết từ 3 file PDF trên theo các mảng (`ML_Fundamentals`, `DL_PyTorch`, `NLP_LLM`, `GenAI_RAG_Agents`, `Data_Pipeline`, `Behavioral`) và phân cấp độ (`Fundamental` vs. `Advanced`). Mỗi câu lưu sẵn:
     - `question`: Nội dung câu hỏi.
     - `difficulty_tier`: `fundamental` (kiến thức nền bắt buộc của Intern/Fresher) hoặc `advanced` (kiến thức sâu/hệ thống).
     - `must_have_keys`: Danh sách các ý cốt lõi ứng viên cần nêu được (kèm điểm cộng).
     - `red_flags`: Các hiểu nhầm/bẫy phổ biến ứng viên hay mắc phải (kèm mức phạt).
  2. **`project_probing_patterns.json`:** Khuôn mẫu để AI sinh câu hỏi đào sâu vào bất kỳ Project nào ứng viên giới thiệu:
     - *Data & Leakage Probe:* Cách chia tập dữ liệu, xử lý imbalanced data, chống data leakage.
     - *Model & Baseline Probe:* Tại sao chọn model này thay vì baseline đơn giản hơn? Nắm chắc cơ chế toán học của model đang dùng không?
     - *Loss & Metric Probe:* Tại sao dùng hàm loss/metric này? Đánh đổi giữa Precision/Recall hoặc Latency/Accuracy.
     - *Failure Case & Practicality Probe:* Trường hợp nào model đoán sai hoàn toàn? Cách debug và xử lý khi đưa vào thực tế?
- *(Tùy chọn mở rộng Phase 2: Thư mục sách tham khảo `D:\Ebook` được giữ làm nguồn mở rộng sau này khi xây dựng module Ôn tập nâng cao).*

---

## 4. Kiến trúc 2 AI Agents Độc Lập Bộ Nhớ (Context-Isolated 2-Agent Architecture)

Điểm cốt lõi của kiến trúc này là **cơ chế cô lập bộ nhớ và cache (Context & Memory Isolation)** giữa khâu **Ra đề / Chấm thi (Agent 1)** và khâu **Phỏng vấn hỏi xoáy trực tiếp (Agent 2)**:

1. **Agent 1 — `Planner, Rubric & Evaluator Agent` (Chuyên gia Ra đề & Giám khảo — Giữ RAG & Đáp Án Ngầm):**
   - **Pha 1 — Lập Bộ Đề 10–15 Câu & Niêm Phong Đáp Án (Pre-interview):** Phân tích `Target JD`, `Project Pitch`, `CV` và `Language Mode` (EN / VI / Hybrid). Tra cứu `interview_bank/` để thiết lập **10–15 câu hỏi chính** (kết hợp câu lấy trực tiếp và câu sinh mới từ tri thức bộ đề mẫu nhằm kiểm tra kỹ nền tảng cơ bản, kiến thức nâng cao và project theo JD):
     1. **Danh sách 10–15 câu hỏi gốc (Public Questions):** Chia đủ 4 phần (*Giới thiệu $\rightarrow$ Project $\rightarrow$ Kỹ thuật Cơ bản $\rightarrow$ Kỹ thuật Nâng cao*), chỉ chuyển nội dung câu hỏi (Text) và yêu cầu ngôn ngữ sang cho Agent 2.
     2. **Hidden Rubric (`must_have_keys`, `red_flags` & tiêu chí đánh giá ngầm `product_thinking`):** Được **lưu trữ cô lập trong State riêng của Agent 1**, tuyệt đối không truyền vào bộ nhớ của Agent 2.
   - **Pha 3 — Mở Niêm Phong & Xuất Báo Cáo Đánh Giá (Post-interview):** Sau khi buổi phỏng vấn kết thúc, Agent 1 nhận lại toàn bộ **Transcript biên bản phỏng vấn** (đã chuyển từ giọng nói của ứng viên sang text) từ Agent 2, đối chiếu với **Hidden Rubric** để chấm điểm khách quan (**Decomposed Scoring + Penalty Cap**), chỉ ra **Điểm mạnh / Điểm yếu / Hướng cải thiện**, viết vài dòng nhận xét về **Product Thinking**, và chỉnh sửa **Văn phong phỏng vấn**.
2. **Agent 2 — `Isolated Interviewer & Prober Agent` (Người Phỏng Vấn Thực Chiến — Tách Biệt Cache & Memory):**
   - **Pha 2 — Phỏng Vấn (AI Text $\leftrightarrow$ User Voice) & Hỏi Xoáy Độc Lập (Live Simulation):**
     - **Không đọc Cache/Memory của Agent 1:** Agent 2 chỉ nhận danh sách 10–15 câu hỏi gốc + thông tin `JD` & `Project Pitch` + `Language Mode`, hoàn toàn **không biết trước đáp án mẫu (Hidden Rubric)**.
     - **Lợi ích kỹ thuật:** Tránh triệt để lỗi *"Rubric Leakage"* (AI bị mớm sẵn đáp án nên vô tình gợi ý lộ liễu cho ứng viên). Agent 2 hiển thị câu hỏi bằng Text, nhận câu trả lời bằng giọng nói (qua STT) của ứng viên, tự phát hiện điểm mâu thuẫn, kiểm tra xem ứng viên có nắm chắc kiến thức cơ bản thật không hay chỉ nói vẹt thuật ngữ, và tung đòn **hỏi xoáy tự nhiên (Follow-up 2–3 lượt/câu)**.

```mermaid
flowchart TD
    Input["Inputs:<br/>1. Target JD (Text)<br/>2. Candidate Project Pitch<br/>3. CV File (Optional)<br/>4. Language Mode (EN / VI / Hybrid)"] --> Agent1_Plan

    subgraph Agent1_Scope["AGENT 1: Planner, Rubric & Evaluator Agent (Grading Brain)"]
        direction TB
        Agent1_Plan["Pha 1: Lập 10-15 Câu hỏi (Có sẵn + Sinh mới từ tri thức mẫu)<br/>(4 Phần: Intro -> Project -> Cơ bản -> Nâng cao)"]
        Bank[("interview_bank/ RAG<br/>(3 PDF Notes + JSON Câu hỏi & Bẫy)")]
        SecretRubric[("🔒 Sealed Hidden Rubric<br/>(Keys, Traps & Tiêu chí ngầm)<br/>Chỉ Agent 1 được đọc")]

        Bank <-->|"Lấy câu có sẵn & Học tri thức sinh câu mới"| Agent1_Plan
        Agent1_Plan -->|"Lưu ngầm (Cô lập với Agent 2)"| SecretRubric

        Agent1_Eval["Pha 3: Chấm điểm & Xuất Báo Cáo Chi Tiết<br/>(Decomposed Scoring + Điểm mạnh/yếu + Văn phong + Product Thinking)"]
        SecretRubric -->|"Mở niêm phong để chấm"| Agent1_Eval
        Bank <-->|"Đối chiếu kiến thức chuẩn"| Agent1_Eval
    end

    Agent1_Plan ==>|"Chỉ truyền: 10-15 Câu hỏi gốc (Text) +<br/>JD/Project Context + Language Mode<br/>(KHÔNG truyền Rubric/Cache)"| Agent2_Interview

    subgraph Agent2_Scope["AGENT 2: Isolated Interviewer & Prober Agent (Memory-Isolated Senior Interviewer)"]
        direction TB
        Agent2_Interview["Pha 2: AI hiển thị Câu hỏi (Text)<br/>(Theo Language Mode: EN / VI / Hybrid)"]
        User(["🎙️ Ứng viên trả lời bằng Giọng nói<br/>(Voice -> Speech-to-Text)"])
        Prober{"Phân tích câu trả lời trực tiếp:<br/>Nắm chắc cơ bản chưa? Có mâu thuẫn /<br/>học vẹt / thiếu thực tế không?"}

        Agent2_Interview --> User
        User --> Prober
        Prober -->|"Chưa chắc gốc / Mâu thuẫn / Cần đào sâu<br/>(Sinh câu hỏi xoáy Text tối đa 2-3 lượt/câu)"| Agent2_Interview
    end

    Prober ==>|"Hoàn thành 10-15 câu hỏi<br/>Gửi toàn bộ Interview Transcript"| Agent1_Eval

    Agent1_Eval --> Output["Báo cáo Kết quả Chi tiết:<br/>1. Điểm số chi tiết (Keys vs. Traps) & JD Fit<br/>2. Điểm mạnh, Điểm yếu & Hướng cải thiện<br/>3. Nhận xét tổng quan về Product Thinking<br/>4. Góp ý & Chuẩn hóa Văn phong Phỏng vấn (STAR)"]
```

---

## 5. Các Cơ chế Kỹ thuật Cốt lõi (Core Engineering Mechanisms)

### 5.1. Kỹ thuật "Hybrid Question Sourcing & Reverse Rubric Generation" (Tại Agent 1 — Pha 1)
Khi **Agent 1 (`Planner, Rubric & Evaluator Agent`)** thiết kế bộ **10–15 câu hỏi chính**, nó kết hợp **Câu hỏi có sẵn** và **Sinh câu hỏi mới từ tri thức mẫu (`interview_bank`)** theo cấu trúc 4 phần:
- **Cơ chế chọn & sinh câu hỏi:**
  1. *Tái sử dụng câu hỏi tinh hoa có sẵn:* Những chủ đề trong JD đã có câu hỏi sát trong `interview_bank` (3 file PDF Notes) sẽ được lấy trực tiếp để giữ nguyên chất lượng thực chiến.
  2. *Sinh câu hỏi mới từ tri thức bộ đề mẫu:* Với các yêu cầu đặc thù trong JD, Project riêng của ứng viên, hoặc các khía cạnh cơ bản/nâng cao cần kiểm tra sâu hơn, Agent 1 dùng các câu và kiến thức trong `interview_bank` làm **Few-Shot & RAG Knowledge** để sinh câu hỏi mới có cùng độ sắc bén.
- **Thứ tự sinh ngược (Reverse Schema Generation):** Với mọi câu hỏi mới được sinh ra, Agent 1 bắt buộc điền vào Pydantic Schema theo thứ tự ngược để đảm bảo câu hỏi đánh trúng bản chất:
  1. `core_technical_truth`: Nguyên lý kỹ thuật cơ bản/nâng cao chuẩn xác *(Giữ kín tại Agent 1)*.
  2. `common_misconceptions_traps`: Các lỗi sai / bẫy (Red Flags) mà Intern/Fresher hay nhầm lẫn hoặc học vẹt *(Giữ kín tại Agent 1)*.
  3. `must_have_keys`: Các ý chính bắt buộc phải nắm vững kèm điểm số từng ý *(Giữ kín tại Agent 1)*.
  4. `question_payload_for_agent2`: Chỉ trích xuất nội dung câu hỏi (Text), phân loại phần (*Intro / Project / Fundamental / Advanced*) và ngôn ngữ yêu cầu (`expected_language`: EN / VI) để chuyển sang cho **Agent 2**. *(Không lộ tiêu chí chấm hay Product Thinking cho User/Agent 2 ở từng câu).*

### 5.2. Kỹ thuật "Context-Isolated Probing" — Hỏi xoáy kiểm tra gốc rễ & bản chất (Tại Agent 2 — Pha 2)
Vì **Agent 2 (`Isolated Interviewer & Prober Agent`)** bị cô lập hoàn toàn khỏi cache/memory của Agent 1, nó lắng nghe câu trả lời giọng nói (đã chuyển sang text qua STT) của ứng viên như một Senior Engineer thực thụ, đặc biệt tập trung kiểm tra xem ứng viên **có thực sự nắm chắc kiến thức cơ bản của Intern/Fresher hay chỉ nhớ mang máng thuật ngữ**:
- Sau mỗi câu trả lời của ứng viên ở từng câu trong 10–15 câu chính, **Agent 2** phân tích trực tiếp lập luận vừa nghe được.
- **Nếu phát hiện ứng viên trả lời hời hợt phần cơ bản, mâu thuẫn logic, hoặc có dấu hiệu học vẹt (và số lượt hỏi vặn `< 2–3 lượt`):**
  - **Agent 2** tự sinh câu hỏi vặn (**Follow-up Probe** dạng Text) bằng 1 trong **5 Đòn Hỏi Xoáy (Probing Playbook)**:
    1. *Fundamental Drill-Down (Kiểm tra gốc rễ cơ bản):* Yêu cầu giải thích bản chất toán học, ý nghĩa tham số, hoặc cơ chế hoạt động bên dưới thuật ngữ ứng viên vừa nêu.
    2. *Counter-Example (Phản ví dụ):* Đưa con số hoặc trường hợp dữ liệu cụ thể làm bộc lộ mâu thuẫn trong lời ứng viên.
    3. *Constraint Change (Đổi ràng buộc):* Thay đổi giả định kích thước dữ liệu (ít mẫu, lệch nhãn) hoặc tài nguyên phần cứng xem ứng viên xử lý thế nào.
    4. *Ablation Probe (Thử nghiệm lược bỏ):* Hỏi điều gì xảy ra nếu bỏ đi thành phần/bước tiền xử lý/hàm chuẩn hóa mà ứng viên vừa nêu.
    5. *Practical Scenario Check (Tình huống thực tế):* Đặt tình huống đưa model vào chạy thực tế (dữ liệu nhiễu, yêu cầu latency thấp, giới hạn chi phí) xem ứng viên xử lý thế nào.

### 5.3. Công thức Chấm điểm Tách bạch & Đánh giá Tổng hợp (Tại Agent 1 — Pha 3)
Ở cuối buổi phỏng vấn, **Agent 1** nhận toàn bộ Transcript (của 10–15 câu hỏi chính cùng các lượt trả lời hỏi xoáy) và mở **Hidden Rubric** đã lưu ở Pha 1 ra để chấm trong **1 lần tổng hợp duy nhất**:

$$\text{Question Score} = \max\Big(0, \;\; \sum (\text{Điểm Key đúng}) - \sum (\text{Điểm phạt dính Bẫy})\Big)$$

- **Cơ hội tự sửa lỗi qua các lượt hỏi xoáy của Agent 2:** Nếu ứng viên dính bẫy ở lượt trả lời đầu nhưng **tự nhận ra và sửa đúng** khi bị Agent 2 hỏi vặn ở các lượt Follow-up $\rightarrow$ Chỉ bị trừ nhẹ (`-0.5đ`).
- **Quy tắc khống chế trần (Penalty Cap):** Nếu ứng viên mất gốc kiến thức cơ bản hoặc dính lỗi sai bản chất nghiêm trọng (**Critical Red Flag**) và vẫn bảo vệ quan điểm sai sau khi đã được Agent 2 hỏi vặn $\rightarrow$ Trừ điểm phạt và **khống chế điểm tối đa của câu đó không vượt quá 5.0/10** (dù trước đó có liệt kê trúng nhiều keyword).
- **Đánh giá ngầm Tư duy Sản phẩm (`Product Thinking`):** Agent 1 chấm ngầm dựa trên cách ứng viên giải quyết các bài toán thực tế xuyên suốt buổi phỏng vấn (đặc biệt ở phần Project & Tình huống thực tế), từ đó cộng điểm thưởng vào đánh giá chung và viết **một mục nhận xét riêng vài dòng trong báo cáo cuối buổi** cho ứng viên biết.

---

## 6. Tech Stack & Cấu trúc Thư mục Dự án (`D:\ai interview trainer`)

### 6.1. Công nghệ sử dụng (Tech Stack)
- **Ngôn ngữ & Cloud Deployment:** Python 3.10+, đóng gói Docker deploy trên **Google Cloud Run (`\$300` Credit)** hoặc **AWS (`\$200` Credit)** (Scale-to-Zero).
- **Agentic Workflow & State Isolation:** `LangGraph` (hoặc Python State Machine thuần) với **2 Context States tách biệt** (`AcademicPlannerEvaluatorState` cho Agent 1 và `IsolatedInterviewSessionState` cho Agent 2) + `Pydantic` (Structured Outputs).
- **Voice Input (Speech-to-Text — STT):** Thu âm giọng nói trực tiếp của ứng viên trên Web UI và chuyển sang văn bản (qua `Whisper` / `Groq Whisper` / `Gemini Multimodal Audio` hoặc `Web Speech API` hỗ trợ tiếng Việt & tiếng Anh).
- **LLM API & Model Routing:**
  - **Agent 1 (`Planner & Evaluator`):** Model mạnh về đọc RAG context, kết hợp câu hỏi có sẵn + sinh câu hỏi mới chuẩn JSON Schema và suy luận chấm điểm sâu.
  - **Agent 2 (`Isolated Interviewer`):** Model mạnh về phản xạ hội thoại tự nhiên, tốc độ nhanh và hỏi xoáy kiểm tra kiến thức cơ bản/nâng cao sắc bén.
- **Document Parsing & RAG:** `PyMuPDF` (`fitz`) để đọc PDF (CV & 3 file Interview Notes) + `FAISS` / `ChromaDB` / `SQLite FTS5` siêu nhẹ đóng gói sẵn.
- **Frontend UI:** `Streamlit` (hoặc FastAPI + Web UI) gồm Sidebar nhập JD / Project Pitch / Upload CV / Chọn chế độ ngôn ngữ EN-VI-Hybrid, Màn hình phỏng vấn (AI hiện Text câu hỏi — Ứng viên bấm nút Mic trả lời bằng giọng nói), và Tab Báo cáo Kết quả Chi tiết.

### 6.2. Cấu trúc Thư mục (Directory Structure)
```text
D:\ai interview trainer\
├── AI_Interview_Trainer_Blueprint.md       # Tài liệu thiết kế tổng thể (Master Blueprint)
├── data/
│   ├── interview_bank/                     # Kho tài liệu & câu hỏi phỏng vấn thực tế (Nguồn RAG chính)
│   │   ├── AI_Engineer_Interview_Notes.pdf
│   │   ├── Cam_Nang_Phong_Van_AI_ML_50_Cau_Hoi.pdf
│   │   ├── Top_26_Cau_Hoi_Phong_Van_Xin_Viec.pdf
│   │   ├── source_notes_and_images/        # Ảnh gốc dùng để trích xuất nội dung (Vision/OCR)
│   │   ├── concept_questions.json          # Kho câu hỏi cơ bản & nâng cao + Keys + Traps
│   │   └── project_probing_patterns.json   # Khuôn mẫu hỏi xoáy vào Project
│   ├── vector_db/                          # Index RAG nhẹ tạo từ interview_bank/
│   └── reference_books/                    # (Dành cho mở rộng Phase 2: Ôn tập sau phỏng vấn)
├── src/
│   ├── config.py                           # Cấu hình Model cho 2 Agents & STT
│   ├── ingest_notes.py                     # Data Pipeline: Đọc 3 PDF Notes + JSON & tạo RAG Index
│   ├── retriever.py                        # Các hàm tra cứu interview_bank (chỉ gắn cho Agent 1)
│   ├── voice_stt.py                        # Module thu âm & chuyển giọng nói ứng viên sang Text (STT)
│   ├── schemas.py                          # Pydantic Schemas (Tách biệt Public Question vs. Sealed Rubric)
│   ├── agents.py                           # 2 Agents độc lập memory: (1) PlannerEvaluator, (2) IsolatedInterviewer
│   └── workflow.py                         # Điều phối luồng 10-15 câu: Agent 1 (Plan) -> Agent 2 (Interview) -> Agent 1 (Eval)
├── app.py                                  # Giao diện ứng dụng (Text Question <-> Voice Answer + Report)
├── Dockerfile                              # Đóng gói container để deploy lên Google Cloud Run / AWS
├── requirements.txt                        # Danh sách thư viện Python
└── README.md                               # Tài liệu giới thiệu kiến trúc dự án để gắn vào CV
```

---

## 7. Kế hoạch Thực hiện Ngắn gọn (10–14 Ngày)

- **Giai đoạn 1 (Ngày 1–3) — Data Pipeline & Interview Knowledge Base:**
  - Khởi tạo cấu trúc project tại `D:\ai interview trainer`.
  - Chuẩn hóa `concept_questions.json` (phân loại rõ `fundamental` và `advanced` từ 3 file Notes) và `project_probing_patterns.json`.
  - Viết `ingest_notes.py` để tạo RAG Index gọn nhẹ từ `data/interview_bank/`.
- **Giai đoạn 2 (Ngày 4–7) — Core 2-Agent Context-Isolated Workflow & Voice STT:**
  - Định nghĩa Pydantic Schemas trong `schemas.py` (tách riêng `SealedRubricSchema` chỉ dành cho Agent 1 và `PublicQuestionSchema` truyền cho Agent 2).
  - Xây dựng **2 Agents độc lập bộ nhớ** trong `agents.py`:
    1. `Planner, Rubric & Evaluator Agent` (Đầu buổi: Chọn câu có sẵn + Sinh câu mới từ tri thức mẫu cho đủ **10–15 câu** qua 4 phần *Intro, Project, Cơ bản, Nâng cao* $\rightarrow$ Cuối buổi: *Chấm điểm, phân tích điểm mạnh/yếu, nhận xét Product Thinking & sửa văn phong phỏng vấn*).
    2. `Isolated Interviewer & Prober Agent` (Không đọc cache/rubric của Agent 1, hiển thị câu hỏi Text, nhận câu trả lời từ giọng nói của user và hỏi xoáy 2–3 lượt/câu).
  - Tích hợp module `voice_stt.py` để chuyển giọng nói trả lời của ứng viên thành Text chính xác (cả tiếng Việt, tiếng Anh và thuật ngữ chuyên ngành).
- **Giai đoạn 3 (Ngày 8–10) — Giao diện UI & Deploy Cloud (GCP / AWS):**
  - Xây dựng giao diện `app.py` (nhập JD, Project Pitch, upload CV, chọn ngôn ngữ, nút bấm Mic trả lời phỏng vấn và trang Báo cáo đánh giá chi tiết).
  - Đóng gói Docker và deploy thử nghiệm lên **Google Cloud Run** (hoặc **AWS**).
  - Hoàn thiện `README.md` nhấn mạnh cơ chế **Context Isolation giữa 2 Agents** để đưa vào CV ứng tuyển.
- **Giai đoạn 4 (Mở rộng sau / Future Work):**
  - Khi hệ thống phỏng vấn cốt lõi đã vận hành trơn tru, mới thiết kế thêm tính năng nâng cao: Ôn tập sau phỏng vấn từ kho sách tham khảo.
