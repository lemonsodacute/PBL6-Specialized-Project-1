import json
import re
import os

notebooks = {
    "CustomCNN": "05_custom_cnn.ipynb",
    "MobileNetV4s": "06_mobilenetv4-70epoch.ipynb",
    "ResNet-50": "resnet-50-cheating-detection-model (1).ipynb"
}

results = {}

for model, nb_file in notebooks.items():
    if not os.path.exists(nb_file):
        print(f"File not found: {nb_file}")
        continue
    
    print(f"\n========== Processing {model} from {nb_file} ==========")
    with open(nb_file, 'r', encoding='utf-8') as f:
        nb_data = json.load(f)
        
    outputs = []
    for cell in nb_data.get('cells', []):
        if cell['cell_type'] == 'code':
            for output in cell.get('outputs', []):
                if output.get('output_type') == 'stream':
                    outputs.append("".join(output.get('text', [])))
                elif output.get('output_type') == 'display_data' or output.get('output_type') == 'execute_result':
                    if 'text/plain' in output.get('data', {}):
                        outputs.append("".join(output.get('data', {})['text/plain']))

    full_output = "\n".join(outputs)
    
    # Try to find table metrics (classification report or training logs)
    
    # Look for parameter count
    param_match = re.search(r"Total params[: ]*([\d,\.]+)", full_output, re.IGNORECASE)
    if param_match:
        print(f"Params: {param_match.group(1)}")
    else:
        # Check standard pytorch summary or keras summary
        param_match2 = re.search(r"Total params:\s*([\d,\.]+)", full_output, re.IGNORECASE)
        if param_match2:
            print(f"Params (keras): {param_match2.group(1)}")
            
    # Look for FLOPs/MACs
    flop_match = re.search(r"FLOPs[: ]*([\d,\.]+\s*[GMK]?)", full_output, re.IGNORECASE)
    if flop_match:
        print(f"FLOPs: {flop_match.group(1)}")
    mac_match = re.search(r"MACs[: ]*([\d,\.]+\s*[GMK]?)", full_output, re.IGNORECASE)
    if mac_match:
        print(f"MACs: {mac_match.group(1)}")
        
    # Look for inference time
    time_match = re.search(r"Inference[: ]*([\d,\.]+\s*ms)", full_output, re.IGNORECASE)
    if time_match:
        print(f"Inference Time: {time_match.group(1)}")
        
    # Print lines containing key metrics to inspect manually
    print("\n--- Key Metric Lines ---")
    lines = full_output.split('\n')
    for i, line in enumerate(lines):
        # search for best validation scores, classification reports
        l = line.lower()
        if 'accuracy' in l or 'f1' in l or 'f1-score' in l or 'precision' in l or 'recall' in l or 'best' in l:
            # print surrounding lines for context
            start = max(0, i - 1)
            end = min(len(lines), i + 2)
            context = "\n".join(lines[start:end])
            if 'epoch' in context.lower() or 'average' in context.lower() or 'val' in context.lower() or 'test' in context.lower():
                print(line.strip()[:150])
    
    print("\n")
