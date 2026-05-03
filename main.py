from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Optional
from datetime import datetime, timedelta
import logging
import json
import os
from contextlib import asynccontextmanager

from database import get_db, init_db, Monitor, Alert, CheckLog, NotificationConfig
from schemas import (
    MonitorCreate, MonitorUpdate, MonitorResponse,
    AlertResponse, CheckLogResponse,
    NotificationConfigCreate, NotificationConfigResponse
)
from scheduler import monitor_scheduler
from utils import sensitive_data_manager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    monitor_scheduler.start(check_interval=60)
    logger.info("Application started")
    yield
    monitor_scheduler.stop()
    logger.info("Application stopped")


app = FastAPI(
    title="Website Monitor API",
    description="网站存活监控 API 服务 - 支持定时检查、告警通知、敏感数据加密、可视化面板",
    version="1.2.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if os.path.exists(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def _mask_notification_config(config: NotificationConfig) -> dict:
    config_dict = {
        "id": config.id,
        "name": config.name,
        "type": config.type,
        "is_active": config.is_active,
        "created_at": config.created_at,
    }
    
    try:
        config_json = json.loads(config.config)
        masked_config = sensitive_data_manager.mask_sensitive_data(
            config_json, 
            config.type
        )
        config_dict["config"] = json.dumps(masked_config, ensure_ascii=False)
    except json.JSONDecodeError:
        config_dict["config"] = config.config
    
    return config_dict


@app.get("/", response_class=FileResponse, tags=["Root"])
def root():
    index_path = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {
        "message": "Website Monitor API",
        "version": "1.2.0",
        "docs": "/docs",
        "features": [
            "定时检查 (APScheduler)",
            "并行 URL 检查",
            "超时保护",
            "敏感数据加密存储",
            "多渠道通知 (Email/Slack/Webhook/Script)",
            "可视化监控面板"
        ],
        "endpoints": {
            "monitors": "/monitors",
            "alerts": "/alerts",
            "check_logs": "/check-logs",
            "notifications": "/notifications",
            "dashboard": "/static/index.html"
        }
    }


@app.get("/api/stats", tags=["Dashboard"])
def get_dashboard_stats(db: Session = Depends(get_db)):
    active_monitors = db.query(Monitor).filter(Monitor.is_active == True).count()
    up_monitors = db.query(Monitor).filter(
        Monitor.is_active == True,
        Monitor.last_status == 200
    ).count()
    down_monitors = db.query(Monitor).filter(
        Monitor.is_active == True,
        Monitor.last_status != 200,
        Monitor.last_status != None
    ).count()
    pending_alerts = db.query(Alert).filter(Alert.is_resolved == False).count()
    total_checks = db.query(CheckLog).count()
    
    return {
        "active_monitors": active_monitors,
        "up_monitors": up_monitors,
        "down_monitors": down_monitors,
        "pending_alerts": pending_alerts,
        "total_checks": total_checks
    }


@app.get("/api/stats/uptime", tags=["Dashboard"])
def get_uptime_stats(
    monitor_id: Optional[int] = None,
    hours: int = 24,
    db: Session = Depends(get_db)
):
    since_time = datetime.utcnow() - timedelta(hours=hours)
    
    query = db.query(CheckLog).filter(CheckLog.checked_at >= since_time)
    if monitor_id:
        query = query.filter(CheckLog.monitor_id == monitor_id)
    
    logs = query.order_by(CheckLog.checked_at).all()
    
    if not logs:
        return {"uptime_percentage": 100.0, "checks": [], "message": "No data available"}
    
    success_count = sum(1 for log in logs if log.status_code == 200)
    uptime_percentage = (success_count / len(logs) * 100) if logs else 100.0
    
    checks = [
        {
            "time": log.checked_at.isoformat(),
            "status_code": log.status_code,
            "response_time_ms": log.response_time_ms,
            "monitor_id": log.monitor_id
        }
        for log in logs
    ]
    
    return {
        "uptime_percentage": round(uptime_percentage, 2),
        "total_checks": len(logs),
        "successful_checks": success_count,
        "failed_checks": len(logs) - success_count,
        "checks": checks
    }


@app.get("/api/stats/response-time", tags=["Dashboard"])
def get_response_time_stats(
    monitor_id: Optional[int] = None,
    hours: int = 24,
    db: Session = Depends(get_db)
):
    since_time = datetime.utcnow() - timedelta(hours=hours)
    
    query = db.query(CheckLog).filter(
        CheckLog.checked_at >= since_time,
        CheckLog.response_time_ms != None
    )
    if monitor_id:
        query = query.filter(CheckLog.monitor_id == monitor_id)
    
    logs = query.order_by(CheckLog.checked_at).all()
    
    if not logs:
        return {"avg_response_time_ms": 0, "readings": [], "message": "No data available"}
    
    response_times = [log.response_time_ms for log in logs if log.response_time_ms is not None]
    avg_time = sum(response_times) / len(response_times) if response_times else 0
    min_time = min(response_times) if response_times else 0
    max_time = max(response_times) if response_times else 0
    
    readings = [
        {
            "time": log.checked_at.isoformat(),
            "response_time_ms": log.response_time_ms,
            "monitor_id": log.monitor_id
        }
        for log in logs
    ]
    
    return {
        "avg_response_time_ms": round(avg_time, 2),
        "min_response_time_ms": min_time,
        "max_response_time_ms": max_time,
        "readings_count": len(readings),
        "readings": readings
    }


@app.post("/monitors", response_model=MonitorResponse, tags=["Monitors"])
def create_monitor(monitor: MonitorCreate, db: Session = Depends(get_db)):
    existing = db.query(Monitor).filter(Monitor.url == monitor.url).first()
    if existing:
        raise HTTPException(status_code=400, detail="URL 已被监控")
    
    db_monitor = Monitor(
        name=monitor.name,
        url=monitor.url,
        check_interval=monitor.check_interval,
        is_active=True
    )
    db.add(db_monitor)
    db.commit()
    db.refresh(db_monitor)
    logger.info(f"Created monitor: {db_monitor.name} ({db_monitor.url})")
    return db_monitor


@app.get("/monitors", response_model=List[MonitorResponse], tags=["Monitors"])
def get_monitors(skip: int = 0, limit: int = 100, is_active: Optional[bool] = None, db: Session = Depends(get_db)):
    query = db.query(Monitor)
    if is_active is not None:
        query = query.filter(Monitor.is_active == is_active)
    monitors = query.offset(skip).limit(limit).all()
    return monitors


@app.get("/monitors/{monitor_id}", response_model=MonitorResponse, tags=["Monitors"])
def get_monitor(monitor_id: int, db: Session = Depends(get_db)):
    monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
    if monitor is None:
        raise HTTPException(status_code=404, detail="监控项不存在")
    return monitor


@app.put("/monitors/{monitor_id}", response_model=MonitorResponse, tags=["Monitors"])
def update_monitor(monitor_id: int, monitor: MonitorUpdate, db: Session = Depends(get_db)):
    db_monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
    if db_monitor is None:
        raise HTTPException(status_code=404, detail="监控项不存在")
    
    update_data = monitor.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(db_monitor, key, value)
    
    db.commit()
    db.refresh(db_monitor)
    logger.info(f"Updated monitor: {db_monitor.name}")
    return db_monitor


@app.delete("/monitors/{monitor_id}", tags=["Monitors"])
def delete_monitor(monitor_id: int, db: Session = Depends(get_db)):
    db_monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
    if db_monitor is None:
        raise HTTPException(status_code=404, detail="监控项不存在")
    
    db.query(Alert).filter(Alert.monitor_id == monitor_id).delete()
    db.query(CheckLog).filter(CheckLog.monitor_id == monitor_id).delete()
    
    db.delete(db_monitor)
    db.commit()
    logger.info(f"Deleted monitor: {db_monitor.name}")
    return {"message": "监控项已删除"}


@app.get("/monitors/{monitor_id}/check", tags=["Monitors"])
def trigger_check(monitor_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
    if monitor is None:
        raise HTTPException(status_code=404, detail="监控项不存在")
    
    def run_check():
        result = monitor_scheduler.check_single_monitor_now(monitor_id)
        if result:
            logger.info(f"Manual check completed for {monitor.name}: status={result.get('status_code')}")
        else:
            logger.error(f"Manual check failed for {monitor.name}")
    
    background_tasks.add_task(run_check)
    return {
        "message": "检查已触发",
        "monitor": monitor.name,
        "url": monitor.url,
        "note": "检查将在后台执行，结果将记录到数据库"
    }


@app.get("/alerts", response_model=List[AlertResponse], tags=["Alerts"])
def get_alerts(
    skip: int = 0,
    limit: int = 100,
    is_resolved: Optional[bool] = None,
    monitor_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    query = db.query(Alert)
    if is_resolved is not None:
        query = query.filter(Alert.is_resolved == is_resolved)
    if monitor_id is not None:
        query = query.filter(Alert.monitor_id == monitor_id)
    
    alerts = query.order_by(Alert.triggered_at.desc()).offset(skip).limit(limit).all()
    return alerts


@app.get("/alerts/{alert_id}", response_model=AlertResponse, tags=["Alerts"])
def get_alert(alert_id: int, db: Session = Depends(get_db)):
    alert = db.query(Alert).filter(Alert.id == alert_id).first()
    if alert is None:
        raise HTTPException(status_code=404, detail="告警不存在")
    return alert


@app.get("/check-logs", response_model=List[CheckLogResponse], tags=["Check Logs"])
def get_check_logs(
    skip: int = 0,
    limit: int = 100,
    monitor_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    query = db.query(CheckLog)
    if monitor_id is not None:
        query = query.filter(CheckLog.monitor_id == monitor_id)
    
    logs = query.order_by(CheckLog.checked_at.desc()).offset(skip).limit(limit).all()
    return logs


@app.post("/notifications", response_model=NotificationConfigResponse, tags=["Notifications"])
def create_notification_config(config: NotificationConfigCreate, db: Session = Depends(get_db)):
    existing = db.query(NotificationConfig).filter(NotificationConfig.name == config.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="通知配置名称已存在")
    
    try:
        config_dict = json.loads(config.config)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="config 必须是有效的 JSON 字符串")
    
    encrypted_config = sensitive_data_manager.encrypt_config(config_dict, config.type)
    encrypted_config_str = json.dumps(encrypted_config, ensure_ascii=False)
    
    sensitive_fields = sensitive_data_manager.get_sensitive_fields(config.type)
    if sensitive_fields:
        logger.info(
            f"Encrypted sensitive fields {sensitive_fields} for notification config: {config.name}"
        )
    
    db_config = NotificationConfig(
        name=config.name,
        type=config.type,
        config=encrypted_config_str,
        is_active=True
    )
    db.add(db_config)
    db.commit()
    db.refresh(db_config)
    logger.info(f"Created notification config: {db_config.name} (type: {db_config.type})")
    
    return _mask_notification_config(db_config)


@app.get("/notifications", tags=["Notifications"])
def get_notification_configs(db: Session = Depends(get_db)):
    configs = db.query(NotificationConfig).all()
    return [_mask_notification_config(c) for c in configs]


@app.get("/notifications/{config_id}", tags=["Notifications"])
def get_notification_config(config_id: int, db: Session = Depends(get_db)):
    config = db.query(NotificationConfig).filter(NotificationConfig.id == config_id).first()
    if config is None:
        raise HTTPException(status_code=404, detail="通知配置不存在")
    return _mask_notification_config(config)


@app.delete("/notifications/{config_id}", tags=["Notifications"])
def delete_notification_config(config_id: int, db: Session = Depends(get_db)):
    db_config = db.query(NotificationConfig).filter(NotificationConfig.id == config_id).first()
    if db_config is None:
        raise HTTPException(status_code=404, detail="通知配置不存在")
    
    db.delete(db_config)
    db.commit()
    logger.info(f"Deleted notification config: {db_config.name}")
    return {"message": "通知配置已删除"}


@app.get("/health", tags=["Health"])
def health_check(db: Session = Depends(get_db)):
    try:
        db.execute("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    
    scheduler_ok = monitor_scheduler.scheduler.running if monitor_scheduler.scheduler else False
    
    active_monitors = db.query(Monitor).filter(Monitor.is_active == True).count()
    active_notifications = db.query(NotificationConfig).filter(NotificationConfig.is_active == True).count()
    
    return {
        "status": "healthy" if (db_ok and scheduler_ok) else "unhealthy",
        "database": "ok" if db_ok else "error",
        "scheduler": "running" if scheduler_ok else "stopped",
        "stats": {
            "active_monitors": active_monitors,
            "active_notifications": active_notifications
        }
    }
