from __future__ import annotations

import logging
import subprocess
from typing import Any

logger = logging.getLogger(__name__)

RENEW_SCRIPT = r"""
import sys
import yaml
from driver.weread_qr import WereadQRLogin

lic_path = "/app/data/wx.lic"
try:
    with open(lic_path, "r", encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
except Exception as e:
    print(f"STATUS=ERROR|读取 wx.lic 失败: {e}")
    sys.exit(0)

wd = doc.get("weread_data")
if not isinstance(wd, dict) or not wd.get("cookie"):
    print("STATUS=EXPIRED|未检测到微信读书 Cookie")
    sys.exit(0)

c_str = str(wd.get("cookie") or "")
vid = str(wd.get("vid") or "")
c_dict = {}
for part in c_str.split(";"):
    if "=" in part:
        k, v = part.split("=", 1)
        k = k.strip()
        if k:
            c_dict[k] = v.strip()

qr = WereadQRLogin()
renewed = None
if c_dict.get("wr_rt"):
    renewed = qr._renew_cookie(c_dict)

final_cookies = renewed or c_dict
if qr._verify_cookies(final_cookies, vid):
    if renewed:
        new_cookie_str = "; ".join(f"{k}={v}" for k, v in renewed.items())
        wd["cookie"] = new_cookie_str
        if renewed.get("wr_vid"):
            wd["vid"] = str(renewed["wr_vid"])
        doc["weread_data"] = wd
        with open(lic_path, "w", encoding="utf-8") as f:
            yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
        print("STATUS=OK|微信读书 Cookie 已自动续期并验证有效")
    else:
        print("STATUS=OK|微信读书 Cookie 验证有效")
else:
    print("STATUS=EXPIRED|微信读书登录态已过期，请重新扫码授权")
"""


def renew_weread_cookie(keepalive_cfg: dict[str, Any]) -> tuple[bool, str]:
    """调用 we-mp-rss 容器内的微信读书 renewal 接口自动续期 Cookie。

    返回 (是否有效, 需要提醒用户的告警文案；正常时为空字符串)。
    """
    if not keepalive_cfg.get("enabled", False):
        return True, ""

    container = str(keepalive_cfg.get("we_mp_rss_container", "we-mp-rss")).strip() or "we-mp-rss"
    try:
        proc = subprocess.run(
            ["docker", "exec", container, "/app/env_x86_64/bin/python3", "-c", RENEW_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
    except FileNotFoundError:
        logger.warning("未找到 docker 命令，跳过微信读书自动续期。")
        return True, ""
    except Exception as exc:
        logger.warning("执行微信读书自动续期异常: %s", exc)
        return False, f"微信读书自动续期执行异常（请确认 Docker 与 {container} 容器正在运行）: {exc}"

    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("STATUS=OK|"):
            logger.info("Keepalive 成功: %s", line.split("|", 1)[1])
            return True, ""
        if line.startswith("STATUS=EXPIRED|"):
            detail = line.split("|", 1)[1]
            logger.warning("Keepalive 失败: %s", detail)
            return (
                False,
                f"{detail}。请打开 http://localhost:8001 点击页面中间绿色「微信读书授权」重新扫码。",
            )
        if line.startswith("STATUS=ERROR|"):
            detail = line.split("|", 1)[1]
            logger.warning("Keepalive 错误: %s", detail)
            return False, f"微信读书登录态检查出错：{detail}"

    if proc.returncode != 0:
        logger.warning("docker exec 返回非 0 (%d): %s", proc.returncode, output[:300])
        return (
            False,
            f"无法连接到 {container} 容器（可能 Docker Desktop 未启动），公众号同步将暂停。",
        )

    return True, ""
