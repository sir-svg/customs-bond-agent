"""DeepSeek commercial OCR for explicitly authorized online document processing."""
from __future__ import annotations

import io
import json
import os
import re
import secrets
from urllib.error import HTTPError, URLError
from urllib.request import Request, HTTPRedirectHandler, build_opener

OCR_URL = 'https://api.deepseek.com/v1/tools/ocr'
ENGINE = 'DeepSeek OCR (commercial API)'
MAX_CALLS = 10
ERRORS = {
    'OCR_NOT_CONFIGURED': '商业 OCR 未配置：请在 Render 的 Environment 设置 DEEPSEEK_API_KEY。',
    'OCR_AUTH': 'DeepSeek OCR 鉴权失败：请检查 API Key 和账户权限。',
    'OCR_BALANCE': 'DeepSeek 账户余额不足，请检查账户额度。',
    'OCR_LIMIT': 'DeepSeek OCR 当前调用受限，请稍后重试。',
    'OCR_NETWORK': 'DeepSeek OCR 连接中断、超时或暂不可用，请稍后重试。',
    'OCR_RESPONSE': 'DeepSeek OCR 没有返回有效的完整识别结果，请检查文件或服务状态。',
    'OCR_IMAGE_LIMIT': '图片超过系统的 OCR 文件限制，请缩小图片后重试。',
    'OCR_JOB_LIMIT': '单次最多调用 10 张图片或扫描页的商业 OCR，请拆分测试资料。',
    'OCR_INCOMPLETE': 'DeepSeek OCR 返回了不完整的页面，请缩小或拆分测试资料。',
}


class CommercialOCRError(RuntimeError):
    def __init__(self, code):
        self.public_code = code
        super().__init__(ERRORS[code])


def configured():
    return bool(os.environ.get('DEEPSEEK_API_KEY', '').strip())


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


TAG_PAIR = re.compile(r'<[｜|]ref[｜|]>(.*?)<[｜|]/ref[｜|]>\s*<[｜|]box[｜|]>\s*(\[\[.*?\]\])\s*<[｜|]/box[｜|]>', re.S)
OTHER_TAGS = re.compile(r'<[｜|][^>]*[｜|]>')
REGION_TYPES = {'text', 'title', 'header', 'footer', 'table', 'image', 'figure', 'caption', 'equation', 'list', 'paragraph', 'text_block'}


def parse_page_text(text, width, height):
    """Preserve actual OCR text and provider region geometry, not guessed coordinates."""
    from main import Line
    lines = []
    def add(raw, bbox=None):
        for line in OTHER_TAGS.sub('', raw).splitlines():
            line = line.strip().lstrip('#').strip()
            # Two-column markdown tables are common label/value document output.
            if line.startswith('|') and line.endswith('|'):
                cells = [s.strip() for s in line.strip('|').split('|')]
                if len(cells) == 2 and all(c and not re.fullmatch(r'[:\- ]+', c) for c in cells):
                    line = cells[0] + ': ' + cells[1]
            line = line.replace('**', '').strip()
            if line and not re.fullmatch(r'[-| :]+', line):
                # The API supplies no per-line confidence; 0.90 is our deterministic
                # evidence-rule threshold for complete OCR text, not a provider probability.
                lines.append(Line(line, bbox, .90))
    matches = list(TAG_PAIR.finditer(text))
    if not matches:
        add(text)
        return lines
    add(text[:matches[0].start()])
    for i, match in enumerate(matches):
        tail = text[match.end():matches[i+1].start() if i+1 < len(matches) else len(text)]
        bbox = None
        try:
            box = json.loads(match[2])[0]
            if len(box) == 4 and all(isinstance(v, (int, float)) and 0 <= v <= 1000 for v in box) and box[2]>=box[0] and box[3]>=box[1]:
                bbox = (box[0]*width/1000, box[1]*height/1000, box[2]*width/1000, box[3]*height/1000)
        except (TypeError, ValueError, IndexError):
            pass
        ref = match[1].strip()
        if tail.strip():
            add(tail, bbox)
        elif ref.casefold() not in REGION_TYPES:
            add(ref, bbox)
    return lines


class DeepSeekOCR:
    def __init__(self, transport=None, max_calls=MAX_CALLS):
        self.transport = transport or self._http
        self.calls = 0
        self.max_calls = max_calls

    @staticmethod
    def _http(url, headers, body):
        # Fixed HTTPS destination, no redirects, no automatic retry/duplicate billing.
        # Do not log the key, response body, image, or recognized text.
        req = Request(url, data=body, headers=headers, method='POST')
        try:
            with build_opener(NoRedirect()).open(req, timeout=190) as response:
                raw = response.read(4*1024*1024 + 1)
            if len(raw) > 4*1024*1024:
                raise CommercialOCRError('OCR_RESPONSE')
            # DeepSeek sends harmless leading newlines before one JSON result.
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise CommercialOCRError('OCR_RESPONSE')
            return payload
        except HTTPError as exc:
            code = {401:'OCR_AUTH',403:'OCR_AUTH',402:'OCR_BALANCE',429:'OCR_LIMIT',413:'OCR_IMAGE_LIMIT',400:'OCR_RESPONSE'}.get(exc.code,'OCR_NETWORK')
            raise CommercialOCRError(code) from None
        except (URLError, TimeoutError, OSError):
            raise CommercialOCRError('OCR_NETWORK') from None
        except (ValueError, UnicodeError):
            raise CommercialOCRError('OCR_RESPONSE') from None

    @staticmethod
    def encode_image(image):
        from PIL import Image, ImageOps
        image = ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((2400,2400), Image.Resampling.LANCZOS)
        stream=io.BytesIO()
        image.save(stream,'JPEG',quality=88,optimize=True)
        data=stream.getvalue()
        if len(data)>5*1024*1024:
            raise CommercialOCRError('OCR_IMAGE_LIMIT')
        return data, image.width, image.height

    def recognize(self, image):
        if not configured():
            raise CommercialOCRError('OCR_NOT_CONFIGURED')
        if self.calls >= self.max_calls:
            raise CommercialOCRError('OCR_JOB_LIMIT')
        binary,width,height=self.encode_image(image)
        boundary='bond-ocr-'+secrets.token_hex(20)
        body=(f'--{boundary}\r\nContent-Disposition: form-data; name="purpose"\r\n\r\ntext_recognition\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="scan.jpg"\r\nContent-Type: image/jpeg\r\n\r\n').encode('ascii')+binary+f'\r\n--{boundary}--\r\n'.encode('ascii')
        headers={'Authorization':'Bearer '+os.environ['DEEPSEEK_API_KEY'].strip(), 'Content-Type':'multipart/form-data; boundary='+boundary,'Accept':'application/json'}
        self.calls+=1
        payload=self.transport(OCR_URL,headers,body)
        if 'error' in payload:
            error=payload['error'] if isinstance(payload['error'],dict) else {}
            code=str(error.get('code',''))
            raise CommercialOCRError('OCR_NETWORK' if 'timeout' in code or 'busy' in code else 'OCR_RESPONSE')
        pages=payload.get('pages')
        if not isinstance(pages,list) or len(pages)!=1 or not isinstance(pages[0],dict):
            raise CommercialOCRError('OCR_RESPONSE')
        page=pages[0]
        if page.get('finish_reason')!='stop':raise CommercialOCRError('OCR_INCOMPLETE')
        if not isinstance(page.get('text'),str):raise CommercialOCRError('OCR_RESPONSE')
        return parse_page_text(page['text'],width,height)
