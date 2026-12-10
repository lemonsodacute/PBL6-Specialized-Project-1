"""Offline review of DEV panel numeric exports; never writes runtime thresholds.

Run from backend: .venv/Scripts/python.exe -m scripts.gaze_threshold_report export.json
Only iris_pnp samples are comparable to the current pipeline. The friend's
blendshape CSV must not be used to tune iris thresholds.
"""
import argparse
import json
import math
from pathlib import Path
from statistics import median

MIN_SAMPLES = 15
SPEC = (
    ('yaw', 'HEAD_LEFT', 'HEAD_RIGHT', 20.),
    ('pitch', 'HEAD_DOWN', 'HEAD_UP', 15.),
    ('eye_h', 'EYES_LEFT', 'EYES_RIGHT', .35),
    ('eye_v', 'EYES_DOWN', 'EYES_UP', .30),
)


def quantile(values, fraction):
    values = sorted(values)
    index = (len(values)-1)*fraction
    lower = int(index)
    return values[lower] + (values[min(lower+1,len(values)-1)]-values[lower])*(index-lower)


def analyze(payload):
    groups = payload.get('data', {})
    accepted, rejected = {}, {}
    for label, collection in groups.items():
        accepted[label], rejected[label] = [], 0
        for sample in collection.get('samples', []):
            if (sample.get('measurement_source') != 'iris_pnp' or sample.get('tracking_valid') is not True
                    or sample.get('blink') is not False or sample.get('face_detected') is not True
                    or any(not isinstance(sample.get(k),(int,float)) or isinstance(sample.get(k),bool)
                           or not math.isfinite(sample[k]) for k,_,_,_ in SPEC)):
                rejected[label] += 1
                continue
            accepted[label].append(sample)
    output = []
    for key, negative, positive, current in SPEC:
        row = {'feature': key, 'current_scale': current, 'proposed_scale': None}
        required = ('LOOK_FORWARD',negative,positive)
        if any(len(accepted.get(label,[])) < MIN_SAMPLES for label in required):
            output.append({**row,'status':'INSUFFICIENT_DATA'}); continue
        baseline = median(s[key] for s in accepted['LOOK_FORWARD'])
        noise = quantile([abs(s[key]-baseline) for s in accepted['LOOK_FORWARD']], .95)
        low = quantile([baseline-s[key] for s in accepted[negative]], .25)
        high = quantile([s[key]-baseline for s in accepted[positive]], .25)
        weakest = min(low,high)  # Do not mask a weak or reversed direction by averaging.
        row.update(neutral_noise_p95=noise, negative_delta_p25=low, positive_delta_p25=high)
        if weakest <= 0:
            row['status'] = 'DIRECTION_MISMATCH'
        elif weakest <= 1.5*noise:
            row['status'] = 'POOR_SEPARATION'
        else:
            row.update(status='REVIEW_ONLY',proposed_scale=round((noise+weakest)/2,6))
        output.append(row)
    return {'source':'iris_pnp','minimum_samples_per_pose':MIN_SAMPLES,
            'accepted':{k:len(v) for k,v in accepted.items()},'rejected':rejected,
            'thresholds':output,'applied':False,
            'note':'Descriptive proposals only; validate on independent labeled webcam sessions before changing defaults.'}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('export',type=Path)
    args=parser.parse_args()
    if args.export.stat().st_size > 10*1024*1024:
        parser.error('Numeric export exceeds 10 MiB')
    try:
        payload=json.loads(args.export.read_text(encoding='utf-8-sig'))
        report=analyze(payload)
    except (ValueError,TypeError,AttributeError):
        parser.error('Expected a DEV calibration numeric JSON export')
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))


if __name__ == '__main__':
    main()
