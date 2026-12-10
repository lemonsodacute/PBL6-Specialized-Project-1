"""Active object detector checkpoint and ordered wire labels."""
from pathlib import Path

MODEL_ROOT = Path(__file__).resolve().parents[1] / 'models/proctoring/multitier'
CHECKPOINT = MODEL_ROOT / 'yolo26_results_lan4/yolo26n_lan4_6cls/weights/best.pt'
LABELS = ('person', 'book', 'cell phone', 'laptop', 'headphone', 'smartwatch')
VALIDATION_IMAGE = MODEL_ROOT / 'yolo26_results_lan4/yolo26n_lan4_eval_conf025/val_batch0_labels.jpg'
