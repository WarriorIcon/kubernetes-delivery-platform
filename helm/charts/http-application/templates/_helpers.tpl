{{/* Validate release metadata and relationships between values after schema validation. */}}
{{- define "http-application.validate" -}}
{{- if not (regexMatch "^[a-z]([-a-z0-9]*[a-z0-9])?$" .Release.Name) }}
  {{- fail "Use a lowercase DNS label beginning with a letter as the release name." }}
{{- end }}

{{- $requests := .Values.resources.requests }}
{{- $limits := .Values.resources.limits }}
{{- if gt (trimSuffix "m" $requests.cpu | int) (trimSuffix "m" $limits.cpu | int) }}
  {{- fail "CPU request exceeds the CPU limit." }}
{{- end }}
{{- if gt (trimSuffix "Mi" $requests.memory | int) (trimSuffix "Mi" $limits.memory | int) }}
  {{- fail "Memory request exceeds the memory limit." }}
{{- end }}
{{- end }}
