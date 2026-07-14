let bundle = null;

const $ = (id) => document.getElementById(id);

function getToken() {
  const m = document.querySelector('meta[name="ultra-plan-token"]');
  return m ? m.getAttribute("content") : "";
}

async function serverError(r) {
  // Pull the server's friendly `{"error": ...}` message out of a non-2xx
  // response, falling back to the HTTP status if the body isn't JSON.
  try {
    const data = await r.json();
    if (data && data.error) return data.error;
  } catch {
    /* body wasn't JSON — fall through to the status line */
  }
  return `HTTP ${r.status} ${r.statusText}`.trim();
}

async function load() {
  try {
    const r = await fetch("/bundle");
    if (!r.ok) {
      setStatus("failed to load bundle: " + (await serverError(r)), true);
      return;
    }
    bundle = await r.json();
    render();
  } catch (e) {
    setStatus("could not reach the review server: " + e.message, true);
  }
}

function render() {
  $("task").textContent = bundle.task || "";
  renderItems("skills", bundle.skills || [], skillFields);
  renderItems("tools", bundle.tools || [], toolFields);
  $("perms").value = JSON.stringify(bundle.permissions || {}, null, 2);
  $("plan").value = bundle.plan_markdown || "";
  $("recs").value = bundle.prompt_recommendations || "";
  $("outcome").value = bundle.expected_outcome || "";
  updateMeta();
}

function updateMeta() {
  const skills = bundle.skills || [];
  const tools = bundle.tools || [];
  const skillsOn = skills.filter((s) => s.enabled !== false).length;
  const toolsOn = tools.filter((t) => t.enabled !== false).length;
  $("skills-meta").textContent = skills.length ? `${skillsOn}/${skills.length} enabled` : "none";
  $("tools-meta").textContent = tools.length ? `${toolsOn}/${tools.length} enabled` : "none";
  const planLines = ($("plan").value.match(/\n/g) || []).length + ($("plan").value ? 1 : 0);
  const recsLines = ($("recs").value.match(/\n/g) || []).length + ($("recs").value ? 1 : 0);
  const outcomeLines = ($("outcome").value.match(/\n/g) || []).length + ($("outcome").value ? 1 : 0);
  $("plan-meta").textContent = planLines ? `${planLines} lines` : "empty";
  $("recs-meta").textContent = recsLines ? `${recsLines} lines` : "empty";
  $("outcome-meta").textContent = outcomeLines ? `${outcomeLines} lines` : "empty";
}

const skillFields = ["name", "source_url", "origin", "install", "rationale"];
const toolFields = ["name", "kind", "source_url", "install", "auth", "rationale", "command", "url"];

function renderItems(kind, items, fields) {
  const container = $(kind);
  container.innerHTML = "";
  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "empty";
    empty.textContent = `No ${kind}.`;
    container.append(empty);
    return;
  }
  items.forEach((item) => {
    if (item.enabled === undefined) item.enabled = true;
    const card = document.createElement("details");
    card.className = "card" + (item.enabled ? "" : " disabled");

    const summary = document.createElement("summary");
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    toggle.checked = item.enabled;
    toggle.onclick = (e) => e.stopPropagation();
    toggle.onchange = () => {
      item.enabled = toggle.checked;
      card.classList.toggle("disabled", !item.enabled);
      updateMeta();
    };
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = item.name || "(unnamed)";
    const sub = document.createElement("span");
    sub.className = "sub";
    sub.textContent = item.kind || item.origin || item.rationale || "";
    summary.append(toggle, name, sub);
    card.append(summary);

    const body = document.createElement("div");
    body.className = "card-body";
    fields.forEach((f) => {
      const row = document.createElement("label");
      row.className = "field";
      row.textContent = f;
      const multiline = f === "rationale" || f === "install" || f === "command";
      const input = document.createElement(multiline ? "textarea" : "input");
      if (f === "command") {
        // command is an argv array; edit it as JSON so multi-word args survive.
        input.value = item.command == null ? "" : JSON.stringify(item.command);
        input.placeholder = '["npx","-y","@scope/server"]';
      } else {
        input.value = item[f] == null ? "" : item[f];
      }
      input.oninput = () => {
        if (f === "command") {
          const raw = input.value.trim();
          if (raw === "") {
            delete item.command;
          } else {
            // Leave invalid JSON as a string; schema validation flags it on confirm.
            try { item.command = JSON.parse(raw); } catch { item.command = raw; }
          }
        } else if (f === "url") {
          // Empty url must be absent, not "", so it isn't treated as a remote server.
          if (input.value.trim() === "") delete item.url;
          else item.url = input.value;
        } else {
          item[f] = input.value;
        }
        if (f === "name") name.textContent = input.value || "(unnamed)";
        if (f === "kind" || f === "origin" || f === "rationale") {
          sub.textContent = item.kind || item.origin || item.rationale || "";
        }
      };
      row.append(input);
      body.append(row);
    });
    card.append(body);
    container.append(card);
  });
}

