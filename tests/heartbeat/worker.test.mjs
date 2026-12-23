import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { beforeEach, mock, test } from "node:test";

import worker from "../../terraform/modules/cloudflare/heartbeat/worker.mjs";

const TOKEN = "test-token-that-is-long-enough-0123456789";
const RECIPIENT = "operator@example.com";
const START = Date.parse("2026-12-23T02:00:00Z");

// The part of the D1 API that the Worker uses, on an in-memory database.
class FakeD1 {
  database = new DatabaseSync(":memory:");

  prepare(sql) {
    const bound = (values) => ({
      bind: (...next) => bound(next),
      first: async () => this.database.prepare(sql).get(...values) ?? null,
      run: async () => this.database.prepare(sql).run(...values),
    });
    return bound([]);
  }

  async batch(statements) {
    for (const statement of statements) await statement.run();
  }

  get state() {
    return { ...this.database.prepare("SELECT * FROM state").get() };
  }
}

let env;
let sent;
let logs;

beforeEach(() => {
  mock.reset();
  mock.timers.reset();
  mock.timers.enable({ apis: ["Date", "setTimeout"], now: START });
  logs = [];
  for (const level of ["log", "error"]) {
    mock.method(console, level, (line) => logs.push(line));
  }
  sent = [];
  env = {
    DB: new FakeD1(),
    EMAIL: { send: async (message) => void sent.push(message) },
    SIGNAL_TOKEN: TOKEN,
    ALARM_SENDER: "alarm@example.com",
    ALARM_RECIPIENT: RECIPIENT,
  };
});

const reject = (code) => async () => {
  throw Object.assign(new Error(`cannot send to ${RECIPIENT}`), { code });
};
const accept = async (message) => void sent.push(message);
const check = () => worker.scheduled({}, env);
const subjects = () => sent.map((message) => message.subject);

function signal({ token = TOKEN, path = "/signal", method = "POST" } = {}) {
  const headers = token === null ? {} : { Authorization: `Bearer ${token}` };
  return worker.fetch(new Request(`https://alarm.example${path}`, { method, headers }), env);
}

async function run(minutes, { signals }) {
  for (let i = 0; i < minutes; i++) {
    mock.timers.tick(60_000);
    if (signals) await signal();
    await check();
  }
}

// A running homelab whose first test email has already arrived.
async function healthy() {
  await signal();
  await check();
  assert.deepEqual(subjects(), ["Homelab alarm test"]);
  sent.length = 0;
}

test("a valid signal is recorded", async () => {
  await healthy();
  mock.timers.tick(60_000);
  assert.equal((await signal()).status, 204);
  assert.equal(env.DB.state.last_signal, START + 60_000);
});

test("forged signals are refused and change nothing", async () => {
  await healthy();
  const before = env.DB.state;
  mock.timers.tick(60_000);
  for (const token of [null, "", "wrong", `${TOKEN}x`, TOKEN.slice(1)]) {
    const response = await signal({ token });
    assert.equal(response.status, 401);
    assert.equal(await response.text(), "");
  }
  for (const request of [{ path: "/" }, { path: "/signal/" }, { method: "GET" }]) {
    assert.equal((await signal(request)).status, 404);
  }
  assert.deepEqual(env.DB.state, before);
});

test("a missing or short configured token accepts nobody", async () => {
  for (const configured of [undefined, "", "short"]) {
    env.SIGNAL_TOKEN = configured;
    assert.equal((await signal({ token: String(configured) })).status, 401);
  }
});

test("nothing is sent before the first signal", async () => {
  await run(30, { signals: false });
  assert.deepEqual(sent, []);
});

test("an interruption of four minutes sends nothing", async () => {
  await healthy();
  await run(4, { signals: false });
  await run(10, { signals: true });
  assert.deepEqual(sent, []);
});

test("silence raises one alarm within ten minutes", async () => {
  await healthy();
  await run(5, { signals: false });
  assert.deepEqual(sent, []);
  await run(5, { signals: false });
  assert.deepEqual(subjects(), ["Homelab is silent"]);
  assert.equal(sent[0].to, RECIPIENT);
  assert.equal(sent[0].from.email, "alarm@example.com");
  assert.match(sent[0].text, /since 2026-12-23 03:00 \(6 min\)/);
});

test("a long outage repeats the alarm once a day", async () => {
  await healthy();
  await run(24 * 60, { signals: false });
  assert.equal(sent.length, 1);
  await run(10, { signals: false });
  assert.deepEqual(subjects(), ["Homelab is silent", "Homelab is silent"]);
  assert.match(sent[1].text, /since 2026-12-23 03:00 \(24 h 6 min\)/);
});

test("recovery is reported once with the length of the silence", async () => {
  await healthy();
  await run(90, { signals: false });
  await run(30, { signals: true });
  assert.deepEqual(subjects(), ["Homelab is silent", "Homelab is back"]);
  assert.match(sent[1].text, /at 2026-12-23 04:31 after 1 h 31 min/);
});

