from unittest import TestCase

from pydantic import ValidationError
from proctor_worker.protocol import Detection
from proctor_worker.yolo_model import LABELS


class SixClassContractTests(TestCase):
    def test_all_six_ids_match_their_wire_labels(self):
        expected = ('person', 'book', 'cell phone', 'laptop', 'headphone', 'smartwatch')
        self.assertEqual(LABELS, expected)
        for identifier, label in enumerate(expected):
            with self.subTest(label=label):
                result = Detection(class_id=identifier, class_name=label, confidence=.9, bbox=(0, 0, 1, 1))
                self.assertEqual(result.class_name, label)

    def test_previous_seven_class_ids_and_mismatched_labels_are_rejected(self):
        for identifier, label in [(4, 'tv'), (5, 'headphone'), (6, 'smartwatch'), (-1, 'person'), (0, 'book')]:
            with self.subTest(identifier=identifier, label=label), self.assertRaises(ValidationError):
                Detection(class_id=identifier, class_name=label, confidence=.9, bbox=(0, 0, 1, 1))
