const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

test("late administration data does not replace the selected establishment", async () => {
  const context = vm.createContext({ document: { getElementById: () => ({}) },
    Intl, Date, Number, String, Array, Promise, Headers });
  const source = fs.readFileSync("src/unifood/ui/static/business-admin.js", "utf8")
    .split('el("establishment-select").addEventListener')[0];
  vm.runInContext(source + `
    renderCategories = () => {}; renderProducts = () => {}; renderBatches = () => {}; renderStaff = () => {};
    globalThis.testState = state; globalThis.load = loadResourceLists; globalThis.setApi = fn => { api = fn; };
  `, context);
  const pending = [];
  context.setApi(path => new Promise(resolve => pending.push({ path, resolve })));
  context.testState.establishmentId = "first";
  const first = context.load();
  context.testState.establishmentId = "second";
  const second = context.load();
  for (const item of pending.filter(item => item.path.includes("/second/"))) item.resolve([{ name: "Segundo" }]);
  await second;
  for (const item of pending.filter(item => item.path.includes("/first/"))) item.resolve([{ name: "Primero" }]);
  await first;
  assert.equal(context.testState.categories[0].name, "Segundo");
});
