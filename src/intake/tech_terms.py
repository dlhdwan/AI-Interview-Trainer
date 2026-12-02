"""Từ điển thuật ngữ kỹ thuật AI/ML/phần mềm viết chuẩn, dùng để bảo vệ khỏi bộ ẩn PII dạng
heuristic (tên người, địa danh, trường) và để dựng glossary cho STT.
"""

import re
from collections.abc import Iterable
from functools import lru_cache
from typing import Final

TECH_TERMS: Final[frozenset[str]] = frozenset(
    {
        # Ngôn ngữ và nền tảng
        "Python",
        "Java",
        "JavaScript",
        "TypeScript",
        "SQL",
        "NoSQL",
        "C++",
        "C#",
        "Rust",
        "Scala",
        "Kotlin",
        "Bash",
        "Linux",
        "Git",
        "GitHub",
        "GitLab",
        "Jupyter",
        "Colab",
        "Kaggle",
        "Conda",
        "Poetry",
        # Framework học sâu và thư viện ML
        "PyTorch",
        "TensorFlow",
        "JAX",
        "Keras",
        "Lightning",
        "scikit-learn",
        "XGBoost",
        "LightGBM",
        "CatBoost",
        "Pandas",
        "NumPy",
        "SciPy",
        "Matplotlib",
        "Seaborn",
        "Plotly",
        "Polars",
        "OpenCV",
        "Albumentations",
        "spaCy",
        "NLTK",
        "Gensim",
        "Optuna",
        "SHAP",
        "ONNX",
        "TensorRT",
        "OpenVINO",
        "TorchScript",
        "DeepSpeed",
        "Accelerate",
        "bitsandbytes",
        "Triton",
        "CUDA",
        "cuDNN",
        "ROCm",
        # LLM, fine-tuning, RAG
        "LoRA",
        "QLoRA",
        "PEFT",
        "DoRA",
        "RLHF",
        "DPO",
        "PPO",
        "SFT",
        "RAG",
        "GraphRAG",
        "LangChain",
        "LangGraph",
        "LlamaIndex",
        "Haystack",
        "DSPy",
        "Hugging Face",
        "HuggingFace",
        "Transformers",
        "Diffusers",
        "Datasets",
        "Tokenizers",
        "vLLM",
        "Ollama",
        "llama.cpp",
        "GGUF",
        "GPTQ",
        "AWQ",
        "FlashAttention",
        "LiteLLM",
        "Guardrails",
        "Pydantic",
        # Mô hình
        "BERT",
        "RoBERTa",
        "DistilBERT",
        "ALBERT",
        "DeBERTa",
        "ELECTRA",
        "T5",
        "BART",
        "GPT",
        "ChatGPT",
        "Llama",
        "Mistral",
        "Mixtral",
        "Gemini",
        "Gemma",
        "Claude",
        "Qwen",
        "DeepSeek",
        "Falcon",
        "Whisper",
        "Wav2Vec",
        "PhoBERT",
        "ViT",
        "CLIP",
        "SAM",
        "YOLO",
        "ResNet",
        "EfficientNet",
        "MobileNet",
        "VGG",
        "UNet",
        "DETR",
        "Stable Diffusion",
        "LSTM",
        "GRU",
        "CNN",
        "RNN",
        "GAN",
        "VAE",
        "Transformer",
        "Attention",
        "MoE",
        "AdamW",
        "RMSprop",
        "SGD",
        "BM25",
        "TF-IDF",
        "Word2Vec",
        "GloVe",
        "FastText",
        "SentenceTransformers",
        "BGE",
        "E5",
        # Vector DB và dữ liệu
        "FAISS",
        "Chroma",
        "ChromaDB",
        "Milvus",
        "Qdrant",
        "Weaviate",
        "Pinecone",
        "pgvector",
        "Elasticsearch",
        "OpenSearch",
        "PostgreSQL",
        "MySQL",
        "MongoDB",
        "SQLite",
        "Redis",
        "Kafka",
        "RabbitMQ",
        "Spark",
        "PySpark",
        "Hadoop",
        "Airflow",
        "Prefect",
        "Dagster",
        "dbt",
        "Snowflake",
        "BigQuery",
        "Parquet",
        # Dịch vụ, MLOps, triển khai
        "FastAPI",
        "Flask",
        "Django",
        "Streamlit",
        "Gradio",
        "React",
        "Node.js",
        "Docker",
        "Kubernetes",
        "Terraform",
        "Nginx",
        "gRPC",
        "GraphQL",
        "Celery",
        "Uvicorn",
        "MLflow",
        "Weights & Biases",
        "DVC",
        "Kubeflow",
        "BentoML",
        "Dask",
        "Prometheus",
        "Grafana",
        "AWS",
        "GCP",
        "Azure",
        "SageMaker",
        "Vertex AI",
        "Lambda",
        "S3",
        "EC2",
        "GitHub Actions",
        "CI/CD",
        "OpenAI",
        "Anthropic",
        "Groq",
        "Cohere",
        "Gemini API",
        # Bộ dữ liệu, thước đo thường gặp
        "MNIST",
        "ImageNet",
        "COCO",
        "CIFAR",
        "SQuAD",
        "GLUE",
        "MMLU",
        "BLEU",
        "ROUGE",
        "BERTScore",
        "RAGAS",
        "TruLens",
        "LangSmith",
    }
)

_CANONICAL_BY_FOLDED: Final[dict[str, str]] = {term.casefold(): term for term in TECH_TERMS}


def build_terms_pattern(terms: Iterable[str]) -> re.Pattern[str]:
    """Biên dịch regex khớp nguyên từ, không phân biệt hoa thường, cho tập thuật ngữ.

    Tập rỗng cho regex không khớp gì.
    """
    ordered = sorted({term for term in terms if term}, key=len, reverse=True)
    if not ordered:
        return re.compile(r"(?!x)x")
    alternation = "|".join(re.escape(term) for term in ordered)
    return re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.IGNORECASE)


@lru_cache(maxsize=1)
def _tech_pattern() -> re.Pattern[str]:
    return build_terms_pattern(TECH_TERMS)


def find_tech_terms(text: str) -> list[str]:
    """Thuật ngữ kỹ thuật xuất hiện trong `text`: cách viết chuẩn, theo thứ tự, không trùng."""
    found: list[str] = []
    seen: set[str] = set()
    for match in _tech_pattern().finditer(text):
        canonical = _CANONICAL_BY_FOLDED[match.group(0).casefold()]
        if canonical not in seen:
            seen.add(canonical)
            found.append(canonical)
    return found


def is_tech_term(token: str) -> bool:
    """`token` có phải thuật ngữ kỹ thuật trong từ điển không (không phân biệt hoa thường)."""
    return token.casefold() in _CANONICAL_BY_FOLDED
