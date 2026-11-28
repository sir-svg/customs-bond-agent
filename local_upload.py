"""Local-only upload parsing, bounded document analysis and temporary results."""
from __future__ import annotations

import argparse
import io
import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from threading import RLock, Timer
from zipfile import ZipFile, BadZipFile

import pymupdf as fitz
from PIL import Image
from pypdf import PdfReader

from main import (Archive, Document, LocalReader, SUPPORTED, build_archive, clean_log,
                  ignore, load_mapping, make_pdf, report_value, safe_zip_name, validate_template)

ROOT = Path(__file__).resolve().parent
MAX_REQUEST = 40 * 1024 * 1024
MAX_FILE = 24 * 1024 * 1024
MAX_EXPANDED = 80 * 1024 * 1024
MAX_FILES = 30
MAX_RESULT_AGE = 20 * 60
ROLES = {'Importer', 'Broker', 'Warehouse', 'Carrier', 'Other'}

# Library diagnostics may print excerpts of malformed files; never log them.
logging.getLogger('pypdf').setLevel(logging.CRITICAL + 1)
fitz.TOOLS.mupdf_display_errors(False)
fitz.TOOLS.mupdf_display_warnings(False)


class UploadError(ValueError):
    pass


def basename(value):
    # Never use a submitted filename as a native filesystem path.
    value = str(value).replace('\\', '/').split('/')[-1]
    return re.sub(r'[\x00-\x1f\x7f]', '_', value)[:180] or 'unnamed'


def parse_multipart(environ):
    """Read only a small, fixed set of multipart fields."""
    try:
        length = int(environ.get('CONTENT_LENGTH') or 0)
    except (TypeError, ValueError):
        raise UploadError('请求大小无效。')
    if length <= 0 or length > MAX_REQUEST:
        raise UploadError('请选择文件，全部上传文件合计不得超过 40 MB。')
    ctype = environ.get('CONTENT_TYPE', '')
    if not ctype.startswith('multipart/form-data;') or '\n' in ctype or '\r' in ctype or len(ctype) > 400:
        raise UploadError('上传格式无效。')
    body = environ['wsgi.input'].read(length)
    if len(body) != length:
        raise UploadError('上传不完整，请重新选择文件。')
    try:
        email = BytesParser(policy=policy.default).parsebytes(('Content-Type: ' + ctype + '\r\nMIME-Version: 1.0\r\n\r\n').encode('ascii') + body)
    except (UnicodeError, ValueError):
        raise UploadError('无法读取上传内容。')
    if not email.is_multipart():
        raise UploadError('文件上传格式无效。')
    files, template, role = [], None, None
    parts = list(email.iter_parts())
    if len(parts) > MAX_FILES + 3:
        raise UploadError('一次最多上传 30 份资料。')
    for part in parts:
        name = part.get_param('name', header='content-disposition')
        filename = part.get_filename()
        if part.is_multipart() or part.get_content_disposition() != 'form-data':
            raise UploadError('上传内容不符合要求。')
        data = part.get_payload(decode=True) or b''
        if name == 'documents' and filename and data:
            files.append((basename(filename), data))
        elif name == 'template' and filename and data:
            if template is not None or not basename(filename).lower().endswith('.pdf') or len(data) > MAX_FILE:
                raise UploadError('请选择一份 24 MB 以内的空白 PDF 模板。')
            template = data
        elif name == 'role' and not filename:
            try:
                role = data.decode('utf-8').strip() or None
            except UnicodeError:
                raise UploadError('请选择有效申请角色。')
        elif name == 'template' and not data:
            continue
        else:
            raise UploadError('上传中包含不支持的项目。')
    if role is not None and role not in ROLES:
        raise UploadError('请选择有效申请角色。')
    if not files:
        raise UploadError('至少选择一份客户资料。')
    return files, template, role


