# Bridge／Macvtap VM IP 維護（`kvm-vm-ip`）

本工具為本機 kvm-vm 受管 VM 的選用 CLI，不增加常駐服務、資料庫或自動
調和機制。NAT DHCP 固定 IP 請使用 `kvm-vm-nat-ip`。以 `sudo sh ./install.sh`
同時安裝或升級主程式與輔助工具。自訂執行檔路徑時，可由管理員透過
`KVM_VM_CORE` 指定可信且同版本的主程式絕對路徑；`IP_DEST` 可調整安裝位置。

Ubuntu 26.04 的 seed 以 MAC 比對主要網卡，保留核心指定的介面名稱。在客體內診斷時，請使用實際的介面名稱。

```sh
sudo kvm-vm-ip list
sudo kvm-vm-ip show web01 --json
sudo kvm-vm-ip check web01
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --dry-run
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --yes
sudo kvm-vm-ip set web01 --ipv6 2001:db8::20/64 --gateway6 fe80::1 --dns6 2001:db8::53
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --gateway4 192.0.2.1 --dns4 192.0.2.53 --ipv6 2001:db8::20/64
sudo kvm-vm-ip set web01 --ipv4 dhcp
sudo kvm-vm-ip set web01 --ipv6 dhcp
sudo kvm-vm-ip set web01 --ipv4 192.0.2.20/24 --config-only --no-seed-update
```

省略欄位沿用有效 YAML 的設定，而非從 Guest 推測。IPv4 靜態設定需要 Gateway；
跨網段且舊 Gateway 不再位於同一子網時，需明確提供新 Gateway。DNS 可用逗號
分隔；`--dns4 none`／`--dns6 none` 清除靜態 DNS，`--gateway6 none` 可省略 IPv6
Gateway。`--ip`、`--gateway`、`--dns`、`--dhcp` 是 IPv4 簡寫。`dhcp` 清除該
協定的靜態設定；原有 `disabled` 並不等同於停用核心 IPv6 stack。

## RHEL 系列的 Bridge 與 Macvtap VM

執行 `set` 會更新受管 seed 並提示重新開機，執行中的 IP 維持原值。新建且已指定 RHEL 系列映像的 VM 會在每次開機時由 cloud-init 讀取受管網路設定。自訂映像請指定對應的 `vm.os_variant`。需要長期保存的網路變更應寫入受管設定。

既有 VM 請先在客體內以 root 將下列設定加入 `/etc/cloud/cloud.cfg.d/91-kvm-vm-network.cfg`。若已有自訂 cloud-init 更新規則，請一併保留。這項準備只需做一次。接著重新開機，在主機執行 `kvm-vm-ip check NAME` 核對實際位址。未啟用此開機事件的受測映像，重開後仍使用舊 IP。

```yaml
updates: {network: {when: [boot-new-instance, boot]}}
```

## 行為與限制

- 預設需運行中的 Guest、可用 QGA guest-exec、Python 3、iproute2、timeout/flock。
  Netplan 另需 Guest PyYAML（cloud-init 通常已安裝）。只處理單一 cloud-init
  Netplan 檔案、簡單 ifupdown cloud-init 檔案或單一啟用的 NetworkManager
  Ethernet profile；遇到複雜設定、多虛擬 NIC 或未知 backend 即拒絕自動修改。
- 預檢驗證 Live／Persistent XML 與 MAC、有效 YAML、生命週期鎖、復原 metadata、
  disk jobs 及本機 IP 衝突。衝突檢查為 best effort，無法保證其他 Host 或外部
  網段未使用該 IP。請先確認位址可用。
- 預設先準備 Seed，再修改 Guest 持久設定、驗證實際 IP／明確指定的 Gateway、
  原子性更新 YAML，最後換片。可能短暫中斷兩個 IP family 的連線；正式環境請使用
  Console／Out-of-band 管理及維護時段。不會自動重開機。