test("a second outage raises a new alarm", async () => {
  await healthy();
  for (let i = 0; i < 2; i++) {
    await run(10, { signals: false });
    await run(10, { signals: true });
  }
  assert.deepEqual(subjects(), [
    "Homelab is silent",
    "Homelab is back",
    "Homelab is silent",
    "Homelab is back",
  ]);
});

test("a rejected alarm is retried every minute", async () => {
  await healthy();
  env.EMAIL.send = mock.fn(reject("E_INTERNAL_SERVER_ERROR"));
  await run(8, { signals: false });
  assert.equal(env.EMAIL.send.mock.callCount(), 3);
  assert.equal(env.DB.state.alarm_at, null);
  env.EMAIL.send = accept;
  await run(5, { signals: false });
  assert.deepEqual(subjects(), ["Homelab is silent"]);
});

test("a delayed recovery email still states the right length", async () => {
  await healthy();
  await run(10, { signals: false });
  env.EMAIL.send = reject("E_INTERNAL_SERVER_ERROR");
  await run(30, { signals: true });
  env.EMAIL.send = accept;
  await run(1, { signals: true });
  assert.match(sent.at(-1).text, /after 11 min of silence/);
});

test("a second outage before the recovery email raises its own alarm", async () => {
  await healthy();
  await run(60, { signals: false });
  env.EMAIL.send = reject("E_INTERNAL_SERVER_ERROR");
  await run(5, { signals: true });
  await run(8, { signals: false });
  env.EMAIL.send = accept;
  await run(60, { signals: false });
  assert.deepEqual(subjects(), ["Homelab is silent", "Homelab is silent"]);
  assert.match(sent[1].text, /since 2026-12-23 04:05 \(9 min\)/);
  await run(5, { signals: true });
  assert.match(sent[2].text, /after 1 h 9 min of silence/);
});

test("a send that hangs counts as failed and is retried", async () => {
  await healthy();
  env.EMAIL.send = () => new Promise(() => {});
  mock.timers.tick(6 * 60_000);
  const running = check();
  // Let the run reach the send before its timeout passes.
  await new Promise(setImmediate);
  mock.timers.tick(20_000);
  await running;
  assert.equal(env.DB.state.alarm_at, null);
  assert.equal(env.DB.state.email_ok, 0);
  assert.ok(logs.includes("alarm email failed: TIMEOUT"));

  env.EMAIL.send = accept;
  await run(1, { signals: false });
  assert.deepEqual(subjects(), ["Homelab is silent"]);
});

test("a test email goes out every seven days", async () => {
  await healthy();
  await run(7 * 24 * 60 - 1, { signals: true });
  assert.deepEqual(sent, []);
  await run(60, { signals: true });
  assert.deepEqual(subjects(), ["Homelab alarm test"]);
});

test("a rejected test email fails signals until a retry succeeds", async () => {
  env.EMAIL.send = mock.fn(reject("E_RECIPIENT_SUPPRESSED"));
  await signal();
  await check();
  assert.equal((await signal()).status, 503);
  await run(59, { signals: true });
  assert.equal(env.EMAIL.send.mock.callCount(), 1);
  env.EMAIL.send = accept;
  await run(1, { signals: true });
  assert.deepEqual(subjects(), ["Homelab alarm test"]);
  assert.equal((await signal()).status, 204);
});

test("a failed alarm that signals overtake is followed by a test email", async () => {
  await healthy();
  await run(60, { signals: true });
  env.EMAIL.send = reject("E_INTERNAL_SERVER_ERROR");
  await run(7, { signals: false });
  assert.equal((await signal()).status, 503);
  env.EMAIL.send = accept;
  await run(1, { signals: true });
  assert.deepEqual(subjects(), ["Homelab alarm test"]);
  assert.equal((await signal()).status, 204);
});

test("signals fail while the silence check is not running", async () => {
  assert.equal((await signal()).status, 503);
  await check();
  assert.equal((await signal()).status, 204);
  mock.timers.tick(10 * 60_000);
  assert.equal((await signal()).status, 204);
  mock.timers.tick(1);
  assert.equal((await signal()).status, 503);
  assert.equal(env.DB.state.last_signal, START + 10 * 60_000 + 1);
});

test("a database that refuses writes sends no email", async () => {
  await healthy();
  mock.timers.tick(10 * 60_000);
  env.DB.database.exec("PRAGMA query_only = ON");
  await assert.rejects(check());
  assert.deepEqual(sent, []);
});

test("logs contain neither the token nor an address", async () => {
  await healthy();
  env.EMAIL.send = reject("E_RECIPIENT_NOT_ALLOWED");
  await run(10, { signals: false });
  assert.ok(logs.includes("alarm email failed: E_RECIPIENT_NOT_ALLOWED"));
  assert.doesNotMatch(logs.join("\n"), /@|test-token/);
});

test("the module exports only its handlers", async () => {
  const module = await import("../../terraform/modules/cloudflare/heartbeat/worker.mjs");
  assert.deepEqual(Object.keys(module), ["default"]);
});
