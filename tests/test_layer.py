"""A layer has the techniques of an adversary or of all abilities, for every user. The page saves it as a file."""
import json
from urllib.parse import unquote

import pytest

pytest.importorskip('app.objects.c_ability', reason='needs Caldera around the plugin')

from app.objects.c_ability import Ability  # noqa: E402
from app.objects.c_adversary import Adversary  # noqa: E402
from plugins.compass.tests.pages import PAGES, fill_page, needs_node  # noqa: E402

LAYER = '/api/v2/plugins/compass/layer'
TECHNIQUES = {'a1': 'T1', 'a2': 'T2'}


@pytest.fixture
async def core(core):
    """With two abilities and an adversary that uses the first one."""
    for ability_id, technique_id in TECHNIQUES.items():
        await core.services['data_svc'].store(Ability(ability_id=ability_id, name=ability_id, tactic='discovery', technique_id=technique_id))
    await core.services['data_svc'].store(Adversary(adversary_id='one', name='One', description='uses one', atomic_ordering=['a1']))
    return core


@pytest.mark.parametrize('team', ['red', 'blue'])
@pytest.mark.parametrize('request_body, name, techniques', [
    (dict(index='all'), 'All-Abilities', [*TECHNIQUES.values()]),
    (dict(index='adversary', adversary_id='one'), 'One', [TECHNIQUES['a1']]),
], ids=['all', 'adversary'])
async def test_layer_has_the_techniques(core, team, request_body, name, techniques):
    status, layer = await core.ask('POST', LAYER, team, json=request_body)
    assert status == 200, layer
    assert layer['name'] == name
    assert [(entry['techniqueID'], entry['tactic'], entry['score']) for entry in layer['techniques']] == [(technique, 'discovery', 1) for technique in techniques]


@pytest.mark.parametrize('content, reason', [
    *((content, 'JSON') for content in (b'', b'text', b'{', b'\xff', b'[' * 100000)),
    *((content, 'all') for content in (b'{}', b'[]', b'1', b'null', b'{"index": "abilities"}', b'{"index": ["all"]}', b'{"index": null}')),
    *((b'{"index": "adversary"%s}' % more, 'adversary') for more in (b'', b', "adversary_id": "nobody has this"', b', "adversary_id": ["one"]', b', "adversary_id": null')),
], ids=lambda value: str(value)[:60])
async def test_wrong_request_is_refused_with_a_reason(core, content, reason):
    status, answer = await core.ask('POST', LAYER, data=content)
    assert (status, list(answer)) == (400, ['error']), answer
    assert reason in answer['error']


@needs_node
@pytest.mark.parametrize('page', PAGES)
@pytest.mark.parametrize('adversary_id, request_body', [('', dict(index='all')), ('one', dict(index='adversary', adversary_id='one'))], ids=['all', 'adversary'])
async def test_page_saves_the_layer_of_what_is_chosen(core, page, adversary_id, request_body):
    _, layer = await core.ask('POST', LAYER, json=request_body)
    shown = fill_page(page, layer, [], button='generateLayer', chosen=dict(selectedAdversaryID=adversary_id))
    assert (shown['asked'], shown['sent']) == ([LAYER], [request_body])
    file, = shown['saved']
    assert json.loads(unquote(file['href'].partition(',')[2])) == layer and file['download'].endswith('.json')
