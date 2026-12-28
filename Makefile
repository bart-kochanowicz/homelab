SHELL := /bin/bash

PYTHON_TEST_JOBS ?= 3
IMAGE_SCAN_RETRY_DELAYS ?= 5 15 45
# Stop retrying this many seconds into the scan, so that stalled downloads leave
# time to attempt every image before the workflow's timeout.
IMAGE_SCAN_RETRY_WINDOW ?= 900
OPENSPEC_VERSION := 2.0.0
export OPENSPEC_TELEMETRY := 0
export OPENSPEC_NO_UPDATE_CHECK := 1
PYTHON_TEST_MODULES := $(sort $(patsubst %.py,%,$(subst /,.,$(shell find tests -type f -name 'test_*.py'))))
PYTHON_TEST_TARGETS := $(addprefix test-python-,$(PYTHON_TEST_MODULES))

KUSTOMIZE_DIRS := \
	apps/crafty-controller \
	apps/home-assistant \
	apps/mosquitto \
	apps/n8n \
	apps/webos-dev-mode \
	system/app-namespaces \
	system/argocd \
	system/cert-manager-acme \
	system/cert-manager-ca \
	system/cloudflared \
	system/gateways \
	system/local-path-provisioner \
	system/metallb-config \
	system/network-policies

KUSTOMIZE_DIRS += system/sealed-secrets-web

# Kustomizations made only of files on raw.githubusercontent.com.
REMOTE_CRD_DIRS := system/gateway-api-crds system/metallb-crds

.PHONY: help system validate validate-tools validate-format validate-yaml \
	validate-python format-python validate-shell validate-kustomize validate-helm validate-kubernetes validate-gateway-api \
	validate-cert-manager validate-metallb validate-envoy-gateway validate-backups \
	validate-security validate-terraform-tests validate-terraform-layout validate-workflows validate-monitoring \
	validate-openspec validate-worker validation-downloads check-openspec-archived image-inventory scan-images validate-dependencies $(PYTHON_TEST_TARGETS)

# The first target runs when none is named, so it must not change anything.
help:
	@echo "make validate                  run the repository checks; changes nothing live"
	@echo "make validate-<name>           run one check, for example validate-python"
	@echo "make format-python             fix Python imports and formatting"
	@echo "make scan-images               scan the container images"
	@echo
	@echo "These change the live cluster:"
	@echo "make -C system bootstrap         install or upgrade ArgoCD"
	@echo "make -C system bootstrap-cilium  install or upgrade Cilium"

system:
	make -C system bootstrap

validate: validate-tools validate-dependencies validate-python validate-format validate-yaml validate-shell \
	validate-kustomize validate-helm validate-kubernetes validate-security \
	validate-terraform-tests validate-worker validate-workflows validate-monitoring validate-openspec

validate-tools:
	@for tool in terraform yamllint shellcheck kubectl helm kustomize kubeconform kube-linter trivy gitleaks uv yq jq curl amtool promtool sqlite3 restic docker node openspec; do \
		command -v "$$tool" >/dev/null || { echo "missing required tool: $$tool"; exit 1; }; \
	done

validate-dependencies:
	@rm -rf .cache/dependency-scan && mkdir -p .cache/dependency-scan
	@test -s uv.lock
	trivy fs --scanners vuln --include-dev-deps \
		--format json --output .cache/dependency-scan/report.json uv.lock
	@jq -e 'any(.Results[]?; .Type == "uv" and (.Packages | length > 0))' \
		.cache/dependency-scan/report.json >/dev/null || \
		{ echo "Trivy did not analyze uv.lock dependencies" >&2; exit 1; }
	trivy convert --scanners vuln --format table --severity HIGH,CRITICAL --exit-code 1 \
		.cache/dependency-scan/report.json

validate-python:
	uv run --locked pyright
	uv run --locked ruff check tests .claude/hooks scripts apps
	uv run --locked ruff format --check tests .claude/hooks scripts apps

format-python:
	uv run --locked ruff check --fix tests .claude/hooks scripts apps
	uv run --locked ruff format tests .claude/hooks scripts apps

