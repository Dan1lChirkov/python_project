FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SHOP_DATABASE_PATH=/data/shop.sqlite3

WORKDIR /app

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check

RUN useradd --system --user-group --no-create-home --home-dir /app shop \
    && install -d -o shop -g shop /data

COPY alembic.ini ./
COPY alembic/ ./alembic/
COPY app/ ./app/

USER shop
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
