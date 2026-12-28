FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CT_HOST=0.0.0.0 \
    CT_PORT=5001 \
    CT_DATA_DIR=/data \
    TZ=UTC

WORKDIR /app

# Install operating system dependencies
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        tzdata \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt \
    && pip check

# Copy application files
COPY app.py .
COPY centraltools/ centraltools/
COPY templates/ templates/
COPY static/ static/

# Create a non-root application user
RUN groupadd --gid 10001 cnx \
    && useradd --uid 10001 --gid 10001 --create-home cnx \
    && mkdir -p /data \
    && chown cnx:cnx /data \
    && chmod 700 /data

USER cnx

EXPOSE 5001

CMD ["python", "app.py"]