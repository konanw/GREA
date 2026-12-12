"""Project registered iterator and disposal contracts for managed Player objects."""

from .layout import ClosedReference, Gap


def iterator_surface(registration, tid, selected):
    layout=registration.layout
    declared=registration.interfaces(tid)
    generic=next((i for i in declared if isinstance(i,ClosedReference) and i.arguments==("object",)
                  and layout.assembly[i.definition]=="mscorlib"
                  and layout.names[i.definition]==("System.Collections.Generic","IEnumerator`1")),None)
    nongeneric={layout.names[i]:i for i in declared if isinstance(i,int) and layout.assembly[i]=="mscorlib"}
    iterator=nongeneric.get(("System.Collections","IEnumerator"))
    disposable=nongeneric.get(("System","IDisposable"))
    if generic is None:
        if disposable is None: return (),{}
        if layout.types[tid]["flags"]&32: return (disposable,),{}
        mid=registration.interface_target(tid,disposable,0)
        if mid not in selected: return (),{}
        method=layout.methods[mid]
        if (method["declaringType"]!=tid or method["parameterCount"] or method["flags"]&16
                or registration.kind(method["returnTypeIndex"])!="void"):
            raise Gap("unsupported registered disposal implementation")
        if method["name"]=="Dispose" and method["flags"]&7==6:
            return (disposable,),{}
        if method["name"]=="System.IDisposable.Dispose":
            return (disposable,),{mid:("void global::System.IDisposable.Dispose()",False)}
        raise Gap("unproven disposal implementation name or visibility")
    if iterator is None or disposable is None: raise Gap("incomplete iterator interfaces")
    roles={}
    for interface,expected in (
        (iterator,{"MoveNext":("bool","public bool MoveNext()"),
                   "Reset":("void","public void Reset()"),
                   "get_Current":("object","object global::System.Collections.IEnumerator.Current")}),
        (generic,{"get_Current":("object","object global::System.Collections.Generic.IEnumerator<object>.Current")}),
        (disposable,{"Dispose":("void","public void Dispose()")}),
    ):
        definition=interface.definition if isinstance(interface,ClosedReference) else interface
        t=layout.types[definition]
        matched=set()
        for slot in layout.methods[t["methodStart"]:t["methodStart"]+t["methodCount"]]:
            name=slot["name"]
            if name not in expected: continue
            mid=registration.interface_target(tid,interface,slot["slot"])
            method=layout.methods[mid]
            original=method["name"].rsplit(".",1)[-1]
            slot_return=(registration.generic_type(slot["returnTypeIndex"],interface)
                         if isinstance(interface,ClosedReference) else registration.kind(slot["returnTypeIndex"]))
            if (original!=name or mid not in selected or mid in roles or method["declaringType"]!=tid
                    or slot_return!=expected[name][0] or registration.kind(method["returnTypeIndex"])!=slot_return
                    or slot["parameterCount"] or method["parameterCount"] or method["flags"]&16):
                raise Gap("iterator interface slot requires its original selected implementation")
            matched.add(name)
            roles[mid]=expected[name][1],name=="get_Current"
        if matched!=expected.keys(): raise Gap("missing registered iterator method")
    return (generic,),roles
