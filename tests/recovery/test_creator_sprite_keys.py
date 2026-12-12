from grea.recovery.assets.creator_sprite_keys import build_index


def test_redirected_sprite_keys_preserve_subasset_and_trim_variant():
    def frame(bundle, uuid, path, target=None):
        return dict(bundle=bundle, uuid=uuid, sourceId=bundle+':'+uuid, sourceType='cc.SpriteFrame',
                    logicalKey=[path], redirectTarget=target)
    a=frame('entry','id@sub','icons/coin/spriteFrame','shared:id@sub')
    b=frame('shared','id@sub','hud/coin')
    other=frame('entry','id@other','icons/other','shared:id@sub')
    cycle=frame('entry','cycle','icons/cycle','entry:cycle')
    sprite=dict(sourceId='shared:id@sub',identity='shared:id@sub',path='Assets/Coin.png')
    variants=[dict(sprite,identity=sprite['identity']+'@original',path='Assets/Untrimmed.png'),sprite]
    index=build_index([a,b,other,cycle],variants)
    assert [(r['bundle'],r['key'],r['resolvedId'],r['path']) for r in index['resolved']]==[
        ('entry','icons/coin','shared:id@sub','Assets/Coin.png'),('shared','hud/coin','shared:id@sub','Assets/Coin.png')]
    assert {r['reason'] for r in index['pending']}=={'redirect_cycle','redirect_identity_mismatch'}
    assert build_index([b],variants[:1])['pending'][0]['reason']=='canonical_sprite_absent'
    alias=frame('shared','other','hud/coin/spriteFrame')
    extra=dict(sourceId='shared:other',identity='shared:other',path='Assets/Other.png')
    assert build_index([b,alias],variants+[extra])['pending'][0]['reason']=='ambiguous_native_sprite'
