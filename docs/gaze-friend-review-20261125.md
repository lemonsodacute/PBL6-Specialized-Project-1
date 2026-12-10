# Đối chiếu bản gaze_tracking.py và tích hợp PBL6 — 25/11/2026

Nguồn đối chiếu: `D:\Download\gaze_tracking.py`, SHA256 `F31073CFD822E2868A2AD8B1AF23FA4970563E4F35F3E470BBF0380253C5A516`. Đã đọc toàn bộ file; không sửa file nguồn, không chạy webcam, tự tải model, chụp ảnh hoặc ghi CSV theo các hướng dẫn nằm trong script.

## Bản bạn gửi cải thiện chỗ nào?

| Điểm mới | Giá trị | Cách đưa vào PBL6 |
|---|---|---|
| Cửa sổ 30 giây | Nhận ra nhiều lần liếc ngắn mà từng lần chưa đủ 2 giây | Thêm `GazeWindow`, event `gaze_repeated` mức MEDIUM |
| Grace 0.5 giây | Tránh đếm nhiều lượt do dao động ngắn quanh neutral | Chỉ gộp lượt trong thống kê cửa sổ; không nối thời gian cho HIGH |
| Tổng thời gian và số lượt | Phân biệt một lần nhìn dài với nhiều lần nhìn ngắn | Đếm khoảng có đo hợp lệ; không cộng thời gian neutral/invalid/mất kết nối |
| Hướng ưu thế | Giám thị có thêm bối cảnh về hướng lặp lại | Lưu hướng, tỷ lệ, số lượt có hướng ấy và lý do vào metadata |
| Hai mức cảnh báo | Tách review mức vừa với nhìn lệch liên tục | MEDIUM cho liếc ngắn lặp lại; HIGH 2 giây cùng hướng giữ nguyên |
| `--record`, `--tune` | Thu mẫu có nhãn và xem mức tách biệt giữa neutral/away | Dùng JSON từ panel DEV hiện có, thêm công cụ phân tích offline chỉ xuất đề xuất |
| Log CSV | Có lịch sử để xem lại | Dùng DB, WebSocket, Student warnings và Teacher review hiện có, không tạo CSV rời |
| MediaPipe VIDEO mode | Có thể tận dụng tracking giữa frame của một camera | Chưa chuyển: worker hiện dùng chung nhiều lượt thi, cần cách ly tracker và benchmark trước |

Đây chủ yếu là **cải tiến chính sách cảnh báo**, chưa có bằng chứng bản gửi nhanh hơn hoặc nhận diện chính xác hơn. Không có benchmark FPS/CPU hay bộ webcam gán nhãn để so sánh accuracy.

## Những lỗi trong bản gửi đã xác nhận

1. **ĐỎ khi đã về giữa:** `AwayState.since` giữ nguyên trong grace, `dur=t-since` vẫn cộng thời gian neutral. Tái hiện bằng các mốc `(0,away),(.5,away),(1,away),(1.5,away),(1.8,center),(2,center)` → `away=True`, `dur=2`, `level=2` ở mẫu center. Trong PBL6, grace không tác động bộ đếm HIGH.
2. **ĐỎ qua khoảng không có dữ liệu:** `dt` được chặn ở 0.5 nhưng `dur` không chặn. Hai mẫu away ở t=0 và t=10 → “liên tục 10s”. PBL6 cắt liên tục khi gap >0.6s.
3. **Dùng lại mắt cũ khi blink:** `last.eye_h/eye_v` được sử dụng, kể cả sau mất mặt. PBL6 tiếp tục đánh dấu invalid và xóa smoothing, không suy diễn hướng.
4. **Mất mặt bị coi là lệch cực lớn:** `mag=99` đưa vào cùng bộ đếm gaze. PBL6 giữ `face_not_detected` riêng, không đưa vào thống kê liếc.
5. **Đầu và mắt cộng vào nhau:** `combined_score` có nhánh bảo vệ đầu nhưng không bảo vệ mắt riêng; đầu bù hướng có thể làm mắt liếc bị mất. PBL6 giữ iris/PnP độc lập đã triển khai.
6. **Quy ước ảnh mirror khác:** script flip frame trước inference và mô tả hướng theo ảnh. PBL6 gửi ảnh không flip, nhãn theo phía sinh viên; không sao chép dấu sang code đang dùng.
7. **Cộng dư thời gian đầu lượt và biên cửa sổ:** script gán `dt` trước mẫu hiện tại cho hướng mới và bỏ cả sample tại biên. Bản tích hợp chỉ tính khoảng khi hai đầu có cùng hướng hợp lệ, cắt chính xác giao với cửa sổ 30s.
8. **Số lượt hướng ưu thế:** script dùng tổng lượt cho tiêu chí cùng hướng. Bản tích hợp kiểm tra số lượt thực sự có hướng đó.
9. **Tune dữ liệu thiếu:** thiếu neutral, NaN, ít mẫu, sai dấu hoặc chỉ có một phía chưa được xử lý đầy đủ. Công cụ mới kiểm tra các điều kiện này và không tự ghi cấu hình.

