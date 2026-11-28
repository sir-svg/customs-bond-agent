"""Conservative label/layout based extraction for previously unseen documents."""
from __future__ import annotations

import json
import re
from pathlib import Path

from main import EMAIL, EIN, PHONE, CITY_STATE_ZIP, parse_date

ROOT = Path(__file__).resolve().parent


def value_for(rule, raw):
    raw = raw.strip()
    choices = {k.casefold(): v for k,v in rule.get('choices', {}).items()}
    if raw.casefold() in choices:
        return choices[raw.casefold()]
    fmt = rule['format']
    if fmt == 'choice':
        return None
    if fmt == 'date':
        return parse_date(raw)
    if fmt == 'us_state':
        state = re.fullmatch(r'([A-Za-z]{2})(?:\s*,?\s*(?:USA|US|United States))?',raw,re.I)
        return state[1].upper() if state and state[1].upper() in 'AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC'.split() else None
    if fmt == 'city_line':
        stripped=re.sub(r',?\s+(?:USA|US|United States)$','',raw,flags=re.I)
        m=CITY_STATE_ZIP.fullmatch(stripped)
        return tuple(m.groups()) if m else None
    if fmt == 'email':
        return raw if EMAIL.fullmatch(raw) else None
    if fmt == 'phone':
        if not PHONE.fullmatch(raw):
            return None
        digits = re.sub(r'\D','',raw)
        return digits[1:] if len(digits)==11 and digits.startswith('1') else digits if len(digits)==10 else None
    if fmt == 'ein':
        return raw if EIN.fullmatch(raw) else None
    if fmt == 'registration':
        return raw if re.fullmatch(r'[A-Za-z0-9-]{3,30}',raw) else None
    if fmt == 'name':
        return raw if re.fullmatch(r"[A-Za-z][A-Za-z .'-]{2,119}",raw) and len(raw.split()) >= 2 else None
    if fmt == 'usd':
        m = re.fullmatch(r'(?:USD\s*|\$\s*)?([0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,12})(?:\.(\d{1,2}))?\s*(?:USD)?',raw,re.I)
        return m[1].replace(',','')+('.'+m[2] if m[2] else '') if m else None
    if fmt == 'text':
        return raw if re.fullmatch(r'[\x20-\x7e]{1,120}',raw) and not re.search(r'\d{7,}|@|https?://',raw) else None
    return None


def normalized_label(s):
    return ' '.join(s.strip().rstrip(':：=').strip().casefold().split())


def add_generic_fields(archive, documents, mapping):
    config = json.loads((ROOT/'generic_labels.json').read_text(encoding='utf-8'))
    # Merge the supplemental rules into the generic label reader so value-on-next-line
    # and value-in-an-adjacent-PDF-column work for them too.
    supplement = json.loads((ROOT/'supplemental_fields.json').read_text(encoding='utf-8'))
    config.update({fid:{**rule,'transform':'identity'} for fid,rule in supplement.items()})
    aliases = {normalized_label(label):(fid,rule) for fid,rule in config.items() for label in rule['labels']}
    for doc in documents:
        if doc.status!='success' or doc.kind in ('ssn_record','passport','driver_license','portrait'):
            continue
        for page in doc.pages:
            for i,line in enumerate(page.lines):
                if line.confidence < .90:
                    continue
                text=line.text.strip()
                label,value_line,raw=None,line,None
                # Test known labels longest-first; some labels contain a colon.
                for alias in sorted(aliases,key=len,reverse=True):
                    if (m:=re.fullmatch(re.escape(alias)+r'\s*[:：=]\s*(.+)',text,re.I)):
                        label,raw=alias,m[1];break
                if label is None and normalized_label(text) in aliases:
                    label=normalized_label(text)
                    value_line=page.right_of(line.text)
                    if value_line is None and i+1<len(page.lines):
                        following=page.lines[i+1]
                        # For PDF/images only consider geographically adjacent text.
                        if not line.bbox or (following.bbox and 0<=following.bbox[1]-line.bbox[1]<=max(40,2*(line.bbox[3]-line.bbox[1]))):
                            value_line=following
                    if value_line is None or value_line.confidence<.90 or normalized_label(value_line.text) in aliases:
                        continue
                    raw=value_line.text
                if label is None or raw is None:
                    continue
                fid,rule=aliases[label]
                value=value_for(rule,raw)
                if value is not None:
                    src=doc.evidence(page,'explicit label: '+label,value_line);conf=min(line.confidence,value_line.confidence)
                    if rule['format']=='city_line':
                        for key,item in zip(('city','state','zip','country'),(*value,'USA')):
                            archive.add(rule['path']+'.'+key,item.upper(),src,conf)
                    else:
                        archive.add(rule['path'],value,src,conf)
    for fid,rule in config.items():
        if archive.get(rule['path']):
            # Do not replace existing protected mappings; all direct fields retain
            # their existing conflict semantics and evidence.
            existing=mapping['fields'].get(fid)
            if not existing or not existing.get('paths'):
                mapping['fields'][fid]={'paths':[rule['path']],'transform':rule.get('transform','identity'),'note':'仅依据原文明确标注的信息，不进行推测。'}
    if archive.get('person.primary_contact_title') and not archive.get('person.member_role'):
        mapping['fields']['c002']={'paths':['person.primary_contact_title','person.full_name'],'transform':'identity','note':'资料明确提供的主要联系人职务。'}
