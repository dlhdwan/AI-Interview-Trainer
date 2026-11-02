# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project status

**Pre-implementation.** No application code exists yet. `src/`, `eval/`, `app.py`, `requirements.txt`, `Dockerfile`, and the JSON question bank are planned but not created. The authoritative spec is `AI_Interview_Trainer_Blueprint.md` (written in Vietnamese). Read it before building anything; the planned file layout is in its section 6.2 and the build order is in section 7.

- `AI_Interview_Trainer_Blueprint_v2.md` is an identical copy of the main blueprint. `..._v1_backup.md` is an outdated earlier version. Edit only `AI_Interview_Trainer_Blueprint.md`.
- `test.py` at the root is an unrelated scratch file.
- The repo is not under git yet.

## Environment

- Python 3.12 virtualenv at `.venv/` (created with `uv`). It has no packages installed yet.
- Windows host: activate with `.venv\Scripts\activate` (PowerShell) or `source .venv/Scripts/activate` (Git Bash). Install packages with `uv pip install ...`.
- The scripts in `data/interview_bank/source_notes_and_images/` (download images, build PDFs) need `Pillow` and `reportlab`. They are one-off data-collection tools, not part of the app.

## What the system is

This is an agentic RAG interview simulator for AI/ML intern and fresher roles. The AI shows questions as text and the candidate answers by voice (STT). The candidate provides a JD and a Project Pitch (both required), plus optional Skills and an optional CV.

### Core invariant: context isolation between two agents

- **Agent 1 (Planner, Rubric & Evaluator)** runs before and after the interview. It reads the JD and the pitch, uses the RAG over `interview_bank`, and produces:
  - `jd_requirements`
  - `stage_plan` (stage goals and seed questions)
  - `probe_hints`
  - a **sealed per-topic rubric** (`core_technical_truth`, `common_misconceptions_traps`, `must_have_keys` with key points normalized so each topic sums to 10)

  After the interview it receives the transcript, maps each Q&A pair (including follow-up probes) to a rubric topic, and scores each topic separately.
- **Agent 2 (Isolated Interviewer)** runs the live 6-stage interview: Intro+Project (always in English), Project deep-dive, Skills, Technical, JD-gap check, Scenario. It sends **at most 2 follow-up probes per main question**. It must **never receive rubric contents** (keys, traps, truths, or Product Thinking criteria). It only gets the public payload.
- These are kept in separate state types (`AcademicPlannerEvaluatorState` and `IsolatedInterviewSessionState`). `schemas.py` must keep the public payload separate from the sealed rubric. `retriever.py` is attached only to Agent 1.
- `eval/leakage_test.py` checks that Agent 2 never says rubric keys or traps. Any change that passes data to Agent 2 must preserve this.

### Scoring rules (blueprint section 5.5)

- Topic score = `clamp(sum(matched key points) − sum(trap penalties), 0, 10)`.
- If the candidate falls into a trap but fixes it after a probe, deduct only 0.5.
- If the candidate keeps defending a critical red flag, cap that topic at 5.0.
- Stage weights: Project 30%, Skills+Technical 40%, JD-gap 15%, Scenario 15%. The intro stage is not scored technically.
- Product Thinking is reported separately and is **never** added to the technical score.
- Score by meaning, tolerating STT errors. Keep both the raw and the cleaned transcript.

### Stopping rule

There is no fixed question count. Stop when all of these hold:
- every stage is done
- every JD requirement has been asked **and answered**
- no topic is still "unclear"

Hard cap: about 30 minutes or 8–10 main questions.

## Data constraints

- The three PDFs in `data/interview_bank/` are **image-only, with no text layer**. PyMuPDF text extraction returns nothing. They must go through OCR or LLM vision (`ocr_ingest.py` → `ocr_markdown/`) first. The original page images are also in `source_notes_and_images/images*/`.
- `concept_questions.json` keys and traps must be **reviewed by a human**. LLM drafts are not final. The MVP target is 30–40 high-quality questions.
- `data/reference_books/` is for Phase 2 only (post-interview study module).
- **Never commit or deploy** the interview-bank PDFs or `reference_books/`, because of copyright. Only code and self-authored data go into a public repo.

## Privacy and deployment constraints

- Strip personal data (PII) with `pii_redactor.py` **before** anything reaches an LLM, a log, or storage.
- Process CV files and audio in memory only. Never write them to disk.
- Logs contain only session IDs and technical metrics, never JD, CV, or transcript content.
- The target is Cloud Run, which is stateless. Persist session state (the sealed rubric and transcripts) to **Firestore** after every turn, with a TTL (default 24h). Do not use in-memory-only state or local SQLite.
- For the MVP, run with `max-instances=1`.