Việc tái hiện chỉ thực thi các hàm thuần được trích từ AST (`AwayState`, `alert_level` và hằng số cần thiết), không chạy phần camera/model/filesystem của script.

## Thuật toán đã tích hợp

`LocalWorkerAdapter.gaze_predictions` vẫn gọi bộ baseline/iris/PnP hiện tại, sau đó đưa timestamp và tập hướng đã xác nhận vào `GazeWindow` theo từng adapter/lượt thi.

- **Khoảng thời gian:** chỉ tính `t[i]-t[i-1]` khi cả hai mẫu hợp lệ và có hướng chung. Không tính đoạn vừa xuất hiện, vừa mất, đổi hướng chưa xác nhận, blink hoặc gap >0.6s.
- **Nhiều tín hiệu đồng thời:** tổng thời gian tính một lần; thời gian dùng để xác định hướng ưu thế được chia đều cho các hướng cùng xuất hiện. Không nhân đôi khi vừa quay đầu vừa liếc mắt.
- **Grace 0.5s:** cần neutral xác nhận ít nhất 0.5s mới chốt một lượt. Các lần quay lại quá ngắn gộp thành một lượt, nhưng thời gian neutral không tính vào away.
- **HIGH giữ nguyên:** nếu có một hướng liên tục ≥2s trong lượt, lượt đó do policy HIGH xử lý; không tính lại thành cảnh báo MEDIUM. Không đổi yaw20/pitch15/roll25, irisH0.35/irisV0.30 hay enter1/exit0.8.
- **MEDIUM:** xét các lượt ngắn hợp lệ trong 30s: tổng ≥5s, hoặc ≥10 lượt, hoặc ≥3 lượt có cùng hướng + tổng ≥4s + hướng đó chiếm ≥70% thời gian. Các con số này giữ từ bản gửi, là heuristic cần đánh giá thực tế.
- **Liếc ra/vào không ngừng:** nếu neutral luôn ngắn hơn grace, tổng thời gian thực đo của cụm đang mở vẫn được xét mốc 5s; không chờ vô hạn đến khi chốt lượt. Chỉ quy tắc tổng thời gian được dùng cho cụm chưa chốt, không dùng nó để tuyên bố nhiều lượt hoàn tất.
- **Chống spam:** tối thiểu 10s giữa cảnh báo MEDIUM, và phải có thêm dữ liệu nhìn lệch hợp lệ sau cảnh báo trước. Khi cụm đang mở có thêm dữ liệu rồi mới chốt, có thể có một cập nhật sau cooldown; chỉ ngồi neutral không làm cảnh báo cũ lặp lại định kỳ.
- **Invalid:** bỏ lượt đang thu dở, giữ các lượt đã chốt còn trong cửa sổ; không phát cảnh báo pattern trên frame invalid. Clock đi ngược xóa thống kê để không giữ dữ liệu “tương lai”.
- **Bộ nhớ:** cửa sổ 30s tự hết hạn, có giới hạn số interval của lượt đang thu. Lịch sử rolling đang ở RAM theo adapter; reload, restart hoặc lỗi làm adapter được tạo lại sẽ bắt đầu cửa sổ mới. Baseline cố định đã lưu DB vẫn được giữ. Lịch sử cảnh báo đã ghi DB không mất.

Ví dụ thông báo: “Nhìn lệch lặp lại cùng hướng: 4.2 giây, 3 lượt trong 30 giây. Hướng nổi bật: liếc mắt sang trái.” Đây là tín hiệu để giáo viên xem xét, không tự thay đổi điểm, khóa hoặc nộp bài.

`gaze_repeated` là loại riêng, không gộp với `gaze_away`/`head_turned` HIGH. Metadata chứa `window_seconds`, `away_seconds`, `glance_count`, `dominant_direction`, `dominant_share`, `dominant_glances`, `reason`. Student chỉ nhận thông báo; Teacher nhận thống kê qua dữ liệu sự kiện và nội dung mô tả. `duration_ms` của event pattern không giả làm thời lượng nhìn liên tục.

## Công cụ xem gợi ý ngưỡng

Export JSON các pose từ panel DEV hiện có, rồi chạy từ `backend`:

```powershell
.\.venv\Scripts\python.exe -m scripts.gaze_threshold_report 'duong-dan\gaze-calibration-numeric-samples.json'
```

Công cụ chỉ nhận mẫu `measurement_source=iris_pnp`, có mặt, tracking hợp lệ, không blink, số hữu hạn. Mỗi nhóm neutral/trái/phải hoặc neutral/lên/xuống cần ≥15 mẫu. Với mỗi đại lượng:

```text
baseline = median(neutral)
noise = percentile95(abs(neutral − baseline))
negative = percentile25(baseline − negative_pose)
positive = percentile25(positive_pose − baseline)
weakest = min(negative, positive)
proposal = (noise + weakest) / 2
```

