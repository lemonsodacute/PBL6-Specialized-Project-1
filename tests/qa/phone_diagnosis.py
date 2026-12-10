"""Compare Train 3/4 on identical recorded inputs with production thresholds."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'artifacts/yolo-phone-diagnosis'
MODELS = ROOT / 'backend/models/proctoring/multitier'
SAMPLES = [
    ('desk', 'Middle-aged woman using a smartphone with laptop.jpg', 'Shixart1985', 'CC BY 2.0'),
    ('walking', 'A woman in Punjab using a smartphone whilst walking.jpg', 'Biswarup Ganguly', 'CC BY 3.0'),
    ('closeup', 'Close-up of a woman holding a mobile phone. (51634339530).jpg', 'Nenad Stojkovic', 'CC BY 2.0'),
]


def download():
    manifest=[]
    for name,title,author,license_name in SAMPLES:
        filename=title.replace(' ','_')
        digest=hashlib.md5(filename.encode()).hexdigest()
        url=f'https://upload.wikimedia.org/wikipedia/commons/{digest[0]}/{digest[:2]}/{quote(filename)}'
        if name=='closeup':
            url=f'https://thumb.wikimedia.org/wikipedia/commons/thumb/{digest[0]}/{digest[:2]}/{quote(filename)}/960px-{quote(filename)}'
        dest=OUT/(name+'.jpg')
        if not dest.exists():
            with urlopen(Request(url,headers={'User-Agent':'ProctoQA/1.0 (local integration test)'}),timeout=60) as response:
                dest.write_bytes(response.read())
        manifest.append(dict(name=name,source='https://commons.wikimedia.org/wiki/File:'+quote(filename),
                             download_url=url,author=author,license=license_name,
                             license_url='https://creativecommons.org/licenses/by/'+('3.0' if name=='walking' else '2.0')+'/',
                             sha256=hashlib.sha256(dest.read_bytes()).hexdigest()))
        if name=='closeup':
            manifest[-1]['download_note']='960px Wikimedia thumbnail used after original returned HTTP 429'
    (OUT/'sources.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')


def compare():
    import cv2
    import numpy as np
    from PIL import Image
    from ultralytics import YOLO
    sources=[('old_montage',MODELS/'yolo26_results/yolo26n_eval_conf025/val_batch0_labels.jpg'),
             *[(name,OUT/(name+'.jpg')) for name,*_ in SAMPLES]]
    inputs=[]
    for name,path in sources:
        with Image.open(path) as image:
            image=image.convert('RGB')
            image.thumbnail((640,640))
            buffer=BytesIO()
            image.save(buffer,format='JPEG',quality=75)
        data=buffer.getvalue()
        (OUT/(name+'-input.jpg')).write_bytes(data)
        inputs.append((name,cv2.imdecode(np.frombuffer(data,np.uint8),cv2.IMREAD_COLOR)))
    # Diagnostic controls only. Production preprocessing and thresholds stay fixed.
    inputs.append(('desk_original_decode',cv2.imread(str(OUT/'desk.jpg'))))
    desk=next(frame for name,frame in inputs if name=='desk')
    # Visible phone region selected from the 640 x 427 full scene before inference.
    crop=desk[130:365,230:370].copy()
    cv2.imwrite(str(OUT/'desk_phone_crop-input.jpg'),crop)
    inputs.append(('desk_phone_crop',crop))
    measurements=[]
    for version,checkpoint in [('train3','yolo26_results/yolo26n_7cls/weights/best.pt'),
                               ('train4','yolo26_results_lan4/yolo26n_lan4_6cls/weights/best.pt')]:
        model=YOLO(str(MODELS/checkpoint),task='detect')
        for name,frame in inputs:
            result=model.predict(frame,imgsz=640,conf=.25,iou=.45,device='cpu',max_det=100,verbose=False,save=False)[0]
            boxes=[dict(id=int(c),label=model.names[int(c)],confidence=float(v),xyxy=b)
                   for c,v,b in zip(result.boxes.cls.tolist(),result.boxes.conf.tolist(),result.boxes.xyxy.tolist())]
            measurements.append(dict(model=version,sample=name,shape=list(frame.shape),boxes=boxes))
            cv2.imwrite(str(OUT/(name+'-'+version+'.jpg')),result.plot())
    (OUT/'comparison.json').write_text(json.dumps(measurements,indent=2))
    print(json.dumps([(r['model'],r['sample'],[(b['label'],round(b['confidence'],3)) for b in r['boxes']]) for r in measurements]))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['download','compare'])
    args=parser.parse_args()
    OUT.mkdir(exist_ok=True,parents=True)
    download() if args.action=='download' else compare()
