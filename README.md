# OCI Auto VPS — v0.4 development preview
Local Vietnamese dashboard, assisted Oracle signup, PAYG checklist, CLI provisioning, Docker Compose and optional SMTP/Telegram notification. No automatic Oracle account submission, verification bypass or mass account creation. Official signup is completed by the account owner. Signup form values stay in the browser; ZIP must be verified by the user. No real personal information in this public repository.

## Hai chế độ / Two modes

Chọn chế độ trong dashboard (mục 2) hoặc `python modes.py select free_tier|payg`; đặt cùng giá trị vào `"mode"` trong config.json. Tiến trình lưu ở `progress.json` (đã nằm trong .gitignore). Worker và nút Bắt đầu chỉ chạy khi mọi bước trước "tạo VPS" đã xong.

| Chế độ | Các bước |
|---|---|
| `free_tier` | Đăng ký → Xác minh → Kiểm tra hạn mức → Tạo VPS 2 OCPU / 12 GB |
| `payg` | Đăng ký → Xác minh → Nâng PAYG → Kiểm tra hạn mức → Tạo VPS |

- **Bước thủ công** (đăng ký, xác minh, nâng PAYG) do chính chủ làm trên Oracle; công cụ chỉ ghi nhận xác nhận (`python modes.py done <bước>` hoặc nút trong dashboard). Phải làm đúng thứ tự.
- **Kiểm tra hạn mức** (`python allowance.py --write-config`, hoặc nút trong dashboard) chỉ đọc: cộng OCPU/RAM A1 và dung lượng boot+block volume đang có trong các compartment truy cập được (home region), so với mức miễn phí. Thành công thì ghi `verified_free_*` và `verified_at_utc` vào config.json; hiệu lực 24 giờ. Đây là ước tính, không thấy hóa đơn: vẫn đối chiếu trong Console. Không bao giờ tự đặt `confirmed_*`.
- **Xác nhận cuối** do bạn tự đặt trong config.json: `confirmed_free_tier: true` (free_tier) hoặc `confirmed_payg_and_zero_cost: true` (payg). Config cũ không có `mode` được coi là `payg`.
- **Mức miễn phí giống nhau ở cả hai chế độ.** Theo trang [Always Free Resources](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm) của Oracle, mọi tenancy nhận 1.500 giờ OCPU + 9.000 giờ GB mỗi tháng cho `VM.Standard.A1.Flex` (= 2 OCPU / 12 GB chạy cả tháng) và tổng 200 GB boot + block volume. Nâng PAYG không làm tăng mức này, phần vượt bị tính phí, nên cả hai chế độ chặn ở 2 OCPU / 12 GB / 200 GB.
- Máy Always Free nhàn rỗi (7 ngày: CPU p95, mạng và RAM A1 đều dưới 20%) có thể bị Oracle thu hồi. Chưa tìm thấy tài liệu chính thức nói PAYG được miễn trừ; đừng giả định. PAYG cũng không đảm bảo có capacity.
- Nâng PAYG: Console → Billing → Upgrade and Manage Payment; thẻ có thể bị ủy quyền tạm một khoản và mất 1–2 ngày để hoàn tất. Các con số hạn mức có thể thay đổi, hãy đọc lại trang Oracle trước khi chạy.

## Chuẩn bị thẻ / Card readiness

Dashboard (mục 2) có "Kiểm tra loại thẻ" (`GET /api/card?kind=credit|debit|prepaid|virtual|disposable&pin=0|1`); chỉ nhận loại thẻ, không bao giờ nhận số thẻ, CVV hay OTP. Mỗi nhận định được gắn mức nguồn:

