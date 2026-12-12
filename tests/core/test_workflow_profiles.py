import unittest
from grea.application import dispatch


class WorkflowProfiles(unittest.TestCase):
    def plan(self, mode, engine, **kwargs):
        response = dispatch('plan_workflow', dict(mode=mode, source_engine=engine, **kwargs))
        self.assertEqual(response['status'], 'ok', response)
        return response['result']

    def test_non_unity_sources_never_use_assetripper(self):
        for engine in ('cocos', 'laya', 'other'):
            plan = self.plan('recover', engine)
            tools = {tool for step in plan['steps'] for tool in step['tool_ids']}
            self.assertNotIn('assetripper', tools)
            self.assertIn('native', plan['required_dimensions'])
        self.assertIn('assetripper', {t for s in self.plan('recover', 'unity')['steps'] for t in s['tool_ids']})

    def test_unknown_and_read_only_intents_do_not_plan_implementation(self):
        for mode in ('assess', 'evidence'):
            plan = self.plan(mode, 'cocos', source_format='wxapkg', engine_version='3.4.1')
            self.assertEqual(plan['required_dimensions'], ['identity'])
            self.assertFalse(any(step['phase'] == 'implementation' for step in plan['steps']))
        plan = self.plan('recover', 'unknown')
        self.assertEqual(plan['required_dimensions'], ['identity'])
        self.assertEqual(plan['next_decision'], 'identify_source_engine')

    def test_visible_game_work_routes_to_the_shared_visual_review(self):
        from pathlib import Path
        for mode in ('recover', 'fix', 'feature', 'deliver'):
            with self.subTest(mode=mode):
                review = self.plan(mode, 'unity')['visual_review']
                self.assertIn('### ' + review['section'], Path(review['reference']).read_text(encoding='utf-8'))
                self.assertEqual(review['verdicts'], ['functional', 'visual', 'overall'])
                self.assertIn('recordings or screenshots', review['source_media'])
                self.assertIn('saved keyframe', review['source_media'])
                self.assertIn('original window and item prefabs', review['prefab_evidence'])
                self.assertIn('original controller functions', review['logic_evidence'])
                self.assertFalse(review['executed'])
                self.assertIn('scope', review['baseline_exception'])
        self.assertNotIn('visual_review', self.plan('fix', 'unity', target_engine='none', backend='go'))

    def test_source_container_and_target_audit_are_distinct(self):
        plan = self.plan('recover', 'cocos', source_format='wxapkg', engine_version='2.4.15', target_platform='Windows')
        self.assertNotIn('unpack_xapk', {t for s in plan['steps'] for t in s['tool_ids']})
        self.assertEqual(plan['task']['target_platform'], 'Windows')
        self.assertIn('native', self.plan('refactor', 'laya')['required_dimensions'])
        self.assertEqual(self.plan('fix', 'unity')['required_dimensions'], ['rules', 'runtime'])

    def test_unity_refactor_routes_retirement_after_smoke_and_tool_promotion(self):
        workflow = self.plan('refactor', 'cocos')['refactor_workflow']
        self.assertFalse(workflow['executed'])
        self.assertEqual([row['stage'] for row in workflow['stages']],
                         ['whole_project_refactor', 'player_smoke_and_repairs',
                          'promote_reusable_tools', 'retire_intermediate_inputs'])
        self.assertIn('grea code inspect',workflow['stages'][0]['commands'])


if __name__ == '__main__': unittest.main()
