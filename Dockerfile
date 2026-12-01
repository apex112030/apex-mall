FROM python:3.13-slim
WORKDIR /app
COPY server.py /app/server.py
ENV EPMS_HOST=0.0.0.0 EPMS_PORT=8080 EPMS_DB=/data/epms_v34.sqlite3
VOLUME ["/data"]
EXPOSE 8080
CMD ["python", "/app/server.py"]
