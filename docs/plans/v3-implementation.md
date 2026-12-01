# v3 implementation plan and dependency audit

Baseline: 8e7955e. Branch: feat/libvirt-native-management.

| Consumer | Current dependency | Target |
|---|---|---|
| normalize_definition, validate, create, clone | full template and env overrides | full template input only; separate policy validation |
| save_state, load_state, check_create_state | effective definition and v1 record | provisioning + UUID-bound state v2 |
| cmd_reinstall | full YAML, undefine and virt-install | preserve persistent domain; use actual system disk size |
| cmd_clone | source YAML user/OS hints | source provisioning and libosinfo |
| cmd_delete, checked_domain_disk | owned path, definition path | UUID and owned resources |
| maintenance_target, maintenance changes, reset-password | saved YAML identity and cloud_init | provisioning + verified primary NIC/domain |
| check_local_ip_conflicts | DEF_DIR scan | mixed inventory, XML attachment + policy IP |
| tools/kvm-vm-ip | effective YAML, shared lifecycle lock, seed | provisioning + XML primary NIC |
| tools/kvm-vm-nat-ip, kvm-vm-forward | effective YAML IP mode/address | policy reader and libvirt network |
| tools/kvm-vm-check --drift | effective YAML vs XML | identity/ownership, live vs persistent, IP/seed |
| capture_snapshot_artifacts, reinstate_snapshot_artifacts | effective.yaml, state.json, cloud | versioned recovery record; legacy adapter |
| tests/*backup*, restore_recovery_point, recovery_checks | saved definition and manifest | v2/v3 recovery compatibility |
| list/status/monitor/exporter/identity | libvirt and managed state | verify stable UUID and monitoring history |
| install.sh, templates, docs | legacy paths | separate provisioning directory, explicit migration |

All normalized vm fields are libvirt or operation-time (start); os_variant is
an install hint, retained separately if explicitly configured. storage.image
is policy; disk_gib is storage; bus/cache/discard are native XML. network
mode/bridge/parent/libvirt_network/model/mac are native XML, ipv4/ipv6 are
policy. Every cloud_init field is policy. Definition source and image/clone
provenance are state. Primary NIC binding is identity, not configuration.

## Batches

0: ADR, inventory and baseline. 1: schema and native read-only identity helpers.
2: staged migration and create record projection; activation deferred until
all consumers are ready (ADR 0008). 3–4: native reinstall and lifecycle.
5–6: companion tools and drift. 7–8: recovery adapters, cutover/native create,
full offline suite and docs. 9: real KVM acceptance and release tag.

Each independent change is committed. No release tag until real-host acceptance.
