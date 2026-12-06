FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libcairo2 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca \
    if [ -r /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi; \
    pip install --no-cache-dir -r requirements.txt
COPY studio ./studio
RUN chmod -R a+rX /app/studio && useradd --create-home contour
USER contour
ENV PYTHONUNBUFFERED=1
CMD ["sh", "-c", "exec uvicorn studio.api:app --host 0.0.0.0 --port ${PORT:-8000} --timeout-keep-alive 5"]
