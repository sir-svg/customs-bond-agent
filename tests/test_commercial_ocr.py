import io
import os
import unittest
from unittest.mock import patch
from PIL import Image

from commercial_ocr import DeepSeekOCR, CommercialOCRError, OCR_URL, ENGINE, parse_page_text, api_key, check_api_key, http_error_code
from main import LocalReader
from demo_ocr import synthetic_image

FAKE={'id':'ocr-example','object':'ocr.result','purpose':'text_recognition','page_count':1,
      'pages':[{'index':0,'text':'<｜ref｜>text<｜/ref｜><｜box｜>[[20, 100, 980, 200]]<｜/box｜>\nBusiness activity: Electronics retail','finish_reason':'stop'}],
      'usage':{'input_tokens':10,'output_tokens':5,'total_tokens':15}}


class CommercialOCRTests(unittest.TestCase):
    def test_request_multipart_and_evidence_from_deepseek(self):
        def transport(url,headers,body):
            self.assertEqual(url,OCR_URL);self.assertEqual(headers['Authorization'],'Bearer fictional-key-for-test')
            self.assertIn('multipart/form-data; boundary=',headers['Content-Type'])
            self.assertIn(b'name="purpose"\r\n\r\ntext_recognition',body);self.assertIn(b'name="file"; filename="scan.jpg"',body)
            return FAKE
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fictional-key-for-test'}):
            client=DeepSeekOCR(transport=transport,max_calls=1)
            reader=LocalReader(image_ocr=client.recognize,ocr_engine=ENGINE)
            doc=reader.read('synthetic.png',synthetic_image(),None)
            self.assertEqual(doc.status,'success');self.assertEqual(doc.metadata()['ocr_engine'],ENGINE)
            self.assertIn('Business activity: Electronics retail',doc.text)
            self.assertEqual(client.calls,1)
            with self.assertRaisesRegex(CommercialOCRError,'单次最多'):
                client.recognize(Image.new('RGB',(100,100)))

    def test_no_secret_no_call_and_incomplete_result(self):
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':''}):
            with self.assertRaisesRegex(CommercialOCRError,'DEEPSEEK_API_KEY'):
                DeepSeekOCR(transport=lambda *args:self.fail('must not call provider')).recognize(Image.new('RGB',(100,100)))
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fictional-key-for-test'}):
            result={'pages':[{'text':'incomplete','finish_reason':'length'}]}
            with self.assertRaisesRegex(CommercialOCRError,'不完整'):
                DeepSeekOCR(transport=lambda *args:result).recognize(Image.new('RGB',(100,100)))

    def test_normalized_box_and_markdown_label_value(self):
        lines=parse_page_text('<｜ref｜>table<｜/ref｜><｜box｜>[[0,0,500,500]]<｜/box｜>\n| Company name | Example LLC |',1000,800)
        self.assertEqual(lines[0].text,'Company name: Example LLC');self.assertEqual(lines[0].bbox,(0,0,500,400))

    def test_key_check_uses_single_bearer_and_no_document(self):
        def transport(url,headers):
            self.assertEqual(url,'https://api.deepseek.com/models')
            self.assertEqual(headers['Authorization'],'Bearer fictional-test-key')
            return {'data':[{'id':'example-model'}]}
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':' "Bearer fictional-test-key" '}):
            self.assertEqual(api_key(),'fictional-test-key');result=check_api_key(transport)
            self.assertTrue(result['ok']);self.assertNotIn('fictional-test-key',str(result))
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'key with spaces'}):
            with self.assertRaisesRegex(CommercialOCRError,'格式不正确'):api_key()

    def test_provider_error_statuses_are_distinguished(self):
        self.assertEqual(http_error_code(401),'OCR_AUTH_401')
        self.assertEqual(http_error_code(403),'OCR_FORBIDDEN_403')
        self.assertEqual(http_error_code(402),'OCR_BALANCE')


if __name__=='__main__':unittest.main()
