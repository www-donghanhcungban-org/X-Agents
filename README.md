# OCI Auto VPS — v0.4 development preview

## Mở Hunter bằng một nút

[Mở hướng dẫn từng bước, từ cài đặt đến kiểm tra VM](HUONG-DAN-HUNTER.md).

1. **Mở Hunter.** Windows: bấm đúp `Hunter.cmd` (WSL 2, Ubuntu và WSLg). macOS: mở `Hunter.command`. Linux có giao diện: chạy `bash Hunter.command`. Trên Ubuntu, Hunter hỏi trước khi cài các gói còn thiếu. Trên macOS cần Python 3 có Tk và venv, OpenSSL và ssh-keygen.
2. **Kết nối lần đầu.** Với tài khoản Oracle đã kích hoạt, bấm **Mở Oracle Console**. Trong hồ sơ Oracle, chọn **API Keys → Add API Key** và tùy chọn dán khóa công khai. Dùng **Sao chép khóa công khai** trong Hunter để lấy khóa. Sau khi thêm khóa, sao chép **Configuration File Preview** từ Oracle. Trở lại Hunter, bấm **Dán cấu hình → Kết nối**. Nếu đã có hồ sơ OCI, Hunter bỏ qua bước này.
3. **Chạy Hunter.** Kiểm tra vùng, cấu hình VM và hạn mức trên tài khoản, rồi bấm **Chạy Hunter**. Giữ cửa sổ khởi chạy mở để theo dõi. Lần sau chỉ cần mở lại Hunter và duyệt cấu hình. Tác vụ đã gửi hoặc chưa rõ kết quả cần được đối soát trước.

Local Vietnamese dashboard, guided Oracle signup, private profile history, Free Tier and PAYG preparation, A1 provisioning, Docker Compose and optional SMTP/Telegram notifications.

## AI theo thuê bao trên VPS 4 GB

Dashboard chạy trực tiếp trên Linux, một chủ tài khoản. Bỏ qua hai lệnh Docker của Ollama bên dưới nếu chỉ dùng thuê bao. CLI chạy trong Podman rootless, mỗi dịch vụ có một volume riêng lưu phần mềm, phiên đăng nhập và có thể cả lịch sử. Không gắn thư mục dự án, khóa OCI hoặc socket Docker. Dashboard Docker Compose không chạy các CLI này.

Trên VPS, dùng cùng user thường với dashboard. Chỉ cài dịch vụ có quyền sử dụng. Script dùng image Node chính thức và tải trình cài từ nhà cung cấp. Xem ai-sub.sh trước khi chạy. Ví dụ cho Codex:

```bash
sudo apt-get install -y podman uidmap slirp4netns fuse-overlayfs
```

Thứ tự đối số là **tên dịch vụ rồi thao tác**:

```bash
bash ai-sub.sh codex setup
bash ai-sub.sh codex login
printf '%s' 'Chỉ trả lời OK' | bash ai-sub.sh codex ask
```

Thay codex bằng agy hoặc grok cho từng dịch vụ khác. Lệnh ask dùng hạn mức thật. Hoàn tất đăng nhập trên trang chính chủ, không nhập cookie, API key hoặc mã đăng nhập vào dashboard. Codex dùng ChatGPT device auth, Antigravity chọn tài khoản Google cá nhân thay cho dự án thanh toán Cloud, Grok dùng device auth. Kiểm tra quyền CLI, hạn mức và tắt chi tiêu vượt gói tại nhà cung cấp nếu cần. Không có cơ chế tự chuyển nhà cung cấp hay tự dùng API key. Nếu CLI thay đổi, kiểm tra lại lệnh setup và login. Không chia sẻ phiên giữa người dùng.

Sau khi cài các gói Python, Chromium và VNC theo phần tiếp theo, dùng lệnh này **thay cho** lệnh tmux ở đó. Chỉ liệt kê dịch vụ đã thiết lập, không thêm khoảng trắng. Nếu chỉ dùng Codex, đặt AI_SUBS=codex.

