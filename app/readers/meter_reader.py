# -*- coding: utf-8 -*-
import logging
import struct
import time
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusException


class MeterReader:
    def __init__(
        self,
        baudrate=9600,
        parity='N',
        stopbits=1,
        bytesize=8,
        timeout=1,
        serial_config_getter=None,
    ):
        self.default_baudrate = baudrate
        self.default_parity = parity
        self.default_stopbits = stopbits
        self.default_bytesize = bytesize
        self.default_timeout = timeout
        self.serial_config_getter = serial_config_getter or (lambda port: {})

    def _get_client(self, port):
        cfg = self.serial_config_getter(port) or {}
        return ModbusSerialClient(
            port=port,
            baudrate=cfg.get('baudrate', self.default_baudrate),
            parity=cfg.get('parity', self.default_parity),
            stopbits=cfg.get('stopbits', self.default_stopbits),
            bytesize=cfg.get('bytesize', self.default_bytesize),
            timeout=cfg.get('timeout', self.default_timeout),
        )

    def _read_registers(self, client, slave_id, address, count):
        result = client.read_holding_registers(address=address, count=count, device_id=slave_id)
        if result.isError():
            raise Exception(f'讀取失敗: address={address}, count={count}, result={result}')
        return result.registers

    def _read_holding_registers(self, port, address, count, slave_id):
        client = self._get_client(port)
        try:
            if not client.connect():
                raise Exception(f'無法連線到設備: {port}')
            return self._read_registers(client, slave_id, address, count)
        finally:
            try:
                client.close()
            except Exception:
                pass

    @staticmethod
    def _safe_round(value, digits=2):
        try:
            return round(float(value), digits)
        except Exception:
            return 0

    @staticmethod
    def convert_value(val):
        if 0 <= val <= 32767:
            return val * 0.001
        if 32768 <= val <= 65535:
            return ((65535 - val) * (-0.001))
        return 0

    @staticmethod
    def conv(num1, num2):
        num1_negative = (num1 >> 15) & 0x1
        num2_negative = (num2 >> 15) & 0x1

        num1_conv = (0xFFFF - num1) * (-1) if num1_negative == 1 else num1
        num2_conv = (0xFFFF - num2) * (-1) if num2_negative == 1 else num2
        return (num2_conv * 32768) + num1_conv

    @staticmethod
    def kwhconv(num1, num2):
        return (num2 * 65536) + num1

    @staticmethod
    def voltage_conv(num1, num2):
        return round(((num1 << 16) | num2) / 10, 1)

    @staticmethod
    def current_conv(num1, num2):
        return round(((num1 << 16) | num2) / 1000, 1)

    @staticmethod
    def kw_conv(num1, num2):
        combined_num = (num1 << 16) | num2
        return struct.pack('i', combined_num)

    @staticmethod
    def _build_default_values(alive=0):
        return {
            'voltage_r_s': 0,
            'voltage_s_t': 0,
            'voltage_t_r': 0,
            'current_r': 0,
            'current_s': 0,
            'current_t': 0,
            'frequency': 0,
            'power': 0,
            'power_kva': 0,
            'pf': 0,
            'energy': 0,
            'immediate_demand': 0,
            'alive': alive,
        }

    def read_data2byte(self, port, add, count, slave_id):
        registers = self._read_holding_registers(port, add, count, slave_id)
        if registers is None or len(registers) < 2:
            return None
        return (registers[1] << 16) + registers[0]

    def read_data1byte(self, port, add, count, slave_id):
        registers = self._read_holding_registers(port, add, count, slave_id)
        if registers is None or len(registers) < 1:
            return None
        return registers[0]

    def read_3d3w(self, port, slave_id):
        powermeter = [0] * 13
        try:
            v = self.read_data2byte(port, 26, 2, slave_id)
            if v is not None:
                powermeter[0] = round(v * 0.1, 1)

            v = self.read_data2byte(port, 28, 2, slave_id)
            if v is not None:
                powermeter[1] = round(v * 0.1, 1)

            v = self.read_data2byte(port, 30, 2, slave_id)
            if v is not None:
                powermeter[2] = round(v * 0.1, 1)

            v = self.read_data2byte(port, 32, 2, slave_id)
            if v is not None:
                powermeter[3] = round(v * 0.001, 1)

            v = self.read_data2byte(port, 34, 2, slave_id)
            if v is not None:
                powermeter[4] = round(v * 0.001, 1)

            v = self.read_data2byte(port, 36, 2, slave_id)
            if v is not None:
                powermeter[5] = round(v * 0.001, 1)

            v = self.read_data2byte(port, 44, 2, slave_id)
            if v is not None:
                powermeter[6] = round(v * 0.1, 1)

            v = self.read_data2byte(port, 38, 2, slave_id)
            if v is not None:
                powermeter[7] = round(v * 0.001, 1)

            v = self.read_data2byte(port, 40, 2, slave_id)
            if v is not None:
                powermeter[8] = round(v * 0.001, 1)

            v = self.read_data1byte(port, 123, 2, slave_id)
            if v is not None:
                powermeter[9] = round(v * 0.001, 1)

            v = self.read_data2byte(port, 86, 2, slave_id)
            if v is not None:
                powermeter[10] = round(v * 0.01, 1)

            v = self.read_data2byte(port, 52, 2, slave_id)
            if v is not None:
                powermeter[11] = round(v * 0.001, 2)

            powermeter[12] = 1
        except Exception as e:
            logging.error(f'[MeterReader] read_3d3w failed: port={port} slave_id={slave_id} error={e}')
            powermeter[12] = 0

        return {
            'voltage_r_s': powermeter[0],
            'voltage_s_t': powermeter[1],
            'voltage_t_r': powermeter[2],
            'current_r': powermeter[3],
            'current_s': powermeter[4],
            'current_t': powermeter[5],
            'frequency': powermeter[6],
            'power': powermeter[7],
            'power_kva': powermeter[8],
            'pf': powermeter[9],
            'energy': powermeter[10],
            'immediate_demand': powermeter[11],
            'alive': powermeter[12],
        }

    def read_powermeter2_data(self, port, slave_id, cound=0):
        client = None
        try:
            client = self._get_client(port)
            if not client.connect():
                raise Exception(f'無法連線到設備: {port}')

            power_voltage_data = self._read_registers(client, slave_id, 4105, 8)
            voltage_r_s = self.voltage_conv(power_voltage_data[0], power_voltage_data[1])
            voltage_s_t = self.voltage_conv(power_voltage_data[2], power_voltage_data[3])
            voltage_t_r = self.voltage_conv(power_voltage_data[4], power_voltage_data[5])
            voltage_avg = self.voltage_conv(power_voltage_data[6], power_voltage_data[7])

            i_reg_addr = 5120 + 768 * int(cound)
            power_current_data = self._read_registers(client, slave_id, i_reg_addr, 8)
            current_r = self.current_conv(power_current_data[0], power_current_data[1])
            current_s = self.current_conv(power_current_data[2], power_current_data[3])
            current_t = self.current_conv(power_current_data[4], power_current_data[5])
            current_avg = self.current_conv(power_current_data[6], power_current_data[7])

            power_freq_data = self._read_registers(client, slave_id, 4096, 1)
            frequency = round(power_freq_data[0] * 0.01, 2)

            kw_reg_addr = 5128 + 768 * int(cound)
            power_kw_data = self._read_registers(client, slave_id, kw_reg_addr, 8)
            power_kw_avg = self.conv(power_kw_data[7], power_kw_data[6])

            kvar_reg_addr = 5136 + 768 * int(cound)
            power_kvar_data = self._read_registers(client, slave_id, kvar_reg_addr, 8)
            power_kvar_avg = self.conv(power_kvar_data[7], power_kvar_data[6])

            pf_reg_addr = 5155 + 768 * int(cound)
            power_factor_data = self._read_registers(client, slave_id, pf_reg_addr, 1)
            pf = round(self.convert_value(power_factor_data[0]), 2)

            kwh_reg_addr = 5194 + 768 * int(cound)
            energy_kwh_data = self._read_registers(client, slave_id, kwh_reg_addr, 2)
            energy = self.kwhconv(energy_kwh_data[1], energy_kwh_data[0]) * 0.1

            kvah_reg_addr = 5202 + 768 * int(cound)
            energy_kvah_data = self._read_registers(client, slave_id, kvah_reg_addr, 2)
            energy_kvah = self.kwhconv(energy_kvah_data[1], energy_kvah_data[0]) * 0.1

            dm_reg_addr = 5168 + 768 * int(cound)
            demand_data = self._read_registers(client, slave_id, dm_reg_addr, 2)
            immediate_demand = self.conv(demand_data[1], demand_data[0])

            kvas_reg_addr = 5144 + 768 * int(cound)
            power_kvas_data = self._read_registers(client, slave_id, kvas_reg_addr, 8)
            power_kva_avg = self.conv(power_kvas_data[7], power_kvas_data[6])

            return {
                'voltage_r_s': self._safe_round(voltage_r_s, 2),
                'voltage_s_t': self._safe_round(voltage_s_t, 2),
                'voltage_t_r': self._safe_round(voltage_t_r, 2),
                'current_r': self._safe_round(current_r, 2),
                'current_s': self._safe_round(current_s, 2),
                'current_t': self._safe_round(current_t, 2),
                'frequency': self._safe_round(frequency, 2),
                'power': self._safe_round(power_kw_avg * 0.001, 2),
                'power_kva': self._safe_round(power_kva_avg * 0.001, 2),
                'pf': self._safe_round(pf, 2),
                'energy': self._safe_round(energy, 2),
                'immediate_demand': self._safe_round(immediate_demand * 0.001, 2),
                'alive': 1,
                'voltage_avg': self._safe_round(voltage_avg, 2),
                'current_avg': self._safe_round(current_avg, 2),
                'power_kvar': self._safe_round(power_kvar_avg * 0.001, 2),
                'energy_kvah': self._safe_round(energy_kvah, 2),
            }

        except ModbusException as e:
            logging.error(f'[MeterReader] ModbusException: port={port} slave_id={slave_id} cound={cound} error={e}')
            return self._build_default_values(alive=0)
        except Exception as e:
            logging.error(f'[MeterReader] Exception: port={port} slave_id={slave_id} cound={cound} error={e}')
            time.sleep(1)
            return self._build_default_values(alive=0)
        finally:
            if client:
                try:
                    client.close()
                except Exception:
                    pass

    def read_device_data(self, device):
        reader_type = device.get('reader_type', 'meter_default')
        port = device['port']
        slave_id = device['slave_id']
        if reader_type == 'powermeter_2':
            return self.read_powermeter2_data(port, slave_id, device.get('cound', 0))
        return self.read_3d3w(port, slave_id)

    def close_all(self):
        pass


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s | %(levelname)s | %(message)s')

    def serial_config_getter(port):
        serial_map = {
            '/dev/ttyS3': {'baudrate': 9600, 'parity': 'N', 'stopbits': 1, 'bytesize': 8, 'timeout': 5},
            '/dev/ttyS7': {'baudrate': 9600, 'parity': 'N', 'stopbits': 1, 'bytesize': 8, 'timeout': 5},
        }
        return serial_map.get(port, {'baudrate': 9600, 'parity': 'N', 'stopbits': 1, 'bytesize': 8, 'timeout': 5})

    reader = MeterReader(serial_config_getter=serial_config_getter)
    test_devices = [
        {'name': 'pm2_id2_ch0', 'slave_id': 2, 'port': '/dev/ttyS3', 'reader_type': 'powermeter_2', 'cound': 0},
        {'name': 'pm2_id2_ch1', 'slave_id': 2, 'port': '/dev/ttyS3', 'reader_type': 'powermeter_2', 'cound': 1},
        {'name': 'meter_default_01', 'slave_id': 1, 'port': '/dev/ttyS7', 'reader_type': 'meter_default'},
    ]
    for dev in test_devices:
        try:
            data = reader.read_device_data(dev)
            print(f"{dev['name']} -> {data}")
        except Exception as e:
            print(f"{dev['name']} 讀取失敗: {e}")
