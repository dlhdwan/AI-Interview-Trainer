# Load test bằng LLM/STT giả

Bắn tải vào cả hệ thống (nginx, `interviewer`, `evaluator`, PostgreSQL) mà không tốn tiền API: LLM và
STT được thay bằng bản giả có độ trễ cố định (`LLM_PROVIDER=fake`, `STT_PROVIDER=fake`), trả đầu ra
mẫu hợp lệ theo schema. Kết quả đo được độ trễ của hệ thống, hàng đợi job và giới hạn tài nguyên,
**không** đo chất lượng câu hỏi hay điểm chấm.

> **Chỉ chạy trên máy local hoặc staging tách biệt. Không bao giờ chạy với provider thật, và không
> bao giờ bật provider `fake` ở production.** `Settings` và các factory adapter từ chối `fake` khi
> `APP_ENV=production`; file override còn ép `APP_ENV=development`.

## Chuẩn bị

1. Cần file `.env` ở gốc repo (xem `.env.example`) với mật khẩu DB và `RATE_LIMIT_IP_SALT`. Không cần
   khóa API nào.
2. Dựng index RAG giả. Index thật dựng bằng `Xenova/bge-m3` (1024 chiều) không khớp bộ embedding giả
   (64 chiều) mà `evaluator` dùng khi `EMBEDDING_PROVIDER=fake`, nên phải dựng một index riêng:

   ```bash
   uv run python -m scripts.ingest_notes --provider fake --no-notes --out data/cache/vector_db_loadtest
   ```

   Lệnh này chỉ đọc `concept_questions.json`, chạy vài giây, không tải model. Thư mục đích nằm trong
   `data/cache/` (đã được `.gitignore`) và không đụng tới index thật ở `data/vector_db/`. File
   `docker-compose.loadtest.yml` mount thư mục này thay cho `data/vector_db` của `evaluator`.
3. Cài locust (nhóm dependency `eval`, chạy bằng `uv run --group eval`, không cần cài riêng).

## Chạy hệ thống ở chế độ load test

```bash
docker compose -f docker-compose.yml -f docker-compose.loadtest.yml up --build
```

File override chỉ đổi biến môi trường của `interviewer` và `evaluator`:

| Biến | Giá trị | Lý do |
|---|---|---|
| `APP_ENV` | `development` | Không thể là production khi dùng provider giả |
| `LLM_PROVIDER`, `STT_PROVIDER`, `EMBEDDING_PROVIDER` | `fake` | Không gọi dịch vụ ngoài |
| `BYOK_ENABLED` | `false` | Không cần khóa người dùng |
| `FAKE_LLM_LATENCY_MS`, `FAKE_STT_LATENCY_MS` | 800 và 300 (đổi qua `.env` hoặc biến shell) | Độ trễ mỗi lời gọi giả |
| `SESSIONS_PER_IP_PER_HOUR`, `INPUT_ERRORS_PER_IP_PER_HOUR` | rất lớn | Một máy locust bắn mọi request từ một IP |
| `ANSWER_MIN_INTERVAL_SECONDS` | `0` | Cho phép trả lời liên tiếp |
| `MAX_ANSWER_ATTEMPTS_PER_SESSION` | `200` | Không chặn phiên dài |
| `DEFAULT_MAX_ACTIVE_SESSIONS` | `1000` | Xem lưu ý dưới đây |

Lưu ý về trần phiên đồng thời: sau khi migrate, bảng `runtime_config` đã có một dòng
`max_active_sessions = 20` và dòng này **thắng** `DEFAULT_MAX_ACTIVE_SESSIONS` (biến chỉ dùng khi
bảng trống). Với 20 người dùng ảo trở lên, một phần yêu cầu tạo phiên sẽ nhận 503 "phòng chờ đầy".
Đó là hành vi đúng và có thể là thứ bạn muốn đo. Muốn nâng trần để đo tải xử lý thuần túy, chạy bằng
role chủ sở hữu (API chờ tối đa 30 giây để thấy giá trị mới):

```bash
docker compose exec postgres psql -U postgres -d interview \
  -c "UPDATE runtime_config SET max_active_sessions = 1000 WHERE id = 1;"
```

Chờ `evaluator` khỏe (`docker compose ps`) rồi mới bắn tải. Mở `http://localhost:8080` để thử tay một
phiên bằng JD/CV mẫu trong thư mục này trước khi chạy locust.

