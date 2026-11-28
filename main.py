"""Offline, evidence-based Customs Bond application draft builder."""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import ZipFile

import pymupdf as fitz
from pypdf import PdfReader, PdfWriter


ROOT = Path(__file__).resolve().parent
SUPPORTED = {'.pdf', '.txt', '.png', '.jpg', '.jpeg', '.tif', '.tiff', '.bmp', '.webp'}
SENSITIVE_PATHS = {'person.ssn', 'person.passport_number', 'person.driver_license_number'}
SENSITIVE_FIELDS = {'b010', 'b011', 'b013', 'c004'}
SSN = re.compile(r'(?<![A-Za-z0-9])\d{3}[- ]?\d{2}[- ]?\d{4}(?![A-Za-z0-9])')
EIN = re.compile(r'(?<!\d)\d{2}-\d{7}(?!\d)')
EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
PHONE = re.compile(r'(?<![A-Za-z0-9])(?:\+1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]?\d{3}[ .-]?\d{4}(?![A-Za-z0-9])')
CITY_STATE_ZIP = re.compile(r'^(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$', re.I)


def normalized(value: Any) -> str:
    return re.sub(r'[^\w]', '', str(value).casefold())


def mask_number(value: Any) -> str:
    s = str(value)
    digits = re.sub(r'[^A-Za-z0-9]', '', s)
    return '***' + digits[-4:] if len(digits) >= 4 else '***'


def clean_log(value: str) -> str:
    value = EMAIL.sub('[EMAIL]', value)
    value = EIN.sub(lambda m: mask_number(m.group()), value)
    value = SSN.sub(lambda m: mask_number(m.group()), value)
    return PHONE.sub(lambda m: mask_number(m.group()), value)


def report_value(field_id: str, value: Any) -> Any:
    if field_id in SENSITIVE_FIELDS:
        return mask_number(value)
    if field_id == 'c003':
        return '***@' + str(value).split('@')[-1]
    return clean_log(value) if isinstance(value, str) else value


def atomic_json(path: Path, obj: Any) -> None:
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def source(file: str, page: int | None, region: str, bbox: tuple | None = None) -> dict:
    result = {'file': clean_log(file), 'page': page, 'region': region}
    if bbox is not None:
        result['bbox'] = [round(float(v), 1) for v in bbox]
    return result


class Archive:
    """An evidence record for every value; conflicting candidates are never selected."""

    def __init__(self):
        self.data: dict[str, Any] = {k: {} for k in ('company', 'person', 'contact', 'documents')}

    def get(self, path: str) -> dict | None:
        node: Any = self.data
        for part in path.split('.'):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node if isinstance(node, dict) and 'candidates' in node else None

    def add(self, path: str, value: Any, src: dict | list[dict], confidence: float = 0.99,
            derived: bool = False, rule: str | None = None) -> None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return
        if isinstance(value, str):
            value = ' '.join(value.split())
        node = self.data
        parts = path.split('.')
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        record = node.setdefault(parts[-1], {'value': None, 'source': [], 'confidence': 0, 'conflict': False, 'candidates': []})
        sources = src if isinstance(src, list) else [src]
        match = next((c for c in record['candidates'] if normalized(c['value']) == normalized(value)), None)
        if match is None:
            match = {'value': value, 'source': [], 'confidence': round(confidence, 3), 'derived': derived}
            if rule:
                match['rule'] = rule
            record['candidates'].append(match)
        for s in sources:
            if s not in match['source']:
                match['source'].append(s)
        match['confidence'] = max(match['confidence'], round(confidence, 3))
        record['conflict'] = len(record['candidates']) > 1
        record['source'] = [s for c in record['candidates'] for s in c['source']]
        if record['conflict']:
            record.update(value=None, confidence=0, derived=False)
        else:
            record.update(value=match['value'], confidence=match['confidence'], derived=match['derived'])
            if 'rule' in match:
                record['rule'] = match['rule']

    def value(self, path: str) -> Any:
        rec = self.get(path)
        return None if rec is None or rec['conflict'] else rec['value']

    def merge(self, other: 'Archive') -> None:
        def walk(node, prefix=''):
            if isinstance(node, dict) and 'candidates' in node:
                for c in node['candidates']:
                    self.add(prefix, c['value'], c['source'], c['confidence'], c['derived'], c.get('rule'))
                return
            for k, v in node.items():
                if isinstance(v, dict):
                    walk(v, prefix + '.' + k if prefix else k)
        walk(other.data)

    def safe_copy(self) -> dict:
        data = json.loads(json.dumps(self.data, ensure_ascii=False))
        for path in SENSITIVE_PATHS:
            node = data
            parts = path.split('.')
            for part in parts[:-1]:
                node = node.get(part, {})
            if parts[-1] not in node:
                continue
            rec = node[parts[-1]]
            for target in [rec, *rec.get('candidates', [])]:
                if target.get('value') is not None:
                    target['value'] = mask_number(target['value'])
                    target['redacted'] = True
        return data


