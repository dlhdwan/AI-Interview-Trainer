# Quét bảo mật bằng OWASP ZAP (baseline)

ZAP baseline là quét **thụ động**: nó duyệt trang, đọc phản hồi và báo thiếu header, cookie sai thuộc
tính, rò rỉ thông tin... mà không tấn công chủ động. Dùng để bắt hồi quy cấu hình bảo mật của nginx
và API.

> **Chỉ quét hệ thống của chính bạn** (bản compose local hoặc staging do bạn dựng). Không quét máy chủ
> của người khác, kể cả khi có địa chỉ công khai. Không quét production đang có người dùng thật khi
> chưa báo trước.

## Chạy quét

1. Bật hệ thống. Nên dùng provider giả để quét không tốn tiền API và không phụ thuộc khóa thật:

   ```bash
   uv run python -m scripts.ingest_notes --provider fake --no-notes --out data/cache/vector_db_loadtest
   docker compose -f docker-compose.yml -f docker-compose.loadtest.yml up --build
   ```

   (Chuẩn bị chi tiết ở `eval/load_test/README.md`. Quét thuần header trên bản chạy thường cũng được:
   `docker compose up --build`.)

2. Chạy ZAP baseline nhắm vào nginx của `frontend` (cổng 8080), từ gốc repo:

   ```bash
   docker run --rm -v "$(pwd)/eval/security:/zap/wrk:rw" -t ghcr.io/zaproxy/zaproxy:stable \
     zap-baseline.py -t http://host.docker.internal:8080 -c zap_rules.tsv -r zap_report.html
   ```

   Báo cáo ghi ra `eval/security/zap_report.html` (đã nằm trong `.gitignore` của thư mục này).

Ghi chú theo hệ điều hành:

- **Windows PowerShell**: đường dẫn volume dùng `${PWD}` và dấu `\` thay cho `$(pwd)` và `/` ở cuối dòng
  (hoặc viết trên một dòng):

  ```powershell
  docker run --rm -v "${PWD}/eval/security:/zap/wrk:rw" -t ghcr.io/zaproxy/zaproxy:stable `
    zap-baseline.py -t http://host.docker.internal:8080 -c zap_rules.tsv -r zap_report.html
  ```

- **Windows Git Bash**: Git Bash tự đổi đường dẫn `/zap/wrk` thành đường dẫn Windows và làm hỏng lệnh.
  Thêm `MSYS_NO_PATHCONV=1` ở đầu lệnh và dùng `$(pwd -W)` cho thư mục máy chủ:

  ```bash
  MSYS_NO_PATHCONV=1 docker run --rm -v "$(pwd -W)/eval/security:/zap/wrk:rw" -t \
    ghcr.io/zaproxy/zaproxy:stable \
    zap-baseline.py -t http://host.docker.internal:8080 -c zap_rules.tsv -r zap_report.html
  ```

- **Linux**: `host.docker.internal` không có sẵn, thêm `--add-host=host.docker.internal:host-gateway`.
  Container ZAP chạy bằng user `zap` (UID 1000): nếu báo không ghi được báo cáo thì
  `chmod a+w eval/security` trước khi chạy.
- ZAP trả mã thoát 0 khi sạch, 1 khi có luật FAIL, 2 khi chỉ có WARN. Chỉ mã 1 mới nên làm hỏng CI.

## Header bảo mật cần đạt

Nguồn sự thật: `frontend/nginx.conf` (đặt header cho trang và `/assets/`, lặp lại trong `location /api/`
vì `add_header` trong location thay thế mọi header kế thừa) và `src/api/middleware.py` (đặt header cho
mọi response của API). Nginx cố ý không lặp lại header mà API đã đặt, để tránh header trùng.

| Header | Giá trị mong đợi | Đặt ở đâu |
|---|---|---|
| `Content-Security-Policy` | `default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'self'; form-action 'self'` | nginx: trang, `/api/`, `/assets/` |
| `X-Content-Type-Options` | `nosniff` | nginx (trang, `/assets/`) và API (`/api/`) |
| `X-Frame-Options` | `DENY` (cùng `frame-ancestors 'none'` trong CSP) | nginx |
| `Referrer-Policy` | `strict-origin-when-cross-origin` cho trang và `/assets/`; `no-referrer` cho `/api/` | nginx (trang, `/assets/`), API (`/api/`) |
| `Permissions-Policy` | `microphone=(self), camera=(), geolocation=()` | nginx |
| `Cache-Control` | `no-store` cho mọi response `/api/`; `public, max-age=31536000, immutable` chỉ cho `/assets/` (tệp có hash) | API; nginx cho `/assets/` |
| `Strict-Transport-Security` | **Chỉ khi chạy HTTPS trên cloud**, ví dụ `max-age=31536000; includeSubDomains`. Không đặt trên bản local HTTP | Lớp TLS trên cloud (load balancer, CDN hoặc nginx) |
| `Server` | không kèm số phiên bản (`server_tokens off`) | nginx |

Kiểm nhanh bằng tay:

```bash
curl -sI http://localhost:8080/ | grep -i -E "content-security|x-content-type|x-frame|referrer|permissions"
curl -sI http://localhost:8080/api/v1/config | grep -i -E "cache-control|x-content-type|referrer"
```

Ngoài header, ZAP còn kiểm cookie: cookie phiên phải có `HttpOnly` và `SameSite=Strict`, và `Secure` khi
`COOKIE_SECURE=true` (bản local HTTP để `false`, production bắt buộc `true`).

## Xử lý cảnh báo

Mỗi cảnh báo trong báo cáo có một ID luật. Sửa theo thứ tự ưu tiên, không tắt cảnh báo cho gọn:

1. **FAIL** (luật trong `zap_rules.tsv` đặt `FAIL`): header đã được cấu hình mà bị mất. Là hồi quy, sửa
   `frontend/nginx.conf` hoặc `src/api/middleware.py` rồi quét lại. Không hạ thành WARN để qua.
2. **WARN** (mặc định): đọc từng cảnh báo, xác minh có thật không. Nếu thật thì sửa. Nếu là cảnh báo
   không áp dụng được cho hệ thống này thì chuyển sang IGNORE (bước dưới).
3. **IGNORE**: chỉ khi cảnh báo chắc chắn không áp dụng, và bắt buộc ghi lý do bằng một dòng comment
   ngay phía trên dòng luật trong `zap_rules.tsv` (lý do kỹ thuật cụ thể, không ghi "false positive"
   chung chung). Ví dụ hiện có: `10035` (HSTS) bị IGNORE vì bản quét chạy HTTP local; khi quét bản cloud
   HTTPS phải bỏ dòng này và đặt `FAIL`.
4. Cảnh báo về chính JD/CV mẫu hay nội dung phiên là không áp dụng: baseline không đăng nhập, không gửi
   form, chỉ duyệt trang tĩnh và các route công khai nên không thấy dữ liệu người dùng.

Định dạng một dòng của `zap_rules.tsv` (ngăn cách bằng TAB, dòng bắt đầu bằng `#` là comment):

```text
<id luật><TAB><IGNORE|WARN|FAIL><TAB>(<tên luật>)
```

Danh sách ID luật nằm ở <https://www.zaproxy.org/docs/alerts/>. Sau khi sửa file nhớ giữ TAB, không đổi
thành dấu cách.
