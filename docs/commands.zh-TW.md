[English](commands.md) | 繁體中文

# 指令參考

```text
kvm-vm template list
kvm-vm template show <NAME>
kvm-vm validate (<vm.yaml> | @NAME | --template NAME) [--clone]
kvm-vm create (<vm.yaml> | @NAME | --template NAME) [--console-password-file <path>] [--refresh-image] [--no-start] [--allow-ip-conflict] [--dry-run] [--yes]
kvm-vm list [--managed] [--ips]
kvm-vm status <vm>
kvm-vm identity [--json]
kvm-vm monitor [<vm>] [--managed] [--interval <seconds>] [--count <n>] [--json]
kvm-vm exporter [<vm>] [--managed] [--listen <ipv4>] [--port <port>] [--interval <seconds>] [--timeout <seconds>]
kvm-vm console <vm>
kvm-vm reset-password <vm> --password-file <path> [--enable-console] [--timeout <seconds>] [--dry-run] [--yes]
kvm-vm maintenance preview <vm> [--profile none|balanced | --policy <policy.yaml>]
kvm-vm maintenance status <vm>
kvm-vm maintenance apply <vm> [--profile none|balanced | --policy <policy.yaml>] [--dry-run] [--yes]
kvm-vm maintenance remove <vm> [--dry-run] [--yes]
kvm-vm reinstall <vm> [--os <alias|url|path> | --image-url <url> | --image-path <path>] [--os-variant <variant>]
                      [--console-password-file <path>] [--refresh-image] [--no-start] [--allow-ip-conflict] [--dry-run] [--yes] [--force]
kvm-vm clone <source-vm> (<target.yaml> | @NAME | --template NAME) [--console-password-file <path>] [--no-start] [--allow-ip-conflict] [--dry-run]
kvm-vm delete <vm> [--yes] [--force] [--keep-storage]
kvm-vm snapshot create <vm> [--no-quiesce] [--dry-run]
kvm-vm snapshot status <vm>
kvm-vm snapshot delete <vm> [--yes]
kvm-vm snapshot rollback <vm> [--yes] [--force] [--no-start]
kvm-vm backup check <backup-dir> [--until <checkpoint>]
```

`kvm-vm --help` 與 `kvm-vm 指令 --help` 會列出相同的選項。

