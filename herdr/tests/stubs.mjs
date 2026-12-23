// Stand-ins for gpui-kit, gpui-base and herdr, so node can load a mod's real main.js.
// Tests set behaviour on globalThis.fake. MODS picks the folder (default: this herdr/ folder;
// MODS=~/.config/herdr-app/mods checks the installed copies).
import { registerHooks } from "node:module";
import { homedir } from "node:os";
import { fileURLToPath, pathToFileURL } from "node:url";

// An element that accepts any builder call and keeps what was put in it.
function element() {
  const kids = [], meta = {};
  const self = new Proxy({ kids, meta }, {
    get(target, key) {
      if (key === "kids") return kids;
      if (key === "meta") return meta;
      if (key === "id") return (v) => (meta.id = v, self);
      if (key === "on_click") return (f) => (meta.click = f, self);
      if (key === "then") return undefined;
      if (key === "child") return (c) => (kids.push(c), self);
      if (key === "children") return (cs) => (kids.push(...cs), self);
      if (key === "when") return (cond, fn) => (cond ? fn(self) : self);
      return () => self;
    },
  });
  return self;
}

// Every string drawn under an element.
export const find = (el, id) => (el?.meta?.id === id ? el : (el?.kids ?? []).reduce((hit, k) => hit ?? find(k, id), null));
export const textOf = (el) => (typeof el === "string" ? el : el?.kids ? el.kids.map(textOf).join("\n") : "");

globalThis.fake = { element, inputs: [], calls: [], spaces: [], files: {}, shared: {} };

const MODULES = {
  "gpui-kit": `export class View {} export const div = () => fake.element();`,
  "gpui-base": `
    export const v_flex = () => fake.element(), h_flex = () => fake.element();
    export const InputState = { new: () => { const on = {}; const s = { handlers: on, on: (e, f) => { on[e] = f; }, focus() {}, value: () => "", set_value() {} }; fake.inputs.push(s); return s; } };
    export const Input = { new: () => fake.element() };
    export const ScrollHandle = { new: () => ({ scroll_to_item() {} }) };
    export const TextView = { markdown: (_id, text) => { const e = fake.element(); e.child("<markdown>" + text); return e; } };`,
  herdr: `
    export const theme = () => new Proxy({}, { get: () => "#000000" });
    export const settings = () => ({}), props = () => fake.props ?? {}, home = () => "/h";
    export const shared = (k) => fake.shared[k], setShared = (k, v) => { fake.shared[k] = v; };
    export const spaces = () => fake.spaces, agents = () => [], terminals = () => fake.terminals ?? [], panes = () => [], focused = () => ({});
    export const run = (name, args) => { fake.calls.push([name, args]); };
    // Like the real one: null if absent, rejects if unreadable (an Error put in fake.files).
    export const readTextFile = async (p) => { const f = fake.files[p] ?? null; if (f instanceof Error) throw f; return f; };
    export const exec = async (...a) => (fake.exec ? fake.exec(...a) : { code: 0, stdout: "" });
    export const hc = async (args) => (fake.hc ? fake.hc(args) : { code: 0, stdout: "" });
    export const closeOverlay = () => {}, nextCommand = () => new Promise(() => {}), checking = () => fake.checking ?? true, window = () => null, terminalRows = () => null;`,
};

registerHooks({
  resolve: (spec, context, next) => (spec in MODULES ? { url: `stub:${spec}`, shortCircuit: true } : next(spec, context)),
  load: (url, context, next) => (url.startsWith("stub:") ? { format: "module", source: MODULES[url.slice(5)], shortCircuit: true } : next(url, context)),
});

export const MODS = process.env.MODS ?? fileURLToPath(new URL("..", import.meta.url));
export const load = async (file) => (await import(pathToFileURL(`${MODS}/${file}`).href));

// A context that records notify() and runs spawned tasks when asked to.
export function context(name) {
  const cx = {
    name, notified: 0, tasks: [],
    notify() { this.notified++; },
    spawn(fn) { this.tasks.push(fn); },
    stop_propagation() {},
    focus_handle: () => ({ is_focused: () => true, focus() {} }),
    timer: { every() {}, after() {} },
  };
  return cx;
}
