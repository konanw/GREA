import pytest
from importlib.resources import files

from grea.recovery.code.wasm.wasm_state_ir import lower
from recovery.code.wasm.test_erased_receiver import run_managed


@pytest.mark.parametrize(('kind','constant','add','name','expected'),[
    ('7d','430000003f','92','float','1.5f'),('7c','44000000000000e03f','a0','double','1.5'),
    ('7e','4202','7c','ulong','6UL'),
])
def test_native_loop_local_retains_its_typed_entry_zero(tmp_path,kind,constant,add,name,expected):
    # The loop first reads the implicit WASM zero. A loop backedge supplies all later values.
    body=bytes.fromhex('0101'+kind+'024003402000450d012002'+constant+add+'2102200041016b21000c000b0b20020b')
    p=dict(identity='int',storage='int',type='int',name='count')
    result=dict(identity=name,storage=name,type=name)
    lifted=lower(body,{},[p],result,static=True,object_abi=True,force_definition_webs=True)
    main='class Program { static '+name+' Run(int count) { '+lifted['source']+' } static int Main(){return Run(0)==0 && Run(3)=='+expected+'?0:1;} }'
    support=files('grea.recovery').joinpath('targets/unity_source/GreaWasmFloat32.cs').read_text()
    run_managed(tmp_path,support+'\n'+main)
