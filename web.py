"""Render demo with protected, permission-based online uploads and local uploads."""
from __future__ import annotations

import argparse
import io
import json
import os
import secrets
import hashlib
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
import sys
from wsgiref.simple_server import make_server, WSGIRequestHandler

import pymupdf as fitz
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject

from main import LocalReader, build_archive, load_mapping, make_pdf
from fixed_template import read_template, TEMPLATE_LABEL


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static'
LOCK = Lock()
DEMO_LOCK = Lock()
CACHE = None
LOCAL_UPLOAD = False
LOCAL_TOKEN = secrets.token_urlsafe(32)
LOCAL_RESULTS = None
PAGE_GROUPS = (
    (('a', 1, 12), ('b', 1, 2)), (('b', 3, 20),), (('b', 21, 25), ('c', 1, 10)),
    (('c', 11, 20), ('d', 1, 5)), (('d', 6, 23),), (('d', 24, 29), ('e', 1, 10)),
    (('e', 11, 14), ('f', 1, 9)), (('f', 10, 14), ('g', 1, 10)),
    (('g', 11, 11), ('h', 1, 14)), (('h', 15, 18), ('i', 1, 9), ('j', 1, 1)),
    (('j', 2, 14),),
)
LABELS = {
    'a001': 'Service requested', 'a004': 'Requested bond limit',
    'b001': 'Legal company name', 'b003': 'Entity type', 'b004': 'Place of formation',
    'b005': 'State file number', 'b006': 'Formation date', 'b007': 'Years in operation', 'b008': 'Business activity or industry',
    'b009': 'Business role', 'b010': 'Employer identification number', 'b011': 'Importer number (demo rule)',
    'b013': 'Sensitive identifier (if relevant)', 'b017': 'Principal street address',
    'b019': 'City, state, ZIP and country', 'b020': 'Principal address type',
    'b021': 'Mailing address if different', 'b022': 'Actual country of operation',
    'b023': 'Nonresident importer', 'c001': 'Primary contact name', 'c002': 'Contact title',
    'c003': 'Primary email', 'c004': 'Primary phone', 'c006': 'Authorized signer',
    'c007': 'Authorized signer title', 'c008': 'Authorization basis', 'c009': 'Owner name and title',
    'c010': 'Ownership percentage and address', 'd001': 'Primary merchandise',
    'j001': 'Formation proof available', 'j002': 'EIN proof available', 'j005': 'Address support available',
    'j010': 'Applicant confirmation', 'j011': 'Authorized officer', 'j012': 'Draft preparation date',
    'j013': 'Applicant signature',
}
LABELS_ZH = {
    'b001': '公司法定名称', 'b003': '公司类型', 'b004': '注册地点', 'b005': '州登记编号',
    'b006': '成立日期', 'b007': '已经营年数', 'b008': '经营业务（图片 OCR）', 'b009': '申请角色', 'b010': '公司税号',
    'b011': '进口商编号', 'b017': '街道地址', 'b019': '城市、州和邮编', 'b020': '地址用途',
    'c001': '主要联系人', 'c002': '联系人职务', 'c003': '联系邮箱', 'c004': '联系电话',
    'c009': '成员姓名和职务', 'c010': '持股比例', 'j001': '公司注册证明',
    'j002': '税号证明', 'j012': '草稿生成日期',
}


def text_pdf(lines):
    with fitz.open() as pdf:
        page = pdf.new_page()
        for i, line in enumerate(lines):
            page.insert_text((52, 60 + i * 18), line, fontsize=11)
        return pdf.tobytes()


