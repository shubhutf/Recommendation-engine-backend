const { eventStore } = require("../stores");
const { snapshot } = require("./event.service");

async function scoreCandidates(source, candidates, user, asOf) {
  if (!user) return { reason: "anonymous" };
  const history = await eventStore().userHistory(user._id, asOf);
  const minimum = Math.max(1, Number(process.env.ML_MIN_HISTORY) || 5);
  const distinct = new Set(history.filter(e => e.productSnapshot).map(e => String(e.productSnapshot._id)));
  const progress = { interacted: distinct.size, needed: minimum };
  if (distinct.size < minimum) return { reason: "cold_start", progress };
  if (!process.env.ML_SERVICE_URL) return { reason: "ml_unconfigured", progress };
  if (!candidates.length) return { reason: "no_in_stock_candidates", progress };
  const ids = candidates.map(p => p._id);
  const globalStats = await eventStore().popularity(ids, asOf);
  const timeout = Math.min(5000, Math.max(100, Number(process.env.ML_TIMEOUT_MS) || 1500));
  try {
    const response = await fetch(`${process.env.ML_SERVICE_URL.replace(/\/$/, "")}/score`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-ML-Token": process.env.ML_SERVICE_TOKEN || "" },
      signal: AbortSignal.timeout(timeout),
      body: JSON.stringify({ source: snapshot(source), candidates: candidates.map(p => snapshot(p)),
        history, globalStats, asOf: asOf.toISOString() }),
    });
    if (!response.ok) throw new Error("ML service error");
    const result = await response.json();
    const allowed = new Set(ids.map(String));
    if (typeof result.modelVersion !== "string" || !/^v[\w.-]{1,63}$/.test(result.modelVersion) || !["real", "simulated"].includes(result.trainingSource)
      || !Array.isArray(result.scores) || result.scores.length !== candidates.length
      || new Set(result.scores.map(s => s.productId)).size !== candidates.length
      || result.scores.some(s => !allowed.has(s.productId) || !Number.isFinite(s.score))) throw new Error("Invalid ML response");
    return { ...result, progress };
  } catch (error) {
    return { reason: error.name === "TimeoutError" || error.name === "AbortError" ? "ml_timeout" : "ml_unavailable", progress };
  }
}
module.exports = { scoreCandidates };
