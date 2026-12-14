{{/*
Common labels + naming helpers.
*/}}

{{- define "divine.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "divine.fullname" -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "divine.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "divine.labels" -}}
helm.sh/chart: {{ include "divine.chart" . }}
app.kubernetes.io/name: {{ include "divine.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
divine.dev/tier: {{ .Values.divine.tier | quote }}
{{- end -}}

{{- define "divine.selectorLabels" -}}
app.kubernetes.io/name: {{ include "divine.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "divine.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}
{{- default (include "divine.fullname" .) .Values.serviceAccount.name -}}
{{- else -}}
{{- default "default" .Values.serviceAccount.name -}}
{{- end -}}
{{- end -}}