Chỉ đề xuất khi hai phía đúng dấu và weakest >1.5×noise. Thiếu mẫu → INSUFFICIENT_DATA; sai dấu → DIRECTION_MISMATCH; tín hiệu chồng nhiễu → POOR_SEPARATION. Dùng phía yếu hơn, không lấy trung bình hai phía để che mất một hướng kém. Kết quả luôn `applied:false`, cần kiểm chứng trên phiên webcam khác trước khi thay đổi threshold. Không dùng trực tiếp CSV blendshape của bản gửi cho hệ iris/PnP.

## Phạm vi file sửa lần này

- Mới: `backend/app/proctoring/gaze_window.py`, `backend/scripts/gaze_threshold_report.py`, `backend/tests/test_gaze_window.py`, `backend/tests/test_gaze_threshold_report.py`.
- Backend: `local_worker.py`, `local_policy.py`, `adapters.py`, `contracts.py`, `api/v1/proctor_alerts.py`.
- UI: `components/proctoring/StudentWarnings.tsx`, `lib/proctoring.ts` (nhãn/hướng dẫn, không thêm popup riêng).
- Test: `test_gaze_regressions.py`, `test_local_worker_policy.py`, `test_live_proctor_pipeline.py`, `tests/e2e/exam-experience.spec.ts`, `monitor-alert-feed-compact.spec.ts`.
- Tài liệu: báo cáo này và `backend/proctor_worker/README.md`.

Không sửa detector iris/PnP, model YOLO, worker timeout, Face Verification/OCR/auth hoặc migration trong lần này. YOLO SHA256 vẫn `A9C21C724C63EC38B97D4F36725C46D08A58CB88BBC653CE05077C20CBC3EDC3`. Giữ nguyên các chỉnh sửa cũ và ba file người dùng đã sửa từ trước. Chưa commit.

## Kiểm thử

Test thuần bao phủ tổng/count/dominance, grace không cộng neutral, blink/mất mặt/gap/clock rollback, không cộng đôi đầu+mắt, không tạo MEDIUM cho episode HIGH, cắt biên 30s, cooldown không spam. Test tuning bao phủ thiếu neutral/một phía, mẫu blendshape/blink/NaN, sai dấu và việc không tự áp dụng cấu hình.

Integration dùng iris tổng hợp qua worker HTTP/DB/WS thật trong test: ba lượt liếc ngắn → MEDIUM, metadata và Student/Teacher đúng; phone + book vẫn HIGH độc lập; baseline không đổi; hơn 10s neutral không tăng occurrence_count. Test trước đây yêu cầu mọi liếc ngắn đều không cảnh báo đã được cập nhật: 10 lượt ngắn được MEDIUM, không được HIGH.

### Kết quả cuối

- Bộ backend mở rộng: **233 test, 232 PASS, 1 SKIP**, 51.245s, exit code 0. Bao gồm cửa sổ liếc, báo cáo ngưỡng, baseline, policy, luồng worker/DB/WS, cách ly YOLO, API cảnh báo, báo cáo giám sát và Face Verification.
- Geometry: **9 PASS**; không thay đổi detector trong lần đối chiếu này.
- E2E: **4 kịch bản PASS** qua hai lần chạy: Student nhận đồng thời cảnh báo vật dụng/hướng/liếc lặp lại; Teacher xem đúng hướng; Teacher phân biệt MEDIUM liếc ngắn với HIGH; trạng thái baseline Student. Kịch bản baseline hết thời gian ở lần chạy nhóm khi trang tải lần đầu, chạy riêng lại PASS; không tăng timeout để bỏ qua lỗi.
- Một lần chạy backend trung gian dưới tải frontend gặp timeout ngân sách gaze 0.4s; test đó chạy riêng lại PASS, và toàn bộ bộ cuối ở trên PASS. Không tăng timeout runtime.
- ESLint các file frontend sửa: **0 error**, một warning hook dependency đã có ở `StudentWarnings.tsx`.
- TypeScript còn lỗi có trước ở `components/auth/LoginForm.tsx:60`: `number` không tương thích `Timeout`. Vì vậy không báo toàn bộ typecheck PASS.
- `git diff --check` PASS. File tham khảo, ba file người dùng sửa sẵn và trọng số YOLO giữ nguyên SHA256. `next-env.d.ts`/`tsconfig.json` không còn thay đổi do lần chạy QA. Chưa commit.

Lệnh chạy bộ backend cuối, từ thư mục `backend`:

```powershell
.\.venv\Scripts\python.exe -B -m unittest tests.test_gaze_window tests.test_gaze_threshold_report tests.test_gaze_regressions tests.test_local_worker_policy tests.test_live_proctor_pipeline tests.test_worker_isolation tests.test_proctor_adapters tests.test_proctor_alerts tests.test_monitoring_reports tests.test_face_recognition tests.test_face_phase2 tests.test_face_embeddings tests.test_face_dataset_collection -q
```

Chưa test webcam thật, chưa biết mức báo nhầm của cửa sổ 30s khi sinh viên đọc đề, dùng màn hình lớn hoặc nhìn bàn phím. Không coi heuristic này là kết luận gian lận. Chưa đo lợi ích hiệu năng của VIDEO mode so với pipeline hiện tại.
