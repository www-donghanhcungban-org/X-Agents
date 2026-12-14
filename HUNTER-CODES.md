# Công thức mã Hunter

Ai cũng có thể clone X-Agents và chạy một bản riêng bằng hồ sơ OCI của mình. Mỗi bản tự triển khai dùng token dashboard riêng, không cần xin mã Hunter. Xem [hướng dẫn cho tài khoản OCI có sẵn](README.md#đã-có-tài-khoản-oci) để cấu hình quyền truy cập, khảo sát dung lượng và duyệt cấu hình trước khi tạo VM.

Ghép liền ba phần theo thứ tự: **số tuần trong tháng + tên tài khoản + số tuần ISO trong năm**. Giữ nguyên dấu gạch nối trong tên tài khoản. Viết số tuần bằng số thập phân, không thêm số 0 ở đầu hay chuỗi ngẫu nhiên.

- Lấy ngày cấp mã theo giờ Việt Nam.
- Tuần trong tháng: ngày 1–7 là tuần 1, 8–14 là tuần 2, 15–21 là tuần 3, 22–28 là tuần 4, 29–31 là tuần 5.
- Tuần trong năm dùng lịch ISO: tuần bắt đầu vào thứ Hai, tuần 1 là tuần chứa ngày 4 tháng 1.
- Nếu dùng mã Hunter để đặt tên, có thể đánh số tiếp sau `hunter-05`, ví dụ `hunter-06`.

Ví dụ ngày **14/12/2026** thuộc tuần **2** trong tháng và tuần **51** theo ISO. Mã của `hunter-01` là `2hunter-0151`.

Đây là quy ước đặt mã có thể tính lại. Việc ghi công thức không cấp tài khoản hay thay đổi xác thực. Mã này dùng để nhận diện tài khoản sau khi xác thực và không phải bí mật đăng nhập trên Internet.
