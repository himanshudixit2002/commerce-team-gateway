{{- define "commerce.labels" -}}
app.kubernetes.io/part-of: commerce-gateway
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}
{{- define "commerce.pythonSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities: {drop: [ALL]}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
{{- end }}
{{- define "commerce.pythonProbes" -}}
readinessProbe:
  httpGet: {path: /health/ready, port: http}
  initialDelaySeconds: 5
  periodSeconds: 5
livenessProbe:
  httpGet: {path: /health/live, port: http}
  initialDelaySeconds: 15
  periodSeconds: 15
startupProbe:
  httpGet: {path: /health/live, port: http}
  failureThreshold: 30
  periodSeconds: 5
{{- end }}
