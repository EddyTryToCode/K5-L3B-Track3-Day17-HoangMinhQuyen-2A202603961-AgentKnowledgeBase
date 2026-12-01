# Báo cáo Lab Day 17 — Agent Knowledge Base

**Họ tên:** Hoàng Minh Quyền · **MSSV:** 2A202603961 · **Provider / model:** `claude-cli`, strong `claude-sonnet-5-5`, fast `claude-haiku-5-5`

## 0. Đọc repo

1. **Công bằng:** mọi hệ thống trả lời qua cùng `flat_rag.generate()` (cùng `ANSWER_SYSTEM`, `MODEL_STRONG`, `max_tokens=500`) và cùng `llm.chat()` có cache; chỉ *ngữ cảnh* khác nhau; `run_one` không tính chi phí judge. **Token song song:** `Usage` theo thread (`threading.local`); `llm.imap` cộng bộ đếm của worker vào thread đã gọi bằng `_merge` (dưới `_lock`).
2. Header trang: `url, title, section, prev, next, links, symbols`. `prev/next` → cạnh `NEXT` và tool `follow_links`; `links` → `LINKS_TO`, `follow_links`; `symbols` → `MENTIONS`/`MEMBER_OF` và seed của GraphRAG.
3. Loại câu: single_hop 13, multi_hop 4, cross_component 3, aggregation 2, unanswerable 2, conflict 1. Dự đoán: flat thua ở conflict và multi_hop/cross_component → mục 7: đúng với conflict, sai với hai loại còn lại.

## 1. Khám phá corpus

110 trang: timeline-js 24, timeline-react 21, examples 13, features 12, installing 10, basics 8, best-practices 7, integrations 6, about 5, graph-nexus 3, site 1. Dài nhất `timeline-js-api` (41 246 ký tự), ngắn nhất `examples-teammessages` (105). **16 trang** `timeline-react-*` gần trùng `timeline-js-*` (Jaccard shingle-5 0.52–0.98). Top symbol: `Chart.load` 12 trang, `Chart.layout` 10, `Chart.foreground` 8; chỉ 34/110 trang có symbol.

Chunk-level retrieval khó vì: (1) **trùng lặp** JS/React chiếm chỗ trong top-k; (2) **thông tin rải trang**: 9/25 câu cần ≥ 2 trang gold (q11 cần 3); (3) **mâu thuẫn có chủ đích** (PDF export, Leaflet, `showEventFolds`); (4) độ dài lệch, trang API dài sinh nhiều chunk na ná nhau.

## 2. Chunking, BM25, flat RAG

| Câu | fixed top-6 | heading top-6 | | Biến thể (23 câu có gold) | MRR | recall@1 | recall@6 |
|---|---|---|---|---|---|---|---|
| q01 | 1/1 | 1/1 | | fixed (499 chunk) | 0.862 | 64.5% | 92.0% |
| q09 | 1/2 | 1/2 | | heading (812 chunk) | **0.946** | **72.5%** | 93.5% |
| q11 | 2/3 | **3/3** | | heading, bỏ breadcrumb | 0.886 | 65.9% | 93.5% |
| q14 | 2/2 | 2/2 | | heading, tokenizer thường | 0.924 | 70.3% | 95.7% |
| q18 | 1/2 | 1/2 | | | | | |

Recall@6 gần bão hoà vì câu hỏi nêu đúng tên API; chỉ q11 khác. Khác biệt nằm ở **thứ hạng**. **Breadcrumb** chép tiêu đề trang/section vào mọi chunk con nên chunk vẫn chứa tên tính năng vốn chỉ có ở heading; bỏ nó làm MRR giảm 0.946 → 0.886. **Tokenizer** tách `GraphNexus.webGLSupport()` thành `web, gl, support…` nên "WebGL support" khớp tên API (MRR 0.946 so với 0.924); đổi lại mảnh chung như `map`, `chart` gây nhiễu nhẹ (q10).

## 3. Agentic loop

| Câu | Bước | Hành động | Dừng vì |
|---|---|---|---|
| q01 | 1 | answer | judge: đủ ngữ cảnh |
| q25 | 4 | search → **follow_links**(graph-nexus) → open_page → search("Svelte") | kẹt: không thêm evidence mới |
| q24 | 4 | search ×2 → follow_links → search | hết `max_steps` → "does not cover this" |

21/25 câu dừng ngay bước 1. So với flat: **2.32 vs 1 lời gọi/câu** (thêm judge tier fast), token vào +118%, latency 12.3 vs 5.5 s; USD thấp hơn (0.0032 vs 0.0036) vì lời gọi thêm ở tier rẻ và generate bắt đầu từ 4 chunk. Đổi lại chỉ thắng **q07**: search thêm kéo được betweenness (`directed:true`).

## 4. Compiled wiki

