const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

test("an uncertain assisted order retries the original key and payload", async () => {
  const saved = new Map();
  const option = { dataset: { productId: "product", batchId: "batch", availableQuantity: "5" }, textContent: "Menú" };
  const fields = {
    "assisted-order": { dataset: { userId: "cashier", establishmentId: "shop" } },
    "assisted-product": { selectedOptions: [option], disabled: false },
    "assisted-quantity": { value: "2", disabled: false },
    "assisted-order-submit": { disabled: false },
    "assisted-order-feedback": { dataset: {} },
    "dashboard-feedback": { dataset: {} },
  };
  const document = { cookie: "unifood_csrf=token", getElementById: id => fields[id] || null };
  const requests = [];
  const context = vm.createContext({ document, Uint8Array, Array, JSON, Number, String,
    sessionStorage: { getItem: key => saved.get(key), setItem: (key, value) => saved.set(key, value), removeItem: key => saved.delete(key) },
    crypto: { getRandomValues: bytes => bytes.fill(7) },
    fetch: async (url, options) => {
      requests.push({ url, key: options.headers["Idempotency-Key"], body: options.body });
      if (requests.length === 1) throw new Error("Conexión interrumpida");
      return { ok: true, json: async () => ({ public_code: "DEMO-1", replayed: true }) };
    },
  });
  const source = fs.readFileSync("src/unifood/ui/static/dashboard.js", "utf8")
    .split('el("refresh-dashboard").addEventListener')[0];
  vm.runInContext(source + '\nloadAssistedMenu = async () => {}; loadDashboard = async () => {}; globalThis.submit = submitAssistedOrder;', context);
  const event = { preventDefault() {}, currentTarget: { reset() {} } };
  await context.submit(event);
  assert.equal(saved.size, 1);
  assert.match(fields["assisted-order-feedback"].textContent, /Reintenta/);
  assert.equal(fields["assisted-product"].disabled, true);
  await context.submit(event);
  assert.equal(requests[0].key, requests[1].key);
  assert.equal(requests[0].body, requests[1].body);
  assert.equal(saved.size, 0);
  assert.match(fields["assisted-order-feedback"].textContent, /DEMO-1/);
});
