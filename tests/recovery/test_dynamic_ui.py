import copy,unittest,shutil,subprocess
from pathlib import Path
from grea.recovery.targets.dynamic_ui import POLICY,driven_fields,expectations,verify_probes,probe_sources

def creator_script(script):
    # Use the real Editor helpers under their generated extension filenames.
    return r'''
const targetModule=require('module'),targetLoad=targetModule._load,targetPath=require('path');
const targetAliases={'./static-sort-serialization.js':'CreatorStaticSortSerialization.js',
 './owned-import-undo.js':'CreatorOwnedImportUndo.js','./editor-undo-diagnostics.js':'CreatorEditorUndoDiagnostics.js',
 './owned-build-scene-teardown.js':'CreatorOwnedBuildSceneTeardown.js',
 './creator-saved-scene-scope.js':'CreatorSavedSceneScope.js'};
targetModule._load=function(name,...args){return targetLoad.call(this,targetAliases[name]?
 targetPath.join(targetPath.dirname(process.argv[1]),targetAliases[name]):name,...args);};
''' + script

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

    def test_creator_progress_profile_drives_only_native_bar_x_geometry(self):
        source=dict(sourceId='bar',position=[-110,7,8],size=[220,18],children=[])
        component=dict(sourceId='progress',node='container',barNode='bar',type='cc.ProgressBar',
                       convertible=True,enabled=True,presentationPolicy='native-horizontal-tiled-progress-v1')
        plan=dict(targetProfile='cocos-3.8.8',uiGeometryReadback=POLICY,nodes=[source],components=[component])
        self.assertEqual(driven_fields(plan),{'bar':{'position':{0},'size':{0}}})
        expected,gaps=expectations(plan,[dict(sourceId='bar',position=[-116,99,99],size=[198,99])],'CreatorPrefab')
        self.assertEqual(gaps,[])
        self.assertEqual(expected[0]['position'],[-116,7,8]);self.assertEqual(expected[0]['size'],[198,18])

        for changes in ({'targetProfile':'unity-6000.7.1f1-ugui'},
                        {'components':[dict(component,presentationPolicy='unknown')]},
                        {'components':[dict(component,enabled=False)]},
                        {'components':[dict(component,convertible=False)]}):
            with self.subTest(changes=changes):
                self.assertEqual(driven_fields(plan|changes),{})

    def test_creator_richtext_drives_both_size_axes_with_native_max_width_contract(self):
        node=dict(sourceId='text#node',position=[3,4,0],size=[85.35,30.24],children=[])
        component=dict(sourceId='text#rich',node='text#node',type='cc.RichText',convertible=True,enabled=True,
                       text='<color=#cb945a>建造</color><color=#de551f>5</color><color=#cb945a>次</color>',
                       fontSize=24,lineHeight=24,maxWidth=0)
        plan=dict(targetProfile='cocos-3.8.8',uiGeometryReadback=POLICY,nodes=[node],components=[component])
        original=copy.deepcopy(plan)
        self.assertEqual(driven_fields(plan),{'text#node':{'size':{0,1}}})
        expected,gaps=expectations(plan,[dict(sourceId='text#node',position=[999,999,999],size=[86.4,30.24])],'CreatorScene')
        self.assertEqual(gaps,[]);self.assertEqual(expected[0]['size'],[86.4,30.24])
        self.assertEqual(expected[0]['position'],[3,4,0]);self.assertEqual(plan,original)
        positive_width=dict(plan,components=[dict(component,maxWidth=440)])
        self.assertEqual(driven_fields(positive_width),{'text#node':{'size':{0,1}}})
        self.assertEqual(driven_fields(dict(plan,targetProfile='unity-6000.7.1f1-ugui')), {})
        self.assertEqual(driven_fields(dict(plan,components=[dict(component,enabled=False)])), {})
        self.assertEqual(driven_fields(dict(plan,components=[dict(component,convertible=False)])), {})

    def test_creator_scrollview_content_setter_drives_only_content_position(self):
        content=dict(sourceId='content',position=[160,0,3],size=[100,120],children=[])
        scroll=dict(sourceId='scroll',node='scrollNode',content='content',type='cc.ScrollView',
                    convertible=True,enabled=True,horizontal=True,vertical=False)
        plan=dict(targetProfile='cocos-3.8.8',uiGeometryReadback=POLICY,nodes=[content],components=[scroll])
        self.assertEqual(driven_fields(plan),{'content':{'position':{0}}})
        expected,gaps=expectations(plan,[dict(sourceId='content',position=[50,0,99],size=[100,120])],'CreatorPrefab')
        self.assertEqual(gaps,[]);self.assertEqual(expected[0]['position'],[50,0,3])
        self.assertEqual(expected[0]['size'],[100,120])

        # The content property setter runs synchronously even when the native
        # component is disabled; its serialized direction flags still select
        # the affected axis.
        disabled=dict(plan,components=[dict(scroll,enabled=False,horizontal=False,vertical=True)])
        self.assertEqual(driven_fields(disabled),{'content':{'position':{1}}})
        self.assertEqual(driven_fields(dict(plan,targetProfile='unity-6000.7.1f1-ugui')), {})
        self.assertEqual(driven_fields(dict(plan,components=[dict(scroll,convertible=False)])), {})
        self.assertEqual(driven_fields(dict(plan,nodes=[])), {})
        self.assertEqual(driven_fields(dict(plan,components=[dict(scroll,horizontal=False,vertical=False)])), {})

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
