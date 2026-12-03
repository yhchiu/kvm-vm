[English](nat-ip.md) | 繁體中文

# NAT VM 動態／固定 IP 切換（kvm-vm-nat-ip）

`kvm-vm-nat-ip` 是選用的獨立伴隨工具，用來在**動態 DHCP** 與**固定 IPv4**之間快速切換 libvirt NAT VM，無須手動編輯 libvirt 網路 XML、無須修改 `/etc/kvm-vm/definitions/*.yaml`，也不必更動 Guest 作業系統內的網路設定檔。

它底層封裝 libvirt 原生的 `virsh net-update <網路> add|modify|delete ip-dhcp-host ... --live --config`，直接更新執行中的 `dnsmasq` 與持久網路 XML，不需重啟虛擬網路，也**絕不會主動啟動或重開機 VM**。

- [適用情境與設計邊界](#適用情境與設計邊界)
- [安裝](#安裝)
- [常用指令](#常用指令)
- [與 kvm-vm-forward 的防呆連動](#與-kvm-vm-forward-的防呆連動)
- [限制與缺點](#限制與缺點)
- [測試](#測試)

## 適用情境與設計邊界

- **只適用 libvirt NAT 網路**（例如 `default`／`virbr0`）：Guest 維持 DHCP，由 libvirt 的 `dnsmasq` 依 MAC 位址永遠派發同一個 IP。
- **`--from-lease` 零斷線原地鎖定**：`dnsmasq` 支援將靜態保留位址設在 DHCP 動態池範圍內（並自動禁止派給其他 VM）。對正在執行中的動態 IP VM 執行 `pin <vm> --from-lease`，可立刻把現有租約 IP 鎖成固定 IP，**不換 IP、不用 renew、不中斷連線、不需重開 VM**。
- **跨所有 Guest 作業系統**：不依賴 QEMU Guest Agent，無論 Guest 使用 netplan、ifupdown、systemd-networkd、NetworkManager 或非 Linux 系統都適用。
- **`kvm-vm reinstall` 後仍保持同一個 IP**：因為 `reinstall` 保留原本的 MAC 位址，重灌完仍會自動取得同一個固定 IP。
- **不適用 Bridge 與 Macvtap**：這兩種模式的 DHCP 由外部 LAN 路由器提供，請在建立 VM 時設定 `network.ipv4.method: static`（或用 `KVM_VM_IPV4` 環境變數），或於外部路由器設定 DHCP 保留。

## 安裝

執行 `sudo ./install.sh` 會一併安裝 `/usr/local/sbin/kvm-vm-nat-ip`（可用 `NAT_IP_DEST` 覆寫路徑）。若只要單獨安裝：

```bash
sudo install -Dm0755 tools/kvm-vm-nat-ip /usr/local/sbin/kvm-vm-nat-ip
```

需求：Linux KVM 宿主機、Python 3.8+、PyYAML、`virsh`；變更類指令（`pin`、`unpin`）需以 root 執行。

## 常用指令

```text
kvm-vm-nat-ip pin <vm> (--ip <ipv4> | --from-lease) [--network <net>] [--dry-run] [--force]
kvm-vm-nat-ip unpin <vm> [--network <net>] [--yes] [--dry-run] [--force]
kvm-vm-nat-ip list [--network <net> | --all-networks] [--json]
kvm-vm-nat-ip show <vm> [--network <net>] [--json]
kvm-vm-nat-ip check [<vm>] [--network <net>] [--json]
```

### 動態 IP 轉固定 IP（`pin`）

```bash
# 方式 1（最推薦，零斷線）：把執行中 VM 目前拿到的動態 DHCP IP 直接鎖成固定 IP
sudo kvm-vm-nat-ip pin web01 --from-lease --dry-run
sudo kvm-vm-nat-ip pin web01 --from-lease

# 方式 2：指定固定 IPv4（若已有保留會自動改用 modify 更新）
sudo kvm-vm-nat-ip pin web01 --ip 192.168.122.50
```

- 執行前會檢查：NAT 網路已啟動且含 IPv4 `<dhcp>` 區塊、目標 IP 落在 NAT 子網路內且非 gateway／network／broadcast、不與其他 MAC 的保留／活躍租約衝突、不與 `/etc/kvm-vm/forwards/` 中其他 VM 的 `guest_ip` 衝突、不與 `/etc/kvm-vm/definitions/<vm>.yaml` 的 guest 靜態設定衝突。
- 若將執行中的 VM 改成**與目前租約不同的新 IP**，工具不會重開機 VM，而是提示你在 Guest 內 renew DHCP 或自行重開機讓新 IP 生效。

### 固定 IP 切回動態 IP（`unpin`）

```bash
# 預覽將移除的保留項目
sudo kvm-vm-nat-ip unpin web01 --dry-run

# 移除保留（切回動態 DHCP）
sudo kvm-vm-nat-ip unpin web01 --yes
```

- 若該 VM 已被 `kvm-vm delete` 刪除，但在 libvirt 網路 XML 裡仍殘留同名的孤兒 `<host>` 保留紀錄，`unpin <vm> --yes` 也能一併清理。
- 執行中的 VM 不會被重開機；原本的 DHCP 租約會維持到過期、Guest renew 或手動重開為止。

### 查詢與健康檢查（`list` / `show` / `check`）

```bash
# 列出 default NAT 網路上所有 VM 的 IP 模式（pinned / static / dynamic / orphan）與租約
sudo kvm-vm-nat-ip list
sudo kvm-vm-nat-ip list --all-networks --json

# 查看單台 VM 詳細狀態
sudo kvm-vm-nat-ip show web01

# 檢查 NAT 網路設定、孤兒保留、租約漂移與 kvm-vm-forward 一致性
sudo kvm-vm-nat-ip check
sudo kvm-vm-nat-ip check web01
```

## 與 kvm-vm-forward 的防呆連動

`kvm-vm-nat-ip` 會以唯讀方式檢查 `/etc/kvm-vm/forwards/*.yaml`（見 [NAT VM 連接埠轉送](forward-nat.zh-TW.md)）：

- 若 VM 有**啟用中**的連接埠轉送規則，預設**拒絕 `unpin`**，也**拒絕把已鎖定的 IP 改成另一個位址**（避免轉送規則失效或流量導錯 VM）；請先 `kvm-vm-forward disable`／`delete`，或明確加上 `--force` 並於事後重新設定轉送規則。
- `pin` 完 NAT VM 後，即可直接使用 `sudo kvm-vm-forward set <vm> ...`，`kvm-vm-forward` 會自動識別該筆 libvirt DHCP 保留。

## 限制與缺點

1. **僅限 libvirt NAT（IPv4）網路**：不支援 IPv6，也不適用於 Bridge 或 Macvtap。
2. **保留紀錄存在宿主機的 libvirt 網路 XML**：不在 `/etc/kvm-vm/definitions/<vm>.yaml` 裡。若將 VM 備份還原到另一台宿主機，需在目標宿主機重新執行 `kvm-vm-nat-ip pin`。
3. **變更為不同 IP 時不會立即切換 Guest 連線**：雖然 `dnsmasq` 已即時生效，但執行中的 Guest 仍持有舊租約，需於 Guest 內 renew DHCP 或自行重開機（使用 `--from-lease` 原地鎖定則無此問題）。
4. **不會自動刪除孤兒保留**：`kvm-vm delete` 不會動 libvirt 網路 XML；刪除 VM 後可用 `kvm-vm-nat-ip list`／`check` 查出 `orphan` 並以 `unpin <vm> --yes` 清理。
5. **與 Guest 端靜態設定並存時以 Guest 為準**：若 Guest 內本來就設定了 `ipv4.method: static`（不發 DHCP 請求），libvirt DHCP 保留不會覆蓋 Guest 的靜態設定。
6. **停止 libvirt 網路會拆掉執行中 Guest 的 bridge 連接埠。** `pin` 以 `--live` 與 `--config` 寫入保留，所以該網路再次啟動後，XML 裡的 host 項目仍在。此工具不會重啟網路，也不會重啟 Guest。要再次取得保留位址，請自行啟動 Guest。
7. **`unpin` 不會把舊位址移出動態地址池。** 保留位址常常落在 DHCP range 內。host 項目刪除後，之後的 DHCP 請求仍可能拿到同一個位址。

## 測試

離線單元與模擬 `virsh` 整合測試（不會更動宿主機 libvirt 設定）：

```bash
python3 -m pytest tests/test_nat_ip_tool.py -v
```

實機驗收可在測試用 KVM 宿主機上手動確認：

1. 建立一台 `default` NAT + DHCP VM，啟動後取得動態 IP。
2. 執行 `sudo kvm-vm-nat-ip list` 確認顯示 `dynamic` 與即時租約。
3. 執行 `sudo kvm-vm-nat-ip pin <vm> --from-lease`，驗證 SSH 不斷線、`virsh net-dumpxml default` 已寫入 `<host>`、`kvm-vm-forward check <vm>` 通過。
4. 測試 `sudo kvm-vm-nat-ip unpin <vm> --yes` 切回動態 DHCP（以及有啟用 `kvm-vm-forward` 規則時會被安全擋下）。

Phase 9 在獨立的 NAT 網路（不是宿主機的 default 網路）上檢查過一次性 DHCP Guest。閘道與子網路外的位址會被拒絕。dry-run 不會改 XML。鎖定目前租約會保持 SSH。把保留改到另一個位址時，Guest 要 renew DHCP 之後才會改用新位址。該網路停止再啟動後，保留仍在。`unpin` 會刪除 host 項目。此工具仍不管理 IPv6 保留。
