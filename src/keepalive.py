from __future__ import annotations

import json
import logging
import subprocess
import time
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

WEREAD_HOME = "https://weread.qq.com/"
WEREAD_VERIFY_URL = "https://weread.qq.com/web/shelf/sync?userVid=&synckey=0"

WRITE_LIC_SCRIPT = r"""
import json, sys, yaml

payload = json.loads(sys.stdin.read())
lic_path = "/app/data/wx.lic"
try:
    with open(lic_path, "r", encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
except FileNotFoundError:
    doc = {}

wd = doc.get("weread_data")
if not isinstance(wd, dict):
    wd = {}
wd["cookie"] = payload["cookie"]
if payload.get("vid"):
    wd["vid"] = str(payload["vid"])
wd["cookie_refresh_last_ts"] = payload["ts"]
doc["weread_data"] = wd

with open(lic_path, "w", encoding="utf-8") as f:
    yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False)
print("WRITTEN_OK")
"""


def _extract_weread_cookies(context) -> tuple[dict[str, str], str]:
    cookies = context.cookies([WEREAD_HOME])
    jar: dict[str, str] = {}
    for c in cookies:
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if name and val:
            jar[name] = val
    cookie_str = "; ".join(f"{k}={v}" for k, v in jar.items())
    return jar, cookie_str


def _verify_cookie_str(cookie_str: str) -> bool:
    if not cookie_str or "wr_vid=" not in cookie_str or "wr_skey=" not in cookie_str:
        return False
    try:
        resp = requests.get(
            WEREAD_VERIFY_URL,
            headers={
                "Cookie": cookie_str,
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
                ),
                "Origin": "https://weread.qq.com",
                "Referer": "https://weread.qq.com/",
                "Accept": "application/json, text/plain, */*",
            },
            timeout=15,
        )
        if resp.status_code != 200:
            return False
        data = resp.json()
        if isinstance(data, dict) and data.get("errCode") in (-2012, -2013):
            return False
        return True
    except Exception as exc:
        logger.debug("验证微信读书 Cookie 异常: %s", exc)
        return False


def _sync_cookie_to_container(container: str, cookie_str: str, vid: str) -> tuple[bool, str]:
    payload = json.dumps({"cookie": cookie_str, "vid": vid, "ts": time.time()}, ensure_ascii=False)
    try:
        proc = subprocess.run(
            ["docker", "exec", "-i", container, "/app/env_x86_64/bin/python3", "-c", WRITE_LIC_SCRIPT],
            input=payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    except FileNotFoundError:
        return False, "未找到 docker 命令，无法写入 we-mp-rss 容器。"
    except Exception as exc:
        return False, f"写入 {container} 容器失败: {exc}"

    if proc.returncode != 0 or "WRITTEN_OK" not in (proc.stdout or ""):
        detail = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()[:200]
        return False, f"无法写入 {container} 容器（请确认 Docker Desktop 正在运行）: {detail}"
    return True, ""


def _launch_persistent_context(p, profile_dir: Path, headless: bool):
    profile_dir.mkdir(parents=True, exist_ok=True)
    launch_args = [
        "--disable-blink-features=AutomationControlled",
    ]
    for channel in ("msedge", "chrome"):
        try:
            return p.chromium.launch_persistent_context(
                user_data_dir=str(profile_dir),
                channel=channel,
                headless=headless,
                viewport={"width": 1280, "height": 820},
                args=launch_args,
            )
        except Exception as exc:
            logger.debug("channel=%s 启动失败: %s", channel, exc)
    return p.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=headless,
        viewport={"width": 1280, "height": 820},
        args=launch_args,
    )


