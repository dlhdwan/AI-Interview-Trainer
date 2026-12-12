# Hạ tầng GCP (Terraform) – AI Interview Trainer

Thư mục này dựng toàn bộ hạ tầng trên Google Cloud, region `asia-east1`, theo thiết kế ở `docs/deployment.md` mục 13. **Mọi lệnh `terraform apply` do bạn tự chạy**: Terraform tạo tài nguyên thật và phát sinh chi phí. Repo chỉ chứa mã, không chứa bí mật, ID project thật hay state.

```text
infra/
├── bootstrap/            # chạy tay một lần: bucket state, Artifact Registry, Workload Identity Federation
├── modules/app_stack/    # toàn bộ hạ tầng một môi trường (mạng, Cloud SQL, IAM, secret, bucket, Cloud Run...)
│   └── scripts/db_init.py   # script tạo role database, chạy trong Cloud Run Job db-init
└── envs/
    ├── staging/          # gọi module, tfvars mẫu, backend GCS
    └── prod/
firebase.json             # (gốc repo) Firebase Hosting: rewrite /api/** sang Cloud Run + header bảo mật
.firebaserc.example       # (gốc repo) ánh xạ alias staging/prod sang project Firebase
```

## 1. Kiến trúc tóm tắt

```mermaid
flowchart LR
    U(["Trình duyệt"]) --> FH["Firebase Hosting<br/>project.web.app<br/>file tĩnh + header bảo mật"]
    FH -->|"rewrite /api/**"| I["Cloud Run interviewer<br/>min 0, ingress ALL"]
    I -->|"tạo task (OIDC)"| CT["Cloud Tasks"]
    CT -->|"POST /internal/tasks/drain"| E["Cloud Run evaluator<br/>min 0, ingress INTERNAL"]
    CS["Cloud Scheduler<br/>mỗi giờ lúc mở cửa"] -->|"POST /internal/sweep"| E
    CS -->|"07:45 bật, 00:15 tắt"| SQL
    I -->|"Private IP + TLS<br/>interviewer_app"| SQL[("Cloud SQL PG17<br/>interview + sealed")]
    E -->|"evaluator_app"| SQL
    E --- GCS[("GCS mount<br/>vector_db, fastembed-cache")]
```

- Bảng `jobs` trong PostgreSQL vẫn là outbox (nguồn sự thật). Cloud Tasks chỉ đánh thức `evaluator`; mất task thì vòng `sweep` mỗi giờ vớt lại job. `drain` idempotent.
- Cả hai service Cloud Run có `min_instance_count = 0` (scale về 0 khi rảnh). Khoản phí cố định chính là Cloud SQL.
- Cô lập rubric ở tầng hạ tầng: `sealed-database-url` và bucket `vector_db` chỉ `evaluator-sa` đọc được; `interviewer-sa` không có quyền gì trên chúng. Quyền đọc secret cấp **từng secret**, không cấp ở mức project. Không service account nào có owner/editor.

## 2. Điều kiện

- `gcloud` (đã `gcloud auth login` và `gcloud auth application-default login`), `terraform` ≥ 1.9, `docker`, `node`/`npm`, `firebase-tools` (`npm i -g firebase-tools`, rồi `firebase login`).
- Một GCP project cho prod đã gắn billing, và tài khoản của bạn đủ quyền (chủ project) để chạy `apply`. **Hiện chỉ dựng prod** để không trả tiền hai database; staging là tùy chọn. Nếu dựng cả hai thì mỗi môi trường **một project riêng**, vì tên service account và secret là cố định.
- Mỗi project đã bật Firebase: `firebase projects:addfirebase <project-id>` (hoặc trong console Firebase).
- Dùng Git Bash (hoặc shell POSIX) cho các lệnh dưới đây.

## 3. Hai pha apply

Cloud Run từ chối tạo revision nếu secret được tham chiếu chưa có phiên bản. Vì vậy mỗi môi trường apply hai lần, điều khiển bằng biến `deploy_workloads`:

| Pha | `deploy_workloads` | Tạo gì |
| --- | --- | --- |
| 1 | `false` (mặc định) | API, VPC, Cloud SQL, vỏ secret, service account, bucket, hàng đợi Cloud Tasks |
| 2 | `true` | thêm Cloud Run `interviewer`, `evaluator`, job `migrate`, Cloud Scheduler, và (nếu `enable_db_init_job = true`) job `db-init` |