def expand_files(uploads):
    """Unpack ZIP members in memory only, with count and expansion limits."""
    items = []
    total = 0
    names = set()

    def add(name, data):
        nonlocal total
        total += len(data)
        if len(data) > MAX_FILE or total > MAX_EXPANDED or len(items) >= MAX_FILES:
            raise UploadError('展开后最多 30 份资料、单份 24 MB、总共 80 MB。')
        # Keep source identity unambiguous when two uploads share a name.
        candidate, idx = name, 2
        p = PurePosixPath(name)
        while candidate in names:
            candidate = str(p.with_name(f'{p.stem} ({idx}){p.suffix}'))
            idx += 1
        names.add(candidate)
        items.append((candidate, data))

    for name, data in uploads:
        ext = PurePosixPath(name).suffix.lower()
        if ext == '.zip':
            try:
                with ZipFile(io.BytesIO(data)) as z:
                    entries = z.infolist()
                    if len(entries) > 250:
                        raise UploadError('ZIP 包内文件过多，请拆分后重试。')
                    for info in entries:
                        source = safe_zip_name(info)
                        if info.is_dir() or ignore(source):
                            continue
                        source = name + '/' + basename(source)
                        if PurePosixPath(source).suffix.lower() not in SUPPORTED:
                            continue
                        if info.flag_bits & 1:
                            raise UploadError('不支持加密 ZIP，请先在本地解压。')
                        if info.file_size > MAX_FILE or total + info.file_size > MAX_EXPANDED or len(items) >= MAX_FILES:
                            raise UploadError('ZIP 展开后超出大小或数量限制。')
                        with z.open(info) as stream:
                            expanded = stream.read(MAX_FILE + 1)
                        if len(expanded) > MAX_FILE:
                            raise UploadError('ZIP 内文件过大。')
                        add(source, expanded)
            except (BadZipFile, RuntimeError, OSError, NotImplementedError):
                raise UploadError('有 ZIP 文件无法读取，请检查是否完整。')
        elif ext in SUPPORTED:
            add(name, data)
        else:
            raise UploadError('只支持 ZIP、PDF、TXT 或常见图片。')
    if not items:
        raise UploadError('上传资料中没有支持的文件。')
    return items


def reasonable_document(name, data):
    """Reject excessively large page counts/pixels before invoking OCR."""
    try:
        ext = PurePosixPath(name).suffix.lower()
        if ext == '.pdf':
            with fitz.open(stream=data, filetype='pdf') as pdf:
                if pdf.needs_pass or len(pdf) > 30 or any(p.rect.width * p.rect.height > 20_000_000 for p in pdf):
                    return False
        elif ext != '.txt':
            with Image.open(io.BytesIO(data)) as im:
                if im.width * im.height > 35_000_000:
                    return False
        return True
    except Exception:
        return False


def pack_json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode('utf-8')


def profile_rows(archive: Archive):
    """Display evidence-backed archive values, with sensitive display values masked."""
    rows = []
    sensitive = {'company.ein': 'b010', 'contact.email': 'c003', 'contact.phone': 'c004', 'person.ssn': 'b013'}
    labels = {'company.legal_name':'公司法定名称','company.entity_type':'公司类型','company.formation_state':'注册州',
              'company.registration_number':'注册编号','company.formation_date':'成立日期','company.ein':'公司税号（脱敏）',
              'company.management_structure':'管理结构','company.import_role':'已确认申请角色',
              'person.full_name':'人员全名','person.member_name':'成员姓名','person.member_role':'成员职务',
              'person.organizer_name':'章程签署人','person.ssn':'个人身份号码（脱敏）','contact.email':'邮箱（脱敏）',
              'contact.phone':'电话（脱敏）','documents.articles_available':'注册证明','documents.ein_proof_available':'税号证明',
              'documents.address_support_available':'地址辅助凭证','documents.completion_date':'分析日期',
              'company.application.requested_limit_usd':'明确申请保额（USD）','company.trade.primary_merchandise':'明确进口商品',
              'company.trade.shipment_mode':'明确运输方式','company.business_activity':'经营业务',
              'company.actual_operation_country':'实际经营国家','company.nonresident_importer':'非居民进口商（明确声明）'}
    for address_key, title in [('principal_address','主要地址'),('mailing_address','邮寄地址')]:
        for suffix, part in [('street','街道'),('city','城市'),('state','州'),('zip','邮编'),('country','国家'),('type','用途')]:
            labels[f'company.{address_key}.{suffix}'] = title + ' · ' + part
    def walk(node, prefix=''):
        if isinstance(node, dict) and 'candidates' in node:
            val = node['value']
            if node['conflict']:
                val = '资料存在冲突，需确认'
            elif prefix in sensitive:
                val = report_value(sensitive[prefix], val)
            elif val is not None:
                val = clean_log(str(val))
            rows.append({'field_id': prefix, 'label_zh': labels.get(prefix, prefix), 'value': str(val),
                         'source': node['source'], 'derived': node.get('derived', False)})
            return
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, prefix + '.' + k if prefix else k)
    walk(archive.safe_copy())
    return rows


