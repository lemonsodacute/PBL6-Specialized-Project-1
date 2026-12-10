# Kết quả kiểm thử AI PROCTO

Báo cáo cập nhật lúc 10/12/2026 15:14 giờ Việt Nam. Bằng chứng gồm các đợt kiểm thử trên cùng snapshot ứng dụng.

Kết quả lấy từ snapshot của working tree trên Windows, PostgreSQL QA và bản build production của Next.js. Backend thực tế dùng Python, FastAPI và SQLAlchemy. Bộ unit dùng unittest, unittest.mock và coverage.py tương ứng với runtime này. Báo cáo tách riêng coverage unit và coverage khi chạy thêm các ca tích hợp.

## Kết quả thực thi

| Nhóm | Tổng | Passed | Failed | Skipped | Blocked | Chờ | Tỷ lệ đạt |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Unit và controller cô lập | 309 | 307 | 2 | 0 | 0 | 0 | 99.35% |
| Giao diện Playwright | 910 | 725 | 164 | 10 | 11 | 0 | 81.55% |
| API Newman | 316 | 316 | 0 | 0 | 0 | 0 | 100.00% |
| Kịch bản JMeter | 9 | 6 | 3 | 0 | 0 | 0 | 66.67% |
| Kiểm soát bảo mật | 19 | 17 | 2 | 0 | 0 | 0 | 89.47% |
| Toàn bộ backend, gồm cả unit | 906 | 895 | 3 | 0 | 8 | 0 | 99.67% |

Tỷ lệ đạt là Passed/(Passed + Failed). Một ca Newman tương ứng một request có ít nhất một assertion, một ca hiệu năng tương ứng một kịch bản. Dòng toàn bộ backend bao gồm các ca unit nên không cộng hai dòng này. “Chờ” là ID Playwright trong kế hoạch chưa có kết quả. “Blocked” gồm các ca runner bỏ qua có điều kiện vì cần fixture riêng, nhà cung cấp hoặc worker chưa sẵn sàng. “Skipped” giữ các điều kiện chạy khác do tác giả test đặt.

## Chức năng và nguồn kiểm tra

Kho có 994 tệp trong danh mục snapshot, 120 tài liệu Markdown, 21 tệp cấu hình trong danh mục và 61 trang Next.js. Backend phân tách router, schema, service, model, migration và worker xử lý ảnh. Báo cáo cấu trúc liệt kê đường dẫn, định nghĩa Python, trang, mục lục nghiệp vụ và cấu hình. OpenAPI trong repository mô tả 23 thao tác. Ứng dụng thực tế công bố 202 thao tác trên 166 đường dẫn và có thêm ba alias. [Danh mục source và hợp đồng](results/scope.json)

| Vai trò | Nghiệp vụ đã đưa vào phạm vi |
| --- | --- |
| Sinh viên | Đăng nhập và khôi phục tài khoản, hồ sơ và thẻ sinh viên, lớp và lịch, vào thi, lưu và nộp đáp án, xem điểm và luyện tập, thông báo và hỗ trợ |
| Giảng viên | Lớp và ghi danh, câu hỏi và tài liệu, tạo và giao đề, chấm tự luận, báo cáo, giám sát, phòng học trực tuyến và công bố bản ghi |
| Quản trị | Quản lý người dùng và trạng thái tài khoản, cấu hình, nhật ký, thẻ sinh viên, hỗ trợ và chẩn đoán truy xuất tri thức |

## Unit và hồi quy backend

| Phạm vi | Unit | Toàn bộ backend |
| --- | --- | --- |
| app/services | 3155/6223 (50.70%) | 5647/6223 (90.74%) |
| app/api | 1423/4958 (28.70%) | 4463/4958 (90.02%) |
| app/schemas | 456/567 (80.42%) | 540/567 (95.24%) |
| app/proctoring | 670/764 (87.70%) | 726/764 (95.03%) |
| app (all) | 6438/13301 (48.40%) | 12158/13301 (91.41%) |

Đơn vị là dòng lệnh thực thi trong coverage.py. Mẫu số gồm cả file trong app chưa được thực thi. So mốc 80% với hàng app/services cột Unit. Cột toàn bộ backend bao gồm giao dịch, TestClient, kiểm thử migration và PostgreSQL. Các worker ở interpreter khác có kết quả ca riêng. Số dòng ở interpreter worker không được cộng vào coverage của app.

Các ca mới kiểm tra cách chấm lựa chọn cũ và nhiều đáp án, validator mật khẩu/token, thời điểm sát hạn nộp, xử lý ngoại lệ và tra cứu học vụ tiếng Việt. Fixture của một số ca cũ được bổ sung bảng phụ thuộc mà schema hiện tại yêu cầu.

