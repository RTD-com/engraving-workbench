"""A-218 synthetic entity census only; no private inputs, CAM or acceptance."""

from copy import deepcopy
from dataclasses import replace
import json
import unittest

from engraving.document import Drawing, DrawingSource, Entity, IDENTITY_XY, Layer, WorkbenchError
from engraving.geometry import Circle, Line, Polyline, Vertex
from engraving.r12_source_index import Origin, R12SourceIndex, geometry_sha
from engraving.sheet_inventory import MAX_PAGE, review


def eid(index):
    return f'{index:032x}'


def example():
    # Original source's model space order intentionally differs from ID order.
    original = [Entity(eid(9), Circle((3, 1), 2)),
                Entity(eid(7), Polyline((Vertex(-3, 1, -.375), Vertex(0, 7), Vertex(-3, 1)), False)),
                Entity(eid(6), Line((2, 3), (5, 8)), 'Fixed')]
    index = R12SourceIndex(eid(99), 'd' * 64,
                           tuple(Origin(i, e.id, e.as_dict()['type'], geometry_sha(e.geometry))
                                 for i, e in enumerate(original, start=1)))
    source = DrawingSource(index.source_id, 'dxf', 'mm', 'explicit', IDENTITY_XY,
                           tuple(e.id for e in original[1:]))
    # The circle was deleted and redrawn perfectly at the same coordinates,
    # under a new ID. The line moved. The open polyline's endpoints coincide.
    current = (replace(original[-1], geometry=Line((2, 4), (5, 9))), Entity(eid(1), original[0].geometry),
               original[1], Entity(eid(14), Circle((19, 0), 3)))
    return Drawing(layers=(Layer('0'), Layer('Fixed', locked=True, off=True)), entities=current,
                   sources=(source,), contour_roles=((eid(7), 'region'), (eid(6), 'on_line')),
                   r12_source_index=index)


