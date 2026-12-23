# 🎯 撿漏吧 Deals Radar

MacBook 當自動化抓取機產出靜態 JSON，Cloudflare Pages / GitHub Pages 免費託管公開網頁，
未來綁 `deals.mintung.com`；同一份 `deals.json` 未來 Flutter App 直接共用，不用改資料層。

```
deals-radar/
├── scripts/
│   ├── fetch_deals.py     # 抓 GamerPower + CheapShark + GOTD/SOS RSS + GitHub + 手動清單 → deals.json
│   ├── requirements.txt   # 只需 requests
│   └── run_and_push.sh    # 一鍵抓取，有變更才 git commit + push
├── public/
│   ├── data/deals.json    # 靜態資料（前端與未來 Flutter App 共用）
│   └── manifest.json      # PWA：手機「加到主畫面」
├── index.html             # 單頁前端（Tailwind CDN + 原生 JS，Mobile-First）
└── README.md
```

## 資料來源（免 API Key）

| 來源 | 分類 | 內容 |
|---|---|---|
| PTT Lifeismoney 省錢板 | `eat_drink`（顯示為「💰 省錢情報」） | 禮貌抓取首頁＋前 2 頁（間隔 1.2s、`over18` 僅在要求時帶），只留 `[情報]`、推文 `≥10` 或 `爆`、近 3 天，最多 8 筆（`ptt-life-`）；只存標題、推文數、日期、原文連結與明顯代碼，**不複製內文**（PTT 情報含非吃喝，前端顯示「💰 省錢情報」，JSON 值保留 `eat_drink` 維持 schema 相容） |
| 臺北惜物網公開 HTML | `auction`（顯示「🏛️ 政府拍賣」） | `scripts/fetch_auction.py` 低頻禮貌抓取（間隔 1.2s，遵守 `robots.txt Allow: /shwoo/`），篩 3C／車輛／家電等一般人有感且截止未過標的（`auction-shwoo-`，上限 6 筆）；歸撿便宜區，**不估市價、不造假折價** |
| 財政部國有財產署 OpenAPI | `auction`（顯示「🏛️ 政府拍賣」） | `od.fnp.gov.tw/api/Json/9655` 政府資料開放授權，篩未停標且開標日未過標售公告（`auction-fnp-`，上限 2 筆，排於動產之後）；歸撿便宜區，**不估市價**。全 `auction` 分類總上限 **10 筆**（一般人有感動產優先） |
| 財政部關務署四關標售公告 | `auction`（顯示為「🏛️ 政府拍賣」） | `scripts/fetch_auction.py` 低頻讀臺北關（`/taipei/link/3057`）／臺中關／基隆關／高雄關公開 HTML，排除不予開標／結果並抓取內文開標日，僅留未過期場次（`auction-customs-`，上限 2 筆）；**不估市價** |
| 法務部查扣變價專區 | `auction`（顯示為「🏛️ 政府拍賣」） | `auction.moj.gov.tw/1724/1726/`（`robots.txt` 無 `disallow`），篩標題拍賣日未過場次（`auction-moj-`，上限 2 筆）；**不估市價** |
| 法務部行政執行署動產拍賣查詢 | `auction`（顯示為「🏛️ 政府拍賣」） | `tpkonsale.moj.gov.tw/Chattel` 設有圖形驗證碼，**尊重驗證碼不繞過**，僅確認官方頁 `HTTP 200` 後提供入口與下場 **123 全國聯合拍賣日**（`auction-tpk-`，上限 1 筆） |
| 官方補助與雲端免費額度 | `grant`（顯示「🎓 補助額度」） | `scripts/fetch_grants.py` 實測官方公開頁（臺北市 SITI 創業補助、Google Cloud US$300、AWS 新戶／Activate，`grant-official-`，上限 3 筆，HTTP 200 且關鍵金額存在才收錄）；歸🎁免費拿區 |
| Devpost 線上競賽獎金 | `grant`（顯示「🎓 補助額度」） | `devpost.com/api/hackathons` 公開 JSON，篩開放報名＋線上＋總獎金 ≥ US$25,000，依截止近者優先（`grant-devpost-`，上限 3 筆）；歸🎁免費拿區 |
| free-for.dev 永久免費服務 | `grant`（顯示「🎓 補助額度」） | 從 [free-for.dev](https://free-for.dev/) 精選並查證官網 HTTP 200 之 7 項永久免費層（Tailscale、Cloudflare Pages、Oracle Cloud Always Free、Supabase、Resend、UptimeRobot、Figma，`grant-ffd-`）；歸🎁免費拿區 |
| 反向旅遊雷達（`flights_summary` + Open-Meteo） | `travel`（顯示為「✈️ 反向旅遊」） | `scripts/fetch_travel.py` 讀取 `public/data/flights_summary.json` 10 航線參考價＋[Open-Meteo 免費 14 天天氣預報 API](https://open-meteo.com/)（免 API Key），依當期價格（55%）＋降雨率與舒適氣溫（45%）透明排序；標明查價日與天氣來源，**不宣稱 2SD**；歸💰撿便宜區，由 `run_and_push.sh` 每日 `09:00` / `15:00` 更新（先跑 `fetch_flights.py` 再跑 `fetch_deals.py`） |
| GamerPower API | `game_code` | PC 限免遊戲/序號，前 10 筆熱門 |
| CheapShark API | `game_code` | 史低特價：折扣 ≥85%、US$10 內、Steam 評價 ≥300 則且好評 ≥65%（或 Metacritic ≥70），同遊戲只留最便宜，前 8 筆 |
| Giveaway of the Day RSS | `app_free` | 每日正版限免軟體（`gotd-`，最新前 5 筆，標準庫 `xml` 解析） |
| SharewareOnSale RSS | `app_free` | active feed 只篩 `(100% discount)` 限時免費（`sos-`，前 5 筆，標準庫 `xml` 解析） |
| Reddit r/udemyfreebies（待 Key） | `coupon` | 需免費 Reddit OAuth（`~/.config/deals-radar/reddit.env` 填 `REDDIT_CLIENT_ID`／`REDDIT_CLIENT_SECRET`）；未設定時自動 `[skip-待Key]` 跳過不阻斷 |
| Reddit r/AppHookup（待 Key） | `app_free` | 同上，設定免費 Reddit OAuth 後自動抓取 iOS／Android／macOS 限免；未設定時 `[skip-待Key]` |
| IsThereAnyDeal API（待 Key） | `game_code` | `scripts/fetch_itad.py` 需免費 API Key（`~/.config/deals-radar/itad.env` 填 `ITAD_API_KEY`）；未設定時 `[skip-待Key]` 跳過不阻斷 |
| 免費開放課程與合法電子書 | `resource`（`course-`／`ebook-`） | `scripts/fetch_evergreen.py` 免金鑰查證 5 項：臺大 OCW、陽明交大 OCW、均一教育平台、MIT OCW、Project Gutenberg |
| 常駐免費資源庫 | `resource`（顯示為「📚 常駐免費」） | `scripts/fetch_evergreen.py` 靜態策展（上限 9 筆，`resource-`）：HyRead／台灣雲端書庫／國資圖數位借閱證、國美館／北美館免票時段、衛福部國健署免費成人健檢、故宮／臺史博免費日、[環境部全國不用品藏寶地圖](https://recycle.moenv.gov.tw/utmap/)；歸🎁免費拿區 |
| 學生／教育免費禮包 | `student`（免費歸「🎒 學生免費」／折價歸「🎒 學生優惠」） | `scripts/fetch_evergreen.py` 查證 7 項官方教育方案（GitHub Student Pack、Figma、Notion、JetBrains、Canva K-12、Microsoft 365、Spotify 學生優惠） |
| 台灣中油每週官方油價 | 首頁工具條（`public/data/oil_price.json`） | `scripts/fetch_oil.py` 讀取中油公開 XML API `getCPCMainProdListPrice_XML`（免 Key），每日更新，失敗保留舊檔 |
| 電商常態大促免運日曆 | `coupon`（已暫停） | P0 直達原則下架：原 4 筆（蝦皮／PChome／momo／博客來）僅落官網首頁、無直接領券頁，待取得真實直達券頁再補 |
| 速食優惠碼／官方券專區 | `fastfood`（顯示為「🍔 速食優惠」） | PTT Lifeismoney（6 頁／16 筆）＋PTT fastfood 速食板（8 頁／8 筆／21 天，排除歇業漲價、`ptt-ff-`）＋**公開真碼自動擷取 `scripts/fetch_coupons.py`**（尊重 `robots.txt`，僅取「碼＋店家＋期限」事實並標來源，絕不搬運文章）：`callingtaiwan.com.tw`（肯德基 `coupon-kfc-` 6 筆、必勝客 `coupon-ph-` 6 筆）＋`kb56.tw`（foodpanda `coupon-fp-` 6 筆、Uber Eats `coupon-ue-` 6 筆、foodomo `coupon-fmd-` 4 筆），全部具明確 `expires_at` 過期自動下架並做**全域優惠碼去重**＋`data/manual_coupons.json` 人工實查補充 |
| 咖啡買一送一活動公告 | `eat_drink` | 星巴克官方活動公告頁（誠實標註 `direct_claim: false` 需手動查找當日活動）；原外送／乘車首頁項已依 P0 直達原則下架。另支援 `data/manual_coupons.json` 人工補充（具 `expires_at` 自動下架） |
| LINE 官方免費貼圖直領 | `resource`（`sticker-line-`） | `scripts/fetch_line_stickers.py` 逐組實測 `store.line.me/officialaccount/event/sticker/<id>/zh-Hant`（`HTTP 200`、加官方帳號好友即可直領，`direct_claim: true`），即時解析下載期限寫入 `expires_at` 到期自動下架；目前 **8 組**置於「🎁 免費拿」最前段 |
| 信用卡單卡回饋速查／哩程甜點位 | `credit_card` / `travel` | 4 張台灣熱門單卡直達頁（國泰 CUBE、玉山 Unicard、富邦 J 卡、永豐 DAWHO）＋5 筆人工實掃 TPE 60 天哩程甜點位（`seats.aero/i/...` 單班直達，**明顯標註來源且不進自動排程，附 `expires_at` 到期自動下架**）；原台新總覽頁與全聯首頁已下架 |
| 壽星免費領（免低消） | `birthday`（顯示為「🎂 壽星免費」） | `scripts/fetch_evergreen.py` 逐家查證確定**免消費／免低消／壽星本人免門票**清單（15 家，`birthday-`），附 `applicable_months` 供前端月份篩選；未通過免低消查證或已停辦者一律不列入；歸🎁免費拿區 |
| GitHub Search API | `dev_tool` | ★>500、MIT、2024-06 前未再更新的開源工具 8 個 |
| 蝦皮神價比價＋官方優惠券＋精選暢銷 | `price_compare` / `coupon` | 8 項常駐監控品（PChome v4.3 新品對照價＋蝦皮分潤連結，不造假蝦皮價）＋3 張蝦皮官方券專區卡＋`data/shopee_picks.json` 站長批量精選短鏈（用 `python3 scripts/add_shopee_picks.py --shop "Q哥" <短鏈...>` 自動解析上架，查無免登入公開品名／價格誠實標註）。分潤模板僅從環境變數／`~/.config/deals-radar/shopee.env`（`chmod 600`）／GitHub Secret 注入，**不寫入公開原始碼** |
| `MANUAL_DEALS`（腳本內） | `coupon` / `app_free` | 站長手動補：蝦皮折扣碼、自己的 App/課程置頂（`pinned: true`） |

任一 API 失敗不會 crash：該分類保留上次 `deals.json` 的舊資料，其他來源照常更新。

## 超商即期打折即時倒數（官方時段與查證來源）

首頁最上方即時倒數條為純前端 JS（讀取使用者本機時間，每 30 秒自動更新），列出四大超商已查證的即期鮮食時段與折數；**實際貼標、庫存與結帳折數以各超商 App 地圖與門市公告為準**。

| 超商 | 專案名稱 | 折扣時段與折數 | 查證來源 |
|---|---|---|---|
| 7-ELEVEN | i珍食 | `10:00–17:00` **65 折**（輕食/飯糰/麵包）、`19:00–19:59` **8 折**（過渡時段）、`20:00–03:00`（隔日凌晨）**65 折**（全品項/宵夜即期） | [7-ELEVEN 官網](https://www.7-11.com.tw/) |
| 全家便利商店 | 友善食光 | `10:00–17:00` **7 折**（飯糰/壽司輕食）、`17:00–24:00` **7 折**（效期前 7 小時全品項即期） | [全家友善食光官方頁](https://nevent.family.com.tw/cherishfood/) |
| 萊爾富 | 惜福食堂 | `17:00–23:59`（效期前 7 小時指定鮮食／麵包）**7 折** | [萊爾富官網](https://www.hilife.com.tw/) |
| OKmart | 惜食光 | `16:30–23:00`（部分門市略有調整）**6 折** | [OKmart 官網](https://www.okmart.com.tw/) |

### deals.json schema（Flutter 共用）

```json
{
  "updated_at": "2026-12-22T10:32:00+08:00",
  "items": [{
    "id": "gamerpower-123", "title": "…",
    "category": "eat_drink | game_code | dev_tool | coupon | app_free | price_compare | auction | grant | travel | resource | birthday",
    "original_price": "$19.99 或 null", "deal_price": "免費",
    "code": "序號或 null", "url": "https://…",
    "expire_text": "截止：…", "source_note": "一句話亮點",
    "pinned": false, "image": "https://… 或 null",
    "competitors": [{ "store": "PChome 24h", "price": 2990 }],
    "deal_tags": [{ "label": "接近史低", "tone": "amber", "basis": "CheapShark 實測：現價 US$5.90 ≤ 歷史低價 US$5.59 × 1.1" }],
    "anomaly_badge": "🏆 史低價 · 史詩級異常低價",
    "baseline_note": "基準對照：原價 US$69.99，CheapShark 實測歷史低價 US$5.77（目前 -92%）",
    "filter_pass": "Steam 12,345 則評價 · 好評 90% · 折扣 ≥85%",
    "applicable_months": [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12],
    "action_type": "copy_and_open | direct_link | guide_modal",
    "direct_claim": true,
    "manual_reason": "選填，僅 direct_claim=false 時說明為何需手動／App／現場領取",
    "how_to_claim": "簡短領取步驟說明（copy_and_open / guide_modal 選填）",
    "month": "all 或逗號分隔月份如 7,8（birthday 專用）"
  }]
}
```

- `competitors`、`deal_tags`、`anomaly_badge`、`baseline_note`、`filter_pass`、`applicable_months`、`action_type`、`direct_claim`、`manual_reason`、`how_to_claim`、`month` 皆為**可選欄位**（向後相容）：維持既有 11 個基礎欄位，既有前端與未來 Flutter App 解析不中斷。
- **P0 直達原則（`direct_claim` 與 `manual_reason`）**：
  - 產生端內建裸首頁自動防護閘門（`apply_direct_claim_audit`），無直接可領取／兌換／報名深連結的純首頁填充項已下架（電商大促首頁、外送／乘車首頁、LINE 貼圖首頁、全聯首頁、台新總覽頁）。
  - 確實無法由網頁一鍵直領的真實好康（如壽星 App／靠櫃禮、實體美術館免票、圖書館帳密登入、執行署含驗證碼查詢、星巴克活動列表）標記 `direct_claim: false` 與中文 `manual_reason`；**前端強制排除出「今日必拿精選」與跑馬燈，並在列表排序沉底於所有直達項目之後**，CTA 誠實顯示「需手動領取 · 看步驟」。
  - `direct_claim: true` 項目一律 `direct_link` 一鍵直達目標頁（或 `copy_and_open` 複製優惠碼並直開官方兌換頁），不再被多餘彈窗攔截。
- **一鍵領取動作（`action_type`）**：
  - `copy_and_open`：項目有 `code` 時自動標記，主按鈕顯示「複製代碼＋直達」，單次點擊同時複製代碼至剪貼簿並開啟原站／官方兌換頁（含 PTT 速食優惠碼自動解析，支援肯德基／KFC／必勝客／漢堡王／麥當勞等常見代碼格式，並排除年份／價格／電話誤判）。
  - `guide_modal`：僅用於 `direct_claim: false` 的需手動／App／現場領取項目，點擊顯示明確原因、`how_to_claim` 步驟與前往官網按鈕。
  - `direct_link`：所有 `direct_claim: true` 且無需複製代碼的項目，點擊直接開往領取／報名／商品／課程／公告深連結。
- **壽星免費月份篩選（`month`）**：切到「🎂 壽星免費」時顯示生日月份選擇器（下拉＋快捷月份鈕），`month: "all"` 表示全年可領，`month: "7,8"` 僅在選 7 月、8 月或全部時顯示。
- `anomaly_badge` 與 `deal_tags` 自動合併去重（避免同一張卡片出現重複標籤），前端最左側 `🎁 免費拿` → `💰 撿便宜` → `🚨 異常神價` 為三大主篩選。
- **首頁「免費 vs 撿便宜」誠實分區**：`deal_price` 為 `0 / 免費 / 限免 / 100% off`、`grant`、`resource`、`birthday`（或 PTT `eat_drink` 標題明示免費）歸入「🎁 先拿免費的，不拿白不拿」；其餘特價、比價、`auction`、`travel`、非明示免費之 PTT 情報與 `dev_tool`（永久開源）歸入「💰 再來撿便宜的」（`dev_tool` 墊底）。
- **大站資訊架構（對標 Dealabs／什麼值得買／Slickdeals／DealRadar／Howkang）**：淺灰中性底（`#F4F5F7`）搭配白底細框高對比卡片；**吸頂搜尋列**＋**底線主分頁**（`🔥 精選` / `🎁 免費拿` / `💰 撿便宜` / `🚨 異常神價`，預設落點 `🔥 精選` 僅含 Tier 1 泛用易領：LINE 貼圖／實查真碼／直達吃喝省錢，並輪流穿插零重複）；外露橫滑細分類膠囊＋精簡排序列（熱門／最新／快到期）；單卡採「左方圖＋右資訊層級（來源與期限／雙行標題／價格／單行重點）＋底列投票膠囊與橙色直達 CTA」標準橫卡，手機首屏可同時掃讀約 4 張。
- **每日自動更新 OG 預覽卡（急迫＋痛點）**：`scripts/generate_og.py` 已併入 `fetch_deals.py`、`run_and_push.sh` 與 GitHub Actions，每次抓完自動挑當日 Tier 1 前 3 筆真資料（吃喝＋真碼＋貼圖，依截止急迫度排序），產出 `1200×630` 倒數感 OG 圖（`public/og-image.png`）並更新 `index.html` 的 `og:title`、`og:description` 與帶日期防快取 `og:image?v=YYYYMMDD`。
- **泛用＋易領六層排序（`claimEaseTier`）**：全站預設以一般人泛用好康優先——① **貼圖／真碼／吃喝省錢**（`LINE 貼圖` → `真碼一鍵複製` → `fastfood`／`eat_drink`／`coupon`／`price_compare`）→ ② **常駐免費／壽星**（不含課程電子書之 `resource` → `birthday`；撿便宜區另含 `travel`／`credit_card`）→ ③ **限免軟體**（`app_free`）→ ④ **遊戲限免／特價**（`game_code`）→ ⑤ **課程電子書／補助／拍賣／學生**（前端將 `course-*`、`ebook-*` 及圖書館電子書共 8 筆拆出為細分類 `📖 課程電子書`，JSON `category` 仍保留 `resource` 相容 Flutter，與 `grant`、`auction`、`student` 一併沉底）→ ⑥ **`dev_tool` 開發者工具（永遠墊底）**。同層內直達優先於非直達。**「🔥 精選」首屏與「🎁 免費拿」前 10 筆保證不含任何遊戲（`game_code`）、補助（`grant`）與課程電子書（`course_ebook`）**；所有項目皆保留，仍可透過細分類籤與搜尋完整瀏覽。
- **純前端小工具**：頁首上方有「🍱 超商即期打折即時倒數」，頁尾上方有「🧮 省錢照妖鏡：單價換算器」（支援重量每 100g、容量每 100ml、抽數／片數每抽，可兩組 PK 比較誰更便宜，純本機計算不送後端）。

### 神價統計標籤規則（只用真數據，不造假）

**原則**：沒有真實歷史價格序列，**絕對禁止**寫標準差（SD）、Mean-2SD 或歷史百分位宣稱。目前每顆標籤皆有 `basis` 依據（前端滑鼠懸停 tooltip 顯示，部分同步寫入 `source_note`）：

| 標籤 | 適用來源 | 判定條件與數據來源 |
|---|---|---|
| `🏆 史低價` | CheapShark 遊戲 | 透過 `https://www.cheapshark.com/api/1.0/games?ids=...` 批次查得 `cheapestPriceEver.price`，**現價 ≤ 歷史低價**才標。 |
| `接近史低` | CheapShark 遊戲 | **歷史低價 < 現價 ≤ 歷史低價 × 1.1**；查不到或高於 1.1 倍就不標。 |
| `免費拿` | 全站 | `deal_price` 為 `免費` 或 `限免`（100% off，免付費）。 |
| `🔥 今日池前10%折扣` | 全站有標價折扣項目 | 在當日所有 `0 < 特價 < 原價` 的項目池（≥ 3 筆）中，折扣率 `(原價-特價)/原價` 達前 10% 門檻（`ceil(N * 0.10)`）才標，並於 `source_note` 與 `basis` 註明池子筆數與門檻。 |
| `比一般通路便宜三成以上` | `price_compare` 比價卡 | `(通路最低價 - 蝦皮價) / 通路最低價 ≥ 30%` 才標。 |
- `SHOPEE_AFFILIATE_TEMPLATE`（位於 `scripts/fetch_deals.py`）預設為空字串 `""`，直接輸出原蝦皮網址；日後有正式分潤模板再填入（支援 `{url}` / `{encoded_url}`），不杜撰 `affiliate_id`。
- `INCLUDE_EXAMPLE_DEALS` 預設為 `False`：公開產出的 `deals.json` 自動隱藏所有標記 `"_is_example": True` 的範例佔位資料（換成真品／真碼後移除 `_is_example` 即會顯示）。

Flutter 端直接 `http.get('https://deals.mintung.com/public/data/deals.json')` 後
`jsonDecode` 對欄位建 model 即可；投票/已失效是前端 localStorage，不進資料層。

## 供貨策略

內容比例以 **70 / 20 / 10** 維持「每天都有新貨＋在地有感＋可承接變現」：

| 比例 | 軌道 | 內容與做法 |
|---|---|---|
| **70%** | 自動 API／RSS | GamerPower、CheapShark、Giveaway of the Day、SharewareOnSale、GitHub Search API 等免金鑰公開來源，由 Mac 定時抓取維持底盤更新。 |
| **20%** | 人工台灣在地 | PTT Lifeismoney、Threads 社群爆料、蝦皮／外送／遊戲直播碼等高共鳴台灣好康，整理進 `scripts/fetch_deals.py` 的 `MANUAL_DEALS`。現階段透過頁尾按鈕導向 Threads 私訊／留言收爆料（不建表單、不收個資）。 |
| **10%** | 自家產品／分潤置頂 | 站長自有 App、課程、工具與精選合作（`pinned: true` 置頂顯示）。 |

### 階段路線（零成本起步）
- **現階段**：不註冊任何聯盟帳號、不花錢，先把自動抓取穩定度與 Threads 導流節奏跑順。
- **後續放大**：等流量與回訪穩定後，再視情況接入聯盟 Feed（台灣聯盟網、iChannels 通路王、蝦皮分潤）與商家投稿合作。

## 機票價格歷史累積（Travelpayouts / Aviasales Data API）

- 航線清單：[scripts/flight_routes.json](scripts/flight_routes.json)（依官方統計選出的 10 條台灣出發熱門／高波動航線，TPE 為主、KHH 為輔）。
- 抓取腳本：`scripts/fetch_flights.py`（已併入 `.github/workflows/update.yml` 與 Mac `scripts/run_and_push.sh` 每日 `09:00` / `15:00` 排程，皆先 `git pull --rebase` 防衝突）。
- 原始歷史檔：`data/flight_history.jsonl`（**只含公開匿名航線參考價、不含任何金鑰**，已納入版控確保雲端與本機累積不遺失）。
- 公開彙總檔：`public/data/flights_summary.json`（不含金鑰、不含原始歷史；**累積未滿 14 天前僅標示「追蹤中」，禁止宣稱 Mean-2SD**）。
- **純 SVG 10 航線歷史價格走勢圖**（位於「✈️ 反向旅遊」分區，工具區亦有快捷入口）：直接讀取 `data/flight_history.jsonl`、無任何外部圖表套件；顯示已累積天數、今日價、期間最低與平均。未滿 14 天誠實標示「追蹤中第 N / 14 天」（累積僅 1 天只畫真實點位、不畫假趨勢折線）；滿 14 天自動繪製 `Mean-2SD` 異常低價帶並標紅圈警示。
- **快取回填與未來 12 個月出發月曆**：`scripts/backfill_flights_cache.py` 可透過 Travelpayouts `v2/prices/latest` 與 `v2/prices/month-matrix`（嚴格限定來回票 `one_way=false`＋非空 `return_date`）補回近約 **4–8 天**真實搜尋快取；免費公開 API 不提供過去 12 個月歷史封存庫。另由 `scripts/fetch_flights.py` 產出 `public/data/flights_monthly.json`（`v1/prices/monthly` **未來 12 個月出發參考低價月曆**），與歷史走勢分頁清楚區隔；同日多筆統一採最新一次抓取紀錄，確保摘要圖與卡片價格一致。
- **雲端排程金鑰**：於 GitHub repo Secrets 設定 `TRAVELPAYOUTS_TOKEN` 與 `TRAVELPAYOUTS_MARKER`（切勿寫入 repo）。

### Token 存放方式（切勿寫入 repo）

優先讀取環境變數，若未設定則自動讀取本機 `~/.config/deals-radar/travelpayouts.env`（權限設 `chmod 600`）：

```bash
mkdir -p ~/.config/deals-radar
cat <<'EOF' > ~/.config/deals-radar/travelpayouts.env
TRAVELPAYOUTS_TOKEN=<你的 Travelpayouts API token>
TRAVELPAYOUTS_MARKER=<你的 Travelpayouts marker>
EOF
chmod 600 ~/.config/deals-radar/travelpayouts.env
```

`.gitignore` 已排除 `.env`、`*.env`、`*.log`（保護本機金鑰絕不進 repo）。

### Ignav 備援現金價與 Mean-2SD 模組（尚未啟用金鑰，預設不呼叫）

- 模組：[scripts/fetch_ignav.py](scripts/fetch_ignav.py)（對接 Ignav 官方 OpenAPI 3.1.0 `POST /api/fares/cheapest-dates`）。
- 金鑰存放：本機 `~/.config/deals-radar/ignav.env`（`chmod 600`），寫入 `IGNAV_API_KEY=<你的金鑰>`；**無金鑰時自動跳過且不寫入任何假價格**。
- 配額保護：Ignav 免費 1,000 次為**一次性**（不每月重置），內建 `QuotaGuard`（`~/.config/deals-radar/ignav_quota.json`）硬限制每日最多 **10 次請求**。
- Mean-2SD 規則：`compute_route_mean_2sd()` 與 `fetch_flights.py` 共用 `data/flight_history.jsonl`，**唯一有效天數 < 14 天時僅回傳「追蹤中」**，滿 14 天才計算 `Mean - 2×SD`。
- 離線測試：`python3 -m unittest -v scripts/test_ignav.py`；檢視統計：`python3 scripts/fetch_ignav.py --stats`。
- 明確排除：Skiplagged（違反航司條款）與 Kiwi／Apify 非官方爬蟲皆不接入。

## MacBook 部署

公開 GitHub repo：`https://github.com/beigou0427/deals-radar`

```bash
git clone https://github.com/beigou0427/deals-radar.git && cd deals-radar
pip3 install -r scripts/requirements.txt   # 或用 venv
python3 scripts/fetch_deals.py             # 手動跑一次，確認 deals.json 有資料
open index.html                            # 本機預覽（或 python3 -m http.server）
chmod +x scripts/run_and_push.sh
./scripts/run_and_push.sh                  # 抓取 + 有變更才 push
```

> 注意：直接用 `file://` 開 index.html 時瀏覽器會擋 `fetch` 本機 JSON，
> 本機預覽請用 `python3 -m http.server 8000` 後開 `http://localhost:8000`。

### 定時排程（二選一）

**launchd（推薦，Mac 睡醒會補跑）** — 存成 `~/Library/LaunchAgents/com.mingtung.deals-radar.plist`（本機既有 launchd label 沿用 `com.mingtung.deals-radar`，不影響公開網域 `deals.mintung.com`），
把路徑換成你的專案路徑，每天早上 9:00 與下午 15:00 各跑一次：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.mingtung.deals-radar</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>/Users/你的帳號/deals-radar/scripts/run_and_push.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <array>
    <dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
    <dict><key>Hour</key><integer>15</integer><key>Minute</key><integer>0</integer></dict>
  </array>
  <key>StandardOutPath</key><string>/tmp/deals-radar.log</string>
  <key>StandardErrorPath</key><string>/tmp/deals-radar.err.log</string>
</dict></plist>
```

```bash
launchctl load ~/Library/LaunchAgents/com.mingtung.deals-radar.plist
launchctl start com.mingtung.deals-radar   # 立刻試跑一次
tail -f /tmp/deals-radar.log
```

**cron（簡單版）** — `crontab -e` 加一行（Mac 睡著時錯過的排程不會補跑）：

```cron
0 9,15 * * * /bin/bash /Users/你的帳號/deals-radar/scripts/run_and_push.sh >> /tmp/deals-radar.log 2>&1
```

Git push 需要 Mac 已設定好 GitHub SSH key 或 credential helper，排程才能無人值守。

## 託管（免費）

### Cloudflare Pages（推薦，綁自訂網域最順）
1. 把專案 push 到 GitHub repo。
2. Cloudflare Dashboard → Workers & Pages → Create → Pages → Connect to Git，選該 repo。
3. Build 設定：Framework preset = `None`，Build command 留空，**Build output directory = `/`（專案根目錄）**。
4. Deploy 後到 Custom domains 加 `deals.mintung.com`（網域在 Cloudflare 就一鍵完成 DNS）。
5. 之後 Mac 每次 push 新 `deals.json`，Pages 自動重新部署，約 1 分鐘生效。

### GitHub Pages（備選）
Repo → Settings → Pages → Source 選 `main` 分支、目錄 `/ (root)`。
自訂網域在同一頁填 `deals.mintung.com`，並在 DNS 加 CNAME 指向 `<帳號>.github.io`。

## 配合貝伊果屋（Threads @beigou0427）怎麼寫

定位一句話：**冷知識負責流量，撿漏吧負責承接「免費」意圖。**
看冷知識的人沒有購物意圖（蝦皮導購已證實死），但「免費領遊戲/序號」不用掏錢，
跟冷知識同屬「不花錢的爽感」，是帳號流量接得住的變現前站；站內置頂再放自己的 App/課程。

固定版位（不要用連結主文殺流量）：
1. **主文照舊**：沒路用的冷知識，無連結，拿搜尋流量。
2. **自回覆廣告位**：主文發出後立刻自回覆放撿漏吧連結（取代單一 App 連結，
   一個連結承接全部，站內置頂卡再導 App/課程）。
3. **個人檔案連結**：放 `deals.mintung.com`，搜尋流量點進主頁的人直接進站。
4. **置頂文**：一則「限免/序號每天整理在這」說明文 + 連結，長期掛著。

自回覆文案範本（**第一人稱發現式**，每天與 `scripts/generate_og.py` 單一最殺 OG 同調，**不寫免費遊戲限免**、不造假數字；舊版遊戲限免基準：16.6 萬瀏覽點入 77 人、0.046%）：

```
差點直接原價下單

剛剛結帳前多看一眼，挖到 {品牌＋單一最強折數}（{真實 PTT 推數，無則不寫}）
{門檻／輸碼條件}，{真實截止日}

我把今天還活著的 {N} 筆順手收在這，過期的都拿掉了：
deals.mintung.com

有用的幫我按一下「有效」，失效了我直接沉底。
```

節奏建議：每天主文照發冷知識；自回覆只放當天「一般人立刻用得到、折數最強且未過期」的那 1 筆（吃喝／外送碼／實測蝦皮好價），不要再用冷門免費遊戲當鉤子。

## ⚡ 信息差分類與刮刮樂折數卡規則（合規零造假）

- **刮刮樂折數卡（`price_compare`）**：卡面直接顯示實測 `PChome 24h` 參考價；刮開塗層（桌機滑鼠／手機滑動，支援 35% 自動全開與鍵盤點按備援）後才露出已核實的蝦皮好價區間、規格對應細節與真實折數。**未取得蝦皮免登入實價者絕不造假折數**，誠實顯示「蝦皮即時價待進賣場查看」或「點入看即時價（流量驗證）」。
- **信息差分類（`info_gap`，位於首屏「🎟️ 真碼現折」旁）**：
  - 來源 A：**PTT Lifeismoney 機制篩選**（直接復用已抓回的貼文，依關鍵字歸類 `🚨 錯價／破盤價`、`🪙 隱藏點數／領金`、`💳 卡友名額／登錄`、`⏱️ 限時價差／快閃`，並自 `eat_drink` 去重不雙卡重複）。
  - 來源 B1：**Google News 公開 RSS** 近 7 天台灣 Threads 錯價／信息差快訊（排除詐騙新聞，上限 3 筆，無近 7 天新文誠實回 0 筆）。
  - 來源 B2：`data/info_gap_manual.json`（站長手動同步之 Threads 原帖，自動過濾 `expires_at` 過期項）。
  - **合規紅線**：遵守 `threads.com/robots.txt`（禁止自動抓取），絕不直爬 Threads、蝦皮或酷澎，絕無假貼文。

## 訪客統計（Cloudflare Web Analytics 免費版）

本站**不放假 token、不使用 Cookie 追蹤廣告**，直接採用免費版 **Cloudflare Web Analytics** 檢視訪客數、訪客來源（Referrer）、熱門路徑（Paths）、裝置與國家分佈及 Core Web Vitals。

- **方式 A（推薦・一鍵自動注入，免改程式碼）**：
  1. 登入 [Cloudflare Dashboard](https://dash.cloudflare.com/)。
  2. 左側進入 **Workers & Pages** → 點選專案 **`deals-radar`**。
  3. 切到 **Metrics** 分頁 → 找到 **Web Analytics** → 點擊 **Enable**。
  4. Cloudflare 會在邊緣自動注入官方 beacon 腳本（`static.cloudflareinsights.com/beacon.min.js`），免重新部署即生效，約 5–15 分鐘後開始出現數據。
- **方式 B（備援・手動埋碼）**：
  1. 若 Metrics 內無自動注入按鈕，改從左側 **Analytics & Logs** → **Web Analytics** → **Add a site**，輸入網域 `deals.mintung.com`。
  2. 複製頁面顯示的 `<script defer src='https://static.cloudflareinsights.com/beacon.min.js' data-cf-beacon='{"token": "..."}'></script>`。
  3. 貼入 `index.html` 的 `<!-- cloudflare-web-analytics: ... -->` 預留位後 commit + push（**切勿與方式 A 重複開啟，否則瀏覽次數會計算兩次**）。


## Top 1 信任把關、PChome 歷史價雷達、獨立分類設定與遊戲序號區（2026-12-23）

- **獨立分類設定檔（`public/data/categories.json`）**：所有主分頁、次分類標籤、徽章／縮圖樣式、免費判斷規則、排序層級與預設 CTA 集中管理。未來新增分類只需編輯 `categories.json` 並讓後端輸出對應 `category`，**不需改寫 `index.html` UI**（已用 `game_redeem` 驗證，`index.html` 內硬編碼 0 處）。
- **PChome 24h 合法歷史價雷達（`scripts/pchome_history.py`）**：將 8 項常駐比價與 3 項蝦皮同規格 PChome SKU 每日寫入 `data/pchome_price_history.jsonl` 與 `public/data/pchome_history_summary.json`（僅首次／跨日／價差／滿 4 小時追加）。嚴守「**滿天數才亮燈**」：≥2 筆且跌 ≥30% 標「⚡ 近期急跌」、≥7 天且較 7 日均價跌 ≥25% 標「📉 7日明顯低價」、≥30 天且 ≤30 日最低價標「🏆 30日史低」。
- **好康網式信任三件套與今日最殺 TOP 3**：首屏新增單行可展開透明把關條（實測基準價・沒便宜不造假・不經手付款直跳原平台）與 TOP 3 橫向卡片（排除遊戲／補助／拍賣／開發者與未查實價的比價卡）。
- **遊戲序號區（`scripts/fetch_game_redeem.py`，`category="game_redeem"`）**：整合原神／崩壞：星穹鐵道／絕區零官方兌換碼（`hoyo-codes.seria.moe` 驗證 `status=OK`，直達官方兌換頁）與 GamerPower 虛寶／DLC 禮包，歸類於 `🎁 免費拿`，不搶首屏精選與 TOP 3。
- **排程頻率**：GitHub Actions（台北 `06:00–24:00` 整點 `:00`，`01:00–05:00` 休息）與 Mac `launchd`（同區間 `:12` 分錯峰備援）皆為每日 19 次；`fetch_flights.py` 啟用 `--min-interval-hours 6` 避免每小時重複呼叫 Aviasales API。
