"""Resolve saved class RGCTX tables and method pointers from their reaching definitions."""

from .wasm_open_context import _definitions


def expand_instance_aliases(code, method_info, proof):
    head = [(0x20, method_info), (0x28, 2, 16), (0x28, 2, 96)]

    def expand(code, pointer):
        # Local webs use instruction identity. Each synthetic copy represents a different use.
        code = [tuple(list(r)) if r[0] in (0x20, 0x21, 0x22) else r for r in code]
        reaching = _definitions(code)
        saved = {}
        for i in range(len(code)-3):
            if code[i:i+3] != head or reaching(code[i]) != {-1}:
                continue
            at = i+3
            if pointer:
                if (at+2 >= len(code) or code[at][:2] != (0x28,2) or not 0 <= code[at][2] < 4096 or
                        code[at][2]%4 or code[at+1] != (0x28,2,4)):
                    continue
                at += 2
            if code[at][0]==0x21 and code[at][1]!=method_info:
                saved[at] = (i,code[at][1],tuple(code[i:at]))
        if not saved:
            return code
        local_ids = {local for _,local,_ in saved.values()}
        replacements = {}
        reads = []
        for j,row in enumerate(code):
            if row[0]!=0x20 or row[1] not in local_ids:
                continue
            origins = reaching(row)
            if not origins & saved.keys():
                continue
            if not origins <= saved.keys() or len({saved[k][2] for k in origins})!=1:
                raise ValueError("Instance RGCTX local has mixed reaching definitions")
            expression = saved[min(origins)][2]
            if pointer:
                if j<4 or tuple(code[j-4:j])!=expression[:-1]:
                    raise ValueError("Saved instance method pointer has a different MethodInfo")
                call = j+1
                if code[call:call+1] and code[call][0]==0x24:
                    if code[call+1:call+2]!=[(0x23,code[call][1])]:
                        raise ValueError("Saved instance method pointer escapes")
                    call += 2
                if call>=len(code) or code[call][0]!=0x11 or code[call][2]!=0:
                    raise ValueError("Saved instance method pointer escapes")
            replacements[j] = expression
            reads.append(dict(instruction=j,definitions=sorted(origins)))
        omitted = {j for at,(i,_,_) in saved.items() for j in range(i,at+1)}
        if {at for read in reads for at in read['definitions']}!=saved.keys():
            raise ValueError("Saved instance context has an unverified use or no consumer")
        proof.append(dict(kind="instance-context-pointer-local" if pointer else "instance-context-table-local",
                          definitions=[dict(instruction=at,local=row[1]) for at,row in saved.items()],reads=reads))
        return [r for i,row in enumerate(code) if i not in omitted for r in replacements.get(i,[row])]

    expanded = expand(expand(code,False),True)
    return [tuple(list(r)) if r[0] in (0x20,0x21,0x22) else r for r in expanded]
