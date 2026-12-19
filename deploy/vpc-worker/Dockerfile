FROM python:3.12-slim
WORKDIR /srv/atlas
RUN apt-get update && apt-get install -y --no-install-recommends openssh-client && apt-get clean
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY services ./services
ENV ATLAS_DATA=/tmp/atlas PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
CMD ["python","-m","services.vpc_worker"]
