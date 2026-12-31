// Light and Switch Queue panel + Lovelace card.
// Panel: sidebar "Light Queue". Card: type: custom:light-and-switch-queue-card
// Shows the queue in execution order (with each entry's age in seconds)
// and the recent history; refreshes itself every second.
class LightAndSwitchQueuePanel extends HTMLElement {
  set hass(hass) {
    this._hass = hass;
    if (!this._loaded) {
      this._loaded = true;
      this._render();
      this._load();
      this._timer = setInterval(() => this._load(), 1000);
    }
  }
  disconnectedCallback() {
    if (this._timer) { clearInterval(this._timer); this._timer = null; }
    this._loaded = false;
  }
  async _call(service, data) {
    const r = await this._hass.callService(
      "light_and_switch_queue", service, data || {}, undefined, true, true);
    return r.response;
  }
  async _load() {
    if (!this._hass) return;
    try {
      this._data = await this._call("get_queue", {});
      this._error = null;
    } catch (e) {
      this._error = "Could not load the queue: " + (e.message || e);
    }
    this._draw();
  }
  _friendly(entityId) {
    const state = this._hass && this._hass.states[entityId];
    const name = state && state.attributes && state.attributes.friendly_name;
    return name ? `${name} (${entityId})` : entityId;
  }
  _age(entry) {
    const queued = Date.parse(entry.queued_at);
    if (isNaN(queued)) return entry.age_seconds != null ? entry.age_seconds + "s" : "—";
    return Math.max(0, Math.floor((Date.now() - queued) / 1000)) + "s";
  }
  _actionLabel(entry, includeBrightness = false) {
    if (entry.kind === "refresh" || entry.action === "refresh") return "Refresh Z-Wave values";
    if (entry.action !== "turn_on") return "Turn off";
    // History has no Brightness column, so lights show it here.
    if (includeBrightness && entry.brightness_pct != null) {
      return "Turn on (" + entry.brightness_pct + "%)";
    }
    return "Turn on";
  }
  _when(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });
  }
  _render() {
    this.innerHTML = `
    <style>
      .wrap{max-width:900px;margin:0 auto;padding:16px;font-family:var(--paper-font-body1_-_font-family,Roboto,sans-serif);color:var(--primary-text-color)}
      h1{font-size:22px;margin:8px 0}
      .card{background:var(--card-background-color,#fff);border-radius:12px;padding:16px;margin:12px 0;box-shadow:var(--ha-card-box-shadow,0 2px 6px rgba(0,0,0,.15))}
      button{padding:8px 14px;margin:4px;border:0;border-radius:8px;background:var(--primary-color,#03a9f4);color:#fff;cursor:pointer;font-size:14px}
      button.danger{background:var(--error-color,#db4437)}
      button.secondary{background:var(--secondary-background-color,#e0e0e0);color:var(--primary-text-color)}
      table{width:100%;border-collapse:collapse}
      th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--divider-color,#eee);font-size:14px}
      tr.active td{font-weight:600;background:var(--secondary-background-color,#f5f5f5)}
      .banner{border-radius:8px;padding:10px 14px;margin:12px 0;font-weight:600}
      .paused{background:var(--warning-color,#ff9800);color:#000}
      .err{color:var(--error-color,#db4437);white-space:pre-wrap}
      .muted{color:var(--secondary-text-color,#727272);font-size:13px}
    </style>
    <div class="wrap">
      <h1>Light and Switch Queue</h1>
      <div id="banner"></div>
      <div class="card">
        <button id="refresh" class="secondary">Refresh</button>
        <button id="pause"></button>
        <button id="clear" class="danger">Clear queue</button>
        <span id="summary" class="muted"></span>
      </div>
      <div class="card"><div id="queue"></div></div>
      <div class="card"><h3>History</h3>
        <label>Entity <select id="history-filter"><option value="">All entities</option></select></label>
        <span id="history-count" class="muted"></span>
        <button id="clear-history" class="danger">Clear history</button>
        <div id="history"></div></div>
      <div class="card"><div id="last" class="muted"></div></div>
    </div>`;
    this.querySelector("#refresh").onclick = async () => {
      this._data = await this._call("refresh_queue", {});
      this._draw();
    };
    this.querySelector("#pause").onclick = async () => {
      const paused = this._data && this._data.paused;
      this._data = await this._call(paused ? "resume_queue" : "pause_queue", {});
      this._draw();
    };
    this.querySelector("#clear").onclick = async () => {
      if (!confirm("Remove every pending entry from the queue?")) return;
      this._data = await this._call("clear_queue", {});
      this._draw();
    };
    this.querySelector("#history-filter").onchange = (event) => {
      this._historyFilter = event.target.value;
      this._draw();
    };
    this.querySelector("#clear-history").onclick = async () => {
      if (!confirm("Clear the queue history?")) return;
      this._data = await this._call("clear_history", {});
      this._draw();
    };
  }
  _row(cells, className) {
    const tr = document.createElement("tr");
    if (className) tr.className = className;
    for (const text of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      tr.append(td);
    }
    return tr;
  }
  _draw() {
    const banner = this.querySelector("#banner");
    const box = this.querySelector("#queue");
    const summary = this.querySelector("#summary");
    const last = this.querySelector("#last");
    const pauseBtn = this.querySelector("#pause");
    if (!box) return;
    if (this._error) {
      banner.innerHTML = "";
      box.innerHTML = "";
      const p = document.createElement("p");
      p.className = "err";
      p.textContent = this._error;
      box.append(p);
      return;
    }
    const data = this._data || {};
    const queue = data.queue || [];
    pauseBtn.textContent = data.paused ? "Resume processing" : "Pause (test mode)";
    banner.innerHTML = "";
    if (data.blocked_entities && data.blocked_entities.length) {
      const div = document.createElement("div");
      div.className = "banner paused";
      div.textContent = "Blocked after a failed Z-Wave refresh (downstream entries skipped until the queue completes): " +
        data.blocked_entities.map((e) => this._friendly(e)).join(", ");
      banner.append(div);
    }
    if (data.paused) {
      const div = document.createElement("div");
      div.className = "banner paused";
      div.textContent = "Test mode: processing is paused — entries accumulate in the queue and nothing executes until you resume.";
      banner.append(div);
    }
    summary.textContent =
      ` ${data.queue_length || 0} operation(s) remaining` +
      (data.processing ? ", one executing now" : "") + ".";
    box.innerHTML = "";
    if (!data.active && !queue.length) {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "The queue is empty.";
      box.append(p);
    } else {
      const table = document.createElement("table");
      const head = document.createElement("tr");
      for (const text of ["#", "Entity", "Action", "Brightness", "Retry", "Queued", "Age"]) {
        const th = document.createElement("th");
        th.textContent = text;
        head.append(th);
      }
      table.append(head);
      const describe = (entry) => [
        this._friendly(entry.entity_id),
        this._actionLabel(entry),
        entry.brightness_pct != null ? entry.brightness_pct + "%" : "—",
        String(entry.retry != null ? entry.retry : 0),
        this._when(entry.queued_at),
        this._age(entry),
      ];
      if (data.active) table.append(this._row(["▶", ...describe(data.active)], "active"));
      queue.forEach((entry, i) => table.append(this._row([String(i + 1), ...describe(entry)])));
      box.append(table);
    }
    const lines = [];
    if (data.last_completed) {
      const e = data.last_completed;
      lines.push(`Last completed: ${this._friendly(e.entity_id)} ${e.action} at ${this._when(e.completed_at)}`);
    }
    if (data.last_error) {
      const e = data.last_error;
      lines.push(`Last error: ${this._friendly(e.entity_id)} ${e.action} — ${e.error} (${this._when(e.failed_at)})`);
    }
    last.textContent = lines.join("\n") || "Nothing has run yet.";
    last.style.whiteSpace = "pre-wrap";
    const historyBox = this.querySelector("#history");
    if (historyBox) {
      historyBox.innerHTML = "";
      const allHistory = (data.history || []).slice().reverse();
      // Keep the entity filter's options in step with the history,
      // preserving the current selection across refreshes.
      const filterSelect = this.querySelector("#history-filter");
      if (filterSelect) {
        const entities = [...new Set(allHistory.map((e) => e.entity_id))].sort();
        const wanted = entities.join("\n");
        if (filterSelect.dataset.entities !== wanted) {
          filterSelect.dataset.entities = wanted;
          const selected = this._historyFilter || "";
          filterSelect.innerHTML = "";
          const all = document.createElement("option");
          all.value = "";
          all.textContent = "All entities";
          filterSelect.append(all);
          for (const entityId of entities) {
            const option = document.createElement("option");
            option.value = entityId;
            option.textContent = `${this._friendly(entityId)} (${entityId})`;
            filterSelect.append(option);
          }
          filterSelect.value = entities.includes(selected) ? selected : "";
          this._historyFilter = filterSelect.value;
        }
      }
      const history = this._historyFilter
        ? allHistory.filter((e) => e.entity_id === this._historyFilter)
        : allHistory;
      const count = this.querySelector("#history-count");
      if (count) {
        count.textContent = allHistory.length
          ? `Showing ${history.length} of ${allHistory.length}`
          : "";
      }
      if (!history.length) {
        const p = document.createElement("p");
        p.className = "muted";
        p.textContent = allHistory.length ? "No history for this entity." : "Nothing has run yet.";
        historyBox.append(p);
      } else {
        const table = document.createElement("table");
        const head = document.createElement("tr");
        for (const text of ["Finished", "Entity", "Action", "Outcome", "Retry", "Queue wait (ms)", "Run (ms)", "Detail"]) {
          const th = document.createElement("th");
          th.textContent = text;
          head.append(th);
        }
        table.append(head);
        for (const entry of history) {
          table.append(this._row([
            this._when(entry.finished_at),
            this._friendly(entry.entity_id),
            this._actionLabel(entry, true),
            entry.outcome || "",
            String(entry.retry != null ? entry.retry : 0),
            entry.queue_wait_ms != null ? String(entry.queue_wait_ms) : "—",
            entry.run_ms != null ? String(entry.run_ms) : "—",
            entry.error || entry.reason || entry.detail || "",
          ]));
        }
        historyBox.append(table);
      }
    }
  }
}
customElements.define("light-and-switch-queue-panel", LightAndSwitchQueuePanel);
class LightAndSwitchQueueCard extends LightAndSwitchQueuePanel {
  setConfig() {}
  getCardSize() { return 6; }
}
customElements.define("light-and-switch-queue-card", LightAndSwitchQueueCard);
window.customCards = window.customCards || [];
window.customCards.push({
  type: "light-and-switch-queue-card",
  name: "Light and Switch Queue",
  description: "View the queued light/switch operations, pause (test mode), resume, refresh, or clear the queue.",
});
