# ctconjou

ctconjou 是一個用來查詢國立陽明交通大學資訊工程系認定的優秀期刊、會議的工具。

程式命名靈感來源： ctconjou = Check Top Conference & Journal 

ChatGPT 表示，可以用全名、名稱片段、常見縮寫、別名與期刊 ISSN 來查詢。

本程式是 vibe coding 出來的。

會想要請 AI 做這個程式，是因為我覺得判斷期刊、會議是不是在系上的列表，這件事很麻煩，
系上網頁 https://www.cs.nycu.edu.tw/education/phd
有列出三個檔案：
- 博士班期刊論文列表 - Pos-A (原A 類期刊)
- 博士班期刊論文列表 - Pos-B (原B 類期刊)
- 博士班會議論文列表

所以我每次遇到一個新的期刊、會議，我就要打開這三個檔案，然後每個檔案都搜尋一次，
特別是，會議論文列表的那個檔案，裡面其實是兩個分頁，所以我要兩個分頁都搜尋一次，覺得很麻煩。

後來又遇到「FAST」這個縮寫，
如果你在博士班會議論文列表裡面直接搜尋，會出現： Fast Software Encryption
但我看的那篇論文，其實是發表在 USENIX Conference on File and Storage Technologies ，
這算是做這個工具的契機，如果有一個工具，能夠查詢常見會議的別名、縮寫和全名，並一起列出來給使用者參考，應該會省一些麻煩。

## 使用

執行要求：需要 Python 3.10 以上。

```bash
./ctconjou build
./ctconjou FAST
./ctconjou IEEE Transactions on Computers
./ctconjou "IEEE Transactions on Computers"
./ctconjou TPAMI
./ctconjou NeurIPS
./ctconjou ESWA
./ctconjou 0957-4174
./ctconjou
```

搜尋的名稱中的空白不必加引號。
若搜尋名稱有包含 `&` 等 shell 特殊字元時請加引號。

如果沒有參數，就直接進入互動模式，每次回答完後會繼續執行，等待下一筆要查詢的名稱輸入

互動模式離開方式： `:q`、`:quit`、`quit`、`exit`、Ctrl-D 或 Ctrl-C 。

其他選項：

```bash
./ctconjou --exact FAST             # 只比對完整名稱或別名
./ctconjou --kind journal Nature    # 只查期刊
./ctconjou --kind conference FAST   # 只查會議
./ctconjou --limit 0 FAST           # 預設顯示 20 筆。0 表示全部
./ctconjou --details ESWA           # 完整來源列號、索引版本與下載網址
./ctconjou --help
```

預設使用程式所在目錄的 `resource/` 與 `ctconjou.sqlite3`，所以從其他目錄執行也能使用同一份資料。可透過 `--resource-dir`、`--database` 指定其他位置。資料庫不存在或損壞時，程式會提示先執行 `build`。

回傳值：
- 成功查詢（包括不在清單內）回傳 0
- 來源／資料庫錯誤回傳 1
- 命令列參數錯誤回傳 2。

## 判定順序

系上網頁也有一份： 博士班期刊論文類別認定辦法(PDF檔) ，
裡面有講一些判斷標準，所以也請 AI 把這些判斷標準一起納入判斷，
不過我把 JCR 的部分，拿掉了， JCR 的清單，應該是要花錢，AI 是有搜尋到說，好像學校的圖書館是有授權的，
但我覺得有這需求的，就自己手動查詢吧，我單純的只是想要快速知道某篇論文到底是發在什麼等級的期刊、會議而已。

期刊依兩份 PDF 的規則，移除 JCR 排名分支：

1. **例外列表優先**：直接顯示指定點數、不計畢業點數或不歸類為期刊，不把例外點數硬換成 A／B／C。
2. **A 級期刊**：在 Pos-A，且不在 Neg-A 或 Neg-B。
3. **B 級期刊**：在 Pos-B，且不在 Neg-B。
4. **C 級期刊**：未符合前述條件，但在 SCI／SCIE／EI／SSCI／A&HCI 收錄快照。
5. 其餘顯示 **不在清單內**。

同一刊物／會議若有多個有效等級，採較高者。Neg-A 不會直接降成 B；仍須符合 Pos-B。例：IEEE Access、Scientific Reports 是 B；Expert Systems with Applications（ESWA）列於 Neg-B，但有索引收錄，因此是 C。Nature 在目前 Pos-A／Pos-B 不存在，依這個不採 JCR 的規則會是 C。

會議優先使用 ODS 的 A／B 級。依本專案需求，另將 **EI 明列的個別會議論文集**判為 C 級會議；這是使用者指定的擴充，原期刊認定 PDF 的 C 級條文只涵蓋期刊。會議結果保留論文集名稱與年份，某屆收錄不代表以後每一屆都收錄。匯入時以完整會議名稱核對系上 A／B 名單，能唯一對應者併入原會議，採較高級別；工作坊、companion、adjunct 等紀錄不直接套用主會議等級。未能確定同一名稱的紀錄仍各自顯示，使用者可依全名與屆次核對。

比對結果明示「精確符合」或「部分符合」；部分符合是候選項目，不表示輸入文字一定就是該刊物。查無名稱只表示不在**目前這份快照**內，不是即時向索引供應商確認未收錄。

## 來源與版本

系上來源取自 `resource/`：

| 資料 | 檔名辨識方式 |
| --- | --- |
| Pos-A | `A級期刊*.ods`（也支援 A類／A类） |
| Pos-B | `B級期刊*.ods`（也支援 B類／B类） |
| 會議 A／B | `Top-conf-List*.ods`（分隔符可為 `-`、`_` 或空白） |
| 期刊規則 | `博士班期刊論文類別認定辦法*.pdf` |
| 例外列表 | `點數例外期刊列表*.pdf` |