```bash
tmux new -s xagents 'source .venv/bin/activate && AI_SUBS=codex,agy,grok LOCAL_AI=0 bash vps-dashboard.sh'
```

Tab Giám sát → Trợ lý AI → chọn dịch vụ và xác nhận từng lần gửi. Chỉ gửi câu hỏi, chỉ dẫn và trạng thái đã lọc. Không nhập dữ liệu nhạy cảm. Claude Code dùng nút sao chép để bạn tự dán vào ứng dụng chính chủ. Ollama vẫn là lựa chọn mặc định, không tự gửi dữ liệu ra ngoài. Nếu LOCAL_AI=0, chọn dịch vụ khác trong danh sách.

Chỉ chạy một yêu cầu cùng lúc. Giới hạn mỗi container hỏi đáp 1 GiB và 110 giây, cần cgroups v2 cho rootless memory limit. CLI cần Internet, có thể lưu nội dung theo chính sách riêng. Giới hạn này chưa phải benchmark. Nếu lỗi, kiểm tra bằng lệnh ask trong terminal, kiểm tra cgroups và đăng nhập lại nếu cần. Dừng dashboard rồi bỏ tên khỏi AI_SUBS để tắt dịch vụ. Đăng xuất hoặc thu hồi quyền tại nhà cung cấp trước khi xóa volume tương ứng, ví dụ `podman volume rm xagents-codex` xóa cả lịch sử và bản cài CLI.

## Chạy cả hai luồng và AI trên một VPS riêng

Dùng máy Linux đã có sẵn, một chủ tài khoản, có Docker và quyền cài gói. Không thể chạy worker trên chính máy chưa được cấp. Đây là cấu hình thử nghiệm cho Ubuntu, chạy dashboard trực tiếp bằng user thường và Ollama trong container CPU. Cần chừa RAM cho Chromium và worker. Chạy từ thư mục repo. Không đưa khóa hay hồ sơ lên Git.

```bash
sudo apt-get update
sudo apt-get install -y python3-venv xvfb xauth x11vnc openbox tmux openssh-client openssl
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt playwright python-dotenv
python -m playwright install --with-deps chromium
docker run -d --name xagents-ai --restart unless-stopped --cpus=1 --memory=4g \
  -e OLLAMA_NO_CLOUD=1 -e OLLAMA_NUM_PARALLEL=1 -p 127.0.0.1:11434:11434 \
  -v xagents-models:/root/.ollama ollama/ollama
docker exec xagents-ai ollama pull qwen3:1.7b
tmux new -s xagents 'source .venv/bin/activate && bash vps-dashboard.sh'
```

Lần đầu hãy đặt mật khẩu VNC riêng và ghi lại token dashboard trong terminal. Tách tmux bằng Ctrl+B rồi D. Trên máy cá nhân mở đường hầm và giữ kết nối khi thao tác.

```bash
ssh -N -L 8080:127.0.0.1:8080 -L 5900:127.0.0.1:5900 user@VPS
```

Mở http://127.0.0.1:8080 và nhập token. Mở VNC Viewer đến 127.0.0.1 cổng 5900 để xem Chromium. Chỉ mở SSH, không công khai 5900, 8080 hoặc 11434. Dùng VPS riêng đáng tin cậy vì người quản trị VPS có thể xem phiên trình duyệt. Dashboard chỉ dành cho một chủ tài khoản. Không chia sẻ token.