@dataclass
class Line:
    text: str
    bbox: tuple | None = None
    confidence: float = 0.99


@dataclass
class PageText:
    number: int | None
    lines: list[Line]
    method: str
    ocr_engine: str | None = None

    @property
    def text(self):
        return '\n'.join(x.text for x in self.lines)

    def find(self, label: str) -> int | None:
        return next((i for i, x in enumerate(self.lines) if x.text.strip().casefold() == label.casefold()), None)

    def after(self, label: str, offset: int = 1) -> Line | None:
        idx = self.find(label)
        return self.lines[idx + offset] if idx is not None and 0 <= idx + offset < len(self.lines) else None

    def right_of(self, label: str) -> Line | None:
        idx = self.find(label)
        if idx is None or not self.lines[idx].bbox:
            return None
        box = self.lines[idx].bbox
        candidates = [l for l in self.lines if l.bbox and l.bbox[0] > box[2] - 2 and abs(l.bbox[1]-box[1]) <= 3]
        return min(candidates, key=lambda l: l.bbox[0]) if candidates else None


@dataclass
class Document:
    name: str
    kind: str
    pages: list[PageText] = field(default_factory=list)
    status: str = 'success'
    elapsed: float = 0
    error: str | None = None

    @property
    def text(self):
        return '\n'.join(p.text for p in self.pages)

    def evidence(self, page: PageText, region: str, line: Line | None = None) -> dict:
        return source(self.name, page.number, region, line.bbox if line else None)

    def metadata(self) -> dict:
        methods = sorted({p.method for p in self.pages})
        result = {'file': clean_log(self.name), 'type': self.kind, 'method': '+'.join(methods) or 'not_parsed',
                  'elapsed_seconds': round(self.elapsed, 3), 'status': self.status,
                  'pages': len(self.pages), 'recognized_lines': sum(len(p.lines) for p in self.pages)}
        if any('OCR' in m for m in methods):
            result['ocr_engine'] = '+'.join(sorted({p.ocr_engine or 'RapidOCR (local ONNX)' for p in self.pages if p.method=='OCR'}))
        if self.error:
            result['error'] = self.error
        return result


def safe_zip_name(info) -> str:
    name = info.filename
    if not info.flag_bits & 0x800:
        # Some ZIP writers omit the UTF-8 flag and Windows displays mojibake.
        try:
            name = name.encode('cp437').decode('utf-8')
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return name.replace('\\', '/')


def ignore(name: str) -> bool:
    parts = PurePosixPath(name.replace('\\', '/')).parts
    return any(p in ('__MACOSX', '.DS_Store') or p.startswith('._') for p in parts)


def files_from(input_path: Path):
    """Read archive bytes directly (never extract ZIP paths to disk)."""
    if input_path.is_file() and input_path.suffix.lower() == '.zip':
        with ZipFile(input_path) as z:
            for item in z.infolist():
                name = safe_zip_name(item)
                if item.is_dir() or ignore(name) or PurePosixPath(name).suffix.lower() not in SUPPORTED:
                    continue
                try:
                    if item.file_size > 80 * 1024 * 1024:
                        raise ValueError('file_too_large')
                    yield name, z.read(item), None
                except Exception as exc:
                    yield name, None, type(exc).__name__
    elif input_path.is_dir():
        for p in sorted(input_path.rglob('*')):
            name = p.relative_to(input_path).as_posix()
            if not p.is_file() or ignore(name) or p.suffix.lower() not in SUPPORTED:
                continue
            try:
                if p.stat().st_size > 80 * 1024 * 1024:
                    raise ValueError('file_too_large')
                yield name, p.read_bytes(), None
            except Exception as exc:
                yield name, None, type(exc).__name__
    else:
        raise ValueError('输入应为资料文件夹或 ZIP 压缩包')


