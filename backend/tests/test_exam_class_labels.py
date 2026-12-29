from unittest import TestCase
from uuid import uuid4

from app.models.entities import Class, ClassEnrollment, ExamAssignment
from tests import test_student_exam_state as state


class ExamClassLabelTests(TestCase):
    def setUp(self):
        s = self.state = state.StudentExamStateTests()
        self.addCleanup(s.doCleanups)
        s.setUp()
        self.exam = s.exams[2]
        self.exam.title = 'Kiểm thử phần mềm – Cuối kỳ'
        self.mine = Class(id=uuid4(), name='Kiểm thử phần mềm - Nhóm 1')
        self.other = Class(id=uuid4(), name='Kiểm thử phần mềm - Nhóm 2')
        s.db.add_all([self.mine, self.other])
        s.db.flush()
        s.db.add(ClassEnrollment(id=uuid4(), class_id=self.mine.id, student_id=s.student.id))
        for cls in (self.other, self.mine, s.fixture.cls):
            s.db.add(ExamAssignment(exam_id=self.exam.id, class_id=cls.id))
        s.db.commit()

    def test_summary_detail_and_attempts(self):
        s = self.state
        for path in (f'/exams?exam_id={self.exam.id}', f'/exams/{self.exam.id}', f'/attempts/mine?exam_id={self.exam.id}'):
            r = s.get(path)
            self.assertEqual(r.status_code, 200, r.text)
            data = r.json()['data']
            row = data[0] if isinstance(data, list) else data
            self.assertEqual(row['classes'], [{'id':str(self.mine.id), 'name':self.mine.name}])

    def test_filtered_and_individual(self):
        s = self.state
        self.assertEqual(s.get(f'/exams?class_id={self.other.id}').json()['data'], [])
        self.assertEqual(s.get(f'/attempts/mine?class_id={self.other.id}').json()['data'], [])
        self.assertEqual(s.get(f'/exams/{s.exams[0].id}').json()['data']['classes'], [])
        data = s.get(f'/exams?class_id={s.fixture.cls.id}&exam_id={self.exam.id}').json()['data']
        self.assertEqual(data[0]['classes'][0]['name'], s.fixture.cls.name)

    def test_teacher_retains_all_assigned_classes(self):
        s = self.state
        data = s.get(f'/exams/{self.exam.id}', s.fixture.teacher).json()['data']
        self.assertEqual(len(data['classes']), 3)
