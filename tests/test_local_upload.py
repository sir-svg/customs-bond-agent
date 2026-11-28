import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader

import web
from local_upload import ResultStore, UploadError, expand_files


def multipart(parts):
    boundary = 'bond-upload-test-boundary'
    chunks = []
    for field, filename, data in parts:
        name = f'Content-Disposition: form-data; name="{field}"'
        if filename:
            name += f'; filename="{filename}"'
        chunks.append(f'--{boundary}\r\n{name}\r\n\r\n'.encode() + data + b'\r\n')
    return f'multipart/form-data; boundary={boundary}', b''.join(chunks) + f'--{boundary}--\r\n'.encode()


class LocalUploadTests(unittest.TestCase):
    def setUp(self):
        self.old_mode, self.old_results = web.LOCAL_UPLOAD, web.LOCAL_RESULTS
        web.LOCAL_UPLOAD, web.LOCAL_RESULTS = True, ResultStore()
        self.host = f'127.0.0.1:{os.environ.get("PORT", "8000")}'

    def tearDown(self):
        web.LOCAL_RESULTS.clear()
        web.LOCAL_UPLOAD, web.LOCAL_RESULTS = self.old_mode, self.old_results

    def call(self, path, method='GET', parts=(), origin=None, auth=True, host=None):
        out = {}
        def start(status, headers):
            out.update(status=status, headers=dict(headers))
        ctype, data = multipart(parts)
        env = {'REQUEST_METHOD': method, 'PATH_INFO': path, 'HTTP_HOST': host or self.host,
               'HTTP_ORIGIN': origin or 'http://' + self.host, 'HTTP_X_BOND_TOKEN': web.LOCAL_TOKEN if auth else 'wrong',
               'CONTENT_LENGTH': str(len(data)), 'CONTENT_TYPE': ctype, 'wsgi.input': io.BytesIO(data)}
        out['body'] = b''.join(web.app(env, start))
        return out

    def demo_zip(self):
        stream = io.BytesIO()
        with ZipFile(stream, 'w') as z:
            for name, content in web.synthetic_input():
                z.writestr(name, content)
            z.writestr('supplement.txt', '申请保额：50,000 USD\n进口商品：电子配件\n运输方式：海运\n'.encode())
            z.writestr('__MACOSX/._foo.txt', b'ignore')
        return stream.getvalue()

    def test_local_upload_analysis_and_pdf(self):
        answer = self.call('/api/analyze', 'POST', [('documents','demo.zip',self.demo_zip()),('role',None,b'Importer')])
        self.assertEqual(answer['status'], '200 OK', answer['body'][:200])
        info = json.loads(answer['body'])
        self.assertEqual(info['documents'], 4)
        self.assertEqual(info['filled'], 24)
        self.assertEqual(info['filled'] + info['empty'], 166)
        base = info['download_base']
        pdf = PdfReader(io.BytesIO(self.call(base+'form.pdf')['body']))
        fields = pdf.get_fields()
        self.assertEqual(fields['a004']['/V'], '50000')
        self.assertEqual(fields['d001']['/V'], 'Electronic accessories')
        self.assertEqual(fields['d016']['/V'], 'Ocean')
        self.assertFalse(fields['j013'].get('/V'))
        self.assertEqual(self.call('/api/clear', 'POST')['status'], '200 OK')
        self.assertEqual(self.call(base+'form.pdf')['status'], '404 Not Found')

    def test_analysis_uses_builtin_template_without_uploading_one(self):
        ans = self.call('/api/analyze','POST',[('documents','example.zip',self.demo_zip()),('role',None,b'')])
        self.assertEqual(ans['status'], '200 OK')
        info = json.loads(ans['body'])
        self.assertTrue(info['has_form'])
        self.assertGreater(info['recognized'], 10)
        self.assertIn('analysis.json', info['downloads'])
        self.assertIn('form.pdf', info['downloads'])
        self.assertIn('内置原版',info['template_source'])

    def test_only_local_origin_and_token(self):
        self.assertEqual(self.call('/api/analyze','POST',auth=False)['status'],'403 Forbidden')
        self.assertEqual(self.call('/api/analyze','POST',origin='https://example.invalid')['status'],'403 Forbidden')
        self.assertEqual(self.call('/api/capabilities',host='example.invalid')['status'],'403 Forbidden')

    def test_zip_skip_metadata_and_reject_unknown(self):
        self.assertEqual(len(expand_files([('demo.zip', self.demo_zip())])), 4)
        with self.assertRaises(UploadError):
            expand_files([('bad.zip',b'bad zip')])
        with self.assertRaises(UploadError):
            expand_files([('unsupported.exe',b'fake')])

    def test_reject_filled_or_invalid_pdf_template(self):
        answer = self.call('/api/analyze','POST',[('documents','demo.zip',self.demo_zip()),('template','invalid.pdf',b'not a pdf')])
        self.assertEqual(answer['status'],'400 Bad Request')
        direct = self.call('/api/analyze','POST',[('documents','document.pdf',web.text_pdf(['Fictional business profile']))])
        self.assertEqual(direct['status'],'400 Bad Request')


if __name__ == '__main__':
    unittest.main()
