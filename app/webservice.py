# -*- coding: utf-8 -*-
import json
from contextlib import asynccontextmanager
from typing import Any, Dict

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from app.config_manager import ConfigManager
from app.gateway_core import GatewayService

config_manager = ConfigManager('config/config.json')
gateway_service = GatewayService('config/config.json')


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = config_manager.load()
    gateway_service.ensure_watchdog_started()
    if cfg.get('gateway', {}).get('auto_start_gateway', True) and cfg.get('gateway', {}).get('enabled', True):
        gateway_service.start()
        gateway_service.audit.log_action('system', 'gateway_auto_start', {'message': '開機自動啟動輪詢'})
    yield
    gateway_service.shutdown()


app = FastAPI(title='Infilink EMS Gateway 控制平台', version='4.0.0', lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=config_manager.load()['security']['secret_key'],
    max_age=config_manager.load()['security'].get('session_max_age_sec', 28800),
)
templates = Jinja2Templates(directory='app/templates')
app.mount('/static', StaticFiles(directory='app/static'), name='static')


class ConfigBody(BaseModel):
    data: Dict[str, Any]


class DeviceTestBody(BaseModel):
    device_type: str
    device_name: str


class PublishBody(BaseModel):
    topic: str
    payload: Any


def current_user(request: Request):
    return request.session.get('user')


def require_login(request: Request):
    user = current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail='未登入')
    return user


@app.get('/', response_class=HTMLResponse)
def root(request: Request):
    if not current_user(request):
        return RedirectResponse('/login', status_code=302)
    cfg = config_manager.load()
    return templates.TemplateResponse(
        request,
        'dashboard.html',
        {
            'app_title': cfg.get('system', {}).get('site_name', 'Infilink EMS Gateway 控制平台'),
            'reader_types': ['ac_type_1', 'ac_type_2', 'ac_type_3'],
            'device_types': ['ac', 'meter3p', 'heatpump'],
            'username': request.session.get('user'),
        },
    )


@app.get('/login', response_class=HTMLResponse)
def login_page(request: Request):
    if current_user(request):
        return RedirectResponse('/', status_code=302)
    return templates.TemplateResponse(request, 'login.html', {'error': None})


@app.post('/login', response_class=HTMLResponse)
def do_login(request: Request, username: str = Form(...), password: str = Form(...)):
    cfg = config_manager.load()['security']
    if username == cfg.get('username') and password == cfg.get('password'):
        request.session['user'] = username
        gateway_service.audit.log_action(username, 'login', {'message': '登入平台'})
        return RedirectResponse('/', status_code=302)
    return templates.TemplateResponse(request, 'login.html', {'error': '帳號或密碼錯誤'})


@app.get('/logout')
def logout(request: Request):
    user = current_user(request)
    if user:
        gateway_service.audit.log_action(user, 'logout', {'message': '登出平台'})
    request.session.clear()
    return RedirectResponse('/login', status_code=302)


@app.get('/api/config')
def get_config(user=Depends(require_login)):
    return config_manager.load()


@app.get('/api/config/export')
def export_config(user=Depends(require_login)):
    return FileResponse(config_manager.path, media_type='application/json', filename='config.json')


@app.post('/api/config/validate')
def validate_config(body: ConfigBody, user=Depends(require_login)):
    return config_manager.validate(body.data)


@app.post('/api/config/save')
def save_config(body: ConfigBody, user=Depends(require_login)):
    result = config_manager.validate(body.data)
    if not result['ok']:
        raise HTTPException(status_code=400, detail=result)
    saved = config_manager.save(body.data)
    gateway_service.refresh_runtime_paths()
    gateway_service.audit.log_action(user, 'config_save', {'summary': '儲存整份設定'})
    return {'ok': True, 'config': saved}


@app.post('/api/config/import')
async def import_config(file: UploadFile = File(...), user=Depends(require_login)):
    raw = await file.read()
    try:
        data = json.loads(raw.decode('utf-8'))
    except Exception:
        raise HTTPException(status_code=400, detail='設定檔不是合法 JSON')
    result = config_manager.validate(data)
    if not result['ok']:
        return JSONResponse(status_code=400, content=result)
    saved = config_manager.save(data)
    gateway_service.refresh_runtime_paths()
    gateway_service.audit.log_action(user, 'config_import', {'filename': file.filename})
    return {'ok': True, 'config': saved}


@app.get('/api/dashboard')
def dashboard_data(user=Depends(require_login)):
    return gateway_service.get_dashboard()


@app.post('/api/gateway/start')
def gateway_start(user=Depends(require_login)):
    gateway_service.audit.log_action(user, 'gateway_start', {})
    return {'ok': gateway_service.start()}


@app.post('/api/gateway/stop')
def gateway_stop(user=Depends(require_login)):
    gateway_service.audit.log_action(user, 'gateway_stop', {})
    return {'ok': gateway_service.stop()}


@app.post('/api/gateway/run-once')
def gateway_run_once(user=Depends(require_login)):
    gateway_service.audit.log_action(user, 'gateway_run_once', {})
    return gateway_service.collect_once()


@app.post('/api/mqtt/test')
def mqtt_test(user=Depends(require_login)):
    result = gateway_service.test_mqtt_connection()
    gateway_service.audit.log_action(user, 'mqtt_test', {'ok': result.get('ok')})
    if not result.get('ok'):
        return JSONResponse(status_code=400, content=result)
    return result


@app.post('/api/mqtt/publish/test')
def mqtt_publish_test(body: PublishBody, user=Depends(require_login)):
    result = gateway_service.publish_test(body.topic, body.payload)
    gateway_service.audit.log_action(user, 'mqtt_publish_test', {'topic': body.topic, 'ok': result.get('ok')})
    if not result.get('ok'):
        return JSONResponse(status_code=400, content=result)
    return result


@app.post('/api/device/test')
def device_test(body: DeviceTestBody, user=Depends(require_login)):
    result = gateway_service.test_device(body.device_type, body.device_name)
    gateway_service.audit.log_action(user, 'device_test', {'device_type': body.device_type, 'device_name': body.device_name, 'ok': result.get('ok')})
    if not result.get('ok'):
        return JSONResponse(status_code=400, content=result)
    return result


@app.post('/api/system/reboot')
def system_reboot(user=Depends(require_login)):
    cfg = config_manager.load()
    if not cfg.get('system', {}).get('allow_reboot_from_web', False):
        raise HTTPException(status_code=403, detail='web reboot 未啟用')
    gateway_service.request_reboot()
    gateway_service.audit.log_action(user, 'reboot', {})
    return {'ok': True, 'message': '已送出重新開機指令'}
