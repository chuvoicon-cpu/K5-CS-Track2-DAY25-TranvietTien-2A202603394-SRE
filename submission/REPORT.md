# Báo cáo Day 25 — SRE cho dịch vụ LLM

**Họ tên** TranvietTien · **MSSV** 2A202603394

**Máy đo** Intel Core i7-8650U, 4 lõi vật lý, 8 luồng, Linux 7.0.0-48-generic, Python 3.14.4. Starter, các biến thể và policy cuối đều được chạy lại trên localhost với seed gốc của harness.

## Phần A — SLI, SLO và baseline

**A1.** SLI khả dụng là tỷ lệ request hợp lệ nhận HTTP 200, với mục tiêu 99% trong 30 ngày. SLI độ trễ là tỷ lệ request thành công có TTFT ≤ 800 ms, tương ứng mục tiêu p95 TTFT ≤ 800 ms. Chỉ số bổ sung good_rate đếm các request thỏa cả hai điều kiện trên tổng số request, để phản hồi 429/503 nhanh vẫn được tính là không đạt. TTFT đo thời gian chờ token đầu, bao gồm xếp hàng, prefill và retry. TPOT đo khoảng thời gian trung bình giữa các token tiếp theo, phản ánh tốc độ decode. Giữ hai chỉ số giúp phân biệt chờ bắt đầu với phản hồi sinh chậm sau khi đã bắt đầu.

**A2.** Mình lọc status bằng 200 từ log, sắp xếp ttft_ms tăng dần rồi lấy phần tử chỉ số min(n−1, floor(0,95 × n)), đếm từ 0 theo quy ước của harness. Có 137/137 request thành công, phần tử số 130 cho **171,7 ms**, khớp baseline.json. TPOT p50/p95 là 8,26/8,48 ms. Có thể nối request log với span bằng correlation_id và trace_id để đối chiếu model yêu cầu, model trả lời và số token. [Log](../results/baseline.requests.jsonl) · [Tổng hợp](../results/baseline.json) · [Span](../results/baseline.spans.jsonl)

**A3.** 30 ngày có 43.200 phút, nên 1% budget là **432 phút tương đương** ở tải đều. Với 300 request/phút, budget là **129.600 request lỗi**, tính bằng 43.200 × 300 × 1%. Khi lưu lượng thay đổi, tính budget theo số request thực tế trong cửa sổ. [SLO](slo.json)

## Phần B — Resilience dưới chaos

**B1.** Mỗi ô ghi tỷ lệ thành công, TTFT p95 trên các request 200 (ms) và số lượt gọi provider trên mỗi request đến. Dấu — biểu thị không có request thành công để tính p95.

| Thay đổi lũy tiến | errors | outage | ratelimit |
|---|---:|---:|---:|
| [Starter](../results/before/chaos.json) | 76,81% / 155,9 / 1,000× | 0% / — / 1,000× | 85,19% / 184,4 / 1,000× |
| [Phân loại lỗi tạm thời](../results/stages/classifier/chaos.json) | 76,81% / 154,5 / 1,000× | 0% / — / 1,000× | 85,19% / 179,6 / 1,000× |
| [Thêm backoff và full jitter](../results/stages/backoff/chaos.json) | 76,81% / 155,0 / 1,000× | 0% / — / 1,000× | 85,19% / 180,3 / 1,000× |
| [Tăng lên 2 lượt/model, timeout 700 ms](../results/stages/retry/chaos.json) | 94,20% / 196,8 / 1,232× | 0% / — / 2,000× | 85,19% / 177,6 / 1,000× |
| [Thêm circuit breaker](../results/stages/breaker/chaos.json) | 89,86% / 195,6 / 1,174× | 0% / — / 0,174× | 80,25% / 176,7 / 0,914× |
| [Bật fallback](../results/stages/fallback/chaos.json) | 100% / 164,5 / 1,290× | 100% / 92,1 / 1,174× | 80,25% / 177,2 / 0,963× |
| [Thêm giới hạn tenant và in-flight](../results/chaos.json) | 100% / 165,6 / 1,290× | 100% / 90,9 / 1,174× | 80,25% / 179,9 / 0,963× |

