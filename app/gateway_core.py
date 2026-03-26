# -*- coding: utf-8 -*-
import json
import ssl
import subprocess
import threading
import time
from datetime import datetime
from typing import Any, Dict, Optional

import paho.mqtt.client as mqtt

from app.audit import AuditLogger
from app.config_manager import ConfigManager
from app.readers.ac_readers import AC_READER_MAP
from app.readers.heatpump_reader import HeatPumpReader
from app.readers.meter_reader import MeterReader


class DBQueue:
    def __init__(self, audit_logger, db_path='data/runtime.db'):
        self.audit_logger = audit_logger
        self.db_path = db_path
        self.lock = threading.Lock()

    def _conn(self):
        return self.audit_logger._conn()

    def enqueue(self, device_type, device_name, payload):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute(
                'INSERT INTO mqtt_queue (created_at, device_type, device_name, payload_json, status, attempt_count) VALUES (?, ?, ?, ?, ?, ?)',
                (
                    datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    device_type,
                    device_name,
                    json.dumps(payload, ensure_ascii=False),
                    'pending',
                    0,
                ),
            )
            conn.commit()
            conn.close()

    def reset_stale_sending(self, stale_sec=120):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute(
                "UPDATE mqtt_queue SET status='pending', claimed_by=NULL, last_error=COALESCE(last_error, ''), claimed_at=NULL "
                "WHERE status='sending' AND (strftime('%s','now') - strftime('%s', COALESCE(claimed_at, created_at))) > ?",
                (int(stale_sec),),
            )
            count = cur.rowcount
            conn.commit()
            conn.close()
            return count

    def claim_pending(self, worker_id, limit=100, stale_sec=120):
        self.reset_stale_sending(stale_sec)
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute('SELECT id FROM mqtt_queue WHERE status IN (\'pending\', \'failed\') ORDER BY id ASC LIMIT ?', (limit,))
            ids = [r[0] for r in cur.fetchall()]
            if not ids:
                conn.close()
                return []
            now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            for row_id in ids:
                cur.execute(
                    "UPDATE mqtt_queue SET status='sending', attempt_count=attempt_count+1, last_attempt_at=?, claimed_by=?, claimed_at=? WHERE id=?",
                    (now, worker_id, now, row_id),
                )
            placeholders = ','.join(['?'] * len(ids))
            cur.execute(
                f'SELECT id, device_type, device_name, payload_json, attempt_count FROM mqtt_queue WHERE id IN ({placeholders}) ORDER BY id ASC',
                ids,
            )
            rows = cur.fetchall()
            conn.commit()
            conn.close()
            return rows

    def mark_done(self, row_id):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute('DELETE FROM mqtt_queue WHERE id=?', (row_id,))
            conn.commit()
            conn.close()

    def mark_failed(self, row_id, error_message):
        with self.lock:
            conn = self._conn()
            cur = conn.cursor()
            cur.execute(
                "UPDATE mqtt_queue SET status='failed', last_error=?, claimed_by=NULL, claimed_at=NULL WHERE id=?",
                (str(error_message)[:500], row_id),
            )
            conn.commit()
            conn.close()

    def count(self):
        conn = self._conn()
        cur = conn.cursor()
        cur.execute('SELECT COUNT(*) FROM mqtt_queue')
        cnt = cur.fetchone()[0]
        conn.close()
        return cnt

    def counts_by_status(self):
        conn = self._conn()
        cur = conn.cursor()
        cur.execute("SELECT status, COUNT(*) FROM mqtt_queue GROUP BY status")
        rows = {k: v for k, v in cur.fetchall()}
        conn.close()
        return {'pending': rows.get('pending', 0), 'sending': rows.get('sending', 0), 'failed': rows.get('failed', 0), 'total': sum(rows.values())}


