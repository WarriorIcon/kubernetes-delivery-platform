.DEFAULT_GOAL := help
SHELL := /bin/bash
WORKLOAD ?= url-shortener
IMAGE ?= ghcr.io/warrioricon/go-url-shortener@sha256:c52f9f1033bce4909d54e00aca6febc44824c6580b975ee12f000d44833ad40e
GITOPS_REPO ?= https://github.com/WarriorIcon/kubernetes-delivery-platform.git
PYTHON ?= python3
FIXTURE := local/network-policy
ROOTS := infra/bootstrap/dev \
         infra/live/dev/foundation \
         infra/live/dev/cluster \
         infra/live/dev/platform \
         infra/live/dev/cloud-run

.PHONY: render validate validate-terraform argo-install pre-push
render:
	@kubectl kustomize $(FIXTURE)

validate:
	@for file in scripts/*.sh; do bash -n "$$file" || exit 1; done
	@bash tests/cluster.sh
	@$(PYTHON) -m unittest discover -s tests -v

# Use only Terraform source, tests and locks. Leave initialized roots and private inputs alone.
.PHONY: preview-bootstrap
preview-bootstrap: ROOTS := infra/bootstrap/dev
validate-terraform preview-bootstrap:
	@set -euo pipefail; \
	  test -z "$${TF_DATA_DIR:-}" || { echo 'Unset TF_DATA_DIR before validation.'; exit 1; }; \
	  tmp=$$(mktemp -d); trap 'rm -rf -- "$$tmp"' EXIT; \
	  tests=$$(git status --porcelain --untracked-files=all -- 'infra/*.tftest.*'); \
	  test -z "$$tests" || { echo 'Review and commit Terraform tests before running them.'; exit 1; }; \
	  git ls-files -z --cached -- 'infra/*.tf' 'infra/*.tftest.hcl' 'infra/*.terraform.lock.hcl' | \
	    while IFS= read -r -d '' f; do \
	      if [[ -f $$f && ! -L $$f && $$f != */backend.gcs.tf && $$f != */override.tf && $$f != *_override.tf ]]; then \
	        cp --parents -- "$$f" "$$tmp"; \
	      fi; \
	    done; \
	  cd "$$tmp"; terraform fmt -check -recursive infra; \
	  for root in $(ROOTS); do \
		echo "Checking $$root"; \
		terraform -chdir="$$root" init -backend=false -input=false -lockfile=readonly; \
		terraform -chdir="$$root" validate; \
		if [[ "$@" == preview-bootstrap ]]; then \
			terraform -chdir="$$root" test -filter=tests/preview.tftest.hcl -verbose; \
		else \
			terraform -chdir="$$root" test; \
		fi; \
	done

.PHONY: chart-check chart-template
chart-template:
	@bash scripts/install-argo.sh --template

chart-check:
	@PYTHON="$(PYTHON)" bash scripts/install-argo.sh --check

argo-install:
	PYTHON="$(PYTHON)" bash scripts/install-argo.sh --install

# Run locally after committing. Includes intermediate commits and merge changes.
pre-push:
	gitleaks git --redact --log-opts="--all --diff-merges=first-parent"
	@bash -o pipefail -c 'git log --all --format=fuller | gitleaks stdin --redact'

.PHONY: help check preview release-ready
help:
	@printf '%s\n' \
	  'make preview         Compare the two local Kustomize overlays' \
	  'make preview-bootstrap  Show the six-resource Terraform plan with mock providers' \
	  'make check           Test locally and validate all five Terraform roots' \
	  'make chart-template  Render the pinned Argo CD chart locally' \
	  'make chart-check     Verify Helm images, permissions and Services' \
	  'make argo-install    Install Argo CD and sync the selected ingress rules' \
	  'make release-ready   Prepare the pinned release (or add WORKLOAD=http-service)' \
	  'See docs/delivery.md for kubectl and docs/google-cloud.md for Terraform.'

check: validate validate-terraform

# Render both files before comparing. Only diff status 1 means a normal difference.
preview:
	@set -eu; tmp=$$(mktemp -d); trap 'rm -f "$$tmp/a" "$$tmp/b"; rmdir "$$tmp"' EXIT; \
	  kubectl kustomize deploy/shortener/a > "$$tmp/a"; \
	  kubectl kustomize deploy/shortener/b > "$$tmp/b"; \
	  diff -u --label release-a --label release-b "$$tmp/a" "$$tmp/b" || test $$? -eq 1
	@echo 'B allows example.org. Rolling back to A removes it. No cluster was contacted.'

export GITOPS_REPO IMAGE WORKLOAD
release-ready: chart-check
	@if [[ "$$WORKLOAD" == http-service ]]; then \
	  helm lint deploy/http-service && helm lint deploy/http-service -f deploy/http-service/release-b.yaml || exit 1; \
	fi
	@$(PYTHON) -B scripts/release.py
