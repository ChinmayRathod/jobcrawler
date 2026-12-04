"use strict";

const $ = (selector) => document.querySelector(selector);
const page = document.body.dataset.page;
const isAppliedPage = page === "applied";
const state = {company: "all", companies: [], jobs: [], undatedJobs: [], checks: [], latestChecks: [], counts: {}, active: null, view: "all", starting: false, error: null, feedback: null, timer: null, refreshId: 0, updating: new Set()};
const token = $('meta[name="local-token"]').content;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function api(path, options = {}) {
  const response = await fetch(path, {...options, headers: {"Content-Type": "application/json", "X-Local-Token": token, ...options.headers}});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "The application could not complete this request.");
  return data;
}

function date(value, withTime = false) {
  if (!value) return "Not provided";
  const parsed = new Date(/^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00+05:30` : value);
  if (Number.isNaN(parsed.getTime())) return "Not provided";
  return parsed.toLocaleDateString(undefined, {timeZone: "Asia/Kolkata", month: "short", day: "numeric", ...(withTime ? {hour: "numeric", minute: "2-digit"} : {year: "numeric"})});
}

function ago(value) {
  const minutes = Math.max(0, Math.floor((Date.now() - new Date(value).getTime()) / 60000));
  if (minutes < 1) return "Just now";
  if (minutes < 60) return `${minutes} min ago`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)} hr ago`;
  return date(value);
}

function latest() { return state.checks[0]; }
function companyName(id = state.company) { return state.companies.find((company) => company.id === id)?.name || id; }
function cooldown() {
  if (state.company === "all") return 0;
  return Math.max(0, ...state.checks.map((check) => check.retry_at ? Math.ceil((new Date(check.retry_at).getTime() - Date.now()) / 1000) : 0));
}

function renderButton() {
  const seconds = cooldown();
  const busy = state.starting || Boolean(state.active);
  $("#check-button").disabled = busy || seconds > 0;
  $("#company").disabled = state.starting;
  $("#check-button-text").textContent = busy ? "Checking for opportunities…" : seconds > 0 ? `Try again in ${seconds}s` : state.company === "all" ? "Check all companies" : "Check for new jobs";
}

function renderNotice() {
  const notice = $("#notice");
  const check = latest();
  notice.hidden = false;
  notice.className = "notice";
  if (state.error) {
    notice.classList.add("error");
    notice.textContent = state.error;
  } else if (state.feedback) {
    notice.textContent = state.feedback;
  } else if (isAppliedPage) {
    notice.hidden = true;
  } else if (state.active) {
    notice.classList.add("running");
    notice.textContent = state.active.company === "all"
      ? `Checking all companies · ${state.active.companies_done} of ${state.active.companies_total} finished. ${state.active.active_companies?.length ? `Now checking ${state.active.active_companies.map(companyName).join(", ")}. ` : ""}${state.active.checked} roles checked so far.`
      : `Checking ${companyName(state.active.company)} · ${state.active.checked} of up to ${state.active.max_jobs} roles checked. You can browse your saved jobs while this runs.`;
  } else if (!check) {
    notice.hidden = true;
  } else if (check.status === "interrupted") {
    notice.classList.add("error");
    notice.textContent = "The application stopped before the last check finished. Your saved jobs are still here. Start another check when you’re ready.";
  } else {
    const total = check.new_jobs.length;
    const counts = `${check.checked} checked · ${check.saved} saved · ${check.matched} matched · ${check.undated} undated · ${total} newly discovered matching ${total === 1 ? "job" : "jobs"}.`;
    const summary = check.status === "complete" ? "Check completed." : check.status === "partial" ? "The check only partly completed." : "The check couldn’t finish.";
    if (check.status !== "complete") notice.classList.add("error");
    else if (check.warnings?.length) notice.classList.add("warning");
    const errors = check.errors.map((error) => `${error.company ? companyName(error.company) + ": " : ""}${error.job_id ? `Job ${error.job_id}: ` : ""}${error.message}`);
    const warnings = (check.warnings || []).map((warning) => `Source warning — ${warning.company ? companyName(warning.company) + ": " : ""}${warning.message}`);
    notice.textContent = [`Latest check · ${date(check.started_at, true)}`, summary + " " + counts, ...new Set(errors), ...new Set(warnings)].join("\n");
  }
  if (check && !state.error && !state.feedback && !state.active && !isAppliedPage && !notice.hidden) {
    notice.textContent += check.since_date ? `\nEmployer-date cutoff for that check: ${date(check.since_date)} (inclusive).` : "\nThat check had no employer-date cutoff.";
    if (check.scan_limit_reached) notice.textContent += "\nScan limits reached; more jobs may exist beyond this check.";
    const continuing = (check.company_results || [check]).filter((result) => result.scan_progress?.remaining > 0);
    if (continuing.length) notice.textContent += `\n${continuing.map((result) => companyName(result.company)).join(", ")}: the next check for the same keywords and location continues the remaining candidates automatically.`;
  }
}

function renderStats() {
  const check = latest();
  $("#saved-count").textContent = state.jobs.length;
  $("#heading-count").textContent = state.jobs.length;
  $("#new-count").textContent = isAppliedPage ? state.counts.available || 0 : state.counts.new || 0;
  $("#new-note").textContent = isAppliedPage ? "Still in your opportunities" : !check ? "Your first check starts the collection" : check.status === "failed" ? "Latest check failed · results incomplete" : check.status === "running" ? "Check in progress" : "Unapplied jobs from each company’s latest check";
  $("#last-check").textContent = check ? ago(check.finished_at || check.started_at) : "Not yet";
  $("#last-note").textContent = check ? `${check.status === "complete" ? "Completed" : check.status[0].toUpperCase() + check.status.slice(1)} · ${check.checked} roles checked` : "Your next opportunity could be waiting";
  $("#new-tab-count").textContent = state.counts.new || 0;
  $("#undated-tab-count").textContent = state.counts.undated || 0;
  $("#undated-tab").hidden = isAppliedPage || !$("#since-date").value;
  if (!isAppliedPage) $("#date-summary").textContent = $("#since-date").value
    ? `${state.jobs.length} matching · ${state.counts.older || 0} older hidden · ${state.counts.undated || 0} without an employer date · ${state.counts.future || 0} future-dated hidden. Saved jobs are kept.`
    : "No date cutoff. All saved, unapplied jobs are included.";
}

function emptyList(title, description) {
  const empty = element("div", "empty-state");
  empty.append(element("span", "empty-icon", "◎"), element("h3", "", title), element("p", "", description));
  return empty;
}

function renderJobs() {
  const check = latest();
  const filter = $("#filter").value.trim().toLocaleLowerCase();
  const jobs = (state.view === "undated" ? state.undatedJobs : state.jobs).filter((job) => {
    const text = `${companyName(job.company)} ${job.title} ${job.locations.join(" ")} ${job.work_site || ""}`.toLocaleLowerCase();
    return (!filter || text.includes(filter)) && (["all", "undated"].includes(state.view) || (state.view === "new" ? job.is_new : job.in_latest_check));
  });
  const list = $("#job-list");
  list.replaceChildren();
  if (!jobs.length) {
    let title = "Your next chapter starts here.";
    let description = "Choose a company above and run your first check to build your collection.";
    if (isAppliedPage) { title = "No applied jobs here yet."; description = "Mark a job as applied in Opportunities to keep track of it here."; }
    if (filter) { title = "No saved jobs match your search."; description = "Try another company, title, location, or work-site keyword."; }
    else if (isAppliedPage) { /* Keep the applied empty state. */ }
    else if (state.view === "undated") { title = "No undated jobs in this collection."; description = "Jobs without a verified employer date appear here and do not qualify for recent-job alerts."; }
    else if ($("#since-date").value) { title = "No saved jobs match this date and view."; description = "Choose an earlier date, clear the date filter, or check the Employer date unavailable tab. A limited scan may not cover every vacancy."; }
    else if (state.view !== "all" && check?.status !== "complete") { title = "No results to show from this check yet."; description = "See the check status above. Your existing collection is under All saved."; }
    else if (state.view === "new") { title = "No new available jobs in the latest checks."; description = "Applied jobs are hidden here. Browse Matching opportunities or check again later."; }
    else if (check?.status === "failed") { title = "The company couldn’t be checked."; description = "See the reason above and try again later. A failed check doesn’t mean there are no jobs."; }
    else if (state.counts.applied > 0) { title = "No available jobs in this collection."; description = "Your applied jobs are on the Applied jobs page. Check again for new opportunities."; }
    else if (check?.status === "complete") { title = "No roles found for this search."; description = "Try broadening your job title or location, then check again."; }
    list.append(emptyList(title, description));
  }
  for (const job of jobs) {
    const entry = element("article", "job-entry");
    const row = element("button", "job-row");
    row.type = "button";
    row.setAttribute("aria-label", `View ${job.title} details`);
    const mark = element("span", "company-mark");
    mark.setAttribute("aria-hidden", "true");
    if (job.company === "microsoft") { for (let i = 0; i < 4; i++) mark.append(element("i")); }
    else { mark.classList.add("letter-mark"); mark.textContent = companyName(job.company).slice(0, 1); }
    const main = element("span", "job-main");
    const title = element("span", "job-title-line");
    title.append(element("span", "job-title", job.title));
    if (job.is_new && !isAppliedPage) title.append(element("span", "badge", "NEW"));
    const meta = element("span", "job-meta");
    for (const value of [companyName(job.company), job.locations.join(" · ") || "Location not listed", job.work_site, job.employment_type].filter(Boolean)) meta.append(element("span", "", value));
    const posted = job.posted_at || job.posted_on;
    const updated = job.employer_updated_at || job.employer_updated_on;
    const dates = element("span", "job-dates", `Posted by employer: ${date(posted)} · Updated by employer: ${date(updated)} · Updated here: ${date(job.updated_at)}${job.applied_at ? ` · Applied ${date(job.applied_at, true)}` : ""}`);
    main.append(title, meta, dates);
    row.append(mark, main, element("span", "row-arrow", "↗"));
    row.addEventListener("click", () => openJob(job));
    const appliedButton = element("button", "applied-button", isAppliedPage ? "Undo applied" : "Mark as applied");
    appliedButton.type = "button";
    appliedButton.setAttribute("aria-label", `${isAppliedPage ? "Undo applied for" : "Mark as applied:"} ${job.title} at ${companyName(job.company)}`);
    appliedButton.disabled = state.updating.has(job.id);
    appliedButton.addEventListener("click", () => markApplied(job, !isAppliedPage));
    entry.append(row, appliedButton);
    list.append(entry);
  }
  $("#heading-count").textContent = jobs.length;
  $("#list-count").textContent = `${jobs.length} ${jobs.length === 1 ? "opportunity" : "opportunities"}`;
}

function renderHistory() {
  const list = $("#history-list");
  list.replaceChildren();
  if (!state.checks.length) list.append(element("p", "history-empty", "No checks yet. Your recent searches will appear here."));
  for (const check of state.checks) {
    const row = element("div", "history-row");
    const main = element("div", "history-main");
    main.append(element("strong", "", `${companyName(check.company)} · ${check.query || "All roles"} · ${check.location || "Anywhere"}`), element("small", "", `${date(check.started_at, true)}${check.since_date ? ` · employer dates from ${date(check.since_date)}` : " · no date cutoff"} · up to ${check.max_jobs} jobs${check.company === "all" ? " per company" : ""}`));
    const status = element("span", `status-badge ${check.status}`, check.status === "complete" ? "Completed" : check.status[0].toUpperCase() + check.status.slice(1));
    if (check.company_results?.length) {
      main.append(element("small", "company-results", check.company_results.map((result) => `${companyName(result.company)}: ${result.status}`).join(" · ")));
    }
    row.append(main, element("span", "history-count", `${check.checked} checked · ${check.matched} matched · ${check.undated} undated · ${check.new_jobs.length} new`), status);
    list.append(row);
  }
}

function render() { renderButton(); renderNotice(); renderStats(); renderJobs(); renderHistory(); }

async function refresh() {
  clearTimeout(state.timer);
  if (document.hidden) { state.timer = setTimeout(refresh, 30000); return; }
  const requestId = ++state.refreshId;
  try {
    const data = await api(`/api/workspace?company=${encodeURIComponent(state.company)}&view=${page}&sort=${encodeURIComponent($("#sort").value)}${!isAppliedPage && $("#since-date").value ? `&since_date=${encodeURIComponent($("#since-date").value)}` : ""}`);
    if (requestId !== state.refreshId) return;
    if (data.checks[0]?.id !== latest()?.id || data.active_check?.id !== state.active?.id) state.feedback = null;
    state.jobs = data.jobs; state.undatedJobs = data.undated_jobs; state.checks = data.checks; state.latestChecks = data.latest_checks; state.counts = data.counts; state.active = data.active_check; state.error = null;
    $("#applied-nav").href = `/applied?company=${encodeURIComponent(state.company)}`;
    $("#opportunities-nav").href = `/?company=${encodeURIComponent(state.company)}`;
    render();
    state.timer = setTimeout(refresh, state.active ? 1500 : 30000);
  } catch (error) {
    if (requestId !== state.refreshId) return;
    state.error = `Couldn’t load the workspace. ${error.message} Make sure the application is still running.`;
    renderNotice();
    state.timer = setTimeout(refresh, state.active ? 4000 : 30000);
  }
}

let detailRequest = 0;
let detailJob = null;
async function openJob(job) {
  detailJob = job;
  const requestId = ++detailRequest;
  const dialog = $("#job-dialog");
  $("#detail-title").textContent = job.title;
  $("#detail-subtitle").textContent = `${companyName(job.company)} · ${job.locations.join(" · ")}`;
  $("#detail-facts").replaceChildren();
  $("#detail-description").textContent = "Loading job details…";
  $("#apply-link").hidden = true;
  $("#mark-applied").textContent = job.applied_at ? "Undo applied" : "Mark as applied";
  $("#mark-applied").disabled = state.updating.has(job.id);
  dialog.showModal();
  try {
    const details = await api(`/api/jobs/${encodeURIComponent(job.company)}/${encodeURIComponent(job.job_id)}`);
    if (requestId !== detailRequest) return;
    $("#detail-description").textContent = details.description;
    detailJob = {...job, applied_at: details.applied_at};
    $("#mark-applied").textContent = details.applied_at ? "Undo applied" : "Mark as applied";
    const facts = [["Posted by employer", date(details.posted_at || details.posted_on)], ["Updated by employer", date(details.employer_updated_at || details.employer_updated_on)], ["Updated here", date(details.updated_at, true)], ["Applied", details.applied_at ? date(details.applied_at, true) : null], ["Work site", details.work_site], ["Employment", details.employment_type], ["Role type", details.role_type], ["Profession", details.profession], ["Travel", details.travel], ["Job number", details.requisition_id || details.job_id], ["First saved here", date(details.first_seen_at, true)]];
    for (const [label, value] of facts) {
      if (!value) continue;
      const fact = element("div");
      fact.append(element("dt", "", label), element("dd", "", value));
      $("#detail-facts").append(fact);
    }
    const url = new URL(details.job_url);
    if (["https:", "http:"].includes(url.protocol)) { $("#apply-link").href = url.href; $("#apply-link").hidden = false; }
  } catch (error) {
    if (requestId === detailRequest) $("#detail-description").textContent = `Couldn’t load job details. ${error.message}`;
  }
}

async function markApplied(job, applied) {
  if (state.updating.has(job.id)) return;
  state.updating.add(job.id);
  renderJobs();
  $("#mark-applied").disabled = true;
  try {
    await api(`/api/jobs/${encodeURIComponent(job.company)}/${encodeURIComponent(job.job_id)}/applied`, {
      method: "POST", body: JSON.stringify({applied}),
    });
    state.feedback = applied ? `Marked “${job.title}” as applied. It is now on your Applied jobs page.` : `“${job.title}” is back in Opportunities.`;
    if ($("#job-dialog").open && detailJob?.id === job.id) $("#job-dialog").close();
    await refresh();
  } catch (error) {
    state.error = error.message;
    if ($("#job-dialog").open) $("#job-dialog").close();
    renderNotice();
  } finally {
    state.updating.delete(job.id);
    $("#mark-applied").disabled = false;
    renderJobs();
  }
}

$("#mark-applied").addEventListener("click", () => { if (detailJob) markApplied(detailJob, !detailJob.applied_at); });

$("#close-detail").addEventListener("click", () => $("#job-dialog").close());
$("#job-dialog").addEventListener("close", () => { detailRequest++; });
$("#job-dialog").addEventListener("click", (event) => { if (event.target === event.currentTarget) { const bounds = event.currentTarget.getBoundingClientRect(); if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) event.currentTarget.close(); } });
$("#filter").addEventListener("input", renderJobs);
async function changeDate() {
  if (!$("#since-date").checkValidity()) return;
  state.feedback = null;
  state.view = "all";
  document.querySelectorAll(".tab").forEach((button) => {
    const selected = button.dataset.view === "all";
    button.classList.toggle("selected", selected);
    button.setAttribute("aria-selected", String(selected));
  });
  $("#sort").value = "employer_activity_desc";
  try {
    localStorage.setItem("job-scout-since-date", $("#since-date").value);
    localStorage.setItem(`job-scout-sort-${page}`, "employer_activity_desc");
  } catch (_) { /* Optional preference. */ }
  await refresh();
}
$("#since-date").addEventListener("change", changeDate);
$("#clear-date").addEventListener("click", () => { $("#since-date").value = ""; changeDate(); });

