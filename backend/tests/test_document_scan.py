from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from PIL import Image

from app.services.question_document_extract import DocumentError, chunk_sections, extract_document


class ScanDocumentTests(TestCase):
    def setUp(self):
        pdf = BytesIO()
        Image.new('RGB', (500, 720), 'white').save(pdf, format='PDF')
        self.data = pdf.getvalue()

    def test_scan_text_and_page_provenance(self):
        with patch('app.services.question_document_extract._scan_text',
                   return_value='Thời hạn đăng ký trước 48 giờ. Phí tối đa 45.000 đồng.') as recognize:
            result = extract_document(self.data, 'pdf')
        recognize.assert_called_once()
        self.assertIn('OCR', result['warnings'][0])
        self.assertEqual(result['image_count'], 1)
        self.assertTrue(result['images'][0]['position']['scan'])
        chunks = chunk_sections(result['sections'])
        self.assertEqual(chunks[0]['page'], 1)
        self.assertIn('48 giờ', chunks[0]['text'])
        self.assertEqual(chunks[0]['image_ids'], [])

    def test_unreadable_scan_has_no_invented_text(self):
        with patch('app.services.question_document_extract._scan_text', return_value=''):
            with self.assertRaises(DocumentError) as error:
                extract_document(self.data, 'pdf')
        self.assertEqual(error.exception.code, 'DOCUMENT_HAS_NO_TEXT')
