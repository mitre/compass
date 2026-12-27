"""The pages of the plugin without a browser: node runs the script of a page and fills in its template."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
PAGES = [str(file.relative_to(PLUGIN)) for file in sorted((PLUGIN / 'gui').rglob('*.vue'))]
PUG = re.compile(r'<template lang="pug">\n(.*)\n</template>', re.DOTALL)
PUG_LINE = re.compile(r'( *)(?:\|(?P<text>.*)|(?P<tag>\w[\w-]*)?(?:[#.][\w-]+)*(?:\((?P<attributes>(?:[^()"]|"[^"]*")*)\))?(?: (?P<words>.*))?)')
ATTRIBUTE = re.compile(r'([:@\w.-]+)(?:="([^"]*)")?')
# What v- stands for: ":" has a value, "@" runs later and is not read here, "." has neither. All others have a value.
SHORT = {'for': 'loop', 'if': 'if', 'text': 'text', 'on:': '@', 'slot': '.'}

# Stands in for the browser and the server. Clicks on a button of the page, or without one chooses a file in each file field, then fills in the template as Vue does.
# With [2, 1] clicks it clicks twice at once, and once more after the answer. With a refusal the server gives this instead of an answer.
RUN = r"""
const { script, tree, answer, refusal, stored, button, clicks, chosen } = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const ref = (value) => ({ isRef: true, value }), missing = [], told = [], filled = {}, asked = [], sent = [], saved = [], opened = [];
const known = {
  ref, reactive: (value) => value, toast: ({ message }) => told.push(message.text ?? { html: message }),
  inject: () => ({ post: async (address, body) => {
    asked.push(address);
    sent.push(body);
    if (refusal) throw Object.assign(new Error('refused'), { response: { data: refusal } });
    return { data: answer };
  } }),
  storeToRefs: (store) => Object.fromEntries(Object.entries(store).map(([name, value]) => [name, ref(value)])),
};
// A link that saves a file has it in its address
const link = () => { const its = {}; return { setAttribute: (name, value) => { its[name] = value; }, click: () => saved.push(its), remove: () => {} }; };
globalThis.document = { createElement: link, createTextNode: (text) => ({ text }), body: { appendChild: () => {} } };
console.error = () => {};
const names = [...script.matchAll(/^(?:async )?(?:const|let|function) (?:(\w+)|{([^}]*)})/gm)].map(([, name, some]) => name ?? some).join();
const code = script.replace(/^import\s*{([^}]*)}\s*from.*$/gm, 'const {$1} = known;');
const page = new Function('known', `${code}; return {${names}};`)(new Proxy(known, { get: (all, name) => all[name] ?? (() => stored) }));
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
  if (typeof node === 'string') return [node.replace(/{{(.*?)}}/g, (_, code) => words(read(code, scope)))];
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
  if ('if' in rest && !read(rest.if, scope)) return [];
  for (const [name, code] of Object.entries(rest)) if (name[0] === ':' && code) read(code, scope);
  const children = 'text' in rest ? [words(read(rest.text, scope))] : node.children.flatMap((child) => fill(child, scope));
  return node.tag === 'template' ? children : [{ tag: node.tag, children }];
};
const all = (node) => (node.tag ? [node, ...node.children.flatMap(all)] : []);
(async () => {
  const $event = { target: { files: [{ name: 'layer.json' }] } };
  for (const { attributes } of all(tree)) if (attributes.ref) state[attributes.ref] = { click: () => opened.push(attributes.type) };
  Object.assign(state, chosen);
  const before = JSON.stringify(page);
  for (const atOnce of clicks) {
    for (const { tag, attributes } of Array(atOnce).fill(all(tree)).flat()) {
      if (button && tag === 'button' && attributes['@click'] === button) {
        const run = ask(button, state);
        if (typeof run === 'function') run($event);
      }
      if (!button && attributes.type === 'file' && attributes['@change']) ask(attributes['@change'], Object.assign(Object.create(state), { $event }));
    }
    await new Promise((done) => setTimeout(done));
  }
  const isChanged = JSON.stringify(page) !== before;
  const loops = all(tree).map(({ attributes }) => attributes.loop).filter((loop) => loop);
  const [result] = fill(tree, state);
  console.log(JSON.stringify({ tree: result, asked, sent, saved, told, opened, isChanged, missing, loops, empty: loops.filter((loop) => !filled[loop]) }));
})();
"""

needs_node = pytest.mark.skipif(not shutil.which('node'), reason='needs node')


def _attributes(pairs):
    known = '|'.join(name if name.endswith(':') else name + r'\b' for name in SHORT)
    return {re.sub(f'^v-(?:bind:|({known}))?', lambda found: SHORT.get(found[1], ':'), name): value or '' for name, value in pairs}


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
                    attributes=_attributes(ATTRIBUTE.findall(found['attributes'] or '')))
        above[-1][1]['children'].append(node)
        above.append((len(found[1]), node))
    return tree


def find_buttons(page):
    """What each button of a page does on a click, None for one that does nothing."""
    return [node['attributes'].get('@click') for node in _all(_read_pug(PUG.search((PLUGIN / page).read_text(encoding='utf-8'))[1])) if node['tag'] == 'button']


def fill_page(page, answer, adversaries, button=None, chosen=None, refusal=None, clicks=(1,)):
    """What a page shows after a layer file was chosen, or a click on the button that calls this function: its tables, the code in it that has
    no value, its loops and those without an entry. And the addresses that it asked, what it sent, the links that it made to save a file, its
    messages, the kinds of the fields that it opened and whether anything else in it has changed.
    What the user has chosen before is a dictionary with names of the page."""
    text = (PLUGIN / page).read_text(encoding='utf-8')
    done = subprocess.run(['node', '-e', RUN], capture_output=True, text=True, timeout=60, input=json.dumps(dict(
        script=re.search(r'<script setup>(.*?)</script>', text, re.DOTALL)[1], tree=_read_pug(PUG.search(text)[1]), answer=answer, stored=dict(adversaries=adversaries),
        button=button, chosen=chosen, refusal=refusal, clicks=clicks)))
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
