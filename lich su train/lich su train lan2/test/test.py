import os
import cv2
import time
import torch
import timm
from PIL import Image
from torchvision import transforms

# ==============================================================
# 1. CẤU HÌNH THIẾT BỊ & NẠP MODEL
# ==============================================================
device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
print(f"🖥️ Đang sử dụng thiết bị: {device}")

# Khởi tạo kiến trúc MobileNetV4-Small (2 class: cheating, normal)
model = timm.create_model(
    'mobilenetv4_conv_small.e2400_r224_in1k',
    pretrained=False,
    num_classes=2
)

# Tự động nhận diện file checkpoint nằm cùng thư mục với file test.py
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CKPT_PATH = os.path.join(SCRIPT_DIR, "MobileNetV4-Small_best.pth")

if not os.path.exists(CKPT_PATH):
    # Fallback kiểm tra ở thư mục cha nếu không có ở cùng thư mục
    fallback_path = os.path.join(os.path.dirname(SCRIPT_DIR), "MobileNetV4-Small_best.pth")
    if os.path.exists(fallback_path):
        CKPT_PATH = fallback_path
    else:
        raise FileNotFoundError(f"❌ Không tìm thấy file checkpoint tại: {CKPT_PATH}")

print(f"📦 Đang nạp checkpoint từ: {CKPT_PATH}")
try:
    state_dict = torch.load(CKPT_PATH, map_location=device, weights_only=True)
except Exception:
    state_dict = torch.load(CKPT_PATH, map_location=device, weights_only=False)

model.load_state_dict(state_dict)
model.to(device)
model.eval()
print("✅ Đã nạp thành công trọng số: MobileNetV4-Small_best.pth")

# ==============================================================
# 2. PIPELINE TIỀN XỬ LÝ ẢNH
# ==============================================================
transform = transforms.Compose([
    transforms.Resize((224, 224)),
    transforms.ToTensor(),
    transforms.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])
])

CLASS_NAMES = ['cheating', 'normal']

# ==============================================================
# 3. CHẠY WEBCAM LAPTOP THỜI GIAN THỰC
# ==============================================================
def run_webcam():
    # 0 = Webcam mặc định của laptop
    cap = cv2.VideoCapture(0)
    
    if not cap.isOpened():
        print("❌ Không thể kết nối tới Camera/Webcam của laptop!")
        return

    # Thiết lập độ phân giải camera (720p hoặc 480p mượt mà)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    print("\n" + "="*50)
    print("🎥 WEBCAM ĐÃ SẴN SÀNG!")
    print("👉 Nhấn phím 'q' trên cửa sổ video để THOÁT.")
    print("="*50 + "\n")

    prev_time = time.time()
    
    while True:
        ret, frame = cap.read()
        if not ret:
            print("⚠️ Không đọc được frame từ camera.")
            break

        # Lật ảnh ngang (Mirror effect) để người nhìn cảm thấy tự nhiên
        frame = cv2.flip(frame, 1)

        # Chuyển đổi màu từ OpenCV (BGR) -> PIL (RGB)
        rgb_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        tensor = transform(rgb_img).unsqueeze(0).to(device)

        # Dự đoán với model
        with torch.no_grad():
            outputs = model(tensor)
            probs = torch.softmax(outputs, dim=1)[0]
            pred_idx = torch.argmax(probs).item()

        label = CLASS_NAMES[pred_idx]
        confidence = probs[pred_idx].item() * 100
        prob_cheating = probs[0].item() * 100
        prob_normal = probs[1].item() * 100

        # Tính toán FPS
        curr_time = time.time()
        fps = 1.0 / (curr_time - prev_time) if (curr_time - prev_time) > 0 else 0
        prev_time = curr_time

        # ======================================================
        # GIAO DIỆN HIỂN THỊ (UI OVERLAY)
        # ======================================================
        h, w, _ = frame.shape

        if label == 'cheating':
            # Màu ĐỎ cảnh báo gian lận
            box_color = (0, 0, 230)
            status_text = f"CANH BAO: GIAN LAN ({confidence:.1f}%)"
            # Vẽ viền đỏ cảnh báo quanh màn hình
            cv2.rectangle(frame, (0, 0), (w, h), (0, 0, 255), 6)
        else:
            # Màu XANH LÁ bình thường
            box_color = (0, 180, 0)
            status_text = f"BINH THUONG ({confidence:.1f}%)"

        # Vẽ thanh tiêu đề trên cùng
        cv2.rectangle(frame, (0, 0), (w, 55), (20, 20, 20), -1)
        cv2.putText(frame, status_text, (20, 38),
                    cv2.FONT_HERSHEY_DUPLEX, 0.9, box_color, 2, cv2.LINE_AA)

        # Hiển thị FPS góc trên bên phải
        cv2.putText(frame, f"FPS: {int(fps)}", (w - 120, 38),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (200, 200, 200), 1, cv2.LINE_AA)

        # Vẽ thanh chi tiết xác suất ở góc dưới
        cv2.rectangle(frame, (0, h - 45), (w, h), (20, 20, 20), -1)
        detail_text = f"Normal: {prob_normal:.1f}%  |  Cheating: {prob_cheating:.1f}%"
        cv2.putText(frame, detail_text, (20, h - 16),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(frame, "Nhan 'q' de thoat", (w - 170, h - 16),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (150, 150, 150), 1, cv2.LINE_AA)

        # Hiển thị cửa sổ video
        cv2.imshow("He Thong Giam Sat Thi Online - MobileNetV4", frame)

        # Nhấn 'q' hoặc phím ESC để thoát
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q') or key == 27:
            break

    cap.release()
    cv2.destroyAllWindows()
    print("🛑 Đã tắt Webcam.")

if __name__ == "__main__":
    run_webcam()
