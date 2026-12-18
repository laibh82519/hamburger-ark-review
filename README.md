# 漢堡方舟復盤

公開的持股比例網站，帳號 [@ark_hamburger_lai](https://www.instagram.com/ark_hamburger_lai)。

頁面只呈現百分比、比例、排名與 K9，不含實際金額與現金部位。

## 網站

靜態檔在 `public/`。開站後會讀取 [`public/data/latest.json`](public/data/latest.json)，並提供給 Nova 直接取用的 [`public/data/nova-summary.txt`](public/data/nova-summary.txt)。

`ark_review` 是十段方舟複盤：總結、庫存、結構、各檔、位階、調節四問、風控、公開行情、評估、一句結論。行情來自公開報價，抓不到就沿用上一筆或標成暫缺。若要加時事，可放 `public/data/macro-notes.json`，格式是 `{"notes": ["一句話"]}`，沒有這個檔也不影響更新。

本機預覽：

```bash
python3 -m http.server 4173 --directory public
```

然後打開 `http://127.0.0.1:4173/`。

## 自動更新

[`.github/workflows/update-and-deploy.yml`](.github/workflows/update-and-deploy.yml) 會在下列時機執行：

- 推上 `main`
- 手動 `workflow_dispatch`
- 台北時間週一到週五 09:00、15:00、17:30、23:45

流程是：

1. 用唯讀的 Google 服務帳戶讀取兩份私人 CSV。
2. 在記憶體裡換成百分比，寫回 `public/data/`。
3. 若資料有變，以 `github-actions[bot]` 推回 `main`。提交訊息含 `[skip ci]`，預設的 `GITHUB_TOKEN` 也不會再觸發這條 workflow。
4. 把 `public/` 部署到 GitHub Pages。

還沒放上 `GOOGLE_SERVICE_ACCOUNT_JSON` 時，更新腳本會記錄原因並以結束碼 0 離開，既有的 `public/data/` 保持不變，Pages 仍可部署。

美元兌台幣只用公開匯率把兩邊部位換成同一個比較基準。匯率可寫進 `latest.json` 的 `fx_usd_twd`，供下次連線失敗時回退；頁面與 Nova 摘要都不會顯示它。

K9 會盡力向公開報價計算 9 日隨機指標 %K。抓不到時沿用上一筆，再沒有就留空，不會讓整次更新失敗。

## 需要的密鑰

在倉庫的 Actions secrets 放入：

| Secret | 內容 |
| --- | --- |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | 服務帳戶 JSON 金鑰全文。可選用 base64。 |
| `GOOGLE_DRIVE_FOLDER_ID` | 選填。預設搜尋資料夾 `交易明細`。設成 `-` 會改走內建檔案 ID。 |
| `GOOGLE_DRIVE_TW_FILE_ID` | 選填。若設定，台股 CSV 固定用這個檔案 ID，不再搜尋資料夾。 |
| `GOOGLE_DRIVE_US_FILE_ID` | 選填。若設定，美股 CSV 固定用這個檔案 ID，不再搜尋資料夾。 |

每天把 `台股原始庫存.csv` 與 `美股原始庫存.csv` 上傳到 Google Drive 資料夾「交易明細」。刪除後重傳會換掉檔案 ID，所以預設會在該資料夾裡找同名、未在垃圾桶、`modifiedTime` 最新的檔案。請把這個資料夾以「檢視者」分享給服務帳戶的 `client_email`，並在 Google Cloud 專案啟用 Drive API。不要把金鑰檔提交進倉庫。只有在明確指定檔案 ID，或把 `GOOGLE_DRIVE_FOLDER_ID` 設成 `-` 時，才會改用程式內建的檔案 ID。

台股 CSV 欄位：`股票名稱,股數,總損益,交易別,成交均價,市價,現值,付出成本,預估損益,報酬率,幣別`。美股 CSV 欄位：`代號,股票名稱,最新價,目前庫存,投資損益,報酬率,市場,幣別,均價,可用庫存,庫存成本,現值,含息報酬率`。這些欄位只在記憶體中使用。

若 `main` 有分支保護，需允許 `github-actions[bot]` 推送資料提交，否則網站仍會用當次算出的百分比部署，但倉庫裡的 JSON 不會更新。

## 測試

```bash
python3 -m unittest discover -s tests -v
python3 scripts/update_data.py
```

第二行在沒有服務帳戶時應顯示留下現有資料、結束碼 0。測試使用合成 CSV，不包含真實庫存。
