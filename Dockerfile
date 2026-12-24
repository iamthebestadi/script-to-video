FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates ffmpeg libegl1 libgl1 python3 python3-venv && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY app/requirements.txt setup_models.py ./
RUN python3 -m venv /venv
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir -r requirements.txt && python setup_models.py
COPY assets ./assets
COPY static ./static
COPY app ./app
EXPOSE 8000
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8000"]
