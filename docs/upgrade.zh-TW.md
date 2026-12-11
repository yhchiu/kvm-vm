# 從 State v1 升級受管 VM

主程式與 companion 工具應安裝同一版本。安裝程式會更新執行檔與內建範本。既有 VM 繼續使用原本的 effective YAML 與 State v1。3.0.0 預設以原生格式建立 VM，既有 VM 可逐台執行遷移啟用。

## 安裝前

用 `virsh list --all` 盤點執行中及關機的 VM。保存 persistent XML、執行中 VM 的 live XML、裝置、snapshot、backing chain、checkpoint、客體身分、IP、路由與服務狀態。以關機或支援的一致性備份方式保存同一復原點的磁碟、cloud-init 目錄、state、effective YAML、範本與宿主機設定。私下保管備份並實際驗證還原。安裝新版時沿用自訂路徑。

可自動遷移的 VM 需要可信的 effective YAML、相符的受管 State v1、可唯一辨識的主要 NIC MAC、符合受管路徑的系統磁碟與 seed，以及相符的 instance ID。最早的受版本控制修訂、v2.0.0 與 v2.1.0 均有這些資料格式；本次用 v2.0.0 CLI 建立的 VM 經遷移及重複啟用後，持久 XML、seed 均相符，客體成功開機。仍應逐台核對現況。單一範本不足以證明所有權。`--all` 依 state 檔案列舉，須和 libvirt 清單比對。個別缺少 state 的 VM 可用 `status NAME` 診斷，從已驗證備份取回紀錄，或在所有權未釐清前繼續用 libvirt 管理。

最早的 1.0.0 CLI 建立的 VM 也已完成執行中遷移，boot ID 及 SSH 連線核對成功。遷移前應實際登入客體。在 Ubuntu 24.04 映像上，若指定的使用者名稱為 `admin`，舊版 cloud-init 設定會因同名群組已存在而無法建立使用者。

## 檢查與準備

```sh
kvm-vm migrate status --all
kvm-vm migrate status NAME
kvm-vm migrate prepare --all --dry-run
kvm-vm migrate prepare NAME --yes
kvm-vm migrate status NAME
```

READY 表示可依目前輸入產生候選資料。STAGED 表示 `STATE_DIR/migrations/NAME` 內已有與目前輸入相符的候選資料，其中含原始 state 與 YAML、XML、候選 state 與 provisioning、摘要清單。批次準備用 `migrate prepare --all --yes`。批次中有 VM 失敗時，其他 VM 可能已完成，請逐台核對結果。

遇到 BLOCKED，依訊息核對 UUID、MAC、磁碟、seed、instance ID 及檔案所有權。未完成的 IP 變更應先走 recovery 流程。由所屬工具處理 snapshot 與 backing chain，確認相對映像及金鑰路徑。候選資料過時時，先私下封存至 migrations 目錄以外，再執行 prepare。執行中的 IP 與 YAML 不符時，由管理員確認宣告策略。遷移會保留已儲存的 IP 策略，硬體以 libvirt 設定為準。

## 啟用與驗證

在已開放 cutover 的實驗環境，執行 `kvm-vm migrate activate NAME --yes`，再用 `kvm-vm migrate status NAME` 核對。批次使用 `kvm-vm migrate activate --all --yes` 並逐台驗證。工具先發布 provisioning，再原子替換 state。State v2 是正式切換標記。ACTIVE 表示已識別到原生紀錄且網路身分通過檢查。對照遷移前後的 guest uptime、服務、UUID、MAC、XML、磁碟、seed 與網路。硬體由 libvirt 管理，provisioning 保存初始化與維護策略。驗證復原點後才封存舊 effective YAML。

若啟用中斷而 state 仍為 v1，保留候選資料及尚未生效的 provisioning。停止其他管理寫入，核對候選檔案、活動 state 與所有來源；確認一致後才將未生效的 policy 移出並私下封存，再重新嘗試。若 state 已為 v2，應從相符的可信備份修復原生 provisioning。

## 復原與軟體降級

v1 生效時可封存未啟用的候選資料。切換後的原生操作可能已變更磁碟、seed 或政策。降級需要可還原且一致的升級前復原點，包含磁碟、XML、設定與管理紀錄；先評估此後寫入的客體資料。舊版備份應在僅有 Legacy 資料的目的端還原，確認 VM 後再遷移。Snapshot 的紀錄與完整磁碟鏈應成套保存。外部備份程式須與所有受管寫入操作協調。

### 磁碟目錄的符號連結

受信任的管理者可以將 `KVM_VM_DISK_DIR` 設為固定的目錄符號連結。受管系統碟仍使用該目錄下的 `<VM 名稱>.qcow2`。建立、重灌與刪除時，保持連結目標不變，直到操作完成或中斷後的復原完成。遷移時從 prepare 到 activate 完成須使用同一個目錄。只要共用此目錄的 VM 仍在運行，就應維持原目標。CLI 會在 stderr 顯示連結及其實際路徑，既有確認與非互動參數仍適用。

Clone 可以讀取已關機來源 VM 的磁碟檔案連結。目的磁碟檔名必須尚未使用，包含斷掉的連結。保持兩端的連結目標不變，直到新 VM 完成註冊或失敗復原完成。

使用 Snapshot 時，從建立快照起，直到成功刪除、回滾或完成復原為止，磁碟目錄連結都必須指向同一處。這也包括兩次執行指令之間。基底磁碟及差異檔須為一般檔案。