每類檔案選取 `Path.iterdir()`／OS **第一個回傳的檔案**，不排序、不挑日期最新者。若有多個候選，建置結果會列出採用與忽略的檔名；請手動移除舊檔。

ODS 直接解析內容，包括重複儲存格、合併格、跨文字片段、工作表等級與刪除線。明示刪除的列不納入，例如 UAI 已刪除的 B 級列；有效 A 級保留。領域、原始名稱、列號與附註一併保留，包括 short paper、oral、接受年份等限制。

兩份 PDF 的例外與負面名單已人工核對（含流程圖），轉錄於 [`data/policy.json`](data/policy.json)。`build` 比對原始 PDF 的 SHA-256；若文件內容變動，會要求先更新規則及雜湊，避免默默繼續使用舊規則。更新 PDF 不會自動理解新條文。

索引來源位於 `resource/indexes/`：

| 索引 | 快照版本 | 匯入原始筆數 | 來源 |
| --- | --- | ---: | --- |
| SCI／SCIE | 2026-08 | 9,425 期刊 | Clarivate 名單的公開鏡像 |
| SSCI | 2026-08 | 3,537 期刊 | Clarivate 名單的公開鏡像 |
| A&HCI | 2026-08 | 1,799 期刊 | Clarivate 名單的公開鏡像 |
| EI | 2026-08-07 | 4,613 期刊、53,498 會議論文集 | Elsevier 官方 XLSX |

這些筆數尚未扣除跨索引重複項目。期刊以完整名稱、已核對別名及 ISSN 合併。EI 的 Book、Book Series、Trade Journal 與 DISCONTINUED 工作表不自動當作現行學術期刊／會議資格；ESCI 與 CPCI 不在指定的 C 級索引中，亦未匯入。

SCI 已整併至 SCIE，沒有另外維護一份現行 SCI 名單（[Clarivate 原公告的留存文件](https://secretariatntue.ntue.edu.tw/var/file/43/1043/img/270/201413677.pdf)）。[Clarivate 官方說明](https://supportcenter.clarivate.com/s/article/Web-of-Science-Master-Journal-List?language=en_US)指出完整下載需有 Web of Science 訂閱；本專案的 WoS 資料取自 [wosaide 公開快照](https://github.com/wosaide/wosaide-journal-lists/tree/49cd56e0620429f2c7120e3821f2f18608d1ea21/WOS)，**不是即時官方查詢，也不是 2026-11 的最新名單**。EI 取自 [Elsevier 官方來源頁](https://www.elsevier.com/products/engineering-village/databases/compendex)連結的公開清單。

完整下載網址、版本、下載日期與 SHA-256 記錄在 [`resource/indexes/sources.json`](resource/indexes/sources.json)。建置會驗證資料檔雜湊；任何必要來源缺漏、格式錯誤或內容不符都會中止，保留舊資料庫。成功時以 `os.replace()` 原子替換舊資料庫。

## 更新索引名單

下載新清單後執行匯入，再重建。WoS 接受官方欄位格式的 CSV 或 XLSX；EI 接受含 SERIALS／NON-SERIALS 的官方 XLSX。日期請填**清單版本日期**，來源網址請填實際下載來源；若經鏡像取得，請保留鏡像網址。

```bash
python3 tools/import_indexes.py \
  --scie /path/to/SCIE.csv \
  --ssci /path/to/SSCI.csv \
  --ahci /path/to/AHCI.csv \
  --ei /path/to/Compendex.xlsx \
  --wos-date 2026-08 --ei-date 2026-08-07 \
  --wos-source 'https://mjl.clarivate.com/collection-list-downloads' \
  --ei-source 'https://www.elsevier.com/products/engineering-village/databases/compendex'
./ctconjou build
```

匯入工具會先驗證四份清單，再更新 `sources.json`。只讀 manifest 指定的四份索引檔，其他歷史索引檔不會同時匯入；可自行刪除。`build` 不連線、不要求 JCR，也不會要求使用者手動聲稱索引收錄。

## 別名

[`data/aliases.json`](data/aliases.json)保存經核對的別名，新增後執行 `build` 即可生效。`kind` 為 `journal` 或 `conference`；`targets` 為來源中的名稱（可用移除括號附註的主名稱），`aliases` 為可查詢的別名。同一群組的多個 targets 表示同一刊物／會議的不同名稱，會合併並採較高有效等級；不同刊物勿放同一群組。

會議名稱與縮寫部分來自 [ccf-deadlines](https://github.com/ccfddl/ccf-deadlines)，固定版本及來源路徑保存在別名檔，MIT 授權見 [`data/CCF-DEADLINES-LICENSE`](data/CCF-DEADLINES-LICENSE)。**不採用 CCF 分級**。例如 FAST 在 CCF 的級別不會取代系上 B 級。外部的 FSE 軟體工程會議及 ISWC 語意網會議也不會因縮寫相同而取得系上另一個會議的等級。

`FAST`／`Fast` 都會同時列出 USENIX FAST、FSE - Fast Software Encryption；加入 EI 清單後，也可能列出名稱含 Fast 的其他會議論文集。精確縮寫結果排在前面，其餘依部分比對與等級排序，不會因找到縮寫就隱藏其他名稱結果。

## 測試

```bash
venv/bin/python -m unittest discover -s tests -v
```

測試涵蓋原始 ODS、PDF 優先規則、索引匯入、縮寫碰撞、年份會議、原子重建失敗、來源選取、命令列空白與互動退出。