$("#sort").addEventListener("change", async () => {
  try { localStorage.setItem(`job-scout-sort-${page}`, $("#sort").value); } catch (_) { /* Optional preference. */ }
  await refresh();
});
document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
  state.view = tab.dataset.view;
  document.querySelectorAll(".tab").forEach((button) => { const selected = button === tab; button.classList.toggle("selected", selected); button.setAttribute("aria-selected", String(selected)); });
  renderJobs();
}));
function setJobLimit(value) {
  const limit = Math.min(200, Math.max(1, value));
  if (![...$("#max-jobs").options].some((option) => Number(option.value) === limit)) {
    const option = element("option", "", `${limit} jobs`); option.value = limit;
    $("#max-jobs").append(option);
  }
  $("#max-jobs").value = limit;
}

function applyCompanyDefaults() {
  const company = state.companies.find((item) => item.id === state.company);
  const defaults = company?.defaults;
  if (!defaults) return;
  $("#query").value = defaults.query;
  $("#location").value = defaults.location;
  setJobLimit(defaults.max_jobs);
  $("#include-remote").checked = company.supports_remote_filter ? defaults.include_remote : true;
  $("#include-remote").disabled = !company.supports_remote_filter;
  $("#include-remote").title = company.supports_remote_filter ? "" : "Remote exclusion is not supported by this source.";
  $("#limit-label").textContent = state.company === "all" ? "Jobs per company" : "Jobs to check";
  $("#provider-note").textContent = state.company === "all" ? `${state.companies.length - 1} companies · checked in sequence` : "Company careers page";
}

