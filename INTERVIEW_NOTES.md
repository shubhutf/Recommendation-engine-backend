# Interview notes

## 30 seconds

"When a grocery product is out of stock, Restock suggests the three best substitutes for that shopper. A Node API handles products, stock and events, and a FastAPI service runs an XGBoost ranking model. Version 1 was trained on simulated users, because we had none. I rebuilt it on real purchases from about 2,500 households. On later purchases it puts the shopper's real choice in the top 3 for 86% of switches, against 54% for our fixed rules."

Then say this before they ask: "A simple rule, suggest what they bought before, gets almost the same result. The model's gain over it is small but statistically reliable."

## Questions to expect

**Why keep a model that barely beats a simple rule?** For the measured quality, honestly, the simple rule would do. The model gives one place to add new signals, but I'd want a bigger gain or an A/B test before arguing it's worth the extra service.

**Why did version 1 look better, at +27%?** It was compared only with weak rules, on shoppers created by our own formula. Sorting by star rating alone would have captured about half of that gain.

**What is one training example?** A household usually buys product A. Today they bought something else of the same type. The options are products of that type sold in that store in the last 28 days, and the answer is what they bought.

**How did you stop data leaking from the future?** Transactions are processed in time order, and a shopper's history is updated only after their basket is scored. The split is by date. Tests check that events at or after the prediction time change nothing.

**Why NDCG@3 and XGBoost ranking?** We show three products and order matters. Ranking compares options within one request, which a click classifier doesn't do.

**The data is American. Why would it work here?** That's untested. I only used ratios, shares and ranks, so currency and shop size don't matter, but habits may differ. Real events from the app would settle it.

**Why DynamoDB for events?** Many small writes, always read by a known key. The key is impression ID plus event type, so one click can't be stored twice. The event and its counter are written in one transaction.

**Why not DynamoDB for products?** Browsing needs flexible filters and sorting, which MongoDB already does.

**What is a sparse index?** An item appears in an index only if it has the index's key. Only clicks, carts and purchases have it, so impressions stay out.

**Why S3 for the model?** I can ship a new model without rebuilding the image, and roll back. The service checks the file's SHA-256 and uses its built-in copy if the upload is bad.

**How does EC2 reach S3 and DynamoDB?** Through an IAM role limited to that table and those files. No keys are stored.

**What if the ranker goes down?** Node waits a limited time, then uses the fixed rules. The response says which engine was used.

**What would you do next?** Use popularity instead of price match for new users, since it scored 0.561 against 0.391. Then collect real events and run an A/B test.
