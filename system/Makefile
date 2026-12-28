NAMESPACE := argocd
RELEASE := argocd
# Never the current context: it may point to a local test cluster.
KUBE_CONTEXT ?= homelab-prod
KUBECTL := kubectl --context $(KUBE_CONTEXT)
HELM := helm --kube-context $(KUBE_CONTEXT)

.PHONY: all install-ansible install-deps bootstrap bootstrap-cilium \
	clean force-clean setup-from-scratch

all: bootstrap

setup-from-scratch: install-ansible install-deps bootstrap-cilium bootstrap

install-ansible:
	pip3 install ansible kubernetes

install-deps:
	ansible-galaxy collection install -r requirements.yml --force

bootstrap: install-deps
	ansible-playbook bootstrap.yaml -v -e kube_context=$(KUBE_CONTEXT)

bootstrap-cilium:
	helm dependency build cilium
	$(HELM) upgrade --install cilium cilium \
		--namespace kube-system --create-namespace --wait --timeout 15m

clean:
	@echo "This will delete all ArgoCD resources from $(KUBE_CONTEXT)."
	@read -p "Type 'yes' to continue: " confirm && [ "$$confirm" = "yes" ]
	$(MAKE) force-clean

force-clean:
	$(KUBECTL) delete applications --all -n $(NAMESPACE) || true
	$(KUBECTL) delete applications --all -n default || true
	$(KUBECTL) delete applicationsets --all -n $(NAMESPACE) || true
	$(HELM) uninstall $(RELEASE) -n $(NAMESPACE) || true
	$(KUBECTL) delete crd applications.argoproj.io appprojects.argoproj.io applicationsets.argoproj.io || true
	$(KUBECTL) delete configmap argocd-cm -n $(NAMESPACE) || true
	$(KUBECTL) delete secret argocd-initial-admin-secret -n $(NAMESPACE) || true
	$(KUBECTL) delete namespace $(NAMESPACE) || true
