"""Check the PDF and report consistency without printing any client values."""
import argparse
import json
from pathlib import Path

from pypdf import PdfReader

from main import report_value, verify_pdf


def main():
    parser = argparse.ArgumentParser(description='验证本地填表产物（不显示客户值）')
    parser.add_argument('--output', type=Path, default=Path('output'))
    args = parser.parse_args()
    folder = args.output
    pdf = folder / 'filled_application.pdf'
    fields = PdfReader(pdf).get_fields() or {}
    values = {k: str(v['/V']) for k, v in fields.items() if v.get('/V') not in ('', None)}
    filled = json.loads((folder / 'filled.json').read_text(encoding='utf-8'))
    empty = json.loads((folder / 'empty.json').read_text(encoding='utf-8'))
    filled_ids = {x['field_id'] for x in filled}
    empty_ids = {x['field_id'] for x in empty}
    assert len(fields) == 166
    assert len(filled_ids) == len(filled) and len(empty_ids) == len(empty)
    assert filled_ids == set(values)
    assert empty_ids == set(fields) - filled_ids
    assert not (filled_ids & empty_ids)
    assert all(x.get('source') and report_value(x['field_id'], values[x['field_id']]) == x['value'] for x in filled)
    assert not any(x in values for x in ('j010', 'j013'))
    verify_pdf(pdf, values, set(fields), 11)
    print(f'检查通过：11 页 / 166 个可编辑字段 / {len(filled)} 已填 / {len(empty)} 未填。')
    print('字段报告、PDF 值、显示外观、空白字段和待本人签署字段一致。')


if __name__ == '__main__':
    main()