Phân loại lỗi và backoff bắt đầu có tác dụng từ lượt thứ hai. Retry tăng tỷ lệ thành công ở errors nhưng nhân đôi tải vào model sập. Breaker mở sau 3 lần thất bại liên tiếp và sau 2 giây cho một request thăm dò. Probe thành công đóng breaker, probe thất bại mở lại. Kết quả từ các request được nhận trước khi breaker đổi trạng thái không làm thay đổi trạng thái mới. Fallback-small nhận 14,49% request thành công ở errors và 100% ở outage, khôi phục khả dụng với đánh đổi tiềm năng về chất lượng câu trả lời. Gateway chỉ kiểm breaker khi vào từng model, nên vòng retry đã được nhận có thể còn gửi thêm một lượt. [Kết quả cuối](../results/chaos.json)

**B2.** Retry 502, 503 và 504 vì các lỗi upstream này có thể tự hết. 400 và 401 đòi sửa payload hoặc thông tin xác thực, gửi lại chỉ tốn quota và slot. Backoff lấy ngẫu nhiên đều từ 0 tới min(200 ms, 50 ms × 2^(lượt retry−1)), trải các lần gọi lại theo thời gian. Hai lượt mỗi model giới hạn khuếch đại. Timeout socket 700 ms giúp cắt một kết nối treo trước ngưỡng TTFT 800 ms. Tổng TTFT vẫn có thể vượt mục tiêu khi retry hoặc fallback vì harness áp timeout theo từng lần gọi.

**B3.** Provider mock trả 429 với Retry-After ít nhất 1 giây, vượt SLO 800 ms. Policy cuối bỏ retry cùng model cho 429. Hook backoff áp dụng header làm cận dưới nếu nó nằm trong ngân sách 200 ms. Mình thử thêm biến thể bật retry 429 và đợi đủ header, giữ các cấu hình khác.

| Policy | Success | Good | TTFT p95 (ms) | Khuếch đại |
|---|---:|---:|---:|---:|
| [Bản cuối](../results/chaos.json) | 65/81 (80,25%) | 65/81 (80,25%) | 179,9 | 0,963× |
| [Đợi đủ Retry-After](../results/stages/retry-after-final/chaos.json) | 66/81 (81,48%) | 63/81 (77,78%) | 337,4 | 0,975× |

Chờ header thêm một HTTP 200 nhưng giảm hai request tốt và gần gấp đôi p95 TTFT. Request thành công sau khi đã chờ một giây vẫn trượt TTFT. Hai model mock dùng chung quota theo API key, nên fallback cũng cạnh tranh lượng token vừa nạp lại. Mình ưu tiên good rate và giữ retry 429 ngoài đường đồng bộ.

## Phần C — Công bằng giữa tenant và load shedding

**C1.** Với 6 slot và W ≈ 377 ms, capacity danh định khoảng 15,9 request/s. Refill 9 request/s/tenant cao hơn tải shop 5 request/s ở fairness và tải danh định 8 request/s ở baseline/chaos. Burst 14 cho phép các cụm đến ngắn theo Poisson. Bucket refill bằng đồng hồ monotonic và trừ token dưới cùng một lock. Tổng quota của nhiều tenant vẫn vượt capacity, nên ngưỡng 12 in-flight để khoảng 6 request có thể chạy và 6 request có thể chờ, tương đương một vòng decode. Gateway kiểm từ snapshot nên các luồng đến đồng thời có thể vượt ngưỡng thoáng qua. [Baseline](../results/baseline.json) · [Fairness](../results/fairness.json)

**C2.** Mỗi ô ghi số HTTP 200/tổng, số request tốt/tổng và p95 TTFT (ms) trên request thành công.

| Policy | shop | noisy |
|---|---:|---:|
| [Starter](../results/before/fairness.json) | 35/36 · 4/36 (11,11%) · 9.940,4 | 272/305 · 15/305 (4,92%) · 9.870,0 |
| [Bucket, chưa giới hạn in-flight](../results/stages/bucket-only/fairness.json) | 36/36 · 33/36 (91,67%) · 1.463,0 | 103/305 · 94/305 (30,82%) · 1.304,1 |
| [Bucket và giới hạn in-flight](../results/fairness.json) | 34/36 · 34/36 (94,44%) · 359,8 | 97/305 · 97/305 (31,80%) · 459,1 |