validate-openspec:
	@version="$$(openspec --version)"; [[ "$$version" == "$(OPENSPEC_VERSION)" ]] || \
		{ echo "openspec $$version found; install $(OPENSPEC_VERSION) (see README)" >&2; exit 1; }
	openspec validate --all --strict --no-interactive

# Pull requests archive their OpenSpec change before merge; CI runs this check.
check-openspec-archived:
	@active="$$(find openspec/changes -mindepth 1 -maxdepth 1 -type d ! -name archive)"; \
		[[ -z "$$active" ]] || { echo "Archive OpenSpec changes before merge:" $$active >&2; exit 1; }

validate-terraform-layout:
	@for file in terraform/*.tf terraform/*.tf.json; do \
		[[ ! -f "$$file" ]] || { echo "Terraform roots must live in terraform/<name>/: $$file"; exit 1; }; \
	done

validate-format: validate-terraform-layout
	terraform fmt -check -recursive terraform
	@for file in terraform/*.tfbackend terraform/*/*.tfvars.example; do \
		terraform fmt -check - < "$$file" || exit 1; \
	done
	scripts/validation-terraform-init.sh terraform/cloudflare
	terraform -chdir=terraform/cloudflare validate -no-color
	scripts/validation-terraform-init.sh terraform/unifi
	terraform -chdir=terraform/unifi validate -no-color
	scripts/validation-terraform-init.sh terraform/crafty
	terraform -chdir=terraform/crafty validate -no-color
	terraform -chdir=terraform/examples/garage-backend init -backend=false -input=false
	terraform -chdir=terraform/examples/garage-backend validate -no-color
	terraform -chdir=terraform/examples/garage-restore init -backend=false -input=false
	terraform -chdir=terraform/examples/garage-restore validate -no-color

validate-terraform-tests: validate-format
	terraform -chdir=terraform/unifi test -no-color
	terraform -chdir=terraform/cloudflare test -no-color

validate-worker:
	node --test 'tests/heartbeat/*.test.mjs'

validate-workflows: validate-gateway-api validate-metallb validate-envoy-gateway
	$(MAKE) --no-print-directory --keep-going --jobs=$(PYTHON_TEST_JOBS) $(PYTHON_TEST_TARGETS)

$(PYTHON_TEST_TARGETS): test-python-%:
	uv run --locked python -m unittest $* -v

validate-monitoring: validate-kustomize
	@set -euo pipefail; yq -o=json -I=0 '.spec.groups' \
		system/monitoring/security-alerts.yaml system/logging/templates/prometheus-rules.yaml | \
		jq -s '{"groups": add}' > .cache/monitoring-rules.yaml
	promtool check rules .cache/monitoring-rules.yaml
	promtool test rules tests/monitoring-rules.test.yaml

validate-yaml:
	find . -type f \( -name '*.yaml' -o -name '*.yml' \) \
		-not -path './.git/*' \
		-not -path './.cache/*' \
		-not -path './.venv/*' \
		-not -path './.secrets/*' \
		-not -path './.backups/*' \
		-not -path './thoughts/*' \
		-not -path '*/charts/*' \
		-not -path './system/backups/templates/*' \
		-not -path './system/logging/templates/config.yaml' \
		-not -path '*/.terraform/*' \
		-not -path './talos/controlplane.yaml' \
		-not -path './talos/worker.yaml' \
		-not -path './talos/talosconfig' \
		-print0 | xargs -0 yamllint -c .yamllint.yaml

validate-shell:
	find . -type f -name '*.sh' \
		-not -path './.git/*' \
		-not -path './.cache/*' \
		-not -path './.venv/*' \
		-not -path './.secrets/*' \
		-not -path './.backups/*' \
		-not -path './thoughts/*' \
		-not -path '*/charts/*' \
		-print0 | xargs -0 shellcheck

# CI runs this first and saves the result, so only new versions need GitHub.
validation-downloads:
	@set -e; for dir in $(REMOTE_CRD_DIRS); do scripts/validation-downloads.sh crds "$$dir"; done
	@scripts/validation-downloads.sh schemas

