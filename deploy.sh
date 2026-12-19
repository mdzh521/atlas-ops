#!/bin/sh
# Single entry point. Nothing here publishes an image or enables live cloud operations.
set -eu
cd "$(dirname "$0")"
mode=${1:-compose}
if [ "$#" -gt 0 ]; then shift; fi
case "$mode" in
  compose)
    exec docker compose up -d --build --wait --wait-timeout 180 "$@"
    ;;
  build)
    exec docker compose build gateway
    ;;
  yaml|helm) ;;
  *)
    echo "Usage: ./deploy.sh [compose|build|yaml|helm] [helm flags]" >&2
    exit 2
    ;;
esac
context=${ATLAS_CONTEXT:-$(kubectl config current-context)}
namespace=${ATLAS_NAMESPACE:-atlas-ops}
image=${ATLAS_IMAGE:-atlas-ops:0.1.0}
if ! printf '%s\n' "$image" | grep -Eq '^[a-zA-Z0-9][a-zA-Z0-9._:/-]*:[a-zA-Z0-9_][a-zA-Z0-9_.-]*$'; then
  echo "Set ATLAS_IMAGE to repository:tag" >&2
  exit 2
fi
if [ "$mode" = yaml ] && [ "$#" -gt 0 ]; then
  echo "Use ATLAS_CONTEXT, ATLAS_NAMESPACE or ATLAS_IMAGE for YAML deployment" >&2
  exit 2
fi
echo "Context=$context namespace=$namespace image=$image"
if [ "$context" = docker-desktop ] && [ "$image" = atlas-ops:0.1.0 ] && [ "$#" -eq 0 ]; then
  if ! docker image inspect "$image" >/dev/null 2>&1; then
    ATLAS_IMAGE="$image" docker compose build gateway
  fi
fi
if [ "$mode" = helm ]; then
  if [ -n "${ATLAS_IMAGE:-}" ]; then
    set -- "$@" --set-string "image.repository=${image%:*}" --set-string "image.tag=${image##*:}"
  fi
  helm upgrade --install atlas-ops deploy/helm/atlas-ops \
    --kube-context "$context" --namespace "$namespace" --create-namespace \
    --wait --timeout 5m "$@"
else
  if [ -z "$(kubectl --context "$context" get namespace "$namespace" --ignore-not-found -o name)" ]; then
    kubectl --context "$context" create namespace "$namespace"
  fi
  sed "s|image: \"atlas-ops:0.1.0\"|image: \"$image\"|g" deploy/kubernetes/atlas-ops.yaml |
    kubectl --context "$context" -n "$namespace" apply -f -
  kubectl --context "$context" -n "$namespace" rollout status deployment/atlas-ops --timeout=5m
fi
echo "kubectl --context $context -n $namespace port-forward service/atlas-ops 9210:http"
echo "kubectl --context $context -n $namespace exec deployment/atlas-ops -c iam -- cat /data/initial-password"

