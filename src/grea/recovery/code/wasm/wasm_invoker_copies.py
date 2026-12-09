"""Bounded symbolic byte provenance for an invoker-local value copy.

Only typed loads, disjoint frame writes and lossless byte packing are accepted.
No source instruction is executed. The consumer must prove that every copied
byte belongs to the entire original by-value parameter, not a ref/out target."""
def copy_tail(code,pos,env,lead,data,frame):
    env=dict(env);stack=[];writes={};copied=[]
    if frame:
        if frame['local']in env:return None
        env[frame['local']]=('frame',0)
    def address(v):
        if v[0]=='param':return ('param',v[1],0)
        if v[0]in ('frame','arg-address'):return v
        raise ValueError('unknown address')
    def plus(v,n):
        if v[0]=='param':return ('arg-address',v[1],n)
        if v[0]=='arg-address':return (v[0],v[1],v[2]+n)
        if v[0]=='frame':return ('frame',v[1]+n)
        raise ValueError('unknown address addition')
    try:
        for j in range(pos,len(code)):
            r=code[j];op=r[0]
            if op==0x20:stack.append(env[r[1]])
            elif op in (0x21,0x22):
                value=stack.pop()
                if frame and r[1]==frame['local']:return None
                env[r[1]]=value
                if op==0x22:stack.append(value)
            elif op in (0x41,0x42):stack.append(('constant',r[1]))
            elif op==0x6a:
                b=stack.pop();a=stack.pop()
                if b[0]!='constant':return None
                stack.append(plus(a,b[1]))
            elif op in (0x28,0x29,0x2a,0x2b):
                v=stack.pop();width=8 if op in (0x29,0x2b)else 4
                if r[1]not in (2,3)or r[1]> (3 if width==8 else 2):return None
                if v==('data',)and op==0x28 and r[1]==2 and r[2]in (0,4):stack.append(('function'if r[2]==0 else'method',))
                else:
                    a=address(v)
                    if a[0]not in ('param','arg-address'):return None
                    at=a[2]+r[2]
                    if at<0 or at+width>128:return None
                    stack.append(('bits',tuple(('source',a[1],at+n)for n in range(width))))
            elif op==0xad:
                v=stack.pop()
                if v[0]!='bits'or len(v[1])!=4:return None
                stack.append(('bits',v[1]+(0,)*4))
            elif op==0x86:
                count=stack.pop();v=stack.pop()
                if count!=('constant',32)or v[0]!='bits'or len(v[1])!=8:return None
                stack.append(('bits',(0,)*4+v[1][:4]))
            elif op==0x84:
                b=stack.pop();a=stack.pop()
                if a[0]!=b[0]or a[0]!='bits'or len(a[1])!=len(b[1]):return None
                merged=[]
                for x,y in zip(a[1],b[1]):
                    if x!=0 and y!=0:return None
                    merged.append(x or y)
                stack.append(('bits',tuple(merged)))
            elif op in (0x36,0x37,0x38,0x39):
                value=stack.pop();a=stack.pop();width=8 if op in (0x37,0x39)else 4
                if not frame or a[0]!='frame'or value[0]!='bits'or len(value[1])!=width or r[1]not in (2,3)or r[1]>(3 if width==8 else 2):return None
                at=a[1]+r[2]
                if at<0 or at+width>frame['size']or any(at+n in writes for n in range(width)):return None
                for n,v in enumerate(value[1]):writes[at+n]=v
            elif op==0x11:
                if r[2]!=0 or code[j+1:]not in ([(0x0b,)],[(0x0f,),(0x0b,)]):return None
                if len(stack)!=len(lead)+2 or stack[-2:]!=[('method',),('function',)]:return None
                used=set()
                for index,(v,parameter)in enumerate(zip(stack[:-2],lead)):
                    if v==('param',parameter):continue
                    if not frame or v[0]!='frame':return None
                    at=v[1];size=0
                    while at+size in writes and writes[at+size]==('source',parameter,size):size+=1
                    if not size:return None
                    if used&set(range(at,at+size)):return None
                    used.update(range(at,at+size));copied.append(dict(leadIndex=index,sourceParameter=parameter,bytes=size))
                if used!=set(writes):return None
                return dict(typeIndex=r[1],copies=copied)
            else:return None
    except (KeyError,IndexError,ValueError):return None
    return None
