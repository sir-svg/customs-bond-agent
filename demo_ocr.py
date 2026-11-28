"""Synthetic test image and deployment checks (never call a paid API at build time)."""
from __future__ import annotations

import io
from pathlib import Path

from main import Archive, LocalReader


def synthetic_image():
    from PIL import Image, ImageDraw, ImageFont
    # Small canvas, generous whitespace, no actual customer information.
    img = Image.new('RGB', (800, 480), 'white')
    draw = ImageDraw.Draw(img)
    draw.rectangle((24, 24, 776, 456), outline='#b4bec2', width=2)
    large = ImageFont.load_default(size=30)
    normal = ImageFont.load_default(size=27)
    draw.text((52, 65), 'SYNTHETIC SAMPLE ONLY', font=large, fill='black')
    draw.text((52, 175), 'Business activity: Electronics retail', font=normal, fill='black')
    draw.text((52, 300), 'NOT A REAL CUSTOMER DOCUMENT', font=normal, fill='black')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def recognize_demo_image(reader):
    img = synthetic_image()
    doc = reader.read('sample/business_profile.png', img, None)
    return doc, img


def smoke_test():
    from commercial_ocr import DeepSeekOCR
    from main import load_mapping
    from pypdf import PdfReader
    from fixed_template import read_template
    from main import validate_template

    mapping = load_mapping(Path(__file__).resolve().parent / 'field_mapping.json')
    validate_template(PdfReader(io.BytesIO(read_template())), mapping)
    assert DeepSeekOCR().calls==0 and synthetic_image().startswith(b'\x89PNG')
    print('Deployment check passed: fixed original template and commercial OCR adapter ready. No paid OCR API called during build.')


if __name__ == '__main__':
    smoke_test()