1. Tài khoản mới — tab 2 lưu hồ sơ và mở Chromium trên VPS. Trợ lý lấy dữ liệu đã lưu và điền ô thông thường. Tự kiểm tra vùng, email, mật khẩu, CAPTCHA, thẻ, OTP, điều khoản và gửi tại Oracle trong VNC. Đóng Chromium khi xong. Xóa cả hồ sơ và lịch sử nếu không cần. Chờ tài khoản kích hoạt rồi chuyển bước 2.
2. Tài khoản đã có — đặt profile API Key của bạn ở ~/.oci/config trên VPS (đường dẫn key_file tuyệt đối, quyền 0600). Sao chép config.example.json thành data/config.json nếu chưa có. Điền mode, profile và ssh_public_key_file trỏ tới khóa SSH công khai trên VPS. Giữ khóa SSH riêng trên máy cá nhân. Cần subnet công khai có Internet. Tab 4 → Chuẩn bị tài khoản đã có → kiểm tra thông tin trả về và giá trong Console → Xem cấu hình để duyệt và bắt đầu. Khi xác nhận, dashboard duyệt đúng cấu hình đã hiển thị và khởi động worker trong cùng thao tác. Worker tiếp tục tự thử trong giới hạn đã duyệt. Nếu cấu hình thay đổi, kiểm tra và duyệt lại. Thao tác này không xác nhận Oracle đã cấp máy.
3. Tab 5 → Trợ lý AI trên VPS. Hỏi “Worker đã dừng chưa?” hoặc “Tôi cần làm gì khi uncertain?”. Mỗi lần hỏi gửi câu hỏi, trạng thái, số lần thử, lý do tạm dừng được phép và tình trạng worker do dashboard quản lý cho Ollama nội bộ. Không chuyển hồ sơ, log, token hay file cấu hình. AI có thể trả lời sai. Không nhập bí mật vào câu hỏi. AI không điều khiển trình duyệt hay gọi OCI.
4. Đóng SSH không dừng tmux. Sau reboot, chạy lại lệnh tmux, kiểm tra trạng thái và đối soát nếu chưa rõ. Worker cần khởi động lại thủ công. Nếu hết hạn xác minh, kiểm tra lại hạn mức và duyệt lại. Không chạy hai dashboard trên cùng dữ liệu.

### Nếu chỉ cần tài khoản có sẵn và AI trong Docker Compose

Chuẩn bị data, oci và .env như phần Docker bên dưới. Không chạy cùng lúc với cấu hình tmux trên. Docker dashboard không có Chromium. Nếu đang chờ tạo máy, tạm dừng và kiểm tra trạng thái trước khi tạo lại container.

```bash
docker compose -f compose.yaml -f compose.ai.yaml up -d --build dashboard capacity ollama
docker compose -f compose.yaml -f compose.ai.yaml exec ollama ollama pull qwen3:1.7b
```

Ollama ở mạng Compose, không xuất cổng. Cần Internet khi tải image và model. Có thể bỏ compose.ai.yaml để dùng dashboard cơ bản.

## Trợ lý đăng ký trên máy cá nhân

Dùng Linux hoặc macOS có Python, OpenSSL và ssh-keygen. Chạy từ thư mục dự án trên máy có giao diện.

```bash
python -m pip install -r requirements.txt playwright python-dotenv
python -m playwright install chromium
python registration.py --init
# Điền ~/.config/oci-auto-vps/.env.registration một lần
python registration.py --auto
```

Chế độ này hiển thị tối đa ba vùng từ thống kê A1 cục bộ nếu có. Đối chiếu Home Region trước khi gửi vì không đổi được về sau. Trong 45 phút, chương trình theo dõi biểu mẫu và điền ô thông tin thông thường khi trang chuyển bước hoặc danh sách chọn tải xong. Thêm --notify để gửi tên giai đoạn qua SMTP hoặc Telegram đã cấu hình trong môi trường. Bạn thực hiện CAPTCHA, email, mật khẩu, xác minh thanh toán, điều khoản và gửi yêu cầu tại Oracle. Trạng thái trang chỉ là gợi ý. Không lưu cookie, mật khẩu hay thông tin thẻ. Nếu chờ duyệt, sau khi tài khoản hoạt động dùng `python registration.py --setup-vps` để tiếp tục mà không đăng ký lại.

