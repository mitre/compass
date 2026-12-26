"""A layer file makes an adversary, or it is refused with a reason that the page shows. Nothing else is an answer.

Run from the Caldera root: ``python -m pytest --asyncio-mode=auto plugins/compass/tests``.
"""
import json
from pathlib import Path
from unittest import mock

import aiohttp
import pytest
import yaml
from aiohttp import web

pytest.importorskip('app.service.rest_svc', reason='needs Caldera around the plugin')

from app.objects.c_ability import Ability  # noqa: E402
from app.service.app_svc import AppService  # noqa: E402
from app.service.data_svc import DataService  # noqa: E402
from app.service.file_svc import FileSvc  # noqa: E402
from app.service.rest_svc import RestService  # noqa: E402
from app.utility.base_service import BaseService  # noqa: E402
from app.utility.base_world import BaseWorld  # noqa: E402
from plugins.compass import hook  # noqa: E402
from plugins.compass.tests.pages import PAGES, fill_page, needs_node  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
UPLOAD = '/plugin/compass/adversary'
NAME = 'Zoé'
WITHOUT_TACTIC = dict(techniqueID='T3', score=1)
KNOWN, UNKNOWN = dict(techniqueID='T1', tactic='discovery', score=1), dict(techniqueID='T2', tactic='impact', score=1)

READABLE = ['utf-8', 'utf-8-sig', 'utf-16', 'utf-32']
NO_TEXT = {
    'latin-1': json.dumps(dict(name=NAME, techniques=[]), ensure_ascii=False).encode('latin-1'),
    'cut in a letter': '{"name": "é'.encode()[:-1],
    'program': b'\x7fELF\x02\x01\x01\xff',
}
NO_LAYER = {'nothing': b'', 'every byte': bytes(range(256)), 'words': b'hello', 'half': b'{"name":', 'deep': b'[' * 100000, 'list': b'[]', 'number': b'1', 'null': b'null',
            'no techniques': b'{}', 'techniques as text': b'{"techniques": "T1"}', 'list of texts': b'{"techniques": ["T1"]}'}
WRONG_VALUES = {'score': dict(KNOWN, score='high'), 'id': dict(KNOWN, techniqueID=[])}


def _layer(*techniques):
    return dict(name=NAME, description='a layer', techniques=techniques)


def _form(content):
    form = aiohttp.FormData()
    form.add_field('file', content, filename='layer.json')
    return form


@pytest.fixture
async def client(aiohttp_client, monkeypatch, tmp_path):
    """A user who is logged in, at a server with the real services and an ability for the technique T1."""
    monkeypatch.setattr(BaseService, '_services', dict(event_svc=mock.Mock(fire_event=mock.AsyncMock())))
    monkeypatch.setattr(BaseWorld, '_app_configuration', {})
    for name, file in dict(main='default', agents='agents', payloads='payloads').items():
        BaseWorld.apply_config(name, yaml.safe_load((ROOT / 'conf' / (file + '.yml')).read_text()))
    monkeypatch.chdir(tmp_path)
    Path('data/adversaries').mkdir(parents=True)
    app_svc = AppService(web.Application())
    app_svc.add_service('auth_svc', mock.Mock(check_permissions=mock.AsyncMock()))
    for service in (DataService, FileSvc, RestService):
        service()
    await app_svc.get_service('data_svc').store(Ability(ability_id='a1', name='a', tactic='discovery', technique_id='T1'))
    await hook.enable(app_svc.get_services())
    return await aiohttp_client(app_svc.application)


def _stored():
    return BaseService.get_service('data_svc').ram['adversaries'], list(Path('data/adversaries').iterdir())


async def _refusal(client, **request):
    """The reason of a refused request, which has changed nothing."""
    async with client.post(UPLOAD, **request) as answer:
        assert answer.status == 400, await answer.text()
        body = await answer.json()
    assert _stored() == ([], [])
    assert list(body) == ['error'] and body['error'].endswith('.')
    return body['error']


class TestLayerUpload:
    @pytest.mark.parametrize('encoding', READABLE)
    async def test_layer_makes_an_adversary(self, client, encoding):
        content = json.dumps(_layer(KNOWN, UNKNOWN), ensure_ascii=False).encode(encoding)
        async with client.post(UPLOAD, data=_form(content)) as answer:
            assert answer.status == 200, await answer.text()
            assert await answer.json() == dict(name=NAME, description='a layer', unmatched_techniques=[
                dict(technique_id=UNKNOWN['techniqueID'], tactic=UNKNOWN['tactic'])])
        [adversary], files = _stored()
        assert (adversary.name, len(files)) == (NAME, 1)

    @pytest.mark.parametrize('content', NO_TEXT.values(), ids=NO_TEXT)
    async def test_file_that_is_no_text(self, client, content):
        assert 'UTF-8' in await _refusal(client, data=_form(content))

    @pytest.mark.parametrize('content', NO_LAYER.values(), ids=NO_LAYER)
    async def test_text_that_is_no_layer(self, client, content):
        assert 'layer file' in await _refusal(client, data=_form(content))

    @pytest.mark.parametrize('technique', WRONG_VALUES.values(), ids=WRONG_VALUES)
    async def test_layer_with_wrong_values(self, client, technique):
        assert 'server log' in await _refusal(client, data=_form(json.dumps(_layer(technique)).encode()))

    @pytest.mark.parametrize('request_body', [
        {}, dict(json=_layer(KNOWN)), dict(data=b'x', headers={'Content-Type': 'multipart/form-data'}),
        dict(data=b'--x\r\n\r\n{', headers={'Content-Type': 'multipart/form-data; boundary=x'}),
    ], ids=['no body', 'no form', 'no boundary', 'half a form'])
    async def test_request_without_a_whole_form(self, client, request_body):
        assert 'form' in await _refusal(client, **request_body)

    async def test_unmatched_techniques_without_a_tactic(self, client):
        content = json.dumps(_layer(KNOWN, UNKNOWN, WITHOUT_TACTIC)).encode()
        async with client.post(UPLOAD, data=_form(content)) as answer:
            assert answer.status == 200, await answer.text()
            unmatched = (await answer.json())['unmatched_techniques']
        assert [item['technique_id'] for item in unmatched] == [WITHOUT_TACTIC['techniqueID'], UNKNOWN['techniqueID']]


@needs_node
@pytest.mark.parametrize('page', PAGES)
class TestPages:
    """The real answer of the server, put into the pages."""

    @staticmethod
    async def _upload(client, page):
        content = json.dumps(_layer(KNOWN, UNKNOWN, dict(UNKNOWN, techniqueID='T4', tactic='collection'))).encode()
        async with client.post(UPLOAD, data=_form(content)) as answer:
            return fill_page(page, await answer.json(), [adversary.display for adversary in _stored()[0]])

    async def test_techniques_without_an_ability_are_shown(self, client, page):
        [table] = (await self._upload(client, page))['tables']
        assert table[0] == ['Tactic', 'Technique ID']
        assert sorted(table[1:]) == [['collection', 'T4'], ['impact', 'T2']]

    async def test_all_that_is_repeated_has_a_value(self, client, page):
        """Finds the loops of the page itself. Each gets an entry, all that is shown of it has a value, and each row of a table fits its head.

        What runs only on a click or another event is not read.
        """
        shown = await self._upload(client, page)
        assert shown['loops']
        assert (shown['empty'], shown['missing']) == ([], [])
        assert [row for table in shown['tables'] for row in table if len(row) != len(table[0]) or row[0] == 'no row'] == []


def test_pages_are_found():
    assert len(PAGES) >= 2
