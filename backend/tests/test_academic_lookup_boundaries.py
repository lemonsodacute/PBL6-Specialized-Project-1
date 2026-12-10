from decimal import Decimal
from unittest import TestCase
from uuid import uuid4

from app.services.support_academic import Lookup, detect_lookup, resolve_context, resolve_followup


class AcademicLookupBoundaryTests(TestCase):
    def test_vietnamese_decimal_thresholds_keep_their_units(self):
        for text, value, unit in [('Dưới 0 điểm', '0', 'points'), ('Dưới 8,25 điểm', '8.25', 'points'),
                                  ('Dưới 100%', '100', 'percent')]:
            with self.subTest(text=text):
                request = detect_lookup('Sinh viên nào đạt điểm ' + text + '?')
                self.assertEqual(request.intent, 'STUDENTS_BELOW_SCORE')
                self.assertEqual((request.threshold, request.threshold_unit, request.comparison),
                                 (Decimal(value), unit, 'lt'))
                self.assertEqual(request.scope_error, '')

    def test_out_of_range_threshold_produces_a_clarification(self):
        for threshold in ('100,01%', '1000001 điểm'):
            with self.subTest(threshold=threshold):
                request = detect_lookup('Sinh viên nào có điểm dưới ' + threshold + '?')
                self.assertTrue(request.scope_error)

    def test_explicit_exam_query_wins_over_previous_class_and_exam_context(self):
        request = Lookup(intent='EXAM_RESULT_SUMMARY', exam_query='Hệ điều hành')
        context = {'class_id':str(uuid4()), 'exam_id':str(uuid4())}
        resolved = resolve_context(request, context)
        self.assertEqual(resolved.exam_query, 'Hệ điều hành')
        self.assertIsNone(resolved.class_id)
        self.assertIsNone(resolved.exam_id)

    def test_numbered_choice_is_one_based_and_does_not_mutate_pending_input(self):
        first_id, second_id = uuid4(), uuid4()
        pending = {'field':'student_id', 'lookup':{'student_name':'minh'}, 'choices':[
            {'value':'Minh A','id':str(first_id)}, {'value':'Minh B','id':str(second_id)}]}
        for text in ('0','3'):
            self.assertIsNone(resolve_followup(text, pending).student_id)
        answer = resolve_followup('Chọn 2', pending)
        self.assertEqual(answer.student_id, second_id)
        self.assertEqual(answer.student_name, '')
        self.assertEqual(pending['lookup'], {'student_name':'minh'})
