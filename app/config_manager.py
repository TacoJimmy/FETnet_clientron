# -*- coding: utf-8 -*-
import json
import os
import shutil
import secrets
from copy import deepcopy
from datetime import datetime

DEFAULT_CONFIG = {
    'gateway': {
        'enabled': True,
        'auto_start_gateway': True,
        'poll_interval_sec': 60,
        'db_path': 'data/runtime.db',
        'loop_error_sleep_sec': 5,
        'db_flush_batch': 200,
        'modbus_retry_count': 3,
        'modbus_retry_delay_sec': 0.5,
        'mqtt_publish_retry_count': 3,
        'mqtt_publish_retry_delay_sec': 1,
        'mqtt_reconnect_max_wait_sec': 15,
        'watchdog_check_interval_sec': 5,
        'worker_stale_factor': 3,
        'stale_claim_reset_sec': 120,
    },
    'mqtt': {
        'broker': 'mqtt-device.fetiot3p1.fetnet.net',
        'port': 8884,
        'topic': '/LHUEMS/v1/telemetry/LHUEMS_device',
        'command_topic': '/LHUEMS/v1/command/LHUEMS_device',
        'username': 'Ihu_device',
        'password': 'cN7VfnPevfU5',
        'use_tls': True,
        'tls_insecure': True,
        'keepalive': 60,
        'connect_timeout_sec': 10,
        'reconnect_min_delay_sec': 1,
        'reconnect_max_delay_sec': 30,
    },
    'security': {
        'username': 'admin',
        'password': 'admin1234',
        'secret_key': '',
        'session_max_age_sec': 28800,
    },
    'serial_ports': {
        '/dev/ttyS3': {'baudrate': 9600, 'bytesize': 8, 'parity': 'N', 'stopbits': 1, 'timeout': 1},
        '/dev/ttyS7': {'baudrate': 9600, 'bytesize': 8, 'parity': 'N', 'stopbits': 1, 'timeout': 1},
    },
    'access_tokens': {'ac': {}, 'meter3p': {}, 'heatpump': {}},
    'devices': {'ac': [], 'meter3p': [], 'heatpump': []},
    'system': {
        'allow_reboot_from_web': False,
        'site_name': 'Infilink EMS Gateway 控制平台',
        'config_updated_at': None,
    },
}


class ConfigManager:
    def __init__(self, path='config/config.json'):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            cfg = deepcopy(DEFAULT_CONFIG)
            cfg['security']['secret_key'] = secrets.token_hex(32)
            self.save(cfg)

    def _merge_missing(self, current, default):
        if isinstance(current, dict) and isinstance(default, dict):
            merged = deepcopy(current)
            for k, v in default.items():
                if k not in merged:
                    merged[k] = deepcopy(v)
                else:
                    merged[k] = self._merge_missing(merged[k], v)
            return merged
        return current

    def load(self):
        with open(self.path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        data = self._merge_missing(data, DEFAULT_CONFIG)
        if not data.get('security', {}).get('secret_key'):
            data.setdefault('security', {})['secret_key'] = secrets.token_hex(32)
            self.save(data)
        return data

    def save(self, data):
        data = deepcopy(self._merge_missing(data, DEFAULT_CONFIG))
        data.setdefault('system', {})
        data['system']['config_updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        data.setdefault('security', {})
        if not data['security'].get('secret_key'):
            data['security']['secret_key'] = secrets.token_hex(32)
        tmp = self.path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        shutil.move(tmp, self.path)
        return data

    def validate(self, data):
        errors = []
        for key in ['gateway', 'mqtt', 'serial_ports', 'devices', 'access_tokens', 'security', 'system']:
            if key not in data:
                errors.append(f'缺少 {key} 區塊')
        serial_ports = data.get('serial_ports', {})
        if not isinstance(serial_ports, dict) or not serial_ports:
            errors.append('serial_ports 必須至少有一個 port')
        for port, cfg in serial_ports.items():
            if cfg.get('parity') not in ['N', 'E', 'O']:
                errors.append(f'{port} parity 只能是 N/E/O')
            if cfg.get('bytesize') not in [5, 6, 7, 8]:
                errors.append(f'{port} bytesize 只能是 5/6/7/8')
            if cfg.get('stopbits') not in [1, 2]:
                errors.append(f'{port} stopbits 只能是 1/2')
        allowed_device_types = {'ac', 'meter3p', 'heatpump'}
        for device_type, devices in data.get('devices', {}).items():
            if device_type not in allowed_device_types:
                errors.append(f'不支援的 device type: {device_type}')
                continue
            if not isinstance(devices, list):
                errors.append(f'devices.{device_type} 必須是 list')
                continue
            seen = set()
            for i, dev in enumerate(devices):
                for key in ['name', 'slave_id', 'port']:
                    if key not in dev:
                        errors.append(f'devices.{device_type}[{i}] 缺少 {key}')
                name = dev.get('name')
                if name in seen:
                    errors.append(f'devices.{device_type} 有重複名稱: {name}')
                if name:
                    seen.add(name)
                if dev.get('port') not in serial_ports:
                    errors.append(f'devices.{device_type}[{i}] 的 port 未定義於 serial_ports')
                if device_type == 'ac' and dev.get('reader_type') not in ['ac_type_1', 'ac_type_2', 'ac_type_3']:
                    errors.append(f'devices.ac[{i}] reader_type 必須是 ac_type_1/ac_type_2/ac_type_3')
                if device_type == 'meter3p' and dev.get('reader_type', 'meter_default') not in ['meter_default', 'powermeter_2']:
                    errors.append(f'devices.meter3p[{i}] reader_type 必須是 meter_default/powermeter_2')
        for device_type, token_map in data.get('access_tokens', {}).items():
            if device_type not in allowed_device_types:
                errors.append(f'不支援的 token type: {device_type}')
            if not isinstance(token_map, dict):
                errors.append(f'access_tokens.{device_type} 必須是 dict')
        sec = data.get('security', {})
        if not sec.get('username'):
            errors.append('security.username 不可為空')
        if not sec.get('password'):
            errors.append('security.password 不可為空')
        gtw = data.get('gateway', {})
        if int(gtw.get('modbus_retry_count', 0)) < 1:
            errors.append('gateway.modbus_retry_count 至少要 1')
        if int(gtw.get('mqtt_publish_retry_count', 0)) < 1:
            errors.append('gateway.mqtt_publish_retry_count 至少要 1')
        return {'ok': not errors, 'errors': errors}