def classify(name: str, text: str = '') -> str:
    filename = name.lower()
    t = text.lower()
    if '公司章程' in filename or 'articles of organization' in t:
        return 'formation_articles'
    if '申请通知' in filename or 'initial business filing approved' in t:
        return 'filing_notice'
    if re.search(r'\bein\b', filename) or ('internal revenue service' in t and 'employer id number' in t):
        return 'ein_notice'
    if 'ssn' in filename or re.search(r'^ssn\s*:', t, re.M):
        return 'ssn_record'
    if '邮箱' in filename or '电话' in filename or (filename.endswith('.txt') and EMAIL.search(text)):
        return 'contact_record'
    if '护照' in filename or 'passport' in filename:
        return 'passport'
    if '驾照' in filename or 'driver' in filename:
        return 'driver_license'
    if '街景' in filename or 'streetview' in filename:
        return 'street_view'
    if '地址查验' in filename or 'address_verification' in filename:
        return 'address_verification'
    if '照片' in filename or 'portrait' in filename:
        return 'portrait'
    return {'pdf': 'other_pdf', 'txt': 'other_text'}.get(PurePosixPath(filename).suffix[1:], 'other_image')


class LocalReader:
    def __init__(self, ocr_factory=None, image_ocr=None, ocr_engine=None):
        self.ocr = None
        self.ocr_factory = ocr_factory
        self.image_ocr=image_ocr
        self.ocr_engine=ocr_engine

    def ocr_image(self, image, page_no=None) -> PageText:
        from PIL import Image, ImageOps
        if self.image_ocr is not None:
            # Commercial adapters accept PIL images, no NumPy/ONNX/OpenCV import.
            return PageText(page_no,self.image_ocr(image),'OCR',self.ocr_engine)
        import numpy as np
        from rapidocr_onnxruntime import RapidOCR
        if self.ocr is None:
            self.ocr = self.ocr_factory() if self.ocr_factory else RapidOCR()
        image = ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        def recognize(img):
            result, _ = self.ocr(np.array(img))
            items = []
            for box, text, conf in result or []:
                x = [p[0] for p in box]
                y = [p[1] for p in box]
                items.append(Line(str(text), (min(x), min(y), max(x), max(y)), float(conf)))
            return items

        def vertical(l):
            return l.bbox[3] - l.bbox[1] > 1.5 * max(1, l.bbox[2]-l.bbox[0])

        def quality(items):
            return sum(len(l.text) * l.confidence * (0.3 if vertical(l) else 1.0) for l in items)

        lines = recognize(image)
        # Some phone photos are rotated by 90 degrees. Re-read horizontally when needed.
        if lines and sum(vertical(l) for l in lines) > len(lines) * 0.5:
            lines = max([lines, recognize(image.rotate(90, expand=True)), recognize(image.rotate(270, expand=True))], key=quality)
        return PageText(page_no, lines, 'OCR')

    def read(self, name: str, raw: bytes | None, error: str | None) -> Document:
        from PIL import Image
        started = time.perf_counter()
        doc = Document(name, classify(name))
        try:
            if error or raw is None:
                raise ValueError(error or 'read_failed')
            suffix = PurePosixPath(name).suffix.lower()
            if suffix == '.pdf':
                with fitz.open(stream=raw, filetype='pdf') as pdf:
                    if pdf.needs_pass:
                        raise ValueError('encrypted_pdf')
                    for idx, p in enumerate(pdf, 1):
                        lines = []
                        for block in p.get_text('dict')['blocks']:
                            for line in block.get('lines', []):
                                s = ''.join(span['text'] for span in line['spans']).strip()
                                if s:
                                    lines.append(Line(s, tuple(line['bbox'])))
                        if len(''.join(l.text for l in lines)) < 20:
                            pix = p.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                            doc.pages.append(self.ocr_image(Image.open(io.BytesIO(pix.tobytes('png'))), idx))
                        else:
                            doc.pages.append(PageText(idx, lines, 'PDF_TEXT'))
            elif suffix == '.txt':
                for encoding in ('utf-8-sig', 'gb18030'):
                    try:
                        txt = raw.decode(encoding)
                        break
                    except UnicodeDecodeError:
                        continue
                else:
                    raise ValueError('unrecognized_text_encoding')
                doc.pages.append(PageText(None, [Line(x.strip()) for x in txt.splitlines() if x.strip()], 'TXT'))
            else:
                with Image.open(io.BytesIO(raw)) as img:
                    doc.pages.append(self.ocr_image(img))
            doc.kind = classify(name, doc.text)
        except Exception as exc:
            doc.status = 'failed'
            # No exception message, document text, password or identity number in logs.
            doc.error = error or getattr(exc,'public_code',None) or type(exc).__name__
        finally:
            doc.elapsed = time.perf_counter() - started
        return doc


