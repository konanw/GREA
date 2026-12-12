function scenario(Enum,color) {
    var values={FIRST:-1,SECOND:-1,EXPLICIT:7,NEXT:-1};
    var defined=Enum(values), initial=Enum.getList(values).map(function(x){return x.name+':'+x.value;});
    values.FINAL=-1;var updated=Enum.update(values),relisted=Enum.getList(values).map(function(x){return x.name+':'+x.value;});
    var rgba=color(),same=rgba.fromHEX('#10203040'),rgb=color().fromHEX('ff00fe'),short=color().fromHEX('0f');
    return [defined===values,updated===values,Enum.isEnum(values),values.FIRST,values.SECOND,values.EXPLICIT,values.NEXT,values.FINAL,
        values['0'],values['7'],initial,relisted,Object.keys(values),same===rgba,
        [rgba.r,rgba.g,rgba.b,rgba.a],[rgb.r,rgb.g,rgb.b,rgb.a],[short.r,short.g,short.b,short.a]];
}
