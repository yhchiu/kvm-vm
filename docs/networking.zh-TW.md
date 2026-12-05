[English](networking.md) | 繁體中文

# 網路設定

每台 VM 有一張網卡，可用三種模式之一連接。同一台宿主機上的不同 VM 可以使用不同模式。

- [選擇模式](#選擇模式)
- [橋接模式](#橋接模式)
  - [橋接訪客與宿主機防火牆](#橋接訪客與宿主機防火牆)
- [NAT 模式](#nat-模式)
  - [讓 NAT VM 的連接埠對外服務](#讓-nat-vm-的連接埠對外服務)
- [Macvtap 模式](#macvtap-模式)
- [IP 位址](#ip-位址)
- [查詢 VM 位址](#查詢-vm-位址)

## 選擇模式

| | 橋接（Bridge） | NAT | Macvtap |
|---|---|---|---|
| LAN 上其他機器能連到 VM | 是 | 否（僅能對外連線） | 是 |
| KVM 宿主機能透過網路連到 VM | 是 | 是 | **否** |
| 宿主機需事先準備 | Linux bridge，例如 `br0` | libvirt NAT 網路，通常是 `default` | 一張未使用的實體 Ethernet 介面 |
| 適合 | LAN 上的伺服器 | 實驗、測試、第一次試用 | 宿主機網卡無法改成 bridge 時的 LAN 伺服器 |

kvm-vm 不會建立、修改或刪除宿主機的 bridge、libvirt 網路或實體介面，請先用發行版的工具設定好。

## 橋接模式

橋接模式是預設值。省略 `network.mode` 與 `network.bridge` 時，VM 會接到 `br0`。

```yaml
network:
  mode: bridge
  bridge: br0
  ipv4:
    method: dhcp
```

等同於 `virt-install --network bridge=br0,model=virtio,mac=...`。

`KVM_VM_BRIDGE=名稱` 可在執行時選用橋接模式與指定 bridge。只設定 `network.bridge` 而沒有 `mode` 的定義檔，也會使用橋接模式。

kvm-vm 不會建立這座 bridge。宿主機位址若還在實體網卡上，[kvm-vm-bridge](bridge-host.zh-TW.md) 可以把該網卡移進新的 bridge；若你沒有確認，變更會被還原。

### 橋接訪客與宿主機防火牆

Linux bridge 轉送訊框時，通常不會詢問 iptables。載入 `br_netfilter` 且 `net.bridge.bridge-nf-call-iptables` 為 `1` 時，橋接的 IPv4 會送進 filter 的 `FORWARD` 鏈。Docker 宿主機常常載入 `br_netfilter`，並把 `FORWARD` 政策設成 `DROP`，`ACCEPT` 只放行 `docker0` 與 libvirt 的 `virbr0`。

看起來會是這樣：宿主機可以 ping 與 SSH 到訪客，因為那段流量留在 bridge 上，不經過 `FORWARD`。訪客可以 ARP 到 gateway，但送到 gateway 的 IPv4 會被丟掉，其他機器也連不到訪客。ARP 不會被當成 IPv4 過濾。

`kvm-vm create`、`clone` 與 `reinstall`（含 `--dry-run`）在 VM 使用的 bridge 處於這個狀態時會提出警告。`validate` 不會：它保持離線，不檢查宿主機。`kvm-vm-bridge create`（含 `--dry-run`）與 `confirm` 也會警告；bridge 尚未存在時，它改看全域 sysctl。警告不會改任何防火牆規則，也不會拒絕該指令。這項檢查只看 `FORWARD` 鏈本身，不會跟著跳進 `DOCKER-USER` 或其他鏈，也可能漏看排在 `ACCEPT` 之前的 `DROP`。請把它當成提示。

放行這座 bridge 時，不要把 `FORWARD` 政策改成 `ACCEPT`。改成 `ACCEPT` 會一併放行其他介面上的轉送流量。

```bash
sudo iptables -C FORWARD -i br0 -j ACCEPT 2>/dev/null || sudo iptables -I FORWARD 1 -i br0 -j ACCEPT
sudo iptables -C FORWARD -o br0 -j ACCEPT 2>/dev/null || sudo iptables -I FORWARD 1 -o br0 -j ACCEPT
```

把 `br0` 換成你的 bridge。這些規則在重開機後會消失，除非用維持 `DROP` 政策的同一套機制存起來（例如 `iptables-persistent`、nftables 規則檔，或 firewalld 的 direct rule）。不要清空 filter 表，也不要關掉整台宿主機的防火牆。

把 `/sys/class/net/br0/bridge/nf_call_iptables` 寫成 `0` 不能關掉這個行為。核心在全域 sysctl 或該橋的這個位元任一為 1 時，就把橋接 IPv4 送進 iptables（`br_nf_pre_routing` 只有兩者都關閉才回 `NF_ACCEPT`）。新 bridge 的 sysfs 常常顯示 `0`，但 `net.bridge.bridge-nf-call-iptables` 仍是 `1`，訪客 IPv4 還是會被過濾。`bridge-nf-call-ip6tables` 也是同樣的 OR。把全域 sysctl 清成 0 會影響宿主機上每一座 bridge，包含 Docker 的，因此不是放行某一座 KVM bridge 的做法。請使用上面的 `FORWARD` 規則。

IPv6 有對應的 `net.bridge.bridge-nf-call-ip6tables` sysctl。上述警告針對的是 IPv4，這也是一般 Docker 宿主機上會失敗的路徑。

## NAT 模式

NAT 模式把 VM 接到 libvirt 虛擬網路。libvirt 常見的 `default` 網路使用 `virbr0` bridge，以 DHCP 分配位址，並對外做 NAT。VM 可以連上網際網路，但其他機器無法連到 VM。

```yaml
network:
  mode: nat
  libvirt_network: default
  ipv4:
    method: dhcp
```

等同於 `virt-install --network network=default,model=virtio,mac=...`。完整範例請見 [`examples/ubuntu24-nat.yaml`](../examples/ubuntu24-nat.yaml)。

執行 `create` 或 `clone` 前，kvm-vm 會檢查該網路存在、已啟動且使用 NAT 轉送。若網路存在但未啟動：

```bash
sudo virsh net-start default
sudo virsh net-autostart default
```

NAT 建議使用 DHCP，由 libvirt 分配位址。靜態位址也可以，但必須自行確保位址在 NAT 子網路內，且不與 DHCP 範圍及保留位址衝突。若想在「動態 DHCP」與「固定 IP（libvirt DHCP 保留）」之間快速切換而不改 YAML 或 Guest 設定，可使用選用工具 [`kvm-vm-nat-ip`](nat-ip.zh-TW.md)。

### 讓 NAT VM 的連接埠對外服務

若環境允許讓 VM 直接取得 LAN 或公網位址，優先使用[橋接模式](#橋接模式)或[Macvtap 模式](#macvtap-模式)。當宿主機只有單一對外 IP，或刻意只想透過 NAT 開放少數連接埠時，常見做法如下（前置條件皆為**先固定 VM 內部 IP**——使用靜態位址或 libvirt DHCP 保留，避免動態租約更換導致流量導錯 VM）：

| 方法 | 支援協定 | 保留真實來源 IP | 需更動宿主機 DNAT / FORWARD | 適用情境 |
|---|---|---|---|---|
| 宿主機反向代理（Nginx / Caddy / HAProxy） | HTTP(S)／TCP／UDP | HTTP 用 header；L4 需 PROXY protocol | 否（走 Host → `virbr0`） | 多台 Web VM 共用 80/443、集中管理 TLS，最不受 libvirt 防火牆影響 |
| `systemd-socket-proxyd` | 僅 TCP | 否 | 否（走 Host → `virbr0`） | 零額外套件、輕量 TCP 轉發 |
| libvirt `<forward mode='open'/>` + `/etc/nftables.conf` | TCP / UDP | 是 | 是（全權由宿主機 nftables 管理） | 維持現代原生 `nftables` 且需純核心層轉送的最穩定方案（注意：`kvm-vm` 的 `mode: nat` 僅接受 `mode='nat'`，接 `open` 網路的 `virbrX` 請改用 `mode: bridge`） |
| 選用工具 [`kvm-vm-forward`](forward-nat.zh-TW.md)（`iptables` + libvirt hook） | TCP / UDP（含範圍、allow/deny） | 是 | 是（由工具管理受控鏈與 drop-in hook） | 沿用既有 `default` NAT 網路、需要核心層轉送與集中管理規則 |
| Tunnel / Overlay（Cloudflare Tunnel、Tailscale、WireGuard） | 視工具 | 視工具 | 否 | 免開宿主機入站埠、或宿主機位於 CGNAT 後方 |

#### libvirt 10.4+ `nftables` 後端注意事項

從 libvirt 10.4.0 起，libvirt 導入原生的 `nftables` 防火牆後端（於 `/etc/libvirt/network.conf` 以 `firewall_backend` 控制）。使用原生 `nftables` 時，libvirt 會建立獨立的 `table ip libvirt_network`，其中的 `guest_input` 鏈會拒絕 `virbr0` 上所有非 `established,related` 的新入站封包。因為 Netfilter 會要求封包通過同一 hook 上的**每一條** base chain，此時傳統 libvirt Wiki 上的 `iptables -I FORWARD`（以及 `firewall-cmd --add-forward-port`）仍會被 `table ip libvirt_network` 攔截。

可用以下唯讀指令確認宿主機目前使用哪種後端（需在 NAT 網路為 `active` 時檢查）：

```bash
sudo nft list table ip libvirt_network   # 有輸出代表使用 nftables 後端
sudo iptables -S LIBVIRT_FWI             # 有輸出代表使用 iptables 後端
```

若要使用 [`kvm-vm-forward`](forward-nat.zh-TW.md) 或官方 Wiki 的 `iptables` hook 做法，必須將 `/etc/libvirt/network.conf` 設為 `firewall_backend = "iptables"` 並重啟 `libvirtd`／`virtnetworkd` 與 NAT 網路（在 Debian 13 與 RHEL/AlmaLinux 9 上底層走 `iptables-nft`，與原生 `nftables` 共用同一個核心 `nf_tables` 引擎，對資料面效能幾乎沒有影響）。詳細用法與缺點請見 [NAT VM 連接埠轉送（kvm-vm-forward）](forward-nat.zh-TW.md)。

## Macvtap 模式

Macvtap 透過宿主機的一張 Ethernet 介面（稱為 **parent**）把 VM 直接接上實體 LAN，不需把該介面改成 Linux bridge。

```yaml
network:
  mode: macvtap
  parent: eno1
  ipv4:
    method: dhcp
```

也可以在執行時切換既有定義檔：

```bash
sudo KVM_VM_MACVTAP=eno1 KVM_VM_IPV4=dhcp \
  kvm-vm create examples/ubuntu24-web01.yaml
```

請把 `eno1` 換成你的介面。靜態位址請使用 `ipv4.address`、`gateway`、`dns`，或 `KVM_VM_IPV4`、`KVM_VM_GATEWAY`、`KVM_VM_DNS`。`KVM_VM_MACVTAP` 也會把橋接與 NAT 定義檔切換成 Macvtap。請勿同時設定 `KVM_VM_BRIDGE`，kvm-vm 會拒絕這種組合。

### Macvtap 限制

- **宿主機無法透過網路連到 VM。** SSH、ping 與所有 IP 服務都一樣，即使在同一子網路也是。請從 LAN 上的其他機器連線。`list --ips` 查得到位址，不代表宿主機連得到。
- **從宿主機管理 VM 請用序列主控台。** 執行 `sudo kvm-vm console NAME`。若要在主控台用密碼登入，請在建立 VM 前開啟 [Console 密碼登入](access.zh-TW.md#console-密碼登入)；密碼預設鎖定。若未開啟，可離線設定管理帳號密碼（[重新取得存取權](access.zh-TW.md#設定管理帳號密碼)）。
- **每台 VM 只有一張網卡。** kvm-vm 不會另外加入 NAT 或管理用網卡。不同模式的 VM 能否互通，取決於你的路由與防火牆。

### Parent 介面需求

- Parent 必須存在、已啟用，且是獨立的 Ethernet 介面。kvm-vm 透過 `/sys/class/net` 與 `ip -j -d link` 檢查。
- 不可隸屬 Linux bridge 或 bond。若 `eno1` 已加入 `br0`，請用另一張介面做 Macvtap。
- 不支援 Wi-Fi、bond、VLAN 介面、bridge 與從屬介面。
- Macvtap 一律使用 `bridge` 轉送子模式，因此同一 parent 上的 VM 可以互通。

`validate` 只檢查定義檔；`create --dry-run` 還會檢查宿主機上的 parent。

### LAN 需求

LAN 必須允許宿主機的交換器連接埠出現額外的 MAC 位址，並提供 VM 位址（DHCP 或你指派的靜態位址）。kvm-vm 無法檢查這些。交換器或供應商對 MAC 位址的限制，可能讓本機檢查全部通過的 VM 仍無法連網。請向網路管理員確認。

### 已儲存的設定

`create` 與 `clone` 會把網路連接方式存入生效定義檔。`reinstall` 沿用該設定，並忽略 `KVM_VM_MACVTAP` 等覆寫。在另一台宿主機還原定義檔時，請確認那裡有合適的 parent。

靜態位址、LAN DHCP、guest agent 位址偵測與 VM 生命週期已通過[實機驗收](plans/20261019_macvtap-console/ticket-05-validation.md)（英文）。你的 LAN 仍須符合上述需求。

## IP 位址

| `ipv4.method` | 意義 |
|---|---|
| `dhcp`（預設） | 透過 DHCP 取得位址。 |
| `static` | 使用 `address`（含前綴長度，例如 `192.168.10.51/24`）、`gateway`（必填）與 `dns`（選填清單）。 |
| `disabled` | 不使用 IPv4。 |

IPv6 預設為 `disabled`，其他選項請見[欄位參考](configuration.zh-TW.md#network)。

### 本機固定 IP 重複檢查

使用靜態 IP（`method: static`）執行 `kvm-vm create`、`clone` 或 `reinstall`（含 `--dry-run`）時，kvm-vm 會先執行**本機層級**的重複 IP 預檢（`validate` 保持離線，僅檢查語法、不可等於 gateway、不可為網段／廣播位址）：

- **檢查範圍**：
  1. KVM 宿主機自身的非 loopback 介面位址（`ip -j addr show`）；
  2. `/etc/kvm-vm/definitions/*.yaml` 中仍存在於 libvirt、且接在同一網路附掛點（相同 `bridge`、Macvtap `parent` 或 NAT 網路）的受管 VM 靜態 IP（含**關機中的 VM**、`clone` 來源 VM 與無 QGA 的 Macvtap VM）；
  3. NAT 模式下的 libvirt DHCP 靜態保留（`<dhcp><host>`）；
  4. 同一網路附掛點上執行中 VM 的即時位址（`virsh domifaddr`，設短逾時以防 QGA 無回應卡住），可補抓非 `kvm-vm` 建立的 VM。
- **不檢查的範圍**：不主動往 LAN 發送 ARP／ICMP 探測，無法偵測同 LAN 上其他實體機、路由器或另一台 KVM 宿主機上的 VM（跨主機仍須由管理員／IPAM 維護）。
- **預建替換機的逃生參數**：若刻意要在原 VM 尚未移除前，先用相同靜態 IP 預建替換機，必須**同時**指定 `--no-start --allow-ip-conflict`（或定義檔為 `vm.start: false` 搭配 `--allow-ip-conflict`）。衝突會降級為警告並讓新 VM 保持關機；若未加上 `--no-start`（新 VM 會立即開機），`--allow-ip-conflict` 會被拒絕。

Phase 9 在隔離 bridge 與一個用完即刪的 NAT 網路上檢查過這項預檢。宿主機自己的位址、關機中的 native guest、開機中的 native guest、legacy 定義，以及 NAT 保留，都會在建立 domain 之前被拒絕。同一個靜態位址接到另一座 bridge 時，dry-run 可以通過。用 libvirt 改掉關機 domain 的 bridge 之後，檢查會跟著新的 bridge。native provisioning 讀不了時會直接失敗，不會退回舊的 effective YAML。停掉 guest agent 不會藏住 provisioning 裡的靜態位址，拒絕在一秒內返回。沒有 `--no-start` 時，`--allow-ip-conflict` 會被拒絕。這項檢查仍然不會探測 LAN 上的其他機器。這次沒有改 Macvtap parent。

## 查詢 VM 位址

```bash
sudo kvm-vm list --ips
sudo kvm-vm status web01
```

kvm-vm 會向 libvirt 查詢三種來源的位址：QEMU guest agent、libvirt 的 DHCP 租約，以及宿主機的 ARP 表。因此比單純的 `list` 慢。

- NAT VM 會出現在 libvirt 的 DHCP 租約中。
- 橋接與 Macvtap VM 通常由 libvirt 不知道的 DHCP 伺服器取得位址，這時要靠 guest agent 回報，需要 `cloud_init.qemu_guest_agent: true`（預設值）。
- Guest agent 在首次開機時安裝。請等 cloud-init 完成後再依賴 `list --ips`。

### virtio Macvtap 的 IPv6 鄰居探索

Phase 9.4 實驗中，peer 的鄰居快取已有紀錄時可連上靜態 IPv6 位址，清除該紀錄後即無法連線。
可用宿主機的 `ip maddr show dev MACVTAP_DEVICE` 檢查是否已加入客體位址所需的
solicited-node multicast 群組，再由獨立 peer 使用空的鄰居快取重測。

要為單台 VM 啟用此設定，請先關機，再執行 `kvm-vm trust-macvtap NAME`。確認畫面會列出 VM、實體介面及開放的權限；在終端機輸入完整小寫 `yes` 才會啟用，下次啟動時生效。

若網路管理員信任客體調整接收過濾器，可在持久 libvirt XML 的
`<interface type='direct'>` 加上 `trustGuestRxFilters='yes'`，網卡模型使用
`virtio`。實驗中完整關機再啟動後，宿主機取得所需群組，peer 成功完成鄰居探索並透過
IPv6 SSH 登入。這個選項也會傳遞客體的 MAC、單播過濾器與 VLAN 設定變更，須依該網路
允許客體持有的權限決定是否使用。[libvirt 直接連接網卡說明](https://libvirt.org/formatdomain.html#direct-attachment-to-physical-interface)。
