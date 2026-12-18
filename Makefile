.DEFAULT_GOAL := help
SHELL := /bin/bash
# Workload selection is required at preparation. Later commands follow the verified lock.
ifneq ($(filter dev-down dev-status deploy promote rollback argo-install,$(MAKECMDGOALS)),)
WORKLOAD ?=
else
WORKLOAD ?= http-service
endif
GITOPS_REPO ?= https://github.com/WarriorIcon/kubernetes-delivery-platform.git
PYTHON ?= python3
ROOTS := infra/bootstrap/dev \
         infra/live/dev/foundation \
         infra/live/dev/cluster \
         infra/live/dev/cloud-run

.PHONY: validate validate-terraform argo-install pre-push

validate:
	@for file in scripts/*.sh; do bash -n "$$file" || exit 1; done
	@bash tests/cluster.sh
	@bash tests/delivery.sh
	@bash tests/dev.sh
	@bash tests/bootstrap.sh
	@bash tests/namespaces.sh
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

# Preview and compare use only local files. The same values order is used by Argo CD.
.PHONY: help check preview compare release-ready deploy promote rollback
help:
	@printf '%s\n' \
	  'Local inspection (default WORKLOAD=http-service)' \
	  '  make preview             Render the HTTP resources and network policy' \
	  '  make compare             Show the rendered change from A to B' \
	  '  make preview-bootstrap   Plan project creation with mock providers' \
	  '  make check               Run tests and validate all Terraform roots' \
	  '  make chart-check         Verify the pinned Argo CD chart and permissions' \
	  '' \
	  'Google Cloud (after one-time project setup in docs/google-cloud.md)' \
	  '  make dev-bootstrap       Create the project and move initial state to GCS (once)' \
	  '  make dev-up              Review Terraform plans, provision GKE and deploy A' \
	  '  make dev-status          Show cloud resources and the running workload' \
	  '  make promote             Move the prepared workload to release B' \
	  '  make rollback            Restore A through the Argo CD parent' \
	  '  make dev-down            Retire the workload, storage, namespaces and cluster' \
	  '  For the Go API use make dev-up WORKLOAD=url-shortener.' \
	  '' \
	  'Individual steps for inspection and recovery' \
	  '  make dev-plan            Save a Terraform plan (LAYER=cluster or foundation)' \
	  '  make dev-apply           Review and approve the saved plan for that layer' \
	  '  make release-ready       Verify a published commit and prepare the root Application' \
	  '  make argo-install        Install Argo CD and register the root on a fresh cluster' \
	  '  make deploy              Enable the first workload after network checks'

check: validate validate-terraform

export GITOPS_REPO WORKLOAD
preview compare:
	@set -euo pipefail; \
	  $(PYTHON) -B -c 'import os; from scripts.release import app_dir; app_dir(os.environ["WORKLOAD"])'; \
	  dir="deploy/applications/$$WORKLOAD"; \
	  args=("$$WORKLOAD" deploy/charts/http-service -n app-dev -f "$$dir/values.yaml"); \
	  if [[ "$@" == preview ]]; then \
	    helm template "$${args[@]}"; \
	    if [[ -f $$dir/release-b.yaml ]]; then \
	      helm template "$${args[@]}" -f "$$dir/release-b.yaml" >/dev/null; \
	    fi; \
	    echo '---'; kubectl kustomize "deploy/kubernetes-baseline/network-policies/overlays/$$WORKLOAD"; \
	  else \
	    test -f "$$dir/release-b.yaml" || { echo "No candidate in $$dir" >&2; exit 1; }; \
	    tmp=$$(mktemp -d); trap 'rm -f -- "$$tmp/a" "$$tmp/b"; rmdir "$$tmp"' EXIT; \
	    helm template "$${args[@]}" >"$$tmp/a"; \
	    helm template "$${args[@]}" -f "$$dir/release-b.yaml" >"$$tmp/b"; \
	    diff -u --label release-a --label release-b "$$tmp/a" "$$tmp/b" || test $$? -eq 1; \
	  fi

release-ready: chart-check
	@$(MAKE) --no-print-directory preview >/dev/null
	@$(PYTHON) -B scripts/release.py

DEV_TARGETS := dev-plan dev-apply dev-up dev-down dev-status
.PHONY: $(DEV_TARGETS)
ifneq ($(filter $(DEV_TARGETS) dev-bootstrap argo-install deploy promote rollback,$(MAKECMDGOALS)),)
ifneq ($(words $(MAKECMDGOALS)),1)
$(error Run one live operation at a time)
endif
endif

.PHONY: dev-bootstrap
dev-bootstrap:
	@bash scripts/bootstrap.sh

$(DEV_TARGETS):
	@bash scripts/dev.sh $(@:dev-%=%)

# Only the root is patched. Argo CD reconciles the children and the HTTP rollout.
deploy promote rollback:
	@set -euo pipefail; \
	  source scripts/cluster.sh; \
	  [[ -z $$WORKLOAD || $$workload == "$$WORKLOAD" ]] || { echo 'WORKLOAD differs from the prepared release.' >&2; exit 1; }; \
	  bash scripts/namespaces.sh verify; \
	  test -f "$$argo/$@.yaml" || { echo 'No such phase in the prepared release.' >&2; exit 1; }; \
	  parent=applications.argoproj.io/kdp-root; phase=a; \
	  if [[ "$@" == deploy ]]; then \
	    wait_network; \
	    if [[ $$storage == postgres ]]; then python3 scripts/database.py verify; fi; \
	    existing=$$(kdev -n app-dev get "deployment/$$workload" "service/$$workload" "hpa/$$workload" --ignore-not-found -o name); \
	    child=$$(kdev -n argocd get "$$app" --ignore-not-found -o name); \
	    [[ -z $$existing$$child ]] || { echo 'Refusing to adopt an existing workload.' >&2; exit 1; }; \
	  else \
	    if [[ "$@" == promote ]]; then wait_network; wait_release a; phase=b; fi; \
	    active=$$(kdev -n argocd get "$$app" -o jsonpath='{.operation}'); \
	    [[ -z $$active ]] || { echo 'A workload sync is active.' >&2; exit 1; }; \
	  fi; \
	  active=$$(kdev -n argocd get "$$parent" -o jsonpath='{.operation}'); \
	  [[ -z $$active ]] || { echo 'A root sync is active.' >&2; exit 1; }; \
	  kdev -n argocd patch "$$parent" --type=json --patch-file "$$argo/$@.yaml"; \
	  wait_release "$$phase"