class SheetInventoryTests(unittest.TestCase):
    def setUp(self):
        self.d = example()
        self.bind = {'source_id': self.d.r12_source_index.source_id,
                     'source_sha256': self.d.r12_source_index.source_sha256}

    def test_full_origin_order_and_equal_replacement_is_not_the_original(self):
        report = review(self.d)
        self.assertEqual([(r['original_id'], r['current_id'], r['geometry_status']) for r in report['rows']],
                         [(eid(9), None, 'missing'), (eid(7), eid(7), 'unchanged'),
                          (eid(6), eid(6), 'modified'), (None, eid(1), 'current_only'),
                          (None, eid(14), 'current_only')])
        self.assertEqual(report['counts']['all'], 5)
        self.assertEqual(report['counts']['missing'], 1)
        self.assertEqual(report['counts']['unclassified'], 2)  # not the missing original
        self.assertEqual(report['counts']['restricted'], 1)
        self.assertEqual(report['counts']['conflict'], 1)
        self.assertIsNone(report['next_offset'])
        self.assertFalse(report['authenticated'] or report['can_apply'] or report['can_output'])
        self.assertEqual(json.loads(json.dumps(report, allow_nan=False)), report)

    def test_order_and_pages_not_current_storage_order_or_global_total(self):
        before = review(self.d)
        self.assertEqual(review(replace(self.d, entities=self.d.entities[::-1])), before)
        first = review(self.d, category='current_only', limit=1)
        self.assertEqual((first['total'], first['next_offset'], first['rows'][0]['current_id']), (2, 1, eid(1)))
        second = review(self.d, category='current_only', offset=first['next_offset'], limit=1)
        self.assertEqual((second['total'], second['next_offset'], second['rows'][0]['current_id']), (2, None, eid(14)))
        self.assertEqual(first['counts'], second['counts'])
        self.assertEqual(review(self.d, offset=100)['rows'], [])

    def test_open_even_when_endpoints_coincide_and_signed_bulge_matches_exact_original(self):
        p = review(self.d, lookup_ordinal=2)['rows'][0]
        self.assertEqual((p['geometry_status'], p['closed']), ('unchanged', False))
        self.assertIn('OPEN_REGION_REVIEW', p['issues'])
        entity = next(x for x in self.d.entities if x.id == eid(7))
        v = entity.geometry.vertices
        changed = replace(entity, geometry=Polyline((replace(v[0], bulge=-v[0].bulge), *v[1:]), False))
        alt = replace(self.d, entities=tuple(changed if x.id == changed.id else x for x in self.d.entities))
        self.assertEqual(review(alt, lookup_id=entity.id)['rows'][0]['geometry_status'], 'modified')
        self.assertEqual(geometry_sha(entity.geometry), self.d.r12_source_index.entries[1].geometry_sha256)

    def test_role_suggestions_clear_conflict_and_manual_annotations_do_not_change_drawing(self):
        before = deepcopy(self.d)
        r = review(self.d, **self.bind, proposals=[{'ordinal': 2, 'role': None}, {'ordinal': 3, 'role': 'keepout'}])
        missing, area, protect, extra, _ = r['rows']
        self.assertFalse(missing['role_proposed'])
        self.assertTrue(area['role_proposed'])
        self.assertIsNone(area['proposed_role'])
        self.assertIn('ROLE_CONFLICT', area['issues'])
        self.assertIn('SOURCE_ANNOTATION_ONLY', protect['issues'])
        self.assertIn('REVIEW_ONLY_ROLE_WITH_ACTIVE_ROLE', protect['issues'])
        self.assertEqual((protect['current_role'], protect['proposed_role']), ('on_line', 'keepout'))
        self.assertFalse(protect['layer_visible'])
        self.assertTrue(protect['layer_locked'])
        self.assertEqual((r['counts']['annotation'], r['counts']['conflict']), (1, 2))
        self.assertIsNone(extra['current_role'])
        self.assertEqual(self.d, before)
        self.assertEqual(self.d.contour_roles, ((eid(7), 'region'), (eid(6), 'on_line')))

    def test_non_actionable_observation_not_conflated_with_same_s11_role(self):
        for annotation in ('frame', 'line', 'island', 'pocket', 'hold', 'keepout'):
            with self.subTest(annotation=annotation):
                r = review(self.d, **self.bind, proposals=[{'ordinal': 3, 'role': annotation}], category='annotation')
                self.assertEqual(r['total'], 1)
                self.assertEqual((r['rows'][0]['proposed_role'], r['rows'][0]['current_role']), (annotation, 'on_line'))
                self.assertIn('SOURCE_ANNOTATION_ONLY', r['rows'][0]['issues'])
                self.assertFalse(r['can_apply'])

    def test_no_origin_means_unknown_including_a_complete_looking_drawing(self):
        doc = replace(self.d, r12_source_index=None)
        r = review(doc)
        self.assertEqual((r['source_status'], r['missing_determinable']), ('unknown', False))
        self.assertEqual((r['counts']['unknown'], r['counts']['current_only'], r['counts']['missing']), (4, 0, 0))
        self.assertTrue(all(x['ordinal'] is None and x['original_id'] is None for x in r['rows']))
        self.assertEqual(review(doc, lookup_ordinal=1)['total'], 0)
        self.assertEqual(review(Drawing())['rows'], [])

    def test_lookup_by_id_works_for_missing_original_and_does_not_select_nearby_objects(self):
        for kwargs in ({'lookup_id': eid(9)}, {'lookup_ordinal': 1}):
            r = review(self.d, **kwargs)
            self.assertEqual(r['total'], 1)
            self.assertEqual((r['rows'][0]['ordinal'], r['rows'][0]['current_id']), (1, None))
            self.assertEqual(r['counts']['all'], 5)
        self.assertEqual(review(self.d, lookup_id=eid(123))['rows'], [])
        self.assertEqual(review(self.d, lookup_ordinal=4)['rows'], [])

    def test_invalid_origin_or_pagination_fails_closed(self):
        row = {'ordinal': 1, 'role': 'on_line'}
        for args in ({'source_id': self.bind['source_id']}, {'proposals': [row]},
                     self.bind | {'source_sha256': 'e' * 64}, self.bind | {'proposals': [row, row]},
                     self.bind | {'proposals': [row | {'ordinal': True}]},
                     self.bind | {'proposals': [row | {'ordinal': 45}]},
                     self.bind | {'proposals': [row | {'role': 'drill'}]},
                     self.bind | {'proposals': [row | {'x': 0}]}, {'lookup_ordinal': False},
                     {'lookup_ordinal': 1, 'lookup_id': eid(9)}, {'lookup_id': eid(9), 'offset': 2},
                     {'lookup_id': eid(9), 'category': 'missing'}, {'limit': MAX_PAGE + 1},
                     {'limit': True}, {'offset': -1}, {'category': []}):
            with self.subTest(args=args), self.assertRaises(WorkbenchError):
                review(self.d, **args)
        for d in (replace(self.d, entities=self.d.entities + (self.d.entities[0],)),
                  replace(self.d, sources=()), replace(self.d, layers=(Layer('0'),))):
            with self.subTest(malformed=d), self.assertRaises(WorkbenchError):
                review(d)

    def test_unrelated_drawings_do_not_have_to_use_native_source_types_or_named_layers(self):
        from engraving.geometry import DesignPoint, Ellipse
        a = Entity('reference', DesignPoint((0, 2)), 'custom')
        b = Entity('cut', Ellipse((2, 8), (3, 1), .5), 'custom')
        d = Drawing(layers=(Layer('custom'),), entities=(a, b), contour_roles=((a.id, 'outline'), (b.id, 'region')))
        r = review(d)
        self.assertEqual([x['current_id'] for x in r['rows']], ['cut', 'reference'])
        self.assertEqual([x['closed'] for x in r['rows']], [True, None])
        self.assertIn('NON_CURVE_ROLE', r['rows'][1]['issues'])
        self.assertFalse(r['can_output'])

    def test_census_crosses_page_limits_without_slicing_the_origin_or_omitting_low_frequency_issues(self):
        # More than one output page, and more than the point-query/proposal caps
        # of the older per-row review command. The issue is at the tail.
        size = MAX_PAGE * 2 + 7
        objects = tuple(Entity(eid(i), Circle((i * 4, -1), 1)) for i in range(1, size + 1))
        entries = tuple(Origin(i, e.id, 'CIRCLE', geometry_sha(e.geometry)) for i, e in enumerate(objects, 1))
        index = R12SourceIndex(eid(size + 2), 'a' * 64, entries)
        source = DrawingSource(index.source_id, 'dxf', 'mm', 'explicit', IDENTITY_XY, tuple(e.id for e in objects[:-1]))
        d = Drawing(entities=tuple(reversed(objects[:-1])), r12_source_index=index, sources=(source,))
        args = {'source_id': index.source_id, 'source_sha256': index.source_sha256,
                'proposals': [{'ordinal': i, 'role': 'hold'} for i in range(1, size + 1)]}
        report = review(d, **args, limit=MAX_PAGE)
        self.assertEqual((report['counts']['all'], report['counts']['missing'], report['counts']['annotation']),
                         (size, 1, size))
        self.assertEqual(len(report['rows']), MAX_PAGE)
        ordinals = [r['ordinal'] for r in report['rows']]
        while report['next_offset'] is not None:
            report = review(d, **args, offset=report['next_offset'], limit=MAX_PAGE)
            ordinals.extend(r['ordinal'] for r in report['rows'])
        self.assertEqual(ordinals, list(range(1, size + 1)))
        lost = review(d, **args, category='missing')
        self.assertEqual(lost['rows'][0]['ordinal'], size)
        self.assertEqual(lost['rows'][0]['proposed_role'], 'hold')
        self.assertIsNone(lost['rows'][0]['current_id'])