class MQTTGateway:
    def __init__(self, mqtt_config: Dict[str, Any], audit_logger: AuditLogger):
        self.connected = False
        self.mqtt_config = mqtt_config
        self.audit_logger = audit_logger
        self.lock = threading.RLock()
        self.connect_event = threading.Event()
        self.last_connect_error = None
        self.last_connect_time = None
        self._build_client()

    def _build_client(self):
        self.connected = False
        self.connect_event.clear()
        self.client = mqtt.Client(protocol=mqtt.MQTTv311)
        if self.mqtt_config.get('username'):
            self.client.username_pw_set(self.mqtt_config['username'], self.mqtt_config.get('password', ''))
        if self.mqtt_config.get('use_tls'):
            self.client.tls_set(cert_reqs=ssl.CERT_NONE)
            if self.mqtt_config.get('tls_insecure', True):
                self.client.tls_insecure_set(True)
        self.client.reconnect_delay_set(
            min_delay=int(self.mqtt_config.get('reconnect_min_delay_sec', 1)),
            max_delay=int(self.mqtt_config.get('reconnect_max_delay_sec', 30)),
        )
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message

    def _stop_client(self):
        try:
            self.client.loop_stop()
        except Exception:
            pass
        try:
            self.client.disconnect()
        except Exception:
            pass
        self.connected = False
        self.connect_event.clear()

    def refresh_config(self, mqtt_config: Dict[str, Any]):
        with self.lock:
            self._stop_client()
            self.mqtt_config = mqtt_config
            self._build_client()

    def connect(self, timeout=10):
        with self.lock:
            if self.connected:
                return True
            self._stop_client()
            self._build_client()
            try:
                self.client.connect(
                    self.mqtt_config['broker'],
                    int(self.mqtt_config['port']),
                    int(self.mqtt_config.get('keepalive', 60)),
                )
                self.client.loop_start()
            except Exception as e:
                self.last_connect_error = str(e)
                self.connected = False
                self.connect_event.clear()
                raise

        ok = self.connect_event.wait(timeout=max(1, timeout))
        if not ok or not self.connected:
            self.last_connect_error = self.last_connect_error or 'MQTT 連線逾時'
            self._stop_client()
            raise TimeoutError(self.last_connect_error)
        return True

    def ensure_connected(self, timeout=10, retries=2):
        last_error = None
        for _ in range(max(1, retries)):
            if self.connected:
                return True
            try:
                return self.connect(timeout=timeout)
            except Exception as e:
                last_error = e
                self.last_connect_error = str(e)
                time.sleep(0.5)
        raise Exception(str(last_error) if last_error else self.last_connect_error or 'MQTT 連線逾時')

    def disconnect(self):
        with self.lock:
            self._stop_client()

    def close(self):
        with self.lock:
            self._stop_client()

    def on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self.connected = True
            self.connect_event.set()
            self.last_connect_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.last_connect_error = None
            if self.mqtt_config.get('command_topic'):
                try:
                    client.subscribe(self.mqtt_config['command_topic'], qos=1)
                except Exception as e:
                    self.last_connect_error = f'subscribe failed: {e}'
        else:
            self.connected = False
            self.connect_event.clear()
            self.last_connect_error = f'connect rc={rc}'

    def on_disconnect(self, client, userdata, rc):
        self.connected = False
        self.connect_event.clear()
        if rc not in (0, None):
            self.last_connect_error = f'disconnect rc={rc}'

    def on_message(self, client, userdata, msg):
        payload = msg.payload.decode(errors='ignore')
        self.audit_logger.log_mqtt_event('in', msg.topic, payload, 'received', 'command topic message')

    def publish(self, topic, payload, qos=1, ensure_timeout=10, retries=3, retry_delay=1):
        payload_json = json.dumps(payload, ensure_ascii=False) if not isinstance(payload, str) else payload
        last_error = None
        for attempt in range(1, max(1, retries) + 1):
            try:
                self.ensure_connected(timeout=ensure_timeout, retries=2)
                info = self.client.publish(topic, payload_json, qos=qos, retain=False)
                info.wait_for_publish(timeout=max(5, ensure_timeout))
                if not info.is_published():
                    raise TimeoutError('MQTT publish 逾時')
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    raise Exception(f'MQTT publish failed rc={info.rc}')
                self.audit_logger.log_mqtt_event('out', topic, payload, 'published', f'attempt={attempt}')
                return {'topic': topic, 'payload': payload, 'attempt': attempt}
            except Exception as e:
                last_error = e
                self.connected = False
                self.connect_event.clear()
                try:
                    self._stop_client()
                except Exception:
                    pass
                self.audit_logger.log_mqtt_event('out', topic, payload, 'failed', f'attempt={attempt}, error={e}')
                if attempt < max(1, retries):
                    time.sleep(retry_delay)
        raise Exception(str(last_error) if last_error else 'MQTT publish failed')