- 重新啟用網卡設定時，若另一個位址族的受管靜態位址在操作前符合設定，工具會等它恢復後才回報成功。
  未指定的 IP family 不改寫 Guest 設定與 YAML。盡量保留原有 RA、SLAAC、
  Link-local 設定；NetworkManager 的 IPv6 `auto` 依 RA 宣告使用 DHCPv6，切換
  method 可能影響 RA 行為。驗證只確認位址及明確指定的預設路由存在，不證明 DHCP
  租約來源、DNS 解析、外部可達性或所有舊 Runtime IP 都已消失。
- `--config-only` 不直接修改 Guest，但預設仍重建 Seed，日後 Cloud-init 可能使用
  新設定。搭配 `--no-seed-update` 才是純 YAML 更新。其他系列的關機 VM 必須使用
  `--config-only`。略過 Seed 更新可能使 Cloud-init 重新執行時讀到舊 IP。
- Seed 僅重建 `network-config` 與 `seed.img`，保留 `user-data`、`meta-data`、
  Instance ID 及原路徑。運行中以 `virsh change-media --live` 退出及插入唯讀
  CD-ROM，不使用 `--force`。不執行 `cloud-init clean`。更新 Seed 不代表
  Cloud-init 立即套用，Reinstall 則使用新的 YAML。
- `show/list/check` 只比較目標 MAC 的實際全域 IP；`MATCH` 並非完整組態一致，
  `UNKNOWN` 為無法觀察，`DHCP`／`UNMANAGED` 不代表 DHCP 租約或停用 stack。
  `check` 回傳 1 為 mismatch 或 pending、2 為靜態 IP unknown，其餘為 0。

## 失敗復原

Guest、YAML 與 Seed 並非跨系統原子交易。正式寫入前，工具會在
`$KVM_VM_STATE_DIR/.ip-operations/NAME.json`（預設 State 目錄為 `/var/lib/kvm-vm/state`）
保存私有 Operation Journal，記錄 Domain UUID、所有權指紋、新舊 IP Policy、Seed
輸入雜湊及 Guest 操作識別碼；它不是新的 Configuration 權威來源。

有 Pending Operation 時，**共用同一 State 目錄的主程式生命週期及 IP／NAT IP／Forward 寫入全部暫停**，
避免其他 VM 取得尚未確認是否釋放的 IP。唯讀 Drift 仍可使用，`check` 會回傳 1。

```sh
sudo kvm-vm-check --drift web01
sudo kvm-vm-ip recover web01          # 顯示待復原操作，回傳 1
sudo kvm-vm-ip recover web01 --resume --yes
# 或選擇套用之前保存的 Policy：
sudo kvm-vm-ip recover web01 --rollback --yes
```

先從 Console 檢查 Guest、目前 Policy、XML 及 Seed，再選擇一個方向。
`--resume` 重新套用原本要求的新 Policy；`--rollback` 重新套用舊的**已保存 Policy**，
不是任意 Guest 設定或原始 ISO 位元組的精確回滾。只變更原操作指定的 IP family；
保留 `--config-only`、`--no-seed-update` 原本的語意。若舊 Guest Policy 是 `disabled`，
目前不支援自動回滾該 family，可選 Resume 或人工處理。

Guest 寫入復原需要 VM 運行及 QGA 可用。復原透過原本的 Guest Maintenance flock
確認舊操作未執行，並持久化舊 Token 的 Fence Marker，使延遲抵達的舊 QGA 寫入被拒絕。
若 Guest Lock 忙碌，等候原操作結束後再執行復原。不得在未完成復原時刪除 Guest
`/var/backups/kvm-vm-ip/` 內的備份或 Token Marker。每次嘗試對應 `operation-TOKEN`
及 `network-TOKEN`，即使 QGA 回覆遺失仍可定位備份。若 Guest 網路後端已無法安全預檢，
先從 Console 修復後端（例如 ifupdown 網卡未啟用或 NM profile 已不在作用中）。

