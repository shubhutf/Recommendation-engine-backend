// Events live in MongoDB by default, or in DynamoDB when EVENT_STORE=dynamodb.
// Both stores expose the same functions and are covered by the same tests.
function eventStore() {
  return process.env.EVENT_STORE === "dynamodb" ? require("./dynamo.store") : require("./mongo.store");
}
module.exports = { eventStore };
