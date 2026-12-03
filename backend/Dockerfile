FROM python:3.12-slim

# ffmpeg es imprescindible: decodifica todos los formatos de audio.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# torch en su variante sólo-CPU: la de PyPI trae CUDA y pesa ~2 GB más.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Modelos de Whisper y ECAPA: se descargan la primera vez y quedan en el volumen.
ENV HF_HOME=/app/cache/hf

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
