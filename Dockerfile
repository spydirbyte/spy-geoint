FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV HOST=0.0.0.0
ENV PORT=8060

EXPOSE 8060

CMD ["gunicorn", "--bind", "0.0.0.0:8060", "--workers", "1", "--timeout", "120", "app:app"]
