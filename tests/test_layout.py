"""Regression tests for element geometry, variants, pixel binding and evidence."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / 'video-production'
sys.path.insert(0, str(SKILL / 'scripts'))
import layout
import proof
import deliver
from test_inkbox import logo


def sample():
    return json.loads((SKILL / 'assets/layout-plan.json').read_text(encoding='utf-8'))


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.plan = sample()
        self.card = self.plan['layouts']['camera_card']
        self.label = self.card['text']['label']
        self.cta = self.card['buttons']['cta']

    def row(self):
        return layout.audit(self.plan)['layouts']['camera_card']

    def test_grouped_left_alignment_scaling_and_geometry(self):
        row = self.row()
        self.assertEqual(row['status'], 'PASS')
        self.assertEqual(row['advice'], [])
        self.assertEqual(row['buttons']['cta']['padding'], [45,28,45,28])
        self.assertEqual(row['gaps'][0]['preview_px'], 23.33)
        self.assertEqual([v['offset'] for v in row['align']], [0,0,0,0])
        self.assertEqual(row['glyph_px']['model'], 22)

    def test_shift_uses_ink_not_line_height_and_separates_severity(self):
        self.label['box'] = [700,604,1005,659]
        row = self.row()
        button = row['buttons']['cta']
        self.assertEqual(button['padding'], [40,39,45,16])
        self.assertEqual(button['center_shift'], [2.5,-11.5])
        self.assertEqual(len(row['advice']), 2)
        self.assertEqual(row['status'], 'PASS')
        self.cta['level'] = 'required'
        self.assertEqual(self.row()['issues'], row['advice'])
        self.assertEqual(self.row()['status'], 'FAIL')

    def test_touching_without_overlap_and_short_gap(self):
        self.card['protect'][0][2] = 660
        row = self.row()
        self.assertFalse(row['issues'])
        self.assertEqual(row['gaps'][0]['shortfall'], 60)
        self.card['gaps'][0]['level'] = 'required'
        self.assertEqual(self.row()['status'], 'FAIL')
        self.card['protect'][0][2] = 600
        self.assertEqual(self.row()['status'], 'PASS')

    def test_vertical_spacing_half_pixel_and_group_alignment(self):
        self.card['gaps'] = [{'from':'spec','to':'cta','min':175,'axis':'y'}]
        self.cta['box'][3] += 11
        self.assertEqual(self.row()['align'][-1]['offset'], 5.5)
        self.assertEqual(self.row()['gaps'][0]['px'], 174)
        self.assertEqual(self.row()['gaps'][0]['shortfall'], 1)
        self.card['align'][1].update(level='required', tolerance=5)
        self.assertIn('column: cy outside tolerance', self.row()['issues'])

    def test_peak_container_crosses_bounds_with_safe_caption(self):
        self.cta['box'] = [570,550,1150,695]
        issues = self.row()['issues']
        self.assertCountEqual(issues, ['cta: outside safe area', 'cta: overlaps protected-1'])

    def test_button_cannot_hide_other_text(self):
        self.card['text']['other'] = {'box':[663,570,679,620]}
        self.assertIn('cta: overlaps other', self.row()['issues'])

    def test_variants_keep_failed_missing_and_advisory_distinct(self):
        data = json.loads((ROOT/'examples/layout_variants.json').read_text())
        report = layout.audit(data)
        self.assertEqual(report['status'], 'FAIL')
        self.assertIn('regular', report['layout_advice'])
        self.assertEqual(report['layouts']['regular']['status'], 'PASS')
        self.assertEqual(report['layouts']['long']['buttons']['cta']['padding'][2], -10)
        self.assertIn('label: outside cta', report['layouts']['long']['issues'])
        self.assertEqual(report['layouts']['peak']['status'], 'NOT_CHECKED')
        data['layouts'].clear()
        self.assertEqual(layout.audit(data)['status'], 'NOT_CHECKED')

    def test_reference_missing_and_typo(self):
        self.card['protect'] = [None]
        self.assertEqual(self.row()['status'], 'NOT_CHECKED')
        self.assertFalse(self.row()['gaps'])
        self.card['gaps'][0]['from'] = 'typo'
        with self.assertRaisesRegex(ValueError, 'Unknown reference'):
            self.row()

    def test_invalid_fields_rejected(self):
        for edit in [dict(level='mandate'), dict(min_pad=[1,1]), dict(max_offset=[True,1]),
                     dict(box=[1,0,1201,20]), dict(label='missing'), dict(margin=4)]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                card = copy.deepcopy(self.card)
                card['buttons']['cta'].update(edit)
                layout.layout(card, (1200,900))
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            layout.audit(dict(self.plan, expected_layouts=['a','a']))

    def test_frame_is_required_for_extended_video_plan(self):
        del self.card['frame']
        row = layout.evaluate(self.plan, (1200,900), count=20)['camera_card']
        self.assertEqual(row['status'], 'NOT_CHECKED')
        self.card['frame'] = 20
        with self.assertRaisesRegex(ValueError, 'EOF'):
            layout.evaluate(self.plan, (1200,900), count=20)

    def test_probe_integration_and_incomplete_observation(self):
        card = dict(width=13, safe=[0,0,13,9], protect=[], frame=0, basis='test',
                    text={'word':{'box':'@ink'}}, buttons={'button':{'box':'@plate','label':'word'}},
                    probe=[['plate',0,0,13,9,'g','dark',100], ['ink',3,2,10,7,'g','light',179]])
        plan = dict(size=[13,9], layouts={'card':card})
        self.assertEqual(layout.audit(plan)['status'], 'NOT_CHECKED')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'test.png'
            source.write_bytes(logo())
            row = layout.audit(plan, source)['layouts']['card']
            self.assertEqual(row['buttons']['button']['padding'], [2,2,2,2])
            self.assertEqual(row['status'], 'PASS')
            card['probe'][1][-1] = 181
            row = layout.audit(plan, source)['layouts']['card']
            self.assertEqual(row['status'], 'NOT_CHECKED')
            self.assertIsNone(row['boxes']['word'])
            self.assertNotIn('button',row['buttons'])
            with self.assertRaisesRegex(ValueError, 'canvas'):
                layout.audit(dict(plan, size=[13,10]),source)

    def test_duplicate_cli_keys_are_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'bad.json'
            path.write_text('{"size":[5,5],"size":[8,8]}')
            result = subprocess.run([sys.executable,'-B',SKILL/'scripts/layout.py',path],
                                    capture_output=True, timeout=15)
            self.assertEqual(result.returncode,2)
            self.assertIn(b'Duplicate',result.stderr)

    def test_video_proof_preserves_missing_frame_and_failure(self):
        movie = ROOT / 'examples/coast/01.mp4'
        card = dict(width=300, frame=9, basis='test', safe=[0,0,100,100], protect=[],
                    text={'label':{'box':[5,5,43,22]}},
                    buttons={'button':{'label':'label','box':[2,2,104,26]}})
        result = proof.check(movie, dict(frames=114, fps=30, layouts={'start':card},
                                         expected_layouts=['start','peak']))
        self.assertIn(9, result['picks'])
        self.assertEqual(result['failed'], ['start'])
        self.assertEqual(result['review_regions'], ['layout.peak'])
        self.assertEqual(result['status'], 'FAIL')

    def test_delivery_requires_independent_state_evidence(self):
        sheet = json.loads((SKILL/'assets/release.json').read_text())
        sheet.update(export='a.mp4',sha256='test')
        for row in sheet['checks'].values():
            row.update(status='PASS',evidence='fixture')
        item = dict(review='review.json', proof='proof.json', required=[], required_layouts=['peak'])
        evidence = dict(sha256='test', status='PASS', review_regions=[], layout_advice={'hold':['demo']})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def run():
                (root/'review.json').write_text(json.dumps(sheet))
                (root/'proof.json').write_text(json.dumps(evidence))
                return deliver.review_film(root, 'a.mp4', item, {'size':1,'sha256':'test'}, False)
            self.assertEqual(run()['pending'], ['verify.layout.peak'])
            sheet['checks']['verify.layout.peak'] = {'status':'PASS','evidence':'control'}
            self.assertEqual(run()['status'],'FINAL')
            self.assertEqual(run()['layout_advice'], {'hold':['demo']})
            evidence['layouts'] = {'peak':dict(status='FAIL', issues=['overflow'])}
            self.assertEqual(run()['status'],'DRAFT')
            del sheet['checks']['verify.layout.peak']
            evidence['layouts']['peak'] = dict(status='PASS', issues=[], unchecked=[],frame=3,basis='test')
            self.assertEqual(run()['status'],'FINAL')
            sheet['checks']['layout']['status'] = 'NOT_APPLICABLE'
            self.assertEqual(run()['status'],'REVIEW')


if __name__ == '__main__':
    unittest.main()
