import { spawn, execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const HARNESS = path.join(ROOT, "scripts", "latency.html");
const CHART_LIB = path.join(
  ROOT,
  "ui",
  "node_modules",
  "lightweight-charts",
  "dist",
  "lightweight-charts.standalone.production.js",
);
const APP_DATA = path.join(process.env.APPDATA ?? "", "com.tdprt.desktop");
const MINUTES = 15;
const CHROME_PORTS = [9333, 9334, 9335];
const SYMBOL = "SPY";

function log(message) {
  console.log(message);
}

function envFile(file) {
  if (!fs.existsSync(file)) return {};
  const values = {};
  for (const line of fs.readFileSync(file, "utf8").split(/\r?\n/)) {
    if (!line || line.startsWith("#") || !line.includes("=")) continue;
    const index = line.indexOf("=");
    values[line.slice(0, index).trim()] = line.slice(index + 1).trim();
  }
  return values;
}

function loadKeys() {
  const secretsPath = path.join(APP_DATA, "TDPRT-data", "secrets.json");
  if (fs.existsSync(secretsPath)) {
    try {
      const saved = JSON.parse(fs.readFileSync(secretsPath, "utf8"));
      if (saved.key_id && saved.secret) {
        return { key: saved.key_id, secret: saved.secret, paper: saved.paper !== false };
      }
    } catch {
      // fall through to environment and .env
    }
  }

  const fromEnv = {
    key: process.env.ALPACA_API_KEY ?? "",
    secret: process.env.ALPACA_API_SECRET ?? "",
    paper: (process.env.ALPACA_PAPER ?? "true").toLowerCase() !== "false",
  };
  if (fromEnv.key && fromEnv.secret) return fromEnv;

  const fromFile = envFile(path.join(APP_DATA, ".env"));
  if (fromFile.ALPACA_API_KEY && fromFile.ALPACA_API_SECRET) {
    return {
      key: fromFile.ALPACA_API_KEY,
      secret: fromFile.ALPACA_API_SECRET,
      paper: (fromFile.ALPACA_PAPER ?? "true").toLowerCase() !== "false",
    };
  }
  return null;
}

async function marketClock(keys) {
  const base = keys.paper ? "https://paper-api.alpaca.markets" : "https://api.alpaca.markets";
  const response = await fetch(`${base}/v2/clock`, {
    headers: {
      "APCA-API-KEY-ID": keys.key,
      "APCA-API-SECRET-KEY": keys.secret,
    },
  });
  if (!response.ok) {
    throw new Error(`Alpaca clock check failed (${response.status}). Check the saved paper key.`);
  }
  return response.json();
}

function percentile(values, p) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(
    sorted.length - 1,
    Math.max(0, Math.ceil((p / 100) * sorted.length) - 1),
  );
  return sorted[index];
}

function median(values) {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function summarize(values) {
  if (values.length === 0) return "no samples";
  return `min=${percentile(values, 0).toFixed(1)} median=${median(values).toFixed(1)} p95=${percentile(values, 95).toFixed(1)} max=${percentile(values, 100).toFixed(1)}`;
}

function processRunning(name) {
  try {
    const output = execFileSync("tasklist", ["/FI", `IMAGENAME eq ${name}`, "/NH"], {
      encoding: "utf8",
    });
    return output.toLowerCase().includes(name.toLowerCase());
  } catch {
    return false;
  }
}

function portFree(port) {
  return new Promise((resolve) => {
    const probe = net.createServer();
    probe.once("error", () => resolve(false));
    probe.once("listening", () => probe.close(() => resolve(true)));
    probe.listen(port, "127.0.0.1");
  });
}

async function firstFreePort() {
  for (const port of CHROME_PORTS) {
    if (await portFree(port)) return port;
  }
  throw new Error("No free browser debug port. Close other browser debugging sessions.");
}

function chromePath() {
  const candidates = [
    process.env.CHROME_PATH,
    path.join(process.env.ProgramFiles ?? "", "Google", "Chrome", "Application", "chrome.exe"),
    path.join(process.env["ProgramFiles(x86)"] ?? "", "Google", "Chrome", "Application", "chrome.exe"),
    path.join(process.env.ProgramFiles ?? "", "Microsoft", "Edge", "Application", "msedge.exe"),
    path.join(process.env["ProgramFiles(x86)"] ?? "", "Microsoft", "Edge", "Application", "msedge.exe"),
  ].filter(Boolean);
  return candidates.find((item) => fs.existsSync(item)) ?? null;
}

class Cdp {
  constructor(url) {
    this.id = 0;
    this.pending = new Map();
    this.socket = new WebSocket(url);
    this.ready = new Promise((resolve, reject) => {
      this.socket.onopen = resolve;
      this.socket.onerror = () => reject(new Error("Could not connect to the browser debug port."));
    });
    this.socket.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (!message.id) return;
      const pending = this.pending.get(message.id);
      if (!pending) return;
      this.pending.delete(message.id);
      if (message.error) pending.reject(new Error(message.error.message));
      else pending.resolve(message.result);
    };
  }

  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.socket.send(JSON.stringify({ id, method, params }));
    });
  }

  close() {
    this.socket.close();
  }
}

