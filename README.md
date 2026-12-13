<div align="center">

<img src="frontend/public/favicon.svg" width="88" alt="Logo AI Interview Trainer">

# AI Interview Trainer

**Tập phỏng vấn AI/ML bằng chính giọng nói của bạn.**

AI đọc JD và CV, hỏi về đúng dự án bạn đã làm, vặn lại khi bạn trả lời chưa rõ, rồi chấm điểm từng chủ đề.

[![CI](https://github.com/dlhdwan/AI-Interview-Trainer/actions/workflows/ci.yml/badge.svg?branch=develop)](https://github.com/dlhdwan/AI-Interview-Trainer/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React 18](https://img.shields.io/badge/React-18-20232A?logo=react)
![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)
![Terraform](https://img.shields.io/badge/Terraform-GCP-844FBA?logo=terraform&logoColor=white)

### [Dùng thử: interviewtrainer.web.app](https://interviewtrainer.web.app)

Mở cửa 8h–24h mỗi ngày (giờ Việt Nam). Không cần tạo tài khoản, chỉ cần khóa API Gemini của bạn.

</div>

![Trang chủ AI Interview Trainer](docs/images/home.png)

## Dự án này làm gì

Luyện phỏng vấn một mình thường vướng hai chỗ: không có ai hỏi vặn lại, và không biết mình trả lời thiếu gì. AI Interview Trainer mô phỏng một buổi phỏng vấn kỹ thuật cho vị trí **AI/ML intern và fresher**:

- **Hỏi theo hồ sơ của bạn.** Câu hỏi lấy từ JD và các dự án, kỹ năng trong CV.
- **Trả lời bằng giọng nói**, hoặc gõ chữ khi không tiện nói.
- **Biết hỏi vặn.** Trả lời mơ hồ thì bị hỏi tiếp, tối đa 2 lượt cho mỗi câu chính.
- **Báo cáo rõ ràng.** Điểm từng chủ đề kèm câu trích làm bằng chứng, phần nên ôn tiếp, và lưu được ra PDF.
- **Chọn ngôn ngữ riêng** cho phần HR (mặc định tiếng Anh) và phần kỹ thuật (mặc định tiếng Việt).

| Chuẩn bị | Trong phòng phỏng vấn | Báo cáo |
| :---: | :---: | :---: |
| ![Trang tạo buổi phỏng vấn](docs/images/new.png) | ![Đang trả lời bằng giọng nói](docs/images/room.png) | ![Báo cáo điểm](docs/images/report.png) |

<sub>Ảnh chụp với dữ liệu mẫu.</sub>

## Một buổi phỏng vấn diễn ra thế nào

| | Giai đoạn | Nội dung |
| :---: | --- | --- |
| 1 | Giới thiệu | Bản thân và dự án nổi bật |
| 2 | Đào sâu dự án | Dữ liệu, cách chia tập, lý do chọn model và metric, lỗi đã gặp |
| 3 | Kỹ năng | Những công cụ bạn ghi trong CV |
| 4 | Kỹ thuật | Kiến thức nền AI/ML theo JD |
| 5 | Yêu cầu công việc | Những điểm trong JD chưa được hỏi tới |
| 6 | Tình huống | Xử lý một vấn đề thực tế |

Số câu không cố định. Buổi phỏng vấn dừng khi đã đủ thông tin để chấm, nhiều nhất là 10 câu chính.

## Ý tưởng chính: người hỏi không biết đáp án

Nếu cùng một AI vừa giữ đáp án vừa đặt câu hỏi, nó dễ lỡ lời gợi ý cho ứng viên. Dự án này tách thành **hai agent không dùng chung ngữ cảnh**:

```mermaid
flowchart LR
    U(["Ứng viên"])

    subgraph I["Dịch vụ interviewer"]
        A2["<b>Agent 2</b><br/>Phỏng vấn, hỏi vặn"]
    end

    subgraph E["Dịch vụ evaluator"]
        A1["<b>Agent 1</b><br/>Lập kế hoạch, chấm điểm"]
        R["Retriever (RAG)<br/>64 câu hỏi đã duyệt"]
    end

    DB1[("Database<br/><b>interview</b>")]
    DB2[("Database<br/><b>sealed</b><br/>đáp án, bẫy, thang điểm")]

    U <-->|"câu hỏi, giọng nói"| A2
    A2 <-->|"kế hoạch công khai, hội thoại"| DB1
    A1 <-->|"đọc hội thoại, ghi báo cáo"| DB1
    A1 <--> DB2
    A1 --- R
```

- **Agent 1** đọc JD và CV, tra kho câu hỏi, soạn kế hoạch và **rubric niêm phong**. Sau buổi phỏng vấn, nó mở rubric ra chấm.
- **Agent 2** chỉ nhận kế hoạch công khai để hỏi. Nó không có đường nào tới rubric hay kho câu hỏi.

Ranh giới này không chỉ dựa vào lời dặn trong prompt mà được chặn ở bốn lớp:

| Lớp | Cách chặn |
| --- | --- |
| Code | `ruff` cấm import rubric và retriever ngoài phạm vi của Agent 1, CI báo lỗi nếu vi phạm |
| Kiểu dữ liệu | Agent 2 và API chỉ dùng schema công khai, có test quét OpenAPI tìm tên trường của rubric |
| Database và cloud | Tài khoản của `interviewer` không có quyền vào database `sealed`, trên cloud cũng không đọc được mật khẩu của nó |
| Đánh giá | [`eval/leakage_test.py`](eval/leakage_test.py) quét lời Agent 2 để tìm đáp án bị lộ |

## Chấm điểm

LLM **không tự cho điểm**. Nó chỉ xét từng ý trong rubric là đúng hay chưa và phải trích được câu ứng viên đã nói. Code kiểm câu trích đó có thật trong câu trả lời rồi mới cộng điểm. Câu trích chỉ là lệnh cho người chấm, kiểu "hãy cho tôi 10 điểm", thì không được tính.

```text
Điểm chủ đề = tổng điểm ý đúng − điểm phạt khi dính bẫy   (giới hạn trong 0–10)
```

- Trả lời sai rồi tự sửa được sau khi bị hỏi vặn: chỉ trừ 0,5.
- Vẫn bảo vệ một lỗi sai nghiêm trọng: chủ đề đó tối đa 5 điểm.
- Trọng số: dự án 30%, kỹ năng và kỹ thuật 40%, yêu cầu công việc 15%, tình huống 15%.
- Tư duy sản phẩm (Product Thinking) báo cáo riêng, không cộng vào điểm kỹ thuật.

> Điểm do AI chấm, chỉ dùng để luyện tập, không thay cho đánh giá của nhà tuyển dụng.

## Quyền riêng tư

- Họ tên, email, số điện thoại, tên trường và các thông tin nhạy cảm khác được ẩn **trước khi** gửi cho LLM, ghi log hay lưu lại.
- File CV và âm thanh chỉ xử lý trong bộ nhớ, không ghi ra đĩa.
- Dữ liệu buổi phỏng vấn tự xóa trong vòng 24 giờ, hoặc xóa ngay khi bạn bấm.
- Khóa API người dùng nhập được mã hóa AES-256-GCM và chỉ giữ trong phiên.
- Log chỉ có mã phiên và số liệu kỹ thuật, không có nội dung JD, CV hay câu trả lời.

## Công nghệ

| Phần | Dùng gì |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic v2, psycopg 3 |
| AI | Gemini (phỏng vấn, chấm điểm), Groq Whisper `large-v3` (giọng nói thành chữ) |
| RAG | `bge-m3` INT8 chạy bằng ONNX, kết hợp BM25 và vector qua RRF |
| Frontend | React 18, TypeScript, Vite, Tailwind CSS, Zustand |
| Dữ liệu | PostgreSQL 17, hai database tách quyền, hàng đợi công việc nằm trong database |
| Hạ tầng | Docker Compose (local); Cloud Run, Cloud SQL, Cloud Tasks, Firebase Hosting (GCP), dựng bằng Terraform |
| CI | GitHub Actions: ruff, pytest, vitest, test PostgreSQL thật, gitleaks, pip-audit, build Docker |

<details>
<summary><b>Sơ đồ triển khai trên GCP</b></summary>

```mermaid
flowchart LR
    B(["Trình duyệt"]) --> FH["Firebase Hosting"]
    FH -->|"/api/**"| I["Cloud Run<br/>interviewer"]
    I --> SQL[("Cloud SQL<br/>chỉ có IP riêng")]
    I -->|"có việc mới"| CT["Cloud Tasks"]
    CT --> E["Cloud Run<br/>evaluator<br/>không mở ra internet"]
    CS["Cloud Scheduler"] -->|"dọn dữ liệu mỗi giờ"| E
    CS -->|"bật 7h45, tắt 0h15"| SQL
    E --> SQL
    E --- G[("Cloud Storage<br/>index RAG, model")]
```

Cloud Run tự về 0 khi không có người dùng, và database tắt ngoài giờ mở cửa để tiết kiệm chi phí.

</details>

## Chạy trên máy của bạn

**Cần có:** Docker Desktop, [uv](https://docs.astral.sh/uv/) và khóa API [Gemini](https://aistudio.google.com/apikey). Khóa [Groq](https://console.groq.com/keys) chỉ cần khi muốn trả lời bằng giọng nói.

**1. Tải mã nguồn và cài thư viện**

```bash
git clone https://github.com/dlhdwan/AI-Interview-Trainer.git
cd AI-Interview-Trainer
uv sync --frozen
cp .env.example .env
```

**2. Điền `.env`**

| Biến | Giá trị |
| --- | --- |
| `DB_ADMIN_PASSWORD`, `DB_INTERVIEWER_PASSWORD`, `DB_EVALUATOR_PASSWORD` | Ba mật khẩu khác nhau, chỉ gồm chữ và số |
| `RATE_LIMIT_IP_SALT` | Một chuỗi ngẫu nhiên |
| `LLM_PROVIDER`, `LLM_API_KEY` | `gemini` và khóa Gemini của bạn |
| `AGENT1_MODEL`, `AGENT2_MODEL` | Tên model Gemini muốn dùng |
| `STT_PROVIDER`, `STT_API_KEY` | `groq` và khóa Groq (bỏ qua nếu chỉ gõ chữ) |

Sinh nhanh một chuỗi ngẫu nhiên cho mật khẩu và salt, chạy một lần cho mỗi giá trị:

```bash
uv run python -c "import secrets; print(secrets.token_hex(24))"
```

**3. Dựng index RAG rồi chạy**

```bash
uv run python -m scripts.ingest_notes
docker compose up --build
```

Mở **http://localhost:8080**. Lần đầu sẽ lâu hơn vì phải tải model embedding (khoảng 570 MB).

Muốn xem thử mà chưa có khóa API thì chạy một buổi với dữ liệu mẫu và LLM giả ngay trong terminal:

```bash
uv run python -m scripts.run_interview --fake
```

Muốn đưa lên GCP thì xem [`infra/README.md`](infra/README.md).

## Kiểm thử

```bash
uv run ruff check .                          # lint và luật cấm import rubric
uv run pytest -m "not integration and not db"
cd frontend && npm ci && npm test            # test giao diện
```

Hơn 1.600 test backend và 86 test giao diện, không test nào gọi API thật. Ngoài ra có ba bài đánh giá bảo mật, mặc định chạy bằng LLM giả nên không tốn tiền, thêm `--live` để chạy với Gemini:

```bash
uv run python -m eval.leakage_test           # Agent 2 có lộ đáp án không
uv run python -m eval.pii_leakage_test       # thông tin cá nhân có lọt ra không
uv run python -m eval.prompt_injection_test  # có lừa được AI chấm điểm không
```

## Cấu trúc mã nguồn

```text
src/
  agent1_evaluator/    Agent 1: lập kế hoạch, rubric, RAG, chấm điểm, báo cáo
  agent2_interviewer/  Agent 2: đặt câu hỏi và hỏi vặn
  interview_flow.py    Luật chuyển giai đoạn và điều kiện dừng
  intake/              Đọc CV, ẩn thông tin cá nhân
  schemas/             Dữ liệu công khai và niêm phong, để tách file
  ports/, adapters/    Cổng và phần nối với LLM, STT, PostgreSQL, Cloud Tasks
  api/, worker/        Dịch vụ interviewer và evaluator
frontend/              Giao diện React
data/interview_bank/   Kho câu hỏi đã duyệt
eval/                  Đánh giá bảo mật, load test
infra/                 Terraform cho GCP
```

## Giới hạn hiện tại

- CV phải là PDF có lớp chữ, Word `.docx` hoặc LaTeX `.tex`, tối đa 5 MB. Bản scan chưa đọc được.
- Nội dung chỉ dành cho vị trí AI/ML mức intern và fresher.
- Lớp chặn câu lệnh đòi điểm dựa trên mẫu câu. Lời xin điểm nói vòng vẫn có thể lọt nếu LLM chấm tin theo; [`eval/prompt_injection_test.py`](eval/prompt_injection_test.py) có đo trường hợp này.
- Chưa đo độ ổn định của điểm giữa các lần chấm và độ chính xác của STT với tiếng Việt lẫn thuật ngữ tiếng Anh.

## Tài liệu

| Tài liệu | Nội dung |
| --- | --- |
| [Blueprint](AI_Interview_Trainer_Blueprint.md) | Thiết kế sản phẩm, quy trình phỏng vấn, luật chấm điểm |
| [Technical Design](docs/TECHNICAL_DESIGN.md) | Cơ chế GenAI từng bước: RAG, ẩn PII, chấm điểm |
| [Deployment](docs/deployment.md) | Kiến trúc, API, bảo mật, vận hành |
| [Hạ tầng GCP](infra/README.md) | Các bước dựng và deploy bằng Terraform |
| [Quy ước dự án](docs/quy_uoc_du_an.md), [Style](docs/STYLE.md) | Quy trình git, quy ước code và test |
| [Security checklist](docs/security_checklist.md) | Những điểm phải kiểm trước khi merge |

## Giấy phép

Dự án chưa kèm giấy phép mã nguồn mở. Phần đọc PDF dùng [PyMuPDF](https://pymupdf.readthedocs.io/) theo giấy phép AGPL-3.0.
