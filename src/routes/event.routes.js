const router = require("express").Router();
const Joi = require("joi");
const { rateLimit } = require("express-rate-limit");
const { eventStore } = require("../stores");
const Product = require("../models/product.model");
const { requireAuth } = require("../middlewares/auth.middleware");
const { snapshot, drain } = require("../services/event.service");
const schema = Joi.object({
  eventType: Joi.string().valid("VIEW", "CLICK", "CART", "PURCHASE", "FEEDBACK").required(),
  productId: Joi.string().hex().length(24).required(),
  impressionId: Joi.string().uuid(),
  feedback: Joi.when("eventType", { is: "FEEDBACK", then: Joi.string().valid("helpful", "not-helpful").required(), otherwise: Joi.forbidden() }),
});
router.post("/", requireAuth, rateLimit({ windowMs: 60000, limit: 120, standardHeaders: "draft-7", legacyHeaders: false }), async (req, res, next) => {
  const { value, error } = schema.validate(req.body);
  if (error) return res.status(400).json({ message: error.details[0].message });
  try {
    const base = { eventType: value.eventType, productId: value.productId, userId: req.user._id, source: "real", timestamp: new Date() };
    if (value.eventType === "VIEW" && !value.impressionId) {
      const product = await Product.findById(value.productId).lean();
      if (!product) return res.status(404).json({ message: "Product not found" });
      await eventStore().insertView({ ...base, productSnapshot: snapshot(product) });
    } else {
      if (!value.impressionId) return res.status(400).json({ message: "An impressionId is required for recommendation outcomes" });
      // Attribution is server-owned: users cannot forge engine, position, user, score or time.
      const lookup = { impressionId: value.impressionId, userId: req.user._id, productId: value.productId };
      let impression = await eventStore().findImpression(lookup);
      // An outcome can race a deferred impression write. Only drain the bounded queue on this rare path.
      if (!impression) { await drain(); impression = await eventStore().findImpression(lookup); }
      if (!impression) return res.status(404).json({ message: "Impression not found for this account and product" });
      await eventStore().recordOutcome({ ...impression, ...base, feedback: value.feedback });
    }
    return res.status(202).json({ accepted: true });
  } catch (err) { return next(err); }
});
module.exports = router;
