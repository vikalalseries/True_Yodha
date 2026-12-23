FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY src ./src
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1
# One process: the journal is one SQLite file.
CMD ["sh", "-c", "exec uvicorn --factory career_agent.server:create_app --host 0.0.0.0 --port ${PORT:-8787}"]
