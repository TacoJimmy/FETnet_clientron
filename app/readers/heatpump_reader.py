# -*- coding: utf-8 -*-
import logging
from pymodbus.client import ModbusSerialClient
from pymodbus.exceptions import ModbusException

class HeatPumpReader:
    def __init__(self, serial_config_getter=None):
        self.serial_config_getter = serial_config_getter or (lambda port: {'baudrate': 9600, 'parity': 'N', 'stopbits': 1, 'bytesize': 8, 'timeout': 1})

    def read_heatpump_data(self, port, slave_id):
        client = None
        data = [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0]
        try:
            cfg = self.serial_config_getter(port) or {}
            client = ModbusSerialClient(port=port, baudrate=cfg.get('baudrate', 9600), bytesize=cfg.get('bytesize', 8), parity=cfg.get('parity', 'N'), stopbits=cfg.get('stopbits', 1), timeout=cfg.get('timeout', 1))
            if not client.connect(): return self._build_values(data)
            status = client.read_holding_registers(address=1, count=4, device_id=slave_id)
            temp = client.read_holding_registers(address=5, count=6, device_id=slave_id)
            error = client.read_holding_registers(address=31, count=1, device_id=slave_id)
            if status.isError() or temp.isError() or error.isError(): return self._build_values(data)
            data[1] = status.registers[1]
            if status.registers[0] in [2, 3]:
                data[0] = 1; data[2] = 1
            elif status.registers[0] == 4:
                data[0] = 1; data[2] = 0
            else:
                data[0] = 0; data[2] = 1
            data[3] = error.registers[0]
            data[5] = temp.registers[0]; data[6] = temp.registers[1]; data[7] = temp.registers[4]; data[8] = temp.registers[5]; data[9] = temp.registers[2]
            data[10] = round(data[5] / (data[5] - data[9]), 1) if (data[5] - data[9]) != 0 else 0
            data[11] = 1
            return self._build_values(data)
        except ModbusException as e:
            logging.error(f'[HeatPump] ModbusException: {e}')
            return self._build_values(data)
        except Exception as e:
            logging.error(f'[HeatPump] Exception: {e}')
            return self._build_values(data)
        finally:
            if client:
                try: client.close()
                except Exception: pass

    def _build_values(self, data):
        return {
            'heatpump_status': data[0], 'heatpump_mode': data[1], 'heatpump_error_code': data[2], 'heatpump_alarm': data[3],
            'heatpump_inlet_temperature': data[6], 'heatpump_outlet_temperature': data[5],
            'heatpump_chilled_water_inlet_temperature': data[7], 'heatpump_chilled_water_outlet_temperature': data[8],
            'heatpump_cop': data[10], 'alive': data[11],
        }
