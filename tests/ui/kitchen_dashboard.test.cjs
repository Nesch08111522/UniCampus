const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function setup() {
  const elements = new Map();
  function element() {
    return { dataset: {}, children: [], hidden: true, disabled: false, textContent: "",
      setAttribute() {}, append(...children) { this.children.push(...children); },
      replaceChildren(...children) { this.children = children; },
      contains(item) { return item === this.focused; },
      get childElementCount() { return this.children.length; } };
  }
  const document = { visibilityState: "visible", cookie: "unifood_csrf=token",
    body: { dataset: { role: "kitchen" } }, activeElement: null,
    createElement: element, querySelector: () => null,
    getElementById(id) { if (!elements.has(id)) elements.set(id, element()); return elements.get(id); } };
  let calls = 0;
  let fail = false;
  const context = vm.createContext({ document, Intl, Date, Number, String, Array, Object, Map, Math,
    fetch: async () => { calls++; if (fail) throw new Error("Sin conexión");
      return { ok: true, json: async () => ({ role: "kitchen", orders: [], metrics: {} }) }; } });
  const source = fs.readFileSync("src/unifood/ui/static/dashboard.js", "utf8")
    .split('el("refresh-dashboard").addEventListener')[0];
  vm.runInContext(source + '\nrenderMetrics = () => {}; globalThis.load = loadDashboard;', context);
  return { document, elements, load: context.load, calls: () => calls, setFail: value => { fail = value; } };
}

test("network failure is visible and a successful refresh reports recovery", async () => {
  const ui = setup();
  ui.setFail(true);
  await ui.load();
  assert.match(ui.elements.get("dashboard-feedback").textContent, /Sin conexión/);
  ui.setFail(false);
  await ui.load({ silent: true });
  assert.match(ui.elements.get("dashboard-feedback").textContent, /Conexión recuperada/);
  assert.match(ui.elements.get("dashboard-orders").children[0].textContent, /No hay pedidos pagados/);
});

test("polling leaves the keyboard focus in the kitchen queue and pauses when hidden", async () => {
  const ui = setup();
  await ui.load();
  const list = ui.elements.get("dashboard-orders");
  list.focused = {};
  ui.document.activeElement = list.focused;
  await ui.load({ silent: true });
  assert.equal(ui.calls(), 1);
  ui.document.activeElement = null;
  ui.document.visibilityState = "hidden";
  await ui.load({ silent: true });
  assert.equal(ui.calls(), 1);
});
