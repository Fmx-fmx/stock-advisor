[app]
title = A股决策助手
package.name = stockadvisor
package.domain = com.yg
source.dir = .
source.include_exts = py,png,jpg,kv,json,svg,txt,yaml,parquet
version = 1.0
# 固定 charset-normalizer 到有通用 py3-none-any 轮子的版本，
# 避开 PyPI 上 cp314-android 轮子被 pip 拒绝的问题
requirements = python3,kivy,charset-normalizer==3.4.0
orientation = portrait
fullscreen = 0

android.archs = arm64-v8a
android.api = 33
android.minapi = 24
android.ndk = 25b
android.accept_sdk_license = True
android.permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK
android.allow_backup = True

[buildozer]
log_level = 2
