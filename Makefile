.DEFAULT_GOAL := help
SHELL := /bin/bash
# Workload selection is required at preparation. Later commands follow the verified lock.
ifneq ($(filter dev-down dev-status deploy promote rollback argo-install,$(MAKECMDGOALS)),)
WORKLOAD ?=
else
WORKLOAD ?= hello-world
endif
GITOPS_REPO ?= https://github.com/WarriorIcon/kubernetes-delivery-platform.git
PYTHON ?= python3
TRACK_DEV ?= false
EXTRA_APPS ?=
ROOTS := infra/bootstrap/dev \
         infra/live/dev/foundation \
         infra/live/dev/cluster \
         infra/live/dev/cloud-run

.PHONY: validate validate-terraform argo-install pre-push

validate:
	@for file in scripts/*.sh; do bash -n "$$file" || exit 1; done
	@bash tests/recover.sh
	@bash tests/rollouts.sh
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
	  'Local inspection (default WORKLOAD=hello-world)' \
	  '  make preview             Render the selected service and its network policy' \
	  '  make tree                Show the Argo CD children for the selected services' \
	  '  make compare             Preview the optional release A/B example' \
	  '  make preview-bootstrap   Plan project creation with mock providers' \
	  '  make check               Run tests and validate all Terraform roots' \
	  '  make chart-check         Verify the pinned Argo CD chart and permissions' \
	  '' \
	  'Google Cloud (after one-time project setup in docs/google-cloud.md)' \
	  '  make dev-bootstrap       Create the project and move initial state to GCS (once)' \
	  '  make dev-up              Review plans, provision GKE and deploy by digest' \
	  '  make dev-recover         Reconnect to an existing project and verify ownership' \
	  '  make dev-status          Show cloud resources and the running workload' \
	  '  make promote             Switch from A to B in the optional example' \
	  '  make rollback            Restore A in the optional example' \
	  '  make dev-down            Retire the workload, storage, namespaces and cluster' \
	  '  Run both examples with make dev-up WORKLOAD=url-shortener EXTRA_APPS=hello-world.' \
	  '' \
	  'Individual steps for inspection and recovery' \
	  '  make dev-plan            Save a Terraform plan (LAYER=cluster or foundation)' \
	  '  make dev-apply           Review and approve the saved plan for that layer' \
	  '  make release-ready       Verify a published commit and prepare the root Application' \
	  '  make argo-install        Install Argo CD and register the root on a fresh cluster' \
	  '  make deploy              Enable services after network checks'

check: validate validate-terraform

export GITOPS_REPO WORKLOAD EXTRA_APPS TRACK_DEV
.PHONY: tree dev-recover
preview tree:
	@$(PYTHON) -B scripts/release.py --$@

compare:
	@set -euo pipefail; \
	  $(MAKE) --no-print-directory preview >/dev/null; \
	  dir="applications/$$WORKLOAD/dev"; \
	  candidate="examples/release-a-b/$$WORKLOAD/release-b.yaml"; \
	  [[ $$TRACK_DEV == false && -f $$candidate ]] || { echo 'A/B comparison requires a fixed release with a candidate.' >&2; exit 1; }; \
	  args=("$$WORKLOAD" helm/charts/http-application -n app-dev -f "$$dir/values.yaml" -f "$$dir/image.yaml"); \
	  tmp=$$(mktemp -d); trap 'rm -f -- "$$tmp/a" "$$tmp/b"; rmdir "$$tmp"' EXIT; \
	  helm template "$${args[@]}" >"$$tmp/a"; \
	  helm template "$${args[@]}" -f "$$candidate" >"$$tmp/b"; \
	  diff -u --label release-a --label release-b "$$tmp/a" "$$tmp/b" || test $$? -eq 1

dev-recover:
	@bash scripts/recover.sh

release-ready: chart-check
	@$(MAKE) --no-print-directory preview >/dev/null
	@$(PYTHON) -B scripts/release.py

DEV_TARGETS := dev-plan dev-apply dev-up dev-down dev-status
.PHONY: $(DEV_TARGETS)
ifneq ($(filter $(DEV_TARGETS) dev-recover dev-bootstrap argo-install deploy promote rollback,$(MAKECMDGOALS)),)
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
	  test -f "$$argo/$@.yaml" || { echo 'A/B commands require a fixed release with a candidate. Revert the promotion PR for tracked images.' >&2; exit 1; }; \
	  parent=applications.argoproj.io/kdp-root; phase=a; \
	  if [[ "$@" == deploy ]]; then \
	    wait_network; \
	    if [[ $$storage == postgres ]]; then python3 scripts/database.py verify; fi; \
	    if [[ -f $$argo/child-dev-image.yaml ]]; then \
	      existing=$$(kdev -n argocd get applicationsets.argoproj.io/dev-image --ignore-not-found -o name); \
	      [[ -z $$existing ]] || { echo 'Review existing ApplicationSet.' >&2; exit 1; }; \
	    fi; \
	    IFS=, read -ra names <<< "$$workload$${extras:+,$$extras}"; \
	    for name in "$${names[@]}"; do \
	      existing=$$(kdev -n app-dev get "deployment/$$name" "service/$$name" "hpa/$$name" --ignore-not-found -o name); \
	      child=$$(kdev -n argocd get "applications.argoproj.io/$$name" --ignore-not-found -o name); \
	      [[ -z $$existing$$child ]] || { echo 'Refusing to adopt an existing workload.' >&2; exit 1; }; \
	    done; \
	  else \
	    if [[ "$@" == promote ]]; then wait_network; wait_release a; phase=b; fi; \
	    active=$$(kdev -n argocd get "$$app" -o jsonpath='{.operation}'); \
	    [[ -z $$active ]] || { echo 'A workload sync is active.' >&2; exit 1; }; \
	  fi; \
	  active=$$(kdev -n argocd get "$$parent" -o jsonpath='{.operation}'); \
	  [[ -z $$active ]] || { echo 'A root sync is active.' >&2; exit 1; }; \
	  kdev -n argocd patch "$$parent" --type=json --patch-file "$$argo/$@.yaml"; \
	  wait_release "$$phase"
