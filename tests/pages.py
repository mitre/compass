"""The pages of the plugin without a browser: node runs the script of a page and fills in its template."""
import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import jinja2
import pytest

PLUGIN = Path(__file__).resolve().parents[1]
PAGES = [str(file.relative_to(PLUGIN)) for part in ('gui', 'templates') for file in sorted((PLUGIN / part).rglob('*')) if file.suffix in ('.vue', '.html')]
PUG = re.compile(r'<template lang="pug">\n(.*)\n</template>', re.DOTALL)
PUG_LINE = re.compile(r'( *)(?:\|(?P<text>.*)|(?P<tag>\w[\w-]*)?(?:[#.][\w-]+)*(?:\((?P<attributes>(?:[^()"]|"[^"]*")*)\))?(?: (?P<words>.*))?)')
ATTRIBUTE = re.compile(r'([:@\w.-]+)(?:="([^"]*)")?')
# What v- (Vue) and x- (Alpine) stand for: ":" has a value, "@" runs later and is not read here, "." has neither. All others have a value.
SHORT = {'for': 'loop', 'if': 'if', 'text': 'text', 'data': 'names', 'on:': '@', 'init': '@', 'effect': '@', 'ref': '.', 'slot': '.', 'transition': '.'}
NO_END = ('br', 'hr', 'img', 'input', 'link', 'meta')

# Stands in for the browser and the server. Chooses a file in each file field of the page, then fills in the template as Vue or Alpine does.
RUN = r"""
const { script, tree, answer, stored } = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const isVue = script.setup, ref = (value) => ({ isRef: true, value }), missing = [], filled = {};
const known = {
  ref, reactive: (value) => value, toast: (message) => missing.push(message),
  inject: () => ({ post: async () => ({ data: answer }) }),
  storeToRefs: (store) => Object.fromEntries(Object.entries(store).map(([name, value]) => [name, ref(value)])),
};
Object.assign(globalThis, { toast: known.toast, fetch: async () => ({ json: async () => answer }) });
const names = isVue ? [...script.code.matchAll(/^(?:async )?(?:const|let|function) (?:(\w+)|{([^}]*)})/gm)].map(([, name, some]) => name ?? some).join() : '';
const code = script.code.replace(/^import\s*{([^}]*)}\s*from.*$/gm, 'const {$1} = known;');
const page = new Function('known', isVue ? `${code}; return {${names}};` : `with (known) { ${code}; return ${script.start}; }`)(
  new Proxy(known, { get: (all, name) => all[name] ?? (() => stored), has: (all, name) => name in all }));
const state = new Proxy(page, {
  get: (all, name) => (all[name]?.isRef ? all[name].value : all[name]),
  set: (all, name, value) => { all[name]?.isRef ? all[name].value = value : all[name] = value; return true; },
});

const ask = (code, scope) => new Function('scope', `with (scope) { return (${code}); }`).call(scope, scope);
const read = (code, scope) => {
  try {
    const value = ask(code, scope);
    if (value !== undefined) return value;
  } catch { /* the same as nothing */ }
  missing.push(code);
};
const words = (value) => (value ?? '').toString();
const fill = (node, scope) => {
  if (typeof node === 'string') return [isVue ? node.replace(/{{(.*?)}}/g, (_, code) => words(read(code, scope))) : node];
  const { loop, ...rest } = node.attributes;
  if (loop !== undefined) {
    const parts = /^\(?\s*(\w+)\s*(?:,\s*(\w+)\s*)?\)?\s+(?:in|of)\s+(.*)$/.exec(loop);
    if (!parts) throw new Error(`cannot read this loop: ${loop}`);
    const [, entry, place, list] = parts;
    const entries = Object.values(read(list, scope) ?? []);
    filled[loop] = entries.length;
    const inside = (value, index) => Object.assign(Object.create(scope), { [entry]: value }, place && { [place]: index });
    return entries.flatMap((value, index) => fill({ ...node, attributes: rest }, inside(value, index)));
  }
  if ('names' in rest && rest.names !== script.start) scope = Object.assign(Object.create(scope), read(rest.names, scope));
  if ('if' in rest && !read(rest.if, scope)) return [];
  for (const [name, code] of Object.entries(rest)) if (name[0] === ':' && code) read(code, scope);
  const some = node.tag === 'template' && !isVue ? node.children.filter((child) => child.tag).slice(0, 1) : node.children;  // Alpine takes one element
  const children = 'text' in rest ? [words(read(rest.text, scope))] : some.flatMap((child) => fill(child, scope));
  return node.tag === 'template' ? children : [{ tag: node.tag, children }];
};
const all = (node) => (node.tag ? [node, ...node.children.flatMap(all)] : []);
(async () => {
  const $event = { target: { files: [{ name: 'layer.json' }] } };
  for (const { attributes } of all(tree)) {
    if (attributes.type === 'file' && attributes['@change']) ask(attributes['@change'], Object.assign(Object.create(state), { $event }));
  }
  await new Promise((done) => setTimeout(done));
  const loops = all(tree).map(({ attributes }) => attributes.loop).filter((loop) => loop);
  const [result] = fill(tree, state);
  console.log(JSON.stringify({ tree: result, missing, loops, empty: loops.filter((loop) => !filled[loop]) }));
})();
"""

