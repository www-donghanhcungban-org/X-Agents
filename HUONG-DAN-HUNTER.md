# Hướng dẫn Hunter

[Mở Oracle Console](https://cloud.oracle.com/) · [Cách thêm khóa API theo hướng dẫn của Oracle](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/apisigningkey.htm)

### Mở Hunter

- **Windows:** bấm đúp `Hunter.cmd`. Nếu máy chưa có Ubuntu trên WSL 2, làm theo [hướng dẫn cài WSL của Microsoft](https://learn.microsoft.com/windows/wsl/install), hoàn tất khởi tạo Ubuntu rồi mở lại tệp.
- **macOS:** mở `Hunter.command`. **Linux có giao diện:** chạy `bash Hunter.command` trong thư mục repo.
- Nếu Ubuntu hỏi cài các thư viện còn thiếu, nhập **y** rồi nhấn **Enter** để đồng ý. Hunter chuẩn bị môi trường Python trước khi hiển thị cửa sổ kết nối.

<a id="ket-noi"></a>
### Kết nối tài khoản lần đầu

1. Bấm **Mở Oracle Console** và đăng nhập tài khoản đã kích hoạt. Vào hồ sơ người dùng, tìm **API Keys**, bấm **Add API Key**.
2. Trong Hunter, bấm **Sao chép khóa công khai**. Trở lại Oracle, chọn **Paste a public key**, dán rồi bấm **Add**. Nếu chọn tải tệp, dùng tệp khóa công khai có đường dẫn hiển thị trong Hunter.
3. Oracle hiển thị **Configuration File Preview**. Sao chép toàn bộ phần bắt đầu bằng `[DEFAULT]`, quay lại Hunter và bấm **Dán cấu hình → Kết nối**. Nếu Hunter báo chưa khớp, mở bản xem trước của đúng khóa, đối chiếu fingerprint hiển thị và dán lại.
4. Hunter lưu hồ sơ OCI trên máy. Lần sau mở Hunter, công cụ dùng lại hồ sơ để kiểm tra tài khoản. Giữ khóa riêng trên máy của bạn.

<a id="chay-hunter"></a>
### Duyệt và chạy

Đọc cấu hình Hunter hiển thị: gói tài khoản, OCPU, RAM, đĩa và miền khả dụng. Bấm **Mở Oracle Console** để kiểm tra hạn mức còn lại và chi phí của tài khoản. Bấm **Chạy Hunter** khi đồng ý cho phép tạo VM theo cấu hình đó, hoặc **Để sau** để thoát. Giữ cửa sổ khởi chạy mở để theo dõi thông báo.

<a id="kiem-tra"></a>
### Kiểm tra kết quả hoặc lỗi

- **Đã gửi yêu cầu (`submitted`):** bấm **Mở Oracle Console**, chọn đúng vùng, vào **Compute → Instances** và chọn đúng compartment. Kiểm tra tên máy và trạng thái **Running**.
- **Chưa rõ kết quả (`uncertain`) hoặc đã dừng (`stopped`):** kiểm tra danh sách Instances trước khi chạy tiếp. Giữ nguyên `state.json` để Hunter có thể đối soát tác vụ.
- **Lỗi quyền hoặc cấu hình:** đọc thông báo ở cửa sổ khởi chạy. Kiểm tra khóa API thuộc đúng người dùng, có đúng fingerprint và có quyền truy cập tài nguyên đích. Sau khi sửa, bấm **Đóng** rồi mở lại Hunter.
