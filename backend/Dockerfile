FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first for better layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the application code.
COPY . .

# Default command runs the Celery worker; the API service (later) can override.
CMD ["celery", "-A", "app.workers.celery_app", "worker", "--loglevel=info"]