async function debugPages(port) {
  const response = await fetch(`http://127.0.0.1:${port}/json/list`);
  if (!response.ok) throw new Error("Debug port did not answer.");
  return response.json();
}

async function waitForPage(port) {
  for (let attempt = 0; attempt < 80; attempt += 1) {
    try {
      const list = await debugPages(port);
      const page = list.find((item) => item.type === "page" && String(item.url).includes("latency.html"));
      if (page) return page;
    } catch {
      // browser is still starting
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error("The latency harness page did not open.");
}

async function waitFor(condition, timeoutMs, label) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    if (await condition()) return;
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`Timed out waiting for ${label}.`);
}

function stopTree(child) {
  if (!child?.pid) return;
  try {
    execFileSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
  } catch {
    // already stopped
  }
}

function startBackend(token, env, envPath) {
  const python = process.env.PYTHON ?? "python";
  const child = spawn(
    python,
    ["-m", "backend.spike_server", "--token", token, "--env-file", envPath],
    { cwd: ROOT, env, stdio: ["ignore", "pipe", "pipe"] },
  );
  let stderr = "";
  child.stderr.on("data", (chunk) => {
    stderr += chunk.toString();
  });
  const ready = new Promise((resolve, reject) => {
    let output = "";
    const timer = setTimeout(() => reject(new Error(`Backend did not start. ${stderr}`)), 20000);
    child.stdout.on("data", (chunk) => {
      output += chunk.toString();
      const match = output.match(/PORT=(\d+)/);
      if (!match) return;
      clearTimeout(timer);
      resolve(Number(match[1]));
    });
    child.on("exit", (code) => {
      clearTimeout(timer);
      reject(new Error(`Backend exited (${code}). ${stderr}`));
    });
  });
  return { child, ready };
}

function startHarness(port, token) {
  if (!fs.existsSync(HARNESS)) throw new Error(`Harness page not found: ${HARNESS}`);
  if (!fs.existsSync(CHART_LIB)) throw new Error("Lightweight Charts is not installed.");
  const html = fs.readFileSync(HARNESS);
  const library = fs.readFileSync(CHART_LIB);
  const server = http.createServer((request, response) => {
    const url = new URL(request.url ?? "/", "http://127.0.0.1");
    if (url.pathname === "/config") {
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(JSON.stringify({ port, token }));
      return;
    }
    if (url.pathname === "/lightweight-charts.js") {
      response.writeHead(200, { "Content-Type": "text/javascript" });
      response.end(library);
      return;
    }
    if (url.pathname === "/" || url.pathname === "/scripts/latency.html") {
      response.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
      response.end(html);
      return;
    }
    response.writeHead(404);
    response.end("not found");
  });
  return new Promise((resolve, reject) => {
    server.once("error", (error) => {
      if (error.code === "EADDRINUSE") {
        reject(new Error("Port 1420 is busy. Stop Vite or the TDPRT app and retry."));
      } else {
        reject(error);
      }
    });
    server.listen(1420, "127.0.0.1", () => resolve(server));
  });
}

