#!/bin/bash

# 网站监控通知脚本示例
# 此脚本会在监控的网站返回非 200 状态码时被调用
# 所有相关信息通过环境变量传递

# 可用的环境变量:
# ALERT_MONITOR_ID     - 监控项 ID
# ALERT_MONITOR_NAME   - 监控项名称
# ALERT_URL            - 被监控的 URL
# ALERT_STATUS_CODE    - HTTP 状态码 (0 表示连接失败)
# ALERT_MESSAGE        - 错误消息
# ALERT_TRIGGERED_AT   - 告警触发时间
# ALERT_TYPE           - 告警类型: "down" (故障) 或 "resolved" (恢复)

LOG_FILE="/var/log/website_monitor.log"
TIMESTAMP=$(date "+%Y-%m-%d %H:%M:%S")

# 日志函数
log_message() {
    echo "[$TIMESTAMP] $1" >> "$LOG_FILE"
    echo "[$TIMESTAMP] $1"
}

# 发送邮件通知 (示例)
send_email() {
    local subject="$1"
    local body="$2"
    
    # 这里可以替换为实际的邮件发送命令
    # 例如使用 sendmail, mail, 或其他邮件服务
    log_message "EMAIL (示例): Subject: $subject"
    log_message "EMAIL Body: $body"
}

# 发送 Slack 通知 (示例)
send_slack() {
    local message="$1"
    
    # Slack webhook URL
    # SLACK_WEBHOOK="https://hooks.slack.com/services/xxx/xxx/xxx"
    
    # 这里可以替换为实际的 Slack 通知
    log_message "SLACK (示例): $message"
}

# 主逻辑
main() {
    log_message "========== 网站监控通知 =========="
    
    # 打印所有环境变量 (调试用)
    log_message "监控项 ID: $ALERT_MONITOR_ID"
    log_message "监控项名称: $ALERT_MONITOR_NAME"
    log_message "URL: $ALERT_URL"
    log_message "状态码: $ALERT_STATUS_CODE"
    log_message "消息: $ALERT_MESSAGE"
    log_message "触发时间: $ALERT_TRIGGERED_AT"
    log_message "告警类型: $ALERT_TYPE"
    
    # 根据告警类型处理
    if [ "$ALERT_TYPE" = "down" ]; then
        log_message "⚠️  网站故障告警!"
        
        # 准备通知内容
        subject="[告警] 网站 $ALERT_MONITOR_NAME 故障"
        body="网站 $ALERT_MONITOR_NAME ($ALERT_URL) 出现故障。
状态码: $ALERT_STATUS_CODE
错误信息: $ALERT_MESSAGE
触发时间: $ALERT_TRIGGERED_AT"
        
        # 发送通知
        send_email "$subject" "$body"
        send_slack "⚠️  网站故障: $ALERT_MONITOR_NAME - $ALERT_URL - 状态码: $ALERT_STATUS_CODE"
        
    elif [ "$ALERT_TYPE" = "resolved" ]; then
        log_message "✅ 网站恢复正常!"
        
        # 准备通知内容
        subject="[恢复] 网站 $ALERT_MONITOR_NAME 已恢复"
        body="网站 $ALERT_MONITOR_NAME ($ALERT_URL) 已恢复正常。
恢复时间: $ALERT_TRIGGERED_AT"
        
        # 发送通知
        send_email "$subject" "$body"
        send_slack "✅ 网站恢复: $ALERT_MONITOR_NAME - $ALERT_URL"
    fi
    
    log_message "=================================="
}

# 运行主函数
main
