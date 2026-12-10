# Chạy kiểm thử AI PROCTO trên Windows

Các lệnh sau chạy từ thư mục gốc của repository bằng PowerShell. Backend dùng Python 3.12, FastAPI, SQLAlchemy và PostgreSQL. Giao diện dùng Next.js và Playwright. Mã nguồn QA đọc từ working tree, gồm cả file nghiệp vụ mới chưa commit.

## Chuẩn bị

Dùng Python của backend đã cài `backend/requirements.txt`, Node với dependencies của `package-lock.json`, Chrome và PostgreSQL local. Tài khoản PostgreSQL dùng cho bước chuẩn bị cần quyền tạo database. Nếu cần chọn server khác với cấu hình backend, đặt `QA_POSTGRES_URL` thành URL PostgreSQL **loopback** của môi trường QA. Chương trình chỉ kết nối database bảo trì `postgres` để tạo database mới, sau đó chạy migration và seed trên database có tên ngẫu nhiên.

```powershell
$python = (Resolve-Path backend/.venv/Scripts/python.exe).Path
& $python -m pip install --target artifacts/qa-tools/python coverage==7.18.0
& $python tests/qa/runtime.py prepare
& $python tests/qa/runtime.py fixtures
```

`prepare` tạo snapshot, thư mục upload riêng và dữ liệu ba vai trò trong `artifacts/system-qa`. Nếu đã có snapshot thì dùng lại các lệnh chạy bên dưới. Để kiểm thử một phiên bản source mới, dừng các tiến trình QA rồi lưu trữ thư mục của lần chạy cũ trước khi chuẩn bị snapshot mới. Thông tin đăng nhập, cookie, trace và dữ liệu ZAP nằm trong thư mục artifacts được Git bỏ qua. Chỉ chia sẻ các tệp tổng hợp trong `tests/qa/results`.

## Backend

```powershell
& $python tests/qa/runtime.py unit
& $python tests/qa/runtime.py backend
& $python tests/qa/runtime.py ocr
& $python tests/qa/worker_test.py
```

Lệnh đầu chạy các lớp unit và controller cô lập liệt kê trong `backend_suite.py`. Lệnh sau khám phá toàn bộ module `backend/tests/test_*.py`, giữ các hook `load_tests` sẵn có, chạy các test PostgreSQL trên DB QA và ghi từng kết quả. Các ca hình học MediaPipe dùng Python trong `backend/.venv-proctor` khi môi trường đó đã cài theo `backend/requirements-proctoring.txt`. Mỗi nhóm có file `coverage.json`, `backend.jsonl` và log riêng ở `artifacts/system-qa/unit` hoặc `backend-final`. Tổng coverage dùng số dòng thực thi chia cho tổng số câu lệnh thực thi của cả nhóm file.

## API và giao diện

Các lệnh chạy dịch vụ cần terminal riêng. Với kiểm thử lớp học trực tuyến, chạy SFU trước API. SFU dùng bản `livekit-server.exe` local trong `backend/private/livekit` và khóa QA riêng. Nếu chỉ chạy API hoặc luồng thi, có thể dùng API không có SFU.

```powershell
& $python tests/qa/runtime.py sfu
& $python tests/qa/runtime.py api
& $python tests/qa/runtime.py build
& $python tests/qa/runtime.py serve
```

API lắng nghe ở `127.0.0.1:18085`. Frontend phục vụ bản build ở `localhost:3000`. Lệnh `serve` chạy sau khi `build` hoàn thành. Các terminal mới có thể dùng trực tiếp `backend/.venv/Scripts/python.exe` thay cho biến `$python`.

```powershell
& $python tests/qa/inventory.py
& $python tests/qa/api/collection.py
& $python tests/qa/runtime.py browser
```

Nếu phiên chạy toàn bộ bị gián đoạn, dùng `& $python tests/qa/resume_browser.py`. Script đọc ID đã hoàn thành trong browser-serial và các lần resume, chạy phần còn thiếu, giữ kết quả cũ và lưu từng lần tiếp tục ở thư mục mới. Selector theo file và dòng có thể chạy lại các biến thể dùng chung dòng. Báo cáo dùng kết quả mới nhất của mỗi ID.

Lệnh API cần `newman.cmd` trong PATH. Máy chạy kiểm thử sử dụng Newman 6.2.3. Có thể cài bằng `npm install -g newman@6.2.3`. Script lấy OpenAPI từ ứng dụng đang chạy, bổ sung ba alias tương thích, sinh lại Collection/Environment và gọi Newman. Tệp JUnit ở `artifacts/system-qa/newman.xml`. Script dùng imageio-ffmpeg của backend để tạo video một khung màu, tạo một bản ghi READY trên PostgreSQL QA và tự điền môi trường tạm. Các ca thật tiếp tục qua đăng nhập, khôi phục mật khẩu, ghi danh, chấm bài, luyện tập, upload, công bố và thu hồi bản ghi. Mỗi lần chạy dùng một bản ghi mới.

