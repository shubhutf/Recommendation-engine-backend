# Running the backend on AWS

```
React (Vercel) ──HTTPS──> EC2: Caddy ─> Node API ─> ranker (FastAPI)
                                          │            └─ loads the model from S3 at startup
                                          ├─ DynamoDB: impressions, clicks, carts, purchases
                                          └─ MongoDB Atlas: products, stock, accounts
```

| Service | Used for | Why this one |
|---|---|---|
| EC2 | Runs three containers: Caddy (HTTPS), the API and the ranker | One small server is enough, and the ranker is never exposed to the internet |
| S3 | `models/current/ranker.ubj` and `metadata.json`, with versioning | A new model is an upload and a restart, not a rebuild; old versions can be restored |
| DynamoDB | Interaction events and dashboard counters | Many small writes that are read back by a known key |
| IAM role | Gives the server access to exactly that table, those model files and the `/restock/*` parameters | No AWS keys are stored anywhere |
| SSM | Holds the MongoDB connection string; Session Manager replaces SSH | No open SSH port |

## Deploy

1. Create an AWS account and a **billing alert**. An EC2 server, its disk and its public IPv4 address cost money every hour once any free credits run out.
2. Open MongoDB Atlas at *Network Access*. Step 4 prints the server's IP address; allow it there while the script waits.
3. In the AWS console, choose your region and open **CloudShell**.
4. Run:

```bash
git clone https://github.com/shubhutf/Recommendation-engine-backend.git
cd Recommendation-engine-backend
bash infra/deploy.sh
```

It asks for the MongoDB connection string, creates everything in `infra/cloudformation.yaml`, uploads the model and waits for the HTTPS address. Until Atlas allows the IP address, the API container keeps restarting.

5. In Vercel, set `VITE_API_BASE_URL` to the printed address and redeploy.

Check the model source from Session Manager: `docker exec restock-ranker-1 python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/health').read())"` should show `s3://…`.

## Ship a new model

Upload the two files from `ml-service/artifacts/` to `s3://<ModelBucket>/models/current/`, then run `docker restart restock-ranker-1`. The service checks the file's SHA-256 and feature list. If either is wrong, it logs a warning and uses the copy inside the image. The report shown in the app comes from the API image, so rebuild that too.

## Switch it off

```bash
aws cloudformation delete-stack --stack-name restock
```

The S3 bucket and DynamoDB table are kept on purpose. Delete them by hand when you no longer need the data.

## DynamoDB design

| Item | `pk` | `sk` |
|---|---|---|
| Event | impression ID | event type |
| Dashboard counter | `STATS` | `engine#position#type` |

- **No double counting.** The key allows one click per impression. The event and its counter are written in one transaction, so a repeated click changes neither.
- **Two sparse indexes.** `byUser` (shopper, time) returns a shopper's history; `byProduct` (product, time) returns recent popularity. Only clicks, carts and purchases carry the index attributes, so impressions cost nothing there.
- **Limits.** Popularity needs one query per candidate, and all counters share one partition. Both are fine at this size. At high traffic, keep daily counters per product and spread the dashboard counters over several keys.

## Known limits

One server means one point of failure; the fix is two servers behind a load balancer. Impression logging is best effort: a crash can lose impressions still waiting in memory. Events already in MongoDB are not copied to DynamoDB.
