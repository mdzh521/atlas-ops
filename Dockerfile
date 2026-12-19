FROM hashicorp/terraform:1.15.8 AS terraform
FROM registry.k8s.io/kubectl:v1.34.1 AS kubectl
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ATLAS_DATA=/data HOME=/tmp
WORKDIR /srv/atlas
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001:10001 /data
COPY --from=terraform /bin/terraform /usr/local/bin/terraform
COPY --from=kubectl /bin/kubectl /usr/local/bin/kubectl
COPY services ./services
COPY web ./web
USER 10001:10001
CMD ["uvicorn","services.gateway:app","--host","0.0.0.0","--port","9210","--no-access-log"]

