"""A real, CPU-only OCR smoke test using an original synthetic image."""
from __future__ import annotations

import io
import inspect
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


def make_cpu_ocr():
    import cv2
    from rapidocr_onnxruntime import RapidOCR

    # Avoid excessive thread allocation on a small CPU instance. The package's
    # included ONNX weights are resolved locally, never fetched at request time.
    cv2.setNumThreads(1)
    return RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1,
                    det_limit_side_len=640, det_limit_type='max',
                    det_use_cuda=False, cls_use_cuda=False, rec_use_cuda=False)


def recognize_demo_image():
    reader = LocalReader(ocr_factory=make_cpu_ocr)
    img = synthetic_image()
    doc = reader.read('sample/business_profile.png', img, None)
    if doc.status != 'success' or not any(p.method == 'OCR' and p.lines for p in doc.pages):
        raise RuntimeError('Synthetic OCR demonstration did not recognize text')
    return doc, img


def smoke_test():
    from rapidocr_onnxruntime import RapidOCR
    from local_upload import explicit_fields
    from main import load_mapping
    from pypdf import PdfReader
    from fixed_template import read_template
    from main import validate_template

    model_dir = Path(inspect.getfile(RapidOCR)).parent / 'models'
    models = list(model_dir.glob('*.onnx'))
    if len(models) < 3 or any(p.stat().st_size == 0 for p in models):
        raise RuntimeError('Bundled ONNX model files missing')
    doc, _ = recognize_demo_image()
    archive = Archive()
    mapping = load_mapping(Path(__file__).resolve().parent / 'field_mapping.json')
    validate_template(PdfReader(io.BytesIO(read_template())), mapping)
    explicit_fields(archive, [doc], mapping)
    if archive.value('company.business_activity') != 'Electronics retail':
        raise RuntimeError('OCR did not extract the expected synthetic business activity')
    print(f'OCR deployment check passed: {len(models)} bundled models; synthetic image recognized and mapped to b008; fixed original template verified.')


if __name__ == '__main__':
    smoke_test()
