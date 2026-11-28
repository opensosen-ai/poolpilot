FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x run.sh

EXPOSE 8901
CMD ["python", "poolpilot.py", "--serve", "--port", "8901"]