def parse_date(s: str) -> str | None:
    s = s.strip()
    for fmt in ('%m/%d/%Y', '%Y-%m-%d', '%B %d, %Y'):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def add_line(a: Archive, path: str, d: Document, p: PageText, label: str, line: Line | None, transform=None):
    if line:
        value = transform(line.text) if transform else line.text
        a.add(path, value, d.evidence(p, label, line), line.confidence)


def address(a: Archive, path: str, d: Document, p: PageText, street: Line | None, city_line: Line | None, region: str):
    if street and re.search(r'\d', street.text):
        add_line(a, path + '.street', d, p, region + ' / street', street)
    if city_line and (m := CITY_STATE_ZIP.fullmatch(city_line.text.strip())):
        src = d.evidence(p, region + ' / city state ZIP', city_line)
        for key, value in zip(('city', 'state', 'zip'), m.groups()):
            a.add(path + '.' + key, value.upper(), src, city_line.confidence)
        a.add(path + '.country', 'USA', src, city_line.confidence, rule='US city/state/ZIP address format')


def extract_articles(a: Archive, d: Document):
    for p in d.pages:
        matches = [i for i, l in enumerate(p.lines) if l.text.casefold() == 'limited liability company name']
        if matches and matches[-1] + 1 < len(p.lines):
            add_line(a, 'company.legal_name', d, p, 'Limited Liability Company Name', p.lines[matches[-1]+1])
        for label, key in [('Principal Address', 'principal_address'), ('Mailing Address', 'mailing_address')]:
            address(a, 'company.'+key, d, p, p.after(label), p.after(label, 2), label)
        if 'Initial Street Address of Principal Office of LLC' in p.text:
            a.add('company.principal_address.type', 'Office', d.evidence(p, 'Initial Street Address of Principal Office of LLC'))
        if 'CA LIMITED LIABILITY COMPANY' in p.text.upper():
            a.add('company.entity_type', 'Limited Liability Company (CA)', d.evidence(p, 'CA LIMITED LIABILITY COMPANY'))
            a.add('company.formation_state', 'CA', d.evidence(p, 'STATE OF CALIFORNIA'))
        for line in p.lines:
            if m := re.fullmatch(r'File No\.:\s*([A-Z0-9-]+)', line.text, re.I):
                a.add('company.registration_number', m[1], d.evidence(p, 'File No.', line))
            if m := re.fullmatch(r'Date Filed:\s*(.+)', line.text, re.I):
                a.add('company.formation_date', parse_date(m[1]), d.evidence(p, 'Date Filed', line))
        add_line(a, 'company.management_structure', d, p, 'The LLC will be managed by', p.after('The LLC will be managed by'))
        add_line(a, 'person.service_agent_name', d, p, 'Agent Name', p.after('Agent Name'))
        add_line(a, 'person.organizer_name', d, p, 'Organizer Signature', p.after('Organizer Signature', -1))
        if 'articles of organization' in p.text.casefold():
            a.add('documents.articles_available', True, d.evidence(p, 'Articles of Organization'))


def extract_notice(a: Archive, d: Document):
    for p in d.pages:
        for label, path, transform in [('Entity Name:', 'company.legal_name', None),
                                       ('Entity No.:', 'company.registration_number', None),
                                       ('Document No.:', 'company.filing_document_number', None),
                                       ('File Date:', 'company.formation_date', parse_date)]:
            add_line(a, path, d, p, label, p.right_of(label), transform)
        typ = p.right_of('Entity Type:')
        if typ and 'limited liability company' in typ.text.lower():
            a.add('company.entity_type', 'Limited Liability Company (CA)' if re.search(r'\bCA\b', typ.text) else 'Limited Liability Company', d.evidence(p, 'Entity Type:', typ))
            if re.search(r'\bCA\b', typ.text):
                a.add('company.formation_state', 'CA', d.evidence(p, 'Entity Type:', typ))


