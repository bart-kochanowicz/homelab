// Alarm for a silent homelab. Alertmanager posts a signal every minute; the
// scheduled run emails the operator when the signals stop and when they return.
// Workers treat every named export as an entrypoint, so export only the default.

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

const SILENCE_LIMIT = 5 * MINUTE;
const REMINDER_INTERVAL = DAY;
const TEST_INTERVAL = 7 * DAY;
const TEST_RETRY_INTERVAL = HOUR;
const CHECK_STALE_AFTER = 10 * MINUTE;
// Shorter than the interval between scheduled runs, so that they do not overlap.
const SEND_TIMEOUT = 20_000;
const MIN_TOKEN_LENGTH = 32;

const RUNBOOK =
  "https://github.com/bart-kochanowicz/homelab/blob/main/docs/security-runbook.md#outage-alarm";

// One row; times are epoch milliseconds. Signals write only last_signal and
// scheduled runs only the other columns, so they cannot overwrite each other.
const SCHEMA = `CREATE TABLE IF NOT EXISTS state (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  last_signal INTEGER,
  last_check INTEGER,
  silent_since INTEGER,
  recovered_at INTEGER,
  alarm_at INTEGER,
  test_at INTEGER,
  email_ok INTEGER NOT NULL DEFAULT 1
)`;

async function prepareState(db) {
  await db.batch([
    db.prepare(SCHEMA),
    db.prepare("INSERT OR IGNORE INTO state (id) VALUES (1)"),
  ]);
}

async function hasValidToken(request, token) {
  if (typeof token !== "string" || token.length < MIN_TOKEN_LENGTH) return false;
  const digest = async (text) =>
    new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
  const [actual, expected] = await Promise.all([
    digest(request.headers.get("Authorization") ?? ""),
    digest(`Bearer ${token}`),
  ]);
  // Compare every byte, so the time does not depend on where they differ.
  return expected.reduce((difference, byte, i) => difference | (byte ^ actual[i]), 0) === 0;
}

async function receiveSignal(request, env) {
  if (new URL(request.url).pathname !== "/signal" || request.method !== "POST") {
    return new Response(null, { status: 404 });
  }
  if (!(await hasValidToken(request, env.SIGNAL_TOKEN))) {
    return new Response(null, { status: 401 });
  }

  const now = Date.now();
  await prepareState(env.DB);
  const state = await env.DB.prepare(
    "UPDATE state SET last_signal = ? WHERE id = 1 RETURNING last_check, email_ok",
  )
    .bind(now)
    .first();

  // Alertmanager counts an error as a failed notification and alerts on it.
  if (state.last_check === null || now - state.last_check > CHECK_STALE_AFTER) {
    return new Response("The silence check is not running\n", { status: 503 });
  }
  if (!state.email_ok) {
    return new Response("The latest email was not accepted\n", { status: 503 });
  }
  return new Response(null, { status: 204 });
}

function formatTime(time) {
  return new Intl.DateTimeFormat("sv-SE", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: "Europe/Warsaw",
  }).format(time);
}

function formatDuration(milliseconds) {
  const minutes = Math.round(milliseconds / MINUTE);
  const hours = Math.floor(minutes / 60);
  return hours ? `${hours} h ${minutes % 60} min` : `${minutes} min`;
}

async function sendEmail(env, event, subject, lines) {
  let timer;
  try {
    await Promise.race([
      env.EMAIL.send({
        from: { name: "Homelab alarm", email: env.ALARM_SENDER },
        to: env.ALARM_RECIPIENT,
        subject,
        text: `${lines.join("\n")}\n`,
      }),
      new Promise((_, reject) => {
        timer = setTimeout(
          () => reject(Object.assign(new Error(), { code: "TIMEOUT" })),
          SEND_TIMEOUT,
        );
      }),
    ]);
    console.log(`${event} email accepted`);
    return true;
  } catch (error) {
    // The message can contain the recipient's address; the code cannot.
    console.error(`${event} email failed: ${error?.code ?? "UNKNOWN"}`);
    return false;
  } finally {
    clearTimeout(timer);
  }
}

function dueEmail(state, now) {
  const silence = now - state.last_signal;

  if (silence > SILENCE_LIMIT) {
    // Signals had returned, but the recovery email was never accepted.
    const isNewSilence = state.alarm_at === null || state.recovered_at !== null;
    if (!isNewSilence && now - state.alarm_at < REMINDER_INTERVAL) return null;
    const since = isNewSilence ? state.last_signal : state.silent_since;
    return {
      event: "alarm",
      subject: "Homelab is silent",
      lines: [
        `No signal from the homelab's alerting since ${formatTime(since)} (${formatDuration(now - since)}).`,
        "Its own alerts cannot reach you either.",
        "",
        `What to check: ${RUNBOOK}`,
      ],
      accepted: { alarm_at: now, silent_since: since, recovered_at: null },
    };
  }

  if (state.alarm_at !== null) {
    const recovered = state.recovered_at ?? state.last_signal;
    return {
      event: "recovery",
      subject: "Homelab is back",
      lines: [
        `Signals returned at ${formatTime(recovered)} after ${formatDuration(recovered - state.silent_since)} of silence.`,
        "Check Grafana for alerts that are still firing.",
      ],
      // Kept for a retry, so that a late email still states the right length.
      attempted: { recovered_at: recovered },
      accepted: { alarm_at: null, silent_since: null, recovered_at: null },
    };
  }

  // Any failed email needs a test, also an alarm that signals overtook.
  const interval = state.email_ok ? TEST_INTERVAL : TEST_RETRY_INTERVAL;
  if (state.test_at === null || now - state.test_at >= interval) {
    return {
      event: "test",
      subject: "Homelab alarm test",
      lines: [
        "The alarm for a silent homelab can reach you. This test repeats every seven days.",
      ],
      attempted: { test_at: now },
    };
  }
  return null;
}

async function updateState(db, values) {
  const columns = Object.keys(values);
  await db
    .prepare(`UPDATE state SET ${columns.map((name) => `${name} = ?`).join(", ")} WHERE id = 1`)
    .bind(...Object.values(values))
    .run();
}

async function checkSilence(env) {
  const now = Date.now();
  await prepareState(env.DB);
  const state = await env.DB.prepare("UPDATE state SET last_check = ? WHERE id = 1 RETURNING *")
    .bind(now)
    .first();

  // Alertmanager is not configured yet, or the database is new.
  if (state.last_signal === null) return;

  const email = dueEmail(state, now);
  if (!email) return;

  // Assume failure first: if this run dies, signals report it. A database that
  // refuses writes stops here instead of sending the same email every minute.
  await updateState(env.DB, { email_ok: 0, ...email.attempted });
  if (await sendEmail(env, email.event, email.subject, email.lines)) {
    await updateState(env.DB, { email_ok: 1, ...email.accepted });
  }
}

export default {
  fetch: receiveSignal,
  scheduled: (_controller, env) => checkSilence(env),
};
