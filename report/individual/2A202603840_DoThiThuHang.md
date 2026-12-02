# Báo cáo cá nhân — Day18 Track3: Memory Systems for AI Agent

## Thông tin và cách tái hiện

- Họ và tên: Đỗ Thị Thu Hằng
- MSSV: 2A202603840
- Link repo và commit code đã chạy: https://github.com/ThuHang2604/K5-L3B-Track3-Day18-DoThiThuHang-2A202603840-MemorySystems4Agent @ `118e958a43b766dc3b65396d147b379c394c99a3`
- Môi trường chạy log: Python 3.13.14, Windows PowerShell; các bài test và benchmark chạy offline, không dùng API key.
- Lệnh chạy từ root repo:

```powershell
python lab/tools/check_frozen.py
python lab/tools/test_lab.py lab/tests/autograder -q 2>&1 | Tee-Object lab/results/pytest-core.txt
python lab/tools/test_lab.py lab/tests/student -q 2>&1 | Tee-Object lab/results/pytest-student.txt
python lab/src/benchmark.py 2>&1 | Tee-Object lab/results/benchmark.txt
python lab/tools/test_lab.py -q
```

Các lệnh trên đều có mã thoát 0: FROZEN 39/39, core 27 passed, student 4 passed và full suite 51 passed. Benchmark chạy lần hai cho output giống lần đầu.

## Thiết kế CP1–CP3

**Ba lớp nhớ tách riêng.**

| Lớp | Ở đâu | Phạm vi | Dùng để làm gì |
|---|---|---|---|
| Short-term (recent messages) | `CompactMemoryManager.state[thread_id]["messages"]` (RAM) | một thread | follow-up ngay trong hội thoại |
| Compact summary | `CompactMemoryManager.state[thread_id]["summary"]` (RAM) | một thread | thay phần lịch sử cũ khi thread vượt ngưỡng |
| Persistent profile | `state/profiles/<user>/User.md` (đĩa) | một user, mọi thread, mọi instance | fact ổn định: tên, nơi ở, nghề, style, sở thích... |

Baseline chỉ có lớp 1 (lịch sử đầy đủ theo `thread_id`, không compact, không `User.md`). Advanced có cả ba.

**Estimator** (`estimate_tokens`): strip; rỗng → 0; ngược lại `ceil(len/4)`, tối thiểu 1. Một hàm duy nhất, mọi agent và benchmark cùng import, nên so sánh hai agent dùng cùng thước đo.

