"""Source by-ref parameters are typed locations, never integer pointer values."""
from dataclasses import dataclass
from grea.recovery.code.wasm.wasm_state_methods import field_at


@dataclass(frozen=True)
class ParameterLocation:
    index: int
    descriptor: dict

    @property
    def write_key(self):
        # Scratch frame offsets are nonnegative. Share its path intersection logic.
        return -10000-self.index

    def access(self, offset, op, align, store, written):
        desc=field_at({0:self.descriptor},offset,op,align,store=store)
        if not store:self.require_written(written)
        if store:written.add(self.write_key)
        return {k:v for k,v in desc.items()if k!='byRef'}

    def require_written(self, written):
        if self.descriptor['byRef']=='out' and self.write_key not in written:
            raise ValueError('Object IR out parameter lacks definite write: '+self.descriptor['name'])


def bind(parameters, object_abi):
    result={}
    for index,p in enumerate(parameters):
        if not p.get('byRef'):continue
        if not object_abi or p['byRef']not in ('ref','out'):
            raise ValueError('Source by-ref parameter requires writable object ABI')
        if p.get('components') or p['storage']in ('struct','pointer','void'):
            raise ValueError('Source by-ref aggregate parameter requires exact value layout')
        result[index]=ParameterLocation(index,p)
    return result