def extract_ein(a: Archive, d: Document):
    for p in d.pages:
        for idx, line in enumerate(p.lines):
            if 'employer id number' in line.text.lower() and (m := EIN.search(line.text)):
                a.add('company.ein', m.group(), d.evidence(p, 'Employer ID Number', line))
                a.add('documents.ein_proof_available', True, d.evidence(p, 'IRS EIN notice', line))
            if m := re.fullmatch(r'%?\s*([A-Za-z][A-Za-z .\'-]+?)\s+(SOLE MBR|SOLE MEMBER)', line.text, re.I):
                name = m[1].strip()
                src = d.evidence(p, 'IRS addressee / SOLE MBR', line)
                a.add('person.member_name', name, src)
                a.add('person.full_name', name, src)
                a.add('person.member_role', 'Sole Member', src)
                if idx > 0 and re.search(r'\bLLC\b', p.lines[idx-1].text, re.I):
                    add_line(a, 'company.legal_name', d, p, 'IRS addressee / entity name', p.lines[idx-1])
        # Multiple occurrences of an EIN must agree; never use arbitrary 9-digit text.
        for line in p.lines:
            if EIN.fullmatch(line.text):
                a.add('company.ein', line.text, d.evidence(p, 'EIN assigned in IRS notice', line), 0.98)


def extract_ssn(a: Archive, d: Document):
    for p in d.pages:
        for idx, line in enumerate(p.lines):
            if re.match(r'(?i)^SSN\s*[:：]', line.text):
                m = SSN.search(line.text)
                if m:
                    digits = re.sub(r'\D', '', m.group())
                    a.add('person.ssn', f'{digits[:3]}-{digits[3:5]}-{digits[5:]}', d.evidence(p, f'SSN labeled line {idx+1}'), 0.99)
                # This record layout puts the given and remaining names first.
                first = p.lines[:2]
                if len(first) == 2 and all(re.fullmatch(r"[A-Za-z][A-Za-z .'-]+", l.text) for l in first):
                    a.add('person.ssn_record_name_raw', ' '.join(l.text for l in first), d.evidence(p, 'unlabelled name lines 1–2 (original order)'), 0.95)


def extract_contact(a: Archive, d: Document):
    for p in d.pages:
        for idx, line in enumerate(p.lines):
            for match in EMAIL.finditer(line.text):
                a.add('contact.email', match.group(), d.evidence(p, f'email line {idx+1}'))
            for match in PHONE.finditer(line.text):
                digits = re.sub(r'\D', '', match.group())
                if len(digits) == 11 and digits.startswith('1'):
                    digits = digits[1:]
                if len(digits) == 10:
                    a.add('contact.phone', digits, d.evidence(p, f'phone line {idx+1}'))


def corroborate_passport(a: Archive, d: Document):
    # Use the independently extracted full name; only add evidence if all tokens appear.
    name = a.value('person.full_name')
    if not name:
        return
    for p in d.pages:
        terms = re.findall(r'[A-Za-z]+', str(name))
        matched = [l for l in p.lines if any(re.search(r'\b' + re.escape(t) + r'\b', l.text, re.I) for t in terms)]
        combined = ' '.join(l.text for l in matched)
        if terms and all(re.search(r'\b' + re.escape(t) + r'\b', combined, re.I) for t in terms):
            a.add('person.full_name', name, [d.evidence(p, 'passport OCR name match', l) for l in matched], min(l.confidence for l in matched))


def reconcile_ssn_name(a: Archive):
    """Only reconcile exact given-first or family-first token ordering.

    The unlabeled TXT record must retain its original name order. A separately
    evidenced full name can establish the interpretation; unrelated candidates
    still cause a conflict.
    """
    name = a.get('person.full_name')
    raw = a.get('person.ssn_record_name_raw')
    if not name or name['conflict'] or not raw or raw['conflict']:
        return
    tokens = lambda x: re.findall(r"[A-Za-z]+", x.casefold())
    given_first, candidate = tokens(str(name['value'])), tokens(str(raw['value']))
    if len(given_first) >= 2 and candidate in (given_first, given_first[-1:] + given_first[:-1]):
        a.add('person.full_name', name['value'], raw['source'], raw['confidence'], rule='same name in given-first or family-first order')
        a.add('person.ssn_identity_confirmed', True, join_sources([name, raw]), 0.95, rule='independent name token order reconciliation')
    else:
        a.add('person.full_name', raw['value'], raw['source'], raw['confidence'])


def name_match(short: str | None, full: str | None) -> bool:
    if not short or not full:
        return False
    s = re.findall(r"[A-Za-z]+", short.casefold())
    f = re.findall(r"[A-Za-z]+", full.casefold())
    return len(s) >= 2 and len(f) >= 2 and s[0] == f[0] and s[-1] == f[-1]


