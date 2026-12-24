"""设置与大模型接入。

- 大模型配置保存在 data/settings.json（接口地址、API 密钥、模型等）。
- Windows 下 API 密钥用系统 DPAPI 加密保存（绑定当前 Windows 账户），其他系统明文保存。
- chat() 按 OpenAI 兼容的 /chat/completions 协议调用，DeepSeek、通义千问、智谱、Kimi 等均兼容。
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

import data as D

DEFAULTS = {
    "provider": "自定义",
    "base_url": "",
    "api_key": "",
    "model": "",
    "temperature": 0.7,
    "max_tokens": 2048,
    "timeout": 60,
}

# 服务商预设：(名称, 接口地址, 默认模型)。模型名以服务商官网为准，可在设置页自行修改。
PROVIDERS = [
    ("自定义", "", ""),
    ("DeepSeek", "https://api.deepseek.com", "deepseek-chat"),
    ("通义千问（阿里云百炼）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    ("智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
    ("Kimi（Moonshot）", "https://api.moonshot.cn/v1", "moonshot-v1-8k"),
    ("腾讯混元", "https://api.hunyuan.cloud.tencent.com/v1", "hunyuan-turbo-latest"),
    ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
    ("Ollama（本地，无需密钥）", "http://localhost:11434/v1", "qwen3:8b"),
]
PROVIDER_NAMES = [p[0] for p in PROVIDERS]

KEY_PREFIX = "dpapi:"


def settings_path():
    return os.path.join(D.base_dir(), "data", "settings.json")


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(settings_path(), encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg):
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ---------- API 密钥的本地加密 ----------

def _dpapi(raw, protect):
    """调用 Windows DPAPI 加密/解密字节串。仅 Windows 可用。"""
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    buf = ctypes.create_string_buffer(raw, len(raw))
    src = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out = _Blob()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    fn.restype = wintypes.BOOL
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    ok = fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out))
    if not ok:
        raise OSError("DPAPI 调用失败，错误码 %d" % ctypes.GetLastError())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _can_dpapi():
    return sys.platform == "win32"


def protect_key(key):
    """把明文密钥转成要写入配置文件的字符串。无法加密时原样保存。"""
    key = (key or "").strip()
    if key and _can_dpapi():
        try:
            return KEY_PREFIX + base64.b64encode(_dpapi(key.encode("utf-8"), True)).decode("ascii")
        except (OSError, AttributeError, ValueError):
            pass
    return key


def api_key(cfg=None):
    """读取明文 API 密钥。"""
    stored = ((cfg if cfg is not None else load()).get("api_key") or "").strip()
    if not stored.startswith(KEY_PREFIX):
        return stored
    try:
        return _dpapi(base64.b64decode(stored[len(KEY_PREFIX):]), False).decode("utf-8")
    except (OSError, ValueError, AttributeError):
        raise ValueError("API 密钥无法解密（配置可能是由其他 Windows 账户保存的），请在「设置」页重新填写")


def masked_key(key):
    """界面上显示用的掩码，如 sk-****abcd。"""
    key = (key or "").strip()
    if not key:
        return "未设置"
    return "****" + key[-4:] if len(key) > 8 else "*" * len(key)


# ---------- 大模型调用 ----------

def is_configured():
    cfg = load()
    return bool(cfg.get("base_url", "").strip() and cfg.get("model", "").strip())


def _is_local(url):
    return url.startswith(("http://localhost", "http://127.0.0.1"))


def chat(messages, system=None, temperature=None, max_tokens=None, timeout=None):
    """调用大模型并返回完整回复文本。messages 为 OpenAI 格式的消息列表。

    各参数不传时使用设置页保存的值。失败时抛出带中文说明的 ValueError。
    """
    return _request(load(), messages, system, temperature, max_tokens, timeout)


def test_connection(cfg):
    """用给定配置发一条最短消息，验证接口可用（用于保存前测试）。返回 (回复文本, 耗时秒)。"""
    t = time.time()
    text = _request(cfg, [{"role": "user", "content": "请只回复：连接成功"}], None, None, 20, None)
    return (text or "").strip(), time.time() - t


def _request(cfg, messages, system, temperature, max_tokens, timeout):
    base = (cfg.get("base_url") or "").strip().rstrip("/")
    model = (cfg.get("model") or "").strip()
    if not base or not model:
        raise ValueError("尚未配置大模型，请先在「设置」页填写接口地址、密钥和模型")
    key = api_key(cfg)
    if not key and not _is_local(base):
        raise ValueError("API 密钥为空，请在「设置」页填写")

    payload = {
        "model": model,
        "messages": ([{"role": "system", "content": system}] if system else []) + list(messages),
        "temperature": cfg.get("temperature", 0.7) if temperature is None else temperature,
        "max_tokens": cfg.get("max_tokens", 2048) if max_tokens is None else max_tokens,
        "stream": False,
    }
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    secs = cfg.get("timeout", 60) if timeout is None else timeout
    req = urllib.request.Request(base + "/chat/completions", data=json.dumps(payload).encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=secs) as r:
            body = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise ValueError(_http_message(e))
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise ValueError("请求超时，可调大超时时间后重试")
        raise ValueError("无法连接接口，请检查接口地址和网络（%s）" % (e.reason or "连接失败"))
    except TimeoutError:
        raise ValueError("请求超时，可调大超时时间后重试")
    except ValueError as e:  # 接口返回的不是合法 JSON
        raise ValueError("接口返回内容无法解析：%s" % e)
    try:
        return body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("接口返回格式异常：" + json.dumps(body, ensure_ascii=False)[:200])


def _http_message(e):
    """把 HTTP 错误码翻译成中文提示。"""
    try:
        detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
    except (ValueError, AttributeError, OSError):
        detail = ""
    tip = {401: "API 密钥无效或已失效", 403: "没有访问权限，请检查密钥或模型是否已开通",
           404: "接口地址或模型名不正确", 429: "请求过于频繁或额度不足"}.get(e.code, "接口请求失败")
    return "%s（HTTP %d%s）" % (tip, e.code, "：%s" % detail if detail else "")