Bucket trả 202 mã 429 cho noisy. Với ngưỡng 12, gateway còn trả 503 sớm cho 6 request noisy và 2 request shop. Từ chối 8 request trước khi chúng vào hàng đợi làm p95 của cả hai tenant xuống dưới SLO, đồng thời tăng số request tốt dù có ít HTTP 200 hơn. [Log sau thay đổi](../results/fairness.requests.jsonl)

**C3.** Ba gateway có bucket riêng có thể cấp gộp 27 request/s và burst 42 cho cùng một tenant. Trên production, dùng một khóa Redis theo tenant và Lua để đọc thời gian, refill, kiểm tra, trừ quota nguyên tử rồi đặt TTL. Trừ theo input token và phần output token dự trữ, hoàn phần output chưa dùng khi kết thúc stream. Giữ ngưỡng in-flight cục bộ để bảo vệ mỗi gateway.

## Phần D — Capacity, đầu gối và định luật Little

**D1.** Harness lấy bậc đầu có good_rate dưới 99% làm đầu gối. Starter ở **20 req/s**, bản cuối ở **16 req/s**. Bản cuối chạm ngưỡng sớm do từ chối chủ động nhưng giữ goodput ở tải cao. Tại 28 req/s, goodput cuối là **16,67/16,83 ≈ 99,05%** đỉnh của chính policy. Harness chia số request tốt được phát trong bậc cho 6 giây, kể cả request hoàn tất sau khi cửa sổ phát tải kết thúc.

| Offered (req/s) | Goodput trước | Goodput sau | p95 TTFT trước (ms) | p95 TTFT sau (ms) | Good rate sau |
|---:|---:|---:|---:|---:|---:|
| 4 | 3,50 | 3,50 | 153,3 | 154,0 | 100% |
| 8 | 6,33 | 6,33 | 185,5 | 185,8 | 100% |
| 12 | 11,83 | 11,83 | 393,2 | 396,7 | 100% |
| 16 | 17,50 | 16,83 | 720,8 | 461,9 | 96,19% |
| 20 | 7,67 | 16,33 | 1.392,2 | 521,6 | 84,48% |
| 24 | 9,17 | 16,83 | 2.880,1 | 491,2 | 69,66% |
| 28 | 3,50 | 16,67 | 5.032,6 | 508,3 | 56,50% |

[CSV starter](../results/before/ramp.csv) · [CSV cuối](../results/ramp.csv) · [Đầu gối starter](../results/before/ramp_meta.json) · [Đầu gối cuối](../results/ramp_meta.json)

**D2.** Slot bị giữ tới khi sinh xong 32 token. Dùng TTFT danh định 120 ms của model chính để loại phần chờ trước slot và TPOT trung bình 8,28 ms tính từ log baseline, suy ra W ≈ 120 + 31 × 8,28 = 376,7 ms. Little cho λ ≈ L/W = 6/0,377 ≈ **15,9 req/s**. Goodput đỉnh 16,83 req/s cao hơn ước lượng khoảng 6%, phù hợp với cửa sổ phát tải ngắn, dao động TTFT và cách tính cả request hoàn tất sau cửa sổ. [Log baseline](../results/baseline.requests.jsonl) · [Provider mock](../vlab/provider.py) · [Kết quả ramp](../results/ramp_meta.json)

**D3.** Dùng bậc cuối trước đầu gối đạt 100% good rate là 12 req/s mỗi cặp gateway/provider. Dành 20% headroom cho burst, công suất quy hoạch là 9,6 req/s mỗi cặp. Mục tiêu 60 req/s cần **7 gateway và 7 provider**, tính bằng ceil(60/9,6). Giả định tải chia đều, quota upstream tăng tương ứng, mỗi provider có pool 6 slot riêng và phân bố token cùng tenant giống lab. Ramp đo cả cặp, nên muốn scale gateway và provider độc lập cần benchmark gateway riêng.

## Phần E — Cảnh báo, runbook và postmortem

**E1.** Burn rate bằng tỷ lệ lỗi chia cho budget 1%. Rule chỉ kích hoạt khi cả hai cửa sổ đều vượt ngưỡng. Ở lưu lượng đều, phần budget tiêu là burn rate × số phút của cửa sổ dài / 43.200.

