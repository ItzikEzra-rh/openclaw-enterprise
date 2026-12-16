# Automate preparation for OCC-managed Namespaces

Enable this add-on on an OpenShift development cluster to prepare every backing
namespace that OCC creates and manages. It checks once per minute and applies
the four [tenant RoleBindings](../../agents/dedicated-namespaces.md#prepare-the-backing-namespace)
and sets the label required by the private Gateway's HTTPS listener.

## Enable the reconciler

Use `oc` with a cluster administrator account, `jq`, Python 3, and an OCC CLI
session that can list all Namespaces in the same installation. The cluster needs the
`admissionregistration.k8s.io/v1` ValidatingAdmissionPolicy API, the `oce` Helm
release in `openclaw-system`, and [private Agent routing](../README.md#enable-private-agent-routing).

From the repository root, install the admission policies and check that
Kubernetes refuses an attempt to set a reserved Namespace ID. Then compare
existing backing namespaces with the OCC inventory. If the check reports an
unmatched backing namespace, investigate its ownership before you enable the
add-on.

```bash
(
  set -euo pipefail
  oc config current-context
  addon=deploy/rhoai/manifests/openshift/tenant-reconciler
  inventory=$(mktemp -d)
  trap 'rm -f "$inventory/kubernetes.json" "$inventory/occ.json"; rmdir "$inventory"' EXIT

  oc apply --dry-run=server -k "$addon"
  oc delete clusterrolebinding oce-tenant-reconciler --ignore-not-found
  oc apply -f "$addon/admission.yaml"
  probe=$(oc create namespace oce-000000000000000 --dry-run=client -o json |
    jq '.metadata.annotations["openclaw.dev/namespace-id"] = "ns_00000000-0000-4000-8000-000000000000"')
  if output=$(printf '%s\n' "$probe" | oc create --dry-run=server -f - 2>&1); then
    printf '%s\n' 'Namespace marker admission is not active yet. Run these steps again.' >&2
    exit 1
  fi
  printf '%s\n' "$output" | grep -F "ValidatingAdmissionPolicy 'oce-tenant-reconciler'"

  oc get namespaces -o json > "$inventory/kubernetes.json"
  deploy/rhoai/bin/occ namespace list -o json > "$inventory/occ.json"
  python3 "$addon/reconcile.py" --verify-existing "$inventory/kubernetes.json" "$inventory/occ.json"
  oc apply -k "$addon"
)
```

The same steps update an existing installation of the add-on. They remove the
CronJob's cluster-wide grant until verification succeeds.

The worker already writes the Namespace ID as the `openclaw.dev/namespace`
label and the `openclaw.dev/namespace-id` annotation. The admission policy
protects those markers on managed backing namespaces and restricts the
reconciler to the routing label and the four standard bindings. The job checks
that the IDs agree and that the backing namespace name matches the one OCC
derives from the ID. The workload runs as a dedicated ServiceAccount in
`openclaw-system`. OCC grants still control human access.

## Check preparation

Create a managed Namespace with a name such as `alex-claw` in OCC. After the
next run, check that its status becomes **Ready**. To run a check immediately
and view its logs, use these commands.

```bash
job=oce-tenant-reconciler-$(date +%s)
oc -n openclaw-system create job "$job" --from=cronjob/oce-tenant-reconciler
oc -n openclaw-system wait --for=condition=complete "job/$job" --timeout=120s
oc -n openclaw-system logs "job/$job"
```

If a Namespace stays **Provisioning**, check the Job logs and verify that the
backing namespace's `openclaw.dev/namespace-id` annotation and
`openclaw.dev/namespace` label both match the OCC Namespace ID. Use
[manual preparation](../../agents/dedicated-namespaces.md#prepare-the-backing-namespace)
for Namespaces backed by an existing OpenShift namespace selected during
creation.

## Disable the reconciler

Suspend the CronJob to pause automatic runs. To remove the add-on, delete its
ClusterRoleBinding first, then delete the manifests. The tenant RoleBindings
and labels already applied to the backing namespaces remain in place.

```bash
oc -n openclaw-system patch cronjob oce-tenant-reconciler --type=merge -p '{"spec":{"suspend":true}}'
oc delete clusterrolebinding oce-tenant-reconciler
oc delete --ignore-not-found -k deploy/rhoai/manifests/openshift/tenant-reconciler
```