**`UserProfileStore`.** `path_for` chỉ giữ nguyên ID khớp `[0-9A-Za-z_-]+`; ID có ký tự khác (`../`, `\`, `:`, dấu tiếng Việt...) được thay ký tự lạ bằng `_` và **thêm 10 ký tự SHA-1 của ID gốc**, nên `a/b` và `a_b` không bao giờ trùng file. Sau đó resolve và kiểm tra `is_relative_to(root)`, sai thì `ValueError`. `write_text` tạo thư mục cha, ghi với `newline=""` để số byte trên đĩa đúng bằng nội dung. `edit_text` thay đúng lần xuất hiện đầu, trả False khi không thấy (hoặc chuỗi tìm rỗng). `file_size` trả 0 khi chưa có file.

**Định dạng `User.md`** (ví dụ thật cuối suite Standard, trong `lab/results/benchmark.txt`):

```markdown
# User Profile

- Tên: DũngCT
- Nơi ở hiện tại: Huế
- Nghề nghiệp hiện tại: MLOps engineer
- Style trả lời mong muốn: ngắn và có cấu trúc | ngắn gọn, có bullet và ví dụ thực chiến | ...
- Mối quan tâm kỹ thuật: ... | Python, AI agent và benchmark memory | markdown | Python, AI ứng dụng và ...
- Đồ uống yêu thích: cà phê sữa đá
- Món ăn yêu thích: mì Quảng
- Thú cưng: corgi tên Bơ
```

Field đơn (tên, nơi ở, nghề, đồ uống, món ăn, thú cưng) chỉ giữ **giá trị hiện tại**; correction sửa đúng dòng đó bằng `edit_text` (`apply_updates`). Field danh sách (style giữ 3, interests giữ 4 ghi chú gần nhất, khử trùng lặp) vì người dùng mô tả một preference qua nhiều câu khác nhau, câu sau không nên xoá hẳn câu trước. Giới hạn số ghi chú giữ cho file không phình vô hạn.

**Trích fact và correction** (`extract_profile_updates`):
1. `split_sentences` → bỏ câu hỏi: kết thúc bằng `?` hoặc kết thúc bằng từ hỏi `gì/nào/đâu/ai/chưa/không/sao` (bắt được cả "...đồ uống yêu thích của mình là gì." không có dấu hỏi). So khớp phân biệt hoa thường để "startup AI." không bị coi là từ hỏi "ai".
2. Tách câu thành mệnh đề theo `,` `;` `:` và các liên từ `chứ / nhưng / dù`.
3. Mệnh đề có cue phủ định/nhiễu (`không còn`, `không phải`, `chỉ là`, `đùa`, `đừng`, `nếu`, `họp`, `lúc đầu`, `trước đó`, `ví dụ cũ`...) bị bỏ qua cho nơi ở và nghề. Trong mệnh đề hợp lệ, địa danh đứng ngay sau `từ` cũng bị bỏ ("cập nhật từ Huế sang Đà Nẵng" → Đà Nẵng). Giá trị khẳng định **xuất hiện sau cùng** thắng.
4. Nơi ở cần cue cư trú (`ở/sống/chuyển/nơi ở`). Nếu cả câu là câu về chuyến đi (`họp`, `công tác`, `du lịch`, `chỉ là`...), chữ "ở" không đủ mà phải có cue mạnh (`sống`, `đang ở`, `hiện ở`, `nơi ở`, `chuyển`). Ca này do test cá nhân phát hiện (xem CP5).
5. Nghề: mẫu `<1 từ> engineer|developer|manager|scientist|...` trong mệnh đề có `làm/nghề/chuyển sang/là`.
6. Tên, đồ uống, món ăn, thú cưng: mẫu cố định ("tên là", "đồ uống yêu thích là", "vẫn uống", "món ăn yêu thích là", "nuôi"); style lấy cụm sau lần cuối "trả lời" nếu có từ khoá style (`ngắn/gọn/bullet/ví dụ/cấu trúc/trade-off`...); interests chỉ khi chủ ngữ là người dùng ("mình (vẫn/đang) thích/quan tâm"), tránh khớp "yêu thích", "giải thích".

Câu hỏi có địa danh cũ ("Mình có sống ở Đà Nẵng không?") vì vậy không ghi đè hồ sơ. Ca correction của autograder và stress (Huế → Đà Nẵng, Hà Nội đi họp, product manager là câu đùa) đều cho đúng `Đà Nẵng` / `MLOps engineer`.

**Compact** (`CompactMemoryManager.append`): append message; nếu `estimate(summary) + Σ estimate(messages) > threshold_tokens` **và** số message > `keep_messages`, thì phần cũ (mọi message trừ `keep_messages` cuối) cùng summary cũ được đưa vào `summarize_messages`, recent giữ nguyên văn và thứ tự, `compactions += 1` cho đúng thread đó. `summarize_messages` nhận summary cũ như một message `role="summary"` nên **kế thừa** fact và ghi chú cũ. Summary gồm một dòng `Facts:` (fact trích bằng chính `extract_profile_updates`, fact mới đè cũ) và tối đa 6 ghi chú 14 từ. Kích thước summary bị chặn dù thread dài bao nhiêu. Ngưỡng chỉ là điều kiện kích hoạt: một message đơn dài hơn ngưỡng vẫn được giữ trong recent.

**Advanced** (`_reply_offline`), đúng thứ tự CP3: trích fact → `apply_updates` vào `User.md` → append user → đo prompt → sinh response → append assistant → cộng counter. Prompt mỗi lượt = `estimate(User.md) + estimate(summary) + Σ estimate(recent)`, trong đó message hiện tại đã nằm trong recent nên được tính đúng một lần (chỉ cộng bù nếu `keep_messages=0` làm nó bị nén). Response cho câu recall (`is_recall_request`: câu hỏi, hoặc có "nhắc lại/tóm tắt/nhớ lại/là ai/biết") chỉ liệt kê các field được hỏi (`requested_fields`) từ **hồ sơ**, ưu tiên hồ sơ hơn fact trong summary/recent của thread vì hồ sơ đã xử lý correction. Response không bao giờ nêu giá trị cũ. Câu không phải recall chỉ nhận "Đã ghi nhận" kèm field vừa cập nhật.

**Baseline** (`_reply_offline`): append user, prompt = toàn bộ lịch sử thread, response recall dựng fact tạm từ message user **của thread hiện tại** bằng cùng extractor (để phép so sánh công bằng: khác nhau ở phạm vi nhớ, không khác ở "trí thông minh"), rồi append assistant và cộng counter. Không có `profile_store`, `memory_file_size` luôn 0.

**Tách user/thread.** Hồ sơ khoá theo `user_id`; counter và compact state khoá theo `thread_id`. Benchmark đặt tên thread `<conv_id>::train` / `<conv_id>::recall-<i>` nên không trùng. Giới hạn: nếu hai user cố tình dùng cùng `thread_id`, summary của thread đó sẽ dùng chung (hồ sơ thì không). Interface chấm bằng `thread_id` nên mình giữ khoá này và ghi lại rủi ro.

## Hai bảng benchmark CP4

Nguồn: `lab/results/benchmark.txt` (threshold 600, keep 4 theo config mặc định).

**Standard** (10 conversation / 101 lượt / 14 câu recall):

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2,676 | 12,002 | 0.000 | 1.00 | 0 | 0 |
| Advanced | 3,077 | 25,086 | 1.000 | 5.00 | 606 | 0 |

**Long-context stress** (1 conversation / 16 lượt / 3 câu recall):

| Agent | Agent tokens only | Prompt tokens processed | Cross-session recall | Response quality | Memory growth (bytes) | Compactions |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2,916 | 23,340 | 0.000 | 1.00 | 0 | 0 |
| Advanced | 3,115 | 10,651 | 1.000 | 5.00 | 705 | 20 |

**Cách tính.**
- *Recall*: chuẩn hoá NFC + `casefold()` cả answer lẫn expected; đủ mọi chuỗi = 1, một phần = 0.5, không có hoặc expected rỗng = 0; lấy trung bình trên các câu recall.
- *Quality 0–5* (`heuristic_quality`) = `3 × recall` + `1` nếu `0 < estimate_tokens(answer) ≤ 120` (ngắn gọn, đúng yêu cầu người dùng trong dataset) + `1` nếu không chứa câu né ("chưa có thông tin", "không biết"...). Rỗng = 0, kẹp [0, 5]. Đây là heuristic bề mặt, **không** phải đánh giá ngữ nghĩa của LLM. Baseline được 1.0 nhờ câu trả lời ngắn, còn lại mất điểm vì không nhớ và né.
- *Agent tokens only*: Σ `estimate(user) + estimate(assistant)` mọi lượt, gồm cả lượt recall.
- *Prompt tokens processed*: Σ context thực sự dùng ở từng lượt (không có system prompt; Advanced = User.md + summary + recent; Baseline = toàn bộ lịch sử thread).
- *Memory growth*: Σ kích thước `User.md` sau trừ trước của mọi user trong suite.
- *Compactions*: Σ trên mọi thread của suite (train + recall).

**Giao thức.** Mỗi suite và mỗi agent có `TemporaryDirectory` riêng, truyền qua `dataclasses.replace(config, state_dir=...)`, nên lần chạy sau luôn sạch và không đụng `state/` thật. Agent chỉ nhận `question`; `expected_contains` chỉ đi vào hàm chấm. Sau mỗi conversation, hỏi recall ngay, mỗi câu một thread mới. Hồ sơ của cùng user được giữ qua các conversation trong suite. Test spy `test_benchmark_protocol_uses_fresh_recall_and_counts_all_threads` pass.

**Đối chiếu hai lần chạy.** Chạy lần hai và `diff` với log: giống hệt nhau. Offline không có ngẫu nhiên, không gọi mạng, state tạm mới nên kết quả lặp lại.

## Phân tích và test CP5

**Recall qua instance mới.** Advanced ghi fact ra `User.md` trên đĩa. Instance mới đọc lại file khi trả lời nên vẫn nhớ trong thread mới (14/14 Standard, 3/3 Stress). Baseline = 0 ở thread mới vì lịch sử khoá theo `thread_id`. Nhưng trong cùng thread nó vẫn nhớ (đã kiểm: hỏi lại câu stress trong thread training thì Baseline trả "Đà Nẵng / MLOps engineer"). Như vậy phép so sánh đo đúng sự khác biệt về phạm vi nhớ.

**Vì sao Advanced tốn prompt hơn ở hội thoại ngắn (Standard: 25,086 so với 12,002, gấp 2,1 lần).** Mỗi conversation Standard chỉ khoảng 10 lượt ngắn. Lịch sử chưa bao giờ vượt 600 token nên **không compact lần nào** và Advanced không tiết kiệm được gì. Ngược lại, mỗi lượt nó còn mang thêm `User.md` (tới ~600 byte, khoảng 120–150 token) vào prompt, nhân với 115 lượt (101 + 14 recall). Riêng 14 lượt recall ở thread mới: Baseline chỉ xử lý câu hỏi, Advanced xử lý câu hỏi cộng cả hồ sơ. Đây là cái giá của recall 1.0. Token hội thoại của Advanced cũng cao hơn (3,077 so với 2,676) vì câu trả lời có liệt kê fact và ghi chú "Cập nhật: ...".

**Compact ở thread dài (Stress: 10,651 so với 23,340, giảm 54%).** Mỗi lượt stress dài ~150–200 token. Baseline phải xử lý lại toàn bộ lịch sử ở mỗi lượt nên prompt tăng gần bậc hai. Advanced compact 20 lần, mỗi lượt chỉ mang hồ sơ + summary (bị chặn) + 4 message gần nhất. Phép đối chứng cùng code Advanced, chỉ đổi ngưỡng:

| Suite | Ngưỡng | Prompt tokens | Compactions | Recall |
|---|---:|---:|---:|---:|
| Stress | tắt compact (10⁹) | 26,036 | 0 | 1.0 |
| Stress | 600 (mặc định) | 10,651 | 20 | 1.0 |
| Stress | 300 | 10,405 | 28 | 1.0 |
| Standard | tắt compact | 25,086 | 0 | 1.0 |
| Standard | 150 | 22,268 | 66 | 1.0 |

Không compact thì Advanced còn tốn hơn Baseline (26,036 > 23,340) vì cộng thêm hồ sơ. Nghĩa là **phần giảm prompt đến từ compact, không phải từ User.md**. Recall giữ 1.0 vì fact quan trọng nằm trong hồ sơ và dòng `Facts:` của summary. Hạ ngưỡng xuống dưới 300 gần như không giảm thêm: lúc đó prompt chủ yếu là các message recent dài, không nén được nữa.

**Memory growth.** 606 byte (Standard) và 705 byte (Stress). File tăng nhanh ở vài conversation đầu rồi gần như dừng, vì field đơn bị ghi đè và field danh sách có trần 3–4 ghi chú. Chi phí thật là file này vào prompt ở **mọi** lượt. Nếu để danh sách không giới hạn thì cả byte lẫn prompt sẽ tăng tuyến tính theo thời gian.

**Rủi ro fact sai / summary mất thông tin / giới hạn so khớp chuỗi.**
- Extractor là luật tay: chỉ biết địa danh trong `KNOWN_LOCATIONS`, nghề theo mẫu "<từ> engineer/manager...", cue phủ định cố định. Một câu nói khác cách ("mình dọn về Pleiku rồi") sẽ bị bỏ sót. Một câu có "nếu" chân thật ("nếu hỏi thì mình đang ở Huế") lại bị bỏ qua vì `nếu` là cue nhiễu.
- Interests lưu ghi chú nguyên văn nên lẫn sở thích không kỹ thuật ("chạy bộ và nghe lo-fi buổi tối" nằm trong "Mối quan tâm kỹ thuật"). Recall vẫn đủ vì có "Python, AI...", nhưng nhãn field không chính xác.
- Summary chỉ giữ 6 ghi chú 14 từ: ý trừu tượng của chuỗi stress (readiness, externality, uncertainty, efficiency) **không** được giữ nguyên. Nếu hỏi về pattern bốn bản tin sau khi compact, Advanced không trả lời được. Test prompt-load chỉ chứng minh giảm context, không chứng minh summary đủ.
- Recall so khớp chuỗi: câu trả lời chứa cả giá trị cũ lẫn mới vẫn được 1 điểm. Vì vậy response của mình chỉ in giá trị hiện tại, và test cá nhân kiểm tra cả chuỗi **không được** xuất hiện (Quy Nhơn, Singapore, security analyst).
- Response style trả về nối 3 ghi chú bằng `|`, đúng chuỗi nhưng chưa phải một câu tự nhiên.

**Bốn test cá nhân** (`lab/tests/student/test_agents.py`, log `lab/results/pytest-student.txt`). Đều dùng `tmp_path` + `make_config` (state trong tmp, threshold 80, keep 2) và dữ liệu ngoài dataset (tên, thành phố, nghề khác):
1. `test_user_markdown_read_write_edit`: đọc user chưa có file → ""; ghi, đọc lại từ store mới; edit chỉ đổi lần xuất hiện đầu; edit chuỗi không có → False; hai user không lẫn; 4 ID nguy hiểm vẫn nằm trong root; `a/b` khác `a_b`; correction qua agent sửa đúng dòng "Nơi ở hiện tại" trong User.md.
2. `test_compact_trigger`: 17 message dài → recent đúng 2 message cuối, đúng thứ tự; ≥3 lần compact; fact "Bảo Trâm / Vũng Tàu" ở message đầu sống qua nhiều lần nén; summary ngắn hơn phần lịch sử bị thay; thread khác và thread chưa dùng có counter 0.
3. `test_cross_session_recall`: Baseline nhớ trong thread cũ, quên ở thread mới; Advanced tạo lại instance vẫn trả "Hoàng Yến / Biên Hòa / data engineer" và **không** chứa Quy Nhơn, Singapore, security analyst; user thứ hai không thấy hồ sơ user đầu.
4. `test_compact_reduces_prompt_load_on_long_thread`: 31 lượt dài, Advanced có compact và tổng prompt < Baseline; prompt từng lượt của Baseline tăng >10 lần còn Advanced bị chặn (< 1/3 lượt cuối của Baseline); vẫn trả lời được tên nói ở lượt đầu.

**Kiểm tra test có bắt lỗi (mutation).** Cố tình cài từng lỗi vào bản sao repo rồi chạy test cá nhân. Cả 6 biến thể đều bị test đỏ: Baseline dùng chung một session cho mọi thread; Advanced không đọc hồ sơ; compact bỏ summary cũ; không bao giờ compact; bỏ xử lý cue phủ định; bỏ lọc câu chuyến đi.

**Lỗi đã tìm và sửa.**
- (1) Ban đầu bộ tách mệnh đề có tách theo "còn", nên "giờ mình đang ở Huế chứ **không còn** ở Đà Nẵng" bị cắt thành "không" | "ở Đà Nẵng". Kết quả là Đà Nẵng bị ghi làm nơi ở. Phát hiện khi in hồ sơ sau từng conversation Standard; sửa bằng cách chỉ tách theo `chứ/nhưng/dù`.
- (2) "startup AI." bị coi là câu hỏi do khớp không phân biệt hoa thường với từ hỏi "ai". Sửa bằng regex phân biệt hoa thường.
- (3) Mutation "bỏ xử lý phủ định" lúc đầu **không** làm test đỏ. Xem lại thì thấy ca "Tuần trước mình ở Singapore nhưng chỉ là đi công tác" vẫn bị ghi thành nơi ở, vì mệnh đề đầu không có cue phủ định. Mình thêm quy tắc câu chuyến đi (cần cue cư trú mạnh) và hai câu test mới (giá trị cũ đứng sau giá trị mới; "ở" trơn trong câu công tác). Kiểm lại: hai mutation tương ứng giờ đều đỏ, toàn bộ 51 test pass, benchmark không đổi.

## Bonus và tự đánh giá

Bonus: **không thực hiện** (B1 confidence threshold, B2 decay, B3 live mode đều chưa làm; agent ném `NotImplementedError` nếu có ai gắn live agent).

| Mã | Tiêu chí | Tự chấm | Ghi chú |
|---|---|---:|---|
| C1 | Estimator | 5/5 | 0 cho rỗng, dùng chung |
| C2 | CRUD + đường dẫn | 10/10 | hash chống trùng ID sau chuẩn hoá |
| C3 | Compact | 15/15 | kế thừa summary, giảm 54–59% prompt ở stress |
| C4 | Baseline | 10/10 | |
| C5 | Persistent recall | 15/15 | |
| C6 | Correction/nhiễu/tách user | 9/10 | luật tay, hạn chế với cách nói ngoài mẫu |
| C7 | Chỉ số | 10/10 | |
| C8 | Giao thức | 10/10 | |
| C9 | Test cá nhân | 5/5 | có mutation test |
| C10 | Báo cáo + log | 10/10 | Báo cáo, log thật và commit code đã chạy được ghi đầy đủ |
| | **Bắt buộc** | **99/100** | Bonus: 0/10 |

## AI, tài liệu tham khảo và khó khăn

- **AI**: dùng Claude (Anthropic) để đọc đề, gợi ý thiết kế và viết phần lớn code `lab/src/*`, test cá nhân, bản nháp báo cáo. Mình kiểm chứng bằng cách chạy autograder, test cá nhân, benchmark hai lần, in hồ sơ sau từng conversation, và mutation test 6 biến thể; mình đọc lại từng hàm để giải thích được quy tắc trích fact, công thức prompt và quality.
- **Tài liệu**: `docs/contracts.md`, `docs/student_guide.md`, `docs/CHECKPOINTS.md`, `docs/RUBRIC.md`; helper `lab/src/vi_text.py`. Không dùng ví dụ trong `docs/references/examples/` (Mem0/LangGraph) cho phần bắt buộc.
- **Khó khăn**: (1) phân biệt nơi ở thật với địa danh trong câu đính chính/đi họp khi chỉ có luật, không có LLM; (2) tránh cách đếm đôi message hiện tại trong prompt; (3) hiểu vì sao Advanced "thua" Baseline về token ở Standard: không phải bug mà là chi phí hồ sơ khi chưa có gì để nén.
