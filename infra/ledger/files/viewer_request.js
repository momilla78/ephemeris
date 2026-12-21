// Viewer request of the Cost Ledger dashboard: the URL must carry ?key=<the key>.
// The key lives in the associated CloudFront KeyValueStore (cost-ledger-auth), never in
// this code, so reading the function reveals nothing and a rotation needs no redeploy
// (scripts/rotate_ledger_credential.sh). Runtime cloudfront-js-2.0.
import cf from 'cloudfront';

const kvs = cf.kvs();
const FORBIDDEN = {
  statusCode: 403,
  statusDescription: "Forbidden",
  body: { encoding: "text", data: "Forbidden" }
};

// Same time whatever the position of the first different character, so the key cannot
// be guessed one character at a time from the response times.
function sameKey(given, expected) {
  if (given.length !== expected.length) {
    return false;
  }
  var diff = 0;
  for (var i = 0; i < expected.length; i++) {
    diff |= given.charCodeAt(i) ^ expected.charCodeAt(i);
  }
  return diff === 0;
}

async function handler(event) {
  var request = event.request;
  var given = request.querystring.key ? request.querystring.key.value : "";
  var expected;
  try {
    expected = await kvs.get("dashboard_key");
  } catch (err) {
    return FORBIDDEN;   // no key stored, or the store unreadable: closed, never open
  }
  if (!expected || !given || !sameKey(given, expected)) {
    return FORBIDDEN;
  }
  return request;
}
