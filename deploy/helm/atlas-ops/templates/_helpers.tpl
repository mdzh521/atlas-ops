{{- define "atlas.selector" -}}
app.kubernetes.io/name: atlas-ops
app.kubernetes.io/instance: {{ .Release.Name | quote }}
{{- end -}}
{{- define "atlas.labels" -}}
{{ include "atlas.selector" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end -}}
{{- define "atlas.probe" -}}
exec:
  command: ["python", "-m", "services.probe", {{ . | quote }}]
timeoutSeconds: 4
{{- end -}}

