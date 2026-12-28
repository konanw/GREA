import copy,unittest
from grea.recovery.targets.dynamic_ui import POLICY,driven_fields,expectations,verify_probes,probe_sources

class DynamicUiEvidenceTests(unittest.TestCase):

    def test_v2_grid_and_child_resize_cannot_pass_with_only_container_snapshots(self):
        components=[dict(sourceId='grid',node='root',type='cc.Layout',layoutType=3,resize=1,affectedByScale=True,enabled=True,convertible=True),dict(sourceId='fill',node='column',type='cc.Layout',layoutType=2,resize=2,enabled=True,convertible=True)]
        plan=dict(uiGeometryReadback=POLICY,uiStateProbeVersion=2,nodes=[],components=components)
        self.assertEqual(probe_sources(plan),['grid','fill']);self.assertTrue(verify_probes(plan,[]))
        actions=['baseline','add-child','hide-child','show-child','remove-child','container-resize','scale-child','resize-child','hide-show-container']
        rows=[dict(sourceId=c['sourceId'],type=c['type'],status='native-state-changes-passed',states=[dict(action=a,size=[100,50],position=[0,0])for a in actions])for c in components]
        self.assertTrue(verify_probes(plan,rows))
        for row in rows:
            for state in row['states']:state['children']=[dict(index=0,active=True,size=[40,20],position=[1,2],scale=[.8,.8])]
        self.assertEqual(verify_probes(plan,rows),[])
        rows[0]['states'][0]['children'][0]['scale'][0]=float('nan');self.assertTrue(verify_probes(plan,rows))

    def test_driven_geometry_does_not_hide_other_axes_or_mutate_source(self):
        source=dict(sourceId='parent#1',position=[4,5,6],size=[20,30],anchor=[.5,.5])
        plan=dict(uiGeometryReadback=POLICY,nodes=[source],components=[dict(sourceId='label',node='parent#1',type='cc.Label',convertible=True,enabled=True,overflow=3,text='source')])
        original=copy.deepcopy(plan)
        expected,gaps=expectations(plan,[dict(sourceId='parent#1',position=[999,999,999],size=[999,60])],'scene')
        self.assertFalse(gaps);self.assertEqual(expected[0]['size'],[20,60]);self.assertEqual(expected[0]['position'],[4,5,6]);self.assertEqual(plan,original)
        _,gaps=expectations(plan,[dict(sourceId='parent#1',size=[20,float('nan')])],'scene');self.assertTrue(gaps)
        _,gaps=expectations(plan,[],'scene');self.assertTrue(gaps)

    def test_label_size_from_compatibility_code_follows_only_the_source_line_height(self):
        def height(value,overflow=0,shown=('UnityEngine.UI.Text','Game.RecoveredSourceNode')):
            node=dict(sourceId='n',position=[0,0,0],size=[10,50.4],anchor=[.5,.5])
            label=dict(sourceId='l',node='n',type='cc.Label',convertible=False,enabled=True,overflow=overflow,lineHeight=40)
            outline=dict(sourceId='o',node='n',type='cc.LabelOutline',enabled=True,width=2)
            plan=dict(uiGeometryReadback=POLICY,nodes=[node],components=[label,outline])
            return expectations(plan,[dict(node,size=[77,value],componentTypes=list(shown))],'scene')[0][0]['size']
        # One and two lines of 40, the baseline allowance of .26 lines and 2 on each side for the outline.
        self.assertEqual(height(54.4),[77,54.4]);self.assertEqual(height(94.4),[77,94.4])
        self.assertEqual(height(60),[77,50.4])  # Not a whole number of lines: the source size stays expected.
        self.assertEqual(height(54.4,overflow=1),[10,50.4])  # A clipped label keeps the size it was given.
        self.assertEqual(height(54.4,shown=('UnityEngine.UI.Text',)),[10,50.4])

    def test_progress_richtext_and_scroll_content_keep_their_source_geometry(self):
        rows=[dict(type='cc.ProgressBar',node='container',barNode='bar',presentationPolicy='native-horizontal-tiled-progress-v1'),
              dict(type='cc.RichText',node='bar',maxWidth=0),
              dict(type='cc.ScrollView',node='container',content='bar',horizontal=True,vertical=True)]
        plan=dict(uiGeometryReadback=POLICY,nodes=[dict(sourceId='bar',position=[1,2,3],size=[4,5],children=[])],
                  components=[dict(row,sourceId=row['type'],convertible=True,enabled=True) for row in rows])
        self.assertEqual(driven_fields(plan),{})

    def test_layout_allows_only_declared_main_axis_and_probe_identity_is_required(self):
        parent=dict(sourceId='graph#0',position=[0,0,0],size=[100,50],children=['graph#1'])
        child=dict(sourceId='graph#1',position=[3,17,0],size=[40,20],children=[])
        layout=dict(sourceId='layout',type='cc.Layout',node='graph#0',convertible=True,enabled=True,layoutType=1,resize=1,alignCross=False)
        plan=dict(uiGeometryReadback=POLICY,nodes=[parent,child],components=[layout])
        expected,gaps=expectations(plan,[dict(sourceId='graph#0',size=[80,999]),dict(sourceId='graph#1',position=[25,999,999])],'scene')
        self.assertFalse(gaps);self.assertEqual(expected[0]['size'],[80,50]);self.assertEqual(expected[1]['position'],[25,17,0])
        self.assertTrue(verify_probes(plan,[]))
        proof=dict(sourceId='layout',type='cc.Layout',status='native-state-changes-passed',states=[dict(action=a,size=[100,50],position=[0,0])for a in ['baseline','add-child','hide-child','show-child','remove-child']])
        self.assertEqual(verify_probes(plan,[proof]),[])
        proof['states'].pop();self.assertTrue(verify_probes(plan,[proof]))

if __name__=='__main__':unittest.main()
