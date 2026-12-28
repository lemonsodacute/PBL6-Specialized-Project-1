# Chạy ProctoOwl qua Cloudflare Quick Tunnel trên Windows

Bản chạy này dùng cùng cơ sở dữ liệu với máy chủ cục bộ. Người được cấp mã vẫn phải đăng nhập. Thao tác của họ có hiệu lực trên dữ liệu thật. Mã truy cập và địa chỉ đường hầm thay đổi khi khởi động lại. Chỉ chia sẻ mã qua kênh riêng.

## Chuẩn bị

1. Cài các phụ thuộc của web bằng `npm ci`. Chuẩn bị API và dịch vụ AI theo hướng dẫn trong dự án. Trình khởi động dùng `backend/.venv`, `backend/.venv-proctor`, khóa dịch vụ AI và các mô hình trên máy chủ.
2. Kiểm tra PostgreSQL cục bộ với cơ sở dữ liệu `pbl6` trên cổng 5432. Cơ sở dữ liệu phải ở phiên bản di trú mới nhất: chạy `alembic upgrade head` trong `backend` sau mỗi lần cập nhật mã. Trình khởi động tự so phiên bản với mã nguồn và dừng nếu chưa khớp. Cấu hình riêng nằm ở `backend/.env`. Nếu PostgreSQL đã dừng, trình khởi động có thể mở lại vùng chứa Docker `pbl6-postgres` đã thiết lập.
3. Để thiết lập LiveKit tự lưu trữ, chạy `./scripts/start-classroom-sfu.ps1 -ConfigureOnly` từ PowerShell ở thư mục gốc. Dùng khóa riêng và địa chỉ nội bộ trên cổng 7880. Trình khởi động sẽ cấp địa chỉ WebSocket bảo mật theo tên miền hiện hành. Để trống các cổng 7880, 7881 và 7882 trước khi chạy.
4. Cài `cloudflared.exe` trong PATH hoặc đặt tệp này cạnh `start.cmd`. Không đưa tệp thực thi, khóa, mã phiên, dữ liệu sinh trắc học hoặc nhật ký lên GitHub.

## Khởi động

Chạy `infra/tunnel/build.cmd` sau mỗi lần cập nhật mã web. Lệnh đặt `NEXT_PUBLIC_OWL_SAME_ORIGIN=1` để trình duyệt gửi yêu cầu tới chính tên miền vừa mở. Bản phát triển thông thường tiếp tục đọc `NEXT_PUBLIC_API_URL`.

Chạy `infra/tunnel/start.cmd`. Mở `TRUY-CAP-LOCAL.txt` trong cùng thư mục để lấy đường dẫn và mã. Không chạy đồng thời với một bản đường hầm khác trên cùng các cổng 18987–18990. Dùng `infra/tunnel/stop.cmd` để dừng khi không còn thí sinh hoặc lớp học đang hoạt động.

## Phòng học

Cloudflare chuyển tiếp giao diện, API và tín hiệu kết nối của LiveKit. Máy học viên nhận hình và tiếng qua WebRTC. Cần kiểm tra từ một mạng khác trước khi mở lớp thật. Tùy cấu hình mạng, máy chủ có thể cần đường truyền trực tiếp UDP 7882, TCP 7881 hoặc dịch vụ TURN. Xem [cấu hình mạng của LiveKit](https://docs.livekit.io/transport/self-hosting/ports-firewall/).