Giữa hai pha bạn thêm giá trị cho các secret (bước 6).

## 4. Các bước

Các lệnh bên dưới dựng thẳng prod (`infra/envs/prod`). Dựng xong hãy tự thử và đi hết mục 9 **trước khi** gửi link cho người khác. Muốn có thêm staging thì làm y hệt trong `infra/envs/staging` với một project khác.

### Bước 1. Bootstrap (một lần)

```bash
cd infra/bootstrap
cp terraform.tfvars.example terraform.tfvars   # sửa project_id, state_bucket_name, github_repository
terraform init                                  # backend local, ghi rõ trong versions.tf
terraform plan
terraform apply                                 # bạn tự chạy
terraform output
```

Bootstrap tạo: bucket state (versioning, uniform access, chặn public), Artifact Registry Docker private, Workload Identity Pool và provider cho GitHub Actions (chỉ nhận token của đúng `github_repository`), service account CI chỉ có quyền `artifactregistry.writer` trên repo (không owner/editor). `terraform.tfstate` của bootstrap nằm cục bộ (đã gitignore): hãy sao lưu nó ở chỗ an toàn.

Nếu Artifact Registry nằm ở project khác project của môi trường, điền `artifact_registry_project_id` trong `terraform.tfvars` của môi trường để module cấp quyền đọc image cho Cloud Run.

### Bước 2. Build và đẩy hai image

```bash
REGISTRY=$(terraform -chdir=infra/bootstrap output -raw artifact_registry_path)
gcloud auth configure-docker asia-east1-docker.pkg.dev

# Cloud Run chạy linux/amd64 (trên máy ARM thêm --platform linux/amd64)
docker build --target interviewer -t "$REGISTRY/interviewer:v0.1.0" .
docker build --target evaluator   -t "$REGISTRY/evaluator:v0.1.0" .
docker push "$REGISTRY/interviewer:v0.1.0"
docker push "$REGISTRY/evaluator:v0.1.0"

# Lấy digest để ghim vào tfvars (không dùng tag trôi)
gcloud artifacts docker images describe "$REGISTRY/interviewer:v0.1.0" --format='value(image_summary.digest)'
gcloud artifacts docker images describe "$REGISTRY/evaluator:v0.1.0"   --format='value(image_summary.digest)'
```

### Bước 3. Apply pha 1

```bash
cd infra/envs/prod
cp terraform.tfvars.example terraform.tfvars   # điền project_id, digest hai image, tên model Gemini
terraform init -backend-config="bucket=<tên bucket state từ bước 1>"
terraform plan
terraform apply                                 # bạn tự chạy
```

Lần đầu bật API và dựng Cloud SQL mất vài phút (Cloud SQL 5–15 phút). Nếu apply báo "service account ... does not exist" (service agent của Cloud Run chưa kịp tạo), đợi 1–2 phút rồi apply lại.

### Bước 4. Đưa index RAG và cache model lên GCS

Index RAG chứa keys/traps nên chỉ `evaluator` đọc được. Dựng index trước ở máy bạn (`uv run python -m scripts.ingest_notes`), rồi:

```bash
cd infra/envs/prod
VECTOR_BUCKET=$(terraform output -raw vector_db_bucket)
CACHE_BUCKET=$(terraform output -raw fastembed_cache_bucket)

# Gốc bucket phải có manifest.json (mount tại /app/data/vector_db)
gcloud storage rsync --recursive ../../../data/vector_db "gs://$VECTOR_BUCKET"
# Khuôn mẫu hỏi xoáy: evaluator đọc qua PROBING_PATTERNS_FILE=/app/data/vector_db/project_probing_patterns.json
gcloud storage cp ../../../data/interview_bank/project_probing_patterns.json "gs://$VECTOR_BUCKET/"
gcloud storage ls "gs://$VECTOR_BUCKET/manifest.json"

# Khuyến nghị: nạp sẵn cache model (~570 MB) để lần khởi động đầu của evaluator không phải tải từ
# internet (startup probe chỉ cho tối đa 240 giây). Cache có sẵn sau khi bạn chạy ingest_notes ở máy.
# --exclude bỏ bản BAAI/bge-m3 cũ (2,2 GB, không còn dùng) nếu máy bạn vẫn còn.
gcloud storage rsync --recursive --exclude="^models--BAAI--" ../../../data/cache/fastembed "gs://$CACHE_BUCKET"
```

