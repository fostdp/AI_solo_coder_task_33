import subprocess
import json
import requests
from typing import Dict, Any, Optional
from datetime import datetime
import logging
import socket

from utils import sensitive_data_manager

logger = logging.getLogger(__name__)

DEFAULT_SMTP_TIMEOUT = 30
DEFAULT_WEBHOOK_TIMEOUT = 10
DEFAULT_SCRIPT_TIMEOUT = 30


class Notifier:
    def __init__(self):
        self.handlers = {
            "webhook": self._send_webhook,
            "script": self._run_script,
            "email": self._send_email,
            "slack": self._send_slack,
        }

    def send_notification(
        self,
        notification_type: str,
        config: Dict[str, Any],
        alert_data: Dict[str, Any],
    ) -> bool:
        handler = self.handlers.get(notification_type)
        if not handler:
            logger.error(f"Unknown notification type: {notification_type}")
            return False
        
        try:
            return handler(config, alert_data)
        except Exception as e:
            logger.error(f"Notification failed: {str(e)}")
            return False

    def _send_webhook(self, config: Dict[str, Any], alert_data: Dict[str, Any]) -> bool:
        url = config.get("url")
        if not url:
            logger.error("No webhook URL configured")
            return False
        
        method = config.get("method", "POST").upper()
        headers = config.get("headers", {"Content-Type": "application/json"})
        timeout = config.get("timeout", DEFAULT_WEBHOOK_TIMEOUT)
        
        payload = {
            "alert": alert_data,
            "timestamp": datetime.utcnow().isoformat(),
        }
        
        try:
            if method == "POST":
                response = requests.post(url, json=payload, headers=headers, timeout=timeout)
            elif method == "GET":
                response = requests.get(url, params=payload, headers=headers, timeout=timeout)
            else:
                logger.error(f"Unsupported HTTP method: {method}")
                return False
            
            success = response.status_code in (200, 201, 202, 204)
            if success:
                logger.info(f"Webhook notification sent to {url}")
            else:
                logger.warning(f"Webhook returned non-success status: {response.status_code}")
            return success
            
        except requests.exceptions.Timeout:
            logger.error(f"Webhook request timed out after {timeout}s: {url}")
            return False
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Webhook connection failed: {str(e)}")
            return False
        except Exception as e:
            logger.error(f"Webhook notification failed: {str(e)}")
            return False

    def _run_script(self, config: Dict[str, Any], alert_data: Dict[str, Any]) -> bool:
        script_path = config.get("script_path")
        if not script_path:
            logger.error("No script path configured")
            return False
        
        timeout = config.get("timeout", DEFAULT_SCRIPT_TIMEOUT)
        
        try:
            env = {
                "ALERT_MONITOR_ID": str(alert_data.get("monitor_id", "")),
                "ALERT_MONITOR_NAME": str(alert_data.get("monitor_name", "")),
                "ALERT_URL": str(alert_data.get("url", "")),
                "ALERT_STATUS_CODE": str(alert_data.get("status_code", "")),
                "ALERT_MESSAGE": str(alert_data.get("message", "")),
                "ALERT_TRIGGERED_AT": str(alert_data.get("triggered_at", "")),
                "ALERT_TYPE": str(alert_data.get("alert_type", "down")),
            }
            
            import os
            env = {**os.environ, **env}
            
            result = subprocess.run(
                [script_path],
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            
            if result.returncode == 0:
                logger.info(f"Script executed successfully: {script_path}")
                return True
            else:
                logger.error(
                    f"Script failed with return code {result.returncode}\n"
                    f"Stdout: {result.stdout}\n"
                    f"Stderr: {result.stderr}"
                )
                return False
                
        except subprocess.TimeoutExpired:
            logger.error(f"Script execution timed out after {timeout}s: {script_path}")
            return False
        except FileNotFoundError:
            logger.error(f"Script not found: {script_path}")
            return False
        except PermissionError:
            logger.error(f"Permission denied for script: {script_path}")
            return False
        except Exception as e:
            logger.error(f"Script execution failed: {str(e)}")
            return False

    def _send_email(self, config: Dict[str, Any], alert_data: Dict[str, Any]) -> bool:
        smtp_server = config.get("smtp_server")
        smtp_port = config.get("smtp_port", 587)
        sender = config.get("sender")
        password = config.get("password")
        recipients = config.get("recipients", [])
        timeout = config.get("timeout", DEFAULT_SMTP_TIMEOUT)
        use_tls = config.get("use_tls", True)
        
        if not all([smtp_server, sender, recipients]):
            logger.error("Incomplete email configuration")
            return False
        
        if not isinstance(recipients, list) or len(recipients) == 0:
            logger.error("No recipients specified")
            return False
        
        try:
            import smtplib
            from email.mime.text import MIMEText
            from email.mime.multipart import MIMEMultipart
            
            alert_type = alert_data.get("alert_type", "down")
            status_code = alert_data.get("status_code", "Unknown")
            
            if alert_type == "resolved":
                subject = f"[RESOLVED] {alert_data.get('monitor_name', 'Unknown')} is back online"
            else:
                subject = f"[ALERT] {alert_data.get('monitor_name', 'Unknown')} - Status {status_code}"
            
            if alert_type == "resolved":
                body = f"""
Website Monitoring - RESOLVED NOTICE
====================================

Monitor Name: {alert_data.get('monitor_name', 'Unknown')}
URL: {alert_data.get('url', 'Unknown')}
Status: BACK ONLINE
Resolved At: {alert_data.get('triggered_at', datetime.utcnow().isoformat())}

The website is now responding normally.

This is an automated notification from the monitoring system.
"""
            else:
                body = f"""
Website Monitoring ALERT
========================

Monitor Name: {alert_data.get('monitor_name', 'Unknown')}
URL: {alert_data.get('url', 'Unknown')}
Status Code: {status_code}
Message: {alert_data.get('message', 'No details available')}
Triggered At: {alert_data.get('triggered_at', datetime.utcnow().isoformat())}

IMMEDIATE ATTENTION REQUIRED

This is an automated notification from the monitoring system.
"""
            
            msg = MIMEMultipart()
            msg["From"] = sender
            msg["To"] = ", ".join(recipients)
            msg["Subject"] = subject
            msg["Date"] = datetime.utcnow().strftime("%a, %d %b %Y %H:%M:%S +0000")
            
            msg.attach(MIMEText(body, "plain"))
            
            original_timeout = socket.getdefaulttimeout()
            socket.setdefaulttimeout(timeout)
            
            try:
                logger.info(f"Connecting to SMTP server {smtp_server}:{smtp_port} (timeout: {timeout}s)")
                
                if smtp_port in (465,):
                    import ssl
                    context = ssl.create_default_context()
                    with smtplib.SMTP_SSL(smtp_server, smtp_port, timeout=timeout, context=context) as server:
                        if password:
                            logger.info(f"Authenticating as {sender}")
                            server.login(sender, password)
                        server.sendmail(sender, recipients, msg.as_string())
                else:
                    with smtplib.SMTP(smtp_server, smtp_port, timeout=timeout) as server:
                        if use_tls:
                            logger.info("Starting TLS")
                            server.ehlo()
                            server.starttls()
                            server.ehlo()
                        
                        if password:
                            logger.info(f"Authenticating as {sender}")
                            server.login(sender, password)
                        
                        server.sendmail(sender, recipients, msg.as_string())
                
                logger.info(f"Email sent successfully to {recipients}")
                return True
                
            finally:
                socket.setdefaulttimeout(original_timeout)
            
        except smtplib.SMTPAuthenticationError:
            logger.error("SMTP authentication failed - check username/password")
            return False
        except smtplib.SMTPConnectError as e:
            logger.error(f"Failed to connect to SMTP server: {str(e)}")
            return False
        except smtplib.SMTPException as e:
            logger.error(f"SMTP error: {str(e)}")
            return False
        except socket.timeout:
            logger.error(f"SMTP connection timed out after {timeout}s")
            return False
        except Exception as e:
            logger.error(f"Email notification failed: {str(e)}", exc_info=True)
            return False

    def _send_slack(self, config: Dict[str, Any], alert_data: Dict[str, Any]) -> bool:
        webhook_url = config.get("webhook_url")
        if not webhook_url:
            logger.error("No Slack webhook URL configured")
            return False
        
        timeout = config.get("timeout", DEFAULT_WEBHOOK_TIMEOUT)
        
        status_code = alert_data.get("status_code", "Unknown")
        alert_type = alert_data.get("alert_type", "down")
        
        if alert_type == "resolved":
            color = "good"
            title = f"✅ RESOLVED: {alert_data.get('monitor_name', 'Unknown')} is back online"
        else:
            color = "danger"
            title = f"🚨 ALERT: {alert_data.get('monitor_name', 'Unknown')} is down"
        
        payload = {
            "attachments": [
                {
                    "color": color,
                    "title": title,
                    "fields": [
                        {"title": "URL", "value": alert_data.get("url", "Unknown"), "short": False},
                        {"title": "Status Code", "value": str(status_code), "short": True},
                        {
                            "title": "Status", 
                            "value": "BACK ONLINE" if alert_type == "resolved" else "DOWN", 
                            "short": True
                        },
                        {"title": "Message", "value": alert_data.get("message", "No details"), "short": False},
                    ],
                    "footer": "Website Monitoring System",
                    "ts": datetime.utcnow().timestamp(),
                }
            ]
        }
        
        try:
            response = requests.post(webhook_url, json=payload, timeout=timeout)
            success = response.status_code in (200, 201, 202, 204)
            if success:
                logger.info("Slack notification sent successfully")
            else:
                logger.warning(f"Slack webhook returned status: {response.status_code}")
            return success
        except requests.exceptions.Timeout:
            logger.error(f"Slack webhook timed out after {timeout}s")
            return False
        except Exception as e:
            logger.error(f"Slack notification failed: {str(e)}")
            return False


notifier = Notifier()