def build_archive(documents: list[Document], args) -> Archive:
    a = Archive()
    extractors = {'formation_articles': extract_articles, 'filing_notice': extract_notice,
                  'ein_notice': extract_ein, 'ssn_record': extract_ssn, 'contact_record': extract_contact}
    # Prefer original legal-name capitalization from the charter, not the tax notice.
    priority = {'formation_articles': 0, 'filing_notice': 1, 'ein_notice': 2, 'ssn_record': 3, 'contact_record': 4}
    for d in sorted(documents, key=lambda d: priority.get(d.kind, 10)):
        if d.status != 'success':
            continue
        # Only merge a file's values after its extraction completes; one failed
        # extractor must not abort other files or retain partially parsed values.
        try:
            local = Archive()
            if d.kind in extractors:
                extractors[d.kind](local, d)
            if d.kind in ('street_view', 'address_verification') and any(p.lines for p in d.pages):
                local.add('documents.address_support_available', True, source(d.name, None, 'address support image present; not independent verification'))
            a.merge(local)
        except Exception as exc:
            d.status = 'failed'
            d.error = 'extract_' + type(exc).__name__
    for d in documents:
        if d.kind == 'passport' and d.status == 'success':
            corroborate_passport(a, d)
    reconcile_ssn_name(a)
    a.data['documents']['files'] = [d.metadata() for d in documents]
    if args.import_role:
        a.add('company.import_role', args.import_role, source('run configuration', None, 'application scenario explicitly supplied'), 1.0)
    a.add('documents.completion_date', args.run_date, source('runtime', None, 'local application preparation date'), 1.0)
    if args.confirm_signer and name_match(a.value('person.organizer_name'), a.value('person.full_name')):
        records = [a.get('person.full_name'), a.get('person.organizer_name')]
        srcs = [s for rec in records if rec for s in rec['source']]
        srcs.append(source('run configuration', None, 'operator confirmed signer authorization for application'))
        a.add('person.confirmed_signer', a.value('person.full_name'), srcs)
    return a


def load_mapping(path: Path) -> dict:
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not isinstance(data.get('fields'), dict):
        raise ValueError('invalid_mapping')
    return data


def join_sources(records):
    result = []
    for rec in records:
        for s in rec['source']:
            if s not in result:
                result.append(s)
    return result


def mapped_value(a: Archive, rule: dict, args) -> tuple[Any, list, bool, str | None, str | None]:
    """Return value, evidence, derived, notes, failure reason."""
    condition = rule.get('requires')
    if condition == 'sensitive_id_confirmed' and not args.include_ssn:
        return None, [], False, None, '需客户确认：仅在确认该身份号码确有必要时填写'
    if condition == 'signer_confirmed' and not args.confirm_signer:
        return None, [], False, None, '需客户确认：章程签署人不自动等于本申请授权签字人'
    paths = rule.get('paths', [])
    records = [a.get(p) for p in paths]
    if any(r and r['conflict'] for r in records):
        return None, [], False, None, '需客户确认：资料之间存在冲突'
    if not paths or any(r is None or r['value'] is None for r in records):
        return None, [], False, None, rule.get('empty_reason', '资料缺失：档案中无明确依据')
    vals = [r['value'] for r in records]
    method = rule.get('transform', 'identity')
    derived = bool(rule.get('derived', False))
    note = rule.get('note')
    if method == 'identity':
        value = vals[0]
    elif method == 'upper':
        value = str(vals[0]).upper()
    elif method == 'yes_no':
        value = 'Yes' if vals[0] is True else 'No' if vals[0] is False else None
    elif method == 'state_country':
        value = f'{vals[0]}, USA'
    elif method == 'address_city':
        value = f'{vals[0]}, {vals[1]} {vals[2]}, {vals[3]}'.upper()
    elif method == 'years_since':
        start, current = map(date.fromisoformat, vals)
        if current < start:
            return None, [], False, None, '需客户确认：成立日期晚于填表日期'
        value = str(current.year-start.year-((current.month,current.day)<(start.month,start.day)))
    elif method == 'ein_suffix':
        if not EIN.fullmatch(str(vals[0])):
            return None, [], False, None, '需客户确认：EIN 格式异常'
        value = str(vals[0]) + rule.get('suffix', '00')
    elif method == 'name_title':
        value = f'{str(vals[0]).upper()} - {vals[1]}'
    elif method == 'sole_owner':
        if vals[0] != 'Sole Member':
            return None, [], False, None, '需客户确认：未证明唯一成员'
        value = '100%'
    else:
        raise ValueError('unknown_transform:' + method)
    if value is None:
        return None, [], False, None, '资料缺失：无可转换值'
    return str(value), join_sources(records), derived, note, None


