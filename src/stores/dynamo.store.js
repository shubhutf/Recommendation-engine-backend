// DynamoDB event store. Single table:
//   pk = impressionId, sk = eventType   → the key itself allows only one click/cart/purchase per impression
//   byUser index    (signalUser, ts)    → a shopper's clicks, carts and purchases in time order
//   byProduct index (signalProduct, ts) → a product's recent popularity
// Only clicks, carts and purchases get the signal* attributes, so impressions and views never enter
// the indexes ("sparse" indexes). Dashboard totals are counters updated in the same transaction.
const { randomUUID } = require("node:crypto");
const { DynamoDBClient } = require("@aws-sdk/client-dynamodb");
const { DynamoDBDocumentClient, GetCommand, QueryCommand, ScanCommand, TransactWriteCommand, UpdateCommand } = require("@aws-sdk/lib-dynamodb");
const DAY = 86400000;
const WEIGHTS = { CLICK: 1, CART: 2, PURCHASE: 3 };
const STATS = "STATS";

let cached;
function client() {
  // On EC2 credentials come from the instance's IAM role; no keys are configured anywhere.
  cached ||= DynamoDBDocumentClient.from(
    new DynamoDBClient({ region: process.env.AWS_REGION || "ap-south-1", ...(process.env.DYNAMODB_ENDPOINT ? { endpoint: process.env.DYNAMODB_ENDPOINT } : {}) }),
    { marshallOptions: { removeUndefinedValues: true } });
  return cached;
}
const table = () => process.env.DYNAMODB_TABLE || "restock-events";

function toItem(row) {
  const ts = new Date(row.timestamp).toISOString();
  const text = value => (value == null ? undefined : String(value));
  const item = JSON.parse(JSON.stringify({ ...row, userId: text(row.userId), productId: text(row.productId),
    sourceProductId: text(row.sourceProductId), recommendedProductId: text(row.recommendedProductId), timestamp: ts }));
  return { ...item, pk: row.impressionId || randomUUID(), sk: row.eventType, ts,
    ...(WEIGHTS[row.eventType] ? { signalUser: item.userId, signalProduct: item.productId } : {}) };
}
const putOnce = item => ({ Put: { TableName: table(), Item: item, ConditionExpression: "attribute_not_exists(pk)" } });
const addToCounter = row => ({ Update: { TableName: table(), Key: { pk: STATS, sk: `${row.engine || "-"}#${row.position || 0}#${row.eventType}` },
  UpdateExpression: "ADD #n :one", ExpressionAttributeNames: { "#n": "count" }, ExpressionAttributeValues: { ":one": 1 } } });

async function writeOnce(rows) {
  // The event and its counter succeed or fail together, so a repeated click cannot inflate the totals.
  await client().send(new TransactWriteCommand({ TransactItems: rows.flatMap(row => [putOnce(toItem(row)), addToCounter(row)]) }));
}
const isDuplicate = error => error.name === "TransactionCanceledException" && error.CancellationReasons?.some(r => r.Code === "ConditionalCheckFailed");

