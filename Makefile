PYTHON ?= python3
FIXTURE := local/network-policy

.PHONY: render validate
render:
	@kubectl kustomize $(FIXTURE)

validate:
	@$(PYTHON) -m unittest discover -s tests -v
