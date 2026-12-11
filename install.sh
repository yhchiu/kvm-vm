#!/bin/sh
set -eu

PREFIX="${PREFIX:-/usr/local}"
DEST="${DEST:-$PREFIX/sbin/kvm-vm}"
SOURCE_DIR="$(dirname "$0")"

if [ "$(id -u)" != 0 ]; then
  echo "ERROR: install.sh must run as root" >&2
  exit 1
fi

. "$SOURCE_DIR/tools/host-settings.sh"
load_host_settings "$SOURCE_DIR/tools"
DEF_DIR="${KVM_VM_DEF_DIR:-/etc/kvm-vm/definitions}"
PROVISIONING_DIR="${KVM_VM_PROVISIONING_DIR:-/etc/kvm-vm/provisioning}"
FORWARD_DIR="${KVM_VM_FORWARD_DIR:-/etc/kvm-vm/forwards}"
TEMPLATE_DIR="${KVM_VM_TEMPLATE_DIR:-/etc/kvm-vm/templates}"
BUILTIN_TEMPLATE_DIR="${KVM_VM_BUILTIN_TEMPLATE_DIR:-$PREFIX/share/kvm-vm/templates}"
install -Dm0755 "$(dirname "$0")/kvm-vm" "$DEST"
BRIDGE_SRC="$(dirname "$0")/tools/kvm-vm-bridge"
BRIDGE_DEST="${BRIDGE_DEST:-$PREFIX/sbin/kvm-vm-bridge}"
if [ -f "$BRIDGE_SRC" ]; then
  install -Dm0755 "$BRIDGE_SRC" "$BRIDGE_DEST"
fi
CHECK_DEST="${CHECK_DEST:-$PREFIX/sbin/kvm-vm-check}"
install -Dm0755 "$SOURCE_DIR/tools/kvm-vm-check" "$CHECK_DEST"
FORWARD_SRC="$SOURCE_DIR/tools/kvm-vm-forward"
FORWARD_DEST="${FORWARD_DEST:-$PREFIX/sbin/kvm-vm-forward}"
if [ -f "$FORWARD_SRC" ]; then
  install -Dm0755 "$FORWARD_SRC" "$FORWARD_DEST"
fi
NAT_IP_SRC="$SOURCE_DIR/tools/kvm-vm-nat-ip"
NAT_IP_DEST="${NAT_IP_DEST:-$PREFIX/sbin/kvm-vm-nat-ip}"
if [ -f "$NAT_IP_SRC" ]; then
  install -Dm0755 "$NAT_IP_SRC" "$NAT_IP_DEST"
fi
IP_SRC="$SOURCE_DIR/tools/kvm-vm-ip"
IP_DEST="${IP_DEST:-$PREFIX/sbin/kvm-vm-ip}"
if [ -f "$IP_SRC" ]; then
  install -Dm0755 "$IP_SRC" "$IP_DEST"
fi
helper_dir=$(dirname "$DEST")
install -Dm0644 "$SOURCE_DIR/tools/kvm_vm_config.py" "$helper_dir/kvm_vm_config.py"
for command in "$CHECK_DEST" "$BRIDGE_DEST" "$FORWARD_DEST" "$NAT_IP_DEST"; do
  directory=$(dirname "$command")
  if [ "$directory" != "$helper_dir" ]; then
    install -Dm0644 "$SOURCE_DIR/tools/kvm_vm_config.py" "$directory/kvm_vm_config.py"
  fi
