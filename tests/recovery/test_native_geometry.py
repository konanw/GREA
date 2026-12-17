import json
import shutil
import subprocess
import unittest
import tempfile
from pathlib import Path

from grea.recovery.targets.unity import cross_axis_mapping


class NativeGeometryTests(unittest.TestCase):
    def test_scaled_flow_and_child_resize_contract_rejects_undefined_division(self):
        from grea.recovery.targets.unity import layout_issues
        layout=dict(layoutType=3,resize=1,startAxis=0,affectedByScale=True,padding=[0]*4,constraint=2,constraintCount=2)
        children=[dict(scale=[.8,.8,1]),dict(scale=[.8,.8,1])]
        self.assertEqual(layout_issues(layout,children),[])
        self.assertEqual(layout_issues(dict(layout,resize=2),children),[])
        self.assertTrue(any(code=='LAYOUT_ZERO_SCALE_PENDING'for code,_ in layout_issues(dict(layout,resize=2),[dict(scale=[0,1,1])])))
        self.assertTrue(layout_issues(dict(layout,constraintCount=0),children))
        self.assertTrue(layout_issues(dict(layout,padding=[.5,0,0,0]),children))

    def test_saved_scale_and_rotation_are_required_without_rejecting_quaternion_sign(self):
        from grea.recovery.targets.unity import node_geometry_matches
        source=dict(size=[100,40],anchor=[.5,.5],position=[12,20,0],scale=[1.1,1,1],rotation=[0,0,0,1],active=True)
        actual=dict(size=source['size'],pivot=source['anchor'],position=source['position'],scale=source['scale'],rotation=[0,0,0,-1],active=True)
        self.assertTrue(node_geometry_matches(actual,source,True))
        self.assertFalse(node_geometry_matches(dict(actual,scale=[1,1,1]),source,True))
        self.assertFalse(node_geometry_matches(dict(actual,rotation=[0,0,1,0]),source,True))
        self.assertFalse(node_geometry_matches(dict(actual,position=[12.002,20,0]),source,True))
        old={k:v for k,v in actual.items() if k not in ('scale','rotation')}
        self.assertTrue(node_geometry_matches(old,source,False))
        self.assertFalse(node_geometry_matches(old,source,True))

    def test_creator3_opacity_and_emitted_renderer_color_are_required(self):
        from grea.recovery.targets.unity import node_geometry_matches
        source=dict(size=[100,40],anchor=[.5,.5],position=[12,20,0],scale=[1,1,1],rotation=[0,0,0,1],active=True,sourceGeometryProfile='cocos-3.8.7-node-ui-v1',opacity=128,color=[12,34,56,255],verifyUiColor=True)
        actual=dict(size=source['size'],pivot=source['anchor'],position=source['position'],scale=source['scale'],rotation=source['rotation'],active=True,opacity=128,color=[12,34,56,255])
        self.assertTrue(node_geometry_matches(actual,source,True))
        self.assertFalse(node_geometry_matches(dict(actual,opacity=255),source,True))
        self.assertFalse(node_geometry_matches(dict(actual,color=[255]*4),source,True))
        self.assertFalse(node_geometry_matches({k:v for k,v in actual.items()if k!='color'},source,True))

    def test_unity_prefab_count_only_receipt_does_not_prove_geometry_or_references(self):
        from .fixtures import fixture
        from grea.recovery.sources.bundle import inspect
        from grea.recovery.normalize import normalize
        from grea.recovery.targets import unity
        from grea.recovery.io import write_json,sha
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();source=fixture(root/'source')
            inspect(source,[2],root/'inspect');normalize(root/'inspect/source-manifest.json',root/'ir')
            plan=unity.plan(root/'ir/ir.json','prefab-proof',root/'plan');unity.export(root/'plan/plan.json',root/'candidate')
            spec=plan['sourcePrefabs'][0];prefab=root/'candidate'/spec['path'];prefab.parent.mkdir(parents=True,exist_ok=True);prefab.write_bytes(b'native-receipt-negative-fixture')
            write_json(root/'candidate/Analysis/Readback/editor-readback.json',dict(status='partial',unityVersion='6000.6.2f1',
                nativeFiles=[dict(path=spec['path'],sha256=sha(prefab.read_bytes()))],sourcePrefabs=[dict(sourceId=spec['sourceId'],
                path=spec['path'],guid='valid-count-only',nodeCount=spec['nodeCount'],missingScripts=0)],nodes=[],sprites=[],fonts=[],labels=[],diagnostics=[],missingScripts=0))
            report=unity.verify(root/'candidate',root/'checked','editor');codes={d['code'] for d in report['diagnostics']}
            self.assertIn('SOURCE_PREFAB_GEOMETRY_NOT_VERIFIED',codes)
            self.assertIn('SOURCE_PREFAB_REFERENCE_MISMATCH',codes)
            self.assertNotIn('SOURCE_PREFAB_NOT_VERIFIED',codes)

    def test_native_alignment_preserves_scaled_pivot_and_rejects_individual_offsets(self):
        layout=dict(layoutType=2,padding=[0,0,0,0])
        parent=dict(size=[300,233.96],anchor=[.5,.5])
        def child(width,pivot,x,scale=1,active=True):
            return dict(size=[width,100],anchor=[pivot,.5],position=[x,0,0],scale=[scale,1,1],active=active)
        children=[child(100,.5,0),child(540,0,-297,1.1)]
        self.assertEqual(cross_axis_mapping(layout,parent,children),dict(crossAxisScale=True,crossAxisAlignment=.5))
        children[1]['position'][0]=-270
        self.assertEqual(cross_axis_mapping(layout,parent,children),dict(crossAxisScale=False,crossAxisAlignment=.5))
        children[1]['position'][0]=-281
        self.assertIsNone(cross_axis_mapping(layout,parent,children))
        children[1]['active']=False
        self.assertIsNotNone(cross_axis_mapping(layout,parent,children))

    def test_stretch_requires_source_parent_and_matching_initial_geometry(self):
        from grea.recovery.targets.unity import widget_geometry_matches
        widget=dict(margins=[0,0,0,0]);node=dict(size=[750,1334],position=[0,0,0],anchor=[.5,.5])
        self.assertFalse(widget_geometry_matches(widget,node,None))
        self.assertTrue(widget_geometry_matches(widget,node,dict(size=[750,1334],anchor=[.5,.5])))
        # An inactive source panel retains its cached height. Native stretch
        # anchors would resize it even before activation; this needs an adapter.
        self.assertFalse(widget_geometry_matches(widget,node,dict(size=[750,1440],anchor=[.5,.5])))

    def test_dynamic_placeholder_is_not_a_zero_height_native_container(self):
        from grea.recovery.targets.unity import linear_container_matches
        layout=dict(layoutType=2,padding=[0,0,0,0],spacingXY=[0,0])
        children=[dict(size=[0,0],active=True)]
        self.assertFalse(linear_container_matches(layout,dict(size=[612,319]),children))
        children[0]['size']=[612,319]
        self.assertTrue(linear_container_matches(layout,dict(size=[612,319]),children))

    def test_grid_extent_rejects_scaled_and_stale_source_cells(self):
        from grea.recovery.targets.unity import grid_native_extent
        grid=dict(padding=[0,0,0,0],spacingXY=[0,-10])
        child=dict(size=[60,36],scale=[1,1,0],active=True)
        self.assertEqual(grid_native_extent(grid,dict(size=[240,36]),[child]),(36,None))
        self.assertEqual(grid_native_extent(grid,dict(size=[240,40]),[child])[1],'GRID_CACHED_CONTAINER_HANDOFF')
        self.assertEqual(grid_native_extent(grid,dict(size=[240,36]),[dict(child,scale=[.5,.5,1])])[1],'GRID_SCALED_CHILD_HANDOFF')
