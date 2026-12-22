# Restock: what to buy when your product is out of stock

Restock suggests the three best in-stock alternatives to a product, ranked for each shopper. The ranking model learned from **real grocery purchases**.

[Live demo](https://recommendation-engine-frontend-kappa.vercel.app) · [Frontend repo](https://github.com/shubhutf/Recommendation-engine-Frontend) · [AWS setup](docs/AWS.md) · [Interview notes](INTERVIEW_NOTES.md)

## Does it work?

Tested on 6,808 later moments when a real shopper replaced their usual product with another one. Could we have predicted which?

| Method | NDCG@3 | Real choice in top 3 |
|---|---:|---:|
| Random order | 0.339 | 48.9% |
| Cheapest | 0.372 | 53.0% |
| Fixed rules (the app's fallback) | 0.391 | 54.5% |
| Most popular | 0.561 | 71.3% |
| Bought before, then popular | 0.730 | 85.6% |
| **XGBoost ranker** | **0.736** | **85.8%** |

- **Purchase history does most of the work.** The model clearly beats the fixed rules, but beats the simple "what they bought before" method by only 0.006 NDCG@3 (95% interval 0.003 to 0.010, resampling households).
- **Without purchase history the model drops to 0.576.** Without popularity it scores 0.691.
- **It is weaker on new products.** When shoppers chose something they had never bought (2,604 cases), plain popularity scored 0.556 and the model 0.500.

All numbers come from [`evaluation.json`](ml-service/artifacts/evaluation.json).

## The data

[The Complete Journey](https://bradleyboehmke.github.io/completejourney/) by dunnhumby / 84.51°: 926,742 grocery purchase lines from 2,458 households in 2017. An example is created when a household's previous purchase of a product type was one product, and this time they bought a different one.

- **Options shown to the model:** products of that type sold in the same store in the previous 28 days, so they were probably available.
- **Answer:** what the shopper actually bought.
- **Split by time:** first 60% of requests to learn, next 20% to tune, last 20% to test.

What this does not show:

- Only 34,020 of 212,676 switches could be used. The rest had under four known options, or the chosen product hadn't been seen on that shelf. This favours popular and previously bought products.
- It is one US retailer in 2017, with purchases only. It does not prove that people using this app would click or buy more.
- The app's catalog is a separate sample catalog. Features are ratios, shares and ranks so that they carry over between currencies and shop sizes, but that transfer has not been tested on real users.

The raw data is not included here. dunnhumby's site terms limit use to research, personal and non-commercial purposes.

An earlier version used simulated shoppers. It is archived with its results in [`ml-service/v1_simulated`](ml-service/v1_simulated/README.md).

## How a request works

```
React ─> Node API ─> MongoDB: product, up to 200 same-category candidates, stock
              ├─> event store (DynamoDB or MongoDB): shopper history, recent popularity
              ├─> FastAPI ranker: 13 features ─> XGBoost score per in-stock candidate
              └─> top 3 ─> one-line explanation (Gemini or a local template) ─> response
```

Visitors who aren't signed in, and shoppers with fewer than 5 products in their history, get the fixed rules. So does everyone if the ranker is slow or down. Gemini only describes products that were already chosen.

## Run it on your laptop

You need Docker and Node 22+.

```bash
docker compose up --build
```

This starts the API on `http://127.0.0.1:5000/api/v1` with MongoDB, DynamoDB Local, the ranker and a sample catalog. Then start the [frontend](https://github.com/shubhutf/Recommendation-engine-Frontend) with `npm ci` and `npm run dev`. To see personalised results, sign up and open or add at least 5 different substitutes.

Without Docker, `npm run dev:local` starts the API with a temporary MongoDB, and `python -m uvicorn app:app --app-dir ml-service --port 8000` starts the ranker.

## Tests

```bash
npm test                                   # API, on MongoDB
docker run -d -p 127.0.0.1:8001:8000 amazon/dynamodb-local
DYNAMODB_ENDPOINT=http://127.0.0.1:8001 npm test    # also runs the shopper journey on DynamoDB
cd ml-service && python -m pytest test_ranker.py    # features, data preparation, S3 loading, scoring
npm run smoke:local                        # real HTTP through a running local stack
```

## Retrain

```bash
cd ml-service
pip install -r requirements-train.txt
python prepare_data.py    # downloads about 14 MB and builds the examples
python train.py           # tunes, tests and writes artifacts/
```

## API

All paths start with `/api/v1`.

| Method and path | Who | What |
|---|---|---|
| `GET /recommendations/:productId` | Anyone; personalised when signed in | Top 3 substitutes, with the engine used and why |
| `POST /events` | Signed in | View, click, cart, purchase or feedback |
| `GET /analytics/summary` | Anyone | Real activity, with click rate by engine and position |
| `GET /ml/insights` | Anyone | The saved model report |
| `GET /products`, `/inventory` | Anyone | Catalog and stock |
| `POST`, `PUT`, `DELETE` on products and inventory | Admin | Manage catalog and stock |
| `POST /auth/register`, `/auth/login`, `GET /auth/me` | Anyone / signed in | Accounts |
| `GET /health` | Anyone | Health check |

Passwords are hashed with scrypt, tokens last 2 hours, and the admin role is checked in the database. Create an admin with `npm run admin:create`. Cart and purchase events are reported by the browser; the app has no payment system.

## Team

Shubham Raj ([shubhutf](https://github.com/shubhutf)): ML ranking, event tracking and AWS setup. GnaneshAnguluri: original scoring logic, Gemini explanations and seed data. Sanskriti13: backend integration.
