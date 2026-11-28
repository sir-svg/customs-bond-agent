import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from pypdf import PdfReader

import web
from cloud_access import ACCESS, COOKIE, cloud_config
from test_local_upload import multipart


class OnlineUploadTests(unittest.TestCase):
    def setUp(self):
        self.host='example-agent.onrender.com'
        self.password='fictional-test-password-only'
        self.env=patch.dict(os.environ,{'RENDER_EXTERNAL_HOSTNAME':self.host,'BOND_TEST_UPLOAD_PASSWORD':self.password})
        self.env.start();ACCESS.clear();ACCESS.next_attempt=0;self.cookie=''

    def tearDown(self):
        ACCESS.clear();self.env.stop()

    def call(self,path,method='GET',parts=(),login=None,origin=None,consent=True,cookie=True,async_request=False,ocr_test=False,screening='on',consent_value=None):
        result={}
        def start(status,headers):result.update(status=status,headers=dict(headers))
        ct,body=multipart(parts)
        if login is not None:
            ct,body='application/json',json.dumps({'password':login}).encode()
        environ={'REQUEST_METHOD':method,'PATH_INFO':path,'HTTP_HOST':self.host,'HTTP_ORIGIN':origin or 'https://'+self.host,
                 'HTTP_COOKIE':self.cookie if cookie else '', 'HTTP_X_BOND_CONSENT':(consent_value or ('synthetic-ocr' if ocr_test else 'test-only')) if consent else '',
                 'HTTP_X_BOND_ASYNC':'1' if async_request else '',
                 'HTTP_X_BOND_SENSITIVE_SCREENING':screening,
                 'CONTENT_LENGTH':str(len(body)),'CONTENT_TYPE':ct,'wsgi.input':io.BytesIO(body)}
        result['body']=b''.join(web.app(environ,start));return result

    def login(self):
        response=self.call('/api/test-login','POST',login=self.password)
        self.assertEqual(response['status'],'200 OK')
        header=response['headers']['Set-Cookie'];self.assertIn('HttpOnly',header);self.assertIn('Secure',header);self.assertIn('SameSite=Strict',header)
        self.cookie=header.split(';')[0];self.assertTrue(self.cookie.startswith(COOKIE+'='))

    def new_format(self,name='Example Delta LLC'):
        return web.text_pdf(['FICTIONAL BUSINESS PROFILE',f'Company name: {name}','Registration number:', 'DEMO-XYZ1',
                             'Company type: LLC','Formation date: 2024-06-20','Contact email: ops@example.invalid',
                             'Requested bond limit: $50000','Primary merchandise: Electronics','Business activity: Retail'])

    def zip_parts(self,*docs):
        stream=io.BytesIO()
        with ZipFile(stream,'w') as z:
            for name,data in docs:z.writestr(name,data)
        return [('documents','case.zip',stream.getvalue())]

    def test_protected_online_pipeline_for_unseen_documents(self):
        caps=json.loads(self.call('/api/capabilities')['body']);self.assertTrue(caps['cloud_test_upload']);self.assertFalse(caps['authenticated'])
        parts=self.zip_parts(('different-business-profile.pdf',self.new_format()))
        self.assertEqual(self.call('/api/analyze','POST',parts=parts)['status'],'401 Unauthorized')
        self.assertEqual(self.call('/api/test-login','POST',login=self.password,origin='https://elsewhere.invalid')['status'],'403 Forbidden')
        self.login()
        self.assertEqual(self.call('/api/analyze','POST',parts=parts,consent=False)['status'],'400 Bad Request')
        ans=self.call('/api/analyze','POST',parts=parts)
        self.assertEqual(ans['status'],'200 OK',ans['body'][:200]);data=json.loads(ans['body'])
        self.assertEqual(data['fields'],166);self.assertEqual(data['filled']+data['empty'],166)
        self.assertIn('内置原版',data['template_source'])
        self.assertEqual(self.call('/test-result/form.pdf',cookie=False)['status'],'401 Unauthorized')
        fields=PdfReader(io.BytesIO(self.call('/test-result/form.pdf')['body'])).get_fields()
        self.assertEqual(fields['b001']['/V'],'Example Delta LLC');self.assertEqual(fields['b005']['/V'],'DEMO-XYZ1')
        self.assertEqual(fields['a004']['/V'],'50000');self.assertEqual(fields['d001']['/V'],'Electronics');self.assertEqual(fields['b008']['/V'],'Retail')
        self.assertFalse(fields['j013'].get('/V'))
        self.assertEqual(self.call('/api/clear','POST')['status'],'200 OK');self.assertEqual(self.call('/test-result/form.pdf')['status'],'404 Not Found')

    def test_zip_template_is_ignored_in_favor_of_original_fixed_template(self):
        self.login()
        with tempfile.TemporaryDirectory(dir=web.ROOT) as tmp:
            p=Path(tmp)/'blank.pdf';web.write_demo_template(p);stream=io.BytesIO()
            with ZipFile(stream,'w') as z:
                z.writestr('new-profile.pdf',self.new_format());z.writestr('blank.pdf',p.read_bytes())
        response=self.call('/api/analyze','POST',parts=[('documents','case.zip',stream.getvalue())])
        self.assertEqual(response['status'],'200 OK',response['body'][:200]);info=json.loads(response['body']);self.assertEqual(info['documents'],1)
        self.assertIn('内置原版',info['template_source'])
        self.assertTrue(any('已忽略' in w for w in info['warnings']))
        from fixed_template import read_template
        actual=PdfReader(io.BytesIO(self.call('/test-result/form.pdf')['body']))
        original=PdfReader(io.BytesIO(read_template()))
        self.assertEqual({k:v.get('/TU') for k,v in actual.get_fields().items()},{k:v.get('/TU') for k,v in original.get_fields().items()})

    def test_sensitive_document_is_rejected_and_logout_revokes_session(self):
        self.login()
        with patch('commercial_ocr.DeepSeekOCR._http',side_effect=AssertionError('text preflight must reject before external API')) as http:
            response=self.call('/api/analyze','POST',parts=self.zip_parts(('simulated.pdf',web.text_pdf(['SSN: 000-00-0000']))));http.assert_not_called()
        self.assertEqual(response['status'],'400 Bad Request');self.assertIn('本机',json.loads(response['body'])['error'])
        self.assertEqual(self.call('/api/test-logout','POST')['status'],'200 OK')
        self.assertEqual(self.call('/api/analyze','POST',parts=self.zip_parts(('case.pdf',self.new_format())))['status'],'401 Unauthorized')

    def test_sensitive_filename_is_blocked_before_any_document_read_or_ocr(self):
        self.login()
        with patch('local_upload.LocalReader.read',side_effect=AssertionError('must not parse identity file')) as reader:
            answer=self.call('/api/analyze','POST',parts=self.zip_parts(('profile.pdf',self.new_format()),('passport.jpg',b'not a real identity document')))
        self.assertEqual(answer['status'],'400 Bad Request');self.assertIn('本机',json.loads(answer['body'])['error']);reader.assert_not_called()

    def test_conflicting_values_are_not_written(self):
        self.login()
        ans=self.call('/api/analyze','POST',parts=self.zip_parts(('one.pdf',self.new_format()),('two.pdf',self.new_format('Different Example LLC'))))
        self.assertEqual(ans['status'],'200 OK');info=json.loads(ans['body']);self.assertTrue(any(x['field_id']=='b001' and '冲突' in x['reason'] for x in info['missing']))

    def test_render_proxy_host_and_missing_secret_are_handled_explicitly(self):
        with patch.dict(os.environ,{'BOND_TEST_UPLOAD_ORIGIN':'https://example-agent.onrender.com'}):
            self.assertEqual(cloud_config(),('https://example-agent.onrender.com','ready'))
            self.assertTrue(json.loads(self.call('/api/capabilities')['body'])['cloud_test_upload'])
            # A reverse proxy's internal Host never controls trusted origin.
            response={}
            def start(status,headers):response['status']=status
            payload=b''.join(web.app({'REQUEST_METHOD':'GET','PATH_INFO':'/api/capabilities','HTTP_HOST':'internal-proxy'},start))
            self.assertTrue(json.loads(payload)['cloud_test_upload'])
        with patch.dict(os.environ,{'BOND_TEST_UPLOAD_PASSWORD':''}):
            status=json.loads(self.call('/api/capabilities')['body'])
            self.assertFalse(status['cloud_test_upload']);self.assertEqual(status['cloud_config_status'],'password_missing')

    def test_online_zip_accepts_10_documents_and_reports_count_limit(self):
        from local_upload import expand_files, UploadError
        def bundle(count):
            stream=io.BytesIO()
            with ZipFile(stream,'w') as z:
                for i in range(count):
                    z.writestr(f'sample-{i}.txt',b'Fictional test document')
                z.writestr('__MACOSX/._sample-0.txt',b'ignore')
            return stream.getvalue()
        self.assertEqual(len(expand_files([('test.zip',bundle(10))],cloud_test=True)),10)
        with self.assertRaisesRegex(UploadError,'超过 20 份'):
            expand_files([('test.zip',bundle(21))],cloud_test=True)

    def test_paid_ocr_only_after_login_with_confirmed_test_and_background_result(self):
        from test_commercial_ocr import FAKE
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fictional-key-for-test'}),patch('commercial_ocr.DeepSeekOCR._http',return_value=FAKE) as http:
            self.assertEqual(self.call('/api/ocr-test','POST',ocr_test=True)['status'],'401 Unauthorized')
            http.assert_not_called();self.login()
            self.assertEqual(self.call('/api/ocr-test','POST',ocr_test=True,consent=False)['status'],'400 Bad Request')
            http.assert_not_called()
            response=self.call('/api/ocr-test','POST',ocr_test=True,async_request=True)
            self.assertEqual(response['status'],'202 Accepted')
            for _ in range(100):
                job=json.loads(self.call('/api/job')['body'])
                if job['status']!='running':break
                time.sleep(.05)
            self.assertEqual(job['status'],'done',job);info=job['result'];self.assertTrue(info['ocr_demo']);self.assertEqual(http.call_count,1)
            fields=PdfReader(io.BytesIO(self.call('/test-result/form.pdf')['body'])).get_fields()
            self.assertEqual(fields['b008']['/V'],'Electronics retail')
            self.assertEqual(self.call('/test-result/ocr-example.png')['headers']['Content-Type'],'image/png')
            self.call('/api/clear','POST')

    def test_image_upload_without_commercial_key_reports_configuration(self):
        from demo_ocr import synthetic_image
        self.login()
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':''}):
            ans=self.call('/api/analyze','POST',parts=self.zip_parts(('profile.png',synthetic_image())))
            self.assertEqual(ans['status'],'400 Bad Request');self.assertIn('DEEPSEEK_API_KEY',json.loads(ans['body'])['error'])

    def test_key_check_is_authenticated_and_discloses_no_secret(self):
        from commercial_ocr import CommercialOCRError
        with patch('commercial_ocr.check_api_key',return_value={'ok':True,'message':'认证通过'}) as checker:
            self.assertEqual(self.call('/api/ocr-auth-check','POST')['status'],'401 Unauthorized');checker.assert_not_called()
            self.login();ans=self.call('/api/ocr-auth-check','POST');self.assertEqual(ans['status'],'200 OK');checker.assert_called_once()
        with patch('commercial_ocr.check_api_key',side_effect=CommercialOCRError('OCR_AUTH_401')):
            ans=self.call('/api/ocr-auth-check','POST');self.assertEqual(ans['status'],'400 Bad Request');self.assertIn('HTTP 401',json.loads(ans['body'])['error'])

    def test_authorized_screening_off_processes_identity_packet_but_masks_reports(self):
        from test_commercial_ocr import FAKE
        from demo_ocr import synthetic_image
        self.login()
        # Synthetic placeholders only; never call the real commercial API in tests.
        packet=self.zip_parts(('business-profile.pdf',self.new_format()),('SSN.txt',b'Example\nPerson\nSSN: 000-00-0000\n'),('passport.jpg',synthetic_image()))
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'fictional-key-for-test'}),patch('commercial_ocr.DeepSeekOCR._http',return_value=FAKE) as http:
            self.assertEqual(self.call('/api/analyze','POST',parts=packet,screening='on')['status'],'400 Bad Request')
            self.assertEqual(self.call('/api/analyze','POST',parts=packet,screening='off')['status'],'400 Bad Request')
            http.assert_not_called()
            ans=self.call('/api/analyze','POST',parts=packet,screening='off',consent_value='authorized-sensitive',async_request=True)
            self.assertEqual(ans['status'],'202 Accepted')
            for _ in range(100):
                job=json.loads(self.call('/api/job')['body'])
                if job['status']!='running':break
                time.sleep(.05)
            self.assertEqual(job['status'],'done',job);info=job['result'];self.assertEqual(info['documents'],3)
            self.assertEqual(info['successful'],3);self.assertEqual(info['sensitive_screening'],'authorized_disabled');self.assertEqual(http.call_count,1)
            for name in ('company_profile.json','analysis.json','filled.json','empty.json'):
                raw=self.call('/test-result/'+name)['body'];self.assertNotIn(b'000-00-0000',raw)
            fields=PdfReader(io.BytesIO(self.call('/test-result/form.pdf')['body'])).get_fields()
            self.assertFalse(fields['b013'].get('/V'));self.assertFalse(fields['j013'].get('/V'))
            self.call('/api/clear','POST')


if __name__=='__main__':unittest.main()