def synthetic_input():
    # Deliberately invalid agency identifiers; reserved example domain/phone data.
    articles = text_pdf([
        'ARTICLES OF ORGANIZATION', 'CA LIMITED LIABILITY COMPANY', 'STATE OF CALIFORNIA',
        'Limited Liability Company Name', 'Example Harbor Demo LLC',
        'Initial Street Address of Principal Office of LLC', 'Principal Address',
        '10 EXAMPLE AVE', 'DEMO CITY, CA 90000', 'Mailing Address',
        '10 EXAMPLE AVE', 'DEMO CITY, CA 90000', 'The LLC will be managed by',
        'One Manager', 'TAYLOR PERSON', 'Organizer Signature',
        'File No.: DEMO-00001', 'Date Filed: 06/20/2024',
    ])
    tax = text_pdf([
        'FICTIONAL SAMPLE - NOT AN IRS DOCUMENT', 'Employer ID Number 00-0000000',
        'EXAMPLE HARBOR DEMO LLC', 'TAYLOR EXAMPLE PERSON SOLE MBR',
    ])
    return [('sample/公司章程.pdf', articles), ('sample/EIN.pdf', tax),
            ('sample/邮箱电话.txt', b'ops@example.invalid\n202-555-0108\n')]


def write_demo_template(path: Path):
    """Build an original placeholder form; never copy the private source PDF."""
    with fitz.open() as pdf:
        for number, group in enumerate(PAGE_GROUPS, 1):
            page = pdf.new_page(width=612, height=792)
            page.draw_rect(fitz.Rect(0, 0, 612, 82), color=(.07, .14, .18), fill=(.07, .14, .18))
            page.insert_text((44, 41), 'CUSTOMS BOND AGENT / DEMO FORM', fontsize=18, color=(1, 1, 1))
            page.insert_text((44, 62), 'SYNTHETIC EXAMPLE ONLY - NOT FOR SUBMISSION', fontsize=9, color=(.63, .86, .87))
            ids = [f'{prefix}{i:03d}' for prefix, start, end in group for i in range(start, end + 1)]
            for row, fid in enumerate(ids):
                y = 107 + row * 34
                label = LABELS.get(fid, 'Additional application information')
                page.insert_text((44, y), f'{fid.upper()}  {label}', fontsize=9, color=(.1, .16, .2))
                w = fitz.Widget()
                w.field_name, w.field_label = fid, label
                w.field_type, w.field_value = fitz.PDF_WIDGET_TYPE_TEXT, ''
                w.rect = fitz.Rect(44, y + 4, 568, y + 23)
                w.text_font, w.text_fontsize = 'Helv', 10
                w.field_flags = 0
                w.fill_color, w.border_color, w.border_width = (.96, .98, .98), (.68, .76, .77), .6
                page.add_widget(w)
            page.insert_text((44, 765), f'Example only  /  Page {number} of {len(PAGE_GROUPS)}', fontsize=9, color=(.28, .36, .4))
        pdf_data = pdf.tobytes()
    writer = PdfWriter()
    writer.clone_document_from_reader(PdfReader(io.BytesIO(pdf_data)))
    form = writer.root_object['/AcroForm'].get_object()
    dr = form.setdefault(NameObject('/DR'), DictionaryObject()).get_object()
    fonts = dr.setdefault(NameObject('/Font'), DictionaryObject()).get_object()
    fonts.setdefault(NameObject('/Helv'), DictionaryObject({
        NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
        NameObject('/BaseFont'): NameObject('/Helvetica'), NameObject('/Encoding'): NameObject('/WinAnsiEncoding'),
    }))
    with path.open('wb') as out:
        writer.write(out)