class GatewayService:
    def __init__(self, config_path='config/config.json'):
        self.config_manager = ConfigManager(config_path)
        cfg = self.config_manager.load()
        db_path = cfg['gateway'].get('db_path', 'data/runtime.db')
        self.audit = AuditLogger(db_path)
        self.queue = DBQueue(self.audit, db_path)
        self.thread: Optional[threading.Thread] = None
        self.watchdog_thread: Optional[threading.Thread] = None
        self.stop_event = threading.Event()
        self.watchdog_stop_event = threading.Event()
        self.worker_id = f'worker-{id(self)}'
        self.worker_lock = threading.Lock()
        self.mqtt_gateway = MQTTGateway(cfg['mqtt'], self.audit)
        self.status = {
            'running': False,
            'supervisor_running': False,
            'mqtt_connected': False,
            'last_cycle_time': None,
            'last_error': None,
            'last_reboot_request': None,
            'last_mqtt_test': None,
            'last_mqtt_publish_test': None,
            'last_device_test': None,
            'worker_heartbeat': None,
            'watchdog_last_check': None,
            'watchdog_restart_count': 0,
            'watchdog_last_action': None,
            'worker_thread_alive': False,
        }
        self.last_runtime = []

    def refresh_runtime_paths(self):
        cfg = self.config_manager.load()
        db_path = cfg['gateway'].get('db_path', 'data/runtime.db')
        self.audit = AuditLogger(db_path)
        self.queue = DBQueue(self.audit, db_path)
        self.mqtt_gateway.audit_logger = self.audit
        self.mqtt_gateway.refresh_config(cfg['mqtt'])

    def get_config(self):
        return self.config_manager.load()

    def get_serial_config(self, port):
        return self.get_config().get('serial_ports', {}).get(port, {})

    def build_payload(self, access_token, device_type, values, ts):
        return [{'access_token': access_token, 'type': device_type, 'data': [{'ts': ts, 'values': values}]}]

    def _find_device(self, device_type, device_name):
        for dev in self.get_config().get('devices', {}).get(device_type, []):
            if dev.get('name') == device_name:
                return dev
        return None

    def _reader_values_once(self, device_type, dev):
        if device_type == 'ac':
            return AC_READER_MAP[dev['reader_type']](serial_config_getter=self.get_serial_config).read_ac_data(dev['port'], dev['slave_id'])
        if device_type == 'meter3p':
            return MeterReader(serial_config_getter=self.get_serial_config).read_device_data(dev)
        if device_type == 'heatpump':
            return HeatPumpReader(serial_config_getter=self.get_serial_config).read_heatpump_data(dev['port'], dev['slave_id'])
        raise Exception('不支援的設備類型')

    def _reader_values(self, device_type, dev):
        cfg = self.get_config()['gateway']
        retries = max(1, int(cfg.get('modbus_retry_count', 3)))
        delay = float(cfg.get('modbus_retry_delay_sec', 0.5))
        last_error = None
        for attempt in range(1, retries + 1):
            try:
                values = self._reader_values_once(device_type, dev)
                alive = values.get('alive', values.get('ac_alive', 0))
                if alive != 1:
                    raise Exception('設備回傳 alive != 1')
                return values
            except Exception as e:
                last_error = e
                if attempt < retries:
                    time.sleep(delay)
        raise Exception(f'Modbus retry failed after {retries} attempts: {last_error}')

    def test_device(self, device_type, device_name):
        dev = self._find_device(device_type, device_name)
        result = {'ok': False, 'tested_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'device_type': device_type, 'device_name': device_name, 'message': '', 'values': None}
        if not dev:
            result['message'] = '找不到指定設備'
            self.status['last_device_test'] = result
            return result
        try:
            values = self._reader_values(device_type, dev)
            result['values'] = values
            result['ok'] = True
            result['message'] = '設備通訊成功'
        except Exception as e:
            result['message'] = f'{type(e).__name__}: {e}'
        self.status['last_device_test'] = result
        return result

    def test_mqtt_connection(self):
        cfg = self.get_config()
        payload = {'test': True, 'source': 'mqtt_test', 'ts': int(time.time() * 1000)}
        result = {'ok': False, 'tested_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'message': ''}
        temp_gw = None
        try:
            temp_gw = MQTTGateway(cfg['mqtt'], self.audit)
            temp_gw.publish(
                cfg['mqtt']['topic'],
                payload,
                retries=cfg['gateway'].get('mqtt_publish_retry_count', 3),
                retry_delay=cfg['gateway'].get('mqtt_publish_retry_delay_sec', 1),
                ensure_timeout=cfg['mqtt'].get('connect_timeout_sec', 10),
            )
            result.update({'ok': True, 'message': 'MQTT 連線與 publish 測試成功', 'payload': payload})
            return result
        except Exception as e:
            result['message'] = f'{type(e).__name__}: {e}'
            return result
        finally:
            if temp_gw:
                temp_gw.close()
            self.status['last_mqtt_test'] = result

    def publish_test(self, topic, payload):
        cfg = self.get_config()
        result = {'ok': False, 'tested_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'topic': topic, 'payload': payload, 'message': ''}
        temp_gw = None
        try:
            temp_gw = MQTTGateway(cfg['mqtt'], self.audit)
            temp_gw.publish(
                topic,
                payload,
                retries=cfg['gateway'].get('mqtt_publish_retry_count', 3),
                retry_delay=cfg['gateway'].get('mqtt_publish_retry_delay_sec', 1),
                ensure_timeout=cfg['mqtt'].get('connect_timeout_sec', 10),
            )
            result['ok'] = True
            result['message'] = 'Publish 成功'
            return result
        except Exception as e:
            result['message'] = f'{type(e).__name__}: {e}'
            self.audit.log_mqtt_event('out', topic, payload, 'failed', result['message'])
            return result
        finally:
            if temp_gw:
                temp_gw.close()
            self.status['last_mqtt_publish_test'] = result

    def flush_db_queue(self, batch_size=200):
        cfg = self.get_config()
        claimed = self.queue.claim_pending(
            worker_id=self.worker_id,
            limit=batch_size,
            stale_sec=cfg['gateway'].get('stale_claim_reset_sec', 120),
        )
        sent = 0
        for row_id, _device_type, _device_name, payload_json, _attempt_count in claimed:
            payload = json.loads(payload_json)
            try:
                self.mqtt_gateway.publish(
                    cfg['mqtt']['topic'],
                    payload,
                    retries=cfg['gateway'].get('mqtt_publish_retry_count', 3),
                    retry_delay=cfg['gateway'].get('mqtt_publish_retry_delay_sec', 1),
                    ensure_timeout=cfg['mqtt'].get('connect_timeout_sec', 10),
                )
                self.queue.mark_done(row_id)
                sent += 1
            except Exception as e:
                self.queue.mark_failed(row_id, str(e))
                self.status['last_error'] = f'MQTT flush error: {e}'
                break
        return sent

    def collect_once(self):
        with self.worker_lock:
            self.refresh_runtime_paths()
            cfg = self.get_config()
            poll_interval = max(1, int(cfg['gateway'].get('poll_interval_sec', 60)))
            ts = int(time.time() // poll_interval * poll_interval * 1000)
            runtime = []
            for device_type in ['ac', 'meter3p', 'heatpump']:
                for dev in cfg['devices'].get(device_type, []):
                    token = cfg['access_tokens'].get(device_type, {}).get(dev['name'])
                    if not token:
                        runtime.append({'device': dev['name'], 'type': device_type, 'ok': False, 'message': '沒有 access token'})
                        continue
                    try:
                        values = self._reader_values(device_type, dev)
                        payload = self.build_payload(token, device_type, values, ts)
                        self.queue.enqueue(device_type, dev['name'], payload)
                        runtime.append({'device': dev['name'], 'type': device_type, 'ok': True, 'values': values, 'queued': True})
                    except Exception as e:
                        runtime.append({'device': dev['name'], 'type': device_type, 'ok': False, 'message': f'{type(e).__name__}: {e}'})
            flushed = self.flush_db_queue(cfg['gateway'].get('db_flush_batch', 200))
            self.last_runtime = runtime[-50:]
            self.status['last_cycle_time'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.status['worker_heartbeat'] = self.status['last_cycle_time']
            self.status['mqtt_connected'] = self.mqtt_gateway.connected
            return {'ok': True, 'runtime': runtime, 'queue_count': self.queue.count(), 'queue_stats': self.queue.counts_by_status(), 'flushed': flushed}

    def _sleep_interruptible(self, seconds):
        end = time.time() + max(0, seconds)
        while time.time() < end and not self.stop_event.is_set():
            time.sleep(0.5)

    def _worker(self):
        self.status['running'] = True
        self.status['worker_thread_alive'] = True
        while not self.stop_event.is_set():
            try:
                self.status['worker_heartbeat'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                self.collect_once()
                sleep_sec = self.get_config()['gateway'].get('poll_interval_sec', 60)
            except Exception as e:
                self.status['last_error'] = f'{type(e).__name__}: {e}'
                sleep_sec = self.get_config()['gateway'].get('loop_error_sleep_sec', 5)
            self.status['mqtt_connected'] = self.mqtt_gateway.connected
            self._sleep_interruptible(sleep_sec)
        self.status['running'] = False
        self.status['worker_thread_alive'] = False

    def _heartbeat_age_sec(self):
        hb = self.status.get('worker_heartbeat')
        if not hb:
            return None
        try:
            dt = datetime.strptime(hb, '%Y-%m-%d %H:%M:%S')
            return max(0, int((datetime.now() - dt).total_seconds()))
        except Exception:
            return None

    def _watchdog_loop(self):
        self.status['supervisor_running'] = True
        while not self.watchdog_stop_event.is_set():
            cfg = self.get_config()['gateway']
            self.status['watchdog_last_check'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            stale_limit = max(30, int(cfg.get('poll_interval_sec', 60) * cfg.get('worker_stale_factor', 3)))
            hb_age = self._heartbeat_age_sec()
            dead = not (self.thread and self.thread.is_alive())
            stale = hb_age is not None and hb_age > stale_limit
            if self.get_config()['gateway'].get('enabled', True) and (dead or stale):
                self.status['watchdog_restart_count'] += 1
                self.status['watchdog_last_action'] = f'restart worker dead={dead} stale={stale} hb_age={hb_age}'
                self.stop_event.clear()
                self.thread = threading.Thread(target=self._worker, daemon=True, name='gateway-worker')
                self.thread.start()
            time.sleep(max(1, int(cfg.get('watchdog_check_interval_sec', 5))))
        self.status['supervisor_running'] = False

    def ensure_watchdog_started(self):
        if self.watchdog_thread and self.watchdog_thread.is_alive():
            return True
        self.watchdog_stop_event.clear()
        self.watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name='gateway-watchdog')
        self.watchdog_thread.start()
        return True

    def start(self):
        self.ensure_watchdog_started()
        if self.thread and self.thread.is_alive():
            return True
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._worker, daemon=True, name='gateway-worker')
        self.thread.start()
        return True

    def stop(self):
        self.stop_event.set()
        self.status['watchdog_last_action'] = 'manual stop worker'
        return True

    def shutdown(self):
        self.stop_event.set()
        self.watchdog_stop_event.set()
        self.mqtt_gateway.close()

    def request_reboot(self):
        self.status['last_reboot_request'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        def _do():
            time.sleep(2)
            subprocess.run(['reboot'])
        threading.Thread(target=_do, daemon=True).start()

    def get_dashboard(self):
        cfg = self.get_config()
        self.status['worker_thread_alive'] = bool(self.thread and self.thread.is_alive())
        self.status['mqtt_connected'] = self.mqtt_gateway.connected
        return {
            'status': self.status,
            'queue_count': self.queue.count(),
            'queue_stats': self.queue.counts_by_status(),
            'config_updated_at': cfg.get('system', {}).get('config_updated_at'),
            'recent_actions': self.audit.get_recent_actions(20),
            'recent_mqtt_events': self.audit.get_recent_mqtt_events(20),
            'last_runtime': self.last_runtime,
        }
