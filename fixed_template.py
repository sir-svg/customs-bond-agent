"""The approved, blank 11-page Customs Bond output template."""
from hashlib import sha256
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent / 'assets' / 'customs_bond_blank.pdf'
EXPECTED_SHA256 = '36c400bc0684bb49630390e598a63aa898ec5079e7ae8fbf9e33c0c7c3488c4f'
TEMPLATE_LABEL = '系统内置原版 Customs Bond 申请表（11 页 / 166 字段）'


def read_template():
    data = TEMPLATE.read_bytes()
    if sha256(data).hexdigest() != EXPECTED_SHA256:
        raise RuntimeError('Fixed blank template integrity check failed')
    return data
