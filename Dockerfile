FROM python:3.11-slim

# System dependencies (espeak-ng required for VieNeu-TTS phonemization)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    git \
    espeak-ng \
    && rm -rf /var/lib/apt/lists/*

# Install yt-dlp
RUN pip install --no-cache-dir yt-dlp

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pre-download Whisper small model to avoid download at runtime
RUN python -c "import whisper; whisper.load_model('small')"

# Pre-download VieNeu TTS model to avoid download at runtime
RUN python -c "from vieneu import Vieneu; Vieneu()"

# Chromium for Playwright (renders presentation-video slides to PNG)
RUN playwright install --with-deps chromium

# Copy application code
COPY app/ ./app/

# Create data directories
RUN mkdir -p downloads output cookies

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/')" || exit 1

# Run
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
