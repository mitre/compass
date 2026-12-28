"""Creating an adversary from an uploaded Navigator layer.

Run from the caldera root, e.g. ``python -m pytest --asyncio-mode=auto plugins/compass/tests``.
"""
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import FormData, web
from aiohttp.test_utils import TestClient, TestServer

from app.utility.base_world import BaseWorld
from plugins.compass.app.compass_svc import CompassService

TEAM = (BaseWorld.Access.RED,)
ABILITIES = [SimpleNamespace(ability_id='ability-1', technique_id='T1033', tactic='discovery', access=TEAM)]


async def _locate(object_name, match=None):
    return [a for a in ABILITIES if all(getattr(a, k) == v for k, v in (match or {}).items())]


@pytest.fixture
def rest_svc():
    return MagicMock(Access=BaseWorld.Access, persist_adversary=AsyncMock(return_value=[dict(name='layer')]))


@pytest.fixture
async def compass_client(rest_svc):
    compass_svc = CompassService(dict(auth_svc=MagicMock(check_permissions=AsyncMock(return_value=None), get_permissions=AsyncMock(return_value=TEAM)),
                                      data_svc=MagicMock(locate=_locate), rest_svc=rest_svc))
    app = web.Application()
    app.router.add_route('POST', '/api/v2/plugins/compass/adversary', compass_svc.create_adversary_from_layer)
    async with TestClient(TestServer(app)) as client:
        yield client


async def _upload(client, techniques):
    form = FormData()
    form.add_field('file', json.dumps(dict(name='layer', description='test', techniques=techniques)),
                   filename='layer.json')
    return await client.post('/api/v2/plugins/compass/adversary', data=form)


class TestCreateAdversaryFromLayer:

    async def test_unmatched_techniques_with_tactics(self, compass_client):
        resp = await _upload(compass_client, [dict(techniqueID='T1033', tactic='discovery', score=1),
                                              dict(techniqueID='T9002', tactic='impact', score=1),
                                              dict(techniqueID='T9001', tactic='collection', score=1)])
        assert resp.status == 200
        assert (await resp.json())['unmatched_techniques'] == [dict(technique_id='T9001', tactic='collection'),
                                                               dict(technique_id='T9002', tactic='impact')]

    async def test_unmatched_techniques_without_tactics(self, compass_client, rest_svc):
        """Group layers from attack.mitre.org list techniques with no tactic."""
        resp = await _upload(compass_client, [dict(techniqueID='T1033', score=1),
                                              dict(techniqueID='T9002', score=1),
                                              dict(techniqueID='T9001', score=1)])
        assert resp.status == 200
        assert (await resp.json())['unmatched_techniques'] == [dict(technique_id='T9001', tactic=None),
                                                               dict(technique_id='T9002', tactic=None)]
        assert rest_svc.persist_adversary.await_args.args[1]['atomic_ordering'] == [dict(id='ability-1')]

    async def test_unmatched_techniques_with_and_without_tactics(self, compass_client):
        resp = await _upload(compass_client, [dict(techniqueID='T9002', tactic='impact', score=1),
                                              dict(techniqueID='T9001', score=1)])
        assert resp.status == 200
        assert (await resp.json())['unmatched_techniques'] == [dict(technique_id='T9001', tactic=None),
                                                               dict(technique_id='T9002', tactic='impact')]
