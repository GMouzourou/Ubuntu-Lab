PYTHON ?= .venv/bin/python
ANSIBLE ?= .venv/bin/ansible-playbook

.PHONY: check test syntax lint shellcheck

check: test syntax lint shellcheck

test:
	$(PYTHON) -m unittest discover -s tests

syntax:
	@set -e; for playbook in playbooks/*.yml site.yml; do \
		$(ANSIBLE) -i inventory/example.yml "$$playbook" --syntax-check; \
	done

lint:
	ANSIBLE_INVENTORY=inventory/example.yml .venv/bin/ansible-lint --offline playbooks tasks site.yml
	.venv/bin/yamllint .ansible-lint .yamllint playbooks tasks site.yml inventory/example.yml inventory/group_vars vars .github

shellcheck:
	$(PYTHON) scripts/check_shell_templates.py