async function main() {
  const selfCheck = process.argv.includes("--self-check");
  const chrome = chromePath();
  if (!chrome) throw new Error("Chrome or Edge was not found. Set CHROME_PATH.");
  if (processRunning("tdprt.exe")) {
    throw new Error("TDPRT is running. Quit it first so Alpaca allows one stream.");
  }

  let keys = null;
  if (!selfCheck) {
    keys = loadKeys();
    if (!keys) {
      throw new Error("No Alpaca paper key found. Save it in Settings, .env, or the environment.");
    }
    if (!keys.paper) {
      throw new Error("Saved Alpaca key is not a paper key. Paper only.");
    }
    const clock = await marketClock(keys);
    if (!clock.is_open) {
      log(`Market closed. Next open: ${clock.next_open ?? "unknown"}. Nothing measured.`);
      process.exitCode = 2;
      return;
    }
  }

  const token = randomBytes(16).toString("hex");
  const env = { ...process.env, ALPACA_SYMBOL: SYMBOL, ALPACA_PAPER: "true" };
  const tempDir = selfCheck ? fs.mkdtempSync(path.join(os.tmpdir(), "tdprt-latency-")) : null;
  if (selfCheck) {
    env.ALPACA_API_KEY = "";
    env.ALPACA_API_SECRET = "";
    env.TDPRT_DATA_DIR = tempDir;
  } else {
    env.ALPACA_API_KEY = keys.key;
    env.ALPACA_API_SECRET = keys.secret;
  }

  const envPath = selfCheck ? path.join(tempDir, ".env") : path.join(APP_DATA, ".env");
  const backend = startBackend(token, env, envPath);
  let server = null;
  let browser = null;
  let cdp = null;
  try {
    const port = await backend.ready;
    server = await startHarness(port, token);
    const debugPort = await firstFreePort();
    const profile = fs.mkdtempSync(path.join(os.tmpdir(), "tdprt-chrome-"));
    browser = spawn(
      chrome,
      [
        "--headless=new",
        `--remote-debugging-port=${debugPort}`,
        `--user-data-dir=${profile}`,
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        "--window-size=1200,800",
        "http://127.0.0.1:1420/scripts/latency.html",
      ],
      { stdio: "ignore" },
    );

    const page = await waitForPage(debugPort);
    cdp = new Cdp(page.webSocketDebuggerUrl);
    await cdp.send("Runtime.enable");
    await waitFor(
      async () => {
        const result = await cdp.send("Runtime.evaluate", {
          expression: "Array.isArray(window.__latency)",
          returnByValue: true,
        });
        return Boolean(result.result?.value);
      },
      15000,
      "the latency harness",
    );

    const seconds = selfCheck ? 8 : MINUTES * 60;
    log(selfCheck ? "Self-check: simulated stream for 8 seconds." : `Measuring SPY paper stream for ${MINUTES} minutes.`);
    const started = Date.now();
    let lastSeen = 0;
    while (Date.now() - started < seconds * 1000) {
      await new Promise((resolve) => setTimeout(resolve, 5000));
      const result = await cdp.send("Runtime.evaluate", {
        expression: "JSON.stringify({ count: window.__latency?.length ?? 0, error: window.__error ?? '' })",
        returnByValue: true,
      });
      const state = JSON.parse(result.result?.value ?? "{}");
      if (state.error) throw new Error(`Harness error: ${state.error}`);
      if (!selfCheck && state.count !== lastSeen) {
        log(`Trades recorded: ${state.count}`);
        lastSeen = state.count;
      }
    }

    const result = await cdp.send("Runtime.evaluate", {
      expression: "JSON.stringify(window.__latency ?? [])",
      returnByValue: true,
    });
    const samples = JSON.parse(result.result?.value ?? "[]");
    const receipt = samples.map((item) => item.receipt);
    const draw = samples.map((item) => item.draw);
    const trades = samples.length ? samples[samples.length - 1].tradeCount : 0;

    if (selfCheck) {
      if (samples.length === 0) throw new Error("Self-check received no simulated trades.");
      log(`Self-check ok: ${samples.length} samples, trade-to-receipt ${summarize(receipt)} ms, receipt-to-draw ${summarize(draw)} ms.`);
      return;
    }

    const date = new Date().toISOString().slice(0, 10);
    const file = path.join(ROOT, `latency-${date}.txt`);
    const lines = [
      "TDPRT 0b latency",
      `Date: ${date}`,
      `Market: paper, ${SYMBOL}, ${MINUTES} minutes`,
      `Trades: ${trades}`,
      `Trade-to-receipt ms: ${summarize(receipt)}`,
      `Receipt-to-draw ms: ${summarize(draw)}`,
      "Harness: headless Chrome + Lightweight Charts (same chart library as the app)",
    ];
    fs.writeFileSync(file, `${lines.join("\n")}\n`, "utf8");
    log(`Wrote ${file}`);
    log(lines.slice(3).join("\n"));
    if (trades === 0) process.exitCode = 3;
  } finally {
    if (cdp) {
      try {
        await cdp.send("Browser.close");
      } catch {
        // fall through to taskkill
      }
      cdp.close();
    }
    stopTree(browser);
    if (server) server.close();
    stopTree(backend.child);
    if (tempDir) fs.rmSync(tempDir, { recursive: true, force: true });
  }
}

main().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
