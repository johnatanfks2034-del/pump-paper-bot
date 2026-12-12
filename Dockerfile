FROM python:3.12-slim

# Hugging Face Spaces roda containers com usuário não-root (UID 1000)
RUN useradd -m -u 1000 user
USER user
ENV PATH="/home/user/.local/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    HOST="0.0.0.0" \
    PORT="7860" \
    HEADLESS="1" \
    PROFILE="sniper"

WORKDIR /app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY --chown=user . .
RUN mkdir -p /app/data

EXPOSE 7860

CMD ["python", "main.py", "--headless", "--port", "7860"]