### Bước 5. Đặt mật khẩu `postgres` của Cloud SQL

Laptop không vào được Private IP, nên mọi thao tác role/migration chạy bằng Cloud Run Job (bước 7, 8). Chỉ cần đặt mật khẩu `postgres` qua API quản trị:

```bash
read -rs -p "Mật khẩu postgres (chỉ chữ và số): " ADMIN_PW; echo
gcloud sql users set-password postgres \
  --instance="$(terraform output -raw sql_instance_name)" --password "$ADMIN_PW"
```

`read -s` giữ mật khẩu ngoài lịch sử shell (giá trị chỉ xuất hiện thoáng qua trong danh sách tiến trình của máy bạn). Dùng mật khẩu chỉ gồm chữ và số vì nó nằm trong URL kết nối.

### Bước 6. Thêm giá trị cho các secret

Terraform chỉ tạo vỏ secret. Danh sách vỏ: `terraform output secret_ids`. Không gõ giá trị thẳng vào dòng lệnh (sẽ nằm trong lịch sử shell): dùng `read -s` và đưa qua stdin (`--data-file=-`).

```bash
PROJECT=$(grep -E '^project_id' terraform.tfvars | cut -d'"' -f2)
SQL_IP=$(terraform output -raw sql_private_ip)
add() { gcloud secrets versions add "$1" --project "$PROJECT" --data-file=-; }

read -rs -p "Mật khẩu interviewer_app (chỉ chữ và số): " INTERVIEWER_PW; echo
read -rs -p "Mật khẩu evaluator_app (chỉ chữ và số, khác cái trên): " EVALUATOR_PW; echo
# ADMIN_PW lấy từ bước 5 (cùng shell); nếu đã đóng shell thì nhập lại giá trị đã đặt.

# Mật khẩu cho job db-init (chỉ có vỏ secret khi enable_db_init_job = true ở bước 7; bật trước nếu muốn)
printf '%s' "$ADMIN_PW"       | add db-admin-password
printf '%s' "$INTERVIEWER_PW" | add db-interviewer-password
printf '%s' "$EVALUATOR_PW"   | add db-evaluator-password

# URL kết nối. sslmode=require: bắt buộc TLS (Cloud SQL đã đặt ENCRYPTED_ONLY).
printf 'postgresql://interviewer_app:%s@%s:5432/interview?sslmode=require' "$INTERVIEWER_PW" "$SQL_IP" | add interviewer-session-database-url
printf 'postgresql://evaluator_app:%s@%s:5432/interview?sslmode=require'   "$EVALUATOR_PW"   "$SQL_IP" | add evaluator-session-database-url
printf 'postgresql://evaluator_app:%s@%s:5432/sealed?sslmode=require'      "$EVALUATOR_PW"   "$SQL_IP" | add sealed-database-url
# Role chủ sở hữu, chỉ job migrate đọc
printf 'postgresql://postgres:%s@%s:5432/interview?sslmode=require' "$ADMIN_PW" "$SQL_IP" | add migrate-interview-database-url
printf 'postgresql://postgres:%s@%s:5432/sealed?sslmode=require'    "$ADMIN_PW" "$SQL_IP" | add migrate-sealed-database-url

# Muối băm IP và khóa mã hóa BYOK: sinh ngẫu nhiên và đưa thẳng vào secret, không in ra màn hình.
# BYOK_ENCRYPTION_KEY dùng chung cho interviewer và evaluator (một secret). Đổi khóa này thì mọi phiên dở dang sẽ hỏng.
python -c "import secrets; print(secrets.token_hex(32), end='')" | add rate-limit-ip-salt
python -c "import secrets; print(secrets.token_hex(32), end='')" | add byok-encryption-key

# Chỉ nếu đã bật enable_llm_api_key_secret / enable_stt_api_key_secret:
# read -rs -p "Khóa Gemini: " K; echo; printf '%s' "$K" | add llm-api-key
unset ADMIN_PW INTERVIEWER_PW EVALUATOR_PW
```

