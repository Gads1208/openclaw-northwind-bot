FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install optional python dependencies (core runtime is stdlib-only)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy project files
COPY . .

# Initialize Northwind SQLite database
RUN python scripts/setup_db.py

EXPOSE 8080

# Starts Webhook + /health HTTP server when WEBHOOK_URL/RENDER_EXTERNAL_URL is set,
# or Long Polling (with /health thread when PORT is set) otherwise.
CMD ["python", "bot.py"]