`_lint.md` có 40 dòng CONFLICT trên 17 topic. Dòng PDF: *"PDF export requires importing PDFKit and optionally SVG-to-PDFKit [about-security] vs PDF export has no dependencies, since the PDF writer is built into Nexus [features-pdf-export]"*. Kiểm trên trang gốc: `features-pdf-export`: "None. The PDF writer is built into Nexus…"; `about-security`: "Using PDF chart export requires importing PDFKit…"; `third-party-libraries`: "PDF export uses PDFKit and can also use SVG-to-PDFKit." → mâu thuẫn **thật**. Wiki bắt được nhờ đưa facts của trang khác topic vào prompt compile. Nhưng không phải dòng nào cũng là mâu thuẫn thật (chart vs timeline, core vs tuỳ chọn), nên `_lint.md` là danh sách cần người kiểm. Chi phí index: **132 lời gọi** (110 fast + 22 strong), 236k/85k token, $0.70 (giá placeholder).

## 5. Knowledge graph

1 187 node (Symbol 266, Feature 220, Option 163, Value 122, Page 110, khác 306), 4 268 cạnh. **Deterministic:** MENTIONS 434, LINKS_TO 347, MEMBER_OF 256, IN_SECTION 110, NEXT 95. **LLM** (984 triple, 110 lời gọi strong, $0.78): CONFIGURED_BY 249, REQUIRES 239, PART_OF 180, DEFAULT_IS 108, khác 208. **Derived:** MENTIONED_IN 1 348, RELATED 694.

- Tỉ lệ loại: sai ontology **0%**, sai evidence **0%**; 38 triple qua nhờ khớp mờ ≥ 70% từ.
- Hữu ích: `view3d -[INCOMPATIBLE_WITH]-> map mode` (q10), `combo().open -[INCOMPATIBLE_WITH]-> map mode` (q09), cặp `PDF export -[REQUIRES]-> PDFKit` / `-> PDF writer` (hai phía q11).
- Sai lọt lưới: `time bar -[REQUIRES]-> chart`, evidence "The time bar and chart are independent of one another." Câu trích **có thật** nên `evidence_ok` chấp nhận, nhưng nghĩa **ngược**: bộ lọc chỉ kiểm trích dẫn tồn tại, không kiểm nó ủng hộ quan hệ. Tỉ lệ loại 0% không có nghĩa 984 triple đều đúng.

## 6. GraphRAG

q11: seeds `ent:pdf export`, `ent:nexus` + 3 trang BM25; subgraph 195 node / 445 cạnh / 51 trang, đủ 3 trang gold trong context. Flat top-6 **cũng có đủ 3 trang gold**, nhưng chunk của `pdf-export` là *Introduction*, không phải "Dependencies: None" → chọn phía PDFKit (0.5). Graph thấy phía còn lại nhờ **evidence của triple** `PDF export -[REQUIRES]-> PDF writer` → 1.0. Bỏ hub cut-off: q11 tăng lên 360 node / 989 cạnh nhưng context **giống hệt**; trên 25 câu subgraph lớn gấp TB 2.4 lần (tối đa 5×), context đổi ở 9/25 câu. Hub lớn nhất là `api-signatures` (bậc 205); cut-off giữ subgraph gọn và tránh trang hub chiếm top-6.

## 7. Benchmark

| system | accuracy | recall | latency (s) | calls | tokens in/out | cost/q | aggr. (2) | conflict (1) | cross (3) | multi (4) | single (13) | unans. (2) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| closed_book | 8% | 0% | 8.0 | 1.0 | 47/168 | .0018 | 0% | 0% | 0% | 12% | 0% | 75% |
| flat | 96% | 93% | 5.5 | 1.0 | 1117/135 | .0036 | 75% | 50% | 100% | 100% | 100% | 100% |
| agentic | **98%** | 92% | 12.3 | 2.3 | 2433/175 | .0032 | **100%** | 50% | 100% | 100% | 100% | 100% |
| wiki | 86% | 96% | 5.4 | 1.0 | 1958/123 | .0051 | 75% | **100%** | 67% | 100% | 85% | 100% |
| graph | 84% | 86% | 5.4 | 1.0 | 2694/125 | .0066 | 75% | **100%** | 67% | 75% | 88% | 100% |
| hybrid | 94% | **98%** | 5.6 | 1.0 | 2882/141 | .0072 | 75% | **100%** | 100% | 88% | 96% | 100% |

