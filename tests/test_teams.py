"""The layer of an adversary is for the team that may see the adversary, and an adversary made from a layer belongs to the team of the caller.

Run from the Caldera root: ``python -m pytest --asyncio-mode=auto plugins/compass/tests``.
"""
import json

import aiohttp
import pytest

pytest.importorskip('app.objects.c_ability', reason='needs Caldera around the plugin')

from app.objects.c_ability import Ability  # noqa: E402
from app.objects.c_adversary import Adversary  # noqa: E402
from app.utility.base_world import BaseWorld  # noqa: E402
from plugins.compass.tests.core import TEAMS  # noqa: E402

LAYER, UPLOAD = '/api/v2/plugins/compass/layer', '/api/v2/plugins/compass/adversary'
Access = BaseWorld.Access


@pytest.fixture
async def core(core):
    """With an ability and an adversary for each access. Each adversary uses all abilities, and all abilities have one technique in common."""
    for access in Access:
        for ability_id, technique_id in ((access.name, access.name), (f'{access.name}-same', 'same')):
            await _store(core, Ability(ability_id=ability_id, name=ability_id, tactic='discovery', technique_id=technique_id), access)
        await _store(core, Adversary(adversary_id=access.name, name=access.name, description='', atomic_ordering=[each.name for each in Access]), access)
    return core


async def _store(core, stored, access):
    stored.access = access
    await core.services['data_svc'].store(stored)


def _may_see(team):
    return [access.name for access in Access if access in (Access.APP, Access[team.upper()])]


async def _upload(core, team, *techniques):
    form = aiohttp.FormData()
    form.add_field('file', json.dumps(dict(name='mine', description='', techniques=techniques)), filename='layer.json')
    status, answer = await core.ask('POST', UPLOAD, team, data=form)
    assert status == 200, answer
    [adversary] = await core.services['data_svc'].locate('adversaries', dict(name='mine'))
    return adversary, [technique['technique_id'] for technique in answer['unmatched_techniques']]


@pytest.mark.parametrize('team', TEAMS)
async def test_layer_of_all_abilities(core, team):
    """The techniques of the whole server, for both teams, and nothing else of an ability."""
    status, layer = await core.ask('POST', LAYER, team, json=dict(index='all'))
    assert status == 200
    assert {technique['techniqueID'] for technique in layer['techniques']} == {*(access.name for access in Access), 'same'}
    assert not any(f'{access.name}-same' in json.dumps(layer) for access in Access)


@pytest.mark.parametrize('team', TEAMS)
async def test_layer_of_an_adversary(core, team):
    """One of the other team gets the answer for an adversary that does not exist."""
    unknown = await core.ask('POST', LAYER, team, json=dict(index='adversary', adversary_id='unknown'))
    assert unknown[0] == 400
    for access in Access:
        for more in ({}, dict(access=access.value)):
            status, layer = await core.ask('POST', LAYER, team, json=dict(index='adversary', adversary_id=access.name, **more))
            if access.name in _may_see(team):
                assert (status, [technique['techniqueID'] for technique in layer['techniques']]) == (200, _may_see(team))
            else:
                assert (status, layer) == unknown


@pytest.mark.parametrize('tactic', [{}, dict(tactic='discovery')], ids=['any tactic', 'tactic'])
@pytest.mark.parametrize('team', TEAMS)
async def test_adversary_from_a_layer(core, team, tactic):
    """It belongs to the team, which finds it in its list and can use each ability in it."""
    adversary, unmatched = await _upload(core, team, *(dict(techniqueID=technique, score=1, **tactic) for technique in [*(each.name for each in Access), 'same']))
    assert adversary.access == Access[team.upper()]
    assert sorted(adversary.atomic_ordering) == sorted([*_may_see(team), *(f'{name}-same' for name in _may_see(team))])
    assert sorted(unmatched) == sorted(access.name for access in Access if access.name not in _may_see(team))
    for asking in TEAMS:
        _, listed = await core.ask('GET', '/api/v2/adversaries', asking)
        assert (adversary.adversary_id in [each['adversary_id'] for each in listed]) == (asking == team)


@pytest.mark.parametrize('team', [None, 'nobody'], ids=['no login', 'wrong key'])
async def test_nothing_without_a_login(core, team):
    before = len(core.services['data_svc'].ram['adversaries'])
    posts = [path for method, path in core.routes() if method == 'POST']
    assert len(posts) >= 2
    for path in posts:
        status, _ = await core.ask('POST', path, team, json=dict(index='all'))
        assert status == 401, path
    assert len(core.services['data_svc'].ram['adversaries']) == before
