"""Mini-eval của chính hệ thống (rò rubric, rò PII, prompt injection...).

Chạy từ gốc repo, ví dụ `uv run python -m eval.leakage_test --fake`. Mặc định dùng nhà cung cấp
giả (không mạng, không tốn tiền); `--live` mới gọi LLM thật.
"""