復原會重新驗證 UUID、所有權、非 IP 設定、NIC、IP Conflict 及 Cloud-init 輸入，
再建立所選 Policy 的 Seed。在已驗證的受管 CD-ROM target 上允許處理空媒體；
確認位址／預設路由、保存的 Policy、network-config 與 XML 掛載後才清除 Journal
及本次已記錄的 `.ip-seed-*` 暫存目錄。不代表已驗證掛載 ISO 內部內容、DNS 或外部可達性。
先前版本留下的暫存不會自動採用或刪除。從未有 Journal 的版本升級前，須先確認
舊 Guest IP 操作已結束，並人工對照修復既有的部分成功設定。

**SIGTERM、SIGKILL 或 Host Crash：** 可能保留 `.lifecycle-lock`。先查 `owner` 紀錄，
確認原 Host 程序已結束（PID 可能重複使用）、沒有相關維護命令在執行，並保留復原資料。
確認安全後只移除 stale lock 的 owner 檔案及空鎖目錄，再執行 `recover`；不要移除
有效 Lock 或 Journal 來繞過防護。若不能自動復原，應由管理員使用 Console、Guest
備份及 Host 資料完成三層對照與人工復原，確認一致及所有權（或已安全退役 VM）後，
才在 Lifecycle Lock 保護下將 Journal 與相關暫存封存至私有目錄並清除 active journal。
不提供 force-clear 指令。

若同時有多筆 pending journal，可逐台查閱。此時指定任一台 VM 執行 resume 或 rollback 都會被拒絕。保留所有紀錄，跨 VM 核對舊位址及新位址的歸屬，逐台確認客體、政策與 seed，再依上述人工復原程序處理。

本功能不新增常駐服務、資料庫或自動重開機。外部 virsh、Host Bridge 工具、Backup 程式及 Guest
修改不受此 Lock 保護，請由管理員協調，避免在 Pending 期間備份磁碟／管理資料。
詳見 [Phase 9.4 驗收清單](../tests/V3_PHASE_9_4_VALIDATION.md)。

