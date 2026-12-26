# Tests

Tests use Python's `unittest` and native tools such as Helm, kubeconform, restic
and Docker. They check rendered configuration and exercise isolated application
startup, backup and restore behavior. No production credentials are required.

## Setup and checks

Install the validation tools listed in the [root README](../README.md#local-checks).
uv selects Python from [`.python-version`](../.python-version) and installs the
dependencies pinned by [`uv.lock`](../uv.lock). Run commands from the repository root:

```bash
uv sync --locked
```

The locked dependencies include ansible-core to exercise Houston's backup
playbook against disposable local restic repositories and simulated Talos responses.

| Command | Purpose |
| --- | --- |
| `make validate` | Full repository validation, including all tests |
| `make validate-dependencies` | Scan locked dependencies, including development tools, for vulnerabilities |
| `make validate-workflows` | Python tests with freshly rendered manifests and schemas |
| `make validate-python` | Pyright types, Ruff lint and format checks |
| `make format-python` | Fix imports and formatting |
| `make validate-monitoring` | Native Prometheus rule validation and test fixtures |

Start Docker before running integration tests. Individual Python modules need
the rendered manifests and schemas prepared by `make validate-workflows` or
`make validate`. After preparation, run a focused module:

```bash
uv run --locked python -m unittest tests.networking.test_n8n -v
```

The full suite runs up to three modules concurrently, after rendering completes.
Use `make validate-workflows PYTHON_TEST_JOBS=1` for serial execution.

Tests are grouped under `networking/`, `backups/`, `logging/`, `monitoring/` and
`agents/`; shared fixtures live in each package's `support.py`. `agents/` runs
the Claude Code hooks as Claude Code does and checks that skills, subagents and
OpenSpec are wired together. Terraform's native tests live under
`terraform/unifi/tests/` and `terraform/cloudflare/tests/` and run through
`make validate-terraform-tests`. `heartbeat/` tests the outage alarm's Worker with
Node.js: `make validate-worker`.

## Downloaded CRDs and schemas

`scripts/validation-downloads.sh` downloads the Gateway API and MetalLB CRDs and
the Kubernetes JSON schemas used by kubeconform. A failed download is retried five
times over about two and a half minutes, then validation fails. Stalled downloads
are stopped and retried too, which takes longer. Results are kept in
`.cache/downloads` and reused while their pinned version and content match; CI
caches the directory too. `make validation-downloads` fetches them without validating.

To update the CRDs, change the version in `system/gateway-api-crds/kustomization.yaml`
or `system/metallb-crds/kustomization.yaml`; the next run downloads it.

kubeconform skips kinds that have no schema, so update the schemas before
upgrading Kubernetes or using a newer API. Set `SCHEMAS_COMMIT` in the script to
the current upstream commit:

```bash
git ls-remote https://github.com/yannh/kubernetes-json-schema refs/heads/master
```

## Helm charts and Terraform providers

Validation reuses charts in `.cache/helm` while their pinned inputs and content
checksums match. CI also restores locked Terraform provider packages into a
local mirror. Terraform checks them against each root's `.terraform.lock.hcl`
and retries from its configured sources if the mirror is missing or unusable.

## VS Code

Install the workspace's recommended Python, Pylance and Ruff extensions, then
select `.venv` with **Python: Select Interpreter**. Python files format on save;
the Testing panel uses unittest. Prepare rendered fixtures before using that panel.

Pyright and Pylance share the type-checking configuration in
[`pyproject.toml`](../pyproject.toml), including errors for unknown member types.
