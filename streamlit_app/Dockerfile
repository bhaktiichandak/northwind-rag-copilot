FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN groupadd --system stgroup && useradd --system --gid stgroup --create-home stuser

WORKDIR /app

COPY streamlit_app/requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY streamlit_app ./streamlit_app
RUN chown -R stuser:stgroup /app

USER stuser

EXPOSE 8501

CMD ["streamlit", "run", "streamlit_app/app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]