def interactive_weread_login(keepalive_cfg: dict[str, Any], wait_seconds: int = 240) -> bool:
    """弹出本机 Edge 浏览器让用户登录 weread.qq.com，保存完整浏览器指纹与 Cookie 到容器。"""
    from playwright.sync_api import sync_playwright

    profile_dir = Path(keepalive_cfg.get("browser_profile_dir", "data/weread-edge-profile")).resolve()
    container = str(keepalive_cfg.get("we_mp_rss_container", "we-mp-rss")).strip() or "we-mp-rss"

    logger.info("正在打开 Edge 浏览器进入微信读书，请在弹出的窗口中扫码登录（手机确认页建议取消勾选“24小时后自动退出”）...")
    with sync_playwright() as p:
        ctx = _launch_persistent_context(p, profile_dir, headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(WEREAD_HOME, wait_until="domcontentloaded", timeout=30000)

            # 如果页面上有“登录”按钮且尚未登录，尝试自动点一下弹出二维码
            time.sleep(2)
            jar, cookie_str = _extract_weread_cookies(ctx)
            if not _verify_cookie_str(cookie_str):
                try:
                    btn = page.locator("text=登录").first
                    if btn.is_visible(timeout=2000):
                        btn.click()
                except Exception:
                    pass

            deadline = time.time() + wait_seconds
            while time.time() < deadline:
                jar, cookie_str = _extract_weread_cookies(ctx)
                if _verify_cookie_str(cookie_str):
                    # 多留 2 秒让页面把 wr_gid / wr_fp 等完整指纹 Cookie 写齐
                    time.sleep(2)
                    jar, cookie_str = _extract_weread_cookies(ctx)
                    vid = jar.get("wr_vid", "")
                    ok, err = _sync_cookie_to_container(container, cookie_str, vid)
                    if ok:
                        logger.info(
                            "微信读书浏览器登录成功！已获取 %d 个完整 Cookie 字段（含指纹）并同步至 %s。",
                            len(jar),
                            container,
                        )
                        return True
                    logger.error("登录成功但同步容器失败: %s", err)
                    return False
                time.sleep(2)

            logger.warning("等待扫码超时（%d 秒），请重试。", wait_seconds)
            return False
        finally:
            ctx.close()


def renew_weread_cookie(keepalive_cfg: dict[str, Any]) -> tuple[bool, str]:
    """静默启动持久化 Edge Profile 访问 weread.qq.com 自动刷新完整 Cookie 并同步回容器。"""
    if not keepalive_cfg.get("enabled", False):
        return True, ""

    profile_dir = Path(keepalive_cfg.get("browser_profile_dir", "data/weread-edge-profile")).resolve()
    container = str(keepalive_cfg.get("we_mp_rss_container", "we-mp-rss")).strip() or "we-mp-rss"

    if not profile_dir.exists():
        return (
            False,
            "尚未完成本机浏览器微信读书登录。请双击项目目录下的 login_weread.bat 扫码登录一次，即可开启自动保活。",
        )

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("未安装 playwright，跳过浏览器自动保活。")
        return True, ""

    try:
        with sync_playwright() as p:
            ctx = _launch_persistent_context(p, profile_dir, headless=True)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(WEREAD_HOME, wait_until="networkidle", timeout=35000)
                # 等待微信读书前端脚本完成可能的自动 renewal
                time.sleep(3)
                jar, cookie_str = _extract_weread_cookies(ctx)
            finally:
                ctx.close()
    except Exception as exc:
        logger.warning("静默启动 Edge 刷新微信读书 Cookie 失败: %s", exc)
        return False, f"微信读书自动保活启动失败：{exc}"

    if not _verify_cookie_str(cookie_str):
        logger.warning("微信读书浏览器会话已失效（当前 Cookie 键：%s）。", list(jar.keys()))
        return (
            False,
            "微信读书登录态已过期，请双击项目目录下的 login_weread.bat 在弹出的浏览器里重新扫码一次。",
        )

    vid = jar.get("wr_vid", "")
    ok, err = _sync_cookie_to_container(container, cookie_str, vid)
    if not ok:
        logger.warning("Keepalive 同步容器失败: %s", err)
        return False, err

    logger.info(
        "Keepalive 成功: 已通过本机浏览器刷新微信读书完整 Cookie（%d 个字段）并同步至 %s。",
        len(jar),
        container,
    )
    return True, ""


def trigger_we_mp_rss_sync(keepalive_cfg: dict[str, Any]) -> bool:
    """在拉取 RSS 之前，主动触发 we-mp-rss 同步全部启用中的消息任务，避免电脑睡眠错过 19:00 同步点。"""
    if not keepalive_cfg.get("sync_before_fetch", True):
        return True

    base_url = str(keepalive_cfg.get("we_mp_rss_url", "http://localhost:8001")).rstrip("/")
    username = str(keepalive_cfg.get("we_mp_rss_username", "admin")).strip()
    password = str(keepalive_cfg.get("we_mp_rss_password", "admin@123")).strip()
    sync_timeout = int(keepalive_cfg.get("sync_timeout", 90))

    try:
        login_resp = requests.post(
            f"{base_url}/api/v1/wx/auth/login",
            data={"username": username, "password": password},
            timeout=10,
        )
        login_resp.raise_for_status()
        tok = (login_resp.json().get("data") or {}).get("access_token", "")
        if not tok:
            logger.warning("登录 we-mp-rss 失败（未返回 token），跳过前置同步。")
            return False

        headers = {"Authorization": f"Bearer {tok}"}
        tasks_resp = requests.get(f"{base_url}/api/v1/wx/message_tasks?limit=20", headers=headers, timeout=10)
        tasks_resp.raise_for_status()
        task_list = (tasks_resp.json().get("data") or {}).get("list") or []
        active_tasks = [t for t in task_list if t.get("status") == 1 and t.get("id")]
        if not active_tasks:
            logger.info("we-mp-rss 中未找到启用中的消息任务，跳过前置同步。")
            return False

        for task in active_tasks:
            tid = task["id"]
            tname = task.get("name") or tid
            logger.info("正在触发 we-mp-rss 实时同步任务 [%s]...", tname)
            try:
                # 触发同步；即使接口在后台排队完成，也等待一小段时间让 21 个号入库
                r = requests.get(
                    f"{base_url}/api/v1/wx/message_tasks/{tid}/run",
                    headers=headers,
                    timeout=sync_timeout,
                )
                logger.info("we-mp-rss 同步任务 [%s] 响应状态: %d", tname, r.status_code)
            except requests.Timeout:
                logger.info("we-mp-rss 同步接口等待 %ds 后返回（后台仍在执行），继续后续拉取。", sync_timeout)

        # 给数据库落盘留出 3 秒缓冲
        time.sleep(3)
        return True
    except Exception as exc:
        logger.warning("触发 we-mp-rss 前置同步异常（将继续读取已有缓存）: %s", exc)
        return False
