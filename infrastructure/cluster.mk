# Cluster targets of the root Makefile (issues #37-#42): `make up` is the blueprint of the whole
# project, brief §7 "Hinweis Makefile": start the cluster, create the namespace, roll out the
# ingress, load the images, apply the manifests, wait until everything is healthy, print "Ready".
#
# Every target is idempotent: `make up` twice changes nothing the second time. All kubectl calls use
# the context of this cluster (kind-doctorholiday), so another cluster on this machine is never
# touched. Included by the Makefile in the repository root.

include infrastructure/kind/versions.env

CLUSTER := doctorholiday
CTX := kind-$(CLUSTER)
NS := doctorholiday
KUBECTL := kubectl --context $(CTX)
KUBECTL_NS := $(KUBECTL) --namespace $(NS)
APP_URL := https://doctorholiday.localhost
# Local build tags of the images made by `make images` (loaded into the cluster, never pulled), so
# they are not pinned by digest like a registry reference; the pipeline sets digests in #43.
BACKEND_LOCAL_REF := ghcr.io/jankrus/doctorholiday-backend:dev
FRONTEND_LOCAL_REF := ghcr.io/jankrus/doctorholiday-frontend:dev
# local = build the images from this checkout and load them into the cluster (`make up`).
# registry = use the signed images that the pipeline pushed to GHCR, by digest from
# reports/images/<component>/image-ref.txt (the deploy job of the pipeline, #43): they are verified
# with cosign first and the cluster pulls them itself. Set GHCR_USER and GHCR_TOKEN to give the
# cluster a pull secret (needed as soon as the packages are private).
# archive = load the signed image archives of the submission package (#186): ARCHIVE_DIR is the
# Image folder of the unzipped package. Needs no registry and no build; the signature is not
# checked there (scripts/k8s-load-package-images.sh says what is).
IMAGE_SOURCE ?= local
# No provenance attestation in the local image: `kind load` cannot import an image index that carries
# one. Docker versions without BuildKit do not know the flag at all, so it is only passed if it exists.
BUILD_FLAGS := $(shell docker build --help 2> /dev/null | grep -q -e --provenance && echo --provenance=false)

ifeq ($(IMAGE_SOURCE),registry)
IMAGES_TARGET := registry-images
K8S_DIR := .cache/k8s-registry
# Signed images by digest: the cluster itself refuses anything else in the namespace (#45).
ADMISSION_TARGET := admission
else ifeq ($(IMAGE_SOURCE),archive)
IMAGES_TARGET := archive-images
K8S_DIR := infrastructure/k8s
# The images of the package are loaded by tag and have no registry digest, so Kyverno could not
# verify them: the signature check is not installed (#186, #45). Run `make down` first if an
# earlier `IMAGE_SOURCE=registry` cluster has it.
ADMISSION_TARGET :=
else
IMAGES_TARGET := images
K8S_DIR := infrastructure/k8s
# The local build (tag `dev`) is not signed, so the signature check is not installed (#45).
ADMISSION_TARGET :=
endif

# The targets of `up` must run in this order.
.NOTPARALLEL:

up: check-tools cluster cni namespace ingress secrets db-config $(IMAGES_TARGET) $(ADMISSION_TARGET) deploy wait ## Create the kind cluster and deploy the app; prints Ready (#42)
	@echo
	@echo "Ready"
	@echo "  $(APP_URL)  (self-signed certificate: accept the browser warning or use curl -k)"
	@echo "  The first login becomes the admin: run make demo now (demo accounts, #180), or register"
	@echo "  and log in yourself right away (README, #15)."

down: ## Delete the kind cluster and everything in it (#42)
	@if kind get clusters 2> /dev/null | grep -qx $(CLUSTER); then kind delete cluster --name $(CLUSTER); else echo "cluster $(CLUSTER) does not exist"; fi