Các secret `db-*-password` chỉ có vỏ khi `enable_db_init_job = true`. Cách đơn giản nhất: ở bước 3 đặt luôn `enable_db_init_job = true` (khi `deploy_workloads` còn `false` thì job chưa được tạo nhưng vỏ secret đã có), chạy các lệnh trên, rồi sang bước 7.

### Bước 7. Tạo hai job và khởi tạo role database

Sửa `terraform.tfvars`: `deploy_workloads = true`, `enable_db_init_job = true`, rồi **chỉ tạo hai job trước** bằng `-target`. Không apply hết ngay: `interviewer` và `evaluator` phải nối được database thì mới khởi động xong, mà role của chúng chưa có, nên Cloud Run sẽ báo tạo service thất bại.

```bash
terraform apply \
  -target='module.app_stack.google_cloud_run_v2_job.db_init' \
  -target='module.app_stack.google_cloud_run_v2_job.migrate'   # bạn tự chạy; cảnh báo về -target là bình thường

# Tạo role interviewer_app/evaluator_app, REVOKE/GRANT CONNECT (script kiểm lại quyền, sai thì thoát mã 1)
gcloud run jobs execute db-init --region asia-east1 --wait
gcloud run jobs executions list --job db-init --region asia-east1
```

Log thành công có dòng "quyền CONNECT đúng thiết kế (interviewer_app không vào được sealed)". Job này idempotent, chạy lại được (đổi mật khẩu nếu bạn đổi secret). Sau bước 8, đặt lại `enable_db_init_job = false` rồi mới apply toàn bộ: job, service account `db-init-sa` và ba secret `db-*-password` bị xóa. Mật khẩu của `postgres` vẫn nằm trong hai URL `migrate-interview-database-url` và `migrate-sealed-database-url` (job migrate cần nó), và chỉ `migrate-sa` đọc được hai secret này. Muốn không để mật khẩu chủ sở hữu ở Secret Manager giữa các lần migrate thì xóa version của hai secret đó sau khi migrate xong và thêm lại trước lần migrate sau.

> Vì sao dùng `scripts/db_init.py` thay cho `docker/postgres/init/01_roles_and_databases.sh`: Terraform đã tạo hai database (script `.sh` sẽ lỗi `CREATE DATABASE` vì đã tồn tại), script cần chạy lại được, và Cloud SQL không có superuser thật nên script kiểm lại quyền thực tế ở cuối. Logic phân quyền giống bản local.

### Bước 8. Áp migration rồi apply toàn bộ pha 2

```bash
gcloud run jobs execute migrate --region asia-east1 --wait

# Đặt enable_db_init_job = false trong terraform.tfvars, rồi tạo interviewer, evaluator và các lịch hẹn giờ
terraform plan
terraform apply                                 # bạn tự chạy, trong giờ mở cửa (database phải đang bật)
```

Job chạy `scripts.migrate` cho `interview` rồi `sealed` bằng role `postgres` (URL ở secret `migrate-*`, chỉ `migrate-sa` đọc được). Mỗi lần phát hành có migration mới thì chạy lại sau khi đẩy image mới.

### Bước 9. Deploy frontend lên Firebase Hosting

```bash
cp .firebaserc.example .firebaserc              # sửa thành project ID thật (file .firebaserc bị gitignore)
cd frontend && npm ci && npm run build && cd ..
firebase deploy --only hosting --project prod   # alias trong .firebaserc
```

Địa chỉ web là `https://interviewtrainer.web.app`, lấy từ trường `site` trong `firebase.json` (site phụ trong cùng project, tạo một lần bằng `firebase hosting:sites:create interviewtrainer --project <project-id>`). Dùng tên khác thì sửa `site`, và thêm địa chỉ đó vào `allowed_origins` trong `terraform.tfvars` rồi apply, nếu không backend sẽ từ chối tạo phiên.

