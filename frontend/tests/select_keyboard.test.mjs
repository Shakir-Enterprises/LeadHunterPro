import assert from "node:assert/strict";
import test, { after, afterEach } from "node:test";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import ts from "typescript";
import { JSDOM } from "jsdom";

// Render the actual shared controls, including their hooks and DOM event handlers.
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/" });
for (const name of ["window", "document", "HTMLElement", "HTMLInputElement", "Node", "navigator"]) {
  Object.defineProperty(globalThis, name, { configurable: true, value: dom.window[name] });
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
globalThis.requestAnimationFrame = (callback) => { callback(0); return 0; };
dom.window.HTMLElement.prototype.scrollIntoView = () => {};

const { act, createElement, useState } = await import("react");
const { createRoot } = await import("react-dom/client");
const require = createRequire(import.meta.url);
const temp = await mkdtemp(join(tmpdir(), "leadhunter-controls-"));
const source = await readFile(new URL("../src/components/Select.tsx", import.meta.url), "utf8");
const compiled = ts.transpileModule(source, { compilerOptions: {
  jsx: ts.JsxEmit.ReactJSX, module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022,
} }).outputText.replace(/from ["'](react(?:\/jsx-runtime)?|lucide-react)["']/g,
  (_, name) => `from ${JSON.stringify(pathToFileURL(require.resolve(name)).href)}`);
await writeFile(join(temp, "controls.mjs"), compiled);
const { Select, Combobox } = await import(pathToFileURL(join(temp, "controls.mjs")).href);
let root;
let host;

async function mount(Component, props) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => root.render(createElement(Component, props)));
}
async function key(element, name) {
  await act(async () => element.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: name, bubbles: true })));
}
async function change(element, value) {
  await act(async () => {
    Object.getOwnPropertyDescriptor(dom.window.HTMLInputElement.prototype, "value").set.call(element, value);
    element.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
  });
}
function highlighted(element) {
  return document.getElementById(element.getAttribute("aria-activedescendant"));
}
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  root = undefined;
  host?.remove();
});
after(async () => {
  dom.window.close();
  assert.equal(dirname(resolve(temp)), resolve(tmpdir()));
  assert.ok(basename(temp).startsWith("leadhunter-controls-"));
  await rm(temp, { recursive: true, force: true });
});

test("Select keyboard navigation announces enabled options and skips disabled choices", async () => {
  const choices = [];
  await mount(Select, { value: "", onChange: (value) => choices.push(value), ariaLabel: "Stage", options: [
    { value: "blocked", label: "Unavailable", disabled: true },
    { value: "a", label: "Alpha" },
    { value: "blocked-2", label: "Also unavailable", disabled: true },
    { value: "b", label: "Beta" },
  ] });
  const trigger = host.querySelector("button");
  trigger.focus();
  await key(trigger, "ArrowDown");
  assert.equal(trigger.getAttribute("aria-expanded"), "true");
  assert.equal(highlighted(trigger).textContent, "Alpha");
  await key(trigger, "ArrowDown");
  assert.equal(highlighted(trigger).textContent, "Beta");
  await key(trigger, "Home");
  assert.equal(highlighted(trigger).textContent, "Alpha");
  await key(trigger, "End");
  assert.equal(highlighted(trigger).textContent, "Beta");
  await key(trigger, "Enter");
  assert.deepEqual(choices, ["b"]);
  assert.equal(trigger.getAttribute("aria-expanded"), "false");
  assert.equal(document.activeElement, trigger);
});

test("Select refuses all-disabled options and Escape closes without choosing", async () => {
  const choices = [];
  await mount(Select, { value: "", onChange: (value) => choices.push(value), options: [
    { value: "blocked", label: "Unavailable", disabled: true },
  ] });
  const trigger = host.querySelector("button");
  await key(trigger, "Enter");
  await key(trigger, "ArrowDown");
  await key(trigger, "Enter");
  assert.equal(trigger.getAttribute("aria-activedescendant"), null);
  assert.deepEqual(choices, []);
  await key(trigger, "Escape");
  assert.equal(trigger.getAttribute("aria-expanded"), "false");
  assert.equal(document.activeElement, trigger);
});

