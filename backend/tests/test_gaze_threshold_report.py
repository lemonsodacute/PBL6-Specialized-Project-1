from unittest import TestCase
from scripts.gaze_threshold_report import analyze


class ThresholdReportTests(TestCase):
    def payload(self):
        groups={}
        for label,key,value in [('LOOK_FORWARD','yaw',0),('HEAD_LEFT','yaw',-25),('HEAD_RIGHT','yaw',25),
                ('HEAD_DOWN','pitch',-20),('HEAD_UP','pitch',20),('EYES_LEFT','eye_h',-.5),
                ('EYES_RIGHT','eye_h',.5),('EYES_DOWN','eye_v',-.4),('EYES_UP','eye_v',.4)]:
            groups[label]={'samples':[dict(yaw=0,pitch=0,eye_h=0,eye_v=0,measurement_source='iris_pnp',
                tracking_valid=True,blink=False,face_detected=True) for _ in range(15)]}
            for sample in groups[label]['samples']: sample[key]=value
        return {'data':groups}

    def test_proposals_are_not_applied_and_use_current_iris_units(self):
        report=analyze(self.payload())
        self.assertFalse(report['applied'])
        self.assertEqual([r['status'] for r in report['thresholds']],['REVIEW_ONLY']*4)
        self.assertEqual(report['thresholds'][2]['current_scale'],.35)
        self.assertEqual(report['thresholds'][2]['proposed_scale'],.25)

    def test_missing_neutral_and_one_sided_data_do_not_suggest(self):
        payload=self.payload();del payload['data']['LOOK_FORWARD']
        self.assertTrue(all(r['proposed_scale'] is None for r in analyze(payload)['thresholds']))
        payload=self.payload();del payload['data']['EYES_LEFT']
        self.assertEqual(analyze(payload)['thresholds'][2]['status'],'INSUFFICIENT_DATA')

    def test_old_blendshape_blink_and_nonfinite_samples_are_excluded(self):
        payload=self.payload()
        for row in payload['data']['LOOK_FORWARD']['samples']: row['measurement_source']='blendshape'
        self.assertEqual(analyze(payload)['rejected']['LOOK_FORWARD'],15)
        payload=self.payload();payload['data']['LOOK_FORWARD']['samples'][0]['yaw']=float('nan')
        payload['data']['LOOK_FORWARD']['samples'][1]['blink']=True
        self.assertEqual(analyze(payload)['rejected']['LOOK_FORWARD'],2)

    def test_reversed_direction_not_hidden_by_strong_opposite_signal(self):
        payload=self.payload()
        for row in payload['data']['EYES_LEFT']['samples']: row['eye_h']=.1
        report=analyze(payload)['thresholds'][2]
        self.assertEqual(report['status'],'DIRECTION_MISMATCH')
        self.assertIsNone(report['proposed_scale'])
