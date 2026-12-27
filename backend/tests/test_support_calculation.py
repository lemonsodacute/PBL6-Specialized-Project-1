from unittest import TestCase

from app.services.support_calculation import calculate, is_calculation


class CalculationTests(TestCase):
    def test_formatting_is_not_a_lookup(self):
        for tail in ['Chỉ trả về kết quả bằng số.', 'Chỉ viết một số.']:
            with self.subTest(tail=tail):
                self.assertEqual(calculate('Tính giá trị của biểu thức min(6 × 12000, 60000) + min(2 × 12000, 60000). ' + tail), '84000')

    def test_explanation(self):
        answer = calculate('Hãy kiểm tra lại phép tính min(5*12,45)+min(2*12,45) và giải thích bằng cách tính riêng từng hàm min.')
        self.assertEqual(answer.splitlines(), ['min(60, 45) = 45', 'min(24, 45) = 24', 'Kết quả = 69'])

    def test_exact_math(self):
        self.assertEqual(calculate('max(-8, 4) / 12'), 'max(-8, 4) = 4\nKết quả = 1/3')
        self.assertEqual(calculate('1.200.000 + 10. Chỉ ghi đáp án.'), '1200010')
        self.assertEqual(calculate('Tính (7 + 2) × 5. Chỉ viết một số.'), '45')

    def test_full_expression_required(self):
        for text in ('x+y', '1/0', 'min(1)', 'sum(3,2)', '2**32', '1.2+3', '1+2, trừ đi ba',
                     '2 + 3 và giải thích về điểm của sinh viên', '2+4. Chỉ viết tên thành phố',
                     'min(1,3) + ' + '1'*300, '1+'*42+'1'):
            with self.subTest(text=text):
                self.assertIsNone(calculate(text))

    def test_no_academic_or_record_requests(self):
        for query in ('Xem kết quả thi của tôi', 'Tính tổng điểm bài thi số 1 và 2',
                      'Tra cứu sinh viên có MSSV 1002', 'Kết quả của lớp 12'):
            self.assertFalse(is_calculation(query))
            self.assertIsNone(calculate(query))

    def test_word_problems_are_for_open_chat(self):
        query = 'Hai bộ trễ 3 và 5 ngày, mỗi ngày mất 8000 đồng, tổng phí bao nhiêu? Trình bày chi tiết.'
        self.assertTrue(is_calculation(query))
        self.assertIsNone(calculate(query))