## Chạy locust

Locust bắn qua nginx của `frontend` (`http://localhost:8080`), gửi header `Origin` khớp
`ALLOWED_ORIGINS`, giữ cookie phiên và dùng JD/CV mẫu `sample_jd.txt`, `sample_cv.tex`. Hai file này
phải giữ nguyên nội dung: đầu ra mẫu của LLM giả trích dẫn đúng hai văn bản đó (bước kiểm bằng chứng
của planner sẽ loại các nhu cầu không khớp nếu JD/CV khác).

Headless, 20 người dùng ảo, tăng 2 người mỗi giây, chạy 5 phút, ghi CSV:

```bash
uv run --group eval locust -f eval/load_test/locustfile.py --headless \
  -u 20 -r 2 -t 5m --csv eval/load_test/result --only-summary
```

Có giao diện web (mở `http://localhost:8089`):

```bash
uv run --group eval locust -f eval/load_test/locustfile.py
```

Biến môi trường tùy chọn: `LOADTEST_HOST`, `LOADTEST_ORIGIN`, `LOADTEST_MAX_ANSWERS`,
`LOADTEST_READY_TIMEOUT`, `LOADTEST_REPORT_TIMEOUT`, `LOADTEST_POLL_SECONDS`,
`LOADTEST_THINK_SECONDS` (mô tả ở đầu `locustfile.py`). Mỗi người dùng ảo lặp lại vòng đời một phiên:
`GET /config`, `POST /sessions` (JD, CV, `consent=true`), hỏi trạng thái tới `ready`, `POST /start`,
`POST /answers` cho từng câu (phiên mẫu có 6 câu chính), `POST /finish` nếu còn đang phỏng vấn, hỏi
`GET /report` tới khi có, `DELETE /sessions/{id}`.

## Đọc kết quả

- **Độ trễ (p50, p95)** của từng route nằm ở bảng percentile. Các URL có ID phiên được gom thành
  `/api/v1/sessions/[id]/...`. `POST /sessions` và `POST /answers` gồm ít nhất một lời gọi LLM giả
  nên sàn độ trễ xấp xỉ `FAKE_LLM_LATENCY_MS`; chênh lệch so với sàn đó mới là chi phí của hệ thống.
- **Tỉ lệ lỗi** (cột `# fails`) phải gần 0%. Lỗi 5xx ngoài 503 phòng chờ, 401, 409 `turn_mismatch`
  đều là lỗi thật cần xem log container.
- **Dòng `WAIT plan_ready` và `WAIT report_ready`** là thời gian từ lúc gửi tới lúc phiên sẵn sàng /
  có báo cáo, do hàng đợi job của `evaluator` quyết định (quy mô theo `WORKER_CONCURRENCY`). Số đo có
  độ phân giải bằng `LOADTEST_POLL_SECONDS` (mặc định 1 giây). Nếu số này tăng đều trong khi `evaluator`
  chưa hết CPU thì hàng đợi đang là nút cổ chai. Quá hạn chờ được ghi là lỗi ở dòng đó.
- **Số phiên tới được báo cáo** là số dòng `WAIT report_ready` thành công (cột `# reqs` trừ `# fails`).
- **Dòng `EXPECTED create_session_429` / `create_session_503`**: tạo phiên bị từ chối đúng luật. 429 là
  giới hạn số phiên theo IP mỗi giờ, 503 là phòng chờ đầy (hoặc hệ thống tạm ngừng nhận phiên mới). Đây
  là hành vi đúng nên được tính là thành công, không tính vào tỉ lệ lỗi; số lần xuất hiện cho biết tải
  đã vượt trần phiên đồng thời.
- Muốn đo xem hệ thống chịu được bao nhiêu phiên, tăng `-u` dần (10, 20, 40...) và xem điểm p95 của
  `POST /answers` hoặc `WAIT plan_ready` bắt đầu vọt lên.

## Dọn dẹp

```bash
docker compose -f docker-compose.yml -f docker-compose.loadtest.yml down
```

Dữ liệu phiên của lần chạy nằm trong volume `pgdata` (tự xóa sau 24 giờ, và locust đã `DELETE` từng
phiên). Muốn sạch hoàn toàn: `down -v` (xóa cả volume PostgreSQL và cache embedding).
