"""Read the optional administrator-owned host configuration as literal data."""

import os
from collections import ChainMap
from pathlib import Path
import shlex
import stat
import sys


CONFIG_PATH = Path("/etc/kvm-vm/config.env")
HOST_KEYS = {
    "KVM_VM_BASE_DIR", "KVM_VM_DISK_DIR", "KVM_VM_STATE_DIR", "KVM_VM_CLOUD_DIR",
    "KVM_VM_DEF_DIR", "KVM_VM_PROVISIONING_DIR", "KVM_VM_TEMPLATE_DIR",
    "KVM_VM_BUILTIN_TEMPLATE_DIR", "KVM_VM_LIBVIRT_URI", "KVM_VM_MONITORING_DIR",
    "KVM_VM_FORWARD_DIR", "KVM_VM_FORWARD_HOOK_DIR", "KVM_VM_FORWARD_NETWORK_CONF",
    "KVM_VM_BRIDGE_STATE_DIR", "KVM_VM_BRIDGE_LOG", "KVM_VM_WRITER_DIR",
}
VM_KEYS = {
    "KVM_VM_NAME", "KVM_VM_OS", "KVM_VM_VCPUS", "KVM_VM_MEMORY", "KVM_VM_MEMORY_MIB",
    "KVM_VM_DISK", "KVM_VM_DISK_GIB", "KVM_VM_BRIDGE", "KVM_VM_MACVTAP",
    "KVM_VM_IPV4", "KVM_VM_GATEWAY", "KVM_VM_DNS",
}


def parse_config(lines, path):
    values = {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        key = key.strip()
        location = f"{path}:{number}"
        if not sep or key not in HOST_KEYS | VM_KEYS:
            raise ValueError(f"{location}: expected a supported KVM_VM_* setting, got {key!r}")
        try:
            words = shlex.split(raw, comments=True)
        except ValueError as exc:
            raise ValueError(f"{location}: {exc}") from exc
        if len(words) != 1 or not words[0] or "\x00" in words[0]:
            raise ValueError(f"{location}: expected one nonempty value for {key} (quote spaces)")
        if key in HOST_KEYS and key != "KVM_VM_LIBVIRT_URI" and not Path(words[0]).is_absolute():
            raise ValueError(f"{location}: {key} requires an absolute path")
        values[key] = words[0]
    return values


def read_config(path=CONFIG_PATH):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}
    for entry, details, expected in ((path.parent, path.parent.lstat(), stat.S_ISDIR),
                                     (path, info, stat.S_ISREG)):
        if details.st_uid != 0 or details.st_mode & 0o022 or not expected(details.st_mode):
            raise ValueError(f"{entry}: expected root ownership, trusted type and no group/other write access")
    with path.open(encoding="utf-8") as stream:
        return parse_config(stream, path)


try:
    SETTINGS = read_config()
    HOST_SETTINGS = ChainMap(os.environ, SETTINGS)
except (ValueError, OSError) as exc:
    sys.exit(f"ERROR: {exc}")


if __name__ == "__main__":
    # Shell consumers import only validated host keys without evaluating their values.
    for key, value in SETTINGS.items():
        if key in HOST_KEYS and key not in os.environ:
            print(f"{key}={value}")
