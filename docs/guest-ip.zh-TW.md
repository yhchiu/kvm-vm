# Bridge／Macvtap VM IP 維護（`kvm-vm-ip`）

本工具為本機 kvm-vm 受管 VM 的選用 CLI，不增加常駐服務、資料庫或自動
調和機制。NAT DHCP 固定 IP 請使用 `kvm-vm-nat-ip`。以 `sudo sh ./install.sh`
同時安裝或升級主程式與輔助工具。自訂執行檔路徑時，可由管理員透過
`KVM_VM_CORE` 指定可信且同版本的主程式絕對路徑；`IP_DEST` 可調整安裝位置。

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
- 未指定的 IP family 不改寫 Guest 設定與 YAML。盡量保留原有 RA、SLAAC、
  Link-local 設定；NetworkManager 的 IPv6 `auto` 依 RA 宣告使用 DHCPv6，切換
  method 可能影響 RA 行為。驗證只確認位址及明確指定的預設路由存在，不證明 DHCP
  租約來源、DNS 解析、外部可達性或所有舊 Runtime IP 都已消失。
- `--config-only` 不直接修改 Guest，但預設仍重建 Seed，日後 Cloud-init 可能使用
  新設定。搭配 `--no-seed-update` 才是純 YAML 更新。關機 VM 必須使用
  `--config-only`。略過 Seed 更新可能使 Cloud-init 重新執行時讀到舊 IP。
- Seed 僅重建 `network-config` 與 `seed.img`，保留 `user-data`、`meta-data`、
  Instance ID 及原路徑。運行中以 `virsh change-media --live` 退出及插入唯讀
  CD-ROM，不使用 `--force`。不執行 `cloud-init clean`。更新 Seed 不代表
  Cloud-init 立即套用，Reinstall 則使用新的 YAML。
- `show/list/check` 只比較目標 MAC 的實際全域 IP；`MATCH` 並非完整組態一致，
  `UNKNOWN` 為無法觀察，`DHCP`／`UNMANAGED` 不代表 DHCP 租約或停用 stack。
  `check` 回傳 1 為 mismatch、2 為靜態 IP unknown，其餘為 0。

## 失敗復原

