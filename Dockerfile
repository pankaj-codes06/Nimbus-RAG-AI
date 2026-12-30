FROM python:3.11-slim

WORKDIR /app

# Install Tesseract OCR for scanned PDFs
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy project modules
COPY backend/ ./backend/
COPY scripts/ ./scripts/
COPY nimbus_sample_data/ ./nimbus_sample_data/
COPY .env.example ./.env

ENV PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data \
    FAISS_INDEX_PATH=/app/data/faiss.index \
    SQLITE_DB_PATH=/app/data/nimbus_rag.db \
    RAW_FILES_DIR=/app/data/raw_files

EXPOSE 8000

CMD ["uvicorn", "backend.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
