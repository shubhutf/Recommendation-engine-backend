// Fill an EMPTY LOCAL database with the demo catalog, and create the local DynamoDB table.
const mongoose = require("mongoose");
const uri = process.env.MONGODB_URI || "";
async function main() {
  if (!/^mongodb:\/\/(mongo|localhost|127\.0\.0\.1)(:\d+)?\//.test(uri)) throw new Error("Refusing to seed: MONGODB_URI is not a local database");
  await mongoose.connect(uri, { dbName: "recommendation_engine" });
  const Product = require("../src/models/product.model"), Inventory = require("../src/models/inventory.model");
  if (!(await Product.countDocuments())) {
    const catalog = require("../ml-service/data/catalog.json");
    await Product.insertMany(catalog.map(({ availableQuantity, source, ...product }) => product));
    await Inventory.insertMany(catalog.map(p => ({ productId: p._id, availableQuantity: p.availableQuantity })));
    console.log(`Added ${catalog.length} demo products`);
  }
  if (process.env.EVENT_STORE === "dynamodb") {
    if (!process.env.DYNAMODB_ENDPOINT) throw new Error("Refusing: DYNAMODB_ENDPOINT is not set");
    const { DynamoDBClient, CreateTableCommand } = require("@aws-sdk/client-dynamodb");
    const db = new DynamoDBClient({ endpoint: process.env.DYNAMODB_ENDPOINT, region: process.env.AWS_REGION });
    try { await db.send(new CreateTableCommand(require("../src/stores/dynamo.store").tableDefinition())); console.log("Created the DynamoDB table"); }
    catch (error) { if (error.name !== "ResourceInUseException") throw error; }
  }
}
main().catch(error => { console.error(error.message); process.exitCode = 1; }).finally(() => mongoose.disconnect());