needs_node = pytest.mark.skipif(not shutil.which('node'), reason='needs node')


def _attributes(letter, pairs):
    known = '|'.join(name if name.endswith(':') else name + r'\b' for name in SHORT)
    return {re.sub(f'^{letter}-(?:bind:|({known}))?', lambda found: SHORT.get(found[1], ':'), name): value or '' for name, value in pairs}


def _read_pug(text):
    tree = dict(tag='div', attributes={}, children=[])
    above = [(-1, tree)]
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith('//'):
            continue
        found = PUG_LINE.fullmatch(line)
        assert found, 'cannot read this line of the page: ' + line
        while above[-1][0] >= len(found[1]):
            above.pop()
        if found['text'] is not None:
            above[-1][1]['children'].append(found['text'])
            continue
        node = dict(tag=found['tag'] or 'div', children=[found['words'] or ''],
                    attributes=_attributes('v', ATTRIBUTE.findall(found['attributes'] or '')))
        above[-1][1]['children'].append(node)
        above.append((len(found[1]), node))
    return tree


class _Html(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tree = dict(tag='div', attributes={}, children=[])
        self.above = [self.tree]
        self.feed(text)
        self.close()
        assert self.above == [self.tree], 'a tag is not closed'

    def handle_starttag(self, tag, attrs):
        node = dict(tag=tag, attributes=_attributes('x', attrs), children=[])
        self.above[-1]['children'].append(node)
        if tag not in NO_END:
            self.above.append(node)

    def handle_endtag(self, tag):
        assert tag == self.above.pop()['tag'], 'the end of another tag: ' + tag

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in NO_END:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.above[-1]['tag'] not in ('script', 'style'):
            self.above[-1]['children'].append(data)


def fill_page(page, answer, adversaries):
    """What a page shows after a layer file was chosen: its tables, the code in it that has no value, its loops and those without an entry."""
    text = (PLUGIN / page).read_text(encoding='utf-8')
    pug = PUG.search(text)
    if not pug:  # the server fills in a part of the old page
        text = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=True).from_string(text).render(adversaries=adversaries)
    tree = _read_pug(pug[1]) if pug else _Html(text).tree
    setup, code = re.search(r'<script( setup)?>(.*?)</script>', text, re.DOTALL).groups()
    start = re.search(r'x-data="(\w+\(\))"', text)
    done = subprocess.run(['node', '-e', RUN], capture_output=True, text=True, timeout=60, input=json.dumps(dict(
        script=dict(code=code, setup=bool(setup), start=start and start[1]), tree=tree, answer=answer, stored=dict(adversaries=adversaries))))
    assert done.stderr == '', done.stderr
    shown = json.loads(done.stdout)
    return dict(shown, tables=[_read_table(node) for node in _all(shown.pop('tree')) if node['tag'] == 'table'])


def _all(node):
    yield node
    for child in node['children']:
        if isinstance(child, dict):
            yield from _all(child)


def _words(node):
    return node if isinstance(node, str) else ''.join(map(_words, node['children'])).strip()


def _read_table(table):
    """The words of its rows. Cells that are in no row count as a row of their own."""
    rows = []
    for node in _all(table):
        cells = [child for child in node['children'] if isinstance(child, dict) and child['tag'] in ('td', 'th')]
        if node['tag'] == 'tr':
            rows.append([_words(cell) for cell in cells])
        else:
            rows += [['no row', _words(cell)] for cell in cells]
    return rows