check-tools: ## Check that the tools for `make up` are installed (#42)
	@missing=0; \
	for tool in docker kind kubectl openssl curl; do \
		if ! command -v $$tool > /dev/null 2>&1; then echo "missing tool: $$tool"; missing=1; fi; \
	done; \
	[ $$missing -eq 0 ] || { echo "Install the missing tools, see infrastructure/k8s/README.md."; exit 1; }
	@docker info > /dev/null 2>&1 || { echo "Docker is installed but its daemon is not running."; exit 1; }
	@echo "kind $$(kind version -q 2> /dev/null || kind version | head -1) (pinned: $(KIND_VERSION))"
	@echo "kubectl $$(kubectl version --client -o json 2> /dev/null | sed -n 's/.*"gitVersion": "\(.*\)".*/\1/p' | head -1)"
	@if ! { command -v python3 > /dev/null 2>&1 && python3 -c 'pass' > /dev/null 2>&1; } && ! { command -v python > /dev/null 2>&1 && python -c 'pass' > /dev/null 2>&1; }; then echo "note: python3 not found; 'make smoke' needs it ('make up' does not)"; fi

cluster: ## Create the kind cluster if it does not exist (#40)
	@if kind get clusters 2> /dev/null | grep -qx $(CLUSTER); then \
		echo "cluster $(CLUSTER) already exists"; \
	else \
		kind create cluster --config infrastructure/kind/kind-config.yaml; \
	fi

cni: ## Install Calico, which enforces NetworkPolicies (kindnet does not) (#41)
	scripts/k8s-apply-pinned.sh $(CTX) "$(CALICO_URL)" "$(CALICO_SHA256)"
	$(KUBECTL) --namespace kube-system rollout status daemonset/calico-node --timeout=300s
	$(KUBECTL) wait --for=condition=Ready nodes --all --timeout=300s

# Needs the namespace: Traefik's Role and RoleBinding live there (it may only read that namespace).
ingress: namespace ## Install the ingress controller Traefik and wait for it (#40)
	scripts/k8s-apply-pinned.sh $(CTX) "$(TRAEFIK_CRDS_URL)" "$(TRAEFIK_CRDS_SHA256)" server-side
	$(KUBECTL) wait --for=condition=Established crd/middlewares.traefik.io --timeout=120s
	$(KUBECTL) apply --filename infrastructure/kind/traefik.yaml
	$(KUBECTL) --namespace traefik rollout status deployment/traefik --timeout=300s

namespace: ## Create the namespace with Pod Security `restricted` (#37)
	$(KUBECTL) apply --filename infrastructure/k8s/namespace.yaml

secrets: namespace ## Generate the secrets at deploy time, never overwriting existing ones (#30)
	scripts/k8s-secrets.sh $(CTX) $(NS)

# The init script and the migrations are ConfigMaps made from the files in the repository, the
# only copy of them (Kustomize cannot read files outside infrastructure/k8s).
db-config: namespace ## ConfigMaps for the database init script and the migrations (#39)
	$(KUBECTL_NS) create configmap postgres-init --from-file=infrastructure/postgres/init/00-roles.sh --dry-run=client --output=yaml | $(KUBECTL_NS) apply --filename -
	$(KUBECTL_NS) create configmap db-migrate-script --from-file=infrastructure/postgres/migrate.sh --dry-run=client --output=yaml | $(KUBECTL_NS) apply --filename -
	$(KUBECTL_NS) create configmap db-migrations --from-file=backend/migrations --dry-run=client --output=yaml | $(KUBECTL_NS) apply --filename -
	$(KUBECTL_NS) label configmap postgres-init db-migrate-script db-migrations app.kubernetes.io/part-of=doctorholiday --overwrite

images: ## Build the images and load them into the cluster (#28, #42)
	docker build $(BUILD_FLAGS) --tag $(BACKEND_LOCAL_REF) --build-arg VERSION=$$(tr -d '[:space:]' < VERSION.txt) --build-arg REVISION=$$(git rev-parse HEAD 2> /dev/null || echo no-git) backend
	docker build $(BUILD_FLAGS) --tag $(FRONTEND_LOCAL_REF) --build-arg VERSION=$$(tr -d '[:space:]' < VERSION.txt) --build-arg REVISION=$$(git rev-parse HEAD 2> /dev/null || echo no-git) frontend
	@mkdir -p .cache
	docker save --output .cache/images.tar $(BACKEND_LOCAL_REF) $(FRONTEND_LOCAL_REF)
	kind load image-archive .cache/images.tar --name $(CLUSTER)

