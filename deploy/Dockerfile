FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY smart_search smart_search

ENTRYPOINT ["python", "-m", "smart_search"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8787"]
