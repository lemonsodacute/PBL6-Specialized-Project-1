# Ảnh bằng chứng và khóa/mở lại bài — 26/11/2026

## Cơ chế theo yêu cầu

**Cài đặt đề thi → Ngưỡng tự động khóa bài** tính cả cảnh báo AI và vi phạm trình duyệt ngay khi ghi nhận. Để trống là tắt. Giữ tương thích giá trị cũ: 0 hoặc 1 khóa từ cảnh báo đầu tiên. Không tự đặt một con số chung cho mọi đề.

Ví dụ ngưỡng 3: hai lần cảnh báo AI và một vi phạm trình duyệt làm bài chuyển sang `terminated` ngay trong transaction ghi nhận. Student không thể lưu đáp án hoặc nộp thêm. Khóa theo chính sách không tự đổi điểm hay kết luận gian lận.

Giáo viên vào **Giám sát → Xem** để xem ảnh, thời điểm, vùng vật thể, số lần và lịch sử. Mở chi tiết chỉ đánh dấu `REVIEWED`. **Bỏ qua** (`DISMISSED`) loại các lần trong sự kiện đó khỏi tổng tính khóa; **Xác nhận** giữ lại số lỗi. Khi tổng còn dưới ngưỡng, giáo viên phụ trách hoặc Admin có thể bấm **Mở lại bài thi**. Đánh dấu đã xem không làm giảm số lỗi, và bỏ qua không tự mở khóa.

Mở lại giữ câu trả lời đã lưu và baseline, khôi phục thời gian còn lại lúc khóa, tối đa tới giờ kết thúc đề. Không mở lại bài đã nộp, không còn thời gian tại lúc khóa, đề đã đóng hoặc khi sinh viên có lượt khác đang hoạt động. Ghi audit người mở, ghi chú, số lỗi và deadline mới.

Student nhận trạng thái khóa trong phản hồi frame, dừng camera/ghi hình và tới màn hình chờ. API kết quả không trả đáp án, lời giải hoặc điểm khi đang tạm khóa. Màn hình chờ kiểm tra mỗi 5 giây; sau khi mở lại sẽ về bài làm và thực hiện kiểm tra thiết bị/danh tính trước khi tiếp tục.

## AI Proctor hoạt động thế nào?

1. Trình duyệt gửi ảnh camera lấy mẫu vào backend; giới hạn 1 MiB và 2 triệu pixel. Mặc định cadence 200 ms, nhịp thực phụ thuộc tải máy.
2. Worker chạy YOLO nhận vật dụng/người và iris/PnP đo mắt/đầu độc lập. Baseline neutral được hiệu chuẩn theo lượt thi rồi cố định.
3. Policy máy chủ xác nhận tín hiệu theo confidence, thời lượng và khoảng gián đoạn. Gaze liên tục dùng mốc 2 giây; liếc ngắn lặp lại dùng thống kê 30 giây. Một frame có tín hiệu chưa đương nhiên là một cảnh báo.
4. Sự kiện vượt policy được lưu DB kèm ảnh đại diện, thông báo và tính ngưỡng khóa. Nâng MEDIUM lên HIGH hoặc cập nhật cùng `incident_id` không tăng số lần. Xem xét một sự kiện không tách cùng hành vi đang diễn ra thành lỗi mới.
5. Giáo viên đối chiếu bằng chứng rồi giữ hoặc bỏ qua cảnh báo. AI phát hiện tín hiệu, không xác định chắc chắn ý định gian lận.

Hai loại cảnh báo khác nhau trong cùng frame (điện thoại và sách) là hai tín hiệu, có thể cùng được tính. Sự kiện gộp `occurrence_count=3` tính 3 lần; bỏ qua loại cả 3. Vi phạm trình duyệt có log và envelope review nhưng chỉ tính một lần qua receipt liên kết. Mô phỏng và detector LEGACY không tham gia tổng AI mới; các loại vi phạm trình duyệt giữ phạm vi hiện có.

## Vì sao trước đây chỉ thấy chữ?

Luồng mới chỉ lưu timestamp/bounding box trong `evidence_json`; API ảnh và UI chỉ hỗ trợ `snapshot_url` của LEGACY. Không có file ảnh nên đổi giao diện đơn thuần không đủ. Ngưỡng khóa trước đây cũng chỉ đếm vi phạm trình duyệt.

Nay ảnh từ request camera được gắn với sự kiện do máy chủ chấp nhận. Với `gaze_repeated`, chọn frame hợp lệ nằm trong khoảng nhìn lệch thực đo, không dùng ảnh neutral lúc cảnh báo phát muộn. API ingestor vẫn không nhận URL/đường dẫn/ảnh do bên gọi tự khai báo.

## Ảnh và giới hạn