def make_demo(day: str, image_reader=None):
    from demo_ocr import recognize_demo_image
    from local_upload import explicit_fields

    reader = LocalReader()
    docs = [reader.read(name, data, None) for name, data in synthetic_input()]
    sample_image=None
    if image_reader:
        from commercial_ocr import ERRORS
        from local_upload import UploadError
        image_doc,sample_image=recognize_demo_image(image_reader)
        if image_doc.error in ERRORS:raise UploadError(ERRORS[image_doc.error])
        if image_doc.status!='success' or not any(p.method=='OCR' and p.lines for p in image_doc.pages):
            raise UploadError('商业 OCR 未能识别测试图片，请检查服务接口。')
        docs.append(image_doc)
    args = argparse.Namespace(import_role='Importer', include_ssn=False, confirm_signer=False, run_date=day)
    archive = build_archive(docs, args)
    mapping = load_mapping(ROOT / 'field_mapping.json')
    explicit_fields(archive, docs, mapping)
    if image_reader and archive.value('company.business_activity') != 'Electronics retail':
        from local_upload import UploadError
        raise UploadError('商业 OCR 返回了文字，但未能准确确认样例字段，请检查识别质量。')
    # The Windows application sandbox can reject atomic rename in its redirected TEMP directory.
    temp_root = os.environ.get('BOND_DEMO_TMP') or (ROOT if os.name == 'nt' else None)
    with TemporaryDirectory(prefix='.bond-demo-', dir=temp_root) as temp:
        blank, filled_pdf = Path(temp) / 'template.pdf', Path(temp) / 'filled.pdf'
        blank.write_bytes(read_template())
        filled, empty = make_pdf(blank, filled_pdf, archive, mapping, args)
        pdf_bytes = filled_pdf.read_bytes()
    rows = [{**x, 'label_zh': LABELS_ZH.get(x['field_id'], x['label'])} for x in filled]
    info = {
        'example_only': True, 'pages': mapping['template_pages'], 'fields': mapping['template_fields'],
        'documents': len(docs), 'filled': len(filled), 'empty': len(empty),
        'derived': sum(x['derived'] for x in filled), 'rows': rows,
        'files': [d.metadata() for d in docs], 'ocr_demo': bool(image_reader), 'template_source':TEMPLATE_LABEL,
    }
    outputs={
        'form.pdf': pdf_bytes, 'filled.json': json_bytes(filled),
        'empty.json': json_bytes(empty), 'company_profile.json': json_bytes(archive.safe_copy()),
    }
    if sample_image is not None:outputs['ocr-example.png']=sample_image
    return info,outputs


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def get_demo():
    global CACHE
    day = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    with DEMO_LOCK:
        if CACHE is None or CACHE[0] != day:
            CACHE = (day, *make_demo(day))
        return CACHE[1:]


