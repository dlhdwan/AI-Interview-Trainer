# Frontend — AI Interview Trainer

Giao diện web React 18 + Vite + TypeScript + Tailwind CSS + Zustand cho trình mô phỏng phỏng vấn AI/ML.

## Chạy phát triển (dev)

Yêu cầu Node.js >= 20 và backend FastAPI chạy tại `http://127.0.0.1:8000`:

```bash
npm install
npm run dev
```

Dev server chạy ở `http://localhost:5173` và tự proxy các đường dẫn `/api/*` sang `http://127.0.0.1:8000` (giữ nguyên header `Origin` để khớp `ALLOWED_ORIGINS`).

## Kiểm tra chất lượng

```bash
npm run lint
npm run typecheck
npm test
npm run build
```