`firebase.json` rewrite `/api/**` tới Cloud Run service tên `interviewer`, region `asia-east1`. Tên service cố định `interviewer` trong mỗi project (staging và prod là hai project nên không đụng nhau); alias `staging` trỏ project staging, `prod` trỏ project prod, và mỗi project có Cloud Run `interviewer` của riêng nó.

### Bước 10. Kiểm tra

```bash
IURI=$(terraform output -raw interviewer_uri)
curl -s "$IURI/healthz"                                   # trực tiếp tới Cloud Run (Hosting chỉ chuyển /api/**)
curl -s "https://<project>.web.app/api/v1/config"         # qua Firebase: byok_enabled phải là true
```

- Mở `https://<project>.web.app`, nhập khóa Gemini của bạn, tạo một phiên thử với JD và CV giả. Phiên chuyển `planning` → `ready` chứng tỏ chuỗi `interviewer` → Cloud Tasks → `evaluator` → Cloud SQL chạy đúng.
- `gcloud run services logs read evaluator --region asia-east1 --limit 50` (log chỉ có ID phiên và số liệu).
- Ép chạy `sweep`: `gcloud scheduler jobs run interview-evaluator-sweep --location asia-east1`.
- Kiểm cô lập rubric ở hạ tầng: `gcloud secrets get-iam-policy sealed-database-url` chỉ liệt kê `evaluator-sa`; `gcloud run services describe interviewer --region asia-east1` không có biến `SEALED_DATABASE_URL`; `gcloud storage buckets get-iam-policy gs://<vector_db_bucket>` không có `interviewer-sa`.

## 4b. Giờ mở cửa 8h–24h

Mặc định web chỉ mở từ 8h đến 24h (giờ Việt Nam) để không trả tiền máy database lúc đêm. Một ngày chạy như sau:

| Giờ | Việc xảy ra |
| --- | --- |
| 07:45 | Cloud Scheduler bật Cloud SQL (chừa 15 phút cho máy khởi động) |
| 08:00 | Web nhận phiên mới; `sweep` xóa các phiên hết hạn trong đêm |
| 23:00 | Web báo sắp đóng cửa và không nhận phiên mới; phiên đang chạy vẫn tiếp tục |
| 24:00 | API trả `503 service_closed`, web hiện giờ mở cửa; `sweep` chạy lần cuối |
| 00:15 | Cloud Scheduler tắt Cloud SQL |

- Buổi phỏng vấn đang dở lúc 24h không mất: 8h sáng mở lại đúng trình duyệt đó thì làm tiếp được, miễn là phiên còn hạn.
- Hạn phiên trên cloud tự rút từ 24 xuống **16 giờ** (`SESSION_TTL_HOURS = giờ đóng - giờ mở`). Lúc database tắt thì không xóa được gì, nên 16 giờ cộng 8 giờ đóng cửa mới giữ đúng lời hứa xóa trong vòng 24 giờ.
- **Đổi giờ hoặc mở cả ngày:** sửa `service_open_hour`, `service_close_hour` trong `terraform.tfvars` (đặt cả hai thành `null` để mở cả ngày), bật database nếu nó đang tắt, rồi apply.
- **Chỉ chạy `terraform plan`/`apply`, `migrate`, `db-init` khi database đang bật**: Terraform phải đọc database và sẽ lỗi nếu máy đang tắt. Cần làm ban đêm thì bật tay trước, 00:15 hôm sau nó tự tắt lại:

```bash
SQL=$(terraform output -raw sql_instance_name)
gcloud sql instances patch "$SQL" --activation-policy=ALWAYS   # bật
gcloud sql instances patch "$SQL" --activation-policy=NEVER    # tắt
```

Bật tay chỉ bật database, web vẫn báo ngoài giờ. Hai job bật/tắt dùng service account `sql-scheduler-sa`, chỉ có quyền xem và sửa cấu hình instance Cloud SQL. Quyền này cấp ở mức project nên có tác dụng với mọi instance trong project: đừng đặt database của dự án khác vào cùng project.

## 5. Firebase Hosting: những điều cần biết

