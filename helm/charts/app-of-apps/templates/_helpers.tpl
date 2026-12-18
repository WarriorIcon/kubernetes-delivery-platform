{{/* Field formats and reserved names live in values.schema.json. */}}
{{- define "app-of-apps.validate" -}}
{{- if or (ne .Release.Name "kdp-root") (ne .Release.Namespace "argocd") }}
  {{- fail "Install kdp-root in the argocd namespace." }}
{{- end }}
{{- if has .Values.primary (default list .Values.additional) }}
  {{- fail "Do not repeat the primary service in additional." }}
{{- end }}
{{- if and .Values.imageRepository (eq .Values.phase "b") }}
  {{- fail "Tracked images cannot use the release B override." }}
{{- end }}
{{- end }}

{{/* During bootstrap only network policies are enabled. In tracked mode
     the ApplicationSet generates the primary service instead. */}}
{{- define "app-of-apps.fixedServices" -}}
{{- $additional := default list .Values.additional -}}
{{- if eq .Values.phase "network" -}}
  []
{{- else if .Values.imageRepository -}}
  {{- toJson $additional -}}
{{- else -}}
  {{- prepend $additional .Values.primary | toJson -}}
{{- end -}}
{{- end }}

{{/* Argo CD evaluates this expression later, when it reads dev/image.yaml. */}}
{{- define "app-of-apps.trackedImage" -}}
{{- $pattern := printf "^%s@sha256:[a-f0-9]{64}$" (regexQuoteMeta .Values.imageRepository) -}}
{{- printf "{{ if regexMatch %q .image }}{{ .image }}{{ else }}{{ fail \"Invalid dev image\" }}{{ end }}" $pattern -}}
{{- end }}
