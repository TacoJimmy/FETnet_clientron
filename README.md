# Infilink EMS Gateway 控制平台（工業版）

## 功能
- FastAPI + HTML 管理介面
- AC / 三相電表 / HeatPump 輪巡
- MQTT 測試、Publish 測試、單台設備測試
- SQLite queue，未送成功資料保留並重送
- Watchdog 監控 worker thread
- 支援 `paho-mqtt==1.6.0` 與 `pymodbus==3.10.0`
- 電表支援兩種 reader_type：`meter_default`、`powermeter_2`

## 啟動
```bash
source /root/infilink/bin/activate
pip install -r requirements.txt
cp config/config.example.json config/config.json
uvicorn app.webservice:app --host 0.0.0.0 --port 8090
```

## Web
- UI: `http://<IP>:8090/`
- API: `http://<IP>:8090/docs`

## 預設登入
- admin / admin1234

## meter3p 設定範例
```json
{
  "name": "meter_pm2_01",
  "slave_id": 2,
  "port": "/dev/ttyS3",
  "reader_type": "powermeter_2",
  "cound": 0
}
```
