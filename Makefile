PYTHON ?= python3
FIXTURE := local/network-policy
ROOTS := infra/bootstrap/dev \
         infra/live/dev/foundation \
         infra/live/dev/cluster \
         infra/live/dev/platform \
         infra/live/dev/cloud-run

.PHONY: render validate validate-terraform prepare-dev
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
	$(PYTHON) scripts/dev.py prepare
