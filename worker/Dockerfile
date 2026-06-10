FROM python:3.11-slim

WORKDIR /app

# worker 需要调 host docker.sock 来扫容器，运行时挂进来即可
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY collectors /app/collectors
COPY reporter.py /app/reporter.py
COPY agent.py /app/agent.py

CMD ["python", "agent.py"]
