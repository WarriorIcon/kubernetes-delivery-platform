.DEFAULT_GOAL := help
RUN := $(HOME)/.local/share/kdp/dev/infra
GITOPS_REPO ?= https://github.com/WarriorIcon/kubernetes-delivery-platform.git
PYTHON ?= python3
FIXTURE := local/network-policy
ROOTS := infra/bootstrap/dev \
         infra/live/dev/foundation \
         infra/live/dev/cluster \
         infra/live/dev/platform \
         infra/live/dev/cloud-run

.PHONY: render validate validate-terraform prepare-dev pre-push
render:
	@kubectl kustomize $(FIXTURE)

validate:
	@$(PYTHON) -m unittest discover -s tests -v

validate-terraform:
	@test -z "$$TF_DATA_DIR" || { echo "Unset TF_DATA_DIR to keep each root independent."; exit 1; }
	terraform fmt -check -recursive infra
	@set -e; for root in $(ROOTS); do \
		echo "Checking $$root"; \
		terraform -chdir="$$root" init -backend=false -input=false -lockfile=readonly; \
		terraform -chdir="$$root" validate; \
		terraform -chdir="$$root" test; \
	done

prepare-dev:
	$(PYTHON) scripts/prepare_dev.py

# Run locally after committing. Includes intermediate commits and merge changes.
pre-push:
	gitleaks git --redact --log-opts="--all --diff-merges=first-parent"
	@bash -o pipefail -c 'git log --all --format=fuller | gitleaks stdin --redact'

.PHONY: help check preview release-ready
help:
	@printf '%s\n' \
	  'make preview         Compare the two local Kustomize overlays' \
	  'make check           Run offline tests and validate all five Terraform roots' \
	  'make prepare-dev     Export the reviewed commit to a private directory' \
	  'make release-ready   Verify public sources and prepare Argo CD YAML (IMAGE=...@sha256:...)' \
	  'See docs/delivery.md for kubectl and docs/google-cloud.md for Terraform.'

check: validate validate-terraform

# Render both files before comparing. Only diff status 1 means a normal difference.
preview:
	@set -eu; tmp=$$(mktemp -d); trap 'rm -f "$$tmp/a" "$$tmp/b"; rmdir "$$tmp"' EXIT; \
	  kubectl kustomize deploy/shortener/a > "$$tmp/a"; \
	  kubectl kustomize deploy/shortener/b > "$$tmp/b"; \
	  diff -u --label release-a --label release-b "$$tmp/a" "$$tmp/b" || test $$? -eq 1

export GITOPS_REPO IMAGE
release-ready:
	@$(PYTHON) -B "$(RUN)/scripts/release.py"
