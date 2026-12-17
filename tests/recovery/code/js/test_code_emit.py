import json,unittest,tempfile,subprocess
from pathlib import Path
from grea.recovery.code.js.code_model import inspect
from grea.recovery.code.js.code_emit import emit
from grea.recovery.sources.compiled import ParseError


class CodeEmitTests(unittest.TestCase):

    def test_label_lifecycle_setter_is_not_bound_as_a_numeric_method(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();source=root/'source.js'
            source.write_text('cc._RF.push({},"rf-meter","Meter");(function(Base){function M(){};return extend(M,Base),M.prototype.initValue=function(e){this.value=e;},M.prototype.getValue=function(){return this.value;},M.prototype.onEnable=function(e){this.value=e;};})(cc.Label);')
            inspect(source,root/'model','Meter');result=emit(source,root/'model/code-model.json',root/'emit',['value'])
            self.assertEqual((result['implementedMethods'],result['pendingMethods']),(2,1));self.assertFalse((root/'emit/Cocos').exists())
            self.assertIn('namespace Grea.Presentation.UI {',(root/'emit/Unity/Assets/Game/Scripts/Presentation/UI/Meter.cs').read_text())
            contract=json.loads((root/'emit/Analysis/Code/code-contract.json').read_text());self.assertEqual(contract['presentation']['kind'],'label-adapter');self.assertEqual(contract['pendingMethods'][0]['targetStatus'],'pending-engine-lifecycle-contract')

    def test_modified_facts_and_conflicting_type_contract_are_rejected_before_output(self):
        with tempfile.TemporaryDirectory()as temp:
            root=Path(temp).resolve();source=root/'source.js';source.write_text('function Box(){}; Box.prototype.set=function(x){this.value=x;};')
            inspect(source,root/'model','Box');model=root/'model/code-model.json'
            with self.assertRaises(ParseError):emit(source,model,root/'bad',['unknown'])
            self.assertFalse((root/'bad').exists())
            facts=json.loads(model.read_text());facts['methods'][0]['semantic']['field']='another';model.write_text(json.dumps(facts))
            with self.assertRaises(ParseError)as error:emit(source,model,root/'changed',['another'])
            self.assertEqual(error.exception.code,'CODE_EMIT_MODEL_CHANGED');self.assertFalse((root/'changed').exists())


if __name__=='__main__':unittest.main()
