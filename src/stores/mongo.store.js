const Event = require("../models/event.model");
const DAY = 86400000;
const SIGNALS = ["CLICK", "CART", "PURCHASE"];

async function insertImpressions(rows) { await Event.insertMany(rows, { ordered: false }); }
async function insertView(row) { await Event.create(row); }
async function findImpression({ impressionId, userId, productId }) {
  const row = await Event.findOne({ impressionId, eventType: "IMPRESSION", userId, productId, source: "real" }).lean();
  if (!row) return null;
  const { _id, __v, ...impression } = row;
  return impression;
}
// One outcome of each type per impression. Repeating a click is accepted but not counted twice.
async function recordOutcome(row) {
  const key = { impressionId: row.impressionId, eventType: row.eventType };
  try { await Event.updateOne(key, { $setOnInsert: row }, { upsert: true }); }
  catch (error) { if (error.code !== 11000) throw error; }
  if (row.eventType === "FEEDBACK") await Event.updateOne(key, { $set: { feedback: row.feedback } });
}
async function userHistory(userId, asOf, limit = 1000) {
  const rows = await Event.find({ userId, source: "real", eventType: { $in: SIGNALS }, timestamp: { $lt: asOf } })
    .sort({ timestamp: -1 }).limit(limit).select("eventType timestamp productSnapshot").lean();
  return rows.reverse();
}
async function popularity(productIds, asOf) {
  const weekAgo = new Date(asOf - 7 * DAY);
  const weight = { $switch: { branches: [{ case: { $eq: ["$eventType", "PURCHASE"] }, then: 3 }, { case: { $eq: ["$eventType", "CART"] }, then: 2 }], default: 1 } };
  const rows = await Event.aggregate([
    { $match: { source: "real", eventType: { $in: SIGNALS }, productId: { $in: productIds }, timestamp: { $gte: new Date(asOf - 14 * DAY), $lt: asOf } } },
    { $group: { _id: "$productId", recent: { $sum: { $cond: [{ $gte: ["$timestamp", weekAgo] }, weight, 0] } }, previous: { $sum: { $cond: [{ $lt: ["$timestamp", weekAgo] }, weight, 0] } } } },
  ]);
  return Object.fromEntries(rows.map(r => [String(r._id), { recent: r.recent, previous: r.previous }]));
}
async function interactionCounts() {
  const rows = await Event.aggregate([
    { $match: { source: "real" } },
    { $group: { _id: { engine: "$engine", position: "$position", eventType: "$eventType" }, count: { $sum: 1 } } },
  ]);
  return rows.map(r => ({ engine: r._id.engine || null, position: r._id.position || null, eventType: r._id.eventType, count: r.count }));
}
async function* exportEvents() {
  yield* Event.find({ source: "real", userId: { $ne: null }, productSnapshot: { $exists: true } }).sort({ timestamp: 1 }).lean().cursor();
}
module.exports = { name: "mongodb", insertImpressions, insertView, findImpression, recordOutcome, userHistory, popularity, interactionCounts, exportEvents };