Cần thực thi thêm 1824 dòng nghiệp vụ khác nhau bằng unit test để đạt 80% trên snapshot này. Các service chứa nhiều truy vấn và giao dịch được kiểm tra chủ yếu qua bộ tích hợp. Nhóm bản ghi có thêm ca kiểm tra giao thức Egress, xử lý timeout và ranh giới thời gian xóa file.

| Service có nhiều dòng chưa phủ bằng unit | Dòng chưa phủ | Tổng dòng lệnh |
| --- | --- | --- |
| app/services/support_academic_queries.py | 334 | 334 |
| app/services/support_academic.py | 264 | 353 |
| app/services/class_recordings.py | 185 | 221 |
| app/services/reports.py | 162 | 181 |
| app/services/proctor_events.py | 151 | 202 |
| app/services/student_card_identity.py | 129 | 155 |

## Kiểm thử giao diện

Playwright chạy Chrome với một worker. Các spec có fixture HTTP bao phủ giao diện, bố cục, validation và trạng thái lỗi. Các spec dùng tài khoản QA thật kiểm tra xuyên giao diện, FastAPI và PostgreSQL. Cùng một ID chỉ được đếm một lần theo kết quả mới nhất đã ghi nhận cho snapshot.

| Luồng nghiệp vụ có dữ liệu thực | Trạng thái |
| --- | --- |
| existing student sees connected academic data (L15) | blocked |
| existing teacher sees connected academic data (L15) | blocked |
| existing admin sees connected academic data (L15) | blocked |
| requested ended exam opens its real proctor report and persists a human dismissal (L33) | blocked |
| QA teacher persists a bank name containing punctuation and literal formatting text (L4) | passed |
| student: real login, refresh, role boundary and logout/back (L14) | passed |
| teacher: real login, refresh, role boundary and logout/back (L14) | passed |
| admin: real login, refresh, role boundary and logout/back (L14) | passed |
| real Student answer survives refresh, submits and agrees with Teacher result (L44) | passed |
| three browser sessions: realtime, unread/read, isolation, retry, history, refresh and mobile (L43) | failed |
| QA admin creates, edits, locks and reopens a student account (L5) | passed |

| Spec có nhiều ca lỗi nhất | Số ca lỗi |
| --- | --- |
| proctoowl-ui-system.spec.ts | 24 |
| class-pages-design.spec.ts | 13 |
| ai-activity.spec.ts | 11 |
| question-bank-design.spec.ts | 11 |
| ui-consistency.spec.ts | 9 |
| proctoowl-student.spec.ts | 8 |
| responsive-ui.spec.ts | 8 |
| academic-design.spec.ts | 7 |
| final-polish.spec.ts | 7 |
| teacher-brightness.spec.ts | 7 |
| admin-analytics.spec.ts | 6 |
| admin-navigation.spec.ts | 6 |

Một số assertion đang đối chiếu giá trị màu, độ dày đường viền, class CSS và chuỗi giao diện cũ. So sánh Expected/Received và ảnh trong thư mục attachments với đặc tả trước khi sửa UI hoặc expectation. Mỗi dòng lỗi có tên ca, mô tả quan sát và lệnh chạy lại. [Các ca lỗi](results/failures.csv)

## API

Newman đã gọi 205/205 thao tác theo cặp method và route. 78 thao tác trả ít nhất một phản hồi 2xx qua Newman, 202 thao tác trả 2xx qua Newman hoặc FastAPI TestClient. Các endpoint bị thu hồi trả 410, điểm nhận sự kiện cũ trả 403. Một phản hồi 401 đúng hợp đồng xác nhận chốt xác thực, chưa chứng minh nhánh nghiệp vụ có dữ liệu. [Ma trận mã HTTP theo thao tác](results/http-operations.csv)

Luồng có dữ liệu gồm tạo và khôi phục tài khoản QA, CRUD ngân hàng, ghi danh và thu hồi quyền, giao đề có trắc nghiệm và tự luận, nộp bài, chấm và đọc lại điểm ở hai vai trò, luyện tập câu chưa trả lời, tải video và đọc bản ghi sau công bố. Video là một khung màu tự sinh. Ca bản ghi dùng metadata và MP4 fixture ở giai đoạn READY, kiểm tra công bố, tải và thu hồi qua API thật. Dịch vụ Egress ghi hình từ một phòng thật là điều kiện riêng.

## Hiệu năng local

