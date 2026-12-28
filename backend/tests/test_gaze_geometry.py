"""Run with .venv-proctor (MediaPipe + numpy); no camera or model load."""
from importlib.util import find_spec
import math
from unittest import SkipTest, TestCase
from unittest.mock import patch
from types import SimpleNamespace
if find_spec('mediapipe') is None:
    # The API environment has no MediaPipe by design; CI runs this file in the worker environment.
    raise SkipTest('MediaPipe is installed only in the proctor worker environment')
import numpy as np
import cv2
from proctor_worker.gaze_detector import (GazeAndHeadTracker, head_pose, eye_from_blendshapes,
    normalized_irises, pnp_head_pose, POSE_INDICES, POSE_POINTS, camera_matrix)


class GazeGeometryTests(TestCase):
    def test_cropped_chin_is_visible_as_clipped_preview_not_valid_pose(self):
        points = [SimpleNamespace(x=.5, y=.4, z=0) for _ in range(478)]
        points[0].x, points[1].x, points[152].y = .25, .7, 1.1
        tracker = GazeAndHeadTracker.__new__(GazeAndHeadTracker)
        tracker.mesh = SimpleNamespace(detect=lambda _: SimpleNamespace(face_landmarks=[points]))
        result = tracker.analyze_frame(np.zeros((480, 640, 3), dtype=np.uint8))
        self.assertEqual(result.face_bbox, (.25, .4, .7, 1.))
        self.assertFalse(result.tracking_valid)
        self.assertEqual(result.quality_reason, 'out_of_frame')
        self.assertEqual(points[152].y, 1.1)
        points[152].y = float('nan')
        self.assertIsNone(tracker.analyze_frame(np.zeros((480, 640, 3), dtype=np.uint8)).face_bbox)

    def test_known_metric_rotations(self):
        # Canonical face normal +Z. Positive metric Rx points the nose DOWN;
        # positive metric Ry points it image-right (the student's LEFT).
        for yaw, pitch, roll in ((0, 0, 0), (25, 0, 0), (-25, 0, 0),
                                 (0, 25, 0), (0, -25, 0), (0, 0, 25), (20, -15, 10)):
            x, y, z = map(math.radians, (-pitch, -yaw, -roll))
            rx = np.array([[1, 0, 0], [0, math.cos(x), -math.sin(x)], [0, math.sin(x), math.cos(x)]])
            ry = np.array([[math.cos(y), 0, math.sin(y)], [0, 1, 0], [-math.sin(y), 0, math.cos(y)]])
            rz = np.array([[math.cos(z), -math.sin(z), 0], [math.sin(z), math.cos(z), 0], [0, 0, 1]])
            matrix = np.eye(4)
            matrix[:3, :3] = (rz @ ry @ rx) * 1.2
            np.testing.assert_allclose(head_pose(matrix), (yaw, pitch, roll), atol=1e-6)

    def test_degenerate_affine_matrices_are_not_projected_to_plausible_pose(self):
        bad = [np.zeros((4, 4)), np.diag([0, 1, 1, 1]), np.diag([1, 8, 1, 1]),
               np.diag([-1, 1, 1, 1]), np.full((4, 4), np.nan), np.eye(3)]
        for matrix in bad:
            with self.subTest(matrix=matrix.tolist()), self.assertRaises(ValueError):
                head_pose(matrix)

    def test_eye_names_use_student_anatomical_direction(self):
        neutral = {name: 0.0 for name in ('eyeLookOutLeft', 'eyeLookInRight',
            'eyeLookInLeft', 'eyeLookOutRight', 'eyeLookUpLeft', 'eyeLookUpRight',
            'eyeLookDownLeft', 'eyeLookDownRight', 'eyeBlinkLeft', 'eyeBlinkRight')}
        for pair, axis, expected in ((('eyeLookOutLeft', 'eyeLookInRight'), 0, -.8),
                                    (('eyeLookInLeft', 'eyeLookOutRight'), 0, .8),
                                    (('eyeLookUpLeft', 'eyeLookUpRight'), 1, .8),
                                    (('eyeLookDownLeft', 'eyeLookDownRight'), 1, -.8)):
            scores = {**neutral, **dict.fromkeys(pair, .8)}
            self.assertAlmostEqual(eye_from_blendshapes(scores)[axis], expected)

    def test_missing_scores_are_unknown_and_one_closed_eye_is_blink(self):
        with self.assertRaises(ValueError):
            eye_from_blendshapes({})
        scores = {name: 0.0 for name in ('eyeLookOutLeft', 'eyeLookInRight',
            'eyeLookInLeft', 'eyeLookOutRight', 'eyeLookUpLeft', 'eyeLookUpRight',
            'eyeLookDownLeft', 'eyeLookDownRight', 'eyeBlinkLeft', 'eyeBlinkRight')}
        scores['eyeBlinkLeft'] = .9
        self.assertTrue(eye_from_blendshapes(scores)[2])

    def test_partial_landmarks_missing_matrix_and_binocular_disagreement_are_unknown(self):
        # This test isolates the guards; separate projectPoints tests exercise PnP.
        self.enterContext(patch('proctor_worker.gaze_detector.pnp_head_pose', return_value=(0, 0, 0)))
        points = [SimpleNamespace(x=.5, y=.5, z=0) for _ in range(478)]
        for index, x in ((33,.25), (133,.4), (468,.32), (362,.6), (263,.75), (473,.67)):
            points[index] = SimpleNamespace(x=x, y=.4, z=0)
        values = dict.fromkeys(('eyeLookOutLeft','eyeLookInRight','eyeLookInLeft','eyeLookOutRight',
            'eyeLookUpLeft','eyeLookUpRight','eyeLookDownLeft','eyeLookDownRight','eyeBlinkLeft','eyeBlinkRight'), 0.)
        scores = [SimpleNamespace(category_name=k, score=v) for k,v in values.items()]
        tracker = GazeAndHeadTracker.__new__(GazeAndHeadTracker)
        for faces, matrices, blends, reason in (
                ([points[:100]], [np.eye(4)], [scores], 'landmarks'),
                ([points], [], [scores], 'pose'),
                ([points], [np.zeros((4,4))], [scores], 'pose'),
                ([points, points], [np.eye(4)], [scores], 'multiple_faces'),
                ([points], [np.eye(4)], [], 'eyes')):
            result = SimpleNamespace(face_landmarks=faces, facial_transformation_matrixes=matrices,
                                     face_blendshapes=blends)
            tracker.mesh = SimpleNamespace(detect=lambda _image: result)
            reading = tracker.analyze_frame(np.zeros((480,640,3), dtype=np.uint8))
            self.assertTrue(reading.face_detected)
            self.assertFalse(reading.tracking_valid)
            self.assertEqual(reading.quality_reason, reason)
            self.assertIsNone(reading.pitch)
        values['eyeLookInLeft'] = .9
        with self.assertRaises(ValueError): eye_from_blendshapes(values)


