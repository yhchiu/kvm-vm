[English](README.md) | 繁體中文

# kvm-vm

適用於 KVM/libvirt 的輕量級宣告式 VM 管理工具。

透過 YAML 定義檔管理單一宿主機上的 VM 生命週期，無須額外的常駐管理服務或中央控制平面。`kvm-vm` 使用標準工具（`virt-install`、`virsh`、`qemu-img`、cloud-init），並為每台建立的 VM 保存兩份紀錄：生效定義檔與狀態清單。之後的 `reinstall`、`clone`、`delete` 等指令都依這些紀錄運作，不必猜測 VM 當初是怎麼建立的。

它取代的是手寫的 `virt-install` 指令，而不是 OpenStack 或 Proxmox。詳見[kvm-vm 不做的事](#kvm-vm-不做的事)。

- [快速上手](#快速上手)
- [常用指令](#常用指令)
- [監控](#監控)
- [文件導覽](#文件導覽)
- [升級與遷移](docs/upgrade.zh-TW.md)
- [安全規則](#安全規則)
- [系統需求](#系統需求)
- [kvm-vm 不做的事](#kvm-vm-不做的事)

## 快速上手

以下步驟會在 libvirt 的 `default` NAT 網路上建立第一台 VM，不需更動宿主機的網路設定。請在 KVM 宿主機上執行。

**1. 安裝宿主機套件。**

Debian / Ubuntu：

```bash
sudo apt install qemu-system-x86 qemu-utils libvirt-daemon-system libvirt-clients \
  virt-install cloud-image-utils python3 python3-yaml \
  guestfs-tools libosinfo-bin iproute2 openssh-client openssl
```

RHEL / Rocky Linux / AlmaLinux 9 以上：

```bash
sudo dnf install qemu-kvm qemu-img libvirt virt-install xorriso python3 python3-pyyaml \
  guestfs-tools libosinfo iproute openssh-clients openssl
for drv in qemu network nodedev nwfilter secret storage interface; do
  sudo systemctl start virt${drv}d{,-ro,-admin}.socket
done
```

RHEL 9 以上使用 libvirt 的模組化 daemon（`virtqemud` 等），安裝套件時就已設為啟用；上面的迴圈取自 Red Hat 文件，可在不重開機的情況下啟動它們。請勿再啟用 `libvirtd`，它與模組化 daemon 互相衝突。

較舊的發行版請見[系統需求](#系統需求)。

**2. 安裝 kvm-vm**（在本專案的 checkout 目錄中）：

```bash
sudo ./install.sh
```

會安裝 `/usr/local/sbin/kvm-vm`、輔助工具 `kvm-vm-bridge`、`kvm-vm-check`、`kvm-vm-forward`、`kvm-vm-nat-ip` 與 `kvm-vm-ip`、內建 VM 範本並建立所需目錄。重新執行即可升級。安裝程式使用 POSIX `sh`，不需要 Bash，也可以執行 `sudo sh ./install.sh`。其他安裝設定腳本仍可能需要 Bash。

**3. 確認已有 SSH 金鑰。** 範例使用 `~/.ssh/id_ed25519.pub`，若不存在，請用 `ssh-keygen -t ed25519` 建立。

**4. 確認 NAT 網路已啟動。**

```bash
sudo virsh net-list --all
```

若 `default` 不是 `active`，請啟動並設定自動啟動：

```bash
sudo virsh net-start default
sudo virsh net-autostart default
```

**5. 從已安裝的範本建立 VM。** `debian13-nat`（[原始 YAML](examples/debian13-nat.yaml)）描述一台名為 `debian13-nat01` 的 Debian 13 VM，有 2 個 vCPU、4 GiB 記憶體與 40 GiB 磁碟。

```bash
kvm-vm template list
kvm-vm template show debian13-nat
sudo kvm-vm validate @debian13-nat          # 檢查檔案並列出所有值
sudo kvm-vm create @debian13-nat --dry-run  # 一併檢查宿主機
sudo kvm-vm create @debian13-nat
```

`create` 會自動驗證定義檔及執行宿主機預檢，再顯示生效定義檔並要求確認（Enter 預設 yes）。自動化請使用 `create --yes`；`--dry-run` 不會提示確認。

若要調整部分值而不修改 YAML，可使用[環境變數覆寫](docs/configuration.zh-TW.md#環境變數覆寫)。下例以同一範本預演第二台資源較多的 VM `debian13-nat02`（移除 `--dry-run` 即實際建立）：

```bash
sudo KVM_VM_NAME=debian13-nat02 KVM_VM_VCPUS=4 KVM_VM_MEMORY=8192 KVM_VM_DISK=80 \
  kvm-vm create @debian13-nat --dry-run
```

第一次執行會下載 Debian 雲端映像檔，可能需要幾分鐘。

若要在僅支援 x86-64-v2 的主機上使用 AlmaLinux 10，可執行 `sudo kvm-vm create @almalinux10-v2-nat --dry-run` 預演。標準版 `@almalinux10-nat` 需要 v3。詳見[主機預設值](docs/configuration.zh-TW.md#主機設定檔)。

**6. 連線。** VM 開機後，cloud-init 需要一兩分鐘完成設定。

```bash
sudo kvm-vm list --ips    # 查詢位址
ssh admin@<vm-ip>         # admin 即 cloud_init.user
```

要移除這台測試 VM：`sudo kvm-vm delete debian13-nat01 --force --yes`。

**下一步**：參考 [VM 範本](docs/templates.zh-TW.md)選擇其他發行版或自訂範本，參考 [VM 定義檔參考](docs/configuration.zh-TW.md)撰寫自己的定義檔，並用橋接或 Macvtap 模式讓 VM 接上 LAN（[網路設定](docs/networking.zh-TW.md)）。

## 常用指令

請以 root 執行，例如透過 `sudo`。`kvm-vm 指令 --help` 會列出所有選項，[指令參考](docs/commands.zh-TW.md)有詳細說明。

| 想做的事 | 指令 |
|---|---|
| 檢查定義檔（離線） | `kvm-vm validate vm.yaml` |
| 在此宿主機預演建立 | `kvm-vm create vm.yaml --dry-run` |
| 列出／查看範本 | `kvm-vm template list` / `kvm-vm template show NAME` |
| 從範本建立 VM | `kvm-vm create @debian13-nat` |
| 從 YAML 檔案建立 VM | `kvm-vm create vm.yaml` |
| 列出 VM 與位址 | `kvm-vm list --ips` |
| 查看單台 VM 詳細資訊 | `kvm-vm status web01` |
| 查看 VM CPU、記憶體和 I/O 資源 | `kvm-vm monitor web01` |
| 查詢監控 Host UUID 與 VM UUID | `kvm-vm identity --json` |
| Prometheus VM 監控指標 | `kvm-vm exporter --managed` |
| 開啟序列主控台（按 `Ctrl+]` 離開） | `kvm-vm console web01` |
| 線上重設管理帳號密碼（QGA） | `kvm-vm reset-password web01 --password-file /root/credentials/new.json` |
| 重灌作業系統並保留設定 | `kvm-vm reinstall web01 [--os debian13]` |
| 複製一台已關機的 VM | `kvm-vm clone web01 web02.yaml` |
| 刪除 VM 與 kvm-vm 建立的檔案 | `kvm-vm delete web01` |
| 從 libvirt 移除 VM 但保留檔案 | `kvm-vm delete web01 --keep-storage` |
| 變更前建立回復點 | `kvm-vm snapshot create web01` |
| 保留變更 | `kvm-vm snapshot delete web01 --yes` |
| 撤銷變更 | `kvm-vm snapshot rollback web01 --yes --force` |
| 還原前檢查備份 | `kvm-vm backup check /backups/web01` |

Prometheus metrics endpoint、systemd、PromQL 與安全設定請見 [Prometheus 指標輸出](docs/prometheus.zh-TW.md)。

**快速建立 Prometheus + Grafana Dashboard：** `sudo ./tools/setup-monitoring.sh`（需已安裝 Docker Engine + Compose v2）；請見 [Docker 本機 VM 監控](docs/monitoring-stack.zh-TW.md)。

常用選項：`--dry-run` 只檢查不變更，`--yes` 略過確認提示（用於腳本），`--force` 先強制關閉執行中的 VM，`--no-start` 讓 VM 保持關機。

## 監控

從[監控架構與文件導覽](docs/monitoring.zh-TW.md)開始：Local 本機歷史、Agent 跨 NAT 集中上報、Hybrid 同時保留本機歷史及中央資料。支援 Host/VM UUID、Host Inventory、Writer 憑證、告警、獨立 Observer 與既有 VM Panel 整合。

| 使用情境 | 指南 |
|---|---|
| 單台 KVM Host | [本機監控](docs/monitoring-stack.zh-TW.md) |
| 跨機房集中監控 | [中央部署與操作](docs/central-monitoring.zh-TW.md) |
| 已有多用戶控制台 | [Panel 整合](docs/integration/monitoring-api.zh-TW.md) |
| 驗收與測試 | [監控驗收](docs/monitoring-acceptance.zh-TW.md) |

中央 Grafana 與 TSDB 只供管理員，`customer-readiness` 維持 BLOCKED。Panel 是受信任私有查詢服務，客戶功能須另行實機驗收。

既有 VM 可使用 `sudo kvm-vm maintenance apply web01 --profile balanced --yes` 套用錯峰政策，並以 `kvm-vm maintenance status web01` 檢查；不需重灌。詳見 [Guest 維護排程](docs/maintenance.zh-TW.md)。

## 文件導覽

| 我想要… | 請閱讀 |
|---|---|
| 使用或自訂 VM 範本 | [VM 範本](docs/templates.zh-TW.md) |
| 撰寫 VM 定義檔：欄位、預設值、映像檔、覆寫 | [VM 定義檔參考](docs/configuration.zh-TW.md) |
| 分散 Guest 維護作業並選擇性降低資源優先權 | [Guest 維護排程](docs/maintenance.zh-TW.md) |
| 在橋接、NAT、Macvtap 之間做選擇 | [網路設定](docs/networking.zh-TW.md) |
| 建立橋接模式需要的宿主機 bridge | [宿主機 bridge 設定](docs/bridge-host.zh-TW.md) |
| 讓 NAT VM 的連接埠透過 libvirt hook 對外轉送 | [NAT VM 連接埠轉送（kvm-vm-forward）](docs/forward-nat.zh-TW.md) |
| 在動態 DHCP 與固定 IP 之間切換 NAT VM | [NAT VM 動態／固定 IP 切換（kvm-vm-nat-ip）](docs/nat-ip.zh-TW.md) |
| 修改 Bridge／Macvtap VM IPv4／IPv6 與宣告設定 | [Guest IP 維護（kvm-vm-ip）](docs/guest-ip.zh-TW.md) |
| 巡檢宿主機、檢查設定漂移並診斷 VM 至 SSD 的 TRIM 傳遞 | [宿主機巡檢、設定漂移與 TRIM 診斷（kvm-vm-check）](docs/kvm-vm-check.zh-TW.md) |
| 查詢指令的作用 | [指令參考](docs/commands.zh-TW.md) |
| 整合 Prometheus 監控 | [Prometheus 指標輸出](docs/prometheus.zh-TW.md) |
| 從主控台登入，或重新取得存取權 | [存取與安全](docs/access.zh-TW.md) |
| 安全地使用快照 | [Snapshots](docs/snapshots.md)（英文） |
| 備份 VM 並在另一台宿主機還原 | [Backup and Restore](docs/full-backup-restore.md)（英文） |
| 了解 clone、reinstall、delete 為何拒絕執行 | [Lifecycle operations around recovery state](docs/lifecycle-recovery-safety.md)（英文） |
| 執行測試 | [測試](tests/README.zh-TW.md) |
| 查詢 Snapshot、Backup 等術語 | [Glossary](GLOSSARY.md)（英文） |
| 了解設計背後的理由 | [架構決策紀錄](docs/adr/)（英文） |

未完成的 Guest IP 更新需要明確復原（`kvm-vm-ip recover NAME --resume` 或 `--rollback`），才可繼續受管生命週期／IP／NAT IP／Forward 寫入。請參考 [Guest IP 復原 Runbook](docs/guest-ip.zh-TW.md#失敗復原)。3.0.0 已啟用原生管理。實機結果與尚未通過的發布條件見[驗收報告](tests/evidence/v3-final/README.md)。

## 安全規則

- **`delete` 只移除 kvm-vm 建立的東西**：系統磁碟、cloud-init 檔案、定義檔與狀態。你掛載的資料磁碟永遠不會被刪除。
- **`reinstall` 會清除系統磁碟**，但保留設定與資料磁碟。
- **`clone` 只能用於已關機的 VM**，且只複製系統磁碟。
- **破壞性指令會先確認。** `delete` 與 `reinstall` 會要求輸入 VM 名稱，除非加上 `--yes`；遇到執行中的 VM 會拒絕，除非加上 `--force`。
- **快照不是備份。** 它是同一個儲存空間上、一個短期的回復點。若要能承受宿主機損毀，請使用[備份流程](docs/full-backup-restore.md)（英文）。
- **密碼預設鎖定，SSH 僅接受金鑰。** Console 密碼登入需明確開啟。
- **使用 Macvtap 時，宿主機無法透過網路連到自己的 VM。** 請從其他機器連線，或使用主控台。

## 系統需求

- 具備 KVM（`/dev/kvm`）與 libvirt 的 Linux 宿主機，透過 `qemu:///system` 使用。kvm-vm 已在 Debian 13 與 AlmaLinux 9.8 宿主機上測試。
- Python 3.8 以上與 PyYAML。不需要 libvirt 的 Python 綁定：kvm-vm 直接執行 `virsh`、`virt-install`、`qemu-img`。
- 建立 cloud-init seed 映像檔的工具：`cloud-localds`、`genisoimage`、`mkisofs`、`xorrisofs` 或 `xorriso`，kvm-vm 使用第一個找到的。
- `clone` 需要：`virt-sysprep` 與 `virt-customize`（套件 `guestfs-tools`）。
- Macvtap 需要：`ip`（套件 `iproute2` 或 `iproute`）。
- Console 密碼登入需要：`openssl`。
- 建議安裝：`osinfo-query`（套件 `libosinfo-bin` 或 `libosinfo`）。沒有它時，所有 VM 都使用 `generic` OS variant。

較舊的發行版：

- Debian 11 以前：以 `virtinst` 取代 `virt-install`，以 `libguestfs-tools` 取代 `guestfs-tools`。
- RHEL 8 系列：預設的 `python3` 是 3.6，對 kvm-vm 來說太舊，且這類宿主機未經測試。套件名稱也不同：以 `genisoimage` 取代 `xorriso`，以 `libguestfs-tools` 取代 `guestfs-tools`。

## kvm-vm 不做的事

kvm-vm 管理的是單一宿主機上的 VM。它不會：

- 即時遷移 VM，或管理叢集、Ceph/RBD 等共享儲存；
- 為每台 VM 保留超過一個快照，或自行製作備份（它只在還原前檢查備份）；
- 加入第二張網卡、設定 VLAN tag，或管理資料磁碟（你可以自行掛載資料磁碟，kvm-vm 不會動它們）；
- 準備 Windows guest；
- 讓既有 VM 跟著修改後的定義檔變更（不做 drift correction）；
- 建立或修改宿主機 bridge、防火牆規則、libvirt 網路／hook 或實體網卡。選用的
  [kvm-vm-bridge](docs/bridge-host.zh-TW.md) 可以在你執行它時建立一座 bridge，選用的
  [kvm-vm-forward](docs/forward-nat.zh-TW.md) 可管理 NAT 連接埠轉送，選用的
  [kvm-vm-nat-ip](docs/nat-ip.zh-TW.md) 可管理 NAT DHCP 固定 IP 保留。

## 開發

```bash
python3 -m pytest tests -q   # 離線測試；實機測試除非以 root 在 KVM 宿主機上執行，否則會略過
bash tests/smoke.sh
```

實機測試請見[測試](tests/README.zh-TW.md)。

## 授權

GPL-3.0，詳見 [LICENSE](LICENSE)。

### v3.1.0

現在可在 `/etc/kvm-vm/config.env` 設定宿主機預設值，並使用指向固定目標的符號連結作為 VM 磁碟目錄。`create` 和 `reinstall` 會檢查映像檔的 CPU 需求，並支援在 x86-64-v2 主機上使用 AlmaLinux 10。

### v3.0.0

新建 VM 預設使用原生管理資料。既有 VM 保留舊格式，直到管理員明確執行遷移啟用。請一併安裝隨附工具，並在啟用前驗證備份可還原。詳見[升級與降版手冊](docs/upgrade.zh-TW.md)。
