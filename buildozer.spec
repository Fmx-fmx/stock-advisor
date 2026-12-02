[app]
title = A股决策助手
package.name = stockadvisor
package.domain = com.yg
source.dir = .
source.include_exts = py,png,jpg,kv,json,svg,txt,yaml,parquet
version = 1.0
requirements = python3,kivy,android
orientation = portrait
fullscreen = 0

# ---- 以下 android.* 必须写在 [app] 段，buildozer 才认 ----
android.archs = arm64-v8a
android.api = 33
android.minapi = 24
android.ndk = 25b
android.accept_sdk_license = True
android.permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK
android.allow_backup = True
android.debug_manifest_application_arguments = False

[buildozer]
log_level = 2
