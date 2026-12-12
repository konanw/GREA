define("grea/creator38/renderer",function(require,module){
    module.exports=function(cc,submit){
        var proto=cc.UIRenderer.prototype,dirty=new Set();
        proto.getSharedMaterial=proto.getMaterial=function(i){return this._materials[i] || null;};
        proto.setSharedMaterial=proto.setMaterial=function(mat,i,force){
            if(this._materials[i]===mat && !force)return;
            this._materials[i]=mat;this._materialInstances[i]=null;
            if(this._onMaterialModified)this._onMaterialModified(i,mat);
            this.markForUpdateRenderData();
        };
        proto.getMaterialInstance=function(i){
            var mat=this.getSharedMaterial(i);if(!mat)return null;
            if(!this._materialInstances[i]){var inst=Object.create(mat);inst.parent=mat;inst.owner=this;this.setMaterialInstance(inst,i);}
            return this._materialInstances[i];
        };
        proto.setMaterialInstance=function(mat,i){
            i=i || 0;
            if(mat && !mat.parent)this.setSharedMaterial(mat,i,true);
            else if(this._materialInstances[i]!==mat){this._materialInstances[i]=mat;if(this._onMaterialModified)this._onMaterialModified(i,mat);}
        };
        proto.getRenderMaterial=function(i){return this._materialInstances[i] || this.getSharedMaterial(i);};
        proto.requestRenderData=function(){
            var data={data:[],vertexCount:0,indexCount:0,vertDirty:true,resize:function(v,i){
                this.vertexCount=v;this.indexCount=i;this.chunk={vb:new Float32Array(v*9),ib:new Uint16Array(i),vertexOffset:0};
                this.chunk.setIndexBuffer=function(indices){this.ib.set(indices);};
            }};
            Object.defineProperty(data,"dataLength",{get:function(){return this.data.length;},set:function(n){this.data.length=n;for(var i=0;i<n;i++)if(!this.data[i])this.data[i]={x:0,y:0,z:0,u:0,v:0};}});
            this._renderData=data;return data;
        };
        Object.defineProperty(proto,"renderData",{get:function(){return this._renderData;}});
        proto.destroyRenderData=function(){this._renderData=null;};
        proto.markForUpdateRenderData=proto._markForUpdateRenderData=function(enable){
            if(enable!==false){if(this._renderData)this._renderData.vertDirty=true;dirty.add(this);}
        };
        proto.updateRenderer=function(){
            if(this._assembler && this._assembler.updateRenderData)this._assembler.updateRenderData(this);
            this._renderFlag=this.enabledInHierarchy && !!this.getRenderMaterial(0);
        };
        proto.onEnable=function(){if(this._flushAssembler)this._flushAssembler();this.markForUpdateRenderData();};
        proto.onDisable=function(){dirty.delete(this);this._renderFlag=false;};
        proto.onDestroy=function(){dirty.delete(this);this.destroyRenderData();};
        var fmt={_bytes:36,_elements:[{name:"a_position",type:5126,num:3,offset:0},{name:"a_texCoord",type:5126,num:2,offset:12},
            {name:"a_color",type:5126,num:4,offset:20}]};
        var batcher={commitComp:function(c,data,frame,assembler){
            if(!data || !data.chunk)return;
            if(assembler && assembler.fillBuffers)assembler.fillBuffers(c,this);
            submit(c,c.getRenderMaterial(0),null,fmt,data.chunk.vb,data.chunk.ib,0,data.indexCount);
        }};
        proto._render=function(batch){batch.commitComp(this,this._renderData,null,this._assembler);};
        proto.fillBuffers=function(batch){if(this._renderFlag)this._render(batch);};
        return {initBase:function(c){c._materials=[];c._materialInstances=[];c._renderData=null;c._assembler=null;},
            validate:function(){var batch=dirty;dirty=new Set();batch.forEach(function(c){if(c.isValid && c.enabledInHierarchy)c.updateRenderer();});},
            draw:function(c){c.fillBuffers(batcher);}};
    };
});
require("grea/creator38/renderer");
