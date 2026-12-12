// Creator 3 exposes the same primitive property markers under both names.
define("grea/creator38/value-exports",function(require,module) {
    module.exports=function(cc,registration) {
        function defineHidden(object,key,value,writable) {
            Object.defineProperty(object,key,{value:value,writable:!!writable,enumerable:false,configurable:true});
        }
        function enumList(values) {
            var list=values.__enums__ || [];
            list.length=0;
            for(var key in values) if(Number.isInteger(values[key])) list.push({name:key,value:values[key]});
            list.sort(function(a,b){return a.value-b.value;});
            values.__enums__=list;
            return list;
        }
        function Enum(values) {
            if('__enums__' in values) return values;
            defineHidden(values,'__enums__',null,true);
            return Enum.update(values);
        }
        Enum.update=function(values) {
            var last=-1,keys=Object.keys(values);
            for(var i=0;i<keys.length;i++) {
                var key=keys[i],value=values[key];
                if(value===-1) { value=++last; values[key]=value; }
                else if(typeof value==='number') last=value;
                else if(typeof value==='string' && Number.isInteger(parseFloat(key))) continue;
                var reverse=''+value;
                if(key!==reverse) defineHidden(values,reverse,key,false);
            }
            if(Array.isArray(values.__enums__)) enumList(values);
            return values;
        };
        Enum.isEnum=function(values){return values && values.hasOwnProperty('__enums__');};
        Enum.getList=function(values){return values.__enums__ || enumList(values);};
        cc.Enum=Enum;
        cc.Integer=registration.Integer;cc.CCInteger=registration.Integer;
        cc.Float=registration.Float;cc.CCFloat=registration.Float;
        cc.Boolean=registration.Boolean;cc.CCBoolean=registration.Boolean;
        cc.String=registration.String;cc.CCString=registration.String;
        cc.color=registration.color;
        cc._decorator.type=function(type){return cc._decorator.property({type:type});};
        cc.Color.prototype.fromHEX=function(hex) {
            if(hex.indexOf('#')===0) hex=hex.substring(1);
            this.r=parseInt(hex.substr(0,2),16)||0;
            this.g=parseInt(hex.substr(2,2),16)||0;
            this.b=parseInt(hex.substr(4,2),16)||0;
            var alpha=parseInt(hex.substr(6,2),16);
            this.a=Number.isNaN(alpha)?255:alpha;
            return this;
        };
    };
});
require("grea/creator38/value-exports");