Guest 備份或 NetworkManager 屬性快照保留於 `/var/backups/kvm-vm-ip/`。一般
套用／驗證失敗會嘗試回復，但 QGA timeout、程式中止及回復失敗可能造成部分成功。
Guest、YAML、Seed 並非跨系統原子交易。Seed 換片失敗會嘗試恢復舊媒體，失敗時
保留回報的 `.ip-seed-*` 目錄。請從 Console 檢查 Guest、有效 YAML、Live XML、
Seed 檔案與備份，確認後才重試；若 CD-ROM 未掛載，先確認原 Seed 路徑與保留檔案，
再依 [英文復原說明](guest-ip.md#failure-handling) 手動插入。不得直接清除未確認的
復原資料或鎖。此工具不會自動修正外部修改。複雜網路情境由管理員手動處理。

目前為開發版本，離線測試已納入。Phase 9 在獨立 bridge 上驗證 Debian 12 netplan 的靜態 IPv4，並在不移除 IPv4 與 link-local 的情況下加上 IPv6，重開機後 instance ID 不變。同一台主機稍後用另一台可刪除的 Debian 12 guest：映像本身是 netplan，dry-run 只回報這個後端、沒有改 provisioning。換成簡單 ifupdown 檔，以及之後換成單一 NetworkManager 乙太網路設定檔，各自都完成一次靜態 IPv4 變更。工具回報對應後端、驗證新位址，並保持 instance ID 與 `user-data`、`meta-data` 雜湊不變。這次 NetworkManager 設定檔把 IPv6 設成停用，所以 link-local 沒有留下。Debian 的 NetworkManager ifupdown 外掛在 `/etc/network/interfaces` 仍列出該網卡時會把它視為不受管理。稍後另一台同時有靜態 IPv4 與靜態 IPv6 的 guest：netplan 任改一個位址族都會留下另一個與 link-local，ACPI 關機再開後也還在。ifupdown 改 IPv4 時留下 IPv6 與原來的 link-local。NetworkManager 留下靜態 IPv6，link-local 還在，但介面識別碼換了；IPv6 仍在重複位址偵測時，工具回報的已驗證位址只列出新的 IPv4。`--no-seed-update` 沒有改 seed 雜湊。`--config-only` 沒有改執行中的位址。靜態與 DHCP 互換使用只綁在該 bridge 的 dnsmasq。更新後的靜態位址在 native reinstall 後仍然生效；正在運行的 guest 必須加 `--force`。UUID 與 MAC 不變，新安裝會得到新的 instance ID。把 cloud-init 的 netplan 檔設成不可變更後，guest 寫入與回復都失敗。執行中的位址、instance ID、provisioning 與正式 seed 雜湊都沒有變，暫存 seed 留到刪除該 guest 才一起移除。第一次 live CD-ROM 插入被強制失敗時，guest 與 provisioning 已經是新位址；工具把原來的媒體裝回去，正式 seed 雜湊與 instance ID 不變。一條非預設的靜態路由在受管 IPv4 變更後仍留在重寫後的 netplan 與 guest 路由表。provisioning 檔不可變更時，guest 已經換成新位址，但儲存失敗；同一條命令在檔案可寫之後重試，就寫入新的 provisioning 並更新 seed，`user-data` 與 `meta-data` 雜湊不變。有外部 snapshot 時，`set` 在印出 guest 後端之前就結束。當時作用中的磁碟是 overlay，所以無法確認擁有的磁碟；位址、instance ID、provisioning 與正式 seed 雜湊都沒有變。只綁在獨立 bridge 的 DNS 回答一個文件用名稱、不回答另一個。guest 在變更位址前後都把那個名稱解析成 bridge 位址，nameserver 與預設路由維持不變。工具自己的驗證仍只查位址與預設路由，不查 DNS。同一座 bridge 以 dnsmasq 宣告 `fd00:192:0:2::/64`，沒有安裝 radvd。沒有靜態 IPv6 的 guest 取得一個全域位址與 link-local；變更 IPv4 之後，這個全域位址、link-local 與宣告來的預設路由都還在。全域位址短暫處於重複位址偵測，所以工具回報的已驗證位址只列出新的 IPv4。有一個 libvirt 備份 checkpoint 時，`set` 在印出 guest 後端之前就結束。provisioning、seed 雜湊、instance ID 與執行中的位址都沒有變，也沒有留下暫存 seed。checkpoint 在 guest 仍開著時刪除。把 IPv6 位址當成 IPv4、沒有前綴的位址，以及 bridge 自己的位址，都會被拒絕。持久 MAC 不再對上 native 綁定時，工具在辨識主要網卡之前就停止。dry-run 回報 netplan，沒有改動。沒有 `--yes`、也沒有終端機時，命令會取消。把唯一的 netplan 檔移走後，guest 回報不支援的網路設定；檔案已放回。之後 `check` 仍與原來的位址相符。進行中的 block copy 會讓 `set` 在印出 guest 後端之前停止，並說明磁碟工作還沒結束；中止複本後，原來的磁碟仍在。在準備 seed 時送出 SIGINT，命令以 130 結束，guest 還沒被改，正式檔案維持原狀，暫存目錄也被移除。暫存 seed 已經寫好之後再送出 SIGINT，同樣以 130 結束。工具說明操作可能只完成一部分，並留下暫存目錄。provisioning 與正式 seed 仍是舊位址，但 guest 裡的套用還在繼續，之後 guest 使用新位址。兩次的 lifecycle lock 都有放開。這項更新不是原子操作。Macvtap 只做了關機狀態的 config-only 更新。見
[KVM 實機驗收清單](../tests/GUEST_IP_ACCEPTANCE.md)。

## v3 開發預覽

新版 State v2 讀取受管 Persistent NIC 與 Provisioning，只更新 IPv4／IPv6 策略欄位，以已驗證 UUID 執行 Guest 與換片操作。Seed 行為及單 NIC 寫入限制保持不變。State v1 仍讀寫有效 YAML。新版寫入受切換閘門保護，不可手動啟用遷移候選資料。`--config-only`、`--no-seed-update` 語意不變，不新增依賴或常駐服務。
