const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function setup() {
  const elements = new Map();
  const document = { cookie: "unifood_csrf=csrf-value", getElementById(id) {
    if (!elements.has(id)) elements.set(id, { dataset: {}, setAttribute() {}, disabled: false });
    return elements.get(id);
  } };
  const context = vm.createContext({ document, window: { confirm: () => true, location: { search: "" } }, Map, Number, String, Array,
    Intl, Date, URLSearchParams, Headers });
  const source = fs.readFileSync("src/unifood/ui/static/app.js", "utf8")
    .split('siteSelect.addEventListener("change"')[0];
  vm.runInContext(source + `
    renderMenu = () => {}; renderCart = () => {};
    globalThis.testState = state; globalThis.load = loadMenu; globalThis.cancel = cancelOrder;
    globalThis.requestedOrder = requestedOrderId; globalThis.testWindow = window;
    globalThis.setApi = fn => { api = fn; }; globalThis.setLoadOrder = fn => { loadOrder = fn; };
  `, context);
  return { ...context, elements };
}

test("a late menu response cannot overwrite the selected establishment", async () => {
  const ui = setup();
  const pending = new Map();
  ui.setApi(path => new Promise(resolve => pending.set(path, resolve)));
  const first = ui.load("first");
  const second = ui.load("second");
  pending.get("/catalog/establishments/second/menu")({ items: [{ name: "Segundo" }] });
  await second;
  pending.get("/catalog/establishments/first/menu")({ items: [{ name: "Primero" }] });
  await first;
  assert.equal(ui.testState.establishmentId, "second");
  assert.equal(ui.testState.menu[0].name, "Segundo");
});

test("tracking accepts only a UUID from the history link", () => {
  const ui = setup();
  ui.testWindow.location.search = "?order=4a3d08e2-b861-46a3-aca7-662959dc16fe";
  assert.equal(ui.requestedOrder(), "4a3d08e2-b861-46a3-aca7-662959dc16fe");
  ui.testWindow.location.search = "?order=not-an-order";
  assert.equal(ui.requestedOrder(), "");
});

test("student cancellation sends CSRF and refreshes only after server success", async () => {
  const ui = setup();
  const calls = [];
  ui.testState.user = { id: "student" };
  ui.testState.lastOrderId = "order-1";
  ui.setApi(async (path, options) => { calls.push({ path, options }); return { status: "cancelled" }; });
  ui.setLoadOrder(async id => calls.push({ refreshed: id }));
  await ui.cancel();
  assert.equal(calls[0].path, "/orders/order-1/cancel");
  assert.equal(calls[0].options.headers["X-CSRF-Token"], "csrf-value");
  assert.equal(calls[1].refreshed, "order-1");
});
