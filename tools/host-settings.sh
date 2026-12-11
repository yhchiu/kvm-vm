# Import allowlisted host settings for installers and monitoring setup commands.
load_host_settings() {
  if [ -e /etc/kvm-vm/config.env ] || [ -L /etc/kvm-vm/config.env ]; then
    kvm_host_settings=$(python3 "$1/kvm_vm_config.py") || return 1
    while IFS= read -r kvm_host_setting; do
      [ -z "$kvm_host_setting" ] || export "$kvm_host_setting"
    done <<EOF
$kvm_host_settings
EOF
    unset kvm_host_settings kvm_host_setting
  fi
}