async function insertImpressions(rows) { await writeOnce(rows); }
async function insertView(row) { await writeOnce([row]); }
async function findImpression({ impressionId, userId, productId }) {
  const { Item } = await client().send(new GetCommand({ TableName: table(), Key: { pk: impressionId, sk: "IMPRESSION" }, ConsistentRead: true }));
  if (!Item || Item.userId !== String(userId) || Item.productId !== String(productId) || Item.source !== "real") return null;
  const { pk, sk, ts, signalUser, signalProduct, ...impression } = Item;
  return impression;
}
async function recordOutcome(row) {
  try { await writeOnce([row]); }
  catch (error) {
    if (!isDuplicate(error)) throw error;
    if (row.eventType === "FEEDBACK") await client().send(new UpdateCommand({ TableName: table(), Key: { pk: row.impressionId, sk: "FEEDBACK" },
      UpdateExpression: "SET feedback = :f", ExpressionAttributeValues: { ":f": row.feedback } }));
  }
}
async function queryAll(input, limit = Infinity) {
  const items = [];
  let ExclusiveStartKey;
  do {
    const page = await client().send(new QueryCommand({ TableName: table(), ...input, ExclusiveStartKey, ...(Number.isFinite(limit) ? { Limit: limit - items.length } : {}) }));
    items.push(...page.Items);
    ExclusiveStartKey = page.LastEvaluatedKey;
  } while (ExclusiveStartKey && items.length < limit);
  return items;
}
async function userHistory(userId, asOf, limit = 1000) {
  const items = await queryAll({ IndexName: "byUser", KeyConditionExpression: "signalUser = :u AND ts < :now",
    ExpressionAttributeValues: { ":u": String(userId), ":now": asOf.toISOString() }, ScanIndexForward: false }, limit);
  return items.reverse().map(({ eventType, ts, productSnapshot }) => ({ eventType, timestamp: ts, productSnapshot }));
}
async function popularity(productIds, asOf) {
  const from = new Date(asOf - 14 * DAY).toISOString(), weekAgo = new Date(asOf - 7 * DAY).toISOString(), to = asOf.toISOString();
  const result = {}, queue = productIds.map(String);
  // One small query per candidate, at most 20 at a time. For a big catalog, keep daily counters per product instead.
  await Promise.all(Array.from({ length: Math.min(20, queue.length) }, async () => {
    for (let id = queue.pop(); id; id = queue.pop()) {
      const items = await queryAll({ IndexName: "byProduct", KeyConditionExpression: "signalProduct = :p AND ts BETWEEN :from AND :to",
        ExpressionAttributeValues: { ":p": id, ":from": from, ":to": to } });
      const totals = { recent: 0, previous: 0 };
      for (const item of items) if (item.ts < to) totals[item.ts >= weekAgo ? "recent" : "previous"] += WEIGHTS[item.eventType];
      if (items.length) result[id] = totals;
    }
  }));
  return result;
}
async function interactionCounts() {
  const items = await queryAll({ KeyConditionExpression: "pk = :s", ExpressionAttributeValues: { ":s": STATS } });
  return items.map(item => {
    const [engine, position, eventType] = item.sk.split("#");
    return { engine: engine === "-" ? null : engine, position: Number(position) || null, eventType, count: item.count };
  });
}
async function* exportEvents() {
  let ExclusiveStartKey;
  do {
    const page = await client().send(new ScanCommand({ TableName: table(), ExclusiveStartKey }));
    for (const item of page.Items) if (item.pk !== STATS && item.userId && item.productSnapshot) yield item;
    ExclusiveStartKey = page.LastEvaluatedKey;
  } while (ExclusiveStartKey);
}
// Same definition as infra/cloudformation.yaml; used for local DynamoDB and tests.
function tableDefinition(name = table()) {
  const index = (IndexName, key, extra) => ({ IndexName, KeySchema: [{ AttributeName: key, KeyType: "HASH" }, { AttributeName: "ts", KeyType: "RANGE" }],
    Projection: { ProjectionType: "INCLUDE", NonKeyAttributes: extra } });
  return { TableName: name, BillingMode: "PAY_PER_REQUEST",
    AttributeDefinitions: ["pk", "sk", "ts", "signalUser", "signalProduct"].map(AttributeName => ({ AttributeName, AttributeType: "S" })),
    KeySchema: [{ AttributeName: "pk", KeyType: "HASH" }, { AttributeName: "sk", KeyType: "RANGE" }],
    GlobalSecondaryIndexes: [index("byUser", "signalUser", ["eventType", "productSnapshot"]), index("byProduct", "signalProduct", ["eventType"])] };
}
module.exports = { name: "dynamodb", insertImpressions, insertView, findImpression, recordOutcome, userHistory, popularity, interactionCounts, exportEvents, tableDefinition };