- [開始之前](#開始之前)
- [template](#template) · [validate](#validate) · [create](#create) · [list](#list) · [status](#status) · [monitor](#monitor) · [identity](#identity) · [exporter](#exporter) · [console](#console)
- [reinstall](#reinstall) · [clone](#clone) · [delete](#delete)
- [reset-password](#reset-password) · [maintenance](#maintenance) · [snapshot](#snapshot) · [backup check](#backup-check)
- [指令拒絕執行時](#指令拒絕執行時)

## 開始之前

請以 root 執行 kvm-vm，例如透過 `sudo`。它管理系統層級的 libvirt（`qemu:///system`）與 `/var/lib` 下的檔案。只有 `validate` 不需要 root。

多個指令共用的選項：

| 選項 | 適用指令 | 作用 |
|---|---|---|
| `--dry-run` | `maintenance apply`、`maintenance remove` | 預覽政策及排程，不連線 Guest。 |
| `--dry-run` | `create`、`clone`、`reinstall`、`snapshot create` | 執行檢查後停止，不做任何變更：不下載、不改磁碟、不定義 VM。`create`、`clone`、`reinstall` 另會輸出生效定義檔。基底映像檔已經在磁碟上時，`create` 與 `reinstall` 也會拒絕小於該映像檔虛擬大小的 `disk_gib`。`clone` 會拒絕小於來源磁碟的 `disk_gib`。dry-run 不會為了量測大小而下載映像檔。 |
| `--no-start` | `create`、`clone`、`reinstall`、`snapshot rollback` | 完成後讓 VM 保持關機，例如想先檢查 `virsh dumpxml`。 |
| `--allow-ip-conflict` | `create`、`clone`、`reinstall` | 預建替換機時允許本機靜態 IP 衝突並改為警告；**必須搭配 `--no-start`**（或定義檔設 `vm.start: false`），詳見[本機固定 IP 重複檢查](networking.zh-TW.md#本機固定-ip-重複檢查)。 |
| `--yes` | `create`、`reset-password`、`maintenance apply`、`maintenance remove`、`reinstall`、`delete`、`snapshot delete`、`snapshot rollback` | 略過確認提示。沒有終端機時（例如腳本中）必須使用。 |
| `--force` | `reinstall`、`delete`、`snapshot rollback` | 先強制關閉執行中的 VM（`virsh destroy`）。未指定時，執行中的 VM 會被拒絕。 |
| `--console-password-file` | `create`、`clone`、`reinstall` | 新 Console 密碼的寫入位置。定義檔設定 `console_password: true` 時必填，否則指定會報錯。詳見[存取與安全](access.zh-TW.md#console-密碼登入)。 |

`create`、`clone`、`reinstall`、`delete`、`reset-password`、`maintenance apply`、`maintenance remove` 以及會變更狀態的 `snapshot` 指令會取得鎖 `/var/lib/kvm-vm/state/.lifecycle-lock`，同一時間只會有一個在執行。遇到鎖的指令會立即停止。若先前的執行被中斷，鎖會留著；移除前請先閱讀 [Sequencing and interrupted operations](lifecycle-recovery-safety.md#sequencing-and-interrupted-operations)（英文）。`--dry-run` 同樣會取得這把鎖，因為它仍是生命週期指令。狀態目錄無法寫入時，指令以 `ERROR:` 結束，不會印出 Python traceback。請以 root 執行。

## reset-password

```bash
sudo kvm-vm reset-password web01 --password-file /root/credentials/web01-new.json --dry-run
sudo kvm-vm reset-password web01 --password-file /root/credentials/web01-new.json --yes
```

運行中的受管 Linux VM 必須有可用的 QGA（含 `guest-set-user-password` 及 `guest-exec`）、已完成 cloud-init，以及可驗證的 SSH key-only 政策。只重設有效定義檔指定的非 root 管理帳號。若原有 `console_password: false`，必須另加 `--enable-console`；成功後會保存 `console_password: true`。`--dry-run` 會連線 Guest 做唯讀預檢，但不產生密碼；`--yes` 只略過確認。`--timeout` 是 virsh 密碼 RPC 的逾時秒數（1–300，預設 30），預檢另有其時限。請見 [線上重設密碼](access.zh-TW.md#線上重設密碼qga) 的安全要求與故障處理。

## maintenance

```bash
sudo kvm-vm maintenance preview web01 --profile balanced
sudo kvm-vm maintenance apply web01 --profile balanced --yes
sudo kvm-vm maintenance status web01
sudo kvm-vm maintenance remove web01 --yes
```

`preview` 及 `--dry-run` 只在 Host 預覽；`status` 透過 Guest Agent 讀取實際排程及受管 service 資源設定。可用 `--policy` 指定選用的 `resources`。`apply` / `remove` 需運行中的受管 VM、Guest Agent 及確認（或 `--yes`），沿用 lifecycle lock，成功後更新有效定義檔。完整政策、限制及故障恢復見 [Guest 維護錯峰排程](maintenance.zh-TW.md#從-host-管理既有-vm)。

## template

列出已安裝範本的名稱、來源及類型，或查看原始 YAML：

```sh
kvm-vm template list
kvm-vm template show ubuntu24-nat
sudo kvm-vm validate @ubuntu24-nat
sudo kvm-vm create --template ubuntu24-nat --dry-run
sudo kvm-vm clone nat01 @clone-target-nat --dry-run
```

`validate`、`create` 及 `clone` 可使用 `@NAME` 或 `--template NAME` 取代一般定義檔路徑，`.yaml` 可省略。自訂範本優先於內建範本；不合法的自訂範本不會 fallback。安裝、命名、路徑與範例詳見 [VM 範本](templates.zh-TW.md)。

## validate

```bash
kvm-vm validate web01.yaml
kvm-vm validate --clone web02.yaml     # clone 目標，不需映像檔
```

讀取定義檔，套用預設值與[環境變數覆寫](configuration.zh-TW.md#環境變數覆寫)，讀取 SSH 金鑰檔，然後輸出生效定義檔。它不連線 libvirt，因此抓不到宿主機的問題（例如 bridge 不存在，或 FORWARD 政策會丟掉橋接訪客的 IPv4）；這類問題請用 `create --dry-run`。防火牆警告見[橋接訪客與宿主機防火牆](networking.zh-TW.md#橋接訪客與宿主機防火牆)。

## create

```bash
sudo kvm-vm create web01.yaml
sudo kvm-vm create web01.yaml --dry-run
sudo kvm-vm create web01.yaml --yes
```

1. 執行與 `validate` 相同的定義檔及 SSH 金鑰驗證，再執行宿主機預檢（[CPU 相容性](configuration.zh-TW.md#cpu-模型)、名稱、網路、殘留檔案、憑證路徑、已快取映像檔大小）。`mac: auto` 時挑選 MAC 位址。通過後顯示生效定義檔，並詢問 `Create VM 'NAME'? [Y/n]`。直接按 Enter 或輸入 `y`／`yes` 繼續，其他輸入取消。
2. 若映像檔尚未快取則下載（`--refresh-image` 會重新下載，詳見[映像檔快取](configuration.zh-TW.md#映像檔快取與---refresh-image)）。
3. 把映像檔複製成新磁碟 `/var/lib/libvirt/images/vm/NAME.qcow2`，並擴充到 `disk_gib`。
4. 寫入 cloud-init seed，並以 `virt-install` 定義 VM。
5. 儲存生效定義檔與狀態清單。

`--yes` 略過互動式預覽與確認，不略過驗證或預檢。非互動式執行必須指定 `--yes`，但 `--dry-run` 不需要。Dry run 不會提示確認，也不會建立 VM。取消時回傳非零結束碼，不下載映像檔或建立 VM 相關檔案。

VM 開機後指令就會結束。之後 cloud-init 會設定 guest，需要一分鐘以上。可在 guest 上等待它完成：

```bash
ssh admin@<vm-ip> sudo cloud-init status --wait
```

若 `create` 在定義 VM 之前失敗，只會刪除本次建立的檔案。若失敗發生在任何檔案建立之前，訊息會說明本次沒有留下檔案，不會宣稱檔案已保留供復原。之後的失敗會保留所有檔案供檢查，重試時也不會覆寫殘留檔案。若 libvirt 中已沒有該 VM，只剩 kvm-vm 的狀態與定義檔，`create` 可以重新使用該名稱。詳見 [Lifecycle operations around recovery state](lifecycle-recovery-safety.md#sequencing-and-interrupted-operations)（英文）。

## list

```bash
sudo kvm-vm list              # 所有 libvirt VM，速度快
sudo kvm-vm list --managed    # 只列出 kvm-vm 建立的 VM
sudo kvm-vm list --ips        # 一併查詢位址（較慢）
```

欄位：名稱、狀態、是否由 kvm-vm 管理、自動啟動、vCPU、記憶體與位址。`--ips` 的資料來源請見[查詢 VM 位址](networking.zh-TW.md#查詢-vm-位址)。

## status

```bash
sudo kvm-vm status web01
```

顯示 libvirt domain 資訊、kvm-vm 狀態清單、快照狀態、磁碟、網卡與已知位址。
Disks 區段同時列出各磁碟／LUN 的邏輯容量 `Capacity`（二進位單位，取自
`virsh domblkinfo`）、裝置名稱與來源。無法取得容量或可卸除媒體時顯示 `-`；
此容量並非 Host 實際配置空間或 Guest 檔案系統使用量。

## monitor

```bash
sudo kvm-vm monitor web01                         # 1 秒後輸出一次
sudo kvm-vm monitor                               # 監控宿主機上所有 VM
sudo kvm-vm monitor --managed --interval 5 --count 0  # 每 5 秒更新，Ctrl+C 結束
sudo kvm-vm monitor web01 --interval 2 --count 10 --json  # 10 筆 NDJSON 資料
```

`monitor` 比較前後兩次 `virsh domstats --raw` 採樣；每次採樣前後核對 UUID／名稱映射。JSON 包含 `vm_id`、裝置計數器、讀寫 IOPS 與 Guest 記憶體資料新鮮度。
**完全唯讀**：不安裝 Guest Agent、不新增常駐程式、不修改 VM 或監控設定。
CPU 與 I/O 是累積計數器，需要在兩次採樣之間計算差值。
`--count 0` 持續監控，預設 `--count 1`；`--interval` 可設 0.1～3600 秒。
省略 VM 名稱代表監控所有 libvirt VM；`--managed` 僅保留 kvm-vm 管理的 VM。
`--json` 使用每次採樣一行 JSON（NDJSON），同時提供個別磁碟、網卡的原始計數器，方便外部程式整合。

欄位與含義：

- `CPU`：以**該 VM 的 vCPU 數**為分母的 CPU 使用率（通常 0～100%）。JSON
  另提供 `cpu_host_percent`，此時 100% 代表一顆 Host CPU 核心，4 vCPU VM
  可達約 400%。
- `GUEST RAM`：Guest 估計無法立即回收的記憶體／目前分配記憶體。只有收到夠新的
  balloon 統計資料，才使用 `balloon.available - balloon.usable` 估算使用量。
  無法取得時顯示 `-`，不會把已分配記憶體誤當成已使用記憶體。
- `QEMU RSS`：宿主機上 QEMU process 的常駐記憶體，**不等於** Guest 已用 RAM。
- `DISK SIZE`：libvirt 回報的 VM 各 block device 邏輯容量加總（JSON 欄位
  `disk_capacity_bytes`）。部分裝置未回報時只加總已知容量；全部未知時顯示 `-`。
- `DISK PHYS`：libvirt 回報的磁碟來源實體大小，不等於 Guest 檔案系統的已用空間，
  也不包含 Snapshot backing chain 的完整佔用量。
- `DISK R/s`、`DISK W/s`、`NET RX/s`、`NET TX/s`：所有磁碟、網卡的
  每秒讀寫位元組數（對網路而言，方向以 Guest 為準）。關機、缺少計數器或
  裝置剛出現時，顯示 `-`／JSON `null`，不偽造為 0；單位為 KiB/MiB 等二進位位元組。

若 `GUEST RAM` 的使用量顯示 `-`，可能是 Guest balloon driver 沒有提供統計，
或尚未設定定期取樣。管理員可視情況手動執行
`virsh dommemstat web01 --period 10 --live` 啟用即時更新，
但此指令會改變執行中的 domain 設定，**`monitor` 不會自動執行**。
CPU、磁碟與網路統計不需要 Guest Agent。此功能只提供即時採樣，
不包含歷史儲存、告警、Guest 檔案系統使用量或宿主機整體監控。

## identity

```sh
sudo kvm-vm identity --json
```

唯讀查詢保存的監控 Host UUID 與所有可見的 libvirt Domain UUID（含關機及非本套件建立的 VM）。未保存遠端監控身分時 Host 欄位為 null；不產生 UUID、不代表寫入在線或客戶歸屬。詳見 [Identity CLI 契約](integration/identity.zh-TW.md)。

## exporter

```sh
sudo kvm-vm exporter --managed
curl http://127.0.0.1:9179/metrics
```

提供 Prometheus 相容 VM 指標，背景定期使用 libvirt 唯讀採樣，不需要額外
Python 相依或預設啟用的服務。請見 [Prometheus 指標輸出](prometheus.zh-TW.md)。

## console

```bash
sudo kvm-vm console web01
```

連上序列主控台，按 `Ctrl+]` 離開。連上主控台不會解鎖任何密碼；若要在主控台登入，請見 [Console 密碼登入](access.zh-TW.md#console-密碼登入)，或離線[設定管理帳號密碼](access.zh-TW.md#設定管理帳號密碼)。

## reinstall

Reinstall 以全新的雲端映像檔取代 VM 的系統磁碟。**系統磁碟上的所有資料都會消失**。你另外掛載的資料磁碟會維持掛載且不受影響。

```bash
sudo kvm-vm reinstall web01                     # 沿用原本的作業系統
sudo kvm-vm reinstall web01 --os debian13       # 換成另一個作業系統
sudo kvm-vm reinstall web01 --os rocky9 --force --yes   # 腳本中、VM 執行中
```

沿用已儲存定義檔的項目：vCPU、記憶體、磁碟大小、MAC 位址、IP 設定、cloud-init 使用者與 SSH 金鑰、SSH 連接埠、Console 密碼設定，以及網路連接方式（橋接、NAT 網路或 Macvtap parent）。環境變數覆寫會被忽略。

會改變的項目：guest 會產生新的 SSH host key，SSH 用戶端會警告金鑰已變更（可用 `ssh-keygen -R <vm-ip>` 移除舊紀錄）。若開啟了 Console 密碼登入，必須提供並會產生新密碼，舊密碼失效。

| 選項 | 意義 |
|---|---|
| `--os <alias\|url\|path>` | [內建別名](configuration.zh-TW.md#內建別名)、映像檔 URL 或本機映像檔路徑。 |
| `--image-url <url>` | 使用此映像檔 URL。 |
| `--image-path <path>` | 使用此本機映像檔。 |
| `--os-variant <variant>` | 指定 `virt-install` 使用的 libosinfo variant。 |
| `--refresh-image` | 即使已快取也重新下載映像檔。 |
| `--console-password-file <path>` | 開啟 Console 密碼登入時必填。新密碼會在 VM 關機或替換磁碟之前寫入。 |
| `--no-start`、`--dry-run`、`--yes`、`--force` | 詳見[開始之前](#開始之前)。 |

`--os`、`--image-url`、`--image-path` 只能擇一使用。

`--dry-run` 會檢查定義檔、所選映像檔的 [CPU 相容性](configuration.zh-TW.md#cpu-模型)、網路、SSH 金鑰與憑證路徑。快照、checkpoint 與磁碟相依性檢查只在實際 reinstall 時執行。

若 reinstall 被中斷，請見 [Interrupted reinstall](lifecycle-recovery-safety.md#interrupted-reinstall)（英文）。

## clone

Clone 把一台已關機 VM 的系統磁碟複製成一台身分獨立的新 VM。

```bash
sudo virsh shutdown web01
sudo virsh domstate web01            # 等到顯示 "shut off"
kvm-vm validate --clone web02.yaml
sudo kvm-vm clone web01 web02.yaml
```

目標定義檔的寫法請參考 [`examples/clone-target.yaml`](../examples/clone-target.yaml)。它沒有 `storage.image`，因為來源磁碟就是映像檔。省略 `disk_gib` 時，新 VM 沿用來源磁碟大小。

處理流程：

```text
來源系統磁碟
      |
      +-- qemu-img convert --> 新的獨立 qcow2
                                  |
                                  +-- virt-sysprep，只執行選定的操作：
                                  |     machine-id, ssh-hostkeys, net-hostname,
                                  |     net-hwaddr, dhcp-client-state,
                                  |     udev-persistent-net, lvm-system-devices,
                                  |     random-seed
                                  |
                                  +-- cloud-init clean
                                  |
                                  +-- 新的 MAC 位址與 cloud-init instance ID
                                  |
                                  +-- 套用目標 YAML 的網路、使用者與 SSH 設定
```

kvm-vm 不會執行 `virt-sysprep` 的預設操作集，因此 guest 內的使用者帳號與應用程式資料都會保留。來源 VM 不會被修改。

Clone 會沿用來源的 OS variant，讓 `virt-install` 給它相同的虛擬硬體預設值。若要使用其他 variant（例如來源 guest 曾原地升級），請在目標定義檔設定 `vm.os_variant`。詳見 [os_variant](configuration.zh-TW.md#os_variant)。`clone --dry-run` 會顯示沿用的值；`validate --clone` 不知道來源是哪台 VM，因此無法顯示。

限制：

- 僅支援 Linux guest（`virt-sysprep` 的限制）。
- 來源 VM 必須關機。
- 來源系統磁碟必須是獨立的 qcow2 或 raw 檔案。
- 只複製系統磁碟，不複製資料磁碟。
- 目標磁碟不可小於來源。可以更大，但需由 guest 的 cloud-init 或工具擴充分割區與檔案系統。
- 有快照、checkpoint、backing chain 或執行中工作的 VM 會被拒絕。

Clone 的 Console 密碼請見 [Clone 與 reinstall](access.zh-TW.md#clone-與-reinstall)。

### 檢查 virt-sysprep 支援

`kvm-vm clone ... --dry-run` 會以上述操作對來源磁碟執行 `virt-sysprep --dry-run`，這是最快的檢查方式。kvm-vm 至少需要 `machine-id` 與 `ssh-hostkeys`；宿主機的 `virt-sysprep` 沒有的其他操作會被略過。

要測試還不是 VM 的映像檔：

```bash
virt-sysprep --list-operations         # 此宿主機支援的操作
virt-inspector -a /path/to/image.qcow2 # 必須能辨識作業系統與掛載點
virt-sysprep --dry-run -a /path/to/image.qcow2 \
  --operations machine-id,ssh-hostkeys,net-hostname,net-hwaddr,dhcp-client-state,udev-persistent-net,lvm-system-devices,random-seed
```

若最後一個指令沒有掛載錯誤或「無法辨識作業系統」的警告，該映像檔即可用於 clone。

## delete

```bash
sudo kvm-vm delete web01                # 要求輸入名稱確認
sudo kvm-vm delete web01 --yes          # 不提示
sudo kvm-vm delete web01 --force --yes  # 也強制關閉執行中的 VM
sudo kvm-vm delete web01 --keep-storage # 只取消定義，保留所有檔案
```

對 kvm-vm 建立的 VM，`delete` 會移除 libvirt domain，以及 kvm-vm 記錄的檔案：系統磁碟、cloud-init 檔案、生效定義檔與狀態清單。它絕不使用 `virsh undefine --remove-all-storage`，因此你之後掛載的資料磁碟永遠不會被刪除。Console 密碼檔也不會被刪除，請自行清理。

- 執行中的 VM 會被拒絕，除非加上 `--force`。
- `--keep-storage` 只移除 libvirt domain。kvm-vm 會保留磁碟、cloud-init 檔案、定義檔、狀態與 NVRAM，避免檔案在不知情下變成孤兒。
- 不是 kvm-vm 建立的 VM，只允許 `--keep-storage`。

## snapshot

快照（Snapshot）是每台 VM 一個、在高風險變更前建立的短期回復點。它與 VM 位於同一台宿主機與同一個儲存空間，因此**不是備份**。

```bash
sudo kvm-vm snapshot create web01                  # 執行中或關機皆可，不需重開機
sudo kvm-vm snapshot status web01                  # none、ready 或 needs attention
sudo kvm-vm snapshot delete web01 --yes            # 保留變更，刪除快照
sudo kvm-vm snapshot rollback web01 --yes --force  # 撤銷變更並重新開機
```

對執行中的 VM，`create` 會透過 QEMU guest agent 短暫凍結 guest 檔案系統。`--no-quiesce` 略過凍結，得到 crash-consistent 快照。Rollback 會把磁碟、VM 設定與 kvm-vm 檔案回復到快照當時，並保留 VM 的身分。

快照與增量備份絕不並用。初次使用前請先閱讀 [Snapshots](snapshots.md)（英文）：內容涵蓋已測試的宿主機、檢查項目、失敗處理、AppArmor 宿主機，以及與備份搭配的步驟順序。

## backup check

kvm-vm 本身不做備份。[Backup and Restore 流程](full-backup-restore.md)（英文）直接使用 `virtnbdbackup` 與 `virtnbdrestore`。此流程已通過一次跨主機演練（Debian 13 還原到 AlmaLinux 9.8，單一 guest），涵蓋完整備份，以及「完整＋增量」備份歷史中指定的還原點；其他 guest、應用程式與宿主機組合尚未驗證。任何還原之前，請先檢查備份目錄：

```bash
kvm-vm backup check /backups/web01
kvm-vm backup check /backups/web01 --until virtnbdbackup.2
```

`virtnbdrestore` 在還原不完整或順序錯亂的備份歷史時，仍可能回報成功。`backup check` 只讀取目錄，會拒絕這類歷史，並列出還原時會套用的 checkpoint。詳見 [ADR 0004](adr/0004-pre-restore-backup-check.md)（英文）。

## 指令拒絕執行時

`clone`、`reinstall`、`delete` 支援使用獨立 qcow2 或 raw 系統磁碟、並可另有檔案或區塊裝置資料磁碟的 VM。遇到以下情況會拒絕：

- 有 kvm-vm 快照或未完成的快照操作（請先用 `kvm-vm snapshot delete` 刪除，會保留目前資料）；
- 有 libvirt checkpoint、其他快照或 backing chain；
- libvirt 與 kvm-vm 記錄的磁碟路徑不一致；
- 有執行中的 block job 或備份工作。

拒絕時不會做任何變更，錯誤訊息會指出要檢查的項目。完整規則請見 [Lifecycle operations around recovery state](lifecycle-recovery-safety.md)（英文）。
