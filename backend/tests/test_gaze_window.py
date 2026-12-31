"""Deterministic measured-time tests, no camera, wall-clock waits or model."""
from unittest import TestCase
from app.proctoring.gaze_window import GazeWindow


class GazeWindowTests(TestCase):
    def setUp(self):
        self.window = GazeWindow()
        self.t = 0.
        self.alerts = []

    def feed(self, directions=(), steps=1, valid=True):
        for _ in range(steps):
            result = self.window.update(round(self.t, 6), directions, valid=valid)
            if result: self.alerts.append(result)
            self.t += .2

    def glance(self, label='LIEC_SANG_TRAI', steps=5):
        self.feed((label,), steps)
        self.feed((), 4)  # 0.6s verified neutral return.

    def test_five_short_same_direction_glances_get_medium_review_statistics(self):
        for _ in range(5): self.glance()
        self.assertEqual(len(self.alerts), 1)
        alert=self.alerts[0]
        self.assertEqual(alert['reason'], 'repeated_direction')
        self.assertEqual(alert['glance_count'], 5)
        self.assertAlmostEqual(alert['away_seconds'], 4.0)
        self.assertEqual(alert['dominant_direction'], 'LIEC_SANG_TRAI')
        self.assertEqual(alert['dominant_share'], 1)

    def test_different_directions_use_total_limit_not_false_dominance(self):
        for label in ('LIEC_SANG_TRAI','LIEC_SANG_PHAI','LIEC_LEN_TREN') * 2:
            self.glance(label)
        self.assertFalse(self.alerts)
        self.glance('LIEC_XUONG_DUOI')
        self.assertEqual(self.alerts[0]['reason'],'total_away')
        self.assertAlmostEqual(self.alerts[0]['away_seconds'],5.)

    def test_ten_tiny_glances_have_count_threshold(self):
        for _ in range(9): self.glance(steps=2)
        self.assertFalse(self.alerts)
        self.glance(steps=2)
        self.assertEqual(self.alerts[0]['reason'],'frequent_glances')
        self.assertAlmostEqual(self.alerts[0]['away_seconds'],2.)

    def test_neutral_grace_merges_count_but_never_adds_away_time(self):
        self.feed(('LIEC_SANG_TRAI',),5)  # 0.8s actual observed away.
        self.feed((),2)                 # Brief return, excluded.
        self.feed(('LIEC_SANG_TRAI',),5)
        self.feed((),4)
        stats=self.window.stats(self.t)
        self.assertEqual(stats['glance_count'],1)
        self.assertAlmostEqual(stats['away_seconds'],1.6)

    def test_blink_missing_face_gap_and_rollback_do_not_invent_glances(self):
        for _ in range(12):
            self.feed(('LIEC_SANG_TRAI',),5)
            self.feed((),1,valid=False)
            self.feed((),4)
        self.assertFalse(self.alerts)
        self.assertEqual(self.window.stats(self.t)['away_seconds'],0)
        self.feed(('LIEC_SANG_TRAI',),5)
        self.t += 10
        self.feed(('LIEC_SANG_TRAI',),1)
        self.feed((),4)
        self.assertEqual(self.window.stats(self.t)['away_seconds'],0)
        self.glance()
        self.window.update(1,(),valid=False)
        self.assertEqual(self.window.stats(1)['away_seconds'],0)

    def test_simultaneous_head_eye_not_double_counted(self):
        self.feed(('LIEC_SANG_TRAI','QUAY_SANG_PHAI'),5)
        self.feed((),4)
        stats=self.window.stats(self.t)
        self.assertAlmostEqual(stats['away_seconds'],.8)
        self.assertAlmostEqual(stats['dominant_share'],.5)

    def test_long_continuous_episode_belongs_only_to_high_policy(self):
        self.feed(('LIEC_SANG_TRAI',),200)
        self.feed((),4)
        self.assertFalse(self.alerts)
        self.assertEqual(self.window.stats(self.t)['away_seconds'],0)

    def test_window_clips_boundary_exactly_and_expires(self):
        self.glance()  # Observed interval [0,0.8].
        self.assertAlmostEqual(self.window.stats(30.1)['away_seconds'],.7)
        self.assertEqual(self.window.stats(30.1)['glance_count'],0)
        self.assertEqual(self.window.stats(32)['away_seconds'],0)

    def test_neutral_does_not_repeat_alert_on_cooldown_without_new_evidence(self):
        for _ in range(5): self.glance()
        self.feed((),100)
        self.assertEqual(len(self.alerts),1)
        self.glance()
        self.assertEqual(len(self.alerts),2)

    def test_invalid_frames_keep_only_previous_completed_history(self):
        self.glance()
        self.feed((),3,valid=False)
        self.assertAlmostEqual(self.window.stats(self.t)['away_seconds'],.8)
        self.assertFalse(self.alerts)

    def test_endless_short_returns_cannot_postpone_total_time_warning(self):
        for _ in range(8):
            self.feed(('LIEC_SANG_TRAI',),5)
            self.feed((),2)  # Never settles for the full grace period.
        self.assertTrue(self.alerts)
        self.assertEqual(self.alerts[0]['reason'],'total_away')
        self.assertEqual(self.alerts[0]['glance_count'],1)
        self.assertGreaterEqual(self.alerts[0]['away_seconds'],5)

    def test_open_cluster_alert_does_not_repeat_when_same_cluster_settles(self):
        for _ in range(7):
            self.feed(('LIEC_SANG_TRAI',),5)
            self.feed((),2)
        self.assertEqual(len(self.alerts),1)
        self.feed((),100)
        # A small amount of additional measured away time after the first alert
        # can permit one later update, but never a periodic replay of old data.
        self.assertLessEqual(len(self.alerts),2)
        before=len(self.alerts)
        self.feed((),100)
        self.assertEqual(len(self.alerts),before)

    def test_unix_timestamp_exact_max_gap_not_dropped_by_float_rounding(self):
        self.window.update(1795579000.,('LIEC_SANG_TRAI',))
        self.window.update(1795579000.6,('LIEC_SANG_TRAI',))
        self.assertAlmostEqual(self.window.stats(1795579000.6,include_current=True)['away_seconds'],.6)
