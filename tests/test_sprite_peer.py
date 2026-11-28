import json
import pytest
from brood.sprites_adapter import SpritePeer


def test_sprite_peer_sends_only_summary_from_origin_sprite():
    summary={'id':'parent-a','name':'Ada','generation':0,'tool_names':['read_file'],'lesson_count':2}
    class CLI:
        def exec(self,name,argv,*,stdin,**kwargs):
            assert name=='brood-parent-a'
            assert json.loads(stdin)=={'url':'https://partner.sprites.app/courtship','summary':summary}
            return json.dumps({'accept':True,'summary':summary})
    peer=SpritePeer(CLI(),'brood-parent-a','https://partner.sprites.app')
    assert peer.courtship(summary)['accept'] is True
    with pytest.raises(ValueError):peer.courtship({**summary,'files':{'secret':'no'}})
    with pytest.raises(ValueError):peer.task('not-a-visitor-capability')