Khi đã kích hoạt, nhập SETUP tại lời nhắc sau khi đóng phiên. Nếu chưa có ~/.oci/config, tải đúng api_public.pem lên phần API Keys trong Console, dán đoạn cấu hình [DEFAULT] vào terminal và kết thúc bằng dòng trống. Khóa API và SSH do công cụ tạo nằm tại ~/.config/oci-auto-vps/keys, không có mật khẩu, quyền 0600. Công cụ kiểm tra fingerprint và không ghi đè profile hoặc khóa cũ. Nếu đã có profile, dùng profile trong config.json hoặc DEFAULT. Khi chưa có config.json, công cụ tạo bản Free Tier có khóa SSH riêng. Với PAYG hãy chuẩn bị config.json và khóa SSH trước theo hướng dẫn dưới đây.

Kiểm tra cấu hình và chi phí, nhập APPLY để bắt đầu chờ. Nhấn Enter để dừng trước khi tạo. Với tác vụ đã có, chạy `python worker.py --apply` để tiếp tục hoặc `python worker.py --reconcile` nếu kết quả chưa rõ.

## Đã có tài khoản OCI

Dùng profile API Key trong ~/.oci/config và khóa SSH công khai. Sao chép config.example.json thành config.json nếu chưa có, điền mode, profile và ssh_public_key_file. Chạy `python worker.py --prepare-existing` hoặc chọn **Chuẩn bị tài khoản đã có**. Cần quyền đọc OSP, Identity, mạng, image và tài nguyên. Công cụ kiểm tra gói và vùng gốc, ghi nhận các bước tài khoản đã xác minh, kiểm tra hạn mức và đặt lại xác nhận chi phí. Chưa có lệnh tạo VPS ở bước này.

Các trường REPLACE dùng compartment gốc, subnet công khai duy nhất và Ubuntu 24.04 ARM mới nhất tương thích. Nếu có nhiều subnet hãy điền subnet_id. AD tự động lấy theo subnet, với subnet cấp vùng sẽ dùng các AD trong vùng gốc. Muốn cố định một AD, điền availability_domain và để fallback_ads trống. Kiểm tra lại cấu hình, đường ra Internet, giá và hạn mức trên Console rồi bật cờ xác nhận được hiển thị. Dùng `python worker.py --apply` để bắt đầu. Nếu đã có state.json, tiếp tục hoặc đối soát tác vụ cũ.

## Vùng tiềm năng

Để khảo sát độc lập, chạy `python capacity.py watch` với profile OCI và config.json, hoặc dùng dịch vụ capacity trong Compose. Xem mục 5 trên dashboard. Quét mọi vùng READY mà tài khoản đã đăng ký dịch vụ. Một lượt dương tính khi có ít nhất một AD báo còn chỗ cho cấu hình đang xem. Xếp theo số lượt dương tính chia tổng số lượt ghi nhận trong 7 ngày, kể cả lượt chưa rõ. Chỉ đề xuất vùng có ít nhất 12 lượt xác định, độ phủ từ 80%, đã có lần còn chỗ và lần đo gần nhất trong 20 phút. Đây là các ngưỡng lọc của X-Agents. Dữ liệu không đo khả năng duyệt tài khoản, không bao gồm vùng chưa đăng ký dịch vụ và không thay đổi vùng tạo máy.

## Hai chế độ / Two modes

Chọn chế độ trong dashboard (mục 2) hoặc `python modes.py select free_tier|payg`; đặt cùng giá trị vào `"mode"` trong config.json. Tiến trình lưu ở `progress.json` (đã nằm trong .gitignore). Worker và nút Bắt đầu chỉ chạy khi mọi bước trước "tạo VPS" đã xong.

| Chế độ | Các bước |
|---|---|
| `free_tier` | Đăng ký → Xác minh → Kiểm tra hạn mức → Tạo VPS 2 OCPU / 12 GB |
| `payg` | Đăng ký → Xác minh → Nâng PAYG → Kiểm tra hạn mức → Tạo VPS |