class IrisPnPGeometryTests(TestCase):
    @staticmethod
    def eyes(x=0., y=0., scale=1., angle=0., offset=(0., 0.)):
        xy = np.full((478, 2), [320., 240.])
        for a, b, iris, tops, bottoms, center in (
                (33,133,468,(159,158),(145,153), (220.,240.)),
                (362,263,473,(385,386),(380,374), (420.,240.))):
            center = np.array(center)
            xy[a], xy[b] = center+[-40,0], center+[40,0]
            xy[iris] = center+[-40*x, -12*y]
            xy[list(tops)] = center+[0,-12]
            xy[list(bottoms)] = center+[0,12]
        theta = math.radians(angle)
        r = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]])
        xy = (xy - [320,240]) @ r.T * scale + [320,240] + offset
        return [SimpleNamespace(x=x/640, y=y/480, z=0) for x,y in xy]

    def test_iris_four_directions_are_student_relative_and_translation_scale_roll_invariant(self):
        for x,y in ((0,0),(-.5,0),(.5,0),(0,.5),(0,-.5)):
            for scale,angle,offset in ((1,0,(0,0)),(.6,20,(70,-50)),(1.2,-15,(-60,40))):
                with self.subTest(x=x,y=y,scale=scale):
                    result = normalized_irises(self.eyes(x,y,scale,angle,offset),640,480)
                    for side in ('left','right'):
                        self.assertAlmostEqual(result[f'iris_{side}_x'],x)
                        self.assertAlmostEqual(result[f'iris_{side}_y'],y)
                    # Same normalized landmarks at a different image resolution.
                    np.testing.assert_allclose(list(normalized_irises(self.eyes(x,y,scale,angle,offset),1280,960).values()),list(result.values()))

    def test_closed_eye_and_iris_outside_eye_are_invalid(self):
        points=self.eyes()
        for i in (159,158,145,153): points[i].y=.5
        with self.assertRaises(ValueError): normalized_irises(points,640,480)
        with self.assertRaises(ValueError): normalized_irises(self.eyes(y=2),640,480)

    def test_pnp_recovers_known_rotations_independent_of_translation_and_distance(self):
        for yaw,pitch,roll in ((0,0,0),(-25,0,0),(25,0,0),(0,25,0),(0,-25,0),(0,0,-30),(0,0,30),(22,-18,12)):
            x,y,z = map(math.radians,(-pitch,yaw,roll))
            rx=np.array([[1,0,0],[0,math.cos(x),-math.sin(x)],[0,math.sin(x),math.cos(x)]])
            ry=np.array([[math.cos(y),0,math.sin(y)],[0,1,0],[-math.sin(y),0,math.cos(y)]])
            rz=np.array([[math.cos(z),-math.sin(z),0],[math.sin(z),math.cos(z),0],[0,0,1]])
            rvec,_=cv2.Rodrigues(rz@ry@rx)
            for translation in ((0.,0.,60.),(8.,-5.,95.),(-6.,4.,45.)):
                projected,_=cv2.projectPoints(POSE_POINTS,rvec,np.array(translation),camera_matrix(640,480),None)
                points=[SimpleNamespace(x=.5,y=.5,z=0) for _ in range(478)]
                for i,xy in zip(POSE_INDICES,projected[:,0]): points[i]=SimpleNamespace(x=xy[0]/640,y=xy[1]/480,z=0)
                with self.subTest(pose=(yaw,pitch,roll),translation=translation):
                    np.testing.assert_allclose(pnp_head_pose(points,640,480),(yaw,pitch,roll),atol=1e-4)

    def test_degenerate_pnp_landmarks_rejected(self):
        points=[SimpleNamespace(x=.5,y=.5,z=0) for _ in range(478)]
        with self.assertRaises(ValueError): pnp_head_pose(points,640,480)