- **Cookie `__session`**: Firebase Hosting chỉ chuyển cookie có đúng tên này xuống Cloud Run. App đã dùng tên `__session`: không đổi.
- **Timeout rewrite 60 giây**: request `/api/**` bị cắt ở 60 giây, nên Cloud Run `interviewer` đặt `timeout = 60s`, và việc lâu (lập kế hoạch, chấm điểm) chạy nền ở `evaluator`.
- **`ALLOWED_ORIGINS`** của `interviewer` phải đúng `https://<project>.web.app` (thêm `https://<project>.firebaseapp.com` nếu dùng domain đó). Mặc định module lấy `https://<project_id>.web.app`; đổi bằng biến `allowed_origins`. Kèm `COOKIE_SECURE=true` (module đã đặt).
- **`TRUSTED_PROXY_HOPS`** (module đặt 2, tức Firebase Hosting + Google Front End): đây là **ước đoán, phải đo thực tế**. Đặt sai thì rate limit theo IP sai: quá thấp thì mọi người dùng chung một IP (bị khóa chung), quá cao thì client giả được IP bằng `X-Forwarded-For`. Cách đo sau khi deploy, trước khi gửi link cho người dùng: dùng `curl` gọi `POST https://<project>.web.app/api/v1/sessions` (cố tình gửi thiếu dữ liệu để bị trả lại lượt) nhiều lần với header `X-Forwarded-For: 1.2.3.<n>` khác nhau mỗi lần. Nếu `429` xuất hiện sau khi vượt `SESSIONS_PER_IP_PER_HOUR` bất kể giá trị giả, tức app đang lấy đúng IP thật (giá trị đúng). Nếu đổi giá trị giả là né được giới hạn thì `TRUSTED_PROXY_HOPS` đang quá cao. Nếu hai người ở hai mạng khác nhau cùng bị `429` thì quá thấp. Chỉnh bằng `trusted_proxy_hops` trong `terraform.tfvars`.
- **Header bảo mật** khai trong `firebase.json` (CSP chép nguyên từ `frontend/nginx.conf`, thêm `Strict-Transport-Security`). Response của `/api/**` do Cloud Run trả, API đã tự gắn `Cache-Control: no-store`. Nếu sửa CSP ở `nginx.conf` thì sửa cả `firebase.json`.

## 6. Quyền riêng tư: sao lưu bị tắt

Cloud SQL **tắt sao lưu tự động và PITR** (`backup_configuration.enabled = false`). Lý do: dữ liệu phiên là dữ liệu tạm đã cam kết xóa sau 24 giờ, bản sao lưu giữ lâu hơn phá cam kết đó (`docs/deployment.md`, mục 5.2). Đánh đổi: mất instance hay hỏng đĩa là mất các phiên đang chạy (người dùng tạo phiên mới), không có gì để phục hồi. Nhớ ghi điều này (cùng log hạ tầng của Cloud Run/Google) trong chính sách quyền riêng tư.

## 7. Lệch so với yêu cầu ban đầu

- `session-database-url` tách thành `interviewer-session-database-url` và `evaluator-session-database-url` (hai role database khác nhau; để interviewer không đọc được mật khẩu `evaluator_app`).
- Thêm các vỏ secret `migrate-interview-database-url`, `migrate-sealed-database-url` (cho job `migrate`) và `db-admin-password`, `db-interviewer-password`, `db-evaluator-password` (chỉ khi bật `db-init`).
- Không cấp `roles/cloudsql.client`: kết nối Private IP + TLS + mật khẩu không đi qua Cloud SQL connector/Auth Proxy nên không cần.
- Chỉ ở `app_env = production`, `evaluator-sa` đọc thêm `rate-limit-ip-salt`: validator của `Settings` đòi biến này khác rỗng ở production cho mọi dịch vụ dù `evaluator` không băm IP. Nếu sau này validator chỉ áp cho `interviewer` thì bỏ binding này (`evaluator_needs_salt` trong `secrets.tf`).
- `evaluator` cũng có `TASK_DISPATCHER=cloud_tasks` và các biến Cloud Tasks (để tự tạo task hẹn giờ khi job thử lại), kèm `roles/cloudtasks.enqueuer` trên hàng đợi và `roles/iam.serviceAccountUser` trên `tasks-invoker-sa`. `EVALUATOR_INTERNAL_URL` của nó (và của `interviewer`, cùng audience OIDC của Scheduler) dùng URL xác định `https://evaluator-<số project>.asia-east1.run.app`, vì không thể tham chiếu `.uri` của chính resource đó (vòng phụ thuộc Terraform).
- Thêm biến `deploy_workloads` (chia hai pha apply) vì Cloud Run cần secret đã có phiên bản.
- `db-init` chạy bằng script Python trong image `interviewer` thay vì image `postgres:17` (không phụ thuộc Docker Hub, không cần mount).
- Không có binding `actAs` riêng cho Cloud Scheduler: người chạy `apply` (chủ project) đã có quyền này.

