const express = require("express");
const mongoose = require("mongoose");
const { eventStore } = require("../src/stores");
const { buildAnalyticsSummary } = require("./analyticsService");

const router = express.Router();

router.get("/summary", async (req, res) => {
  try {
    const db = mongoose.connection.db;
    if (!db) {
      return res.status(500).json({
        message: "Database connection is not ready.",
      });
    }

    const [recommendationDocs, productDocs, interactions] = await Promise.all([
      db.collection("recommendations").find({ source: "real" }).toArray(),
      db.collection("products").find({}).toArray(),
      eventStore().interactionCounts(),
    ]);

    const summary = buildAnalyticsSummary(recommendationDocs, productDocs, 5);
    const totals = {};
    const groups = new Map();
    for (const row of interactions) {
      totals[row.eventType] = (totals[row.eventType] || 0) + row.count;
      if (!row.engine || !row.position) continue;
      const key = `${row.engine}:${row.position}`;
      if (!groups.has(key)) groups.set(key, { engine: row.engine, position: row.position, impressions: 0, clicks: 0 });
      if (row.eventType === "IMPRESSION") groups.get(key).impressions += row.count;
      if (row.eventType === "CLICK") groups.get(key).clicks += row.count;
    }
    summary.interactions = { source: "real", store: eventStore().name, totals, byPositionAndEngine: [...groups.values()].sort((a, b) => a.engine.localeCompare(b.engine) || a.position - b.position)
      .map(row => ({ ...row, ctr: row.impressions ? row.clicks / row.impressions : null })) };
    summary.logging = require("../src/services/event.service").queueStats();

    return res.json(summary);
  } catch (error) {
    return res.status(500).json({ message: error.message });
  }
});

module.exports = router;