- **Bước thủ công** (đăng ký, xác minh, nâng PAYG) do chính chủ làm trên Oracle; công cụ chỉ ghi nhận xác nhận (`python modes.py done <bước>` hoặc nút trong dashboard). Phải làm đúng thứ tự.
- **Kiểm tra hạn mức** (`python allowance.py --write-config`, hoặc nút trong dashboard) chỉ đọc: cộng OCPU/RAM A1 và dung lượng boot+block volume đang có trong các compartment truy cập được (home region), so với mức miễn phí. Thành công thì ghi `verified_free_*` và `verified_at_utc` vào config.json; hiệu lực 24 giờ. Đây là ước tính, không thấy hóa đơn: vẫn đối chiếu trong Console. Không bao giờ tự đặt `confirmed_*`.
- **Xác nhận cuối** do bạn tự đặt trong config.json: `confirmed_free_tier: true` (free_tier) hoặc `confirmed_payg_and_zero_cost: true` (payg). Config cũ không có `mode` được coi là `payg`.
- **Giới hạn của X-Agents** là 2 OCPU, 12 GB RAM và 200 GB tổng ổ khởi động và ổ dữ liệu cho cả hai chế độ. Hạn mức hợp đồng có thể khác. Kiểm tra Console trước khi xác nhận. Mỗi lần ghi kết quả kiểm tra hạn mức sẽ đặt lại cờ xác nhận chi phí. Trước mỗi lần gửi yêu cầu tạo máy, chương trình đọc lại tài nguyên hiện có. Phạm vi phụ thuộc quyền IAM và không bao gồm lịch sử tính tiền.
- Máy Always Free nhàn rỗi (7 ngày: CPU p95, mạng và RAM A1 đều dưới 20%) có thể bị Oracle thu hồi. Chưa tìm thấy tài liệu chính thức nói PAYG được miễn trừ; đừng giả định. PAYG cũng không đảm bảo có capacity.
- Nâng PAYG: Console → Billing → Upgrade and Manage Payment; thẻ có thể bị ủy quyền tạm một khoản và mất 1–2 ngày để hoàn tất. Các con số hạn mức có thể thay đổi, hãy đọc lại trang Oracle trước khi chạy.

## Chuẩn bị thẻ / Card readiness

Dashboard (mục 2) có "Kiểm tra loại thẻ" (`GET /api/card?kind=credit|debit|prepaid|virtual|disposable&pin=0|1`); chỉ nhận loại thẻ, không bao giờ nhận số thẻ, CVV hay OTP. Mỗi nhận định được gắn mức nguồn:

- **Oracle docs** ([ký kết Free Tier](https://docs.oracle.com/en-us/iaas/Content/GSG/Tasks/signingup_topic-Sign_Up_for_Free_Oracle_Cloud_Promotion.htm), [Account Upgrades](https://docs.oracle.com/en-us/iaas/Content/Billing/Tasks/changingpaymentmethod.htm)): debit dùng được nếu có logo Visa/Mastercard/... và không yêu cầu PIN; tạm giữ (ủy quyền) 1 USD khi đăng ký và 100 USD khi nâng PAYG, không phải phí; Oracle đảo ngay, ngân hàng quyết định khi nào hoàn tiền khả dụng; một email chỉ tạo một tài khoản.
- **Chưa có trong tài liệu đã đọc:** thẻ ảo, thẻ dùng một lần và thẻ trả trước bị từ chối (chỉ có báo cáo ngoài và hướng dẫn Oracle Learn qua kết quả tìm kiếm). Công cụ khuyên tránh nhưng ghi rõ mức nguồn.
- **Gợi ý thực tế, không phải của Oracle:** số dư khả dụng tối thiểu ≈ 100.000đ (đăng ký) và ≈ 3.000.000đ (nâng PAYG); bật thanh toán quốc tế; kiểm tra hạn mức giao dịch; dùng thẻ vật lý chính chủ, ưu tiên thẻ tín dụng.
- Không có bảng xếp hạng ngân hàng: không tìm thấy nguồn công khai đáng tin cậy về tỷ lệ từ chối theo ngân hàng, nên công cụ không đưa ra. Dự án cũng không thu thập thống kê về ngân hàng/loại thẻ, dữ liệu chỉ ở máy bạn. Trang Oracle FAQ không đọc được (HTTP 403) và Việt Nam không được nhắc trong các trang đã đọc; kiểm tra lại trên trang đăng ký chính thức.

## Xác minh tài khoản và phục hồi
Chạy `python worker.py --account-status` hoặc bấm Kiểm tra Free / PAYG khi Free Tier đã kích hoạt, trước khi nâng cấp. Tác vụ cần quyền đọc OSP Subscription và Home Region. PAYG yêu cầu trạng thái UPGRADED cùng lịch sử chuyển đổi của Oracle hoặc bản ghi Free cục bộ đúng tenancy. Chọn đúng mode và hoàn tất checklist. Cả hai chế độ vẫn giới hạn tạo máy ở 2 OCPU / 12 GB. Dùng `--preflight` để kiểm tra trước và `--reconcile` để đối chiếu trạng thái chưa rõ theo tag. Đối chiếu state.json cũ với Console trước khi chuyển phiên bản, tránh xóa và gửi lại.

## Thống kê dung lượng liên tục / Continuous capacity statistics

`capacity.py` lấy mẫu liên tục, chỉ đọc, bằng compute capacity report của OCI (ảnh chụp dung lượng máy chủ, không tạo tài nguyên tính phí) cho đúng shape A1 trong config.json, ở mọi vùng tenancy đã đăng ký và mọi availability domain. Mẫu ghi vào `capacity.jsonl` (giữ 30 ngày), thống kê theo cửa sổ 7 ngày: tỷ lệ có chỗ, số máy trung bình còn dư, lần cuối có chỗ, giờ UTC tốt nhất; chỉ xếp hạng khi đủ 12 mẫu.

```sh
python capacity.py once --config config.json      # một lượt + in thống kê
python capacity.py watch --interval 300           # liên tục (tối thiểu 300 giây; chỉ một tiến trình mỗi thư mục)
python capacity.py stats                          # chỉ xem thống kê
docker compose up --build -d dashboard capacity   # tự khởi động lại trừ khi chủ động dừng
```
Trên máy OCI được phân quyền riêng cho việc đo, dùng `{"capacity_auth":"instance_principal","ocpus":2,"memory_gb":12}` làm cấu hình riêng cho capacity.py. Chế độ này dùng danh tính máy thay cho khóa cá nhân, không áp dụng cho worker.py. Quyền cần thiết gồm đọc danh sách vùng, miền khả dụng, hạn mức còn lại và tạo báo cáo dung lượng. Mọi tiến trình có thể dùng danh tính máy sẽ có cùng quyền.

Docker Compose bật quét mặc định sau khi cấu hình. Dùng `docker compose stop capacity` để dừng. Chu kỳ nghỉ 300–330 giây sau mỗi lượt, tăng dần khi lỗi toàn bộ. Bảng vùng tự đọc kết quả mỗi phút khi trang mở và có token. Cần quyền đọc Limits (GetResourceAvailability) cho compartment đã chọn, hoặc tenancy khi chưa đặt compartment. Mỗi AD lấy min(số máy còn chỗ, OCPU còn lại / OCPU yêu cầu, RAM còn lại / RAM yêu cầu), làm tròn xuống. Cộng theo vùng. Ưu tiên vùng có AD báo AVAILABLE và đủ hạn mức, xếp số máy ước tính đã biết trước, sau đó xét trần CPU/RAM còn lại. Khi Oracle không trả available_count, số máy thực tế để trống, không lấy trần hạn mức thay thế. Không xếp hạng lượt thiếu dữ liệu hoặc quá 20 phút. Đây là ước tính theo hạn mức dịch vụ, chưa xét ổ đĩa, mạng, giá hay khả năng cấp máy thực tế. Không tự đăng ký vùng, không tự tạo VPS. Dùng thư mục dữ liệu riêng cho mỗi tenancy. Giới hạn (cũng hiện trong kết quả):

- Chỉ đo được vùng tenancy đã đăng ký. Vùng gốc không đổi được sau khi tạo tài khoản và A1 miễn phí chỉ ở vùng gốc, nên `best_for_free_allowance` chỉ xét vùng gốc; vùng khác chỉ hữu ích nếu bạn chấp nhận trả phí (PAYG).
- Không đo được "vùng nào dễ đăng ký" cho tài khoản chưa tồn tại: không có API công khai, và công cụ không tạo tài khoản hay thử đăng ký để dò.
- Là ảnh chụp, không bảo đảm khởi chạy thành công; không thay thế `allowance.py` (hạn mức miễn phí còn lại).
- Cần quyền tạo capacity report (ví dụ `manage compute-capacity-reports` ở cấp tenancy, theo ví dụ trong tài liệu Oracle về PostgreSQL; hãy xác nhận trong IAM). Thiếu quyền sẽ hiện ở mục "Lỗi".

## Đăng nhập một chạm và điền form giúp / One-click login and autofill

- **Đường dẫn đăng nhập:** khi không đặt `DASHBOARD_TOKEN`, `dashboard.py` tạo token ngẫu nhiên và in ra `http://127.0.0.1:8080/#token=...`. Token nằm trong phần `#` nên không nằm trong URL gửi tới máy chủ. Dashboard dùng token trong tiêu đề Authorization khi gọi API; trang tự nhận rồi xóa khỏi thanh địa chỉ (chỉ giữ trong tab hiện tại). Không cần dán token.
- **Tab "Thông tin":** nhập hồ sơ một lần, bấm "Lưu hồ sơ" rồi "Mở trình duyệt & điền giúp"; Chromium mở trang đăng ký chính thức của Oracle và `registration.py --auto-fill` điền các ô văn bản thông thường. Chính chủ tự nhập mật khẩu, thẻ, OTP, CAPTCHA, chấp thuận điều khoản và bấm gửi. Trợ lý không bấm gửi, không động vào ô thanh toán, và dừng nếu rời trang Oracle. Chỉ dùng được khi dashboard chạy trên máy có màn hình (không Docker); cần `pip install playwright python-dotenv && python -m playwright install chromium`. Chưa thử trên trang đăng ký Oracle thật.
- **Lưu trữ và xóa:** hồ sơ đang dùng (`.env.registration`) và lịch sử (`registration-history.json`, tối đa 10 lần lưu gần nhất, nội dung giống hệt nhau chỉ giữ một mục) nằm trong `~/.config/oci-auto-vps/` với quyền 0600 (thư mục 0700), chỉ trên máy bạn. Mỗi mục lịch sử có nút "Điền lại", "Đăng nhập Oracle" và "Xóa". Đăng nhập mở tab Console chính thức với tên tài khoản đã lưu nếu dùng được, hoặc mở trang Console chung nếu thiếu tên. Xác thực vẫn trên Oracle; không lưu mật khẩu, OTP hay cookie. Liên kết không đổi vùng gốc. có nút "Xóa toàn bộ lịch sử" và "Xóa hồ sơ đang dùng". Lịch sử không giữ xác nhận chủ tài khoản. Hồ sơ đang dùng lưu xác nhận để chạy trợ lý. Khi điền lại từ lịch sử, cần xác nhận trước khi lưu. Hồ sơ chứa thông tin cá nhân thật: dùng máy riêng của bạn, không đồng bộ thư mục đó lên đám mây.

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
Verify the current account plan, pricing, tenancy-wide remaining free CPU/RAM/storage and network/image eligibility in Console. Enter remaining verified allowances and timezone-aware verified_at_utc (UTC ISO 8601); confirmation expires after 24h. Local guard is not a billing guarantee. Default dry-run and zero allowance fail closed. A single host and directory only. Do not reset uncertain/submitted/stopped state blindly: inspect OCI first. Stop during submission can leave uncertain state. Notifications distinguish launch accepted and Running with public IP. Neither verifies SSH. No live cloud testing, automatic billing check, automatic ZIP lookup, or automatic signup yet.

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

The private configuration is created with mode 0600. Fill the true owner information, confirm eligibility, and supply a verified five-digit postal code or a locally verified official CSV (columns ward,city,postal_code,source). The assistant opens a fresh non-persistent Chromium context and fills recognized empty non-payment fields on the official signup origin when you press Enter. Review the country and permanent home region before submitting. No automatic account submission, payment autofill implementation, email verification, or PAYG upgrade. Complete those steps in the official interface; browser-native payment autofill may be used if available. Never store PAN, CVV, OTP or passwords in dotenv or Git. Closing the assistant discards browser cookies and storage. Existing profiles and private configuration files remain untouched. The form selectors have not been tested on live Oracle pages; custom widgets and changed labels require manual handling. No retries of account creation.

Trình quét thu thập riêng hai cấu hình A1 2/12 và 4/24. Dashboard chọn từng cấu hình. Chỗ trống không chứng minh cấu hình 4/24 được miễn phí. Dashboard đọc dữ liệu từ thư mục dữ liệu cấu hình trên máy dashboard, cần chia sẻ thư mục này để xem dữ liệu từ máy quét khác.

## Waiting for A1 capacity

After the checklist and the read-only preflight, start the worker with `python worker.py --apply` or the dashboard. The example uses fast_wait=true, retry_seconds=120 and max_attempts=680. A fresh job tries immediately via the Python SDK without waiting for the dashboard sampler. Use an OCI API signing key in the local profile (~/.oci/config), never browser cookies or keys in Git. Keep the worker host awake. After an explicit out-of-host-capacity response it waits 120–130 seconds plus API time. HTTP 429 backs off exponentially and honors longer numeric Retry-After values. No parallel launches. Existing configs without fast_wait retain exponential backoff and the five-minute minimum.

For a regional subnet, optionally set `"fallback_ads": ["exact-second-AD-name"]` using discovery.py output. Only list other home-region ADs. All must pass preflight. Capacity rejection rotates to the next AD at the scheduled retry. Throttling stays on the same AD. One stable job tag links distinct per-AD retry tokens. Keep this list unchanged for recovery. An ambiguous response blocks further launches. The saved state includes the next attempt time and a sanitized reason. A restart honors that time; the worker does not start automatically after a container restart. The maximum attempt count remains configurable (up to 100 normally or 720 in fast mode, subject to the 24-hour checks).

The dashboard's **Tạm dừng** stops the process, not an OCI request already sent. Resume with **Bắt đầu** after the process exits. If interrupted during submission, the state is `uncertain`: use **Đối soát OCI** or `python worker.py --reconcile`. Only a single instance with the job's exact tag is adopted; an absent or ambiguous match requires manual OCI Console investigation. Do not delete state or create a fresh job until the earlier submission is resolved.

Checks and retry tokens expire after 24 hours. The worker pauses when checks expire, and an expired token cannot safely be renewed automatically. Pause the worker and rerun the allowance check from the dashboard (or `python allowance.py --write-config`) to refresh a completed checklist before restarting. If the token itself has expired, inspect the earlier request and instance history in OCI before starting any new job. No automatic token rotation, or guarantee of eventual capacity is provided. The lock covers one host and data directory only; do not run independent copies against the same tenancy. The capacity dashboard is informational and does not reserve capacity or trigger launches. Confirm pricing and all resources in OCI; the allowance scan is an estimate and cannot prove zero cost.

## Kiểm thử trước khi merge

Chạy từ thư mục gốc trên Linux hoặc macOS với Python 3.12, OpenSSL và ssh-keygen.

```sh
python -m pip install -r requirements.txt python-dotenv coverage
python -m coverage run -m unittest discover -v
python -m coverage report
```

Ngưỡng là 100% dòng lệnh Python của ứng dụng, gồm CLI và dashboard phía máy chủ. Các tệp test_*.py nằm ngoài mẫu số. Kiểm thử dùng dữ liệu giả và thư mục tạm. Kiểm thử Chromium riêng dùng `TEST_CHROMIUM=1 python -m unittest -v test_private_session` sau khi cài Playwright và Chromium. Chỉ số trên không đo nhánh điều kiện, JavaScript hoặc giao dịch OCI thật.
