"""Recognize a balanced, bounded compiler scratch frame; never emulate memory."""


def strip_dispatch_register(code, register=3):
    """Binaryen passes an indirect call target through a global just before call_indirect:
    `value; global.set R; global.get R; call_indirect` or `i32.const K; global.set R; i32.const K;
    call_indirect`. Drop those transparent writes only when every use of R has one of these shapes."""
    uses=[i for i,r in enumerate(code) if r[0] in (0x23,0x24) and r[1]==register]
    if not uses:return code
    drop=set();i=0
    while i<len(code):
        r=code[i]
        if r==(0x24,register) and code[i+1:i+2]==[(0x23,register)] and i+2<len(code) and code[i+2][0]==0x11:drop.update((i,i+1));i+=2;continue
        if r==(0x24,register) and i>0 and code[i-1][0]==0x41 and code[i+1:i+2]==[code[i-1]] and i+2<len(code) and code[i+2][0]==0x11:drop.update((i-1,i));i+=1;continue
        i+=1
    if set(uses)-drop:return code
    return [r for i,r in enumerate(code) if i not in drop]


def extract(code):
    if not any(r[0] in (0x23,0x24) for r in code):return code,None
    spill_positions=set()
    for i in range(1,len(code)-2):
        if code[i:i+2]==[(0x24,3),(0x23,3)]and code[i-1]==(0x28,2,12)and code[i+2][0]==0x11:spill_positions.update((i,i+1))
    if all(r[0]not in (0x23,0x24)or i in spill_positions for i,r in enumerate(code)):return code,None
    if len(code)<10 or code[0][0]!=0x23 or code[1][0]!=0x41 or code[2]not in ((0x6b,),(0x6a,)):
        raise ValueError('Object IR scratch frame prologue is unproved')
    global_index,size=code[0][1],code[1][1] * (1 if code[2]==(0x6b,)else -1)
    if size<=0 or size>1024 or size%16:raise ValueError('Object IR scratch frame size is unproved')
    if code[3][0]==0x21 and code[4]==(0x20,code[3][1]) and code[5]==(0x24,global_index):start=6
    elif code[3][0]==0x22 and code[4]==(0x24,global_index):start=5
    else:raise ValueError('Object IR scratch frame assignment is unproved')
    local=code[3][1]
    restores=([(0x20,local),(0x41,size),(0x6a,),(0x24,global_index)],[(0x20,local),(0x41,-size),(0x6b,),(0x24,global_index)])
    # The stack pointer is restored with the exact same sequence wherever LLVM releases the
    # frame (after its last use on that path, possibly before computing the result). These
    # writes have no C# form; the frame local itself must never be rewritten (checked below).
    body=code[start:];middle=[];i=0;restored=0
    while i<len(body):
        if body[i:i+4]in restores:
            restored+=1;i+=4;continue
        middle.append(body[i]);i+=1
    if not restored or middle[-1:]!=[(0x0b,)]:raise ValueError('Object IR scratch frame restoration is unproved: '+('no restore'if not restored else'restore not at end'))
    middle=middle[:-1]
    allowed=set()
    for i in range(1,len(middle)-2):
        if middle[i:i+2]==[(0x24,3),(0x23,3)] and middle[i-1]==(0x28,2,12) and middle[i+2][0]==0x11 and global_index!=3:
            allowed.update((i,i+1))
    if any(r[0] in (0x23,0x24) and i not in allowed or r[0] in (0x21,0x22) and r[1]==local for i,r in enumerate(middle)):
        raise ValueError('Object IR scratch frame escapes balanced lifetime: '+('global access'if any(r[0] in (0x23,0x24) and i not in allowed for i,r in enumerate(middle))else'frame local rewritten'))
    return middle+[(0x0b,)],dict(local=local,size=size,globalIndex=global_index)
