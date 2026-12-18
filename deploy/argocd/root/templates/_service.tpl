{{- define "service.application" -}}
metadata:
  name: {{ .name | quote }}
  namespace: argocd
  labels:
    app.kubernetes.io/managed-by: kdp-bootstrap
    {{- if .track }}
    kdp-release: dev-image
    {{- end }}
spec:
  project: delivery
  source:
    repoURL: {{ .values.repository | quote }}
    targetRevision: {{ .values.revision | quote }}
    path: deploy/charts/http-service
    helm:
      valueFiles:
        - ../../applications/{{ .name }}/values.yaml
        {{- if and (eq .name .values.primary) (eq .values.phase "b") }}
        - ../../applications/{{ .name }}/release-b.yaml
        {{- end }}
      {{- if .track }}
      parameters:
        - name: image
          forceString: true
          # This expression is evaluated by ApplicationSet, after Helm has rendered the parent.
          value: {{ printf "{{ if regexMatch %q .image }}{{ .image }}{{ else }}{{ fail \"Invalid dev image\" }}{{ end }}" (printf "^%s@sha256:[a-f0-9]{64}$" (regexQuoteMeta .values.imageRepository)) | quote }}
      {{- end }}
  destination:
    server: https://kubernetes.default.svc
    namespace: app-dev
  syncPolicy:
    automated: {selfHeal: true, prune: false}
    syncOptions: [FailOnSharedResource=true, CreateNamespace=false]
{{- end }}
