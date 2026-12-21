// The same user journey must behave identically on MongoDB and DynamoDB.
// DynamoDB runs when DYNAMODB_ENDPOINT points at DynamoDB Local (see README); it is skipped otherwise.
const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
process.env.JWT_SECRET = "local-integration-test-key-not-for-deployment";
process.env.MONGOMS_DOWNLOAD_DIR = path.resolve(".local/mongodb-binaries");
delete process.env.GEMINI_API_KEY;
const endpoint = process.env.DYNAMODB_ENDPOINT;
if (endpoint) Object.assign(process.env, { AWS_ACCESS_KEY_ID: "local", AWS_SECRET_ACCESS_KEY: "local", AWS_REGION: "ap-south-1", DYNAMODB_TABLE: `test-${Date.now()}` });
const mongoose = require("mongoose");
const request = require("supertest");
const { MongoMemoryServer } = require("mongodb-memory-server");
const app = require("../src/app");
const Product = require("../src/models/product.model");
const Inventory = require("../src/models/inventory.model");
const { eventStore } = require("../src/stores");
const { drain, queueStats } = require("../src/services/event.service");
let mongo;
before(async () => {
  mongo = await MongoMemoryServer.create();
  await mongoose.connect(mongo.getUri(), { dbName: "recommendation_engine_stores" });
  await require("../src/models/event.model").init();
  if (endpoint) {
    const { DynamoDBClient, CreateTableCommand } = require("@aws-sdk/client-dynamodb");
    const db = new DynamoDBClient({ endpoint, region: "ap-south-1" });
    await db.send(new CreateTableCommand(require("../src/stores/dynamo.store").tableDefinition()));
    db.destroy();
  }
}, { timeout: 120000 });
after(async () => { delete process.env.EVENT_STORE; await drain(); await mongoose.disconnect(); if (mongo) await mongo.stop(); });

for (const name of ["mongodb", "dynamodb"]) {
  test(`shopper journey on ${name}`, { skip: name === "dynamodb" && !endpoint && "DYNAMODB_ENDPOINT not set" }, async () => {
    process.env.EVENT_STORE = name;
    assert.equal(eventStore().name, name);
    const products = await Product.insertMany(Array.from({ length: 8 }, (_, i) => ({ productName: `${name} ${i}`, category: name, brand: i % 2 ? "B" : "A", price: 50 + i * 10, rating: 4 })));
    await Inventory.insertMany(products.map(p => ({ productId: p._id, availableQuantity: 5 })));
    const api = (method, url, token, body) => { const r = request(app)[method](`/api/v1${url}`); if (token) r.set("Authorization", `Bearer ${token}`); return body ? r.send(body) : r; };
    const token = (await api("post", "/auth/register", null, { email: `${name}@example.com`, password: "a-long-test-password" })).body.token;
    const stranger = (await api("post", "/auth/register", null, { email: `other-${name}@example.com`, password: "a-long-test-password" })).body.token;

    await api("get", `/recommendations/${products[0]._id}`);                                      // anonymous
    const clicked = new Set();
    let last;
    for (const product of products) {
      const { body } = await api("get", `/recommendations/${product._id}`, token);
      for (const rec of body.recommendations) {
        last = { productId: rec.productId, impressionId: rec.impressionId };
        assert.equal((await api("post", "/events", token, { ...last, eventType: "CLICK" })).status, 202);
        clicked.add(rec.productId);
      }
    }
    assert.ok(clicked.size >= 5);
    for (let i = 0; i < 3; i++) assert.equal((await api("post", "/events", token, { ...last, eventType: "CLICK" })).status, 202);
    assert.equal((await api("post", "/events", token, { ...last, eventType: "PURCHASE" })).status, 202);
    assert.equal((await api("post", "/events", stranger, { ...last, eventType: "CART" })).status, 404); // not their impression
    for (const feedback of ["helpful", "not-helpful"]) assert.equal((await api("post", "/events", token, { ...last, eventType: "FEEDBACK", feedback })).status, 202);
    assert.equal((await api("post", "/events", token, { eventType: "VIEW", productId: String(products[0]._id) })).status, 202);
    await drain();
    assert.equal(queueStats().dropped, 0);

    const { interactions } = (await api("get", "/analytics/summary")).body;
    assert.equal(interactions.store, name);
    assert.deepEqual(interactions.totals, { IMPRESSION: 27, CLICK: 24, PURCHASE: 1, FEEDBACK: 1, VIEW: 1 });

    const originalFetch = global.fetch;
    process.env.ML_SERVICE_URL = "http://ranker.test";
    let sent;
    try {
      global.fetch = async (_, options) => { sent = JSON.parse(options.body); return { ok: true, json: async () => ({ modelVersion: "v2-test", trainingSource: "real", scores: sent.candidates.map((p, i) => ({ productId: p._id, score: i })) }) }; };
      const { body } = await api("get", `/recommendations/${products[0]._id}`, token);
      assert.equal(body.engine, "ml", body.fallbackReason);
    } finally { global.fetch = originalFetch; delete process.env.ML_SERVICE_URL; }
    assert.equal(sent.history.length, 25);                                                         // 24 clicks + 1 purchase, no views or impressions
    assert.ok(sent.history.every((e, i) => !i || e.timestamp >= sent.history[i - 1].timestamp) && sent.history.every(e => e.productSnapshot.brand));
    const candidateIds = new Set(sent.candidates.map(p => p._id));
    const expected = {};
    for (const e of sent.history) if (candidateIds.has(e.productSnapshot._id)) expected[e.productSnapshot._id] = (expected[e.productSnapshot._id] || 0) + (e.eventType === "PURCHASE" ? 3 : 1);
    assert.deepEqual(Object.fromEntries(Object.entries(sent.globalStats).map(([id, s]) => [id, s.recent])), expected);
    await drain();
    let exported = 0;
    for await (const row of eventStore().exportEvents()) if (row.userId) exported++;
    assert.equal(exported, 24 + 24 + 1 + 1 + 1 + 3);
  });
}
