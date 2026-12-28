.PHONY: bench-ingest bench bench-answers bench-test help install sync seed seed-data api streamlit eval eval-baseline eval-hybrid eval-rerank eval-hyde eval-crag eval-all eval-diff test lint format


help:
	@echo "ADV RAG — Available commands"
	@echo ""
	@echo "  make install       — create venv & install all deps (one-time)"
	@echo "  make sync          — sync deps with pyproject.toml"
	@echo "  make seed          — seed DB + ingest docs into Qdrant"
	@echo "  make seed-data     — download + generate the 95/5 noise corpus (~130-200 MB)"
	@echo "  make api           — start FastAPI backend (:8000)"
	@echo "  make streamlit     — start Streamlit UI (:8501)"
	@echo "  make eval          — run baseline + all + diff"
	@echo "  make bench         — step-by-step retrieval ablation (README improvement log)"
	@echo "  make test          — run pytest"
	@echo "  make lint          — run ruff check"
	@echo "  make format        — run ruff format"


install:
	uv python pin 3.12
	uv venv --python 3.12
	uv sync --extra dev

sync:
	uv sync --extra dev

seed:
	uv run python scripts/seed_db.py

seed-docs:
	uv run python -c "from scripts.seed_db import seed_docs; seed_docs()"

seed-data:
	bash scripts/data_pipeline/run_all.sh

api:
	uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

streamlit:
	uv run streamlit run scripts/streamlit_app.py


eval-baseline:
	uv run python -m eval.run_ragas --profile naive

eval-hybrid:
	uv run python -m eval.run_ragas --profile hybrid

eval-rerank:
	uv run python -m eval.run_ragas --profile hybrid+rerank

eval-hyde:
	uv run python -m eval.run_ragas --profile hybrid+rerank+hyde --filter hyde

eval-crag:
	uv run python -m eval.run_ragas --profile hybrid+rerank+crag --filter crag

eval-all:
	uv run python -m eval.run_ragas --profile all

eval: eval-baseline eval-all
	$(MAKE) eval-diff

eval-diff:
	@latest_naive=$$(ls -t eval/results/*_naive.json 2>/dev/null | head -1); \
	latest_all=$$(ls -t eval/results/*_all.json 2>/dev/null | head -1); \
	test -n "$$latest_naive" && test -n "$$latest_all" && \
	  uv run python -m eval.diff $$latest_naive $$latest_all || \
	  echo "Need at least one _naive.json and one _all.json in eval/results/"

validate:
	uv run python scripts/validate_goldens.py


test:
	uv run pytest tests/ -v

lint:
	uv run ruff check .

format:
	uv run ruff format .


# retrieval/generation ablation behind the README improvement log.
# redis is disabled so runs are independent; voyage steps take ~20 min on the free tier.
BENCH = UPSTASH_REDIS_URL= uv run python -m eval.bench
SEED = uv run python -c "from scripts.seed_db import seed_docs; seed_docs()"

bench-ingest:
	UPSTASH_REDIS_URL= CHUNK_HEADINGS=false QDRANT_COLLECTION_NAME=documents_plain $(SEED)
	UPSTASH_REDIS_URL= CHUNK_HEADINGS=true QDRANT_COLLECTION_NAME=documents_headings $(SEED)

bench:
	$(BENCH) retrieval --split dev --steps 0-naive,1-headings,2-hybrid,3a-minilm,3b-bge,3c-voyage,3d-dense-voyage,4-hyde

bench-answers:
	$(BENCH) retrieval --split dev --steps 0-naive,2-hybrid,3b-bge,3c-voyage
	$(BENCH) answers --split dev --steps 0-naive,2-hybrid,3b-bge,3c-voyage,5-crag,6b-self-rag-reretrieve
	$(BENCH) retrieval --split oos --steps 0-naive,3c-voyage
	$(BENCH) answers --split oos --steps 0-naive,3c-voyage,5-crag

bench-test:
	$(BENCH) retrieval --split test --steps 0-naive,3c-voyage
	$(BENCH) answers --split test --steps 0-naive,5-crag


eval-legacy:
	@echo "Use: make eval-baseline"