def widget_map(reader: PdfReader):
    result = {}
    for number, page in enumerate(reader.pages, 1):
        for ref in page.get('/Annots', []):
            obj = ref.get_object()
            if obj.get('/Subtype') != '/Widget':
                continue
            parent = obj.get('/Parent')
            parent = parent.get_object() if parent else {}
            name = str(obj.get('/T') or parent.get('/T') or '')
            if name in result:
                raise ValueError('duplicate_widget_field')
            result[name] = (number, obj, parent)
    return result


def validate_template(reader: PdfReader, mapping: dict) -> tuple[dict, dict]:
    fields = reader.get_fields() or {}
    widgets = widget_map(reader)
    if len(reader.pages) != mapping['template_pages'] or len(fields) != mapping['template_fields']:
        raise ValueError('表单模板的页数或字段数不符')
    if set(fields) != set(widgets) or not set(mapping['fields']).issubset(fields):
        raise ValueError('表单字段树或字段编号不符')
    if any(f.get('/FT') != '/Tx' or f.get('/V') not in (None, '') for f in fields.values()):
        raise ValueError('必须提供空白 PDF，而不是已填写的样表')
    return fields, widgets


def fit_text(value: str, field: dict, widget: dict, parent: dict) -> tuple[str, bool]:
    """Avoid clipped single-line appearances. Only callers allowing it may truncate."""
    limit = widget.get('/MaxLen') or parent.get('/MaxLen') or field.get('/MaxLen')
    rect = widget.get('/Rect')
    da = str(widget.get('/DA') or parent.get('/DA') or '')
    font_match = re.search(r'([-\d.]+)\s+Tf', da)
    size = float(font_match[1]) if font_match else 0
    font = fitz.Font('helv')
    width = abs(float(rect[2])-float(rect[0])) - 5 if rect else 0
    multiline = int(widget.get('/Ff') or parent.get('/Ff') or field.get('/Ff') or 0) & 4096

    def fits(s: str):
        return (not limit or len(s) <= int(limit)) and (not width or not size or multiline or font.text_length(s, fontsize=size) <= width)

    if fits(value):
        return value, False
    shortened = value
    while shortened and not fits(shortened + '...'):
        shortened = shortened[:-1]
    return (shortened + '...' if shortened else ''), True


def make_pdf(template: Path, output: Path, a: Archive, mapping: dict, args):
    reader = PdfReader(template)
    fields, widgets = validate_template(reader, mapping)
    values, filled, empty = {}, [], []
    for fid, f in fields.items():
        page_num, widget, parent = widgets[fid]
        info = {'field_id': fid, 'label': str(f.get('/TU') or ''), 'page': page_num}
        rule = mapping['fields'].get(fid)
        if rule is None:
            reason = '资料缺失：客户资料包未提供该项信息'
            if fid == 'b021' and all(a.value('company.mailing_address.' + k) and a.value('company.mailing_address.' + k) == a.value('company.principal_address.' + k) for k in ('street', 'city', 'state', 'zip', 'country')):
                reason = '不适用：章程中邮寄地址与主要地址相同，表单仅要求不同地址'
            empty.append({**info, 'reason': reason})
            continue
        value, src, derived, note, reason = mapped_value(a, rule, args)
        if reason:
            empty.append({**info, 'reason': reason})
            continue
        adjusted, truncated = fit_text(value, f, widget, parent)
        if truncated and (not rule.get('allow_truncate') or not adjusted):
            empty.append({**info, 'reason': '需客户确认：文本超出表格可见空间，未截断关键值'})
            continue
        values[fid] = adjusted
        masked = report_value(fid, adjusted)
        rec = {**info, 'value': masked, 'source': src, 'derived': derived,
               'truncated': truncated, 'redacted': masked != adjusted}
        if note:
            rec['note'] = note
        filled.append(rec)
    writer = PdfWriter()
    writer.clone_document_from_reader(reader)
    if values:
        writer.update_page_form_field_values(None, values, auto_regenerate=False)
    tmp = output.with_suffix('.tmp.pdf')
    with tmp.open('wb') as stream:
        writer.write(stream)
    try:
        verify_pdf(tmp, values, set(fields), mapping['template_pages'])
        tmp.replace(output)
    finally:
        if tmp.exists():
            tmp.unlink()
    assert len(filled) + len(empty) == len(fields)
    return filled, empty


