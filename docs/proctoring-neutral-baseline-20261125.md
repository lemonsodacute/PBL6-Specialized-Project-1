# Neutral Baseline Calibration — PBL6, 18–25/11/2026

Triển khai trên nhánh `fix/api-network-error-diagnostics-20261117`, HEAD `c121bda`; chưa commit. Báo cáo này mô tả phần bổ sung theo yêu cầu Neutral Baseline, kế thừa [đợt sửa trước](proctoring-gaze-audit-20261112.md). Không có dữ liệu webcam thực tế trong các kết quả dưới đây.

## Kết quả trước/sau

“Trước” là mã đang có sau đợt sửa gaze trước, không phải một phiên bản chưa có calibration. So sánh dưới đây dựa trên truy vết mã và test hành vi, không phải số đo accuracy trên người thật.

| Hạng mục | Trước yêu cầu này | Sau triển khai |
|---|---|---|
| Vị trí mắt | Trung bình điểm `eyeLook*`; iris ratio cũ chỉ phục vụ chẩn đoán | Tọa độ iris chuẩn hóa riêng hai mắt, dùng khóe mắt và mí trên/dưới |
| Head pose | Góc từ ma trận MediaPipe | `solvePnP` + refinement; ma trận MediaPipe kiểm tra chất lượng/tư thế thu mẫu ban đầu |
| Baseline | Median góc và hai điểm blendshape trong RAM | Median góc PnP, bốn tọa độ iris và hai giá trị trung bình; lưu DB riêng theo lượt thi |
| Reload/lỗi adapter/API restart | Có thể mất baseline và hiệu chuẩn lại | Khôi phục baseline đã lưu; INSERT lần đầu thắng, không cập nhật khi nhìn lệch |
| Tín hiệu đồng thời | Chọn một hướng mạnh nhất | Hướng mắt/đầu và các trục có hysteresis, bộ đếm độc lập |
| Nghiêng đầu | Nhãn chung | Nghiêng trái / nghiêng phải theo phía sinh viên |
| Trạng thái Student | Chỉ có chẩn đoán DEV | Banner đang hiệu chuẩn / thành công / cần nhìn thẳng / gián đoạn; không chặn làm bài |
| Cảnh báo và lịch sử | Đã có nhãn hướng cụ thể và phân tách lịch sử | Giữ nguyên đường lưu DB → WebSocket → Student/Teacher, bổ sung hướng nghiêng đầu |
| YOLO | Model, adapter, ngưỡng và bộ đếm độc lập | Giữ nguyên; chỉ thêm hai nhãn gaze trong `local_policy.py` |

## Luồng thực tế

```mermaid
flowchart LR
    A[Video đang dùng của lượt thi] --> B[Canvas không mirror / JPEG tối đa 640px]
    B --> C[POST frame: xác thực chủ lượt thi và camera session]
    C --> D[Đọc baseline riêng từ DB]
    D --> E[AdapterRuntime]
    E --> F[local_yolo / YOLO child]
    E --> G[local_gaze / FaceLandmarker]
    G --> H[Iris cục bộ + solvePnP + quality gates]
    H --> I[Median baseline / delta / hysteresis]
    I --> J[Bộ đếm riêng từng hướng: 2 giây]
    F --> K[Temporal policy vật thể hiện có]
    J --> L[DetectionEvent và metadata hướng]
    K --> L
    L --> M[Commit rồi WebSocket / Student warnings / Teacher feed]
    I --> N[Trạng thái hiệu chuẩn trong frame acknowledgement]
    N --> O[Banner Student]
```

Backend chỉ nhận ảnh, không nhận baseline do client cung cấp. Mọi lần đọc/lưu baseline đều nằm trong luồng đã xác thực lượt thi. Worker không biết danh tính sinh viên và không giữ baseline. Canvas lấy nguồn video chưa mirror; CSS của preview không thay đổi ảnh gửi lên.

## Thuật toán và công thức

### 1. Iris trong hệ tọa độ cục bộ của mắt