- **Oracle docs** ([ký kết Free Tier](https://docs.oracle.com/en-us/iaas/Content/GSG/Tasks/signingup_topic-Sign_Up_for_Free_Oracle_Cloud_Promotion.htm), [Account Upgrades](https://docs.oracle.com/en-us/iaas/Content/Billing/Tasks/changingpaymentmethod.htm)): debit dùng được nếu có logo Visa/Mastercard/... và không yêu cầu PIN; tạm giữ (ủy quyền) 1 USD khi đăng ký và 100 USD khi nâng PAYG, không phải phí; Oracle đảo ngay, ngân hàng quyết định khi nào hoàn tiền khả dụng; một email chỉ tạo một tài khoản.
- **Chưa có trong tài liệu đã đọc:** thẻ ảo, thẻ dùng một lần và thẻ trả trước bị từ chối (chỉ có báo cáo ngoài và hướng dẫn Oracle Learn qua kết quả tìm kiếm). Công cụ khuyên tránh nhưng ghi rõ mức nguồn.
- **Gợi ý thực tế, không phải của Oracle:** số dư khả dụng tối thiểu ≈ 100.000đ (đăng ký) và ≈ 3.000.000đ (nâng PAYG); bật thanh toán quốc tế; kiểm tra hạn mức giao dịch; dùng thẻ vật lý chính chủ, ưu tiên thẻ tín dụng.
- Không có bảng xếp hạng ngân hàng: không tìm thấy nguồn công khai đáng tin cậy về tỷ lệ từ chối theo ngân hàng, nên công cụ không đưa ra. Dự án cũng không thu thập thống kê về ngân hàng/loại thẻ, dữ liệu chỉ ở máy bạn. Trang Oracle FAQ không đọc được (HTTP 403) và Việt Nam không được nhắc trong các trang đã đọc; kiểm tra lại trên trang đăng ký chính thức.

## Thống kê dung lượng liên tục / Continuous capacity statistics

`capacity.py` lấy mẫu liên tục, chỉ đọc, bằng compute capacity report của OCI (ảnh chụp dung lượng máy chủ, không tạo tài nguyên tính phí) cho đúng shape A1 trong config.json, ở mọi vùng tenancy đã đăng ký và mọi availability domain. Mẫu ghi vào `capacity.jsonl` (giữ 30 ngày), thống kê theo cửa sổ 7 ngày: tỷ lệ có chỗ, số máy trung bình còn dư, lần cuối có chỗ, giờ UTC tốt nhất; chỉ xếp hạng khi đủ 12 mẫu.

```sh
python capacity.py once --config config.json      # một lượt + in thống kê
python capacity.py watch --interval 900           # liên tục (tối thiểu 300 giây; chỉ một tiến trình mỗi thư mục)
python capacity.py stats                          # chỉ xem thống kê
docker compose --profile monitor up -d capacity   # chạy liên tục trong Docker (tùy chọn, không tự bật)
```
Dashboard mục 5 hiển thị kết quả. Giới hạn (cũng hiện trong kết quả):

- Chỉ đo được vùng tenancy đã đăng ký. Vùng gốc không đổi được sau khi tạo tài khoản và A1 miễn phí chỉ ở vùng gốc, nên `best_for_free_allowance` chỉ xét vùng gốc; vùng khác chỉ hữu ích nếu bạn chấp nhận trả phí (PAYG).
- Không đo được "vùng nào dễ đăng ký" cho tài khoản chưa tồn tại: không có API công khai, và công cụ không tạo tài khoản hay thử đăng ký để dò.
- Là ảnh chụp, không bảo đảm khởi chạy thành công; không thay thế `allowance.py` (hạn mức miễn phí còn lại).
- Cần quyền tạo capacity report (ví dụ `manage compute-capacity-reports` ở cấp tenancy, theo ví dụ trong tài liệu Oracle về PostgreSQL; hãy xác nhận trong IAM). Thiếu quyền sẽ hiện ở mục "Lỗi".

## Đăng nhập một chạm và điền form giúp / One-click login and autofill

- **Đường dẫn đăng nhập:** khi không đặt `DASHBOARD_TOKEN`, `dashboard.py` tạo token ngẫu nhiên và in ra `http://127.0.0.1:8080/#token=...`. Token nằm trong phần `#` nên không bao giờ gửi tới server; trang tự nhận rồi xóa khỏi thanh địa chỉ (chỉ giữ trong tab hiện tại). Không cần dán token.
- **Tab "Thông tin":** nhập hồ sơ một lần, bấm "Lưu hồ sơ" rồi "Mở trình duyệt & điền giúp"; Chromium mở trang đăng ký chính thức của Oracle và `registration.py --auto-fill` điền các ô văn bản thông thường. Chính chủ tự nhập mật khẩu, thẻ, OTP, CAPTCHA, chấp thuận điều khoản và bấm gửi. Trợ lý không bấm gửi, không động vào ô thanh toán, và dừng nếu rời trang Oracle. Chỉ dùng được khi dashboard chạy trên máy có màn hình (không Docker); cần `pip install playwright python-dotenv && python -m playwright install chromium`. Chưa thử trên trang đăng ký Oracle thật.
- **Lưu trữ và xóa:** hồ sơ đang dùng (`.env.registration`) và lịch sử (`registration-history.json`, tối đa 10 lần lưu gần nhất, nội dung giống hệt nhau chỉ giữ một mục) nằm trong `~/.config/oci-auto-vps/` với quyền 0600 (thư mục 0700), chỉ trên máy bạn. Mỗi mục lịch sử có nút "Điền lại" và "Xóa"; có nút "Xóa toàn bộ lịch sử" và "Xóa hồ sơ đang dùng". Xác nhận "tôi là chủ tài khoản" không được lưu và phải tick lại mỗi lần. Hồ sơ chứa thông tin cá nhân thật: dùng máy riêng của bạn, không đồng bộ thư mục đó lên đám mây.

## Docker (Linux)
Create data and oci directories, copy config.example.json to data/config.json, copy .env.example to .env and set a strong unique DASHBOARD_TOKEN (openssl rand -hex 32). Place the authorized OCI config and API key in oci/; set key_file in that config to /home/app/.oci/your-key.pem and place the SSH public key in data/ with ssh_public_key_file set to /data/your-key.pub. Grant UID 10001 only the access it needs; never publish those files.
Run docker compose up --build -d and open http://127.0.0.1:8080. For remote access use SSH port forwarding, not a public dashboard port. Start/Stop requires token. No unattended auto-start after a container restart; inspect state first.

## CLI
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
python worker.py
python worker.py --apply

## Safety
Verify actual current PAYG, pricing, tenancy-wide remaining free CPU/RAM/storage and network/image eligibility in Console. Enter remaining verified allowances and timezone-aware verified_at_utc (UTC ISO 8601); confirmation expires after 24h. Local guard is not a billing guarantee. Default dry-run and zero allowance fail closed. A single host and directory only. Do not reset uncertain/submitted/stopped state blindly: inspect OCI first. Stop during submission can leave uncertain state. Notifications distinguish launch accepted and Running with public IP. Neither verifies SSH. No live cloud testing, automatic billing check, automatic ZIP lookup, or automatic signup yet.

## Read-only discovery and monitoring
```sh
python discovery.py --profile DEFAULT --compartment <compartment-ocid>
python monitor.py
```
Use discovered IDs in config.json; verify image, subnet, region and price before applying. On Docker use docker compose exec dashboard python /app/discovery.py (or monitor.py with --config /data/config.json --state /data/state.json). Discovery only lists existing resources. Monitoring never creates resources. The worker observes Running plus public IP for up to ten minutes after accepted launch, then exits; later status checks are read-only.

## Registration
The local dashboard prepares a single owner's genuine signup data; submit on Oracle's official website and complete the bank, identity, terms and PAYG checks yourself. Do not commit registration data or credentials. No automatic postal lookup or remote browser control is included yet.

## Local signup assistant (registration.py)

Run on a desktop with a visible browser, not in the headless Docker service:

```bash
python -m pip install playwright python-dotenv
python -m playwright install chromium
python registration.py --self-test
python registration.py --init
# edit ~/.config/oci-auto-vps/.env.registration locally
python registration.py --check
python registration.py
```

The private configuration is created with mode 0600. Fill the true owner information, confirm eligibility, and supply a verified five-digit postal code or a locally verified official CSV (columns ward,city,postal_code,source). The assistant opens a dedicated Chromium profile and fills recognized empty non-payment fields on the official signup origin when you press Enter. Review the country and permanent home region before submitting. No automatic account submission, payment autofill implementation, email verification, or PAYG upgrade. Complete those steps in the official interface; browser-native payment autofill may be used if available. Never store PAN, CVV, OTP or passwords in dotenv or Git. The profile is outside the repository and must remain private. The form selectors have not been tested on live Oracle pages; custom widgets and changed labels require manual handling. No retries of account creation.
