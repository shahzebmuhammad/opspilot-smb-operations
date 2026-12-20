FROM python:3.12-slim
WORKDIR /app
COPY . .
ENV PORT=8000 OPSPILOT_DB=/data/opspilot.db
RUN mkdir -p /data
EXPOSE 8000
CMD ["python3", "app.py"]
