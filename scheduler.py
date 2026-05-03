import requests
import time
import json
from datetime import datetime
from typing import Optional, List, Dict, Any
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_MISSED, EVENT_JOB_EXECUTED
import logging
import concurrent.futures
import threading

from database import SessionLocal, Monitor, Alert, CheckLog, NotificationConfig
from notifier import notifier
from utils import sensitive_data_manager

logger = logging.getLogger(__name__)

DEFAULT_CHECK_TIMEOUT = 10
DEFAULT_NOTIFICATION_TIMEOUT = 30
MAX_PARALLEL_CHECKS = 10


class MonitorScheduler:
    def __init__(self):
        self.scheduler = BackgroundScheduler(
            job_defaults={
                'coalesce': True,
                'max_instances': 1,
                'misfire_grace_time': 30,
            }
        )
        self.job_id = "check_all_monitors"
        self._lock = threading.Lock()
        self._is_running = False
        self._setup_event_listeners()

    def _setup_event_listeners(self):
        def error_listener(event):
            if event.exception:
                logger.error(
                    f"Job {event.job_id} failed: {event.exception}\n"
                    f"Traceback: {event.traceback}"
                )
        
        def missed_listener(event):
            logger.warning(
                f"Job {event.job_id} missed execution at {event.scheduled_run_time}"
            )
        
        def executed_listener(event):
            logger.debug(f"Job {event.job_id} executed successfully")
        
        self.scheduler.add_listener(error_listener, EVENT_JOB_ERROR)
        self.scheduler.add_listener(missed_listener, EVENT_JOB_MISSED)
        self.scheduler.add_listener(executed_listener, EVENT_JOB_EXECUTED)

    def start(self, check_interval: int = 60):
        if self.scheduler.running:
            logger.info("Scheduler is already running")
            return
        
        self.scheduler.add_job(
            self._check_all_monitors_wrapper,
            trigger=IntervalTrigger(seconds=check_interval),
            id=self.job_id,
            name="Check all monitors",
            replace_existing=True,
        )
        
        self.scheduler.start()
        logger.info(
            f"Scheduler started with check interval of {check_interval} seconds. "
            f"Parallel checks: {MAX_PARALLEL_CHECKS}, Timeout: {DEFAULT_CHECK_TIMEOUT}s"
        )

    def stop(self, wait: bool = True):
        if self.scheduler.running:
            self.scheduler.shutdown(wait=wait)
            logger.info("Scheduler stopped")
        else:
            logger.info("Scheduler is not running")

    def _check_all_monitors_wrapper(self):
        with self._lock:
            if self._is_running:
                logger.warning("Previous check cycle still running, skipping this interval")
                return
            self._is_running = True
        
        try:
            self.check_all_monitors()
        finally:
            with self._lock:
                self._is_running = False

    def check_all_monitors(self):
        db = SessionLocal()
        try:
            monitors = db.query(Monitor).filter(Monitor.is_active == True).all()
            
            if not monitors:
                logger.debug("No active monitors to check")
                return
            
            logger.info(f"Checking {len(monitors)} monitors...")
            
            monitor_ids = [m.id for m in monitors]
            results = self._check_monitors_parallel(monitor_ids)
            
            for monitor_id, result in results.items():
                monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
                if monitor:
                    self._update_monitor_status(db, monitor, result)
            
            db.commit()
            logger.info(f"Check cycle completed for {len(monitors)} monitors")
            
        except Exception as e:
            logger.error(f"Error in check_all_monitors: {str(e)}", exc_info=True)
            db.rollback()
        finally:
            db.close()

    def _check_monitors_parallel(self, monitor_ids: List[int]) -> Dict[int, Dict[str, Any]]:
        results = {}
        
        def check_single(monitor_id: int) -> tuple:
            db = SessionLocal()
            try:
                monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
                if not monitor:
                    return monitor_id, None
                
                result = self._perform_check(monitor)
                return monitor_id, result
            except Exception as e:
                logger.error(f"Error checking monitor {monitor_id}: {str(e)}")
                return monitor_id, None
            finally:
                db.close()
        
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(MAX_PARALLEL_CHECKS, len(monitor_ids))
        ) as executor:
            future_to_id = {
                executor.submit(check_single, mid): mid 
                for mid in monitor_ids
            }
            
            for future in concurrent.futures.as_completed(future_to_id):
                monitor_id, result = future.result()
                if result:
                    results[monitor_id] = result
        
        return results

    def _perform_check(self, monitor: Monitor) -> Dict[str, Any]:
        start_time = time.time()
        status_code = None
        error_message = None
        response_time_ms = None
        
        try:
            response = requests.get(
                monitor.url,
                timeout=DEFAULT_CHECK_TIMEOUT,
                headers={"User-Agent": "Website-Monitor/1.0"},
                allow_redirects=True,
            )
            status_code = response.status_code
            response_time_ms = int((time.time() - start_time) * 1000)
            
        except requests.exceptions.ConnectionError as e:
            status_code = 0
            error_message = f"Connection failed: {str(e)}"
            response_time_ms = int((time.time() - start_time) * 1000)
            
        except requests.exceptions.Timeout:
            status_code = 0
            error_message = f"Request timeout after {DEFAULT_CHECK_TIMEOUT}s"
            response_time_ms = int((time.time() - start_time) * 1000)
            
        except requests.exceptions.RequestException as e:
            status_code = 0
            error_message = f"Request error: {str(e)}"
            response_time_ms = int((time.time() - start_time) * 1000)
        
        return {
            "status_code": status_code,
            "error_message": error_message,
            "response_time_ms": response_time_ms,
            "checked_at": datetime.utcnow(),
        }

    def _update_monitor_status(
        self, 
        db, 
        monitor: Monitor, 
        result: Dict[str, Any]
    ):
        check_log = CheckLog(
            monitor_id=monitor.id,
            status_code=result["status_code"],
            response_time_ms=result["response_time_ms"],
            checked_at=result["checked_at"],
        )
        db.add(check_log)
        
        monitor.last_checked_at = result["checked_at"]
        monitor.last_status = result["status_code"]
        
        if result["status_code"] != 200:
            self._handle_failure(
                db, 
                monitor, 
                result["status_code"], 
                result["error_message"] or f"Non-200 status code: {result['status_code']}"
            )
        else:
            self._handle_success(db, monitor)

    def _handle_failure(self, db, monitor: Monitor, status_code: int, message: str):
        existing_alert = (
            db.query(Alert)
            .filter(
                Alert.monitor_id == monitor.id,
                Alert.is_resolved == False,
            )
            .first()
        )
        
        if not existing_alert:
            alert = Alert(
                monitor_id=monitor.id,
                status_code=status_code,
                message=message,
                triggered_at=datetime.utcnow(),
                is_resolved=False,
            )
            db.add(alert)
            db.flush()
            
            logger.warning(
                f"Alert triggered for monitor '{monitor.name}' ({monitor.url}): "
                f"Status {status_code} - {message}"
            )
            
            self._trigger_notifications(db, monitor, alert, alert_type="down")

    def _handle_success(self, db, monitor: Monitor):
        existing_alert = (
            db.query(Alert)
            .filter(
                Alert.monitor_id == monitor.id,
                Alert.is_resolved == False,
            )
            .first()
        )
        
        if existing_alert:
            existing_alert.is_resolved = True
            existing_alert.resolved_at = datetime.utcnow()
            
            logger.info(
                f"Alert resolved for monitor '{monitor.name}' ({monitor.url})"
            )
            
            self._trigger_notifications(db, monitor, existing_alert, alert_type="resolved")

    def _trigger_notifications(
        self, 
        db, 
        monitor: Monitor, 
        alert: Alert, 
        alert_type: str
    ):
        notification_configs = (
            db.query(NotificationConfig)
            .filter(NotificationConfig.is_active == True)
            .all()
        )
        
        if not notification_configs:
            logger.debug("No active notification configurations found")
            return
        
        alert_data = {
            "monitor_id": monitor.id,
            "monitor_name": monitor.name,
            "url": monitor.url,
            "status_code": alert.status_code,
            "message": alert.message,
            "triggered_at": alert.triggered_at.isoformat() if alert.triggered_at else None,
            "alert_type": alert_type,
        }
        
        for config in notification_configs:
            try:
                config_dict = json.loads(config.config)
                config_dict = sensitive_data_manager.decrypt_config(
                    config_dict, 
                    config.type
                )
                
                success = notifier.send_notification(
                    notification_type=config.type,
                    config=config_dict,
                    alert_data=alert_data,
                )
                
                if success:
                    logger.info(f"Notification '{config.name}' sent successfully")
                else:
                    logger.error(f"Notification '{config.name}' failed")
                    
            except json.JSONDecodeError:
                logger.error(f"Invalid JSON config for notification '{config.name}'")
            except Exception as e:
                logger.error(
                    f"Error sending notification '{config.name}': {str(e)}", 
                    exc_info=True
                )

    def check_single_monitor_now(self, monitor_id: int) -> Optional[Dict[str, Any]]:
        db = SessionLocal()
        try:
            monitor = db.query(Monitor).filter(Monitor.id == monitor_id).first()
            if not monitor:
                return None
            
            result = self._perform_check(monitor)
            self._update_monitor_status(db, monitor, result)
            db.commit()
            
            return result
        except Exception as e:
            logger.error(f"Error in manual check: {str(e)}", exc_info=True)
            db.rollback()
            return None
        finally:
            db.close()


monitor_scheduler = MonitorScheduler()