## 8. Chi phí ước lượng tối thiểu

Giá niêm yết ở `asia-east1`, tra ngày 2026-12-13, chưa gồm thuế; **kiểm lại trang giá của Google Cloud trước khi apply**. Phần theo số buổi là ước tính, chưa đo trên hệ thống thật.

| Hạng mục | Ước tính | Ghi chú |
| --- | --- | --- |
| Cloud SQL `db-f1-micro` (khoản cố định chính) | Mở 8h–24h: máy khoảng 5,3 USD/tháng, cộng đĩa SSD 10 GB 1,70 USD = **khoảng 7 USD/tháng** (mở cả ngày: 9,4 USD) | Tính theo giờ máy bật, kể cả khi không có người dùng; đĩa tính cả lúc máy tắt. Máy shared-core, không có SLA. Nâng lên `db-g1-small` thì tiền máy là 25,55 USD/tháng |
| Cloud Run `interviewer`, `evaluator` | 0 khi không có lưu lượng; khoảng 0,03 USD mỗi buổi phỏng vấn | `min_instance_count = 0`, chỉ tính thời gian đang xử lý request (gồm lúc khởi động). Có hạn mức miễn phí hằng tháng, dùng chung cho cả tài khoản billing |
| Cloud Tasks, Cloud Scheduler, Secret Manager | thường nằm trong hạn mức miễn phí hoặc dưới vài USD | Scheduler miễn phí 3 job cho cả tài khoản billing, sau đó 0,10 USD/job/tháng; dự án này dùng 3 job (dọn dữ liệu, bật, tắt database) |
| GCS (index, cache model), Artifact Registry | dưới vài USD | Cache model khoảng 570 MB (có thể gấp đôi vì HF sao chép file khi không có symlink) |
| Firebase Hosting | gói miễn phí đủ cho MVP | |
| LLM + STT | phần lớn chi phí vận hành | Bản BYOK để người dùng tự trả |

Nên đặt Budget alert (50%, 90%, 100%) trong Cloud Billing ngay từ đầu; Terraform ở đây chưa tạo budget.

## 9. Điểm phải kiểm khi apply thật

