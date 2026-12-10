# Chẩn đoán điện thoại với YOLO Train 4

Kiểm tra ngày 10/12/2026 trên hai checkpoint hiện có, cùng CPU, ảnh đầu vào, confidence 0.25, IoU 0.45, imgsz 640 và max_det 100. Đầu vào chính dùng thumbnail tối đa 640 px, JPEG quality 75 đúng như test HTTP hiện có. Ngưỡng và mã nghiệp vụ được giữ nguyên.

## Nguyên nhân ca montage cũ thất bại

Ảnh `yolo26_results/yolo26n_eval_conf025/val_batch0_labels.jpg` là bảng ghép các ảnh smartwatch có nhãn. Kiểm tra trực quan bounding box cho thấy hai dự đoán cell phone của Train 3, confidence 0.618 và 0.355, bao quanh smartwatch ở hàng 4 cột 3 và hàng 3 cột 2. Train 4 trả về smartwatch trên ảnh này. Kỳ vọng bắt buộc object_phone của test cũ dựa vào các dự đoán nhầm của Train 3.

Đã sửa kỳ vọng của ca này thành object_prohibited, đúng với smartwatch và mapping nghiệp vụ hiện hành. Ca vẫn chạy với worker thật, kiểm tra sự kiện lưu DB, WebSocket giảng viên và cảnh báo sinh viên. Bằng chứng thất bại trước khi sửa được giữ trong `artifacts/yolo-lan4/integration.log`. Nhận định ban đầu trong báo cáo tích hợp rằng đây là regression điện thoại cần được thay bằng kết luận về fixture này.

## Ảnh chụp thực tế

Ba ảnh công khai được chọn trước khi chạy inference vì chưa có mẫu riêng từ người dùng. Không loại ảnh dựa trên kết quả dự đoán. Các ảnh nguồn được giữ nguyên, bản resized/JPEG và ảnh vẽ bounding box được lưu riêng. Bộ nhỏ này chỉ phục vụ chẩn đoán, chưa đủ đo mAP hoặc tỷ lệ nhận diện thực tế.

| Ảnh | Train 3 | Train 4 |
| --- | --- | --- |
| Điện thoại cầm cận cảnh | cell phone 0.501 | cell phone 0.755 |
| Điện thoại trên bàn phím laptop | cell phone 0.816 | laptop 0.540 và 0.405, thiếu cell phone |
| Người đi bộ dùng điện thoại từ xa | Không có detection trên ngưỡng | Không có detection trên ngưỡng |

Ảnh bàn phím cho thấy một regression có thể tái hiện trên ảnh có điện thoại rõ ràng. Train 4 bỏ sót điện thoại và trả về box laptop. Chạy trực tiếp ảnh gốc 6016 × 4016 qua YOLO với imgsz 640 cũng thiếu cell phone, còn Train 3 nhận được 0.793. Phép đối chứng này cho thấy bước JPEG quality 75 của test không phải điều kiện cần để gây lỗi.

Cắt vùng điện thoại của ảnh 640 × 427 tại x=230..370, y=130..365 rồi giữ nguyên thông số inference cũng trả về laptop ở cả hai model. Crop chỉ dùng chẩn đoán. Không áp dụng crop vào ứng dụng. Kết quả phù hợp với sự nhầm lẫn thị giác trong cảnh điện thoại nằm trên laptop, nhưng chưa đủ kết luận nguyên nhân trong dữ liệu huấn luyện hoặc tham số học. Mapping lớp đã được xác minh trực tiếp từ checkpoint và protocol. Lỗi xuất hiện ngay ở đầu ra detector, trước bước tổng hợp cảnh báo.

## Kết quả chạy thực tế

Worker trả về `yolo: READY`, `model_loaded: true`, `device: cpu`; mapping sáu lớp được kiểm tra khi nạp checkpoint và bằng test protocol. Trạng thái gaze UNCALIBRATED trong health chỉ cho biết chưa hiệu chuẩn phiên kiểm thử.

| Nhóm | Tổng | Passed | Failed | Skipped | Blocked |
| --- | ---: | ---: | ---: | ---: | ---: |
| Worker thật → DB / WebSocket giảng viên / cảnh báo sinh viên | 4 | 3 | 1 | 0 | 0 |
| Contract, policy, pipeline, evidence, locking, worker isolation, gaze | 114 | 114 | 0 | 0 | 0 |
| MediaPipe geometry | 9 | 9 | 0 | 0 | 0 |
| Tổng | 127 | 126 | 1 | 0 | 0 |

Tỷ lệ pass: 99.21%. Đây là kết quả regression liên quan, không phải tỷ lệ nhận diện ảnh. Không đo lại code coverage trong lượt này. Các phép so sánh inference ở bảng trên không được cộng vào số unittest.

