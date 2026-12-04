"use strict";

const element = (id) => document.getElementById(id);
const timestamp = (value) => value ? new Date(value).toLocaleString() : "Unknown";

function renderRows(id, rows) {
  const body = element(id);
  body.replaceChildren(...rows.map((values) => {
    const row = document.createElement("tr");
    for (const value of values) {
      const cell = row.insertCell();
      cell.textContent = value;
    }
    return row;
  }));
}

function renderDiagnostics(data) {
  element("worker-capacity").textContent = `${data.running.length} of ${data.worker_capacity} workers active`;
  element("running-companies").textContent = data.running.length
    ? data.running.map((company) => company.name).join(", ")
    : "No companies are running.";
  renderRows("diagnostics-schedule", data.schedule.map((company) => [
    company.name, timestamp(company.eligible_at), timestamp(company.retry_at),
  ]));
  renderRows("diagnostics-checks", data.recent.map((check) => [
    check.name, check.status, timestamp(check.finished_at), check.http_attempts ?? "Unknown",
    check.elapsed_seconds == null ? "Unknown" : `${check.elapsed_seconds.toFixed(2)} s`, check.id,
  ]));
  element("empty-checks").hidden = data.recent.length > 0;
}

async function refreshDiagnostics() {
  const state = element("diagnostics-state");
  try {
    const response = await fetch("/api/diagnostics", {cache: "no-store", signal: AbortSignal.timeout(5000)});
    if (!response.ok) throw new Error("Diagnostics request failed");
    renderDiagnostics(await response.json());
    state.textContent = `Updated ${new Date().toLocaleTimeString()}`;
  } catch {
    state.textContent = "Could not refresh crawl status. Retrying…";
  } finally {
    window.setTimeout(refreshDiagnostics, 5000);
  }
}

refreshDiagnostics();
