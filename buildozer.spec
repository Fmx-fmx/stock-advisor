[app]
title = A股决策助手
package.name = stockadvisor
package.domain = com.yg
source.dir = .
source.include_exts = py,png,jpg,kv,json,svg,txt,yaml,parquet
version = 1.1
# pyjnius 提供 Android Intent 调用能力（不引入 kivy/requests 依赖链）
requirements = python3,pyjnius
orientation = portrait
fullscreen = 0

android.archs = arm64-v8a
android.api = 33
android.minapi = 24
android.ndk = 25b
android.accept_sdk_license = True
android.permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK, FOREGROUND_SERVICE, POST_NOTIFICATIONS
android.allow_backup = True
# 前台服务保活，避免被系统清理
android.foreground_service = True
android.foreground_service_notification_title = A股决策助手
android.foreground_service_notification_text = 决策服务运行中

[buildozer]
log_level = 2