Ba ca HTTP thành công gồm điện thoại cận cảnh, smartwatch montage và headphone. Mỗi ca xác minh dữ liệu DetectionEvent có `is_simulated=false`, ID sự kiện xuất hiện trên WebSocket giảng viên và API warnings của sinh viên. Ca cận cảnh cần 22 frame; smartwatch 15 frame; headphone 16 frame. Không thay đổi thời gian cảnh báo để đạt kết quả này.

**Lỗi còn tồn tại — mức cao đối với khả năng giám sát điện thoại trên mẫu bàn phím:** `test_real_phone_over_laptop_reaches_database_teacher_and_student` chạy đủ thời hạn 30 giây, chỉ thấy `face_not_detected`, thiếu `object_phone`. Detector Train 4 không trả về cell phone trên mẫu, nên chính sách hiện hành không có detection để tạo cảnh báo điện thoại. Không phải bằng chứng lỗi truyền sự kiện. Chưa xác định nguyên nhân huấn luyện; cần đánh giá trên tập ảnh/video giám sát độc lập có nhãn, đặc biệt điện thoại trên laptop, trước khi quyết định bổ sung dữ liệu hoặc đổi model. Chưa thực hiện huấn luyện hay rollback.

Log gốc: `artifacts/yolo-phone-diagnosis/worker/{health.json,integration.log,regression.log,geometry.log,status.json}`. Runner trả exit code 1 đúng với ca fail. Không xóa, vô hiệu hóa hoặc nới kỳ vọng của ca ảnh điện thoại này.

## Nguồn và giấy phép

- Ảnh bàn phím của Shixart1985, CC BY 2.0. [Trang nguồn](https://commons.wikimedia.org/wiki/File:Middle-aged_woman_using_a_smartphone_with_laptop.jpg)
- Ảnh đi bộ của Biswarup Ganguly, CC BY 3.0. [Trang nguồn](https://commons.wikimedia.org/wiki/File:A_woman_in_Punjab_using_a_smartphone_whilst_walking.jpg)
- Ảnh cận cảnh của Nenad Stojkovic, CC BY 2.0, dùng thumbnail Wikimedia 960 px sau khi tải bản gốc gặp HTTP 429. [Trang nguồn](https://commons.wikimedia.org/wiki/File:Close-up_of_a_woman_holding_a_mobile_phone._(51634339530).jpg)

Attribution, URL tải, giấy phép và SHA-256 của từng ảnh nằm trong `artifacts/yolo-phone-diagnosis/sources.json`. Các bản dùng inference được resize, nén JPEG và các ảnh kết quả được thêm bounding box. Giấy phép cho phép chia sẻ và sửa đổi kèm ghi công. [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) · [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)

## Chạy lại

Từ thư mục gốc dự án, dùng môi trường hiện có và cấu hình QA riêng trong tests/qa/runtime.py.

```powershell
backend/.venv/Scripts/python.exe tests/qa/phone_diagnosis.py download
backend/proctor_worker/yolo_runtime/.venv/Scripts/python.exe tests/qa/phone_diagnosis.py compare
$env:PROCTOR_PHONE_SAMPLES=(Resolve-Path artifacts/yolo-phone-diagnosis).Path
$env:QA_YOLO_OUTPUT_DIR=Join-Path $env:PROCTOR_PHONE_SAMPLES 'worker'
backend/.venv/Scripts/python.exe tests/qa/yolo_lan4.py
```

`comparison.json` chứa tọa độ box, confidence và lớp cho cả hai model. `worker/integration.log` ghi từng ca qua worker thật và database SQLite riêng. Test ảnh điện thoại trên bàn phím vẫn yêu cầu object_phone và phải báo lỗi khi model bỏ sót. Worker kiểm thử được dừng sau khi chạy. Đây là ảnh ghi sẵn, chưa phải webcam trực tiếp hay kiểm thử UI trình duyệt.

## File thay đổi trong lượt chẩn đoán

- `backend/tests/test_local_worker_http.py`: sửa kỳ vọng montage dựa trên kiểm tra ảnh; thêm hai ca điện thoại thật, giữ ca bàn phím fail.
- `tests/qa/phone_diagnosis.py`: thêm tải mẫu có nguồn/giấy phép/hash và so sánh hai checkpoint trên cùng đầu vào.
- `tests/qa/yolo_lan4.py`: cho phép thư mục output riêng để giữ log tích hợp ban đầu.
- `docs/yolo-phone-diagnosis.md`: báo cáo này.
- `docs/yolo-train4-integration.md`: đính chính diễn giải lỗi montage và liên kết kết quả mới.
- `artifacts/yolo-phone-diagnosis/`: ảnh nguồn, manifest, ảnh đầu vào, ảnh bounding box, JSON so sánh và log kiểm thử (artifact local).

Không sửa mã nghiệp vụ trong lượt chẩn đoán. Giữ nguyên confidence, severity, thời gian cảnh báo, chính sách laptop và các phần Gaze Tracking, Neutral Baseline Calibration, Face Verification, OCR. Dùng các môi trường đã có; không cài lại, không huấn luyện, không commit/push. Model Train 3 vẫn được giữ để rollback.