1. **Ai thắng, vì sao.** single/multi/cross: flat và agentic 100%, vì câu nêu đúng tên API; kể cả khi thiếu 1/2 trang gold vẫn đúng (q09, q10, q18). Conflict: wiki/graph/hybrid thắng ở q11 (xem mục 6). Aggregation: agentic nhờ q07. **Wiki thua** vì mất thông tin khi nén ≤ 10 facts/trang: notes không có "`serialize` bỏ qua aggregation" (q16 = 0) hay "đóng combo khi sang map mode" (q09 = 0). **Graph thua** vì xếp trang theo số fact trích, nên trang nhiều triple đè trang đúng: q20 thiếu `installing-upgrading` → 0; q14 lấy `site` thay vì trang migration → 0. Hybrid bù bằng chunk BM25 (94%).
2. **Recall vs accuracy.** Giải thích một phần: graph khi recall < 100% chỉ đạt 38% (4 câu). Nhưng recall cao vẫn sai: wiki q09/q16 (recall 100%, 0 điểm, vì slug còn nhưng fact đã mất), flat q11 (đúng trang, sai đoạn). Recall thấp vẫn đúng: flat q09/q10/q18. Recall theo trang là thước đo thô.
3. **Hoà vốn** N* = chi phí index / (cost/câu baseline − cost/câu hệ thống). Wiki (0.0051), graph (0.0066), hybrid (0.0072) đều **đắt hơn mỗi câu** so với flat (0.0036) và agentic (0.0032) vì ngữ cảnh dài hơn → **không bao giờ hoà vốn** về tiền. Chỉ khi tính theo token, wiki so với agentic cần ~607 câu. Giá trị của index nằm ở câu mâu thuẫn và `_lint.md`, không ở chi phí.
4. **Kiểm tra tay judge: đồng ý 5/5.** flat q11 = 0.5 (chọn phía PDFKit), wiki q11 = 1.0 (nêu hai phía), flat q07 = 0.5 (trang gốc ghi betweenness `directed:true` nhưng câu trả lời nói "không nói"), agentic q11 = 0.5, closed_book q24 = 1.0 (từ chối, không bịa giá). Thiên lệch: judge cùng model có thể ưu tiên văn phong của chính mình và câu dài (Zheng 2023; Panickssery 2024). Không nhất quán quan sát được: agentic q07 thêm ý về degree/closeness vẫn được 1.0, global q07 nói ý tương tự chắc hơn chỉ được 0.5. Lỗi đo đã sửa: judge in 2 JSON ở hybrid q18 nên bị chấm 0; parse lại object cuối từ cache → 0.5.
5. **Bootstrap 95% CI** (1000 lần) cho hiệu so với flat: agentic +2 [+0, +6], wiki −10 [−22, +2], graph −12 [−26, +0], hybrid −2 [−10, +6], closed_book −88 [−96, −76]. Chỉ closed_book khác có ý nghĩa; **25 câu chưa đủ để kết luận hệ nào hơn flat**.

**Giới hạn:** 25 câu, 1 lần chạy, n = 1–2 ở vài loại; judge cùng model. `claude-cli` chỉ xấp xỉ token (4 ký tự/token), giá là placeholder, latency gồm ~5 s khởi động CLI. closed_book chạy trong Claude Code có MCP: model gọi tool, bị từ chối quyền rồi từ chối trả lời, nên đạt 75% ở unanswerable là cao hơn "model trần". Wiki thiếu facts trang time zones do lỗi parse JSON (đã sửa code, chưa build lại).

## 8. Khuyến nghị

Với tài liệu SDK thật của công ty, tôi chọn **flat RAG (heading chunk + BM25) làm mặc định, bật vòng agentic khi judge báo chưa đủ ngữ cảnh**: flat 96% với 1 lời gọi/câu, agentic 98% với +1.3 lời gọi tier rẻ, và không hệ nào hơn flat có ý nghĩa thống kê. Wiki/graph không đáng tiền index để *trả lời* (đắt hơn mỗi câu, không hoà vốn), nhưng **bước compile đáng chạy định kỳ để kiểm định tài liệu**: 40 điểm mâu thuẫn, và conflict là loại duy nhất wiki/graph thắng. Nếu tài liệu lớn hơn nhiều, hoặc có nhiều câu đa trang và câu tổng quan, tôi sẽ đo lại hybrid.

## 9. Bonus — Global summaries

Louvain (resolution 1.0, seed 42) trên graph đã bỏ cạnh cấu trúc → 20 cộng đồng; 19 báo cáo cộng đồng phủ 110 trang (19 lời gọi strong, $0.40). Trả lời bằng map-reduce: model fast đọc báo cáo theo lô 5 và chấm điểm từng ý, rồi `generate()` chung tổng hợp 20 ý tốt nhất (`kb/global_summaries.py`). Kết quả: **q07 = 0.5, q21 = 1.0** (5 lời gọi/câu, recall 100%), tức ngang flat/wiki/graph/hybrid (75%), kém agentic (100%). Lý do: hai câu aggregation thực chất là liệt kê trong **một trang**, nên retrieval cục bộ đã đủ; global search hợp với câu tổng quan toàn corpus, loại câu mà bộ đề không có. Báo cáo giữ được chi tiết (q21 đủ 6 ngôn ngữ), nhưng ở q07 model suy rộng `direction:'any'` thành "degree/closeness cũng bỏ qua hướng" nên bị 0.5. Bonus "graph thắng ≥ 15 điểm %" trên multi_hop + cross_component + conflict: flat 93.8%, hybrid 93.8%, graph 75.0% → **không đạt**; trần chênh lệch chỉ 6.2 điểm.
