import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT || 3000);
const HOST = "0.0.0.0";

const PREVIEW_HTML_PATH = path.join(__dirname, "preview.html");
const DEFAULT_BRAIN_PATH = path.join(__dirname, "agent_brain.default.json");
const LOGS_DIR_PATH = path.join(__dirname, "logs");

function locateLogFile() {
  const now = new Date();
  const yyyy = now.getFullYear();
  const mm = String(now.getMonth() + 1).padStart(2, "0");
  const dd = String(now.getDate()).padStart(2, "0");
  const todayStamp = `${yyyy}-${mm}-${dd}`;
  const defaultName = `debug-${todayStamp}.log`;
  const candidates = [
    path.join(LOGS_DIR_PATH, defaultName),
    path.join(LOGS_DIR_PATH, `${todayStamp}.log`),
  ];

  let chosen = null;
  for (const cand of candidates) {
    if (fs.existsSync(cand) && fs.statSync(cand).isFile()) {
      chosen = cand;
      break;
    }
  }

  if (!chosen && fs.existsSync(LOGS_DIR_PATH)) {
    try {
      const files = fs
        .readdirSync(LOGS_DIR_PATH)
        .filter((name) => name.toLowerCase().endsWith(".log"))
        .map((name) => {
          const full = path.join(LOGS_DIR_PATH, name);
          return { full, mtime: fs.statSync(full).mtimeMs };
        })
        .sort((a, b) => b.mtime - a.mtime);
      if (files.length > 0) {
        chosen = files[0].full;
      }
    } catch {
      // Ignore directory listing errors
    }
  }

  if (!chosen) {
    return {
      path: path.join(LOGS_DIR_PATH, defaultName),
      filename: defaultName,
      exists: false,
      content: "",
    };
  }

  let content = "";
  try {
    const raw = fs.readFileSync(chosen, "utf-8");
    content = raw.length > 65536 ? raw.slice(-65536) : raw;
  } catch {
    content = "";
  }
  return {
    path: chosen,
    filename: path.basename(chosen),
    exists: true,
    content,
  };
}

function readDefaultBrain() {
  try {
    const raw = fs.readFileSync(DEFAULT_BRAIN_PATH, "utf-8");
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed === "object") {
      return parsed;
    }
  } catch {
    // Fall through to embedded fallback schema
  }
  return {
    building_scores: {
      Castle: 10.0,
      Wall: 8.5,
      Academy: 8.0,
      "Spearmen Barracks": 7.5,
      "Cavalry Barracks": 7.5,
      "Bowmen Barracks": 7.5,
      "Shieldmen Barracks": 7.5,
      Hospital: 6.5,
      "Training Ground": 6.0,
      "Dragon Cave": 6.0,
      Warehouse: 4.0,
      Farm: 2.5,
      Sawmill: 2.5,
      Quarry: 2.5,
      "Iron Mine": 2.5,
    },
    task_scores: {
      "Alliance Help": 10.0,
      "Collect Troops": 9.5,
      "Train Troops": 9.0,
      "Academy Research": 8.5,
      "Heal Wounded": 8.0,
      "Resource Gathering": 7.5,
      "Gnome Hunting": 7.0,
    },
    prerequisites: {},
    cooldowns: {},
    active_timers: {},
    learned_events: [],
    vision_memory: {},
    stats: {
      upgrades_started: 0,
      troops_trained: 0,
      research_started: 0,
      healing_cycles: 0,
      resources_farmed: 0,
      gnomes_hunted: 0,
      cycles: 0,
    },
  };
}

function finishHeadOrBody(req, res, body) {
  if (req.method === "HEAD") {
    return res.end();
  }
  return res.end(body);
}

function sendJson(req, res, statusCode, payload) {
  const body = JSON.stringify(payload);
  res.writeHead(statusCode, {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
  });
  return finishHeadOrBody(req, res, body);
}

async function inspectLocalOllama() {
  try {
    const resp = await fetch("http://127.0.0.1:11434/api/tags", {
      signal: AbortSignal.timeout(800),
    });
    if (!resp.ok) {
      return { online: false, installed_models: [] };
    }
    const data = await resp.json();
    const models = Array.isArray(data?.models)
      ? data.models.map((m) => String(m?.name || "")).filter(Boolean)
      : [];
    return { online: true, installed_models: models };
  } catch {
    return { online: false, installed_models: [] };
  }
}

const server = http.createServer(async (req, res) => {
  const isRead = req.method === "GET" || req.method === "HEAD";
  const url = new URL(req.url || "/", `http://${req.headers.host || "localhost"}`);

  if (isRead && url.pathname === "/healthz") {
    return sendJson(req, res, 200, { ok: true, service: "ik-agent-preview" });
  }

  if (isRead && url.pathname === "/api/brain") {
    return sendJson(req, res, 200, readDefaultBrain());
  }

  if (isRead && url.pathname === "/api/ollama") {
    const status = await inspectLocalOllama();
    return sendJson(req, res, 200, status);
  }

  if (isRead && url.pathname === "/api/log-file") {
    return sendJson(req, res, 200, locateLogFile());
  }

  if (isRead && url.pathname === "/assets/ik_agent.png") {
    try {
      const iconBytes = fs.readFileSync(path.join(__dirname, "assets", "ik_agent.png"));
      res.writeHead(200, {
        "Content-Type": "image/png",
        "Cache-Control": "no-cache",
      });
      return finishHeadOrBody(req, res, iconBytes);
    } catch {
      res.writeHead(404);
      return res.end();
    }
  }

  if (isRead && (url.pathname === "/" || url.pathname === "/index.html")) {
    try {
      const html = fs.readFileSync(PREVIEW_HTML_PATH, "utf-8");
      res.writeHead(200, {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store",
      });
      return finishHeadOrBody(req, res, html);
    } catch {
      res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
      return finishHeadOrBody(req, res, "Preview file missing.");
    }
  }

  res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
  res.end(req.method === "HEAD" ? undefined : "Not Found");
});

server.listen(PORT, HOST, () => {
  console.log(`IK-Agent Control Panel preview listening on http://${HOST}:${PORT}`);
});