validate-kustomize:
	@rm -rf .cache/rendered && mkdir -p .cache/rendered
	@set -e; for dir in $(KUSTOMIZE_DIRS); do \
		kustomize build "$$dir" > ".cache/rendered/$$(echo "$$dir" | tr / -).yaml"; \
	done
	@set -e; for dir in $(REMOTE_CRD_DIRS); do \
		crds="$$(scripts/validation-downloads.sh crds "$$dir")"; \
		cp "$$crds" ".cache/rendered/$$(echo "$$dir" | tr / -).yaml"; \
	done
	scripts/validation-helm.sh kustomize system/monitoring
	kustomize build --enable-helm system/monitoring > .cache/rendered/system-monitoring.yaml
	scripts/validation-helm.sh kustomize system/backup-operator
	kustomize build --enable-helm system/backup-operator > .cache/rendered/system-backup-operator.yaml
	helm lint system/backups
	helm template backups system/backups --namespace monitoring > .cache/rendered/system-backups.yaml
	scripts/validation-helm.sh dependencies system/logging
	helm lint system/logging
	helm template logging system/logging --namespace monitoring > .cache/rendered/system-logging.yaml
	@# The bootstrap playbook installs ArgoCD. Its rendering stays outside
	@# .cache/rendered, which the Kubernetes schema and lint checks read.
	yq -e '.[0].tasks[] | .["kubernetes.core.helm"] | select(.values != null) | .values' \
		system/bootstrap.yaml > .cache/argocd-values.yaml
	@chart="$$(scripts/validation-helm.sh argocd)" && \
		helm template "$$(yq '.[0].vars.argocd_release' system/bootstrap.yaml)" "$$chart" \
			--namespace "$$(yq '.[0].vars.argocd_namespace' system/bootstrap.yaml)" \
			--values .cache/argocd-values.yaml > .cache/argocd.yaml

HELM_WRAPPERS := system/cert-manager:cert-manager system/cilium:kube-system \
	system/envoy-gateway:envoy-gateway-system system/envoy-gateway-crds:argocd \
	system/metallb:metallb-system system/home-assistant-reloader:home-assistant \
	system/n8n-reloader:n8n system/sealed-secrets:sealed-secrets system/vault:vault

validate-helm: validate-kustomize
	scripts/validation-helm.sh dependencies $(foreach wrapper,$(HELM_WRAPPERS),$(word 1,$(subst :, ,$(wrapper))))
	@set -e; for spec in $(HELM_WRAPPERS); do \
		dir="$${spec%%:*}"; namespace="$${spec##*:}"; \
		helm lint "$$dir"; \
		helm_args=(); if [ "$$dir" = system/vault ]; then helm_args+=(--skip-tests); fi; \
		helm template validation "$$dir" --namespace "$$namespace" "$${helm_args[@]}" \
			> ".cache/rendered/helm-$$(basename "$$dir").yaml"; \
	done