test("Select closes an open list when its parent disables the control", async () => {
  const choices = [];
  const props = { value: "", onChange: (value) => choices.push(value), options: [{ value: "a", label: "Alpha" }] };
  await mount(Select, props);
  const trigger = host.querySelector("button");
  await key(trigger, "Enter");
  assert.equal(trigger.getAttribute("aria-expanded"), "true");
  await act(async () => root.render(createElement(Select, { ...props, disabled: true })));
  assert.equal(trigger.disabled, true);
  assert.equal(trigger.getAttribute("aria-expanded"), "false");
  assert.equal(host.querySelector("[role=listbox]"), null);
  await key(trigger, "Enter");
  assert.deepEqual(choices, []);
});

test("filterable Select exposes its active result and closes on Tab", async () => {
  const choices = [];
  await mount(Select, { value: "", onChange: (value) => choices.push(value), filterable: true, options: [
    { value: "blocked", label: "Beta blocked", disabled: true },
    { value: "a", label: "Alpha" }, { value: "b", label: "Beta available" },
  ] });
  const trigger = host.querySelector("button");
  await key(trigger, "Enter");
  const filter = host.querySelector("input");
  assert.equal(document.activeElement, filter);
  await change(filter, "Beta");
  assert.equal(highlighted(filter).textContent, "Beta available");
  await key(filter, "Enter");
  assert.deepEqual(choices, ["b"]);
  await key(trigger, "Enter");
  await key(host.querySelector("input"), "Tab");
  assert.equal(trigger.getAttribute("aria-expanded"), "false");
});

function ControlledCombobox({ initial = "", onChange }) {
  const [value, setValue] = useState(initial);
  return createElement(Combobox, { value, placeholder: "Folder", options: ["Alpha", "Beta", "Gamma"],
    onChange: (next) => { setValue(next); onChange(next); } });
}

test("Combobox keyboard chooses an existing folder and preserves the input focus", async () => {
  const choices = [];
  await mount(ControlledCombobox, { onChange: (value) => choices.push(value) });
  const input = host.querySelector("input");
  await act(async () => input.focus());
  await key(input, "ArrowDown");
  assert.equal(highlighted(input).textContent, "Alpha");
  await key(input, "ArrowDown");
  assert.equal(highlighted(input).textContent, "Beta");
  await key(input, "Enter");
  assert.deepEqual(choices, ["Beta"]);
  assert.equal(input.value, "Beta");
  assert.equal(input.getAttribute("aria-expanded"), "false");
  assert.equal(document.activeElement, input);
});

test("Combobox filtering clears a stale highlight and Escape preserves a new exact name", async () => {
  const choices = [];
  await mount(ControlledCombobox, { onChange: (value) => choices.push(value) });
  const input = host.querySelector("input");
  await act(async () => input.focus());
  await key(input, "ArrowDown");
  await change(input, "Gamma");
  assert.equal(input.getAttribute("aria-activedescendant"), null);
  await key(input, "ArrowDown");
  assert.equal(highlighted(input).textContent, "Gamma");
  await key(input, "Enter");
  assert.equal(choices.at(-1), "Gamma");
  await change(input, "New Exact Folder");
  await key(input, "Escape");
  assert.equal(input.value, "New Exact Folder");
  assert.equal(input.getAttribute("aria-expanded"), "false");
  assert.equal(choices.at(-1), "New Exact Folder");
});

test("Combobox Tab closes its suggestions without changing the typed folder", async () => {
  await mount(ControlledCombobox, { initial: "B", onChange: () => {} });
  const input = host.querySelector("input");
  await act(async () => input.focus());
  await key(input, "ArrowDown");
  await key(input, "Tab");
  assert.equal(input.value, "B");
  assert.equal(input.getAttribute("aria-expanded"), "false");
  assert.equal(input.getAttribute("aria-activedescendant"), null);
});
