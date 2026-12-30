"""Synthetic measurements: regression evidence, not physical webcam accuracy."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from uuid import uuid4

from app.proctoring.adapters import AdapterContext, RawPrediction, TemporalPolicy
from app.proctoring.contracts import ModelConfig
from app.proctoring.local_policy import local_models
from app.proctoring.local_worker import LocalWorkerAdapter
from proctor_worker.protocol import Gaze


def reading(**values):
    return Gaze(status='OK', face_detected=True, yaw=values.pop('yaw', 0),
                pitch=values.pop('pitch', 0), roll=values.pop('roll', 0),
                eye_h=values.pop('eye_h', 0), eye_v=values.pop('eye_v', 0),
                blink=values.pop('blink', False), raw_status='BINH_THUONG', **values)


class GazeRegressions(TestCase):
    def setUp(self):
        self.adapter = LocalWorkerAdapter('gaze')
        self.policy = TemporalPolicy()
        self.context = AdapterContext(uuid4(), uuid4(), uuid4())
        self.config = ModelConfig.model_validate(local_models()['local_gaze'])
        self.start = datetime.now(timezone.utc)
        self.tick = 0

    def run_frames(self, value, count):
        events, labels = [], []
        for _ in range(count):
            stamp = self.start + timedelta(milliseconds=200*self.tick)
            self.tick += 1
            predictions = self.adapter.gaze_predictions(value, stamp)
            labels.extend(p.label for p in predictions)
            events.extend(self.policy.normalize(self.context, 'local_gaze', self.config,
                                                predictions, observed_at=stamp))
        return events, labels

    def test_downward_eyes_use_two_independent_signals_and_keep_the_duration_gate(self):
        def iris(y, down, **extra):
            return reading(measurement_source='iris_pnp', iris_left_x=0., iris_right_x=0.,
                           iris_left_y=y, iris_right_y=y, eye_v=y, binocular_down=down, **extra)
        self.run_frames(iris(.06, .10), 20)
        for sample in (iris(.06, .85), iris(-.08, .15), iris(-.08, .85, blink=True)):
            events, labels = self.run_frames(sample, 15)
            self.assertFalse(events)
            self.assertNotIn('LIEC_XUONG_DUOI', labels)
        events, labels = self.run_frames(iris(-.08, .65), 6)
        self.assertIn('LIEC_XUONG_DUOI', labels)
        self.assertFalse(events)
        events, _ = self.run_frames(iris(-.08, .65), 14)
        self.assertEqual([e.event_type for e in events], ['gaze_away'])
        self.assertNotIn('binocular_down', self.adapter.gaze_baseline)

    def test_face_overlay_is_ephemeral_and_never_becomes_an_object_alert(self):
        from app.proctoring.adapters import AdapterRuntime
        instance = AdapterRuntime()
        attempt = self.context.attempt_id
        box = (.1, .2, .6, .9)
        self.run_frames(reading(face_bbox=box), 16)
        self.assertNotIn('face_bbox', self.adapter.baseline_snapshot()['values'])
        stamp = self.adapter.previous
        instance.sessions[attempt, 'local_gaze'] = self.adapter, self.policy, stamp
        states = [('local_gaze', 'ACTIVE', None)]
        self.assertEqual(instance.camera_preview(attempt, stamp, states)['face'], {'bbox': box, 'status': 'detected'})
        self.assertIsNone(instance.camera_preview(attempt, stamp + timedelta(seconds=1), states)['face'])
        partial = Gaze(status='OK', face_detected=True, tracking_valid=False, quality_reason='out_of_frame',
                       face_bbox=box, raw_status='TRACKING_UNRELIABLE')
        self.assertFalse(self.run_frames(partial, 16)[0])
        self.assertEqual(self.adapter.preview_face['status'], 'out_of_frame')
        self.assertEqual(self.adapter.head_state, 'HEAD_INVALID')
        self.run_frames(Gaze(status='OK', face_detected=False, raw_status='KHONG_THAY_MAT'), 1)
        self.assertEqual(self.adapter.preview_face, {'status': 'missing', 'bbox': None})

    def test_rejects_invalid_face_rectangles(self):
        for box in [(-.1, 0, .2, 1), (0, 0, 1.1, 1), (0, 0, .3, 0), (.6, 0, .2, .3), (0, 0, float('nan'), 1)]:
            with self.assertRaises(ValueError):
                reading(face_bbox=box)

    def calibrate(self):
        self.assertFalse(self.run_frames(reading(), 16)[0])
        self.assertIsNotNone(self.adapter.gaze_baseline)

    def test_starting_bent_down_cannot_make_neutral_look_like_head_up(self):
        self.assertFalse(self.run_frames(reading(pitch=-30), 20)[0])
        self.assertIsNone(self.adapter.gaze_baseline)
        events, labels = self.run_frames(reading(), 40)
        self.assertFalse(events)
        self.assertNotIn('NGUA_LEN_TREN', labels)

    def test_small_head_compensation_does_not_cancel_real_downward_eyes(self):
        self.calibrate()
        events, _ = self.run_frames(reading(pitch=6, eye_v=-.4), 24)
        self.assertEqual([e.metadata.label for e in events], ['LIEC_XUONG_DUOI'])

    def test_small_head_compensation_does_not_cancel_real_leftward_eyes(self):
        self.calibrate()
        events, _ = self.run_frames(reading(yaw=6, eye_h=-.4), 24)
        self.assertEqual([e.metadata.label for e in events], ['LIEC_SANG_TRAI'])

    def test_neutral_blink_does_not_count_and_long_blink_clears_collection(self):
        self.run_frames(reading(), 10)
        self.run_frames(reading(blink=True), 1)
        self.assertEqual(self.adapter.calibration_progress()['valid_frames'], 10)
        self.run_frames(reading(blink=True), 3)
        self.assertEqual(self.adapter.calibration_progress()['valid_frames'], 0)
        self.run_frames(reading(), 8)
        self.assertIsNone(self.adapter.gaze_baseline)
        self.run_frames(reading(blink=True, yaw=30), 1)
        self.assertEqual(self.adapter.calibration_progress()['valid_frames'], 0)

    def test_real_worker_blink_preserves_only_a_short_verified_neutral_gap(self):
        good = reading(measurement_source='iris_pnp', iris_left_x=0, iris_left_y=0,
                       iris_right_x=0, iris_right_y=0, reference_pose=(0, 0, 0))
        blink = Gaze(status='OK', face_detected=True, blink=True, tracking_valid=False,
                     quality_reason='eyes', measurement_source='iris_pnp', reference_pose=(0, 0, 0),
                     raw_status='GAZE_INVALID')
        self.run_frames(good, 10)
        self.run_frames(blink, 1)
        self.assertEqual(self.adapter.calibration_progress()['valid_frames'], 10)
        self.run_frames(blink.model_copy(update={'reference_pose': (21, 0, 0)}), 1)
        self.assertEqual(self.adapter.calibration_progress()['valid_frames'], 0)
        self.run_frames(good, 10)
        self.run_frames(blink, 4)
        self.assertEqual(self.adapter.calibration_progress()['valid_frames'], 0)
        self.run_frames(good, 10)
        self.run_frames(blink, 1)
        self.run_frames(good, 5)
        self.assertEqual(self.adapter.calibration_progress()['status'], 'READY')
        self.assertFalse(self.run_frames(blink, 12)[0])
        self.assertEqual(self.adapter.head_state, 'HEAD_INVALID')

    def test_blink_does_not_replay_previous_away_eyes(self):
        self.calibrate()
        self.assertFalse(self.run_frames(reading(eye_h=.7), 5)[0])
        self.assertFalse(self.run_frames(reading(blink=True), 20)[0])

    def test_face_loss_then_closed_eyes_does_not_reuse_old_direction(self):
        self.calibrate()
        self.run_frames(reading(eye_h=.7), 5)
        self.run_frames(Gaze(status='OK', face_detected=False, raw_status='KHONG_THAY_MAT'), 1)
        self.assertFalse(self.run_frames(reading(blink=True), 20)[0])

    def test_sparse_samples_cannot_complete_calibration(self):
        for _ in range(20):
            self.run_frames(reading(), 1)
            self.tick += 10
        self.assertIsNone(self.adapter.gaze_baseline)

    def test_frame_gap_breaks_away_continuity_and_requires_recovery(self):
        self.calibrate()
        self.assertFalse(self.run_frames(reading(pitch=22), 8)[0])
        self.tick += 10
        self.assertFalse(self.run_frames(reading(pitch=22), 3)[0])
        self.assertFalse(self.run_frames(reading(), 20)[0])

    def test_same_direction_hysteresis_avoids_threshold_chatter(self):
        self.calibrate()
        self.run_frames(reading(eye_h=.5), 5)
        _, labels = self.run_frames(reading(eye_h=.30), 5)
        self.assertEqual(labels, ['LIEC_SANG_PHAI']*5)
        _, labels = self.run_frames(reading(eye_h=.25), 5)
        self.assertEqual(labels[-1], 'BINH_THUONG')

    def test_missing_eye_measurements_must_not_use_absolute_pitch_fallback(self):
        old = Gaze(status='OK', face_detected=True, yaw=0, pitch=25, roll=0,
                   gaze_ratio=.5, raw_status='NGUA_LEN_TREN')
        self.assertFalse(self.run_frames(old, 30)[0])

    def test_direction_change_requires_its_own_full_duration(self):
        def observe(ms, label):
            stamp = self.start + timedelta(milliseconds=ms)
            return self.policy.normalize(self.context, 'local_gaze', self.config,
                [RawPrediction(label=label, occurred_at=stamp)], observed_at=stamp)
        for ms in range(0, 2000, 200):
            self.assertFalse(observe(ms, 'CUI_XUONG_BAN'))
        self.assertFalse(observe(2000, 'NGUA_LEN_TREN'))
        for ms in range(2200, 4000, 200):
            self.assertFalse(observe(ms, 'NGUA_LEN_TREN'))
        self.assertEqual(observe(4000, 'NGUA_LEN_TREN')[0].message, 'Ngẩng đầu lên')

    def test_two_sustained_directions_without_neutral_both_emit(self):
        self.calibrate()
        left, _ = self.run_frames(reading(eye_h=-.7), 25)
        right, _ = self.run_frames(reading(eye_h=.7), 25)
        self.assertEqual([e.metadata.label for e in left+right],
                         ['LIEC_SANG_TRAI', 'LIEC_SANG_PHAI'])

    def test_neutral_three_minutes_and_single_pose_spike_do_not_alert(self):
        self.calibrate()
        self.assertFalse(self.run_frames(reading(pitch=65), 1)[0])
        self.assertFalse(self.run_frames(reading(), 900)[0])

    def test_invalid_geometry_breaks_pending_head_up_and_reacquisition_settles(self):
        self.calibrate()
        self.run_frames(reading(pitch=22), 8)
        invalid = Gaze(status='OK', face_detected=True, tracking_valid=False,
                       quality_reason='pose', raw_status='TRACKING_UNRELIABLE')
        self.assertFalse(self.run_frames(invalid, 20)[0])
        self.assertFalse(self.run_frames(reading(pitch=22), 2)[0])
        self.assertFalse(self.run_frames(reading(), 20)[0])

    def test_calibration_timeout_is_visible_and_can_recover_with_valid_neutral(self):
        self.run_frames(reading(eye_h=.6), 80)
        self.assertIsNone(self.adapter.gaze_baseline)
        self.assertEqual(self.adapter.gaze_calibration_status, 'NEEDS_NEUTRAL')
        self.assertFalse(self.run_frames(reading(), 20)[0])
        self.assertEqual(self.adapter.gaze_calibration_status, 'READY')

    def test_moving_calibration_and_short_glances_never_become_continuous_high(self):
        for _ in range(20):
            self.run_frames(reading(yaw=-10), 1)
            self.run_frames(reading(yaw=10), 1)
        self.assertIsNone(self.adapter.gaze_baseline)
        self.run_frames(reading(), 32)
        self.assertIsNotNone(self.adapter.gaze_baseline)
        events=[]
        for _ in range(15):
            events.extend(self.run_frames(reading(eye_h=.4), 3)[0])
            events.extend(self.run_frames(reading(), 5)[0])
        self.assertTrue(events)
        self.assertTrue(all(e.event_type == 'gaze_repeated' and e.severity.value == 'medium' for e in events))
        self.assertEqual(events[0].metadata.gaze_window.reason,'frequent_glances')

    def test_short_neutral_returns_do_not_turn_grace_into_high_duration(self):
        self.calibrate()
        events=[]
        for _ in range(5):
            events.extend(self.run_frames(reading(eye_h=-.6),6)[0])
            events.extend(self.run_frames(reading(),2)[0])
        events.extend(self.run_frames(reading(),6)[0])
        self.assertTrue(all(e.severity.value != 'high' for e in events))

    def test_iris_baseline_stores_both_eyes_and_stays_frozen_under_invalid_light_and_away(self):
        def iris(x, y):
            return reading(eye_h=x, eye_v=y, measurement_source='iris_pnp',
                iris_left_x=x+.02, iris_right_x=x-.02, iris_left_y=y-.01, iris_right_y=y+.01)
        self.run_frames(iris(.08,-.05),16)
        frozen=self.adapter.baseline_snapshot()
        self.assertEqual(frozen['source'],'iris_pnp')
        self.assertAlmostEqual(frozen['values']['iris_left_x'],.10)
        for x,y,label in ((-.5,-.05,'LIEC_SANG_TRAI'),(.6,-.05,'LIEC_SANG_PHAI'),(.08,.5,'LIEC_LEN_TREN'),(.08,-.6,'LIEC_XUONG_DUOI')):
            self.run_frames(iris(.08,-.05),5)
            events,_=self.run_frames(iris(x,y),20)
            self.assertEqual([e.metadata.label for e in events],[label])
        for observation in (reading(tracking_valid=False),reading(blink=True),
                            Gaze(status='OK',face_detected=False,raw_status='KHONG_THAY_MAT')):
            self.run_frames(observation,20)
            self.assertEqual(self.adapter.gaze_state,'GAZE_INVALID')
            self.assertEqual(self.adapter.baseline_snapshot(),frozen)

    def test_iris_disagreement_drops_eye_label_but_not_validated_head_pose(self):
        def sample(yaw, left, right):
            return reading(yaw=yaw, eye_h=(left+right)/2, measurement_source='iris_pnp',
                iris_left_x=left, iris_right_x=right, iris_left_y=0., iris_right_y=0.)
        self.run_frames(sample(4, 0, 0), 16)
        self.assertFalse(self.run_frames(sample(4, .65, .25), 18)[0])
        self.assertFalse(self.adapter.valid_direction_sample())
        for yaw, direction in [(32, 'QUAY_SANG_PHAI'), (-23, 'QUAY_SANG_TRAI')]:
            events, _ = self.run_frames(sample(yaw, .65, .25), 20)
            self.assertEqual([(e.event_type, e.metadata.label) for e in events], [('head_turned', direction)])
            self.assertGreaterEqual((events[0].last_seen-events[0].first_seen).total_seconds(), 2)
            self.assertEqual(self.adapter.gaze_state, 'GAZE_INVALID')
            self.assertTrue(self.adapter.valid_direction_sample())

    def test_simultaneous_head_and_eye_directions_have_separate_timers(self):
        self.calibrate()
        self.run_frames(reading(yaw=24),7)
        events,_=self.run_frames(reading(yaw=24,eye_h=-.6),8)
        self.assertEqual([e.metadata.label for e in events],['QUAY_SANG_PHAI'])
        events,_=self.run_frames(reading(yaw=24,eye_h=-.6),8)
        self.assertEqual([e.metadata.label for e in events],['LIEC_SANG_TRAI'])
        self.assertEqual(self.adapter.head_state,'HEAD_RIGHT')
        self.assertEqual(self.adapter.gaze_state,'GAZE_LEFT')
        self.run_frames(reading(),5)
        self.assertEqual(self.adapter.head_state,'HEAD_NEUTRAL')
        self.assertEqual(self.adapter.gaze_state,'GAZE_CENTER')
        self.assertFalse(self.policy.states)

    def test_source_change_does_not_reinterpret_or_replace_baseline(self):
        self.calibrate()
        frozen=self.adapter.baseline_snapshot()
        other=reading(measurement_source='iris_pnp',iris_left_x=0,iris_right_x=0,iris_left_y=0,iris_right_y=0)
        self.assertFalse(self.run_frames(other,50)[0])
        self.assertEqual(self.adapter.gaze_calibration_status,'INCOMPATIBLE')
        self.assertEqual(self.adapter.baseline_snapshot(),frozen)
        self.run_frames(reading(),5)
        self.assertEqual(self.adapter.gaze_calibration_status,'READY')

    def test_restore_baseline_never_calibrates_to_current_away_pose(self):
        self.calibrate()
        frozen=self.adapter.baseline_snapshot()
        self.adapter=LocalWorkerAdapter('gaze')
        self.adapter.restore_baseline(frozen)
        events,_=self.run_frames(reading(pitch=-22),20)
        self.assertEqual([e.metadata.label for e in events],['CUI_XUONG_BAN'])
        self.assertEqual(self.adapter.baseline_snapshot(),frozen)

    def test_pnp_template_offset_is_calibrated_without_relaxing_neutral_quality_gate(self):
        values=dict(measurement_source='iris_pnp',iris_left_x=0,iris_right_x=0,
                    iris_left_y=0,iris_right_y=0,pitch=-16)
        self.run_frames(reading(**values,reference_pose=(0,-30,0)),20)
        self.assertIsNone(self.adapter.gaze_baseline)
        self.run_frames(reading(**values,reference_pose=(0,-6,0)),20)
        self.assertEqual(self.adapter.gaze_baseline['pitch'],-16)
        self.assertFalse(self.run_frames(reading(**values,reference_pose=(0,-6,0)),100)[0])
        values['pitch']=5
        events,_=self.run_frames(reading(**values,reference_pose=(0,15,0)),20)
        self.assertEqual([e.metadata.label for e in events],['NGUA_LEN_TREN'])