| Kịch bản | Luồng đỉnh | Request | TB ms | P95 ms | Request/s | Request lỗi | Lỗi % |
| --- | --- | --- | --- | --- | --- | --- | --- |
| load-10 | 10 | 920 | 28.06 | 57 | 38.91 | 0 | 0.0 |
| load-50 | 50 | 3096 | 141.63 | 284 | 129.56 | 0 | 0.0 |
| load-100 | 100 | 636 | 4860.47 | 15009 | 18.14 | 200 | 31.45 |
| stress-10 | 10 | 3710 | 63.23 | 105 | 155.02 | 0 | 0.0 |
| stress-50 | 50 | 4098 | 288.05 | 465 | 170.26 | 0 | 0.0 |
| stress-100 | 100 | 234 | 12904.85 | 15016 | 7.57 | 200 | 85.47 |
| spike-10 | 10 | 529 | 30.84 | 80 | 22.43 | 0 | 0.0 |
| spike-50 | 50 | 1411 | 165.3 | 392 | 59.61 | 0 | 0.0 |
| spike-100 | 100 | 191 | 8103.25 | 15016 | 5.17 | 102 | 53.4 |

Mỗi tài khoản sinh viên đọc danh sách lớp, số thông báo chưa đọc và hồ sơ. Mỗi kịch bản khởi động API mới. Mốc đạt yêu cầu là đủ luồng đỉnh và không có sample lỗi. Ở 100 người dùng, log API ghi SQLAlchemy QueuePool chạm 5 kết nối cộng 10 overflow, thời gian chờ pool 30 giây. JMeter dừng chờ phản hồi sau 15 giây. Đây là một điểm nghẽn đã quan sát trong cấu hình local. Để xác định nguyên nhân sâu hơn, đo thời gian giữ và trả kết nối từng endpoint, kiểm tra truy vấn chậm và số worker rồi chạy lại cùng JMX. Dữ liệu từng endpoint và tên file JTL nằm trong [số đo chi tiết](results/measurements.json).

## Bảo mật

ZAP Safe phân tích thụ động traffic local, gồm đăng nhập, xác minh vai trò, đọc hồ sơ, logout, refresh, CORS preflight và HTML của trang đăng nhập. Hai assertion thất bại trên header HTML của /login.

| ZAP | Phát hiện | Số URL riêng biệt |
| --- | --- | --- |
| Informational | Authentication Request Identified | 1 |
| Informational | Session Management Response Identified | 1 |
| Low | Server Leaks Information via "X-Powered-By" HTTP Response Header Field(s) | 1 |
| Low | X-Content-Type-Options Header Missing | 9 |
| Medium | Content Security Policy (CSP) Header Not Set | 1 |
| Medium | Missing Anti-clickjacking Header | 1 |

| Phạm vi | Bằng chứng và giới hạn |
| --- | --- |
| SQL injection | Kiểm tra tĩnh các call site tạo SQL và cách truyền tham số. Phép rà soát mẫu có giới hạn với luồng dữ liệu qua helper. |
| XSS | Rà các vị trí React chèn HTML trực tiếp và kiểm tra dữ liệu chứa dấu nháy, wildcard, thẻ định dạng vô hại trong spec qa-bank-roundtrip. Kết quả riêng của spec được ghi ở trên. |
| CSRF | Kiểm tra SameSite, HttpOnly và preflight giữa origin được phép và origin ngoài allowlist. Phạm vi này chưa chứng minh mọi thao tác đổi trạng thái đều có bảo vệ CSRF. |
| Phân quyền | Chạy kiểm tra vai trò ở API/settings, quyền lớp, cuộc hội thoại và truy cập bản ghi trước/sau công bố. |
| Xác thực và phiên | Cả ba vai trò đăng nhập được và nhận đúng danh tính. Kiểm tra auth/me và refresh từ client đã logout. Việc thu hồi mọi token phía máy chủ chưa được xác minh đầy đủ. |

## Vấn đề và cách tái hiện