Mỗi mắt có hai khóe A, B, tâm iris I, trung bình landmark mí trên U và mí dưới L. Đổi landmark chuẩn hóa sang tọa độ ảnh để hai trục có cùng đơn vị trước khi tính tích vô hướng; không so sánh pixel tuyệt đối giữa các frame.

```text
w = ||B − A||
e = (B − A) / w
n = (−e.y, e.x)                  # hướng xuống, vuông góc trục khóe mắt
h = dot(L − U, n)
x = 1 − 2 * dot(I − A, e) / w    # dương: phía phải của sinh viên
y = 1 − 2 * dot(I − U, n) / h    # dương: nhìn lên
```

Mắt phải sinh viên: corners 33/133, iris 468, upper 159/158, lower 145/153. Mắt trái: corners 362/263, iris 473, upper 385/386, lower 380/374. Dùng cả hai mắt; không chuyển sang một mắt khi mắt còn lại không hợp lệ.

Tịnh tiến, co giãn đồng đều và xoay trong mặt phẳng triệt tiêu trong công thức. Đổi khoảng cách thật với camera còn liên quan phối cảnh và chất lượng landmark; test biến đổi hình học không chứng minh mọi chuyển động ngoài đời đều bất biến.

Gate: landmark hữu hạn, các điểm chính trong ảnh; eye width ≥8px; aperture/width trong [0.10,0.65]; tọa độ iris trong [−1.3,1.3]. Blink một trong hai mắt >0.5, hoặc điểm blendshape hai mắt không nhất quán, làm gaze không hợp lệ. Blendshape không dùng để suy hướng trong nguồn `iris_pnp`.

### 2. Head pose

Ghép 12 landmark với 12 điểm mô hình khuôn mặt chuẩn MediaPipe. Chuyển template sang hệ OpenCV x-phải/y-xuống/z-vào ảnh. Camera matrix dùng focal xấp xỉ `max(width,height)`, principal point ở tâm ảnh; distortion chưa được đo trên webcam thực tế.

Chạy `SOLVEPNP_SQPNP`, rồi `SOLVEPNP_ITERATIVE` với nghiệm ban đầu. Loại nghiệm không hữu hạn, các điểm nằm sau camera, hoặc RMS reprojection error / khoảng cách hai khóe mắt ngoài >0.08. `Rodrigues` đổi rvec sang R:

```text
yaw   = degrees(atan2(−R20, hypot(R00, R10)))
pitch = −degrees(atan2(R21, R22))
roll  = degrees(atan2(R10, R00))
```

Yaw dương: quay sang phải của sinh viên; pitch dương: ngẩng lên. Roll dương: quay thuận chiều kim đồng hồ trên ảnh, tương ứng nghiêng đầu sang trái của sinh viên. Test dùng `projectPoints` tạo ảnh từ các góc, độ dịch chuyển và khoảng cách đã biết rồi khôi phục bằng PnP.

PnP với template chung có thể có offset cố định theo khuôn mặt. Vì vậy gate tư thế ban đầu vẫn dùng góc ma trận MediaPipe trong hệ đã kiểm chứng, với giới hạn cũ yaw18°/pitch12°/roll15°. Baseline và cảnh báo hướng đầu dùng **góc PnP thực tế**, không trộn hai phép đo. Ví dụ chân dung công khai cho pitch PnP khoảng −15.73° và reference khoảng −6.06°; median baseline bù offset PnP đó. Không nới ngưỡng cảnh báo để xử lý offset.

