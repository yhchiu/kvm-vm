[English](forward-nat.md) | 繁體中文

# NAT VM 連接埠轉送（kvm-vm-forward）

`kvm-vm` 本身不會修改宿主機防火牆、libvirt 網路或 hook。`kvm-vm-forward` 是選用的獨立工具，依照 libvirt 官方文件的 `iptables`＋QEMU hook 做法，替接在 libvirt NAT 網路上的 VM 管理 IPv4 連接埠轉送規則。

使用前請先閱讀[缺點與限制](#缺點與限制)以及[網路設定：讓 NAT VM 的連接埠對外服務](networking.zh-TW.md#讓-nat-vm-的連接埠對外服務)，確認這是否比反向代理、`<forward mode='open'/>` 或橋接／Macvtap 更適合你的環境。

- [前置需求](#前置需求)
- [安裝](#安裝)
- [規則檔位置與格式](#規則檔位置與格式)
- [常用指令](#常用指令)
- [運作方式與產生的 Hook](#運作方式與產生的-hook)
- [預檢項目](#預檢項目)
- [缺點與限制](#缺點與限制)
- [測試](#測試)

## 前置需求

- Linux KVM 宿主機，以 root 執行變更指令（例如透過 `sudo`）
- Python 3.8 以上與 PyYAML（與 `kvm-vm` 相同）
- `virsh`（libvirt **6.5.0 以上**，用於原生 `/etc/libvirt/hooks/qemu.d/` 與 `network.d/` 目錄）
- `iptables`（現代 Debian 13 與 RHEL/AlmaLinux 9 預設為 `iptables-nft`）；選用 `nft`、`ss`、`ip` 用於檢查
- 核心開啟 IPv4 轉送：`net.ipv4.ip_forward = 1`
- libvirt 網路處於 `active` 狀態，且使用 `<forward mode='nat'/>`
- **libvirt `firewall_backend` 必須為 `iptables`（不可為 `nftables`）**：
  - 在 `/etc/libvirt/network.conf` 設定 `firewall_backend = "iptables"`，再重啟網路 daemon 與 NAT 網路：
    ```bash
    # Debian / Ubuntu（單體 daemon）
    sudo systemctl restart libvirtd
    # RHEL / Rocky / AlmaLinux 9+（模組化 daemon）
    sudo systemctl restart virtnetworkd

    # 重啟 NAT 網路使後端生效
    sudo virsh net-destroy default && sudo virsh net-start default
    ```
  - 原因：libvirt 10.4+ 原生 `nftables` 後端會建立獨立的 `table ip libvirt_network` 並在 `guest_input` 拒絕新進連線，官方 `iptables` hook 無法繞過它。在現代發行版上，改回 `iptables` 後端實際走的是 `iptables-nft`（底層同樣是核心 `nf_tables`），資料面效能幾乎沒有差異。
- **VM 必須有固定 IP**（不接受動態 DHCP）：
  - 建議用選用工具 [`kvm-vm-nat-ip`](nat-ip.zh-TW.md) 管理 libvirt DHCP 靜態保留（不需改 Guest 或 YAML，且支援 `--from-lease` 原地零斷線鎖定）：
    ```bash
    sudo kvm-vm-nat-ip pin web01 --from-lease
    # 或指定固定 IP：
    sudo kvm-vm-nat-ip pin web01 --ip 192.168.122.50
    ```
  - 也可直接使用 `virsh net-update` 手動新增：
    ```bash
    sudo virsh net-update default add ip-dhcp-host \
      "<host mac='52:54:00:aa:bb:01' name='web01' ip='192.168.122.50'/>" \
      --live --config
    ```
  - 或在 `kvm-vm` 定義檔設定 `network.ipv4.method: static`，且 IP 必須落在 NAT 子網路內並**避開 DHCP 動態池範圍**。

先執行唯讀檢查確認環境是否符合：

```bash
sudo kvm-vm-forward check web01
```

## 安裝

執行 `sudo ./install.sh` 會一併安裝 `/usr/local/sbin/kvm-vm-forward` 並建立 `/etc/kvm-vm/forwards`。若只要單獨安裝此工具：

```bash
sudo install -Dm0755 tools/kvm-vm-forward /usr/local/sbin/kvm-vm-forward
sudo install -d -m0755 /etc/kvm-vm/forwards
```

## 規則檔位置與格式

每台 VM 的規則以 YAML 存放在 `/etc/kvm-vm/forwards/<VM名稱>.yaml`（可用 `KVM_VM_FORWARD_DIR` 覆寫）。

```yaml
version: 1
vm: web01
enabled: true
network: default
bridge: virbr0
guest_ip: 192.168.122.50
# 選填：VM 層級預設值，可被單條規則覆寫
listen_ip: 203.0.113.5
interface: eth0
default_allow: []
default_deny: []
rules:
  - protocol: tcp
    host_port: "443"
    guest_port: "443"
    deny:
      - 198.51.100.0/24
    comment: HTTPS
  - protocol: tcp
    host_port: "2222"
    guest_port: "22"
    allow:
      - 203.0.113.10
      - 192.0.2.10-192.0.2.20
    comment: SSH admin
  - protocol: udp
    host_port: "6000-6010"
    guest_port: "6000-6010"
    comment: Media UDP
```

規則欄位說明：

| 欄位 | 說明 |
|---|---|
| `protocol` | `tcp`、`udp` 或 `both`（`both` 會展開成 `tcp` 與 `udp` 兩條規則）。 |
| `host_port` | 單一埠（如 `"443"`）或範圍（如 `"8000-8010"`）。 |
| `guest_port` | 省略時等同 `host_port`。範圍轉送支援「同範圍（1:1）」、「範圍轉單埠（N:1）」以及「等寬平移範圍（如 `8000-8010` → `9000-9010`，使用核心 `baseport`）」。 |
| `allow` / `deny` | 選填，兩者互斥；預設放行全部。接受單一 IPv4（`203.0.113.10`）、CIDR（`198.51.100.0/24`）或起迄範圍（`192.0.2.10-192.0.2.20`，自動轉換為精確 CIDR，不依賴 `xt_iprange` 模組）。 |
| `access: all` | 僅用於輸入檔或 `--rule`，當 VM 設了 `default_allow`／`default_deny` 時，明確讓該條規則改回放行全部。 |
| `listen_ip` / `interface` | 選填，限定只轉送進入特定宿主機 IPv4 或實體介面的流量。省略時預設使用 `! -i <virbr> -m addrtype --dst-type LOCAL`，避免劫持 VM 對外連線。 |
| `comment` | 選填備註（單行，最長 120 字元）。 |

## 常用指令

```text
kvm-vm-forward check [<vm>] [--network <net>] [--guest-ip <ip>] [--json]
kvm-vm-forward set <vm> (--rule <spec> ... | --file <rules.yaml>)
                   [--network <net>] [--guest-ip <ip>]
                   [--listen-ip <ip>] [--interface <ifname>]
                   [--allow <ip|cidr|range> ...] [--deny <ip|cidr|range> ...]
                   [--disabled] [--no-apply] [--dry-run] [--force-host-port]
kvm-vm-forward list [<vm>] [--all | --enabled | --disabled] [--json]
kvm-vm-forward show <vm> [--json]
kvm-vm-forward status [<vm>] [--json]
kvm-vm-forward enable <vm> [--no-apply] [--dry-run] [--force-host-port]
kvm-vm-forward disable <vm> [--no-apply] [--dry-run]
kvm-vm-forward delete <vm> [--yes] [--no-apply] [--dry-run]
kvm-vm-forward rebuild [--no-apply] [--dry-run] [--force-host-port]
```

### 設定與覆寫規則（`set`）

重複執行 `set <vm>` 會**完整取代**該 VM 先前的規則檔、hook 區段與（執行中 VM 的）即時 `iptables` 鏈：

```bash
# 先預演（不寫檔、不改 iptables）
sudo kvm-vm-forward set web01 \
  --rule tcp:443,deny=198.51.100.0/24,comment=https \
  --rule tcp:2222:22,allow=203.0.113.10\;192.0.2.10-192.0.2.20,comment=ssh \
  --rule udp:6000-6010 \
  --dry-run

# 正式套用（對執行中 VM 會立即同步 iptables，不重開 VM）
sudo kvm-vm-forward set web01 \
  --rule tcp:443,deny=198.51.100.0/24,comment=https \
  --rule tcp:2222:22,allow=203.0.113.10\;192.0.2.10-192.0.2.20,comment=ssh \
  --rule udp:6000-6010

# 從 YAML 檔案套用（適合放進 Git 管理）
sudo kvm-vm-forward set web01 --file infra/forwards/web01.yaml
```

`--rule` 語法為 `PROTO:HOST_PORT[:GUEST_PORT][,key=value,...]`，`allow` 與 `deny` 的多筆項目以 `;` 分隔（shell 中請加上引號或反斜線轉義 `;`）。

### 查詢、停用、啟用、刪除與重建

```bash
# 列出所有轉送規則（或加上 --enabled / --disabled / --json）
sudo kvm-vm-forward list
sudo kvm-vm-forward list web01

# 查看單台 VM 的完整 YAML 與實際 iptables 規則
sudo kvm-vm-forward show web01

# 檢查 hook、FORWARD 順位、漂移與孤兒規則（無漂移結束碼為 0，有問題為 1）
sudo kvm-vm-forward status

# 暫時停用（保留 YAML，移除即時 iptables 與 hook 項目）與重新啟用
sudo kvm-vm-forward disable web01
sudo kvm-vm-forward enable web01

# 永久刪除該 VM 的轉送設定與規則
sudo kvm-vm-forward delete web01 --yes

# 依 /etc/kvm-vm/forwards/*.yaml 全部重建 hook 並同步即時 iptables
# （例如宿主機防火牆重載，或手動編輯 YAML 後執行）
sudo kvm-vm-forward rebuild
```

## 運作方式與產生的 Hook

工具會依 `/etc/kvm-vm/forwards/*.yaml` 中所有 `enabled: true` 的設定，自動產生兩支受管 POSIX `sh` hook（絕不覆蓋既有的 `/etc/libvirt/hooks/qemu`）：

1. **`/etc/libvirt/hooks/qemu.d/kvm-vm-forward`**：
   - VM `start` 時建立並填入該 VM 專屬的鏈（`nat/KVMF_N_<hash8>`、`filter/KVMF_F_<hash8>`），並掛載在 `PREROUTING` 與 `FORWARD` 第一順位的 `KVM_VM_FWD_NAT`／`KVM_VM_FWD_FLT` 下（高於 `LIBVIRT_FWI`）。
   - VM `stopped` 時移除該 VM 的鏈；若已無任何使用中的 VM，連同頂層跳轉與空鏈一併清乾淨。
   - `reconnect`（重啟 libvirt daemon 時觸發）失敗時只寫 syslog 警告並回傳 `0`，確保 libvirt **絕不會**因此強制關閉執行中的 VM。
   - 任何情況下都不輸出到 `stdout`，不干擾 libvirt `qemu.d/` 的 XML filter 管線。
2. **`/etc/libvirt/hooks/network.d/kvm-vm-forward`**：
   - 當管理的 NAT 網路重新 `started` 時，自動把 `KVM_VM_FWD_FLT` 重新置於 `FORWARD` 第 1 順位（`LIBVIRT_FWI` 之前），避免 `virsh net-start` 後轉送突然失效。

規則防護設計：
- `nat` 表未指定 `listen_ip` 時，自動加上 `! -i <virbr> -m addrtype --dst-type LOCAL`，確保只轉送打到宿主機自身位址的外部封包，不會劫持其他 VM 的對外連線。
- `filter/FORWARD` 規則加上第二個 `-m conntrack --ctstate DNAT`，只放行經過 DNAT 轉換的流量。iptables 1.8.9 不接受 `--ctstatus DNAT`。`deny` 清單在 `nat` 鏈對應 DNAT 規則之前先執行 `-j RETURN`，阻斷該來源進入 VM。

### 不會主動重開機的提示時機

`kvm-vm-forward` **絕不會主動啟動、關閉或重開 VM**，以下情況會印出明確提示請管理員自行處理：

- **首次建立 hook**：libvirt 只在 daemon 啟動時掃描 `/etc/libvirt/hooks/`。工具已為執行中 VM 即時套用 `iptables`，但需手動重啟一次 libvirt daemon（Debian：`sudo systemctl restart libvirtd`；RHEL 9+：`sudo systemctl restart virtqemud virtnetworkd`）讓之後的 VM 重開機自動觸發 hook。重啟 daemon **不會**中斷執行中的 VM。
- **VM 目前為關機狀態**：規則與 hook 已就緒，待下次手動開機時自動生效。
- **執行中 VM 的實際 DHCP 租約 IP 與設定靜態 IP 不同**（例如剛補上 DHCP 保留但 guest 還沒 renew）：工具會印出警告，請於 guest 內重新取得 DHCP 或自行重開機。
- **指定 `--no-apply`**：只更新 YAML 與 hook，不改動目前執行中的 `iptables`。

## 預檢項目

執行 `check` 或任何啟用／寫入操作時，只要下列任一檢查失敗，工具就會列出原因並中止，不做任何變更：

1. root 權限（變更類指令）與必要工具（`virsh`、`iptables`）。
2. libvirt 版本 `>= 6.5.0`。
3. `net.ipv4.ip_forward == 1`。
4. `/etc/libvirt/network.conf` 的 `firewall_backend` 不得為 `nftables`，且核心中不得存在 `table ip libvirt_network`；NAT 網路啟用時需存在 `iptables` 鏈 `LIBVIRT_FWI`。
5. 目標 libvirt 網路存在、已啟動且為 `<forward mode='nat'/>`。
6. 目標 VM 存在、接在該 NAT 網路上，且具備固定 IP（libvirt DHCP host 保留、`kvm-vm` 靜態定義，或未受管 VM 以 `--guest-ip` 指定 DHCP 池以外的位址）；動態 DHCP 會被拒絕。
7. 連接埠衝突：同 VM 規則重疊、跨已啟用 VM 規則重疊、同網路跨 VM `guest_ip` 重疊，以及宿主機本機監聽埠衝突（透過 `ss` 檢查，預設拒絕以防誤搶宿主機 SSH 22 埠，必要時可用 `--force-host-port` 覆寫；已自動忽略 `127.0.0.0/8`、`::1` 與 `virbr0` 上的 `dnsmasq`）。
8. 來源 IP／CIDR／範圍格式、`allow`/`deny` 互斥、介面與 `listen_ip` 合法性。
9. hook 目標路徑不得為符號連結，若檔案已存在且不含 `# Managed by kvm-vm-forward` 標頭則拒絕覆蓋。

## 缺點與限制

在決定採用本工具前，請務必評估以下缺點：

1. **必須將 libvirt 改為 `firewall_backend = "iptables"`**：與 libvirt 10.4+ 預設朝原生 `nftables` 演進的方向相反；若宿主機要求純原生 `nftables`，應改用 `<forward mode='open'/>` 自行撰寫 `/etc/nftables.conf`，或改用宿主機反向代理。
2. **高度耦合宿主機防火牆狀態**：`ufw reload`、`firewall-cmd --reload` 或 `systemctl reload nftables` 都可能清空或重排 `PREROUTING`/`FORWARD` 鏈，導致轉送中斷；重載宿主機防火牆後需執行 `sudo kvm-vm-forward rebuild` 並以 `status` 確認。
3. **強制需要固定 VM IP**：不支援動態 DHCP；新增 DHCP 保留後，既有執行中的 VM 仍須自行 renew 或重開機才會拿到新 IP。
4. **與 `kvm-vm` 生命週期解耦**：執行 `kvm-vm delete`、`clone` 或 `reinstall` 不會自動刪除或調整 `/etc/kvm-vm/forwards/` 下的設定。刪除 VM 後請一併執行 `kvm-vm-forward delete <vm>`（可用 `kvm-vm-forward status` 抓出孤兒設定）。
5. **僅支援 IPv4**：不處理 IPv6 轉送或 `ip6tables`。
6. **不自動提供宿主機本機 Hairpin NAT**：從 KVM 宿主機自身連宿主機的公網 IP:port 不會經過 `PREROUTING`；從宿主機連線請直接連 VM 的 `guest_ip`。
7. **HTTP/HTTPS 多站共用 80/443 不如反向代理**：L4 DNAT 一個宿主機埠同一時間只能對應一台 VM；若有多台 Web VM 要共用 443 埠，請在宿主機使用 Nginx、Caddy 或 HAProxy。
8. **單一宿主機工具**：規則檔與 hook 僅存於本機，若使用備份還原到另一台宿主機，需在目標主機重新設定與預檢。

## 測試

離線單元與模擬整合測試（使用 mock `virsh`/`iptables`/`nft`/`ss`，不更動宿主機檔案或防火牆）：

```bash
python3 -m pytest tests/test_forward_tool.py -v
```

實機驗收建議在可測試的 KVM 宿主機（已設 `firewall_backend = "iptables"` 且開啟 `net.ipv4.ip_forward = 1`）上手動執行：

1. 準備一台接在 `default` NAT 網路且已設定 DHCP 保留或靜態 IP 的 VM。
2. 執行 `sudo kvm-vm-forward check <vm>` 確認全數通過。
3. 以 `sudo kvm-vm-forward set <vm> --rule tcp:8080:80 --dry-run` 預覽，再移除 `--dry-run` 套用。
4. 若為首次建立 hook，依提示執行一次 `systemctl restart libvirtd`（或 `virtqemud virtnetworkd`）。
5. 從 LAN 上**另一台機器**連線 `<host-ip>:8080` 驗證可達與真實來源 IP 保留，並測試 `allow`/`deny`、`disable`/`enable`、`virsh reboot <vm>`、`virsh net-destroy && virsh net-start`（驗證 `network.d` hook 保持順位）以及 `sudo kvm-vm-forward status`。
6. 測試完畢執行 `sudo kvm-vm-forward delete <vm> --yes` 確認鏈與 hook 完整清除。

Phase 9 在獨立的 NAT 網路（不是宿主機的 default 網路）上檢查過一次性 Guest。NAT 子網路內的 listen 位址會被拒絕。宿主機已在聽的 22 埠，以及兩條重疊規則，也會被拒絕。dry-run 不會寫檔。一條 TCP 與一條 UDP 規則限定單一操作者來源，套用在 NAT 子網路外的宿主機位址上。外部機器完成 TCP 交握，也收到 UDP 回覆。`delete` 移除設定、兩支 hook 與即時規則。後來有重啟一次 libvirtd。QEMU 行程編號沒有變，guest 的 SSH 仍在。ACPI 關機後規則被拆掉，再開機後規則回來，外部 TCP 經由恢復的規則連到 guest。轉送還開著時，改 DHCP 保留會被拒絕。停止再啟動該 NAT 網路後，轉送的跳轉規則仍排在最前面。
