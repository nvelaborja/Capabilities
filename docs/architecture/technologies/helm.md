# Helm

## What it is

Helm is Kubernetes' package manager. A *chart* is a package of Kubernetes manifests written as templates, plus a file of default settings (`values.yaml`). Installing a chart with your own values renders the templates into real manifests and applies them as one *release*, which Helm can then upgrade, roll back or uninstall as a unit. Most projects publish an official chart, so you configure software instead of writing its manifests.

## How it works

**Charts.** A chart is a folder:

- `Chart.yaml` holds its name and version, plus `appVersion`, the version of the software it installs.
- `values.yaml` holds every setting, with its default.
- `templates/` holds Go templates that read the values, such as `{{ .Values.service.port }}`.

The chart's version and the software's version are separate: Polaris's chart 1.9.1 runs Polaris 1.9.0 by default.

**Repositories.** A chart repository is a web server with an `index.yaml` that lists every chart and version. `helm repo add <name> <url>` remembers it, and `<name>/<chart>` then names a chart. Charts can also live in OCI registries, beside images.

**Values.** You override defaults with `--values my.yaml` (or `-f`), or `--set key=value`. Read the chart's `values.yaml` to see what can be set; anything not set keeps its default. A good values file sets only what differs, with comments saying why.

**Releases.** `helm upgrade --install <release> <chart> --version <v> -n <namespace> -f values.yaml` installs the chart if the release doesn't exist and upgrades it if it does. Helm records each revision in a Secret in the namespace, so `helm history` and `helm rollback` work. With `--wait`, it returns only when the release's pods are ready.

**Rendering without installing.** `helm template <release> <chart> -f values.yaml` prints the manifests the chart would apply. It's the way to see what a value changes before trusting it.

**What Helm doesn't do.** It doesn't keep watching: if someone edits an object by hand, Helm notices only at the next upgrade. Tools like Argo CD add that continuous reconciliation on top.

## How we use it

Every service in the local cluster that has an official chart is installed from it ([ADR 0057](../../adr/0057-run-the-platform-locally-on-kind-with-helm.md)), with the chart's version pinned in `deploy/k8s/cluster.sh` and our values in `deploy/k8s/values/<release>.yaml`.

| Release | Chart (version) | Namespace | What our values set |
|---|---|---|---|
| `cloudnative-pg` | `cnpg/cloudnative-pg` (0.29.2) | `cnpg-system` | requests and limits |
| `seaweedfs` | `seaweedfs/seaweedfs` (4.56.0) | `lakehouse` | volumes as PersistentVolumeClaims; the filer's S3, with identities from a Secret |
| `polaris` | `polaris/polaris` (1.9.1) | `lakehouse` | Postgres through a Secret; the realm `capabilities`; S3 storage only; a NodePort; its S3 key as `AWS_*` variables |

`cluster.sh up` runs `helm upgrade --install … --wait` for each, in order: the operator, Postgres, SeaweedFS, then Polaris after its bootstrap Job.

We write our own manifests only where no chart fits (`deploy/k8s/manifests/`): the Postgres `Cluster` (a CloudNativePG resource), a Service naming SeaweedFS's S3 `seaweedfs`, Polaris's bootstrap Job, and Spark Connect.

## Where it lives

| What | Where |
|---|---|
| Chart versions and install order | `deploy/k8s/cluster.sh` (`CHARTS`, `install_chart`) |
| Our values | `deploy/k8s/values/` |

```bash
helm --kube-context kind-capabilities list -A                          # every release
helm --kube-context kind-capabilities -n lakehouse history polaris      # its revisions
helm --kube-context kind-capabilities -n lakehouse get values polaris   # the values it was installed with
helm template polaris polaris/polaris --version 1.9.1 -f deploy/k8s/values/polaris.yaml   # what it would apply
helm show values polaris/polaris --version 1.9.1                        # every setting and its default
```

## Things to know

- **Pin the chart's version.** Without `--version`, Helm takes the newest, and a chart's new defaults can change what runs.
- **Read the chart's defaults before trusting them.**
  - Polaris's chart adds a LoadBalancer Service and a Prometheus ServiceMonitor by default. Our values turn both off: kind has no load balancer, and there is no Prometheus yet.
  - Polaris's `storage.secret` sets `polaris.storage.aws.*`, which Polaris's writes didn't use. We pass `AWS_*` variables instead.
- **Secrets aren't in our values.** The values name Secrets that `cluster.sh` creates, so the files in git hold no keys.
- **Helm 4** is what Homebrew installs now. Its commands are those of Helm 3.

## Further reading

1. [Helm's quickstart](https://helm.sh/docs/intro/quickstart/) and [using Helm](https://helm.sh/docs/intro/using_helm/).
2. [Charts](https://helm.sh/docs/topics/charts/): what a chart contains.
3. [Values files](https://helm.sh/docs/chart_template_guide/values_files/).
4. The charts we use: [Polaris](https://polaris.apache.org/releases/1.9.0/helm-chart/production/), [SeaweedFS](https://github.com/seaweedfs/seaweedfs/tree/master/k8s/charts/seaweedfs), [CloudNativePG](https://github.com/cloudnative-pg/charts).