Tài liệu gốc: [OpenCV PnP](https://docs.opencv.org/4.13.0/d5/d1f/calib3d_solvePnP.html), [MediaPipe canonical face model](https://github.com/google-ai-edge/mediapipe/blob/master/mediapipe/modules/face_geometry/data/canonical_face_model.obj). Các ngưỡng quality và camera xấp xỉ là lựa chọn triển khai của dự án, không phải bảo đảm độ chính xác từ các tài liệu này.

### 3. Thu và cố định baseline

- Ít nhất 3 giây **và** 15 frame hợp lệ. Tốc độ xử lý thấp có thể kéo dài hơn 3 giây; không lấy vài frame thưa làm đủ điều kiện.
- Chỉ một khuôn mặt, hai mắt mở, đủ geometry. Mất mặt, blink, dữ liệu lỗi, khoảng trống >0.6 giây làm ngắt chuỗi đang thu.
- Ngoài giới hạn pose ở trên, mean eye X phải trong ±0.25, Y trong ±0.22 khi thu mẫu.
- Khoảng 10–90% các mẫu phải ≤6° cho mỗi góc và ≤0.12 cho từng tọa độ mắt. Baseline là median từng trường.
- Sau 15 giây chưa thành công: `NEEDS_NEUTRAL`, tiếp tục cho phép thu được chuỗi hợp lệ. Không suy diễn thành vi phạm.
- Lưu `version`, `source` và các median vào `proctor_gaze_baselines`, khóa chính là attempt ID. `ON CONFLICT DO NOTHING` bảo toàn lần ghi đầu; không có API cập nhật baseline từ sinh viên.
- Đọc lại baseline trước xử lý frame. Reload, DELETE input, adapter timeout, idle eviction hoặc restart API không tạo baseline mới cho cùng lượt thi.
- Nguồn cũ `blendshape` và nguồn mới `iris_pnp` được phân biệt. Nếu nguồn thay đổi trong một lượt thi đã có baseline: `INCOMPATIBLE`, giữ baseline và không tạo hướng giả.

### 4. Delta và trạng thái

Sau median trượt 3 mẫu, tính riêng hai mắt:

```text
dxL = xL − baseline.xL             dxR = xR − baseline.xR
dyL = yL − baseline.yL             dyR = yR − baseline.yR
ex = (dxL + dxR) / (2 * 0.35)
ey = (dyL + dyR) / (2 * 0.30)
hx = (yaw − baseline.yaw) / 20
hy = (pitch − baseline.pitch) / 15
hr = (roll − baseline.roll) / 25
```

Chênh delta hai mắt >0.35 trên bất kỳ trục nào: invalid, xóa smoothing và trạng thái liên tục. Không cộng góc đầu vào tọa độ iris; do đó mắt vẫn liếc được khi đầu thẳng và đầu quay vẫn được phát hiện khi mắt bù hướng.

Mỗi hướng vào trạng thái khi strength >1, giữ đến khi <0.8. `TemporalPolicy` dùng khóa `(event_type, direction)` cho local gaze, thay vì chỉ event type. Mọi hướng có `first/last/emitted` riêng; không cộng thời gian nhìn trái vào nhìn phải, không để hướng mạnh hơn che hướng còn lại. Có thể phát nhiều hướng đồng thời sau khi mỗi hướng đủ 2 giây.

Trạng thái mắt: `GAZE_LEFT/RIGHT/UP/DOWN/CENTER/INVALID`; trạng thái đầu: `HEAD_LEFT/RIGHT/UP/DOWN/TILT_LEFT/TILT_RIGHT/NEUTRAL/INVALID`. Các nhãn nội bộ tiếng Việt tiếp tục ánh xạ sang event type và thông báo Student/Teacher hiện có. Khi về giữa hoặc invalid, episode hiện tại kết thúc; lịch sử đã ghi vẫn được giữ để giám thị xem lại.

### Ngưỡng trước/sau

| Tham số | Trước | Sau |
|---|---:|---:|
| Thu baseline / tối thiểu frame | 3s / 15 | 3s / 15 |
| Yaw / pitch / roll | 20° / 15° / 25° | Giữ nguyên số; góc đo bằng PnP |
| Eye H / V | 0.35 / 0.30 blendshape | 0.35 / 0.30 tọa độ iris cục bộ |
| Enter / exit | 1.0 / 0.8 | Giữ nguyên, áp dụng từng hướng |
| Thời gian cảnh báo gaze | 2s cùng hướng | 2s riêng từng hướng |
| YOLO conf / IoU / imgsz | .25 / .45 / 640 | Không đổi |
| Phone/book duration / gap | 450ms / 900ms | Không đổi |
| Cadence gaze / YOLO | 200ms / 250ms | Không đổi |
| Thời gian chờ gaze ở API | Timeout chung mặc định 5s | Tối đa 0.4s, timeout chung của YOLO không đổi |

**Giữ nguyên giá trị số eye scale không có nghĩa hai loại phép đo có độ nhạy vật lý tương đương.** Chưa có calibration dataset đại diện để xác nhận precision/recall hay chọn ngưỡng tối ưu mới. Không giảm ngưỡng nhằm tăng số cảnh báo.

Ngày 25/11 tái hiện được việc API chờ gaze treo làm mỗi frame đợi timeout chung 5s, dù khóa YOLO tại worker đã độc lập. Test mới `BackendGazeBudgetTests` thất bại trước sửa (`TimeoutError`), qua sau giới hạn gaze 0.4s. Đây là budget thời gian riêng cho inference, không phải ngưỡng nhận diện. Gaze chậm được đánh dấu DEGRADED/UNAVAILABLE, không dùng kết quả trễ; baseline đã lưu được khôi phục sau lỗi. YOLO giữ nguyên timeout và policy. Không bảo đảm FPS khi toàn máy/DB/network quá tải.

## Ma trận kiểm thử yêu cầu

| Trường hợp | Kiểm chứng tự động | Giới hạn |
|---|---|---|
| Nhìn thẳng dài | Chuỗi neutral 3 phút không cảnh báo | Dữ liệu tổng hợp |
| Chỉ liếc trái | Delta iris âm, head neutral → đúng nhãn sau 2s | Chưa webcam |
| Chỉ liếc phải | Delta iris dương → đúng nhãn | Chưa webcam |
| Nhìn lên / xuống | Hai trục dấu đối nhau, nhãn tách biệt | Chưa webcam |
| Quay đầu, mắt bù | Hai tín hiệu độc lập, timer độc lập | Chưa webcam |
| Dịch chuyển vị trí | Iris biến đổi tịnh tiến, PnP translation | Chưa chuyển động thật |
| Đổi khoảng cách | Scale iris và projectPoints ở nhiều Z | Intrinsics webcam chưa đo |
| Blink | Xóa smoothing, không dùng lại tọa độ cũ | Blink model chưa đánh giá trên tập người thật |
| Mất mặt | Gaze invalid, giữ face_not_detected theo policy hiện có | Worker thật đã thử ảnh không mặt |
| Ánh sáng thay đổi | Invalid quality không sửa baseline | Chưa thử tăng/giảm sáng vật lý |
| Nhìn lệch liên tục | Đủ 2s mỗi hướng, không cộng thời gian hướng khác | Cadence thực tế có thể tăng độ trễ |
| Trở lại giữa | Xóa episode, lần lệch mới đếm lại | Lịch sử cảnh báo không bị xóa |

Kiểm thử bổ sung: frozen baseline sau timeout/reload/runtime mới; first-write-wins và cách ly attempt; không lộ tọa độ qua session API; status hiển thị khi DEV tắt; lỗi gaze không cản phone/book; dấu trái/phải, nghiêng đầu; PnP template offset và gate tư thế neutral.

## Kết quả chạy và cách lặp lại

Kết quả ngày 18/11 trước chỉnh gate offset cuối cùng: bộ backend 212 test, **211 PASS + 1 SKIP**; hình học **9 PASS**; Chrome **7 PASS**; PostgreSQL **4 PASS**. Sau bổ sung iris fixture và banner deduplication: 40 regression/integration + 9 geometry PASS; E2E calibration chạy lại PASS. Kết quả kiểm tra bản cuối ngày 25/11 được bổ sung cuối báo cáo.

Skip: ảnh thẻ sinh viên riêng tư cần `STUDENT_CARD_TEST_IMAGE`, không tự sử dụng dữ liệu cá nhân để chạy test.

Từ thư mục `backend`:

```powershell
.\.venv\Scripts\python.exe -B -m unittest tests.test_gaze_regressions tests.test_local_worker_policy tests.test_live_proctor_pipeline tests.test_worker_isolation tests.test_proctor_adapters tests.test_proctor_alerts tests.test_monitoring_reports tests.test_face_recognition tests.test_face_phase2 tests.test_face_embeddings tests.test_face_dataset_collection -q
.\.venv-proctor\Scripts\python.exe -B -m unittest tests.test_gaze_geometry -q
$env:PROCTOR_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe scripts/release_qa_runtime.py run python -B -m unittest tests.test_proctor_postgres -q
```

PostgreSQL test có guard tên DB QA. Test migration mới dùng schema riêng trong transaction rồi rollback; kiểm tra upgrade, first-write-wins, FK cascade và downgrade. DB QA cũ có drift `0024` nhưng đã có `class_recordings`: chạy upgrade toàn chuỗi bị DuplicateTable ở migration 0025; không xóa bảng hay stamp để bỏ qua. Migration 0027 đã áp dụng thành công trên **DB development localhost đang ở 0026**, và được test riêng trong schema QA. DB ngoài máy phát triển cần chạy migration trước khởi động phiên bản mới.

Từ repo root, với frontend QA đang chạy:

```powershell
$env:AI_PROCTO_DIST_DIR='.next-gaze-qa'
npx next dev --turbopack -p 3101
# Trong terminal thứ hai:
$env:PLAYWRIGHT_CHANNEL='chrome'
$env:PLAYWRIGHT_BASE_URL='http://localhost:3101'
npx playwright test tests/e2e/exam-experience.spec.ts tests/e2e/monitor-alert-feed-compact.spec.ts --grep 'neutral gaze calibration|Student warnings|AI incident|recorded gaze|exact gaze|teacher feed and detail' --workers=1
npx tsc --noEmit --incremental false
```

TypeScript hiện bị chặn bởi lỗi có sẵn `components/auth/LoginForm.tsx:60`: `number` không gán được cho `Timeout`. File đăng nhập giữ nguyên. Không báo build/TypeScript xanh. ESLint kiểm tra file giao diện thay đổi không có error; trang attempt có các cảnh báo hook dependency có sẵn.

Worker thật ngày 18/11: 19 frame ảnh montage có sẵn đi qua HTTP, SQLite, WebSocket; `object_phone` và `face_not_detected` đến Teacher và Student. Probe 20 request: median 103.8ms, p95 131.4ms, max 514.2ms. Montage chứa nhiều đối tượng/annotation; nhãn phone không chứng minh phát hiện đúng điện thoại. Đây là kiểm tra transport và bảo toàn pipeline, không phải đánh giá YOLO accuracy.

Đã xem ảnh chụp UI từ Playwright: banner có nội dung đầy đủ ở viewport 390px và 1440px, không cần DEV panel. Dữ liệu camera của E2E là canvas tổng hợp; thư mục ảnh QA có thể bị Playwright thay thế khi chạy lại một test riêng.

### Kiểm tra bản cuối ngày 25/11

| Kiểm tra | Kết quả |
|---|---|
| Backend đầy đủ theo lệnh trên | 214 test: **213 PASS, 1 SKIP**, 94.981s |
| Geometry / MediaPipe worker environment | **9 PASS**, 1.003s |
| PostgreSQL QA | **4 PASS**, 1.536s |
| E2E Chrome | **7 kịch bản PASS** sau chạy lại riêng Teacher; lần chạy nhóm có 6 PASS + 1 timeout khi `page.goto`, trước các assertion; chạy lại Teacher 11.7s PASS, không sửa test hay tăng timeout |
| Worker thật qua HTTP/DB/WS | **1 PASS**, 17 frame ảnh có sẵn; phone + face absence đến Student/Teacher, 8.266s |
| TypeScript | FAIL duy nhất tại `LoginForm.tsx:60`, lỗi `number`/`Timeout` có sẵn, không sửa auth |
| ESLint ba component/hook gaze | PASS, 0 error và 0 warning |
| Diff whitespace và phạm vi | `git diff --check` sạch; YOLO runtime và LoginForm không đổi |
| Migration local development | Đã xác nhận DB ở **0027_gaze_baseline**, 47 bảng; đúng Alembic head |

Mô hình thật trên chân dung Grace Hopper đi kèm matplotlib: yaw/pitch/roll PnP `(1.3793, −15.7296, −2.5999)`, reference MediaPipe `(−0.1750, −6.0558, −3.1027)`. Adapter nhận lặp phép đo này ở cadence tổng hợp 200ms: baseline READY, chỉ có `BINH_THUONG`. Đây là kiểm tra offset và kết nối contract, không phải phiên webcam hay bằng chứng accuracy trên nhiều người.

## File bổ sung/chỉnh sửa trong yêu cầu này

| Nhóm | File |
|---|---|
| Geometry và worker contract | `backend/proctor_worker/gaze_detector.py`, `protocol.py` |
| Baseline, phân loại, temporal | `backend/app/proctoring/local_worker.py`, `adapters.py`, `local_policy.py`, `baseline_store.py` |
| Persistence/API | `backend/app/models/entities.py`, `backend/app/api/v1/proctor_alerts.py`, `backend/alembic/versions/0027_gaze_baseline.py` |
| Student | `components/proctoring/useProctorInput.ts`, `GazeCalibrationStatus.tsx`, `GazeCalibrationPanel.tsx`, `app/student/attempts/[id]/page.tsx` |
| Backend tests | `backend/tests/test_gaze_geometry.py`, `test_gaze_regressions.py`, `test_live_proctor_pipeline.py`, `test_local_worker_policy.py`, `test_worker_isolation.py`, `test_proctor_postgres.py`, `test_teacher_results.py` (fixture) |
| E2E và tài liệu | `tests/e2e/exam-experience.spec.ts`, `backend/proctor_worker/README.md`, báo cáo này |

Các thay đổi cảnh báo/lưu lịch sử từ đợt trước vẫn được giữ. Không sửa weights hay `yolo_runtime/detect.py`. SHA256 model YOLO vẫn là `A9C21C724C63EC38B97D4F36725C46D08A58CB88BBC653CE05077C20CBC3EDC3`. Ba file chỉnh trước bởi người dùng (`DEV_ACCOUNTS.md`, `AttemptCollection.tsx`, `student-exam-status.spec.ts`) giữ nguyên hash đã ghi ở báo cáo trước. Không sửa auth, Face Verification, OCR, điểm thi hoặc quy trình nộp bài.

## Phần cần xác minh bằng webcam thật

Chưa truy cập webcam vật lý. Cần thử ít nhất các hướng ở bảng trên, người đeo kính, mí nhỏ, camera trên/dưới màn hình, nguồn sáng thay đổi và những khoảng cách thực tế. Giữ neutral đến khi banner thành công, sau đó thử từng hướng 3–5 giây và quay lại giữa; đối chiếu nhãn Student/Teacher. Kiểm tra đồng thời điện thoại/sách để xác nhận toàn pipeline trên camera đang dùng.

Baseline khóa theo lượt thi: đổi camera hoặc đổi góc đặt camera sau hiệu chuẩn có thể làm mốc không còn phù hợp; không tự reset để tránh học tư thế nhìn lệch. Cần quy trình có giám thị nếu muốn hiệu chuẩn lại trong tương lai. Dữ liệu baseline chỉ là các số, không ảnh; bảng gắn FK attempt và xóa theo attempt. Bộ đếm temporal vẫn trong RAM, nên triển khai nhiều API process cần định tuyến nhất quán theo lượt thi. Một native gaze task treo có thể cần restart worker, nhưng không chiếm khóa YOLO.

Quality gates không bảo đảm phát hiện mọi kiểu che mắt hay landmark sai có vẻ hợp lệ. Intrinsics và template PnP xấp xỉ, ngưỡng iris chưa được xác nhận trên tập webcam đại diện. Không suy rộng các test tổng hợp thành độ chính xác chống gian lận thực tế.
