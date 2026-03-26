# -*- coding: utf-8 -*-
from pymodbus.client import ModbusSerialClient

class BaseACReader:
    def __init__(self, serial_config_getter=None):
        self.serial_config_getter = serial_config_getter or (lambda port: {'baudrate': 9600, 'parity': 'N', 'stopbits': 1, 'bytesize': 8, 'timeout': 1})
    def _get_client(self, port):
        cfg = self.serial_config_getter(port) or {}
        return ModbusSerialClient(port=port, baudrate=cfg.get('baudrate', 9600), parity=cfg.get('parity', 'N'), stopbits=cfg.get('stopbits', 1), bytesize=cfg.get('bytesize', 8), timeout=cfg.get('timeout', 1))
    @staticmethod
    def to_signed_8bit(value):
        value = value & 0xFF
        return value - 256 if value > 127 else value

class ACReaderType1(BaseACReader):
    def read_ac_data(self, port, slave_id):
        client = self._get_client(port)
        try:
            if not client.connect(): raise Exception(f'無法連線到設備: {port}')
            result = client.read_holding_registers(address=0, count=5, device_id=slave_id)
            if result.isError(): raise Exception(f'讀取失敗: {result}')
            regs = result.registers
            return {'ac_status': regs[0], 'ac_mode': regs[1], 'ac_wind_speed': regs[2], 'ac_set_temperature': regs[3], 'ac_room_temperature': self.to_signed_8bit(regs[4]), 'ac_alive': 1}
        finally:
            client.close()

class ACReaderType2(BaseACReader):
    def read_ac_data(self, port, slave_id):
        client = self._get_client(port)
        try:
            if not client.connect(): raise Exception(f'無法連線到設備: {port}')
            result = client.read_holding_registers(address=0, count=7, device_id=slave_id)
            if result.isError(): raise Exception(f'讀取失敗: {result}')
            regs = result.registers
            return {'ac_status': regs[0], 'ac_mode': regs[3], 'ac_wind_speed': regs[4], 'ac_set_temperature': regs[5] * 0.1, 'ac_room_temperature': regs[6] * 0.1, 'ac_alive': 1}
        finally:
            client.close()

class ACReaderType3(BaseACReader):
    def read_ac_data(self, port, slave_id):
        client = self._get_client(port)
        try:
            if not client.connect(): raise Exception(f'無法連線到設備: {port}')
            result = client.read_holding_registers(address=6000, count=5, device_id=slave_id)
            if result.isError(): raise Exception(f'讀取失敗: {result}')
            regs = result.registers
            return {'ac_status': regs[0], 'ac_mode': regs[1], 'ac_wind_speed': regs[2], 'ac_set_temperature': regs[3], 'ac_room_temperature': regs[4], 'ac_alive': 1}
        finally:
            client.close()

AC_READER_MAP = {'ac_type_1': ACReaderType1, 'ac_type_2': ACReaderType2, 'ac_type_3': ACReaderType3}