def verify_pdf(path: Path, values: dict, ids: set[str], page_count: int):
    check = PdfReader(path)
    fields = check.get_fields() or {}
    widgets = widget_map(check)
    if len(check.pages) != page_count or set(fields) != ids or set(widgets) != ids:
        raise ValueError('output field count validation failed')
    for fid in ids:
        expected = values.get(fid, '')
        field_value = str(fields[fid].get('/V') or '')
        _, obj, parent = widgets[fid]
        widget_value = str(obj.get('/V') or parent.get('/V') or '')
        if field_value != expected or widget_value != expected:
            raise ValueError('output field value validation failed: ' + fid)
        if expected:
            appearance = obj.get('/AP')
            if not appearance or not appearance.get('/N'):
                raise ValueError('missing appearance: ' + fid)
            if not appearance['/N'].get_object().get_data():
                raise ValueError('empty appearance: ' + fid)
    # Render all pages locally; do not export sensitive page images or raw OCR.
    with fitz.open(path) as pdf:
        for p in pdf:
            pix = p.get_pixmap(matrix=fitz.Matrix(1, 1), alpha=False, annots=True)
            if not pix.samples:
                raise ValueError('page rendering failed')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description='本地 Customs Bond 资料识别、入档、填表')
    parser.add_argument('--input', type=Path, required=True, help='客户 ZIP 或资料目录')
    parser.add_argument('--template', type=Path, required=True, help='空白可编辑 PDF')
    parser.add_argument('--output', type=Path, required=True, help='输出目录（包含敏感信息，请妥善保管）')
    parser.add_argument('--mapping', type=Path, default=ROOT / 'field_mapping.json')
    parser.add_argument('--import-role', choices=['Importer', 'Broker', 'Warehouse', 'Carrier', 'Other'], help='经确认的本次申请角色')
    parser.add_argument('--include-ssn', action='store_true', help='仅在本人确认此申请确有必要时将 SSN 写入本地 PDF')
    parser.add_argument('--confirm-signer', action='store_true', help='明确确认章程签署人与本申请授权签字人一致；不会自动签名')
    parser.add_argument('--run-date', type=lambda s: date.fromisoformat(s).isoformat(), default=datetime.now(timezone(timedelta(hours=8))).date().isoformat())
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    start = time.perf_counter()
    try:
        mapping = load_mapping(args.mapping)
        # Reject the sample template before touching customer documents.
        validate_template(PdfReader(args.template), mapping)
        if args.input.is_dir() and args.output.resolve().is_relative_to(args.input.resolve()):
            raise ValueError('output_must_be_outside_input_directory')
        args.output.mkdir(parents=True, exist_ok=True)
        docs = []
        reader = LocalReader()
        for name, raw, error in files_from(args.input):
            d = reader.read(name, raw, error)
            docs.append(d)
            print(f'[{d.status}] {clean_log(PurePosixPath(d.name).name)} | {d.kind} | {d.elapsed:.2f}s', flush=True)
        if not docs:
            raise ValueError('no_supported_documents')
        a = build_archive(docs, args)
        filled, empty = make_pdf(args.template, args.output / 'filled_application.pdf', a, mapping, args)
        atomic_json(args.output / 'company_profile.json', a.safe_copy())
        atomic_json(args.output / 'filled.json', filled)
        atomic_json(args.output / 'empty.json', empty)
        summary = {'documents_total': len(docs), 'success': sum(d.status == 'success' for d in docs),
                   'failed': sum(d.status != 'success' for d in docs), 'filled_count': len(filled),
                   'empty_count': len(empty), 'derived_count': sum(f['derived'] for f in filled),
                   'truncated_count': sum(f['truncated'] for f in filled), 'template_fields': mapping['template_fields'],
                   'elapsed_seconds': round(time.perf_counter()-start, 3), 'draft_only': True}
        log_lines = [json.dumps(d.metadata(), ensure_ascii=False) for d in docs]
        log_lines.append(json.dumps(summary, ensure_ascii=False))
        (args.output / 'run.log').write_text('\n'.join(log_lines)+'\n', encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False))
        print('完成：输出为本地申请草稿，未提交、未签名。')
        return 0
    except Exception as exc:
        # Avoid printing exception text because third-party parsers may include raw client content.
        print('运行异常：' + type(exc).__name__ + '。请检查输入、模板和配置。', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
