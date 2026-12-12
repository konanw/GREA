define("grea/creator24/renderer",function(require,module){
    module.exports=function(cc,submit){
        var flow=cc.RenderFlow, proto=cc.RenderComponent.prototype, pending=[], current=null;
        Object.assign(flow,{FLAG_DONOTHING:1,FLAG_BREAK_FLOW:2,FLAG_LOCAL_TRANSFORM:4,FLAG_WORLD_TRANSFORM:8,
            FLAG_TRANSFORM:12,FLAG_UPDATE_RENDER_DATA:16,FLAG_OPACITY:32,FLAG_COLOR:64,FLAG_OPACITY_COLOR:96,
            FLAG_RENDER:128,FLAG_CHILDREN:256,FLAG_POST_RENDER:512,FLAG_FINAL:1024});
        flow.registerValidate=function(c){if(!c._inValidateList){c._inValidateList=true;pending.push(c);}};
        flow.validateRenderers=function(){
            var batch=pending;pending=[];
            batch.forEach(function(c){try{if(c.isValid){if(c.enabledInHierarchy)c._validateRender();else c.disableRender();}}
                finally{c._inValidateList=false;}});
        };
        function Format(attrs){
            this._elements=[];var bytes=0;
            for(var i=0;i<attrs.length;i++){
                var at=attrs[i],size=at.type===5126 || at.type===5125 || at.type===5124 ? 4 : at.type===5122 || at.type===5123 ? 2 : 1;
                this._elements.push(Object.assign({},at,{offset:bytes}));bytes+=at.num*size;
            }
            this._bytes=bytes;
        }
        Format.prototype.getBytes=function(){return this._bytes;};
        function VertexBuffer(device,format,usage,data){this._format=format;this._usage=usage;this.update(0,data);}
        VertexBuffer.prototype.update=function(offset,data){
            var view=new Uint8Array(data.buffer || data,data.byteOffset || 0,data.byteLength);
            if(!this.bytes || this.bytes.length<offset+view.length){
                var larger=new Uint8Array(offset+view.length);if(this.bytes)larger.set(this.bytes);this.bytes=larger;
            }
            this.bytes.set(view,offset);
        };
        function InputAssembler(vertex,index){this._vertexBuffer=vertex;this._indexBuffer=index;this._start=0;this._count=-1;this._primitiveType=4;}
        InputAssembler.prototype.setVertexBuffer=function(stream,buffer){if(stream!==0)throw Error("Multiple vertex streams require a matching input layout");this._vertexBuffer=buffer;};
        var gfx=cc.gfx || {};
        Object.assign(gfx,{VertexFormat:Format,VertexBuffer:VertexBuffer,PT_TRIANGLES:4,
            ATTR_POSITION:"a_position",ATTR_UV0:"a_uv0",ATTR_COLOR:"a_color",
            ATTR_TYPE_FLOAT32:5126,ATTR_TYPE_UINT8:5121,USAGE_DYNAMIC:35048});
        cc.gfx=gfx;
        var defaultFmt=new Format([{name:"a_position",type:5126,num:2},{name:"a_uv0",type:5126,num:2},{name:"a_color",type:5121,num:4,normalize:true}]);
        function Buffer(fmt){this.format=fmt;this.reset();}
        Buffer.prototype.reset=function(){this.byteOffset=0;this.indiceOffset=0;this.vertexOffset=0;};
        Buffer.prototype.request=function(v,i){
            var start={byteOffset:this.byteOffset,indiceOffset:this.indiceOffset,vertexOffset:this.vertexOffset};
            this.byteOffset+=v*this.format._bytes;this.indiceOffset+=i;this.vertexOffset+=v;
            if(!this._vData || this._vData.byteLength<this.byteOffset){var old=this._vData;this._vData=new Float32Array(Math.ceil(this.byteOffset/4));if(old)this._vData.set(old);}
            if(!this._iData || this._iData.length<this.indiceOffset){var prev=this._iData;this._iData=new Uint16Array(this.indiceOffset);if(prev)this._iData.set(prev);}
            return start;
        };
        var stock=new Buffer(defaultFmt), buffers=[stock], uniforms=null;
        var renderer=cc.renderer || {}, batcher=renderer._handle || {};
        renderer._handle=batcher;renderer.InputAssembler=InputAssembler;cc.renderer=renderer;
        Object.assign(batcher,{_meshBuffer:stock, worldMatDirty:1,parentOpacity:1,
            getBuffer:function(type,fmt){if(!fmt)return stock;for(var i=0;i<buffers.length;i++)if(buffers[i].format===fmt)return buffers[i];
                var b=new Buffer(fmt);buffers.push(b);return b;},
            setLocalBindings:function(value){uniforms=value;},clearLocalBindings:function(){uniforms=null;},
            _flushIA:function(ia){if(!current || !ia._vertexBuffer)return;
                if(ia._primitiveType!==4)throw Error("Custom renderer requires triangle primitives");
                var b=ia._vertexBuffer;
                submit(current,this.material,uniforms,b._format,b.bytes,ia._indexBuffer && ia._indexBuffer.bytes,
                    ia._start || 0,ia._count<0 ? b.bytes.length/b._format._bytes : ia._count);},
            _flush:function(){for(var i=0;i<buffers.length;i++){
                var b=buffers[i];if(b.indiceOffset>0 && current)submit(current,this.material,uniforms,b.format,b._vData,b._iData,0,b.indiceOffset);
                b.reset();}},
            terminate:function(){this._flush();uniforms=null;}
        });
        flow.getBachther=function(){return batcher;};
        var base=cc.Assembler, simple=cc.Assembler2D;
        base.prototype.init=function(comp){this._renderComp=comp;};
        base.prototype.getVfmt=function(){return defaultFmt;};
        base.init=function(c){
            var type=c.constructor,choice;
            while(type && !(choice=type.__assembler__))type=type.$super;
            if(!choice)return;
            var ctor=choice.getConstructor ? choice.getConstructor(c) : choice;
            if(ctor && (!c._assembler || c._assembler.constructor!==ctor)){var a=new ctor();a.init(c);c._assembler=a;}
        };
        Object.setPrototypeOf(simple.prototype,base.prototype);
        Object.setPrototypeOf(simple,base);
        function Data(){this.clear();}
        Data.prototype.init=function(assembler){this._assembler=assembler;};
        Data.prototype.clear=function(){this.vDatas=[];this.iDatas=[];this.uintVDatas=[];};
        Data.prototype.createData=function(i,v,indices){this.vDatas[i]=v;this.uintVDatas[i]=new Uint32Array(v.buffer,v.byteOffset,v.length);this.iDatas[i]=indices;};
        Data.prototype.createFlexData=function(i,vertices,indices,format){
            var stride=format.getBytes();
            if(!Number.isInteger(vertices)||vertices<0||vertices>65536||!Number.isInteger(indices)||indices<0||
               !Number.isInteger(stride)||stride<=0||stride%4) throw Error("Invalid flexible mesh dimensions");
            this.createData(i,new Float32Array(vertices*stride/4),new Uint16Array(indices));
        };
        cc.RenderData=Data;
        Data.prototype.createQuadData=function(i,floats,count){var ix=new Uint16Array(count);
            for(var k=0,j=0;k<count;k+=6,j+=4)ix.set([j,j+1,j+2,j+1,j+3,j+2],k);
            this.createData(i,new Float32Array(floats),ix);};
        Object.assign(simple.prototype,{verticesCount:4,indicesCount:6,floatsPerVert:5,uvOffset:2,colorOffset:4,
            initData:function(){this._renderData.createQuadData(0,this.verticesCount*this.floatsPerVert,this.indicesCount);},
            initLocal:function(){this._local=[0,0,0,0];},getBuffer:function(){return stock;},
            updateColor:function(c,color){var v=this._renderData.uintVDatas[0];if(!v)return;
                var packed=color==null ? c.node.color._val : color;
                for(var i=this.colorOffset;i<v.length;i+=this.floatsPerVert)v[i]=packed;},
            updateWorldVerts:function(c){var m=c.node._worldMatrix.m,l=this._local,v=this._renderData.vDatas[0];
                for(var i=0;i<4;i++){var x=l[i%2?2:0],y=l[i<2?1:3],j=i*this.floatsPerVert;v[j]=x*m[0]+y*m[4]+m[12];v[j+1]=x*m[1]+y*m[5]+m[13];}},
            fillBuffers:function(c,renderer){if(renderer.worldMatDirty)this.updateWorldVerts(c);var b=this.getBuffer(renderer),o=b.request(this.verticesCount,this.indicesCount),
                v=this._renderData.vDatas[0],indices=this._renderData.iDatas[0];b._vData.set(v,o.byteOffset/4);
                for(var i=0;i<this.indicesCount;i++)b._iData[o.indiceOffset+i]=o.vertexOffset+indices[i];}
        });
        var variant=cc.MaterialVariant, materialId=0;
        Object.setPrototypeOf(variant.prototype,cc.Material.prototype);
        Object.setPrototypeOf(variant,cc.Material);
        function initMaterial(m){m._defines={};m._props={};m._id=++materialId;}
        function initVariant(m,original){
            if(!original)throw Error("MaterialVariant requires a source material");
            initMaterial(m);m._original=original._original || original;m._material=m._original;
            m._defines=Object.assign({},original._defines || {});m._props=Object.assign({},original._props || {});
            m._effect=m._original._effect;m.effectAsset=m._effectAsset=m._original._effectAsset;m.__sourceShader=m._original.__sourceShader;
            m.techniqueIndex=m._original.techniqueIndex;
            m._name=m._original._name;
        }
        Object.defineProperty(variant.prototype,"owner",{get:function(){return this._owner;}});
        Object.defineProperty(variant.prototype,"material",{get:function(){return this._material;}});
        cc.Material.create=function(effect,technique){
            if(!effect)return null;var m=new cc.Material();m.effectAsset=m._effectAsset=effect;m._effect={_asset:effect};
            m.techniqueIndex=technique || 0;
            if(effect.__techniqueShaders)m.__sourceShader=effect.__techniqueShaders[m.techniqueIndex];
            return m;
        };
        variant.create=function(mat,owner){
            if(!mat)return null;if(mat._owner===owner && mat._original)return mat;
            var copy=new variant(mat);copy._owner=owner;return copy;
        };
        var props=cc.Material.prototype;
        props.getHash=function(){return this._manualHash || this._id || 0;};
        props.getDefine=function(k){return (this._defines || {})[k];};
        props.define=function(k,v){(this._defines || (this._defines={}))[k]=v;};
        props.getProperty=function(k){return (this._props || {})[k];};
        props.setProperty=function(k,v){(this._props || (this._props={}))[k]=v;this.__propRevision=(this.__propRevision || 0)+1;};
        var builtin={};
        cc.Material.getBuiltinMaterial=function(name){if(!builtin[name]){var m=new cc.Material();m._name=name;m._effect={};builtin[name]=m;}return builtin[name];};
        Object.assign(proto,{
            __preload:function(){this._resetAssembler();this._activateMaterial();},
            _resetAssembler:function(){base.init(this);this._updateColor();this.setVertsDirty();},
            _updateColor:function(){if(this._assembler && this._assembler.updateColor)this._assembler.updateColor(this,null);},
            _getDefaultMaterial:function(){return cc.Material.getBuiltinMaterial("2d-sprite");},
            _activateMaterial:function(){var a=this._materials;if(!a[0])a[0]=this._getDefaultMaterial();this.getMaterials();this._updateMaterial();},
            _updateMaterial:function(){},_validateRender:function(){},
            getMaterial:function(index){var a=this._materials;if(!a || !a[index])return null;var m=variant.create(a[index],this);if(m!==a[index])this.setMaterial(index,m);return m;},
            getMaterials:function(){var a=this._materials;for(var i=0;i<a.length;i++)a[i]=variant.create(a[i],this);return a;},
            setMaterial:function(i,m){var a=this._materials;if(a[i]!==m)a[i]=m=variant.create(m,this);this._updateMaterial();this.markForRender(true);return m;},
            markForValidate:function(){flow.registerValidate(this);},
            markForRender:function(enable){if(!this.node)return;var flag=flow.FLAG_RENDER|flow.FLAG_UPDATE_RENDER_DATA;
                this.node._renderFlag=enable ? this.node._renderFlag|flag : this.node._renderFlag&~flag;if(enable)this.markForValidate();},
            setVertsDirty:function(){this._vertsDirty=true;this.markForRender(true);},
            disableRender:function(){this.markForRender(false);},
            onEnable:function(){var n=this.node;if(n._renderComponent && n._renderComponent!==this)n._renderComponent.enabled=false;
                n._renderComponent=this;n._renderFlag|=flow.FLAG_OPACITY_COLOR;this.setVertsDirty();this._updateColor();},
            onDisable:function(){if(this.node && this.node._renderComponent===this)this.node._renderComponent=null;this.disableRender();},
            onDestroy:function(){this._assembler=null;this._materials=[];this.disableRender();}
        });
        Object.defineProperty(proto,"materials",{configurable:true,get:function(){return this._materials;},set:function(v){this._materials=v;this._activateMaterial();}});
        return {initMaterial:initMaterial,initVariant:initVariant,initBase:function(c){c._vertsDirty=true;c._assembler=null;c._materials=[];},
            initAssembler:function(a){a._renderData=new Data();a.initData();a.initLocal();},validate:flow.validateRenderers,
            draw:function(c){var n=c.node,a=c._assembler;if(!a || !(n._renderFlag&flow.FLAG_RENDER))return;
                current=c;batcher.material=c.getMaterial(0);batcher.node=n;
                try{if(n._renderFlag&flow.FLAG_UPDATE_RENDER_DATA){if(a.updateRenderData)a.updateRenderData(c);n._renderFlag&=~flow.FLAG_UPDATE_RENDER_DATA;}
                    if(a.fillBuffers)a.fillBuffers(c,batcher);
                    if((n._renderFlag&flow.FLAG_POST_RENDER) && a.postFillBuffers)a.postFillBuffers(c,batcher);
                    batcher.terminate();
                }finally{current=null;uniforms=null;}}
        };
    };
});
require("grea/creator24/renderer");