# The signed images of the pipeline from the submission package instead of a build (#186). They are
# checked against the files of the package, tagged like the local images and loaded the same way.
archive-images: ## Load the image archives of the submission package into the cluster: ARCHIVE_DIR=<package>/Image (#186)
	@test -n "$(ARCHIVE_DIR)" || { echo "IMAGE_SOURCE=archive needs ARCHIVE_DIR=<unzipped package>/Image"; exit 1; }
	scripts/k8s-load-package-images.sh "$(ARCHIVE_DIR)" $(BACKEND_LOCAL_REF) $(FRONTEND_LOCAL_REF)
	@mkdir -p .cache
	docker save --output .cache/images.tar $(BACKEND_LOCAL_REF) $(FRONTEND_LOCAL_REF)
	kind load image-archive .cache/images.tar --name $(CLUSTER)
	scripts/k8s-check-loaded-images.sh $(CLUSTER) $(BACKEND_LOCAL_REF) $(FRONTEND_LOCAL_REF)

# Defence in depth: the pipeline verified the signature in the quality gate; it is checked again
# right before the images are used. A failed check stops here, before anything is applied.
registry-images: namespace ## Verify the signed images of reports/images and prepare the manifests with their digests (#43)
	scripts/verify-image.sh backend
	scripts/verify-image.sh frontend
	@if [ -n "$${GHCR_TOKEN:-}" ]; then \
		scripts/k8s-pull-secret.sh $(CTX) $(NS) && PULL_SECRET=ghcr-pull scripts/k8s-registry-overlay.sh; \
	else \
		scripts/k8s-registry-overlay.sh; \
	fi

# Installed before `deploy`, so not even the first pod of the release starts unchecked.
admission: namespace ## Install Kyverno and the policies: only signed images run in the namespace (IMAGE_SOURCE=registry, #45)
	scripts/k8s-admission.sh $(CTX)

# A finished Job cannot be changed, so it is deleted first; migrate.sh applies each migration once.
deploy: ## Apply the manifests and run the database migrations (#37-#41)
	$(KUBECTL_NS) delete job db-migrate --ignore-not-found
	$(KUBECTL) apply --kustomize $(K8S_DIR)
	$(KUBECTL_NS) wait --for=condition=complete job/db-migrate --timeout=300s

wait: ## Wait until database, backend and frontend are Ready and the app answers (#42)
	$(KUBECTL_NS) rollout status statefulset/postgres --timeout=300s
	$(KUBECTL_NS) rollout status deployment/backend --timeout=300s
	$(KUBECTL_NS) rollout status deployment/frontend --timeout=300s
	$(KUBECTL_NS) wait --for=condition=Ready pod --selector='app.kubernetes.io/name in (postgres,backend,frontend)' --timeout=300s
	@for i in $$(seq 1 30); do \
		if curl --silent --insecure --fail --output /dev/null --max-time 5 $(APP_URL)/; then echo "$(APP_URL) answers"; exit 0; fi; \
		sleep 2; \
	done; \
	echo "$(APP_URL) did not answer in time"; exit 1

status: ## Show the state of the deployment (#42)
	$(KUBECTL_NS) get pods,statefulsets,services,ingress,networkpolicies,persistentvolumeclaims,jobs

logs: ## Show the recent logs of all application containers (#42)
	$(KUBECTL_NS) logs --selector=app.kubernetes.io/part-of=doctorholiday --all-containers --prefix --tail=50 --ignore-errors

smoke: ## Smoke test of the running app through the ingress (#43); it books an appointment (#180)
	scripts/smoke-test.sh $(APP_URL)

demo: ## Demo accounts on a fresh cluster, only through the API: admin, doctor with working hours, patient (#180)
	scripts/demo-setup.sh $(APP_URL)

verify: ## Prove that the NetworkPolicies are enforced (#41)
	scripts/test-netpol.sh $(CTX) $(NS)

verify-admission: ## Prove that unsigned and foreign images are refused, signed ones admitted (#45)
	scripts/test-admission.sh $(CTX) $(NS)