- Tối đa 6 ảnh đại diện/sự kiện; giữ ảnh đã có, thêm khi còn chỗ. Mỗi ảnh có timestamp, kích thước, hướng hoặc bounding box riêng. Không phải video đầy đủ hoặc ảnh cho mọi frame/lần của sự kiện gộp dài.
- JPEG tối đa 960×720, tái mã hóa pixel để bỏ metadata đầu vào. Lưu riêng ở `backend/private/proctor-evidence`, không công khai qua `/uploads`.
- Gaze buffer riêng từng lượt: tối đa 12 frame, 2 MiB và cửa sổ 30 giây; giải phóng cùng adapter.
- Mặc định giữ 30 ngày (`PROCTOR_EVIDENCE_RETENTION_DAYS`), root cấu hình bằng `PROCTOR_EVIDENCE_ROOT`. API chặn ảnh hết hạn; tác vụ định kỳ dọn JPEG UUID hết hạn.
- Endpoint `/api/v1/proctoring/events/{id}/evidence?sample_id=...` chỉ cho Teacher sở hữu đề hoặc Admin; kiểm tra mẫu thuộc sự kiện, chặn traversal và không cache. Student/giáo viên khác không xem được.
- UI tự tải khi mở chi tiết, ảnh trước/tiếp, bật/tắt vùng AI đánh dấu, mở ảnh đầy đủ, thử tải lại nếu lỗi. Thiếu ảnh được ghi rõ; không tạo ảnh giả từ mô tả.
- DB rollback dọn file vừa tạo. Ghi ảnh lỗi vẫn ghi sự kiện và áp dụng ngưỡng; giáo viên thấy thiếu ảnh để đối chiếu thêm hoặc bỏ qua khi không đủ căn cứ.
- Cảnh báo cũ chưa từng lưu ảnh không thể khôi phục hồi tố. Ingestor chỉ có metadata, không qua camera backend, vẫn không có ảnh.

Không đổi model, ngưỡng nhận diện, Face Verification/OCR hay schema DB. Restart backend để nạp code. Khi chạy nhiều backend, dùng ổ lưu ảnh bền vững/chia sẻ; temporal state và gaze buffer vẫn cần định tuyến một lượt về cùng worker.

## File chính

- `backend/app/services/proctor_lock.py`: đếm, khóa, mở lại và audit.
- `backend/app/services/proctor_evidence.py`, `backend/app/proctoring/evidence_buffer.py`: lưu ảnh riêng tư và buffer gaze.
- `backend/app/api/v1/proctor_alerts.py`, `violations.py`, `attempts.py`: transaction, API và phản hồi khóa.
- `components/proctoring/ProctorEvidence.tsx`, `ProctorEventDetail.tsx`: gallery và nút mở lại.
- Hook camera, trang Student attempt/result và mô tả cài đặt Teacher/Student.

## Kiểm thử

Ảnh test là fixture tổng hợp có nhãn `SYNTHETIC EVIDENCE TEST`, không phải webcam thật hoặc bằng chứng gian lận.

- **34 test trọng tâm PASS**, 38.125s, trên code cuối: `test_proctor_lock`, `test_proctor_evidence`, `test_live_proctor_pipeline`. Kiểm tra khóa đúng ngưỡng, cùng incident không đếm lại, browser không cộng đôi, bỏ qua/mở lại, quyền truy cập, giữ đáp án, giấu lời giải, khôi phục thời gian, từ chối khi có lượt khác, lưu ảnh trước khi khóa, gaze ảnh đúng khoảng và dọn ảnh khi rollback. Log cục bộ: `backend/private/proctor-evidence-final-tests.log`.
- **9 test geometry PASS** bằng `.venv-proctor` có MediaPipe. Bộ mở rộng trước đó có 159 case thành công, 1 skip và 1 lỗi import geometry do chạy nhầm trong `.venv` của backend; geometry đã được chạy lại đúng interpreter riêng, không cài MediaPipe vào backend.
- **4 kịch bản E2E PASS**: gallery và mở lại ở 1440px/390px, thiếu ảnh có giải thích, Student dừng camera khi khóa và trở lại sau mở lại. Student cần chạy riêng lại sau khi trang kết quả biên dịch xong; không tăng timeout. Đã xem screenshot mobile để kiểm tra bố cục.
- ESLint lượt cuối 9 file: **không warning/error**. Lượt gồm ExamEditor và trang attempt có các hook warning đã tồn tại, không có error.
- Typecheck còn lỗi có trước ở `components/auth/LoginForm.tsx:60` (`number`/`Timeout`); không báo typecheck toàn dự án PASS.
- Đã thêm test giao dịch PostgreSQL opt-in, giới hạn DB QA và rollback toàn bộ. **Chưa xác minh được PostgreSQL**: kết nối `127.0.0.1:5432` bị từ chối, Docker daemon đang tắt. Không thay đổi dữ liệu DB thực tế và không tự khởi động Docker Desktop.
- `git diff --check` PASS; khôi phục `next-env.d.ts`/`tsconfig.json` sau QA, dừng frontend QA. Trọng số YOLO và ba file người dùng sửa sẵn giữ nguyên SHA256. Chưa commit, chưa kiểm tra webcam thật.

Chạy lại các test trọng tâm từ `backend`:

```powershell
.\.venv\Scripts\python.exe -B -m unittest tests.test_proctor_lock tests.test_proctor_evidence tests.test_live_proctor_pipeline -q
.\.venv-proctor\Scripts\python.exe -B -m unittest tests.test_gaze_geometry -q
```

Khi PostgreSQL/Docker đã chạy, test SQL thực tế dùng runtime QA có sẵn, không chạy trên DB ứng dụng:

```powershell
$env:PROCTOR_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -B scripts/release_qa_runtime.py run python -B -m unittest tests.test_proctor_postgres.PostgresProctorLockTests -q
```