validate-gateway-api: validate-kustomize
	@rm -rf .cache/gateway-api-schemas && mkdir -p .cache/gateway-api-schemas
	yq -o=json --split-exp '".cache/gateway-api-schemas/" + .title' \
		'.spec as $$crd | .spec.versions[] | select(.served) | .name as $$version | .schema.openAPIV3Schema | .title = ($$crd.names.singular + "_" + $$version) | (.. | select(has("properties"))).additionalProperties |= (. // false)' \
		.cache/rendered/system-gateway-api-crds.yaml
	yq 'select(.apiVersion | test("^gateway[.]networking[.]k8s[.]io/"))' \
		.cache/rendered/*.yaml > .cache/gateway-api-resources.yaml
	kubeconform -strict -summary \
		-schema-location '.cache/gateway-api-schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
		.cache/gateway-api-resources.yaml

validate-cert-manager: validate-helm
	@rm -rf .cache/cert-manager-schemas && mkdir -p .cache/cert-manager-schemas
	yq -o=json --split-exp '".cache/cert-manager-schemas/" + .title' \
		'select(.kind == "CustomResourceDefinition") | .spec as $$crd | .spec.versions[] | select(.served) | .name as $$version | .schema.openAPIV3Schema | .title = ($$crd.names.singular + "_" + $$version) | (.. | select(has("properties"))).additionalProperties |= (. // false)' \
		.cache/rendered/helm-cert-manager.yaml
	yq 'select(.apiVersion | test("^(acme[.])?cert-manager[.]io/"))' \
		.cache/rendered/*.yaml > .cache/cert-manager-resources.yaml
	kubeconform -strict -summary \
		-schema-location '.cache/cert-manager-schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
		.cache/cert-manager-resources.yaml

validate-metallb: validate-kustomize
	@rm -rf .cache/metallb-schemas && mkdir -p .cache/metallb-schemas
	yq -o=json --split-exp '".cache/metallb-schemas/" + .title' \
		'.spec as $$crd | .spec.versions[] | select(.served) | .name as $$version | .schema.openAPIV3Schema | .title = ($$crd.names.singular + "_" + $$version) | (.. | select(has("properties"))).additionalProperties |= (. // false)' \
		.cache/rendered/system-metallb-crds.yaml
	yq 'select(.apiVersion | test("^metallb[.]io/"))' \
		.cache/rendered/*.yaml > .cache/metallb-resources.yaml
	kubeconform -strict -summary \
		-schema-location '.cache/metallb-schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
		.cache/metallb-resources.yaml

validate-envoy-gateway: validate-helm
	@rm -rf .cache/envoy-gateway-schemas && mkdir -p .cache/envoy-gateway-schemas
	yq -o=json --split-exp '".cache/envoy-gateway-schemas/" + .title' \
		'select(.kind == "CustomResourceDefinition") | .spec as $$crd | .spec.versions[] | select(.served) | .name as $$version | .schema.openAPIV3Schema | .title = ($$crd.names.singular + "_" + $$version) | (.. | select(has("properties"))).additionalProperties |= (. // false)' \
		.cache/rendered/helm-envoy-gateway-crds.yaml
	yq 'select(.apiVersion | test("^gateway[.]envoyproxy[.]io/"))' \
		.cache/rendered/*.yaml > .cache/envoy-gateway-resources.yaml
	kubeconform -strict -summary \
		-schema-location '.cache/envoy-gateway-schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' \
		.cache/envoy-gateway-resources.yaml

validate-backups: validate-kustomize
	@rm -rf .cache/backup-schemas && mkdir -p .cache/backup-schemas
	helm show crds "system/backup-operator/charts/k8up-$$(yq '.helmCharts[] | select(.name == "k8up") | .version' system/backup-operator/kustomization.yaml)/k8up" > .cache/backup-crds.yaml
	yq -o=json --split-exp '".cache/backup-schemas/" + .title' \
		'select(.kind == "CustomResourceDefinition") | .spec as $$crd | .spec.versions[] | select(.served) | .name as $$version | .schema.openAPIV3Schema | .title = ($$crd.names.singular + "_" + $$version) | (.. | select(has("properties"))).additionalProperties |= (. // false)' \
		.cache/backup-crds.yaml
	yq 'select(.apiVersion == "k8up.io/v1")' .cache/rendered/system-backups.yaml > .cache/backup-resources.yaml
	kubeconform -strict -summary \
		-schema-location '.cache/backup-schemas/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json' .cache/backup-resources.yaml

validate-kubernetes: validate-kustomize validate-gateway-api validate-cert-manager validate-metallb validate-envoy-gateway validate-backups
	schemas="$$(scripts/validation-downloads.sh schemas)" && \
		kubeconform -strict -summary -ignore-missing-schemas \
			-schema-location "$$schemas/{{.ResourceKind}}{{.KindSuffix}}.json" \
			.cache/rendered/*.yaml
	kube-linter lint --config .kube-linter.yaml \
		--ignore-paths '.cache/rendered/helm-cilium.yaml' \
		--ignore-paths '.cache/rendered/helm-metallb.yaml' \
		.cache/rendered/*.yaml
	yq '.checks.include -= ["drop-net-raw-capability", "env-var-secret"]' \
		.kube-linter.yaml > .cache/metallb-kube-linter.yaml
	kube-linter lint --config .cache/metallb-kube-linter.yaml .cache/rendered/helm-metallb.yaml
	find .cache/rendered -type f -name '*.yaml' \
		-not -name 'helm-cilium.yaml' -not -name 'helm-metallb.yaml' -print0 | \
		xargs -0 kube-linter lint --do-not-auto-add-defaults \
			--include wildcard-in-rules

image-inventory: validate-kustomize validate-helm
	@rm -rf .cache/image-scan && mkdir -p .cache/image-scan
	@set -euo pipefail; { \
		yq -N -r '.. | select(tag == "!!map") | select(has("image")) | .image | select(tag == "!!str" and . != "")' \
			.cache/rendered/*.yaml .cache/argocd.yaml; \
		yq -N -r '.. | select(tag == "!!map") | select(has("args")) | .args[] | select(test("^--prometheus-config-reloader=")) | split("=")[1]' \
			.cache/rendered/system-monitoring.yaml; \
		yq -N -r 'select(.kind == "ConfigMap") | .data."helperPod.yaml" | select(. != null) | from_yaml | .. | select(tag == "!!map") | select(has("image")) | .image | select(tag == "!!str" and . != "")' \
			.cache/rendered/system-local-path-provisioner.yaml; \
	} | LC_ALL=C sort -u > .cache/image-scan/images.txt
	@test -s .cache/image-scan/images.txt
	@cat .cache/image-scan/images.txt

# Findings do not fail `trivy image`; a failure means the image was not scanned.
scan-images: image-inventory
	@set -eu; mkdir -p .cache/image-scan/reports; failed=0; index=0; \
	scan() { \
		trivy image --config .trivy-images.yaml --ignorefile .trivyignore-images.yaml \
			--image-src remote --platform linux/amd64 --scanners vuln \
			--ignore-unfixed --severity HIGH,CRITICAL --timeout 10m \
			--format json --output "$$report.json" "$$image"; \
	}; \
	scan_with_retries() { \
		for delay in $(IMAGE_SCAN_RETRY_DELAYS); do \
			if scan; then return 0; fi; \
			if [[ $$SECONDS -ge $(IMAGE_SCAN_RETRY_WINDOW) ]]; then return 1; fi; \
			printf 'Retrying in %ss: %s\n' "$$delay" "$$image" >&2; \
			sleep "$$delay"; \
		done; \
		scan; \
	}; \
	while IFS= read -r image; do \
		index=$$((index + 1)); report=".cache/image-scan/reports/$$index"; \
		printf '\nScanning %s\n' "$$image"; \
		if scan_with_retries; then \
			if ! trivy convert --format table --output "$$report.txt" "$$report.json"; then failed=1; fi; \
			if ! trivy convert --format table --severity CRITICAL --exit-code 1 "$$report.json"; then failed=1; fi; \
		else \
			printf 'Scan failed: %s\n' "$$image" >&2; failed=1; \
		fi; \
	done < .cache/image-scan/images.txt; \
	exit "$$failed"

validate-security:
	trivy config --exit-code 1 --severity HIGH,CRITICAL \
		--ignorefile .trivyignore.yaml \
		--skip-dirs .git --skip-dirs .terraform --skip-dirs .cache --skip-dirs .venv \
		--skip-dirs .secrets --skip-dirs .backups --skip-dirs thoughts \
		--skip-dirs '**/charts' .
	trivy config --exit-code 1 --severity HIGH,CRITICAL \
		--ignorefile .trivyignore.yaml .cache/rendered
	@rm -rf .cache/gitleaks-tree && mkdir -p .cache/gitleaks-tree
	@git ls-files --cached --others --exclude-standard -z | \
		while IFS= read -r -d '' file; do \
			[[ -f "$$file" ]] && printf '%s\0' "$$file"; \
		done | \
		tar --null -T - -cf - | tar -xf - -C .cache/gitleaks-tree
	cd .cache/gitleaks-tree && \
		gitleaks dir --config "$(CURDIR)/.gitleaks.toml" --redact --verbose .
	gitleaks git --config .gitleaks.toml --redact --verbose --log-opts="--all"
