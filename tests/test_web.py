import io
import json
import unittest

from pypdf import PdfReader

from web import app


def call(path='/', method='GET'):
    result = {}

    def start(status, headers):
        result.update(status=status, headers=dict(headers))

    result['body'] = b''.join(app({'REQUEST_METHOD': method, 'PATH_INFO': path}, start))
    return result


class WebDemoTests(unittest.TestCase):
    def test_page_assets_and_health(self):
        html = call()
        self.assertEqual(html['status'], '200 OK')
        self.assertIn('运行虚构示例'.encode(), html['body'])
        self.assertIn(b'id="upload-panel"', html['body'])
        caps = json.loads(call('/api/capabilities')['body'])
        self.assertFalse(caps['local_upload'])
        self.assertIsNone(caps['token'])
        for endpoint in ('/style.css', '/app.js', '/healthz'):
            self.assertEqual(call(endpoint)['status'], '200 OK')
        self.assertEqual(call('/upload_checks.js')['status'],'200 OK')
        self.assertIn('self', html['headers']['Content-Security-Policy'])

    def test_no_upload_or_arbitrary_file_access(self):
        self.assertEqual(call('/api/demo', 'POST')['status'], '405 Method Not Allowed')
        self.assertEqual(call('/api/analyze', 'POST')['status'], '405 Method Not Allowed')
        self.assertEqual(call('/download/../main.py')['status'], '404 Not Found')
        self.assertEqual(call('/healthz', 'HEAD')['body'], b'')

    def test_demo_outputs_are_consistent_and_editable(self):
        payload = json.loads(call('/api/demo')['body'])
        self.assertTrue(payload['example_only'])
        self.assertEqual(payload['documents'], 4)
        self.assertEqual(payload['filled'], 22)
        self.assertTrue(payload['ocr_demo'])
        ocr_files = [f for f in payload['files'] if f['method'] == 'OCR']
        self.assertEqual(len(ocr_files), 1)
        self.assertGreater(ocr_files[0]['recognized_lines'], 0)
        image = call('/download/ocr-example.png')
        self.assertEqual(image['headers']['Content-Type'], 'image/png')
        self.assertTrue(image['body'].startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(payload['filled'] + payload['empty'], 166)
        form = call('/download/form.pdf')
        self.assertEqual(form['headers']['Content-Type'], 'application/pdf')
        self.assertIn('attachment;', form['headers']['Content-Disposition'])
        pdf = PdfReader(io.BytesIO(form['body']))
        self.assertEqual(len(pdf.pages), 11)
        fields = pdf.get_fields()
        self.assertEqual(len(fields), 166)
        from fixed_template import read_template
        original=PdfReader(io.BytesIO(read_template())).get_fields()
        self.assertEqual({k:v.get('/TU') for k,v in fields.items()},{k:v.get('/TU') for k,v in original.items()})
        self.assertEqual(fields['b001']['/V'], 'Example Harbor Demo LLC')
        self.assertEqual(fields['b008']['/V'], 'Electronics retail')
        for fid in ('b013', 'c006', 'j010', 'j013'):
            self.assertFalse(fields[fid].get('/V'))
        filled = json.loads(call('/download/filled.json')['body'])
        empty = json.loads(call('/download/empty.json')['body'])
        filled_ids = {item['field_id'] for item in filled}
        empty_ids = {item['field_id'] for item in empty}
        self.assertEqual(filled_ids, {key for key, val in fields.items() if val.get('/V')})
        self.assertEqual(empty_ids, set(fields) - filled_ids)
        self.assertTrue(all(item['source'] for item in filled))
        self.assertTrue(any('business_profile.png' in s['file'] for item in filled if item['field_id']=='b008' for s in item['source']))
        profile = json.loads(call('/download/company_profile.json')['body'])
        self.assertEqual(set(profile), {'company', 'person', 'contact', 'documents'})


if __name__ == '__main__':
    unittest.main()
