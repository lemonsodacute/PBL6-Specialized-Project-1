# Hỏi đáp theo tài liệu và tra cứu nguồn

## Dùng trong khung chat

1. Sinh viên hoặc giảng viên mở khung chat, chọn **Hỏi tài liệu** rồi chọn một tệp PDF hoặc DOCX tối đa 10 MB. PDF hỗ trợ tối đa 200 trang. Nếu đang trò chuyện với quản trị viên, hãy kết thúc phiên đó trước khi mở một phiên trợ lý mới.
2. Chọn khoảng trang PDF hoặc mục Word nếu cần. Hỏi một câu cụ thể, chẳng hạn “Điều kiện nộp bài ở trang 4 là gì?”. Mỗi câu được tìm kiếm độc lập trong tệp đang chọn.
3. Bấm vào đoạn trích để xem ngữ cảnh. **Mở PDF ở trang…** dùng bản PDF đã chọn trên máy. Số trang được tính từ trang đầu của tệp, gồm cả bìa. Trình đọc PDF có thể bỏ qua yêu cầu mở trang. Khi đó, nhập số trang hiển thị trong trích dẫn vào trình đọc.
4. Với DOCX, hệ thống dùng tiêu đề và số thứ tự đoạn văn bản do bộ đọc tách ra. Muốn dẫn trang cố định, hãy dùng bản PDF. Với bản quét, đối chiếu lại chữ và số mà OCR nhận dạng.
5. **Dừng** ngắt chờ phản hồi trên trình duyệt. Yêu cầu đã đến dịch vụ AI có thể vẫn được xử lý. **Gỡ tệp** xóa nội dung hỏi đáp tài liệu khỏi khung chat và yêu cầu máy chủ xóa phiên tạm.

### Cách hiểu kết quả

Máy chủ tìm tối đa tám đoạn phù hợp trong phạm vi được chọn. Với yêu cầu tóm tắt chung, hệ thống lấy mẫu trải đều. Một bản tóm tắt có thể bỏ sót ý trong tài liệu dài. Chọn phạm vi nhỏ hơn khi cần rà soát từng phần.

Mỗi ý AI đưa ra phải kèm một trích đoạn khớp với phần văn bản đã đọc, sau khi chuẩn hóa khoảng trắng và ẩn một số thông tin nhạy cảm. Máy chủ lấy trang từ đoạn nguồn. Việc khớp đoạn trích không bảo đảm AI diễn giải đúng. Khi thiếu căn cứ, khung chat thông báo để người dùng thử lại. Khi chưa cấu hình AI, hệ thống chỉ hiển thị các đoạn tìm được.

Văn bản trích xuất nằm trong phiên riêng có thời hạn hai giờ, tách khỏi lịch sử trò chuyện hỗ trợ và ngân hàng đề. Câu hỏi và các đoạn liên quan có thể được gửi tới nhà cung cấp AI đã cấu hình. Tránh tải lên tài liệu mật. Không thể dùng tính năng khi sinh viên đang làm bài thi.

## Dùng trong ngân hàng câu hỏi

- Vào **Tạo từ tài liệu**, chọn trang hoặc mục trước khi nhập hay tạo câu. Kiểm tra số phần nguồn đã dùng so với số phần đủ điều kiện.
- Với câu AI bị cảnh báo, mở đoạn trích và hình liên quan. Sửa hoặc xác nhận riêng từng câu. Khi chỉnh sửa, hãy duyệt lại. Câu trùng cần được sửa hoặc bỏ chọn.
- Khi nhập, hệ thống lưu tên tệp, mã đối chiếu và vị trí nguồn. Giảng viên có thể chọn lưu thêm tối đa 600 ký tự trích dẫn mỗi câu.
- Dùng **Tra cứu nguồn** trong ngân hàng để tìm lại câu đã nhập. Có thể chọn lại PDF gốc. Trình duyệt so khớp mã SHA-256 ngay trên máy trước khi tạo liên kết mở trang. Câu đã nhập trước khi bổ sung tính năng có thể chưa có dữ liệu nguồn.

## Chuẩn bị cơ sở dữ liệu khi triển khai sau này

Phiên bản này thêm cột JSON cho phép giá trị rỗng `questions.source_record`. Với cơ sở dữ liệu hiện có, cần áp dụng bản di trú `0031_question_sources` sau `0030_classroom_chat` trước khi dùng mã mới. Chỉ chạy `alembic upgrade head` từ thư mục `backend` khi đã chọn đúng cơ sở dữ liệu và được phép triển khai. Không suy đoán nguồn cho câu hỏi cũ.

## Kiểm thử cục bộ

- Từ thư mục gốc chạy `node --test tests/document-chat.test.cjs` để kiểm tra chọn câu, dừng và khôi phục chat, phạm vi trang và liên kết trích dẫn.
- Trong môi trường kiểm thử biệt lập ở `backend` chạy `python -m unittest tests.test_study_documents`. Bộ thử dùng SQLite, tài liệu mẫu và phản hồi AI mô phỏng. Tình huống kiểm tra di trú chạy trên bảng tạm trong bộ nhớ.