| Rule | Cửa sổ dài / ngắn | Ngưỡng lỗi | Budget ở ngưỡng dài |
|---|---:|---:|---:|
| page-fast | 60 / 5 phút | 14,4% | 14,4 × 60 / 43.200 = 2% |
| page-slow | 360 / 30 phút | 6% | 6 × 360 / 43.200 = 5% |
| ticket-chronic | 4.320 / 360 phút | 1% | 1 × 4.320 / 43.200 = 10% |

Replay page fast_burn sau 34 phút và slow_burn sau 273 phút. Chronic tạo ticket sau 2.200 phút và không page. Blip 3 phút không page. Có 0 page nhiễu. [Rules](alerts.json) · [Replay](../results/alerts.json)

**E2. Runbook page-fast**

1. Nhận page, mở incident và kiểm tra burn hai cửa sổ 5/60 phút, lưu lượng, p95 TTFT và good rate. Tách theo tenant, model và vùng triển khai để khoanh vùng ảnh hưởng.
2. Đọc status, reason, tenant, model, fallback, attempts, ttft_ms, total_ms và input_tokens. Dùng correlation_id nối log với span. Phân biệt provider_429 do quota upstream, tenant_rate_limit do bucket, shed do admission và provider_504 do timeout. Kiểm tra sức khỏe từng model và các thay đổi gần đây.
3. Nếu primary lỗi, xác nhận fallback còn khỏe và đủ slot rồi chuyển tải sang fallback. Giữ retry có giới hạn, giảm số attempt nếu amplification tăng. Nếu upstream thiếu quota hoặc một tenant làm nghẽn, siết burst/refill tenant đó, phân bổ lại quota hoặc tăng công suất theo khả năng upstream. Rollback thay đổi gần nhất khi tín hiệu canary xác nhận bản trước khỏe hơn.
4. Kiểm tra lại burn 5 phút, lỗi và p95 TTFT sau mỗi thay đổi. Escalate sang on-call provider nếu nhiều model cùng lỗi hoặc 429 upstream kéo dài. Escalate incident commander khi nhiều tenant bị ảnh hưởng hoặc burn 5 phút vẫn trên 14,4 sau 10 phút giảm thiểu.
5. Đóng incident khi burn hai cửa sổ dưới ngưỡng, p95 TTFT ≤ 800 ms và availability ≥ 99% trong hai cửa sổ 5 phút liên tiếp. Khôi phục tải dần qua probe/canary, lưu timeline và tạo ticket theo dõi lượng budget đã tiêu. [Log mẫu](../results/chaos-outage.requests.jsonl) · [Span mẫu](../results/chaos-outage.spans.jsonl)

**E3. Postmortem mô phỏng fast_burn**

- **Tác động.** Từ phút 7.800 của replay, lỗi được bơm ở mức 25% trong 60 phút. Sự cố tiêu **4,66%** budget 30 ngày sau khi trừ mức lỗi nền.
- **Timeline.** Phút 7.800 bắt đầu bơm lỗi, phút 7.834 page, phút 7.860 kết thúc bơm lỗi. Replay ghi thời điểm phát hiện và thời điểm kết thúc theo kịch bản mô phỏng.
- **Nguyên nhân.** Replay áp tỷ lệ lỗi từ bên ngoài hệ thống. Giả thuyết diễn tập là primary upstream mất một phần công suất trong giờ tải cao. Có thể kiểm chứng trong sự cố thật bằng log phân theo model, trạng thái upstream và mốc đổi cấu hình.
- **Điều làm tốt và cần cải thiện.** Rule bắt sự cố nhanh và tránh page vì blip. Độ trễ phát hiện 34 phút cho thấy giá trị của tín hiệu chẩn đoán theo model để rút ngắn thời gian khoanh vùng ngay sau page.
- **Hành động.** SRE thêm dashboard burn 5/60 phút theo tenant và model trước lần diễn tập kế tiếp. Nhóm gateway kiểm thử fallback dưới tải đỉnh và ghi TTFT, amplification trước lần phát hành kế tiếp. On-call provider bổ sung mốc giảm thiểu và tiêu chí hồi phục vào kịch bản diễn tập tháng sau. [Dữ liệu sự cố](../results/alerts.json)
