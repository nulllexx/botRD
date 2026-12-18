FROM python:3.14-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt
COPY botrd botrd
ENV DATA_FILE=/data/data.json
VOLUME /data
ENTRYPOINT ["python", "-Bu", "-m", "botrd"]
