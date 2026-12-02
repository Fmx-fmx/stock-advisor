[app]
title = A股决策助手
package.name = stockadvisor
package.domain = com.yg
source.dir = .
source.include_exts = py,png,jpg,kv,json,svg,txt,yaml,parquet
version = 1.0
# 纯标准库 + Kivy，无需 pandas/numpy/flask，构建成功率最高
requirements = python3,kivy,android
orientation = portrait
fullscreen = 0

[android]
archs = arm64-v8a
permissions = INTERNET, ACCESS_NETWORK_STATE, WAKE_LOCK

[buildozer]
log_level = 2
# 自动接受 SDK 许可证，避免构建卡在交互式确认
android.accept_sdk_license = True