function collect() {
  try {
    bundle.permissions = JSON.parse($("perms").value);
  } catch (e) {
    setStatus("permissions JSON invalid: " + e.message, true);
    throw e;
  }
  bundle.plan_markdown = $("plan").value;
  bundle.prompt_recommendations = $("recs").value;
  bundle.expected_outcome = $("outcome").value;
  return bundle;
}

function setStatus(msg, err) {
  const el = $("status");
  el.textContent = msg;
  el.className = err ? "err" : "ok";
}

// Slightly above the agent's *default* 1800s subprocess timeout, so the
// server's own timeout produces the error rather than a premature client-side
// abort. If the server timeout is raised past this (ULTRA_PLAN_TIMEOUT), a
// long re-plan can abort here while still succeeding server-side — a page
// reload would then show the revised bundle.
const REPLAN_TIMEOUT_MS = 1830 * 1000;

function setBusy(busy) {
  ["confirm", "save-draft", "replan-submit", "expand-all", "collapse-all"].forEach((id) => {
    const el = $(id);
    if (el) el.disabled = busy;
  });
  const fb = $("feedback");
  if (fb) fb.disabled = busy;
}

$("confirm").onclick = async () => {
  let b;
  try {
    b = collect();
  } catch {
    // collect() already surfaced the error (e.g. invalid permissions JSON).
    return;
  }
  try {
    const r = await fetch("/confirm", {
      method: "POST",
      headers: { "X-Ultra-Plan-Token": getToken(), "Content-Type": "application/json" },
      body: JSON.stringify(b),
    });
    if (r.ok) {
      setStatus("confirmed — artifacts written, server exiting", false);
    } else {
      setStatus("confirm failed: " + (await serverError(r)), true);
    }
  } catch (e) {
    setStatus("confirm failed: could not reach the review server: " + e.message, true);
  }
};

$("save-draft").onclick = async () => {
  let b;
  try {
    b = collect();
  } catch {
    // collect() already surfaced the error (e.g. invalid permissions JSON).
    return;
  }
  try {
    const r = await fetch("/bundle", {
      method: "PUT",
      headers: { "X-Ultra-Plan-Token": getToken(), "Content-Type": "application/json" },
      body: JSON.stringify(b),
    });
    if (r.ok) {
      setStatus("draft saved — bundle.json updated, server still running", false);
    } else {
      setStatus("save failed: " + (await serverError(r)), true);
    }
  } catch (e) {
    setStatus("save failed: could not reach the review server: " + e.message, true);
  }
};

$("replan-submit").onclick = async () => {
  const feedback = $("feedback").value.trim();
  if (!feedback) {
    setStatus("enter feedback describing the changes you want", true);
    return;
  }
  // Persist any in-progress edits first so the re-plan sees them, not a stale
  // bundle.json. collect() surfaces its own error (e.g. invalid permissions).
  let b;
  try {
    b = collect();
  } catch {
    return;
  }
  setBusy(true);
  setStatus("re-planning — the agent may take a few minutes…", false);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REPLAN_TIMEOUT_MS);
  const headers = { "X-Ultra-Plan-Token": getToken(), "Content-Type": "application/json" };
  try {
    const save = await fetch("/bundle", {
      method: "PUT",
      headers,
      body: JSON.stringify(b),
      signal: controller.signal,
    });
    if (!save.ok) {
      setStatus("re-plan aborted — could not save current edits: " + (await serverError(save)), true);
      return;
    }
    const r = await fetch("/replan", {
      method: "POST",
      headers,
      body: JSON.stringify({ feedback }),
      signal: controller.signal,
    });
    if (r.ok) {
      bundle = await r.json();
      render();
      $("feedback").value = "";
      setStatus("bundle revised from your feedback — review and confirm", false);
    } else {
      setStatus("re-plan failed: " + (await serverError(r)), true);
    }
  } catch (e) {
    if (e.name === "AbortError") {
      setStatus("re-plan timed out — try again or narrow the feedback", true);
    } else {
      setStatus("re-plan failed: could not reach the review server: " + e.message, true);
    }
  } finally {
    clearTimeout(timer);
    setBusy(false);
  }
};

$("expand-all").onclick = () => {
  document.querySelectorAll("details").forEach((d) => (d.open = true));
};
$("collapse-all").onclick = () => {
  document.querySelectorAll("details").forEach((d) => (d.open = false));
};

["plan", "recs", "outcome"].forEach((id) => {
  document.addEventListener("input", (e) => {
    if (e.target && e.target.id === id) updateMeta();
  });
});

load();