1. **Ingress `INTERNAL_ONLY` của `evaluator`**: xác nhận Cloud Tasks và Cloud Scheduler gọi được (job `plan` chạy xong; `gcloud scheduler jobs run` trả 200). Nếu bị `403/404` thì xem lại ingress và quyền `run.invoker` của hai service account invoker.
2. **URL xác định của `evaluator`**: so `terraform output evaluator_uri` (URL thật do Cloud Run trả) với `https://evaluator-<số project>.asia-east1.run.app` (`gcloud projects describe <id> --format='value(projectNumber)'`). Cả hai đều phải trỏ vào cùng service; nếu Cloud Tasks trả 401/403 vì audience thì đổi `local.evaluator_url` trong `run_evaluator.tf` sang URL thật (đặt thành biến, điền sau pha 2).
3. **Cloud Run + GCS FUSE**: `mount_options` (`implicit-dirs`, `uid=10001`, `gid=10001`) có được nhận, và `evaluator` ghi được vào bucket cache (uid 10001). HF dùng symlink không được hỗ trợ trên FUSE nên sẽ sao chép file (chậm hơn, tốn dung lượng). Nếu khởi động lạnh quá 240 giây: nạp sẵn cache (bước 4) hoặc đóng gói model vào image `evaluator`.
4. **Thời gian khởi động lạnh của `evaluator`** (nạp model từ GCS FUSE) và của `interviewer` (spaCy/Presidio): chỉnh `startup_probe`, thêm `min_instance_count = 1` nếu độ trễ lần đầu không chấp nhận được.
5. **`allUsers` cho `interviewer`**: nếu org policy chặn (`iam.allowedPolicyMemberDomains`) thì lỗi ở `interviewer_public`; phải chuyển sang load balancer (`docs/deployment.md`, 13.5).
6. **`database_flags` của Cloud SQL** (`log_statement`, `log_min_duration_statement`, `log_connections`, `log_disconnections`): xác nhận instance chấp nhận cả bốn cờ; nếu báo cờ không hợp lệ thì bỏ cờ đó khỏi `sql.tf`.
7. **Quyền `postgres` trên Cloud SQL**: script `db_init.py` kiểm lại ma trận `CONNECT`. Nếu báo "SAI QUYỀN", chủ sở hữu database không phải `postgres`/`cloudsqlsuperuser`: đổi chủ sở hữu thủ công rồi chạy lại.
8. **`TRUSTED_PROXY_HOPS`**: đo như mục 5. Phép đo này chỉ đúng cho đường đi qua `*.web.app`; gọi thẳng `*.run.app` vẫn né được giới hạn theo IP (rủi ro đã chấp nhận cho MVP, xem `docs/deployment.md`, 13.4).
9. **Region Firebase rewrite**: xác nhận rewrite sang Cloud Run ở `asia-east1` chạy được (`/api/v1/config` trả JSON qua `*.web.app`).
10. **Quota**: Cloud Run (CPU/RAM theo region), số kết nối của Cloud SQL (`db-f1-micro` chỉ nhận 25; cấu hình hiện tại dùng tối đa 2 x 5 + 1 x 2 x 5 = 20; phát hành bản mới lúc vắng người, vì máy cũ và máy mới chạy chồng nhau một lát có thể vượt 25), Cloud Tasks.
11. **Org policy** của tổ chức (nếu có) có thể chặn: tạo bucket public access, `allUsers`, hoặc Private Service Access.
12. **Provider `google ~> 7.0`**: nếu `terraform validate` ở bản provider mới hơn báo thay đổi, ghim lại bằng `.terraform.lock.hcl` đã commit.
13. **Thử tắt URL `run.app` của `interviewer` (làm trước khi gửi link cho người dùng)**: thêm `default_uri_disabled = true` vào `google_cloud_run_v2_service.interviewer` trong `run_interviewer.tf`, apply, rồi gọi `https://<project>.web.app/api/v1/config`.
    - Nếu vẫn trả JSON và URL `run.app` không gọi được nữa: giữ lại, rủi ro ở 13.4 được bịt.
    - Nếu rewrite hỏng: bỏ dòng đó, apply lại, chờ tới khi dùng load balancer + Cloud Armor.
    - Không đặt thuộc tính này cho `evaluator`: Cloud Tasks và Scheduler gọi nó qua chính URL `run.app`.
14. **Nâng máy database khi chậm hoặc hết kết nối**: đặt `sql_tier = "db-g1-small"` trong `terraform.tfvars` rồi apply. Cloud SQL khởi động lại, web gián đoạn vài phút. Tăng `*_max_instances` hay `db_pool_max_size` thì tính lại tổng kết nối (công thức ở mô tả biến `db_pool_max_size`).

15. **Giờ mở cửa**: ngày đầu sau khi apply, chạy tay cả hai job rồi xem trạng thái máy. `gcloud scheduler jobs run interview-sql-stop --location asia-east1` phải đưa instance về `STOPPED`, `interview-sql-start` phải đưa về `RUNNABLE` (`gcloud sql instances describe <tên> --format='value(state,settings.activationPolicy)'`). Job báo `403` thì xem lại quyền của `sql-scheduler-sa`. Sáng hôm sau, 8h mở web xem có tạo được phiên không. Nếu job bật lỗi cả buổi thì web báo không truy cập được kho lưu trữ và dữ liệu hết hạn chưa được xóa: bật tay như mục 4b.

## 10. Dọn dẹp

`terraform destroy` bị chặn bởi `deletion_protection` (Cloud SQL, Cloud Run ở prod). Đặt các biến `*_deletion_protection = false`, `apply`, rồi mới `destroy`. Bucket còn dữ liệu cần `buckets_force_destroy = true`. Bootstrap (state bucket, registry) xóa sau cùng.
