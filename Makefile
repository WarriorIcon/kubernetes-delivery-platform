.DEFAULT_GOAL := help
SHELL := /bin/bash
WORKLOAD ?= http-service
GITOPS_REPO ?= https://github.com/WarriorIcon/kubernetes-delivery-platform.git
PYTHON ?= python3
ROOTS := infra/bootstrap/dev \
         infra/live/dev/foundation \
         infra/live/dev/cluster \
         infra/live/dev/platform \
         infra/live/dev/cloud-run

.PHONY: validate validate-terraform argo-install pre-push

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
	  'make preview         Render the HTTP chart and selected network overlay' \
	  'make preview-bootstrap  Show the six-resource Terraform plan with mock providers' \
	  'make check           Test locally and validate all five Terraform roots' \
	  'make chart-template  Render the pinned Argo CD chart locally' \
	  'make chart-check     Verify Helm images, permissions and Services' \
	  'make argo-install    Install Argo CD and sync the selected ingress rules' \
	  'make release-ready   Prepare a published release (default WORKLOAD=http-service)' \
	  'See docs/delivery.md for kubectl and docs/google-cloud.md for Terraform.'

check: validate validate-terraform

export GITOPS_REPO WORKLOAD
# The optional candidate inherits the application's base values.
preview:
	@set -euo pipefail; \
	  $(PYTHON) -B -c 'import os; from scripts.release import app_dir; app_dir(os.environ["WORKLOAD"])'; \
	  dir="deploy/applications/$$WORKLOAD"; \
	  args=("$$WORKLOAD" deploy/charts/http-service -n app-dev -f "$$dir/values.yaml"); \
	  helm template "$${args[@]}"; \
	  if [[ -f $$dir/release-b.yaml ]]; then \
	    helm template "$${args[@]}" -f "$$dir/release-b.yaml" >/dev/null; \
	  fi; \
	  echo '---'; kubectl kustomize "deploy/platform/overlays/$$WORKLOAD"

release-ready: chart-check
	@$(MAKE) --no-print-directory preview >/dev/null
	@$(PYTHON) -B scripts/release.py