def app(environ, start_response):
    method, route = environ.get('REQUEST_METHOD'), environ.get('PATH_INFO', '')

    def respond(code, mime, data, extra=()):
        headers = [
            ('Content-Type', mime), ('Content-Length', str(len(data))),
            ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY'),
            ('Referrer-Policy', 'no-referrer'),
            ('Content-Security-Policy', "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"),
            ('Cache-Control', 'no-store'),
        ]
        start_response(code, headers + list(extra))
        return [data if method != 'HEAD' else b'']

    host = environ.get('HTTP_HOST', '')
    if LOCAL_UPLOAD and host not in (f'127.0.0.1:{os.environ.get("PORT", "8000")}', f'localhost:{os.environ.get("PORT", "8000")}'):
        return respond('403 Forbidden', 'text/plain; charset=utf-8', b'Local access only.')
    from cloud_access import ACCESS, cloud_config, valid_origin, session_cookie
    from cloud_jobs import JOBS
    from commercial_ocr import configured as commercial_configured
    online_origin, cloud_status = cloud_config() if not LOCAL_UPLOAD else (None,'local')
    online_session = ACCESS.authorized(environ) if online_origin else None
    if route == '/api/capabilities' and method in ('GET', 'HEAD'):
        raw_commit=os.environ.get('RENDER_GIT_COMMIT','')
        version=raw_commit[:8] if re.fullmatch(r'[0-9a-fA-F]{7,64}',raw_commit) else 'local' if LOCAL_UPLOAD else '未提供'
        return respond('200 OK', 'application/json; charset=utf-8', json_bytes({'local_upload': LOCAL_UPLOAD, 'token': LOCAL_TOKEN if LOCAL_UPLOAD else None,'cloud_test_upload': bool(online_origin), 'authenticated': bool(online_session), 'cloud_config_status':cloud_status,'ocr_provider':'local' if LOCAL_UPLOAD else 'deepseek','commercial_ocr_configured':commercial_configured() if not LOCAL_UPLOAD else False,'deployment_version':version,'screening_toggle':True}))
    if online_origin and route=='/api/job' and method=='GET':
        if not online_session:return respond('401 Unauthorized','application/json; charset=utf-8',json_bytes({'error':'请重新登录。'}))
        job=JOBS.get(online_session)
        if not job:return respond('404 Not Found','application/json; charset=utf-8',json_bytes({'error':'未找到当前分析任务。'}))
        return respond('200 OK','application/json; charset=utf-8',json_bytes(job))
    if online_origin and route in ('/api/test-login','/api/test-logout','/api/analyze','/api/clear','/api/ocr-test','/api/ocr-auth-check') and method=='POST':
        if not valid_origin(environ,online_origin):
            return respond('403 Forbidden','application/json; charset=utf-8',json_bytes({'error':'请求来源不正确，请使用服务的 HTTPS 网页。'}))
        if route=='/api/test-login':
            token,error=ACCESS.login(environ)
            if not token:
                return respond('401 Unauthorized','application/json; charset=utf-8',json_bytes({'error':error}))
            return respond('200 OK','application/json; charset=utf-8',json_bytes({'authenticated':True}),[('Set-Cookie',session_cookie(token))])
        if not online_session:
            return respond('401 Unauthorized','application/json; charset=utf-8',json_bytes({'error':'请先输入访问密码，或在会话到期后重新登录。'}))
        if route=='/api/ocr-auth-check':
            from commercial_ocr import check_api_key, CommercialOCRError
            try: return respond('200 OK','application/json; charset=utf-8',json_bytes(check_api_key()))
            except CommercialOCRError as e: return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':str(e),'code':e.public_code}))
        if route=='/api/test-logout':
            JOBS.clear(online_session)
            ACCESS.clear()
            return respond('200 OK','application/json; charset=utf-8',json_bytes({'ok':True}),[('Set-Cookie',session_cookie(''))])
        if route=='/api/clear':
            JOBS.clear(online_session)
            ACCESS.delete_results(online_session)
            return respond('200 OK','application/json; charset=utf-8',json_bytes({'cleared':True}))
        if route=='/api/ocr-test':
            if environ.get('HTTP_X_BOND_CONSENT')!='synthetic-ocr':
                return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':'请点击商业 OCR 测试按钮确认一次接口调用。'}))
            if environ.get('HTTP_X_BOND_ASYNC')=='1':
                from commercial_ocr import DeepSeekOCR, ENGINE
                def test_action():
                    day=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
                    info,files=make_demo(day,LocalReader(image_ocr=DeepSeekOCR(max_calls=1).recognize,ocr_engine=ENGINE))
                    info['protected_demo']=True
                    return info,files
                if not JOBS.start(online_session,test_action,LOCK):return respond('409 Conflict','application/json; charset=utf-8',json_bytes({'error':'服务器正在处理另一份资料。'}))
                return respond('202 Accepted','application/json; charset=utf-8',json_bytes({'status':'running'}))
            if not LOCK.acquire(blocking=False):
                return respond('409 Conflict','application/json; charset=utf-8',json_bytes({'error':'服务正在处理其他资料，请稍后重试。'}))
            try:
                from local_upload import UploadError
                from commercial_ocr import DeepSeekOCR, ENGINE
                day=datetime.now(timezone(timedelta(hours=8))).date().isoformat()
                info,files=make_demo(day,LocalReader(image_ocr=DeepSeekOCR(max_calls=1).recognize,ocr_engine=ENGINE))
                if not ACCESS.put(online_session,files):
                    return respond('401 Unauthorized','application/json; charset=utf-8',json_bytes({'error':'会话已过期，请重新登录。'}))
                info.update({'download_base':'/test-result/','downloads':list(files),'protected_demo':True})
                return respond('200 OK','application/json; charset=utf-8',json_bytes(info))
            except UploadError as e:
                return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':str(e)}))
            except Exception:
                return respond('500 Internal Server Error','application/json; charset=utf-8',json_bytes({'error':'商业 OCR 测试失败，请检查接口配置。'}))
            finally:
                LOCK.release()
        screening=environ.get('HTTP_X_BOND_SENSITIVE_SCREENING','on')
        if screening not in ('on','off'):
            return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':'敏感信息拦截选项无效。'}))
        block_sensitive=screening=='on'
        required_consent='test-only' if block_sensitive else 'authorized-sensitive'
        if environ.get('HTTP_X_BOND_CONSENT')!=required_consent:
            message='请确认资料均为虚构或已脱敏且获准上传服务器。' if block_sensitive else '关闭敏感信息拦截前，请确认资料所有人已授权本次向 Render 和 DeepSeek 发送及处理资料。'
            return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':message}))
        if environ.get('HTTP_X_BOND_ASYNC')=='1':
            from local_upload import UploadError, analyze, parse_multipart
            try:uploads,role=parse_multipart(environ,cloud_test=True)
            except UploadError as e:return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':str(e)}))
            if not JOBS.start(online_session,lambda:analyze(uploads,role,cloud_test=True,block_sensitive=block_sensitive),LOCK):return respond('409 Conflict','application/json; charset=utf-8',json_bytes({'error':'服务器正在处理另一份资料。'}))
            return respond('202 Accepted','application/json; charset=utf-8',json_bytes({'status':'running'}))
        if not LOCK.acquire(blocking=False):
            return respond('409 Conflict','application/json; charset=utf-8',json_bytes({'error':'服务器正在处理另一份资料，请稍后重试。'}))
        try:
            from local_upload import UploadError, analyze, parse_multipart
            uploads,role = parse_multipart(environ,cloud_test=True)
            info,files=analyze(uploads,role,cloud_test=True,block_sensitive=block_sensitive)
            if not ACCESS.put(online_session,files):
                return respond('401 Unauthorized','application/json; charset=utf-8',json_bytes({'error':'会话已过期，请重新登录。'}))
            info.update({'download_base':'/test-result/','downloads':list(files)})
            return respond('200 OK','application/json; charset=utf-8',json_bytes(info))
        except UploadError as e:
            return respond('400 Bad Request','application/json; charset=utf-8',json_bytes({'error':str(e)}))
        except Exception:
            return respond('500 Internal Server Error','application/json; charset=utf-8',json_bytes({'error':'服务器分析失败。请尝试更少、更清晰的测试文件。'}))
        finally:
            LOCK.release()
    if online_origin and route.startswith('/test-result/') and method in ('GET','HEAD'):
        if not online_session:
            return respond('401 Unauthorized','text/plain; charset=utf-8',b'Login required.')
        name=route.removeprefix('/test-result/')
        if name in {'form.pdf','filled.json','empty.json','company_profile.json','analysis.json','ocr-example.png'} and (data:=ACCESS.get(online_session,name)) is not None:
            mime='application/pdf' if name.endswith('.pdf') else 'image/png' if name.endswith('.png') else 'application/json; charset=utf-8'
            return respond('200 OK',mime,data,[('Content-Disposition',f'attachment; filename="{name}"')])
        return respond('404 Not Found','text/plain; charset=utf-8',b'Result expired or cleared.')
    if route in ('/api/analyze', '/api/clear') and LOCAL_UPLOAD and method == 'POST':
        if (environ.get('HTTP_ORIGIN') != 'http://' + host or
                not secrets.compare_digest(environ.get('HTTP_X_BOND_TOKEN', ''), LOCAL_TOKEN)):
            return respond('403 Forbidden', 'application/json; charset=utf-8', json_bytes({'error': '请在本机网页重新打开并操作。'}))
        from local_upload import UploadError, analyze, parse_multipart
        if route == '/api/clear':
            LOCAL_RESULTS.clear()
            return respond('200 OK', 'application/json; charset=utf-8', json_bytes({'cleared': True}))
        try:
            uploads, role = parse_multipart(environ)
            info, files = analyze(uploads, role)
            token = LOCAL_RESULTS.put(files)
            info.update({'download_base': '/local-result/' + token + '/', 'downloads': list(files)})
            return respond('200 OK', 'application/json; charset=utf-8', json_bytes(info))
        except UploadError as e:
            return respond('400 Bad Request', 'application/json; charset=utf-8', json_bytes({'error': str(e)}))
        except Exception:
            # Never include source text, exception details or customer values in logs.
            return respond('500 Internal Server Error', 'application/json; charset=utf-8', json_bytes({'error': '本地分析失败。请检查资料类型、PDF 模板和本地依赖。'}))
    if route.startswith('/local-result/') and LOCAL_UPLOAD and method in ('GET', 'HEAD'):
        parts = route.removeprefix('/local-result/').split('/')
        if len(parts) == 2:
            token, name = parts
            data = LOCAL_RESULTS.get(token, name)
            if data is not None:
                mime = 'application/pdf' if name.endswith('.pdf') else 'application/json; charset=utf-8'
                return respond('200 OK', mime, data, [('Content-Disposition', f'attachment; filename="{name}"')])
        return respond('404 Not Found', 'text/plain; charset=utf-8', b'Result expired or cleared.')
    if method not in ('GET', 'HEAD'):
        return respond('405 Method Not Allowed', 'text/plain; charset=utf-8', b'Public demo is read-only.', [('Allow', 'GET, HEAD')])
    if route == '/healthz':
        return respond('200 OK', 'text/plain; charset=utf-8', b'ok\n')
    files = {'/': ('index.html', 'text/html'), '/style.css': ('style.css', 'text/css'), '/app.js': ('app.js', 'text/javascript'), '/upload_checks.js':('upload_checks.js','text/javascript')}
    if route in files:
        filename, mime = files[route]
        data=(STATIC / filename).read_bytes()
        if route=='/':
            # Tie each asset URL to its content; prevent a stale JS/HTML mix after deploy.
            for asset in ('style.css','app.js','upload_checks.js'):
                hash8=hashlib.sha256((STATIC/asset).read_bytes()).hexdigest()[:12]
                data=data.replace(f'"/{asset}"'.encode(),f'"/{asset}?v={hash8}"'.encode())
        return respond('200 OK', mime + '; charset=utf-8', data)
    if route == '/api/demo':
        return respond('200 OK', 'application/json; charset=utf-8', json_bytes(get_demo()[0]))
    downloads = {'form.pdf', 'filled.json', 'empty.json', 'company_profile.json'}
    if route.startswith('/download/') and (name := route.removeprefix('/download/')) in downloads:
        mime = 'application/pdf' if name.endswith('.pdf') else 'image/png' if name.endswith('.png') else 'application/json; charset=utf-8'
        return respond('200 OK', mime, get_demo()[1][name], [('Content-Disposition', f'attachment; filename="demo-{name}"')])
    return respond('404 Not Found', 'text/plain; charset=utf-8', b'Not found.')


def serve_local():
    global LOCAL_UPLOAD, LOCAL_RESULTS
    from local_upload import ResultStore
    LOCAL_UPLOAD, LOCAL_RESULTS = True, ResultStore()
    port = int(os.environ.get('PORT', '8000'))
    print(f'Local upload workspace: http://127.0.0.1:{port}', flush=True)
    class QuietHandler(WSGIRequestHandler):
        def log_message(self, *args):
            pass
    with make_server('127.0.0.1', port, app, handler_class=QuietHandler) as server:
        if '--open-browser' in sys.argv:
            import webbrowser
            webbrowser.open(f'http://127.0.0.1:{port}/')
        server.serve_forever()


if __name__ == '__main__':
    serve_local()