以下是新增 Journal／Fence 前的歷史 Phase 9 實機紀錄，不代表 Phase 9.4 已通過實機驗收。Phase 9 在獨立 bridge 上驗證 Debian 12 netplan 的靜態 IPv4，並在不移除 IPv4 與 link-local 的情況下加上 IPv6，重開機後 instance ID 不變。同一台主機稍後用另一台可刪除的 Debian 12 guest：映像本身是 netplan，dry-run 只回報這個後端、沒有改 provisioning。換成簡單 ifupdown 檔，以及之後換成單一 NetworkManager 乙太網路設定檔，各自都完成一次靜態 IPv4 變更。工具回報對應後端、驗證新位址，並保持 instance ID 與 `user-data`、`meta-data` 雜湊不變。這次 NetworkManager 設定檔把 IPv6 設成停用，所以 link-local 沒有留下。Debian 的 NetworkManager ifupdown 外掛在 `/etc/network/interfaces` 仍列出該網卡時會把它視為不受管理。稍後另一台同時有靜態 IPv4 與靜態 IPv6 的 guest：netplan 任改一個位址族都會留下另一個與 link-local，ACPI 關機再開後也還在。ifupdown 改 IPv4 時留下 IPv6 與原來的 link-local。NetworkManager 留下靜態 IPv6，link-local 還在，但介面識別碼換了；IPv6 仍在重複位址偵測時，工具回報的已驗證位址只列出新的 IPv4。`--no-seed-update` 沒有改 seed 雜湊。`--config-only` 沒有改執行中的位址。靜態與 DHCP 互換使用只綁在該 bridge 的 dnsmasq。更新後的靜態位址在 native reinstall 後仍然生效；正在運行的 guest 必須加 `--force`。UUID 與 MAC 不變，新安裝會得到新的 instance ID。把 cloud-init 的 netplan 檔設成不可變更後，guest 寫入與回復都失敗。執行中的位址、instance ID、provisioning 與正式 seed 雜湊都沒有變，暫存 seed 留到刪除該 guest 才一起移除。第一次 live CD-ROM 插入被強制失敗時，guest 與 provisioning 已經是新位址；工具把原來的媒體裝回去，正式 seed 雜湊與 instance ID 不變。一條非預設的靜態路由在受管 IPv4 變更後仍留在重寫後的 netplan 與 guest 路由表。provisioning 檔不可變更時，guest 已經換成新位址，但儲存失敗；同一條命令在檔案可寫之後重試，就寫入新的 provisioning 並更新 seed，`user-data` 與 `meta-data` 雜湊不變。有外部 snapshot 時，`set` 在印出 guest 後端之前就結束。當時作用中的磁碟是 overlay，所以無法確認擁有的磁碟；位址、instance ID、provisioning 與正式 seed 雜湊都沒有變。只綁在獨立 bridge 的 DNS 回答一個文件用名稱、不回答另一個。guest 在變更位址前後都把那個名稱解析成 bridge 位址，nameserver 與預設路由維持不變。工具自己的驗證仍只查位址與預設路由，不查 DNS。同一座 bridge 以 dnsmasq 宣告 `fd00:192:0:2::/64`，沒有安裝 radvd。沒有靜態 IPv6 的 guest 取得一個全域位址與 link-local；變更 IPv4 之後，這個全域位址、link-local 與宣告來的預設路由都還在。全域位址短暫處於重複位址偵測，所以工具回報的已驗證位址只列出新的 IPv4。有一個 libvirt 備份 checkpoint 時，`set` 在印出 guest 後端之前就結束。provisioning、seed 雜湊、instance ID 與執行中的位址都沒有變，也沒有留下暫存 seed。checkpoint 在 guest 仍開著時刪除。把 IPv6 位址當成 IPv4、沒有前綴的位址，以及 bridge 自己的位址，都會被拒絕。持久 MAC 不再對上 native 綁定時，工具在辨識主要網卡之前就停止。dry-run 回報 netplan，沒有改動。沒有 `--yes`、也沒有終端機時，命令會取消。把唯一的 netplan 檔移走後，guest 回報不支援的網路設定；檔案已放回。之後 `check` 仍與原來的位址相符。進行中的 block copy 會讓 `set` 在印出 guest 後端之前停止，並說明磁碟工作還沒結束；中止複本後，原來的磁碟仍在。在準備 seed 時送出 SIGINT，命令以 130 結束，guest 還沒被改，正式檔案維持原狀，暫存目錄也被移除。暫存 seed 已經寫好之後再送出 SIGINT，同樣以 130 結束。工具說明操作可能只完成一部分，並留下暫存目錄。provisioning 與正式 seed 仍是舊位址，但 guest 裡的套用還在繼續，之後 guest 使用新位址。兩次的 lifecycle lock 都有放開。這項更新不是原子操作。Macvtap 只做了關機狀態的 config-only 更新。見
[KVM 實機驗收清單](../tests/GUEST_IP_ACCEPTANCE.md)。

## v3 開發預覽

新版 State v2 讀取受管 Persistent NIC 與 Provisioning，只更新 IPv4／IPv6 策略欄位，以已驗證 UUID 執行 Guest 與換片操作。Seed 行為及單 NIC 寫入限制保持不變。State v1 仍讀寫有效 YAML。新版寫入受切換閘門保護，不可手動啟用遷移候選資料。`--config-only`、`--no-seed-update` 語意不變，不新增依賴或常駐服務。

### Enterprise Linux 客體代理程式權限

Phase 9.4 使用的 AlmaLinux 9 與 Rocky Linux 9 映像，預設 QGA RPC 清單未開放
`guest-exec` 及 `guest-exec-status`。開放後可以啟動客體腳本，但 SELinux 在
Enforcing 模式下仍拒絕客體代理程式執行網路檢查命令。這兩個映像採用重開機套用流程。兩者均通過 config-only 更新，執行中的位址維持原值。

在 x86_64 AlmaLinux 與 Rocky Linux 8.10、10.3 的 GenericCloud 映像上，從 QGA 直接執行唯讀的 `ip` 查詢，四台均遭 SELinux 拒絕。兩台 10.3 的產品預覽亦出現相同錯誤。8.10 還有 Python 相容性限制：客體腳本使用 Python 3.6 不支援的 subprocess 參數；受測 Rocky 8.10 原始映像也缺少 `python3` 指令。
