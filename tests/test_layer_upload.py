"""A layer file makes an adversary, or it is refused with a reason that the page shows. Nothing else is an answer.

Run from the Caldera root: ``python -m pytest --asyncio-mode=auto plugins/compass/tests``.
"""
import json
from pathlib import Path

import aiohttp
import pytest

pytest.importorskip('app.service.rest_svc', reason='needs Caldera around the plugin')

from app.objects.c_ability import Ability  # noqa: E402
from plugins.compass.tests.pages import PAGES, fill_page, needs_node  # noqa: E402

UPLOAD = '/api/v2/plugins/compass/adversary'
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
async def core(core):
    """With an ability for the technique T1."""
    await core.services['data_svc'].store(Ability(ability_id='a1', name='a', tactic='discovery', technique_id='T1'))
    return core


def _stored(core):
    return core.services['data_svc'].ram['adversaries'], list(Path('data/adversaries').iterdir())


async def _refusal(core, **request):
    """The reason of a refused request, which has changed nothing."""
    status, body = await core.ask('POST', UPLOAD, **request)
    assert status == 400, body
    assert _stored(core) == ([], [])
    assert list(body) == ['error'] and body['error'].endswith('.')
    return body['error']


class TestLayerUpload:
    @pytest.mark.parametrize('encoding', READABLE)
    async def test_layer_makes_an_adversary(self, core, encoding):
        content = json.dumps(_layer(KNOWN, UNKNOWN), ensure_ascii=False).encode(encoding)
        assert await core.ask('POST', UPLOAD, data=_form(content)) == (200, dict(name=NAME, description='a layer', unmatched_techniques=[
            dict(technique_id=UNKNOWN['techniqueID'], tactic=UNKNOWN['tactic'])]))
        [adversary], files = _stored(core)
        assert (adversary.name, adversary.access, len(files)) == (NAME, adversary.Access.RED, 1)

    @pytest.mark.parametrize('content', NO_TEXT.values(), ids=NO_TEXT)
    async def test_file_that_is_no_text(self, core, content):
        assert 'UTF-8' in await _refusal(core, data=_form(content))

    @pytest.mark.parametrize('content', NO_LAYER.values(), ids=NO_LAYER)
    async def test_text_that_is_no_layer(self, core, content):
        assert 'layer file' in await _refusal(core, data=_form(content))

    @pytest.mark.parametrize('technique', WRONG_VALUES.values(), ids=WRONG_VALUES)
    async def test_layer_with_wrong_values(self, core, technique):
        assert 'server log' in await _refusal(core, data=_form(json.dumps(_layer(technique)).encode()))

    @pytest.mark.parametrize('request_body', [
        {}, dict(json=_layer(KNOWN)), dict(data=b'x', headers={'Content-Type': 'multipart/form-data'}),
        dict(data=b'--x\r\n\r\n{', headers={'Content-Type': 'multipart/form-data; boundary=x'}),
    ], ids=['no body', 'no form', 'no boundary', 'half a form'])
    async def test_request_without_a_whole_form(self, core, request_body):
        assert 'form' in await _refusal(core, **request_body)

    async def test_unmatched_techniques_without_a_tactic(self, core):
        content = json.dumps(_layer(KNOWN, UNKNOWN, WITHOUT_TACTIC)).encode()
        status, answer = await core.ask('POST', UPLOAD, data=_form(content))
        assert status == 200, answer
        assert [item['technique_id'] for item in answer['unmatched_techniques']] == [WITHOUT_TACTIC['techniqueID'], UNKNOWN['techniqueID']]

    async def test_unmatched_techniques_have_one_order(self, core):
        """By tactic, then by technique, also when a layer leaves one of them out."""
        techniques = [{**names, 'score': 1} for names in (
            dict(techniqueID='T9', tactic='impact'), dict(techniqueID='T5', tactic='impact'), dict(tactic='impact'), dict(techniqueID='T7'),
            dict(techniqueID='T6', tactic=None), dict(techniqueID='T8', tactic='collection'))]
        for order in (techniques, techniques[::-1]):
            status, answer = await core.ask('POST', UPLOAD, data=_form(json.dumps(_layer(*order)).encode()))
            assert status == 200, answer
            assert [(item['tactic'], item['technique_id']) for item in answer['unmatched_techniques']] == [
                (None, 'T6'), (None, 'T7'), ('collection', 'T8'), ('impact', None), ('impact', 'T5'), ('impact', 'T9')]


@needs_node
@pytest.mark.parametrize('page', PAGES)
class TestPages:
    """The real answer of the server, put into the pages."""

    @staticmethod
    async def _upload(core, page):
        content = json.dumps(_layer(KNOWN, UNKNOWN, dict(UNKNOWN, techniqueID='T4', tactic='collection'))).encode()
        _, answer = await core.ask('POST', UPLOAD, data=_form(content))
        shown = fill_page(page, answer, [adversary.display for adversary in _stored(core)[0]])
        assert (shown['asked'], shown['told']) == ([UPLOAD], [])
        return shown

    async def test_techniques_without_an_ability_are_shown(self, core, page):
        [table] = (await self._upload(core, page))['tables']
        assert table[0] == ['Tactic', 'Technique ID']
        assert sorted(table[1:]) == [['collection', 'T4'], ['impact', 'T2']]

    async def test_all_that_is_repeated_has_a_value(self, core, page):
        """Finds the loops of the page itself. Each gets an entry, all that is shown of it has a value, and each row of a table fits its head.

        What runs only on a click or another event is not read.
        """
        shown = await self._upload(core, page)
        assert shown['loops']
        assert (shown['empty'], shown['missing']) == ([], [])
        assert [row for table in shown['tables'] for row in table if len(row) != len(table[0]) or row[0] == 'no row'] == []


def test_pages_are_found():
    assert len(PAGES) >= 1
