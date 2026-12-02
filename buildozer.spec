[app]
title = A股决策助手
package.name = stockadvisor
package.domain = com.yg
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,html,json,txt,yaml
version = 1.0
requirements = python3,flask,requests,pandas,numpy,akshare,lightgbm,scikit-learn,pyyaml,tqdm
orientation = portrait
fullscreen = 0

[android]
archs = arm64-v8a
permissions = INTERNET, WRITE_EXTERNAL_STORAGE, READ_EXTERNAL_STORAGE, WAKE_LOCK

[buildozer]
log_level = 2
