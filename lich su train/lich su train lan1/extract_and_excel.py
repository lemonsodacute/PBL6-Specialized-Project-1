import json
import re
import os
import pandas as pd

notebooks = {
    "CustomCNN": "05_custom_cnn.ipynb",
    "MobileNetV4s": "06_mobilenetv4-70epoch.ipynb",
    "ResNet-50": "resnet-50-cheating-detection-model (1).ipynb"
}

results = []

for model_name, nb_file in notebooks.items():
    metrics = {
        "Mô hình": model_name,
        "Parameters (M)": None,
        "FLOPs (G)": None,
        "Top-1 Accuracy (%)": None,
        "Precision (%)": None,
        "Recall (%)": None,
        "F1-Score (%)": None,
        "Inference Time (ms)": None
    }
    
    if not os.path.exists(nb_file):
        results.append(metrics)
        continue
    
    with open(nb_file, 'r', encoding='utf-8') as f:
        nb_data = json.load(f)
        
    outputs_str = ""
    for cell in nb_data.get('cells', []):
        if cell['cell_type'] == 'code':
            for output in cell.get('outputs', []):
                if output.get('output_type') == 'stream':
                    text = output.get('text', [])
                    if isinstance(text, list): text = "".join(text)
                    outputs_str += text + "\n"
                elif output.get('output_type') in ('display_data', 'execute_result'):
                    data = output.get('data', {})
                    text = data.get('text/plain', [])
                    if isinstance(text, list): text = "".join(text)
                    outputs_str += text + "\n"

    # Params
    pm = re.search(r"Total params[:\s]*([\d,]+)", outputs_str, re.IGNORECASE)
    if pm:
        metrics["Parameters (M)"] = round(int(pm.group(1).replace(',', '')) / 1e6, 2)
    
    # FLOPs
    fm = re.search(r"FLOPs[:\s]*([\d\.]+)\s*([GMK]?)", outputs_str, re.IGNORECASE)
    if fm:
        val = float(fm.group(1))
        unit = fm.group(2).upper()
        if unit == 'G': metrics["FLOPs (G)"] = val
        elif unit == 'M': metrics["FLOPs (G)"] = round(val / 1000, 3)
        elif unit == 'K': metrics["FLOPs (G)"] = round(val / 1000000, 6)
        else: metrics["FLOPs (G)"] = round(val / 1e9, 3)
    else:
        # MACs sometimes used as proxy for FLOPs (FLOPs = 2 * MACs)
        mm = re.search(r"MACs[:\s]*([\d\.]+)\s*([GMK]?)", outputs_str, re.IGNORECASE)
        if mm:
            val = float(mm.group(1)) * 2
            unit = mm.group(2).upper()
            if unit == 'G': metrics["FLOPs (G)"] = val
            elif unit == 'M': metrics["FLOPs (G)"] = round(val / 1000, 3)
            elif unit == 'K': metrics["FLOPs (G)"] = round(val / 1000000, 6)
            else: metrics["FLOPs (G)"] = round(val / 1e9, 3)

    # Time
    tm = re.search(r"Inference[:\s]*([\d\.]+)\s*ms", outputs_str, re.IGNORECASE)
    if tm:
        metrics["Inference Time (ms)"] = float(tm.group(1))

    # To find best F1, Accuracy, etc. we look for "Best val F1 = ..." or classification reports
    # Let's search for "Best val F1" or similar
    best_f1_match = re.search(r"Best val F1[ =:]+([\d\.]+)", outputs_str, re.IGNORECASE)
    if best_f1_match:
        metrics["F1-Score (%)"] = round(float(best_f1_match.group(1)) * 100, 2)
        
    # Search for all epoch logs: Epoch X/Y | Train L=... A=... | Val L=... A=... F1=...
    epoch_logs = re.findall(r"Val.*?A=([\d\.]+).*?F1=([\d\.]+)", outputs_str)
    if epoch_logs:
        # Find the one with max F1
        best_log = max(epoch_logs, key=lambda x: float(x[1]))
        if metrics["F1-Score (%)"] is None:
            metrics["F1-Score (%)"] = round(float(best_log[1]) * 100, 2)
        metrics["Top-1 Accuracy (%)"] = round(float(best_log[0]) * 100, 2)
        
    # Precision and recall might be in classification report
    # We look for something like: "macro avg       0.76      0.75      0.75"
    report_match = re.search(r"macro avg\s+([\d\.]+)\s+([\d\.]+)\s+([\d\.]+)", outputs_str)
    if report_match:
        metrics["Precision (%)"] = round(float(report_match.group(1)) * 100, 2)
        metrics["Recall (%)"] = round(float(report_match.group(2)) * 100, 2)
        if metrics["F1-Score (%)"] is None:
            metrics["F1-Score (%)"] = round(float(report_match.group(3)) * 100, 2)

    results.append(metrics)

df = pd.DataFrame(results)

df.to_excel("model_comparison.xlsx", index=False)
print("Saved to model_comparison.xlsx")
