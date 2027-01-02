"""在线授权客户端：连公共发卡服务 license-hub（Cloudflare Worker，
源码 E:\workspace\2026\autobrowser-v1\license-server）。

与 desktop/online-link.js 同一套协议，但只做「激活 / 心跳 / 释放 / 状态」，
订单事件、远程指令、计费接码都是 AutoBrowser 专属，复盘助手用不到。

口径对齐（便于排障时两边对照）：
  · 机器标识：data/machine-id 随机 UUID 持久化；machineCode = sha256 前 16 位大写。
  · 状态落盘：data/online-license.json（key/token/expiresAt/…）。
  · Token 是服务端签发/校验的黑盒，本地只判 expiresAt（30 天），短时断网不影响使用。
"""
import hashlib
import json
import os
import platform
import time
import urllib.error
import urllib.request
import uuid

import data as D

SERVER_URL = "https://license.baitiane.top"
PRODUCT = "fupan"
CLIENT_VERSION = "FuPan/1.0"
TIMEOUT = 15

# 服务端错误码（E:\workspace\2026\autobrowser-v1\license-server\src\index.js ERR 表）；吊销要清本地状态，其余原样抛给 UI
CODE_REVOKED = "LK-1002"


def _data_dir():
    d = os.path.join(D.base_dir(), "data")
    os.makedirs(d, exist_ok=True)
    return d


def _state_path():
    return os.path.join(_data_dir(), "online-license.json")


def _machine_id_path():
    return os.path.join(_data_dir(), "machine-id")


# ---------- 机器标识 ----------

def machine_hash():
    """安装随机 UUID，持久化在 data/machine-id（服务端按它占设备名额）。"""
    p = _machine_id_path()
    try:
        with open(p, encoding="utf-8") as f:
            v = f.read().strip()
            if v:
                return v
    except OSError:
        pass
    mid = str(uuid.uuid4())
    with open(p, "w", encoding="utf-8") as f:
        f.write(mid)
    return mid


def machine_code():
    return hashlib.sha256(machine_hash().encode("utf-8")).hexdigest().upper()[:16]


# ---------- HTTP ----------

def _post(path, body, token=""):
    req = urllib.request.Request(
        SERVER_URL + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 # 必须自带 UA：域名前面有 Cloudflare 浏览器完整性检查，会拦 Python 默认的
                 # "Python-urllib/x.y"（HTTP 403、响应体 error code: 1010），请求根本到不了发卡服务
                 "User-Agent": CLIENT_VERSION,
                 **({"Authorization": "Bearer " + token} if token else {})},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        # 服务端业务错误也是 JSON 体（{ok:false, code, message}），取出来别浪费
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            raise OSError("授权服务返回 HTTP %s" % e.code) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise OSError("授权服务连接失败：%s" % (getattr(e, "reason", e) or e)) from e


# ---------- 状态落盘 ----------

def _read_state():
    try:
        with open(_state_path(), encoding="utf-8") as f:
            j = json.load(f)
        return j if isinstance(j, dict) and isinstance(j.get("token"), str) else None
    except (OSError, ValueError):
        return None


def _write_state(st):
    with open(_state_path(), "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=2)


def _clear_state():
    try:
        os.remove(_state_path())
    except OSError:
        pass


# ---------- 对外动作 ----------

def activate(key):
    """在线激活：换 Token + 设备名额。成功返回 status()；失败抛异常（服务端中文文案）。"""
    k = "".join(str(key or "").split()).upper()
    if not k:
        raise ValueError("请输入授权码")
    r = _post("/api/v1/license/activate", {
        "key": k,
        "machineHash": machine_hash(),
        "machineCode": machine_code(),
        "deviceName": platform.node() or "",
        "osVersion": "%s %s" % (platform.system(), platform.release()),
        "clientVersion": CLIENT_VERSION,
        "product": PRODUCT,
    })
    if not r.get("ok"):
        raise RuntimeError(r.get("message") or "激活失败")
    d = r.get("data") or {}
    _write_state({
        "key": k,
        "token": d.get("token") or "",
        "deviceSecret": d.get("deviceSecret") or "",
        "customer": d.get("customer") or "",
        "expiry": d.get("expiry") or "",
        "expiresAt": int(d.get("expiresAt") or 0) or int(time.time() * 1000) + 30 * 86400000,
        "activatedAt": int(time.time() * 1000),
    })
    return status()


def heartbeat():
    """续 Token：成功刷新 expiresAt；吊销（LK-1002）清本地状态。返回 status()，失败抛异常。"""
    st = _read_state()
    if not st:
        return status()
    r = _post("/api/v1/license/heartbeat",
              {"key": st.get("key"), "machineHash": machine_hash(),
               "clientVersion": CLIENT_VERSION, "product": PRODUCT},
              token=st.get("token"))
    if not r.get("ok"):
        if r.get("code") == CODE_REVOKED:
            _clear_state()
            return status()
        raise RuntimeError(r.get("message") or "网络异常")
    d = r.get("data") or {}
    st["token"] = d.get("token") or st["token"]
    if d.get("expiresAt"):
        st["expiresAt"] = int(d["expiresAt"])
    _write_state(st)
    return status()


def deactivate():
    """注销本机（释放设备名额）。服务端没送达也照清本地，不阻塞退出。"""
    st = _read_state()
    if not st:
        return status()
    try:
        _post("/api/v1/license/deactivate",
              {"key": st.get("key"), "machineHash": machine_hash()},
              token=st.get("token"))
    except OSError:
        pass
    _clear_state()
    return status()


def status():
    """当前授权状态（启动闸 / 关于页用）。active 只看本地 Token 是否过期。"""
    st = _read_state()
    if not st:
        return {"active": False, "key": "", "customer": "", "expiry": "", "daysLeft": 0}
    left_ms = int(st.get("expiresAt") or 0) - int(time.time() * 1000)
    return {
        "active": left_ms > 0 and bool(st.get("token")),
        "key": st.get("key") or "",
        "customer": st.get("customer") or "",
        "expiry": st.get("expiry") or "",
        "daysLeft": max(0, -(-left_ms // 86400000)),
    }