$("#company").addEventListener("change", async () => {
  state.company = $("#company").value; state.feedback = null; applyCompanyDefaults(); $("#filter").value = ""; await refresh();
});

$("#check-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (isAppliedPage) return;
  if (state.starting || state.active || cooldown()) return;
  state.starting = true; state.error = null; state.feedback = null; renderButton();
  const parameters = {company: state.company, query: $("#query").value, location: $("#location").value, max_jobs: Number($("#max-jobs").value), include_remote: $("#include-remote").checked, since_date: $("#since-date").value || null};
  try {
    try { localStorage.setItem("job-scout-search", JSON.stringify(parameters)); } catch (_) { /* Storage can be disabled. */ }
    await api("/api/checks", {method: "POST", body: JSON.stringify(parameters)});
    await refresh();
  } catch (error) {
    await refresh();
    state.error = error.message; renderNotice();
  } finally { state.starting = false; renderButton(); }
});

async function initialize() {
  try {
    const data = await api("/api/companies");
    state.companies = [{id: "all", name: "All companies", defaults: {query: "Software Engineer", location: "india", max_jobs: 25, include_remote: true}, supports_remote_filter: data.companies.every((company) => company.supports_remote_filter)}, ...data.companies];
    $("#company").replaceChildren(...state.companies.map((company) => { const option = element("option", "", company.name); option.value = company.id; return option; }));
    state.company = $("#company").value;
    applyCompanyDefaults();
    let preferences;
    try { preferences = JSON.parse(localStorage.getItem("job-scout-search")); } catch (_) { /* Use defaults. */ }
    if (preferences && state.companies.some((company) => company.id === preferences.company)) {
      $("#company").value = preferences.company;
      state.company = preferences.company;
      applyCompanyDefaults();
      if (typeof preferences.query === "string") $("#query").value = preferences.query;
      if (typeof preferences.location === "string") $("#location").value = preferences.location;
      if (Number.isInteger(preferences.max_jobs) && preferences.max_jobs >= 1 && preferences.max_jobs <= 200) setJobLimit(preferences.max_jobs);
      if (!$("#include-remote").disabled) $("#include-remote").checked = preferences.include_remote !== false;
    }
    const urlCompany = new URLSearchParams(location.search).get("company");
    if (urlCompany && state.companies.some((company) => company.id === urlCompany)) {
      $("#company").value = urlCompany; state.company = urlCompany; applyCompanyDefaults();
    }
    try {
      if (!isAppliedPage) {
        const cutoff = localStorage.getItem("job-scout-since-date");
        if (cutoff !== null) {
          $("#since-date").value = cutoff;
          if (!$("#since-date").checkValidity()) $("#since-date").value = $("#since-date").defaultValue;
        }
      }
      const sort = localStorage.getItem(`job-scout-sort-${page}`);
      if ([...$("#sort").options].some((option) => option.value === sort)) $("#sort").value = sort;
    } catch (_) { /* Use the page default. */ }
    state.company = $("#company").value;
    await refresh();
    setInterval(renderButton, 1000);
  } catch (error) {
    state.error = `The application couldn’t start. ${error.message}`;
    renderNotice();
    $("#check-button").disabled = true;
    $("#job-list").replaceChildren(emptyList("Couldn’t load your workspace.", "Make sure the application is running, then reload this page."));
  }
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && state.companies.length) refresh();
});
initialize();
