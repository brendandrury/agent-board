// Logic/description checks only. These builders record the GPUI tree; they have
// no layout engine, window, core, clipboard, writable storage or real helpers.
import { readFileSync } from "node:fs";
import path from "node:path";
import vm from "node:vm";

const state = Symbol("tree");
function element(kind) {
  const d = {kind, calls: [], children: []};
  const p = new Proxy({[state]: d}, {get(o, key) {
    if (key === state || typeof key === "symbol") return o[key];
    if (key === "then") return undefined;
    return (...args) => {
      d.calls.push([key, args]);
      if (key === "child") d.children.push(args[0]);
      if (key === "children") d.children.push(...args[0]);
      if (key === "when" && args[0]) return args[1](p);
      if (key === "hover") args[0](element("hover"));
      return p;
    };
  }});
  return p;
}

export const treeOf = (e) => e?.[state];
export function* nodes(e) {
  if (!treeOf(e)) return;
  yield treeOf(e);
  for (const child of treeOf(e).children) yield* nodes(child);
}
export function allText(e) {
  if (typeof e === "string" || typeof e === "number") return [String(e)];
  return treeOf(e)?.children.flatMap(allText) ?? [];
}
export const argsOf = (n, key) => n.calls.find(([s]) => s === key)?.[1];
export const byId = (e, id) => [...nodes(e)].find(n => argsOf(n, "id")?.[0] === id);
export function inputState(opts={}) {
  const events = new Map();
  let value = opts.value ?? "";
  return {
    value: () => value, set_value: s => {value = s;},
    on: (name, cb) => events.set(name, cb), focus() {}, blur() {}, release() {},
    type(s, cx) {value = s; events.get("change")?.({}, cx);},
    submit(cx) {events.get("submit")?.({}, cx);},
  };
}

export async function sandbox(root, host) {
  const store = new Map();
  const context = vm.createContext({localStorage:{
    setItem:(k,s)=>store.set(k,s),getItem:k=>store.get(k) ?? null,
    removeItem:k=>store.delete(k),
  }});
  const noop = () => {};
  const builtin = {
    "gpui-kit": {View: class {}, div: () => element("div")},
    "gpui-base": {
      v_flex: () => element("column"), h_flex: () => element("row"),
      ScrollHandle: {new: () => ({scroll_to_item: noop})},
      InputState: {new: inputState}, Input: {new: () => element("input")},
      TextareaState: {new: inputState}, Textarea: {new: () => element("textarea")},
    }, herdr: host,
  };
  const modules = new Map();
  function load(name) {
    if (modules.has(name)) return modules.get(name);
    let mod;
    if (Object.hasOwn(builtin, name)) {
      const api = builtin[name];
      mod = new vm.SyntheticModule(Object.keys(api), function () {
        for (const [k,v] of Object.entries(api)) this.setExport(k, v);
      }, {context, identifier: name});
    } else {
      if (!name.startsWith(root + path.sep) || !name.endsWith(".js"))
        throw new Error("Unsupported import: " + name);
      mod = new vm.SourceTextModule(readFileSync(name, "utf8"), {context, identifier: name});
    }
    modules.set(name, mod);
    return mod;
  }
  const entry = load(path.join(root, "main.js"));
  await entry.link((name, ref) => load(name.startsWith("./") ?
    path.resolve(path.dirname(ref.identifier), name) : name));
  await entry.evaluate();
  return entry.namespace.default;
}
