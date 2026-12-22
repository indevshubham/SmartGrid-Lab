FROM python:3.13-slim
ENV OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends age rclone && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.lock.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock.txt
COPY dashboard.py company_dashboard.py release_smoke.py offsite_smoke.py ./
COPY smartgrid/__init__.py smartgrid/customer.py smartgrid/evaluate.py smartgrid/storage.py smartgrid/identity.py smartgrid/onboarding.py smartgrid/operations.py smartgrid/offsite.py ./smartgrid/
COPY customer_web/ ./customer_web/
COPY assets/grid-hero.jpg ./assets/grid-hero.jpg
CMD ["python","dashboard.py","--hosted"]
