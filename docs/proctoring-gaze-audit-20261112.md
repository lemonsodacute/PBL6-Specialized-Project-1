# Báo cáo kiểm tra và sửa AI proctoring — 12–18/11/2026

Nhánh lúc bắt đầu: `fix/calibrated-gaze-directions-20261110`. Khi tiếp tục ngày 18/11/2026, workspace đã ở `fix/api-network-error-diagnostics-20261117` (HEAD `c121bda`); giữ nguyên nhánh và các thay đổi API mới của người dùng, không checkout/reset. Các thay đổi proctoring vẫn ở working tree, chưa commit.

Đã sửa các lỗi logic tái hiện được trong calibration, phân loại mắt/đầu, chất lượng dữ liệu, thời gian duy trì hướng, lưu lịch sử và hiển thị cảnh báo. Không đổi trọng số/model, chính sách YOLO, YuNet/SFace, OCR, xác thực, chấm điểm hoặc nộp bài. Chưa kiểm thử webcam vật lý; không coi các test mô phỏng là bằng chứng độ chính xác ngoài thực tế.

## 1. Root Cause Report

Các dòng dưới đây tham chiếu phiên bản sau sửa; nguyên trạng trước sửa có thể đối chiếu bằng `git diff` trên các tệp tương ứng.

| Lỗi | Bằng chứng trước sửa | Thay đổi và vị trí |
|---|---|---|
| BUG-01: ngẩng đầu giả | Calibration chỉ loại blink, không loại tư thế lệch. 16 frame/3 giây với pitch −30° trở thành baseline; nhìn thẳng pitch 0° tạo độ lệch +30° và `NGUA_LEN_TREN`. Test `test_starting_bent_down_cannot_make_neutral_look_like_head_up` FAIL trước sửa. | Giới hạn tư thế nhận baseline, kiểm tra độ ổn định và đủ mẫu liên tục; median. `backend/app/proctoring/local_worker.py:158`. |
| BUG-01/04: pose không hợp lệ | SVD của ma trận zero/singular vẫn có thể tạo ma trận quay hợp lệ. Code chỉ kiểm tra determinant sau SVD. Test zero, singular, anisotropic và shape 3×3 không bị từ chối trước sửa. | Kiểm tra shape 4×4, finite, hàng affine, singular values, scale ratio và reflection trước khi dùng pose. `backend/proctor_worker/gaze_detector.py:10`. |
| BUG-01/04: thiếu dữ liệu mắt | Khi thiếu blendshapes, adapter quay về ngưỡng pitch tuyệt đối và iris ratio, bỏ calibration. Test pose +25° không có dữ liệu mắt tạo cảnh báo trước sửa. | Không phân loại hướng khi thiếu mắt/blink/pose hợp lệ; presence vẫn hoạt động. `backend/app/proctoring/local_worker.py:129`. |
| BUG-02: sai dấu mắt trái/phải | `eyeLookOutLeft + eyeLookInRight` được gán dấu dương và nhãn phải, trong khi đây là chuyển động về trái theo phía người được quan sát; yaw đã dùng quy ước phía sinh viên. Test các cặp blendshape tái hiện dấu ngược. | Thống nhất dấu mắt ngang với yaw: dương = phải của sinh viên. Không đảo theo CSS preview. `backend/proctor_worker/gaze_detector.py:33`. |
| BUG-02/03: mắt thật bị triệt tiêu | Cộng yaw/20 với eye_h/.35, pitch/15 với eye_v/.30. Ví dụ pitch +6°, eye_v −.4 cho −.933, chưa vượt ngưỡng mặc dù mắt riêng đã vượt ngưỡng. Test hướng xuống FAIL trước sửa. | Tính từng tín hiệu độc lập, chọn bằng chứng mạnh nhất; không cộng độ đầu với điểm blendshape. Giữ nguyên các scale. `backend/app/proctoring/local_worker.py:206`. |
| BUG-01/04: hướng cũ lúc blink/mất mặt | `gaze_last_eyes` được dùng lại lúc blink và không xóa khi mất mặt. Một liếc ngắn rồi nhắm mắt nhiều frame có thể hoàn thành 2 giây cảnh báo. Hai test blink/mất mặt FAIL trước sửa. | Xóa smoothing, hướng, mẫu pose và trạng thái phục hồi khi dữ liệu không dùng được; không điền hướng cũ vào frame mới. |
| BUG-01/04: nối thời gian hai hướng | TemporalPolicy chỉ khóa theo `head_turned`/`gaze_away`. 1,8 giây cúi đầu rồi một frame ngẩng đầu tại 2,0 giây có thể phát `NGUA_LEN_TREN` ngay. Test chuyển hướng FAIL trước sửa. | Trạng thái còn lưu nhãn hướng; đổi hướng phải tích lũy lại đủ 2 giây. `backend/app/proctoring/adapters.py:124`. |
| Lịch sử/hiển thị sai hướng | DB gộp mọi hướng cùng event_type trong cooldown và ghi đè message; Student Map theo event_type giữ dòng cũ cuối cùng; Teacher `eventLabel()` ưu tiên tên chung trước message. | DB chỉ gộp cùng metadata.label; Student giữ từng hướng và ưu tiên dòng mới; Teacher dùng message cụ thể cho local_gaze. `backend/app/services/proctor_events.py:140`, `components/proctoring/StudentWarnings.tsx:107`, `lib/proctoring.ts:36`. |
| Gaze treo chặn YOLO | Worker dùng một `busy` cho cả hai module; MediaPipe thread không có deadline. Test giữ gaze bằng threading.Event khiến request object_detection nhận 429. | Khóa YOLO riêng, task gaze single-flight có deadline 1,5 giây, không dùng kết quả trễ cho frame mới. Cả `/infer?module=gaze` và `both` có regression test. `backend/proctor_worker/main.py:125`. |