Khi dùng Postman Desktop, nhập cả hai file JSON trong `tests/qa/api`. Chọn `artifacts/system-qa/newman-media` làm working directory, điền các biến từ seed QA cùng ID của một bản ghi fixture READY mới, độ dài của hai video và mật khẩu QA vào bản Environment local. Chạy theo thứ tự thư mục. Cách chạy tự động bằng Python ở trên chuẩn bị đầy đủ các điều kiện này.

Để chạy lại một spec và giữ nguyên bằng chứng của lần chạy toàn bộ, đặt tên riêng cho lần chạy.

```powershell
$env:QA_BROWSER_RUN='recheck'
& $python tests/qa/runtime.py browser release-live.spec.ts
Remove-Item Env:QA_BROWSER_RUN
```

Playwright ghi kế hoạch, từng kết quả và báo cáo JSON vào `artifacts/system-qa/browser-<tên>`. Các spec có điều kiện riêng cho Egress, model, tài liệu đã sinh hoặc fixture private. Xem lý do skip của từng ca trong kết quả.

## Hiệu năng

Giải nén Apache JMeter 5.6.3 vào `artifacts/qa-tools/apache-jmeter-5.6.3`. Máy chạy cần Java trong PATH. Bản phân phối sử dụng checksum SHA-512 của Apache. [Tải JMeter](https://jmeter.apache.org/download_jmeter.cgi)

```powershell
& $python tests/qa/performance/load.py
```

Chạy riêng JMeter sau khi dừng các bộ test tạo tải khác. Script tạo 100 sinh viên QA, ghi danh vào lớp mẫu và chuẩn bị token ngắn hạn. Mỗi kịch bản khởi động một tiến trình API mới tại `127.0.0.1:18086`, xác minh database sẵn sàng và chạy cùng ba thao tác đọc. Mỗi sample kiểm tra cả mã HTTP và nội dung. P95 dùng phương pháp nearest-rank. Throughput tính cả request lỗi trên khoảng từ sample đầu tiên đến lúc sample cuối cùng kết thúc. Timeout phía client là 15 giây.

Mỗi mức 10, 50, 100 người dùng chạy lần lượt với load (tăng trong 5 giây, nghỉ 200 ms giữa các request), stress (tăng trong 1 giây, gửi liên tục) và spike (2 người dùng nền, tăng đến mức đỉnh ở giây 6 trong 10 giây, sau đó quay về nền). Thời lượng đặt trước là 24 giây mỗi kịch bản. Các request còn đang xử lý có thể kết thúc sau mốc đó. CSV JTL và log API từng lần ở `artifacts/system-qa/jmeter/trial-*`. Tổng hợp mới nhất ở `performance-isolated.json`.

## Bảo mật

Giải nén bản ZAP Cross Platform vào `artifacts/qa-tools/ZAP_2.17.1` và dùng Java 17 trở lên. Bật API QA và frontend local trước khi chạy. [Tải ZAP](https://www.zaproxy.org/download/)

```powershell
& $python tests/qa/security/passive.py
```

ZAP ở chế độ Safe, chỉ nhận traffic QA qua proxy loopback `18089`. Script kiểm tra ba vai trò, cookie, phiên sau logout, preflight CORS, header HTML, một số mẫu dựng SQL và hai vị trí React chèn HTML trực tiếp. Luồng Playwright `qa-bank-roundtrip.spec.ts` kiểm tra việc lưu, tìm kiếm và hiển thị văn bản chứa dấu nháy, wildcard và thẻ định dạng vô hại. Alert của ZAP và kết quả assertion được lưu riêng. [Cơ chế passive scan](https://www.zaproxy.org/docs/desktop/start/features/pscan/)

## Xuất kết quả

```powershell
& $python tests/qa/evidence.py
```

Script đọc các báo cáo của runner để xuất [báo cáo](REPORT.md), [bảng từng ca](results/cases.csv), [lỗi và lệnh chạy lại](results/failures.csv), [ma trận HTTP](results/http-operations.csv) và [số đo](results/measurements.json). Một tiến trình trả exit code khác 0 khi gặp assertion lỗi. Tiếp tục chạy các nhóm độc lập và giữ log của nhóm đã lỗi để đối chiếu.

Runner backend tự tạo lượt thi giám sát mới vì fixture đó hết hạn sau một giờ. Các ca migration dùng một tiến trình riêng để cấu hình logging của Alembic chỉ có hiệu lực trong tiến trình chạy migration. Nếu máy đã có backend/.venv-ocr và mô hình OCR offline, runner kích hoạt các ca đọc thẻ tổng hợp. Lệnh `ocr` chạy lại riêng nhóm này. Với môi trường YOLO và MediaPipe có sẵn theo backend/proctor_worker/README.md, `worker_test.py` chạy ca suy luận thật trên fixture ảnh của repo qua cổng loopback 8765 và dừng cả tiến trình con sau ca. Lệnh backend cũng tự chạy ca này khi phát hiện đủ interpreter. Mẫu thẻ thật và các dịch vụ AI có tính phí là điều kiện riêng của các test opt-in.
