const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="local-token"]').content;
let loaded = false, dirty = false, busy = false, state, lastHistory = '';
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const when = value => value ? new Intl.DateTimeFormat('en-IN', {timeZone:'Asia/Kolkata', month:'short', day:'numeric', hour:'numeric', minute:'2-digit'}).format(new Date(value)) : 'Not yet';
async function api(path, data) {
  const response = await fetch(path, data === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json','X-Local-Token':token}, body:JSON.stringify(data)});
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || 'The request failed. Please try again.');
  return value;
}
function notice(message, error = false) {
  $('notice').textContent = message;
  $('notice').classList.toggle('error', error);
  $('notice').hidden = !message;
}
function changed() {
  dirty = true;
  $('save-hint').textContent = 'You have unsaved changes. Save them to update the alert search or Telegram setup.';
  updateButtons();
}
function updateButtons() {
  $('save-alerts').disabled = busy;
  $('find-chat').disabled = busy;
  $('test-telegram').disabled = busy || dirty || !state?.token_configured || !state?.config.chat_id;
  $('check-now').disabled = busy || dirty || !state?.enabled || Boolean(state?.current_check) || state?.waiting_for_check;
}
function fill(config, enabled) {
  document.querySelectorAll('[name=companies]').forEach(input => { input.checked = config.companies.includes(input.value); });
  $('alert-query').value = config.query;
  $('alert-location').value = config.location;
  $('alert-limit').value = config.max_jobs;
  $('notify-new').checked = config.notify_new;
  $('notify-updates').checked = config.notify_updates;
  $('chat-id').value = config.chat_id;
  $('alerts-enabled').checked = enabled;
  $('bot-token').value = '';
  dirty = false;
  $('save-hint').textContent = 'Settings saved on this device. Your browser can be closed; the Python application must stay running.';
}
function render(value, fillForm = false) {
  state = value;
  if (!loaded || fillForm) fill(value.config, value.enabled);
  loaded = true;
  $('alert-fields').disabled = false;
  $('token-state').textContent = value.token_configured ? (value.token_source === 'environment' ? 'Token set in environment' : 'Token saved on this device') : 'No token saved';
  $('bot-token').placeholder = value.token_configured ? 'Saved · leave blank to keep' : 'Paste your bot token';
  $('bot-token').disabled = value.token_source === 'environment';
  $('schedule-state').textContent = !value.worker_running ? 'Worker stopped' : !value.enabled ? 'Paused' : value.current_check ? 'Checking…' : value.waiting_for_check ? 'Waiting for check' : 'Every 10 minutes';
  $('next-check').textContent = value.enabled ? `Next attempt: ${when(value.next_run_at)} · since ${value.since_date}` : 'Save your setup, test it, then enable alerts.';
  $('last-success').textContent = when(value.last_success_at);
  $('last-check-status').textContent = value.last_check_status ? `Last attempt: ${value.last_check_status} · ${when(value.last_check_at)}` : 'No scheduled check yet';
  if (value.current_check) $('last-check-status').textContent = `Checked ${value.current_check.checked} · matched ${value.current_check.matched} · undated ${value.current_check.undated}`;
  $('pending-count').textContent = value.pending_deliveries;
  const failed = value.history.filter(item => ['failed','uncertain','retry'].includes(item.status)).length;
  $('delivery-note').textContent = failed ? `${failed} delivery issue${failed === 1 ? '' : 's'} · see history below` : 'Successful messages are not sent again';
  $('check-error').hidden = !value.last_error;
  $('check-error').textContent = value.last_error || '';
  const historyJson = JSON.stringify(value.history);
  if (historyJson !== lastHistory) {
    lastHistory = historyJson;
    $('delivery-history').innerHTML = value.history.length ? value.history.map(item => `
    <article class="delivery-item">
      <div class="delivery-top"><strong>${item.kind === 'test' ? 'Telegram connection test' : 'Job digest'} · ${escapeHtml(when(item.created_at))}</strong><span class="status-badge ${escapeHtml(item.status)}">${escapeHtml(item.status)}</span></div>
      <p class="delivery-meta">Chat ${escapeHtml(item.chat_id)} · ${item.attempts} attempt${item.attempts === 1 ? '' : 's'}${item.sent_at ? ` · Delivered ${escapeHtml(when(item.sent_at))}` : ''}${item.status === 'retry' ? ` · Next retry ${escapeHtml(when(item.next_attempt_at))}` : ''}</p>
      ${item.last_error ? `<p class="delivery-error">${escapeHtml(item.last_error)}</p>` : ''}
      ${['failed','uncertain'].includes(item.status) && item.revision === value.revision ? `<button type="button" class="secondary" data-retry="${item.id}" data-uncertain="${item.status === 'uncertain'}">${item.status === 'uncertain' ? 'Retry · may duplicate' : 'Retry delivery'}</button>` : ''}
      <details><summary>Message preview</summary><pre>${escapeHtml(item.body)}</pre></details>
    </article>`).join('') : '<p class="history-empty">No messages yet. Save your Telegram setup and send a test to get started.</p>';
  }
  updateButtons();
}
async function action(work) {
  busy = true; updateButtons();
  try { await work(); } catch (error) { notice(error.message, true); }
  finally { busy = false; updateButtons(); }
}
$('alert-form').addEventListener('input', changed);
$('alert-form').addEventListener('change', changed);
$('select-all').addEventListener('click', () => { document.querySelectorAll('[name=companies]').forEach(input => {input.checked = true;}); changed(); });
$('clear-companies').addEventListener('click', () => { document.querySelectorAll('[name=companies]').forEach(input => {input.checked = false;}); changed(); });
$('alert-form').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    const value = await api('/api/alerts', {
      companies:[...document.querySelectorAll('[name=companies]:checked')].map(input => input.value),
      query:$('alert-query').value, location:$('alert-location').value, max_jobs:Number($('alert-limit').value),
      notify_new:$('notify-new').checked, notify_updates:$('notify-updates').checked,
      chat_id:$('chat-id').value.trim(), bot_token:$('bot-token').value.trim(), enabled:$('alerts-enabled').checked,
    });
    render(value, true);
    notice(value.enabled ? 'Saved. The next check will use these alert settings.' : 'Saved. Scheduled alerts are paused; you can send a connection test.');
  });
});
$('find-chat').addEventListener('click', () => action(async () => {
  const value = await api('/api/alerts/telegram/chats', {bot_token:$('bot-token').value.trim()});
  $('chat-choice-label').hidden = !value.chats.length;
  $('chat-choice').innerHTML = '<option value="">Choose your private chat</option>' + value.chats.map(chat => `<option value="${escapeHtml(chat.id)}">${escapeHtml(chat.label)} · ${escapeHtml(chat.id)}</option>`).join('');
  notice(value.chats.length ? 'Choose your chat below, then save the settings.' : 'No private chats found. Send /start to your bot now and try again, or enter your chat ID manually.');
}));
$('chat-choice').addEventListener('change', () => { if ($('chat-choice').value) {$('chat-id').value = $('chat-choice').value; changed();} });
$('test-telegram').addEventListener('click', () => action(async () => { render(await api('/api/alerts/test', {})); notice('Test queued. Delivery status will appear below.'); }));
$('check-now').addEventListener('click', () => action(async () => { render(await api('/api/alerts/check', {})); notice('Check requested using your saved search.'); }));
$('delivery-history').addEventListener('click', event => {
  const button = event.target.closest('[data-retry]');
  if (!button || busy) return;
  const uncertain = button.dataset.uncertain === 'true';
  if (uncertain && !window.confirm('Check your Telegram chat first. If the message arrived, do not retry. Send it again, accepting a possible duplicate?')) return;
  action(async () => { render(await api(`/api/alerts/deliveries/${button.dataset.retry}/retry`, {allow_duplicate:uncertain})); notice('Delivery queued for retry. Current dates and applied status will be checked again.'); });
});
async function refresh() {
  if (!busy) {
    try { render(await api('/api/alerts')); }
    catch (error) { notice(`Cannot refresh alert status: ${error.message}`, true); }
  }
  setTimeout(refresh, 5000);
}
refresh();