done
# Reject untrusted template directories (including existing ancestors) before
# creating or updating vendor files. These paths are used later by a root CLI.
check_template_directory() {
  path=$1
  case "$path" in
    /*) ;;
    *) echo "ERROR: template directory must be absolute: $path" >&2; exit 1 ;;
  esac
  case "$path/" in
    */../*) echo "ERROR: template directory must not contain '..': $path" >&2; exit 1 ;;
  esac
  # Strip trailing slashes so lstat-style shell tests detect directory symlinks.
  while [ "$path" != / ] && [ "${path%/}" != "$path" ]; do path=${path%/}; done
  first=yes
  while :; do
    if [ -L "$path" ]; then
      echo "ERROR: template directory must not be a symbolic link: $path" >&2
      exit 1
    fi
    if [ -e "$path" ]; then
      if [ ! -d "$path" ]; then
        echo "ERROR: not a template directory: $path" >&2; exit 1
      fi
      owner=$(stat -c %u "$path")
      mode=$(stat -c %a "$path")
      if [ "$owner" != 0 ] || { [ "$((0$mode & 022))" -ne 0 ] && { [ "$first" = yes ] || [ "$((0$mode & 01000))" -eq 0 ]; }; }; then
        echo "ERROR: unsafe template directory ownership or permissions: $path" >&2
        exit 1
      fi
    fi
    [ "$path" != / ] || break
    path=$(dirname "$path")
    first=no
  done
}
check_template_directory "$TEMPLATE_DIR"
check_template_directory "$BUILTIN_TEMPLATE_DIR"
check_template_directory "$PROVISIONING_DIR"
check_template_directory "$DEF_DIR"
if [ "$TEMPLATE_DIR" = "$BUILTIN_TEMPLATE_DIR" ] || [ "$DEF_DIR" = "$BUILTIN_TEMPLATE_DIR" ] || [ "$DEF_DIR" = "$TEMPLATE_DIR" ] || [ "$PROVISIONING_DIR" = "$DEF_DIR" ] || [ "$PROVISIONING_DIR" = "$TEMPLATE_DIR" ] || [ "$PROVISIONING_DIR" = "$BUILTIN_TEMPLATE_DIR" ]; then
  echo "ERROR: template, definition and provisioning directories must be distinct" >&2
  exit 1
fi
install -d -m0755 "$DEF_DIR"
if [ ! -d "$PROVISIONING_DIR" ]; then
  install -d -m0700 "$PROVISIONING_DIR"
fi
install -d -m0755 "$FORWARD_DIR"
# Preserve existing local directory metadata and all administrator templates.
if [ ! -d "$TEMPLATE_DIR" ]; then
  install -d -m0755 "$TEMPLATE_DIR"
fi
install -d -m0755 "$BUILTIN_TEMPLATE_DIR"
# Compare physical paths too (including '..' and symlinked ancestors).
local_path=$(cd "$TEMPLATE_DIR" && pwd -P)
builtin_path=$(cd "$BUILTIN_TEMPLATE_DIR" && pwd -P)
definition_path=$(cd "$DEF_DIR" && pwd -P)
provisioning_path=$(cd "$PROVISIONING_DIR" && pwd -P)
if [ "$local_path" = "$builtin_path" ] || [ "$definition_path" = "$builtin_path" ] || [ "$definition_path" = "$local_path" ] || [ "$provisioning_path" = "$definition_path" ] || [ "$provisioning_path" = "$local_path" ] || [ "$provisioning_path" = "$builtin_path" ]; then
  echo "ERROR: template, definition and provisioning directories must be distinct" >&2
  exit 1
fi
for template in "$SOURCE_DIR"/examples/*.yaml; do
  if [ -L "$template" ]; then
    echo "ERROR: template source must not be a symbolic link: $template" >&2
    exit 1
  fi
  [ -f "$template" ] || continue
  target="$BUILTIN_TEMPLATE_DIR/${template##*/}"
  if [ -L "$target" ] || { [ -e "$target" ] && [ ! -f "$target" ]; }; then
    echo "ERROR: template destination must be a regular file: $target" >&2
    exit 1
  fi
  install -T -m0644 "$template" "$target"
done
for directory in "${KVM_VM_STATE_DIR:-/var/lib/kvm-vm/state}" \
                 "${KVM_VM_BASE_DIR:-/var/lib/libvirt/images/base}" \
                 "${KVM_VM_DISK_DIR:-/var/lib/libvirt/images/vm}" \
                 "${KVM_VM_CLOUD_DIR:-/var/lib/libvirt/images/cloud-init}"; do
  [ -d "$directory" ] || install -d -m0755 "$directory"
done

if command -v restorecon >/dev/null 2>&1; then
  set --
  for directory in "${KVM_VM_BASE_DIR:-/var/lib/libvirt/images/base}" \
                   "${KVM_VM_DISK_DIR:-/var/lib/libvirt/images/vm}" \
                   "${KVM_VM_CLOUD_DIR:-/var/lib/libvirt/images/cloud-init}"; do
    case "$directory" in
      /var/lib/libvirt/images/base|/var/lib/libvirt/images/vm|/var/lib/libvirt/images/cloud-init)
        set -- "$@" "$directory" ;;
      *) restorecon -F "$directory" || true ;;
    esac
  done
  if [ "$#" -gt 0 ]; then restorecon -RF "$@" || true; fi
fi

echo "Installed: $DEST"
echo "Installed: $CHECK_DEST"
echo "Built-in templates: $BUILTIN_TEMPLATE_DIR"
echo "Local templates: $TEMPLATE_DIR"
echo "Provisioning directory: $PROVISIONING_DIR"
if [ -f "$BRIDGE_SRC" ]; then
  echo "Installed: $BRIDGE_DEST"
fi
if [ -f "$FORWARD_SRC" ]; then
  echo "Installed: $FORWARD_DEST"
fi
if [ -f "$NAT_IP_SRC" ]; then
  echo "Installed: $NAT_IP_DEST"
fi
echo "Run: kvm-vm --help"
if [ -f "$BRIDGE_SRC" ]; then
  echo "Run: kvm-vm-bridge --help"
fi
echo "Run: kvm-vm-check --help"
if [ -f "$FORWARD_SRC" ]; then
  echo "Run: kvm-vm-forward --help"
fi
if [ -f "$NAT_IP_SRC" ]; then
  echo "Run: kvm-vm-nat-ip --help"
fi

if [ -f "$IP_SRC" ]; then
  echo "Installed: $IP_DEST"
  echo "Run: kvm-vm-ip --help"
fi
