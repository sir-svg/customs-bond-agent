import argparse
import json
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from main import (Archive, Document, Line, PageText, extract_articles, extract_ein,
                  files_from, mapped_value, mask_number, parse_date, report_value, reconcile_ssn_name,
                  source, validate_template, verify_pdf)


class AgentTests(unittest.TestCase):
    def opts(self, **kwargs):
        return argparse.Namespace(**({'include_ssn': False, 'confirm_signer': False} | kwargs))

    def test_matching_candidates_merge_and_conflict_is_not_selected(self):
        a = Archive()
        s1, s2 = source('a.pdf', 1, 'name'), source('b.pdf', 2, 'name')
        a.add('company.legal_name', 'Example LLC', s1)
        a.add('company.legal_name', 'EXAMPLE LLC', s2)
        r = a.get('company.legal_name')
        self.assertFalse(r['conflict'])
        self.assertEqual(len(r['source']), 2)
        self.assertEqual(a.value('company.legal_name'), 'Example LLC')
        a.add('company.legal_name', 'Different LLC', s2)
        self.assertTrue(r['conflict'])
        self.assertIsNone(a.value('company.legal_name'))
        result = mapped_value(a, {'paths': ['company.legal_name']}, self.opts())
        self.assertIn('冲突', result[-1])
        self.assertEqual(len(r['candidates']), 2)

    def test_manager_is_not_a_sole_member(self):
        p = PageText(1, [Line('The LLC will be managed by'), Line('One Manager')], 'PDF_TEXT')
        a = Archive()
        extract_articles(a, Document('formation.pdf', 'formation_articles', [p]))
        self.assertEqual(a.value('company.management_structure'), 'One Manager')
        self.assertIsNone(a.value('person.member_role'))
        result = mapped_value(a, {'paths': ['person.member_role'], 'transform': 'sole_owner'}, self.opts())
        self.assertIsNone(result[0])

    def test_explicit_sole_member_supports_derived_ownership(self):
        p = PageText(1, [Line('Example LLC'), Line('EXAMPLE PERSON SOLE MBR')], 'PDF_TEXT')
        a = Archive()
        extract_ein(a, Document('tax.pdf', 'ein_notice', [p]))
        val, src, derived, _, reason = mapped_value(a, {'paths': ['person.member_role', 'person.member_name'], 'transform': 'sole_owner', 'derived': True}, self.opts())
        self.assertEqual(val, '100%')
        self.assertTrue(src)
        self.assertTrue(derived)
        self.assertIsNone(reason)

    def test_sensitive_id_requires_confirmation_and_archive_is_masked(self):
        a = Archive()
        # Deliberately invalid synthetic identifier, not real personal data.
        a.add('person.ssn', '000-00-0000', source('private.txt', None, 'SSN'))
        r = mapped_value(a, {'paths': ['person.ssn'], 'requires': 'sensitive_id_confirmed'}, self.opts())
        self.assertIsNone(r[0])
        self.assertIn('需客户确认', r[-1])
        self.assertNotIn('000-00-0000', json.dumps(a.safe_copy()))
        self.assertEqual(mask_number('000-00-0000'), '***0000')
        self.assertEqual(report_value('b013', '000-00-0000'), '***0000')

    def test_unlabelled_family_first_name_reconciles_but_different_person_conflicts(self):
        a = Archive()
        a.add('person.full_name', 'Example Middle Person', source('tax.pdf', 1, 'member'))
        a.add('person.ssn_record_name_raw', 'Person Example Middle', source('id.txt', None, 'name'))
        reconcile_ssn_name(a)
        self.assertEqual(a.value('person.full_name'), 'Example Middle Person')
        self.assertTrue(a.value('person.ssn_identity_confirmed'))
        self.assertEqual(a.value('person.ssn_record_name_raw'), 'Person Example Middle')
        b = Archive()
        b.add('person.full_name', 'Example Middle Person', source('tax.pdf', 1, 'member'))
        b.add('person.ssn_record_name_raw', 'Other Human', source('id.txt', None, 'name'))
        reconcile_ssn_name(b)
        self.assertTrue(b.get('person.full_name')['conflict'])
        self.assertIsNone(b.value('person.ssn_identity_confirmed'))

    def test_date_is_normalized_and_years_are_calculated(self):
        self.assertEqual(parse_date('09/09/2026'), '2026-09-09')
        a = Archive()
        a.add('company.formation_date', '2023-09-09', source('formation.pdf', 1, 'date'))
        a.add('documents.completion_date', '2026-08-31', source('runtime', None, 'date'))
        val, _, derived, _, reason = mapped_value(a, {'paths': ['company.formation_date', 'documents.completion_date'], 'transform': 'years_since', 'derived': True}, self.opts())
        self.assertEqual(val, '2')
        self.assertTrue(derived)
        self.assertIsNone(reason)

    def test_zip_reads_only_supported_real_files(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'sample.zip'
            with ZipFile(p, 'w') as z:
                z.writestr('folder/a.txt', 'data')
                z.writestr('__MACOSX/folder/._a.txt', 'metadata')
                z.writestr('folder/.DS_Store', 'metadata')
                z.writestr('folder/readme.exe', 'not a document')
            names = [name for name, _, _ in files_from(p)]
            self.assertEqual(names, ['folder/a.txt'])

    def test_authority_and_signature_do_not_autofill(self):
        mapping = json.loads((Path(__file__).resolve().parents[1] / 'field_mapping.json').read_text(encoding='utf-8'))
        a = Archive()
        a.add('person.organizer_name', 'Example Person', source('articles.pdf', 1, 'Organizer'))
        for field in ('c006', 'c007', 'c008', 'j010', 'j011', 'j013'):
            self.assertIsNone(mapped_value(a, mapping['fields'][field], self.opts())[0], field)

    def test_explicit_confirmations_only_unlock_their_own_fields(self):
        mapping = json.loads((Path(__file__).resolve().parents[1] / 'field_mapping.json').read_text(encoding='utf-8'))
        a = Archive()
        s = source('synthetic.txt', None, 'fixture')
        for path, value in {'person.full_name': 'Example Middle Person', 'person.confirmed_signer': 'Example Middle Person',
                            'person.member_role': 'Sole Member', 'person.ssn': '000-00-0000', 'person.ssn_identity_confirmed': True}.items():
            a.add(path, value, s)
        args = self.opts(include_ssn=True, confirm_signer=True)
        for field in ('b013', 'c006', 'c007'):
            self.assertIsNotNone(mapped_value(a, mapping['fields'][field], args)[0], field)
        for field in ('j010', 'j011', 'j013'):
            self.assertIsNone(mapped_value(a, mapping['fields'][field], args)[0], field)


if __name__ == '__main__':
    unittest.main()
