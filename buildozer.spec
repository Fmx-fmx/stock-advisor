[app]
title = A股决策助手
package.name = stockadvisor
package.domain = com.yg
source.dir = .
source.include_exts = py,png,jpg,kv,json,svg,txt,yaml,parquet
version = 1.0
# service_only 引导：不依赖 Kivy/requests，只用标准库
requirements = python3
fullscreen = 0

android.archs = arm64-v8a
android.api = 33
android.minapi = 24
android.ndk = 25b
android.accept_sdk_license = True
android.permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK
android.bootstrap = service_only
android.entrypoint = org.kivy.android.PythonService
android.allow_backup = True

[buildozer]
log_level = 2
