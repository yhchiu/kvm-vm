from pathlib import Path
import runpy

import pytest

ROOT = Path(__file__).resolve().parents[1]
config = runpy.run_path(str(ROOT / "tools/kvm_vm_config.py"))
parse = config["parse_config"]


def test_literal_host_settings():
    entries = parse(["# local settings", 'KVM_VM_DISK_DIR="/disk one/$HOME" # path',
                     "KVM_VM_VCPUS=4"], "config.env")
    assert entries == {"KVM_VM_DISK_DIR": "/disk one/$HOME", "KVM_VM_VCPUS": "4"}


@pytest.mark.parametrize("line", ["KVM_VM_CORE=/tmp/tool", "PATH=/bin", "KVM_VM_DISK_DIR=relative",
                                  "KVM_VM_OS='missing quote", "KVM_VM_DNS=", "KVM_VM_OS"])
def test_invalid_setting_has_location(line):
    with pytest.raises(ValueError, match=r"config.env:2:"):
        parse(["", line], "config.env")