Trước sửa: 7/9 test regression mới thất bại; bộ geometry có 3 test method thất bại (6 assertion/subtest failures), trong khi test góc quay biết trước đã PASS; test isolation trả 429 thay vì 200. Đây là bằng chứng lỗi code, không phải chẩn đoán toàn bộ các lần báo sai từ webcam của người dùng: không có log/video được gắn nhãn của những lần đó.

### Quy ước hình học

Giữ công thức Euler Z-Y-X sau đổi basis `diag(1,-1,-1)`. Trong không gian metric của MediaPipe, mặt chuẩn hướng +Z; Rx dương làm pháp tuyến hướng xuống (−Y). Pitch trả về có dấu ngược Rx, nên pitch dương là ngẩng lên. Ry dương hướng sang phải của ảnh gốc, tức trái của sinh viên; yaw sau đổi basis là âm. Các phép quay đơn và phối hợp, kể cả uniform scale 1,2, được kiểm thử.

MediaPipe cung cấp transform canonical→observed, landmarks và blendshape coefficients; coefficients không phải góc nhìn hoặc độ tin cậy gian lận. Tham khảo [Face Landmarker](https://developers.google.com/edge/mediapipe/solutions/vision/face_landmarker), [MediaPipe Face Geometry](https://github.com/google-ai-edge/mediapipe/blob/master/mediapipe/modules/face_geometry/libs/geometry_pipeline.cc) và quy ước tên tương ứng [ARKit blendshapes](https://developer.apple.com/documentation/arkit/arfaceanchor/blendshapelocation?language=objc). Ánh xạ tên đã có test tổng hợp; vẫn cần người dùng xác nhận trái/phải với camera thật.

Canvas trong `useProctorInput.ts:61` gọi `drawImage` trực tiếp, không mirror. CSS preview của một số màn hình có `scaleX(-1)`; nó không ảnh hưởng pixel gửi backend. Trái/phải của cảnh báo luôn tính theo phía sinh viên, không theo vị trí trên ảnh.

## 2. Pipeline thực tế

```mermaid
flowchart LR
  A[Student Webcam] --> B[useProctorInput: JPEG canvas]
  B --> C[FastAPI camera_frame]
  C --> D[AdapterRuntime theo attempt]
  D --> E[LocalWorkerAdapter /infer]
  E --> F[YOLO child]
  E --> G[MediaPipe gaze task]
  F --> H[RawPrediction]
  G --> I[Quality / calibration / median / hướng]
  I --> H
  H --> J[TemporalPolicy]
  J --> K[proctor_events.ingest / DetectionEvent]
  K --> L[Commit / WebSocket Teacher]
  K --> M[Warnings API / Student poll]
```

| Giai đoạn | Input → output; cadence, trạng thái và rủi ro |
|---|---|
| Webcam/capture | Reuse MediaStream của bài thi; canvas rộng tối đa 640 px, giữ aspect ratio; JPEG quality .75; không đưa frame vào React state hoặc lưu file. Video chưa ready thì bỏ lượt. Browser single-flight, chu kỳ mục tiêu 200 ms lấy từ capabilities; timeout HTTP 15 s. Tần suất thật ≤5 Hz và giảm theo inference/network/DB; không khẳng định webcam thực đạt 5 Hz. |
| Transport | Capabilities tải lại mỗi 60 s; lỗi capabilities retry 5 s. Frame lỗi dùng backoff 2–30 s; camera session chưa commit được retry; attempt inactive dừng capture. Backoff làm đứt continuity một cách có chủ ý. |
| Backend API | Kiểm tra quyền/attempt/session/camera, JPEG/PNG ≤1 MiB và ≤2 triệu pixel; timestamp do server nhận frame tạo. Recheck trạng thái thi trước commit. `processed` là ack transport, không phải khẳng định cả hai model thành công. |
| AdapterRuntime | Adapter và TemporalPolicy riêng cho từng attempt/provider; tối đa 32 attempt đang xử lý, 128 session adapter, cleanup idle >120 s. Các provider được duyệt tuần tự; YOLO mục tiêu 250 ms, gaze 200 ms. Mỗi adapter có timeout 5 s mặc định. Lỗi một adapter loại bỏ state của nó; adapter còn lại vẫn được gọi. |
| Worker | YOLO nằm trong child riêng, warmup một lần; child deadline 6 s, timeout/cancellation ngắt child để tránh lẫn response giữa frame. Gaze chạy thread, response deadline mới 1,5 s; tối đa một task gaze đang chạy; late result không trả cho frame tiếp theo. Khóa object không bị giữ khi chờ gaze, kể cả module=both. Không có giả định native thread có thể bị kill. |
| Gaze | Trả status, face presence, pose, eye_h/v, blink, tracking_valid, quality_reason. Không thấy mặt → chỉ `KHONG_THAY_MAT` trong module gaze. Có mặt nhưng dữ liệu kém → không có direction event. Multiple people của YOLO vẫn độc lập. |
| Normalization | YOLO giữ label/confidence/bbox và chọn ≥2 person cho multiple_people. Gaze chỉ phân loại sau baseline hợp lệ, đủ mẫu phục hồi, median và hysteresis. Raw worker `raw_status` là chẩn đoán legacy; không quyết định cảnh báo backend. |
| TemporalPolicy | Gaze/face absence: ≥2.000 ms, gap ≤600 ms; direction phải giữ cùng nhãn. Neutral/unknown/mất mặt ngắt direction state. YOLO giữ nguyên duration/gap/confidence/absence reset. Một incident liên tục chỉ phát một lần, trừ nâng severity do confidence. |
| Persistence | Receipt external_id chống retry; khóa attempt chống race; chỉ gộp record NEW trong cooldown 15 s. Gaze còn phải trùng metadata.label. Cùng incident không tăng count; tái diễn tăng count; đổi hướng tạo record khác. Không sửa bản ghi có quyết định của giảng viên. |
| Student/Teacher | Student poll 2 s, timeout 8 s; acknowledge theo id:occurrence_count giữ trong sessionStorage qua reload. Các hướng khác nhau được giữ riêng, danh sách có scroll. Teacher nhận change sau commit qua WebSocket; fallback refresh 15 s khi disconnect. Cả feed/detail dùng tên hướng cụ thể. |

YOLO/gaze vẫn dùng chung CPU, mạng và backend. Tách khóa không tạo ra đảm bảo real-time khi CPU quá tải. Gaze chậm có thể tăng thời gian round-trip của frame; gap quá ngưỡng vẫn reset thay vì ghép dữ liệu thiếu để tạo cảnh báo.

## 3. Calibration, lọc chất lượng và thông số trước/sau

| Thông số | Trước | Sau / lý do |
|---|---|---|
| Yaw / pitch / roll scale | 20° / 15° / 25° | Giữ nguyên. |
| Eye horizontal / vertical scale | .35 / .30 | Giữ nguyên; đây là đơn vị score. |
| Entry / exit | 1.0 / .8, một boolean chung | Giữ số, áp dụng theo nhãn; nhãn mới phải >1.0. |
| Kết hợp mắt/đầu | Cộng hai tín hiệu đã chuẩn hóa | So sánh bằng chứng riêng; tránh triệt tiêu và cộng hai tín hiệu yếu thành một tín hiệu mạnh. |
| Chuyển giữa hai trục đang mạnh | Chọn max mỗi frame | Ưu tiên hướng hiện tại nếu còn ≥.8; hướng khác phải >max(1.0, hướng hiện tại×1.15). |
| Smoothing | Trung bình 5 mẫu | Median 3 mẫu: chống spike và giảm độ trễ. Cần đủ 3 mẫu trước phân loại. |
| Calibration | ≥3 s và ≥15 mẫu không blink | Giữ số; chỉ nhận dữ liệu hợp lệ và gần trung tính; gap >.6 s, blink, mất mặt/dữ liệu reset cửa sổ đang thu. |
| Giới hạn nhận baseline | Không có | abs(yaw)≤18°, abs(pitch)≤12°, abs(roll)≤15°, abs(eye_h)≤.25, abs(eye_v)≤.22. |
| Ổn định baseline | Median không kiểm tra motion | Độ rộng phân vị xấp xỉ 10–90% ≤6° từng góc và ≤.12 từng eye score; sau đó median từng trục. |
| Trạng thái calibration | Chỉ có baseline None/có | COLLECTING; READY; NEEDS_NEUTRAL sau 15 s chưa có baseline. Sau đó vẫn có thể thu mẫu trung tính để phục hồi. Không tự lấy baseline lệch cho đủ thời gian. |
| Blink | Trung bình hai mắt >.5, giữ mẫu mắt trước | max hai mắt >.5; không phân loại hướng trong frame blink; xóa trạng thái để không tạo bằng chứng giả. |
| Matrix quality | SVD + determinant | 4×4 finite, affine row, singular value ≥1e−6, max/min scale≤1.1, không reflection. |
| Landmark quality | Chỉ cần có face và matrix | ≥478 điểm finite; key face/eye points trong ảnh; bề rộng mỗi mắt ≥8 px; iris projection trong [−.15,1.15]. |
| Binocular quality | Trung bình hai mắt | Đủ 10 score mắt/blink, mỗi score finite trong [0,1]; chênh hai mắt ≤.35 khi không blink. |
| Pose sử dụng | Không giới hạn riêng cho quality | abs(yaw/pitch/roll)≤60°; bước nhảy >25° ngắt tracking và đợi phục hồi. |
| Một khuôn mặt | num_faces=1 không biết có mặt thứ hai | num_faces=2; chỉ dùng gaze khi nhận đúng một mặt. Không đổi detector/policy multiple_people của YOLO. |
| Thời gian / gap hướng | 2 s / 600 ms | Giữ nguyên, bổ sung điều kiện cùng nhãn. |

Các giới hạn quality mới là guardrails kỹ thuật được test bằng dữ liệu tổng hợp, chưa phải ngưỡng được tối ưu trên tập webcam đại diện. Camera đặt lệch nhẹ được baseline bù; lệch quá giới hạn có thể giữ NEEDS_NEUTRAL. Blink reset có thể trì hoãn calibration/alert nếu chớp mắt thường xuyên. Không tự nới ngưỡng để “chạy đủ test”.

DEV log và sample response bổ sung eye_h/v, blink, tracking_valid, quality_reason, calibration_status, calibration_frames, baseline và direction; không lưu ảnh/video, token hoặc định danh sinh viên.

## 4. Regression Report

Kết quả chạy thực tế trên Windows: backend, geometry và Chrome được tái kiểm ngày 18/11/2026 trên nhánh hiện tại; PostgreSQL/worker thật và build là các lượt chạy ngày 12/11/2026. Không đánh đồng kết quả lịch sử với kiểm tra dịch vụ đang chạy hôm nay.

| Hạng mục | Kết quả | Phạm vi |
|---|---|---|
| Backend regression cuối | **204 PASS, 1 SKIPPED / 205 test** | Chạy ngày 18/11 trong 95,836 s: Gaze, worker isolation, adapters, HTTP→SQLite DB→Student API/Teacher WS, alerts/review/report, Face Verification và face-related suites. Có riêng ca phone-only và book-only với mắt trung tính. |
| Geometry trong .venv-proctor | **5 PASS** | Góc quay đơn/phối hợp, matrix sai, tên blendshape, blink một mắt, landmarks thiếu, hai mặt, thiếu matrix/scores. |
| PostgreSQL QA riêng | **3 PASS** | Commit/rollback LISTEN/NOTIFY, lifecycle observer, JSON label aggregation trái/phải và tái diễn cùng hướng. |
| Worker thật qua HTTP | **1 PASS** | 21 frame ảnh montage có sẵn → raw cell phone + face absence → DB, Student warnings và Teacher WS. Không phải camera thật hoặc đánh giá precision của YOLO. |
| Chrome E2E cảnh báo | **6 PASS** | Điện thoại+hướng mắt, các hướng khác nhau, acknowledge/reload, browser signal delivery, mobile/dark mode, tên hướng Teacher feed/detail. HTTP/media đầu vào của browser test là fixture. |
| ESLint tệp frontend thay đổi | **PASS, 0 lỗi, 1 warning** | Warning dependency `pending` trong useCallback đã có trong cấu trúc hook trước sửa. |
| `npx tsc --noEmit --incremental false` | **FAIL ngoài phần sửa** | `components/auth/LoginForm.tsx:60`: number không gán được vào Timeout. Tệp này không thay đổi so với HEAD; không sửa xác thực theo ràng buộc. |
| `npm run build` | **FAIL ở kiểm tra type** | Next compile thành công (30,4 s), sau đó cùng lỗi LoginForm. Có các lint warning sẵn có ở những module khác. |
| Webcam vật lý / kính / camera lệch | **SKIPPED — chưa thực hiện** | Không truy cập hoặc thu hình webcam; chưa có dữ liệu đồng ý và được gắn nhãn. |

Test skip trong backend là regression dùng ảnh thẻ riêng, yêu cầu `STUDENT_CARD_TEST_IMAGE`; không dùng ảnh thẻ của người dùng để lấp test.

Các lần chạy trung gian được phân biệt với kết quả cuối:

- Lần đầu Playwright không chạy được browser mặc định; chạy lại bằng `PLAYWRIGHT_CHANNEL=chrome` có sẵn.
- Ngày 18/11, `npm run dev` bị chặn trước khi chạy test vì Docker Desktop/Redis chưa chạy. Khởi động trực tiếp Next.js ở localhost:3101 rồi đặt `PLAYWRIGHT_BASE_URL` để kiểm thử UI với API mô phỏng, không cần SFU/Redis: **6 PASS trong 57,5 s**. Đã dừng server và khôi phục `next-env.d.ts`, `tsconfig.json`. Bộ kiểm tra phê duyệt tự động chặn xóa cache với lý do “blocked by policy”; cache `.next-gaze-qa` được giữ cục bộ, thêm vào `.git/info/exclude`, không commit. Không sửa cấu hình hạ tầng.
- Hai test Student cũ tìm `role=alert`/nút đóng từng cảnh báo, trong khi component trước sửa đã là `role=dialog` với nút “Đã hiểu”. Đã sửa test theo UI đang dùng và kiểm tra lại hành vi, không đổi workflow thi.
- Một test review lấy notification đầu tiên theo recipient, có thể trúng notification mới chưa đọc. Đã chọn đúng related_proctor_event_id của sự kiện vừa review; không sửa logic thông báo.
- Lần chạy PostgreSQL ban đầu gặp fixture QA hết hạn (`ATTEMPT_INACTIVE`). Đã tạo fixture mới trong DB có tên được guard `ai_procto_release_qa_<hex>`, rồi cả ba test PASS. Không dùng DB sản xuất.
- Lần grep rộng còn chạy `device entry shows initial fullscreen requirement only after preflight, not an exit warning` và FAIL vì không tìm thấy fullscreen dialog. Không sửa luồng fullscreen ngoài phạm vi; sáu test cảnh báo trên là danh sách chọn chạy cuối, không tuyên bố toàn bộ E2E PASS.
- Test timeout dùng deadline 30 ms để ép nhánh lỗi; lượt kiểm tra request phục hồi đã trả về deadline thực tế 1,5 s để tránh thất bại ngẫu nhiên khi build đang chiếm CPU. Bản cuối cả hai nhánh gaze-only/both PASS.

### Mapping các ca TEST-01…12

| Ca | Bằng chứng tự động | Kết quả |
|---|---|---|
| 01 điện thoại + nhìn thẳng | `test_phone_alone_and_neutral_eyes_produce_only_phone`: chỉ object_phone trong DB và warnings API | PASS mô phỏng |
| 02 sách + nhìn thẳng | `test_book_alone_and_neutral_eyes_produce_only_book`: chỉ object_book trong DB và warnings API | PASS mô phỏng |
| 03 trái kéo dài | Nine-direction unit suite; consecutive-left/right HTTP; Student/Teacher E2E | PASS mô phỏng |
| 04 phải kéo dài | Như trên, kiểm tra metadata, message và hai API | PASS mô phỏng |
| 05 nhìn xuống | Eye_v −.4 với pitch +6° vẫn `LIEC_XUONG_DUOI`, không phải ngẩng | PASS mô phỏng |
| 06 ngẩng thật | Pitch +22° sau baseline trung tính; đủ duration ≥2.000 ms; đúng message | PASS mô phỏng |
| 07 che mặt | tracking_valid=false / thiếu landmark / matrix sai không có head-up, YOLO vẫn lưu vật thể | PASS dữ liệu lỗi mô phỏng; occlusion vật lý chưa test |
| 08 không thấy mặt | Face absence 2 giây, không tạo gaze; có cả test real worker với montage không có mặt sử dụng được | PASS logic/transport |
| 09 điện thoại + liếc trái | HTTP DB warnings và Teacher feed có hai event độc lập | PASS mô phỏng |
| 10 trung tính nhiều phút | 900 frame×200 ms = 3 phút và spike một frame không tạo alert | PASS timeline tổng hợp, không phải đo 3 phút webcam |
| 11 kết thúc/tái diễn | New incident ID và occurrence count; static phone không spam; acknowledge/reload | PASS |
| 12 gaze timeout | Thread bị giữ vẫn cho YOLO HTTP200; late gaze không dùng lại; backend lưu phone/book khi riêng gaze timeout | PASS |

### Lệnh tái chạy

Từ `D:\ChauAnh\PBL6 new\backend`:

```powershell
.\.venv\Scripts\python.exe -B -m unittest tests.test_gaze_regressions tests.test_local_worker_policy tests.test_live_proctor_pipeline tests.test_worker_isolation tests.test_proctor_adapters tests.test_proctor_alerts tests.test_monitoring_reports tests.test_face_recognition tests.test_face_phase2 tests.test_face_embeddings tests.test_face_dataset_collection -q
.\.venv-proctor\Scripts\python.exe -B -m unittest tests.test_gaze_geometry -q
```

PostgreSQL: chỉ dùng runtime QA riêng đã provision; tạo fixture mới nếu fixture cũ hết hạn. File fixture chứa token nằm trong `backend/private`, không commit hoặc in nội dung:

```powershell
.\.venv\Scripts\python.exe -B scripts/release_qa_runtime.py run python -B scripts/proctoring_e2e_fixture.py
$env:PROCTOR_POSTGRES_TESTS='1'
.\.venv\Scripts\python.exe -B scripts/release_qa_runtime.py run python -B -m unittest tests.test_proctor_postgres -q
Remove-Item Env:PROCTOR_POSTGRES_TESTS
```

Worker thật (khởi động worker ở terminal riêng trước):

```powershell
.\.venv-proctor\Scripts\python.exe -B -m proctor_worker
# Terminal backend khác:
.\.venv\Scripts\python.exe -B -m scripts.proctor_worker_probe
$env:PROCTOR_WORKER_HTTP_TESTS='1'
.\.venv\Scripts\python.exe -B -m unittest tests.test_local_worker_http -q
Remove-Item Env:PROCTOR_WORKER_HTTP_TESTS
```

Từ thư mục gốc:

```powershell
$env:PLAYWRIGHT_CHANNEL='chrome'
npx playwright test tests/e2e/exam-experience.spec.ts tests/e2e/monitor-alert-feed-compact.spec.ts --grep 'Student warnings|AI incident|recorded gaze|exact gaze|teacher feed and detail' --workers=1
npx eslint components/proctoring/StudentWarnings.tsx lib/proctoring.ts tests/e2e/exam-experience.spec.ts tests/e2e/monitor-alert-feed-compact.spec.ts
npx tsc --noEmit --incremental false
npm run build
```

Nếu `npm run dev` yêu cầu Docker/Redis chưa có, riêng sáu test UI dùng API/media mô phỏng có thể chạy với Next.js trực tiếp. Terminal gốc thứ nhất: `$env:AI_PROCTO_DIST_DIR='.next-proctor-qa'; npx next dev --turbopack -p 3101`. Terminal thứ hai: đặt `$env:PLAYWRIGHT_BASE_URL='http://localhost:3101'`, `$env:PLAYWRIGHT_CHANNEL='chrome'` rồi chạy lệnh Playwright trên. Cách này chỉ kiểm thử giao diện, không xác nhận SFU, ghi hình hoặc dịch vụ backend thật.

## 5. YOLO Safety Report và đo thực tế

- `best.pt` SHA-256 trước/sau giống nhau: `A9C21C724C63EC38B97D4F36725C46D08A58CB88BBC653CE05077C20CBC3EDC3`.
- `backend/proctor_worker/yolo_runtime/detect.py` và `backend/app/proctoring/local_policy.py` không sửa. YOLO giữ imgsz=640, conf=.25, iou=.45, max_det=100, CPU.
- Phone/book: confidence .25, nâng HIGH từ .60, duration450ms, gap900ms, absence_reset500ms. Smartwatch/headphone/multiple_people policy cũng không đổi.
- Khởi động thật: `yolo=READY`, model_loaded=true, device=cpu; gaze=UNCALIBRATED là trạng thái worker stateless, không phải lỗi baseline của attempt.
- Probe 20 request `both` trên montage 640×640 có sẵn: median117,5ms, p95 227,1ms, max691,1ms. Đây là round-trip worker, không phải end-to-end browser FPS và không phải load test nhiều sinh viên.
- Raw responses có `cell phone`, `person`, `smartwatch`; thêm hai montage khác cũng có `cell phone`. Không có `book` trên các montage đã thử. Đường truyền book có test tổng hợp, nhận diện book trên ảnh/webcam hợp lệ chưa xác nhận.
- Montage đã có annotation và chủ yếu là smartwatch; `cell phone` output trên đó chỉ chứng minh worker/transport không mất nhãn, **không chứng minh phát hiện điện thoại đúng**. Không dùng nó để suy ra precision/recall hay chỉnh YOLO.
- Ảnh chân dung public Grace Hopper đi kèm matplotlib: tracking_valid=true, yaw≈−.175°, pitch≈−6.056°, roll≈−3.103°, eye_h≈−.133, eye_v≈.080, blink=false. Đây chỉ là sanity check frame hợp lệ không bị chặn toàn bộ.

## 6. Checklist webcam Windows — chưa chạy

Chỉ bắt đầu khi người sử dụng webcam đồng ý. Dùng bài thi QA có require_camera; không bật ghi hình, không xuất ảnh hoặc video. Dùng logger số và quan sát Student/Teacher.

Terminal worker, thư mục backend:

```powershell
$env:PROCTOR_DIAGNOSTICS='true'
.\.venv-proctor\Scripts\python.exe -B -m proctor_worker
```

Terminal backend khác, môi trường development/test phù hợp:

```powershell
$env:PROCTOR_MODEL_ENABLED='true'
$env:PROCTOR_DIAGNOSTICS='true'
$env:PROCTOR_GAZE_CALIBRATION='true'
.\.venv\Scripts\python.exe -B -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Khởi động frontend bình thường. Không đặt service key vào frontend. Nếu dùng DB QA/port8001, chạy backend qua `release_qa_runtime.py run` và dùng frontend được cấu hình trỏ đúng QA API.

1. Kiểm tra worker READY và từng frame có `worker_observation` của cả YOLO/gaze. Đo timestamp thực, không lấy số FPS từ giá trị cấu hình.
2. Nhìn trung tâm màn hình, một mặt đủ sáng. Chờ log `calibration_status=READY`, ≥15 mẫu và ≥3 giây hợp lệ. Nếu NEEDS_NEUTRAL, kiểm tra góc camera, mắt kính/phản sáng và quality_reason; không tiếp tục kết luận gaze “không phát hiện” khi chưa READY.
3. Nhìn trung tính 3–5 phút, đọc câu hỏi và di chuyển mắt ngắn bình thường. Ghi số event/hướng; không được tự báo PASS nếu chưa kiểm tra Teacher feed và DB/API.
4. Giữ đầu thẳng, lần lượt liếc trái/phải/lên/xuống 3–5 giây; trở lại giữa 2 giây giữa các lần. Lặp mỗi hướng ba lần. Đối chiếu theo trái/phải của chính sinh viên; preview mirror không đổi nhãn.
5. Quay đầu trái/phải, cúi, ngẩng, nghiêng; giữ mỗi tư thế 3–5 giây. Kiểm tra ngẩng thật vẫn có cảnh báo sau thời gian duy trì, nhìn xuống không bị đổi thành ngẩng.
6. Chớp mắt, nhắm một mắt, mất mặt 1 giây rồi >2 giây; trở lại mặt rõ. Không được tạo hướng từ mẫu cũ; lần mất mặt dài chỉ thêm face_not_detected trong module gaze.
7. Đưa điện thoại, rồi sách, bên cạnh mặt khi nhìn thẳng. Kiểm tra YOLO raw detections trước khi chẩn đoán adapter. Không có raw book/phone thì không kết luận lỗi TemporalPolicy.
8. Cho vật che một phần mắt/mặt; ghi quality_reason và số liệu pose. Nếu model vẫn trả landmark hợp lý nhưng sai, cần thu mẫu được đồng ý riêng để cải thiện quality gating; không coi kiểm tra hình học hiện tại là bộ phát hiện occlusion hoàn chỉnh.
9. Điện thoại + liếc trái thật / sách + cúi đầu thật: kiểm tra hai cảnh báo độc lập; không yêu cầu tắt gaze chỉ vì có vật thể.
10. Giữ vật thể liên tục: count không tăng theo frame. Cất ra đủ lâu rồi đưa lại: tăng incident/count. Đổi trái→phải trực tiếp: mỗi hướng phải đủ thời gian và giữ tên riêng trong lịch sử.
11. Nhấn “Đã hiểu”, reload: cảnh báo cũ không bật lại. Tái diễn thật: cảnh báo mới hiện. Teacher dismiss/confirm một event không được gán quyết định đó sang incident mới.
12. Lặp với/không kính và camera hơi lệch nếu có người đồng ý. Không đoán precision/recall từ vài lần thử. Tắt các cờ diagnostics/calibration sau kiểm tra và restart để áp dụng.

## 7. Giới hạn còn lại

- Không có dữ liệu webcam có nhãn nên chưa xác nhận độ nhạy, false-positive rate, hướng mắt vật lý, occlusion, ánh sáng/kính/camera lệch trên người dùng thực tế.
- Landmarker có thể tạo landmark/pose sai nhưng vẫn vượt kiểm tra hình học. Chưa có model occlusion chuyên biệt. Hai mắt lệch nhau quá ngưỡng có thể bị loại ở người có đặc điểm mắt khác thường.
- Baseline có giới hạn và được giữ trong bộ nhớ per attempt. Reconnect/adapter lỗi làm thu lại; không có bước calibration tương tác bắt buộc hoặc tự đổi baseline khi sinh viên đang nhìn lệch. Trạng thái mới hiện trong DEV diagnostics, chưa thêm hướng dẫn calibration vào UI thi chính.
- Worker gaze thread bị treo vĩnh viễn không tự restart; nó bị giới hạn một task, YOLO tiếp tục nhận request, nhưng có thể cần restart worker để phục hồi gaze. Shared CPU và backend single-flight vẫn giới hạn throughput.
- Temporal state vẫn process-local; cần attempt affinity/shared state nếu chạy nhiều backend worker. Không mở rộng kiến trúc trong bản sửa này.
- Hai loại gaze mạnh đồng thời được chọn theo bằng chứng/hysteresis; chưa tuyên bố phân rã đầy đủ gaze-in-world. Vật thể và hướng nhìn được xử lý độc lập.
- Bản ghi lịch sử đã bị ghi đè trước bản sửa không thể khôi phục hướng gốc nếu không còn bằng chứng. Không sửa/xóa dữ liệu cũ.
- Build/typecheck vẫn bị chặn bởi lỗi LoginForm; test fullscreen mở rộng chưa PASS. Không tuyên bố toàn bộ ứng dụng đã qua release gate.

## 8. Changed Files và bảo toàn dữ liệu

| Tệp | Mục đích |
|---|---|
| `backend/proctor_worker/gaze_detector.py` | Matrix/landmark/eye quality, dấu mắt, blink, một mặt hợp lệ. |
| `backend/proctor_worker/protocol.py` | Phân biệt face presence với tracking_valid và quality_reason. |
| `backend/proctor_worker/main.py` | Deadline/single-flight gaze và khóa YOLO độc lập. |
| `backend/app/proctoring/local_worker.py` | Baseline, trạng thái calibration, median, hysteresis, independent evidence, log số. |
| `backend/app/proctoring/adapters.py` | Temporal duration theo cùng nhãn hướng, diagnostic reset reason. |
| `backend/app/proctoring/contracts.py` | Tên face_not_detected đúng yêu cầu. |
| `backend/app/services/proctor_events.py` | Gộp DB theo hướng, không ghi đè lịch sử hướng khác. |
| `components/proctoring/StudentWarnings.tsx` | Giữ nhiều hướng, newest-first, render đầy đủ danh sách trong vùng scroll. |
| `lib/proctoring.ts` | Tên hướng cho Teacher và tên mất mặt. |
| `backend/tests/test_gaze_regressions.py` | Tái hiện lỗi và regression calibration/tracking. |
| `backend/tests/test_gaze_geometry.py` | Test toán học và đầu ra Landmarker lỗi trong venv MediaPipe. |
| `backend/tests/test_worker_isolation.py` | Native gaze treo/timeout, request both, late result. |
| `backend/tests/test_live_proctor_pipeline.py` | HTTP/DB/API/WS integration và đồng thời vật thể/hướng. |
| `backend/tests/test_local_worker_policy.py` | Bỏ kỳ vọng fallback thiếu mắt; kiểm tra log mới. |
| `backend/tests/test_proctor_alerts.py` | Chọn đúng notification được review, loại assertion phụ thuộc thứ tự UUID. |
| `backend/tests/test_proctor_postgres.py` | Kiểm tra JSON direction aggregation trên PostgreSQL thật. |
| `tests/e2e/exam-experience.spec.ts` | Nhiều hướng, acknowledgement, cập nhật selector cảnh báo đã lỗi thời. |
| `tests/e2e/monitor-alert-feed-compact.spec.ts` | Teacher feed/detail hiển thị đúng hướng. |
| `backend/scripts/proctor_worker_probe.py` | Probe read-only worker bằng montage có sẵn, không webcam hoặc DB. |
| `backend/proctor_worker/README.md` | Đồng bộ mô tả calibration/scheduling với code mới. |
| `docs/proctoring-gaze-audit-20261112.md` | Báo cáo này. |

Ba thay đổi local có sẵn được giữ nguyên byte, hash trước/sau giống nhau:

- `DEV_ACCOUNTS.md`: `5CD7DDCDC54FFC15348901FC8126758E40F86E9B0713ABE3DF7D5A4FEA12C3A5`.
- `components/student/AttemptCollection.tsx`: `C42BD469F09191B41E31822F87D568937A3B12CDA749456AD0548847A3C6758F`.
- `tests/e2e/student-exam-status.spec.ts`: `28A7D0593FE9FCD051DEE8B67996A9B87D9086B2E1423549BFE26757AF290DC8`.

Không commit, stash, reset, merge main, đổi .env hoặc thu ảnh/video webcam. Fixture/token QA chỉ nằm trong thư mục private bị git ignore. Không có migration/schema change. Cảnh báo vẫn chỉ là tín hiệu để giảng viên xem xét, không tự kết luận gian lận hoặc thay đổi điểm.
