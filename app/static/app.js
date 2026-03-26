async function api(url, options = {}) {
  const res = await fetch(url, options);
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) throw data;
  return data;
}
function pretty(obj) { return JSON.stringify(obj, null, 2); }
function setText(id, value) { const el = document.getElementById(id); if (el) el.textContent = value ?? '-'; }
function output(id, value) { const el = document.getElementById(id); if (el) el.textContent = typeof value === 'string' ? value : pretty(value); }
function defaultPayload() { const ts = Math.floor(Date.now() / 60000) * 60000; return [{ access_token: 'replace_token', type: 'ac', data: [{ ts, values: { ac_status: 1, ac_mode: 2, ac_wind_speed: 1, ac_set_temperature: 24, ac_room_temperature: 26, ac_alive: 1 } }] }]; }
async function loadDashboard() {
  const data = await api('/api/dashboard');
  setText('statusRunning', data.status.running ? 'Yes' : 'No');
  setText('statusSupervisor', data.status.supervisor_running ? 'Yes' : 'No');
  setText('statusMqttConnected', data.status.mqtt_connected ? 'Yes' : 'No');
  setText('statusWorkerAlive', data.status.worker_thread_alive ? 'Yes' : 'No');
  setText('statusHeartbeat', data.status.worker_heartbeat || '-');
  setText('statusWatchdogRestartCount', data.status.watchdog_restart_count ?? '-');
  setText('statusWatchdogAction', data.status.watchdog_last_action || '-');
  setText('queueCount', data.queue_count);
  setText('queuePending', data.queue_stats?.pending ?? 0);
  setText('queueSending', data.queue_stats?.sending ?? 0);
  setText('queueFailed', data.queue_stats?.failed ?? 0);
  setText('statusLastCycle', data.status.last_cycle_time || '-');
  setText('statusLastError', data.status.last_error || '-');
  setText('statusLastMqtt', data.status.last_mqtt_test ? data.status.last_mqtt_test.message : '-');
  setText('statusLastPublish', data.status.last_mqtt_publish_test ? data.status.last_mqtt_publish_test.message : '-');
  setText('statusLastDevice', data.status.last_device_test ? data.status.last_device_test.message : '-');
  setText('configUpdatedAt', data.config_updated_at || '-');
  output('mqttLog', data.recent_mqtt_events);
  output('auditLog', data.recent_actions);
}
async function loadConfig() {
  const cfg = await api('/api/config');
  document.getElementById('configEditor').value = pretty(cfg);
  document.getElementById('publishTopic').value = cfg.mqtt?.topic || '';
  if (!document.getElementById('publishPayload').value.trim()) document.getElementById('publishPayload').value = pretty(defaultPayload());
  renderDevices(cfg.devices || {});
}
function renderDevices(devices) {
  const wrap = document.getElementById('deviceSections'); wrap.innerHTML = '';
  ['ac','meter3p','heatpump'].forEach(type => {
    const list = devices[type] || [];
    const block = document.createElement('div'); block.className = 'stack';
    const title = document.createElement('h3'); title.textContent = type; block.appendChild(title);
    if (!list.length) { const empty = document.createElement('div'); empty.textContent = '沒有設備'; block.appendChild(empty); }
    list.forEach(dev => {
      const row = document.createElement('div'); row.className = 'action-row';
      row.innerHTML = `<span class="pill">${dev.name} / slave_id=${dev.slave_id} / ${dev.port}${dev.reader_type ? ' / ' + dev.reader_type : ''}</span>`;
      const btn = document.createElement('button'); btn.textContent = '測試通訊';
      btn.onclick = async () => { try { const result = await api('/api/device/test', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({device_type:type, device_name:dev.name})}); output('deviceResult', result); await loadDashboard(); } catch (e) { output('deviceResult', e); } };
      row.appendChild(btn); block.appendChild(row);
    });
    wrap.appendChild(block);
  });
}
window.addEventListener('DOMContentLoaded', () => {
  if (!document.getElementById('configEditor')) return;
  document.getElementById('refreshBtn').onclick = async () => { await loadDashboard(); };
  document.getElementById('loadConfigBtn').onclick = async () => { await loadConfig(); };
  document.getElementById('loadDefaultPayloadBtn').onclick = () => { document.getElementById('publishPayload').value = pretty(defaultPayload()); };
  document.getElementById('payloadFile').addEventListener('change', async (e) => { const file = e.target.files[0]; if (!file) return; document.getElementById('publishPayload').value = await file.text(); });
  document.getElementById('mqttTestBtn').onclick = async () => { try { output('mqttResult', await api('/api/mqtt/test', {method:'POST'})); await loadDashboard(); } catch (e) { output('mqttResult', e); } };
  document.getElementById('publishTestBtn').onclick = async () => { try { const topic = document.getElementById('publishTopic').value.trim(); const payload = JSON.parse(document.getElementById('publishPayload').value); output('mqttResult', await api('/api/mqtt/publish/test', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({topic, payload})})); await loadDashboard(); } catch (e) { output('mqttResult', e?.detail || e); } };
  document.getElementById('saveConfigBtn').onclick = async () => { try { const data = JSON.parse(document.getElementById('configEditor').value); output('configResult', await api('/api/config/save', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({data})})); await loadConfig(); await loadDashboard(); } catch (e) { output('configResult', e?.detail || e); } };
  document.getElementById('importConfigBtn').onclick = async () => { const file = document.getElementById('configFile').files[0]; if (!file) return alert('請先選擇 JSON 檔'); const fd = new FormData(); fd.append('file', file); try { output('configResult', await api('/api/config/import', {method:'POST', body: fd})); await loadConfig(); await loadDashboard(); } catch (e) { output('configResult', e?.detail || e); } };
  document.getElementById('gatewayStartBtn').onclick = async () => { await api('/api/gateway/start', {method:'POST'}); await loadDashboard(); };
  document.getElementById('gatewayStopBtn').onclick = async () => { await api('/api/gateway/stop', {method:'POST'}); await loadDashboard(); };
  document.getElementById('gatewayRunOnceBtn').onclick = async () => { output('deviceResult', await api('/api/gateway/run-once', {method:'POST'})); await loadDashboard(); };
  document.getElementById('rebootBtn').onclick = async () => { if (!confirm('確定要重新開機嗎？')) return; try { output('deviceResult', await api('/api/system/reboot', {method:'POST'})); await loadDashboard(); } catch (e) { output('deviceResult', e?.detail || e); } };
  loadConfig(); loadDashboard(); setInterval(loadDashboard, 10000);
});
