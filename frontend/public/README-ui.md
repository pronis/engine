# Customizing the interface

Three JSON files next to this one shape the interface; a text editor is the only tool needed, and every one of them is optional. The app renders its built-in shell without them, `?ui=off` in the URL (or the switch under Settings → Interface) ignores them all, and a file that fails to parse is ignored whole and named on the status ribbon.

## `ui.json` — the layout

```json
{ "slots": [ { "id": "cockpit-replay", "title": "Sessions", "tab": "replay", "order": -1, "hidden": false } ] }
```

One entry per built-in surface, by `id`; every key but `id` is optional. An entry may reorder (`order`), retitle (`title`), move to another dock or cockpit tab (`tab`, a plain lowercase key) or hide (`hidden`) a slot. Only slots marked optional can be hidden: the chat thread, the ribbon and the cockpit Overview tab always stay. Unknown ids are ignored. Settings → Interface shows the layout in effect written back in this format.

## `a2ui-catalog.json` — the vocabulary

```json
{ "stat": { "tag": "div", "class": "a2ui-stat", "text": "value", "attrs": ["label", "unit"] } }
```

Component name → rule. `tag` is the HTML element (a fixed list of plain content tags; nothing that runs a script, embeds, or submits) and `class` its CSS class, both required. `text` names the prop copied in as text content, `attrs` lists props mirrored onto `data-*` attributes for CSS to key on, and `each` names the prop whose array value repeats the children once per item. A prop value of `{ "path": "/cpu/percent" }` binds against the page data model, `{ "path": "name" }` against the current `each` item.

## `pages/*.json` — authored pages

`pages/index.json` lists `{ "pages": [ { "id": "system", "title": "System" } ] }`; each `pages/<id>.json` is a tree of `{ "component", "props", "children" }` nodes and becomes a cockpit tab after the built-in five. A page that fails renders an error card in its own tab only.

## The ceiling

The catalog is a closed vocabulary, and that is the safety property rather than a limitation: a page or a generated block can only use component names the catalog defines, and a rule can only pick from the fixed list of plain tags. A genuinely new widget is a small, reviewed code change to the catalog and renderer, never something the JSON invents. No executable code reaches the renderer — no `eval`, no `innerHTML`, no JSX in data — and every value lands as text or a `data-*` attribute, which is what lets model output and connector content flow through the same renderer. Settings → Interface validates a pasted replacement, applies it in memory until the next load, and never writes a file.