def explicit_fields(archive, documents, mapping):
    """Add only clearly labelled, customer-provided supplemental information."""
    config = json.loads((ROOT / 'supplemental_fields.json').read_text(encoding='utf-8'))
    aliases = {alias.casefold(): (fid, rule) for fid, rule in config.items() for alias in rule['labels']}
    for doc in documents:
        if doc.status != 'success' or doc.kind not in ('other_text', 'other_pdf', 'other_image', 'contact_record'):
            continue
        for page in doc.pages:
            for line in page.lines:
                if line.confidence < .90 or not (match := re.fullmatch(r'\s*([^:：=]{1,100})\s*[:：=]\s*(.{1,200})', line.text)):
                    continue
                entry = aliases.get(match[1].strip().casefold())
                if not entry:
                    continue
                fid, rule = entry
                raw = match[2].strip()
                method = rule['format']
                if method == 'usd':
                    m = re.fullmatch(r'(?:USD\s*|\$\s*)?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,12})(?:\.(\d{1,2}))?\s*(?:USD)?', raw, re.I)
                    value = (m[1].replace(',', '') + ('.' + m[2] if m[2] else '')) if m else None
                elif method == 'choice':
                    value = {k.casefold(): v for k,v in rule['choices'].items()}.get(raw.casefold())
                else:
                    value = raw if re.fullmatch(r'[\x20-\x7e]{1,120}', raw) and not re.search(r'\d{7,}|@', raw) else rule.get('choices', {}).get(raw)
                if value:
                    archive.add(rule['path'], value, doc.evidence(page, 'explicit label: ' + match[1].strip(), line), line.confidence)
    for fid, rule in config.items():
        if archive.get(rule['path']):
            mapping['fields'][fid] = {'paths': [rule['path']], 'transform': 'identity', 'note': '来自客户资料中明确标注的字段，不推测。'}


def analyze(uploads, template, role):
    mapping = load_mapping(ROOT / 'field_mapping.json')
    if template:
        try:
            if not template.startswith(b'%PDF-'):
                raise ValueError('invalid PDF')
            validate_template(PdfReader(io.BytesIO(template)), mapping)
        except Exception:
            raise UploadError('模板必须是原项目的 11 页、166 个字段的空白可编辑 PDF；不要使用已填样表。')
    documents = []
    started = time.perf_counter()
    reader = LocalReader()
    for name, data in expand_files(uploads):
        if not reasonable_document(name, data):
            documents.append(Document(name, 'unreadable_or_too_large', status='failed', error='invalid_or_oversize'))
            continue
        documents.append(reader.read(name, data, None))
    if not any(d.status == 'success' for d in documents):
        raise UploadError('没有可读取的资料，请检查文件格式或文件是否完整。')
    args = argparse.Namespace(import_role=role, include_ssn=False, confirm_signer=False,
                              run_date=datetime.now(timezone(timedelta(hours=8))).date().isoformat())
    archive = build_archive(documents, args)
    explicit_fields(archive, documents, mapping)
    rows = profile_rows(archive)
    meta = [d.metadata() for d in documents]
    downloads = {'company_profile.json': pack_json(archive.safe_copy()), 'analysis.json': pack_json({'documents': meta, 'rows': rows})}
    info = {'example_only': False, 'documents': len(documents), 'successful': sum(d.status == 'success' for d in documents),
            'files': meta, 'recognized': len(rows), 'has_form': bool(template), 'rows': rows,
            'elapsed_seconds': 0, 'derived': 0}
    if template:
        with TemporaryDirectory(prefix='.bond-upload-', dir=ROOT) as tmp:
            blank, pdf = Path(tmp) / 'template.pdf', Path(tmp) / 'filled.pdf'
            blank.write_bytes(template)
            filled, empty = make_pdf(blank, pdf, archive, mapping, args)
            downloads.update({'form.pdf': pdf.read_bytes(), 'filled.json': pack_json(filled), 'empty.json': pack_json(empty)})
        info.update({'pages': mapping['template_pages'], 'fields': mapping['template_fields'],
                     'filled': len(filled), 'empty': len(empty), 'derived': sum(x['derived'] for x in filled),
                     'rows': [{**x, 'label_zh': x['label']} for x in filled], 'missing': empty})
    info['elapsed_seconds'] = round(time.perf_counter() - started, 2)
    return info, downloads


class ResultStore:
    """Only the latest result, held in RAM for up to 20 minutes."""
    def __init__(self):
        self.lock, self.timer = RLock(), None
        self.clear()

    def clear(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            self.timer = None
            self.token, self.created, self.files = None, 0, {}

    def put(self, files):
        with self.lock:
            self.clear()
            self.token = secrets.token_urlsafe(24)
            self.created, self.files = time.monotonic(), files
            token = self.token
            def expire():
                with self.lock:
                    if self.token == token:
                        self.clear()
            self.timer = Timer(MAX_RESULT_AGE, expire)
            self.timer.daemon = True
            self.timer.start()
            return token

    def get(self, token, name):
        with self.lock:
            if time.monotonic() - self.created > MAX_RESULT_AGE:
                self.clear()
            if self.token is None or not secrets.compare_digest(self.token, token):
                return None
            return self.files.get(name)
