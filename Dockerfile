FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app
RUN groupadd --system --gid 10001 unifood \
    && useradd --system --uid 10001 --gid unifood --home-dir /home/unifood unifood

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
COPY alembic.ini ./alembic.ini
COPY --chown=unifood:unifood src ./src
COPY --chown=unifood:unifood db ./db

USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "unifood.main:app", "--host", "0.0.0.0", "--port", "8000"]
