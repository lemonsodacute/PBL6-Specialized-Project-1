"""Legacy answer shapes and exact option-set semantics used when regrading attempts."""
from unittest import TestCase

from app.models.entities import Question, QuestionType
from app.services.grading import _mcq_correct


class GradingOptionTests(TestCase):
    def test_multi_reorders_and_deduplicates_legacy_options(self):
        question = Question(type=QuestionType.mcq_multi, correct_answer_json={'answers': ['a', 'b']})
        self.assertTrue(_mcq_correct(question, {'selected_options': ['b', 'b', 'a']}))

    def test_multi_partial_extra_and_missing_options_earn_no_credit(self):
        question = Question(type=QuestionType.mcq_multi, correct_answer_json={'correct_option_ids': ['a', 'b']})
        for selected in (None, [], ['b'], ['a', 'b', 'c']):
            with self.subTest(selected=selected):
                self.assertFalse(_mcq_correct(question, {'selected_option_ids': selected}))

    def test_single_legacy_scalar_and_list_require_exactly_one_matching_choice(self):
        question = Question(type=QuestionType.mcq_single, correct_answer_json={'correct_option': 'b'})
        for choice, expected in [('b', True), (['b'], True), ([], False), (['b', 'b'], False), ('a', False)]:
            with self.subTest(choice=choice):
                self.assertEqual(_mcq_correct(question, {'answer': choice}), expected)