| Vấn đề | Mức độ | Tái hiện và đề xuất |
| --- | --- | --- |
| Pool kết nối bão hòa ở 100 sinh viên | Cao trong cấu hình đã đo | Chạy kịch bản load, stress và spike bằng lệnh JMeter trong README. Đối chiếu P95, lỗi timeout và log API của cùng thư mục trial. Đo thời gian sử dụng kết nối trước khi thay đổi giới hạn. |
| Trang đăng nhập thiếu CSP và chính sách chống nhúng | Trung bình theo ZAP | Mở /login trên frontend QA, kiểm tra response headers hoặc chạy lại passive.py. Thiết lập CSP phù hợp với script bootstrap và frame-ancestors theo chính sách triển khai, sau đó kiểm tra lại đăng nhập. |
| Thiếu nosniff ở một số phản hồi và lộ X-Powered-By | Thấp theo ZAP | Đối chiếu method và URL của từng cảnh báo trong measurements.json. Bổ sung nosniff nơi thích hợp và cấu hình Next.js ẩn header nhận dạng. |
| Fallback Gemini khi ảnh bị từ chối | Trung bình | Chạy ca test_gemini_provider trong failures.csv. Test ghi nhận lần gọi tiếp theo vẫn có nội dung multimodal dù hợp đồng kiểm thử yêu cầu văn bản. Đối chiếu chính sách thử lại và cảnh báo gắn với nguồn ảnh. |
| Bất đồng mã lỗi trong đường vào thi sau migration | Trung bình | Chạy ca test_identity_migrations trên DB QA. Assertion mong IDENTITY_VERIFICATION_REQUIRED, API trả FINAL_IDENTITY_VERIFICATION_REQUIRED. Đồng bộ đặc tả, bộ xử lý lỗi frontend và test sau khi xác nhận giao thức. |
| Template CORS và assertion khác nhau | Thấp, cấu hình phát triển | Chạy ca test_release_configuration. Template cho phép hai địa chỉ loopback, assertion cũ chỉ nhận localhost. Xác nhận danh sách mong muốn và cập nhật hợp đồng tương ứng. |

Các mức độ trên tách lỗi tái hiện khỏi tác động giả định. Mỗi assertion thất bại khác, kể cả lỗi UI phụ thuộc kích thước màn hình, có bản ghi riêng trong [failures.csv](results/failures.csv). Lệnh chạy lại dựa trên module, tên ca unittest hoặc vị trí spec Playwright.

## Tệp và cách chạy lại

| Nhóm | Điều kiện chưa đáp ứng hoặc lý do bỏ qua | Số ca |
| --- | --- | --- |
| Backend regression | Explicit private name regression only | 1 |
| Backend regression | Explicit private real-card fixtures only | 1 |
| Backend regression | Explicit production OCR model and real name fixture only | 1 |
| Backend regression | Explicit production model and real Bach Khoa fixture only | 1 |
| Backend regression | Explicit real Bach Khoa fixture only | 1 |
| Backend regression | Local real card supplied explicitly only | 1 |
| Backend regression | Opt-in private card image/model regression | 2 |
| Playwright | Demo switch is dev-only; external URL may be production. | 1 |
| Playwright | Explicit opt-in: uses the existing document and real AI quota; never imports questions. | 1 |
| Playwright | Opt-in normal owner authentication and real generated drafts; never imports. | 1 |
| Playwright | Requires a fresh isolated PostgreSQL QA fixture, loopback worker and prerecorded QA camera | 1 |
| Playwright | Requires existing-account private fixture and local PostgreSQL API. | 1 |
| Playwright | Requires existing-account private validation fixture and the real PostgreSQL-backed app. | 4 |
| Playwright | Requires fresh isolated proctor fixture, QA API on 8001, frontend on 3100 and real worker | 1 |
| Playwright | Requires isolated QA API on 8001, QA frontend on 3100 and explicit PROCTOR_LIVE_QA=1 | 7 |
| Playwright | Requires local API and an existing-account private fixture. | 1 |
| Playwright | Requires the local PostgreSQL-backed API and private existing-account fixture. | 1 |
| Playwright | Requires the optional real Egress worker. | 2 |

Mã kiểm thử mới ở backend/tests gồm test_grading_options.py, test_validation_contract.py, test_academic_lookup_boundaries.py, test_attempt_deadline.py và test_recording_boundaries.py. Bốn fixture được cập nhật trong test_calendar_window.py, test_collections.py, test_exam_deletion_request.py và test_student_card_previews.py. Trong tests/e2e, qa-bank-roundtrip.spec.ts và qa-account-roundtrip.spec.ts là các ca mới, release-live.spec.ts dùng địa chỉ API QA.

Danh mục dưới đây liệt kê các tệp bên trong tests/qa.

- `REPORT.md`
- `README.md`
- `api/ai-procto.postman_collection.json`
- `api/collection.py`
- `api/local.postman_environment.json`
- `backend_suite.py`
- `browser-reporter.cjs`
- `evidence.py`
- `inventory.py`
- `performance/load.py`
- `performance/student-reads.jmx`
- `report.py`
- `results/cases.csv`
- `results/failures.csv`
- `results/http-operations.csv`
- `results/measurements.json`
- `results/scope.json`
- `resume_browser.py`
- `runtime.py`
- `security/passive.py`
- `worker_test.py`

Dữ liệu thô ở artifacts/system-qa, bao gồm JUnit XML, kết quả Playwright theo ID, coverage JSON, log API, JTL và cảnh báo ZAP. Thư mục này chứa cả dữ liệu xác thực QA dùng riêng. Các lệnh PowerShell để tạo môi trường và chạy lại từng nhóm nằm trong [README](README.md).
