import hashlib
import os
import random
import re
import time
from dataclasses import dataclass
from patchright.sync_api import sync_playwright, Page

SITE_BASE = "https://vektalnodes.in"


@dataclass
class RenewResult:
    account_name: str
    exit_ip: str
    status: str          # RENEWED / ACTIVE / FAILED
    message: str
    screenshot_path: str | None = None


def log(name: str, msg: str):
    """不使用方括号，避免多行 JSON Secret 触发 GitHub Actions 日志误打码"""
    print(f"INFO | {name} | {msg}", flush=True)


def human_sleep(min_s: float = 1.0, max_s: float = 2.6):
    time.sleep(random.uniform(min_s, max_s))


def _pick_viewport(identity: str) -> dict:
    pool = [
        {"width": 1366, "height": 768},
        {"width": 1440, "height": 900},
        {"width": 1536, "height": 864},
        {"width": 1600, "height": 900},
    ]
    idx = int(hashlib.sha256(identity.encode("utf-8")).hexdigest(), 16) % len(pool)
    return pool[idx]


def _safe_wait_networkidle(page: Page, timeout: int = 12000):
    try:
        page.wait_for_load_state("networkidle", timeout=timeout)
    except Exception:
        pass


def _human_type(page: Page, locator, text: str):
    locator.scroll_into_view_if_needed()
    locator.click()
    human_sleep(0.25, 0.6)
    locator.fill("")
    for ch in text:
        page.keyboard.type(ch, delay=random.randint(45, 135))


def _sanitize_filename(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+", "_", name).strip("_") or "account"


def _check_confirm_checkbox(page: Page) -> bool:
    checkbox = page.locator('input[type="checkbox"]').first
    if checkbox.count() > 0:
        try:
            checkbox.scroll_into_view_if_needed()
            if checkbox.is_checked():
                return True
            if checkbox.is_visible():
                checkbox.check(timeout=5000)
                if checkbox.is_checked():
                    return True
        except Exception:
            pass

        try:
            box = checkbox.bounding_box()
            if box and box["width"] > 0 and box["height"] > 0:
                page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                human_sleep(0.3, 0.6)
                if checkbox.is_checked():
                    return True
        except Exception:
            pass

        try:
            label = page.locator('label:has(input[type="checkbox"]), label:has-text("I confirm")').first
            if label.count() > 0:
                lbox = label.bounding_box()
                if lbox:
                    page.mouse.click(lbox["x"] + 12, lbox["y"] + 14)
                    human_sleep(0.3, 0.6)
                    if checkbox.is_checked():
                        return True
        except Exception:
            pass

        try:
            checkbox.check(force=True)
            return checkbox.is_checked()
        except Exception:
            pass

    role_cb = page.locator('[role="checkbox"]').first
    if role_cb.count() > 0:
        role_cb.scroll_into_view_if_needed()
        if role_cb.get_attribute("aria-checked") != "true":
            role_cb.click()
            human_sleep(0.3, 0.6)
        return role_cb.get_attribute("aria-checked") == "true"

    return False


def _find_sign_in_button(page: Page):
    selectors = [
        'button[type="submit"]:has-text("Sign In")',
        'button:has-text("Sign In")',
        'button[type="submit"]',
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        if loc.count() > 0:
            return loc
    return None


def _extract_next_renewal_hint(body_text: str) -> str:
    m = re.search(r"Next renewal\s+([0-9a-zA-Z\s]+?remaining)", body_text, re.IGNORECASE)
    if m:
        return f"下次续期剩余: {m.group(1).strip()}"
    m2 = re.search(r"Renewal window ends\s+([0-9a-zA-Z\s]+?remaining)", body_text, re.IGNORECASE)
    if m2:
        return f"恢复窗口剩余: {m2.group(1).strip()}"
    return ""


def _is_active_text(body_text: str) -> bool:
    return (
        "Renewal successful" in body_text
        or "Free renewal cycle is active" in body_text
        or ("Current" in body_text and "Renewal required" not in body_text)
    )


def _goto_renewal_page(page: Page, name: str, prefer_nav_click: bool = True):
    """确保进入 /renewal-costs 页面"""
    if prefer_nav_click:
        renew_nav = page.locator('a[href*="renewal"], a:has-text("Renew Server")').first
        if renew_nav.count() > 0 and renew_nav.is_visible():
            log(name, "点击左侧 Renew Server 导航...")
            renew_nav.click()
            try:
                page.wait_for_url(lambda u: "renewal" in u, timeout=12000)
            except Exception:
                log(name, f"导航点击未跳转到续期页（当前 URL: {page.url}），改用直达 /renewal-costs")

    if "renewal" not in page.url:
        page.goto(f"{SITE_BASE}/renewal-costs", wait_until="domcontentloaded")

    _safe_wait_networkidle(page, timeout=12000)
    human_sleep(3.5, 5.5)
    log(name, f"当前所在页面: {page.url}")


def _find_enabled_renew_buttons(page: Page):
    """仅在 /renewal-costs 页面主体中查找可点击的续期按钮，严格排除侧边栏导航"""
    if "renewal" not in page.url:
        return []

    buttons = []
    primary = page.locator('button:has-text("Renew for FREE")')
    for i in range(primary.count()):
        btn = primary.nth(i)
        try:
            if btn.is_visible() and not btn.is_disabled():
                buttons.append(btn)
        except Exception:
            pass
    if buttons:
        return buttons

    # 兜底匹配主体内的 Renew 按钮（排除 nav/aside 侧边栏与 Renewing/Renew Server 文案）
    fallback = page.locator('main button:has-text("Renew")')
    for i in range(fallback.count()):
        btn = fallback.nth(i)
        try:
            txt = (btn.inner_text() or "").strip()
            low = txt.lower()
            if not txt or "renewing" in low or "renew server" in low:
                continue
            if btn.is_visible() and not btn.is_disabled():
                buttons.append(btn)
        except Exception:
            pass
    return buttons


def run_account_renew(
    account: dict,
    proxy_url: str,
    exit_ip: str,
    screenshot_dir: str = "screenshots",
) -> RenewResult:
    os.makedirs(screenshot_dir, exist_ok=True)
    email = (account.get("email") or account.get("username") or "").strip()
    password = account.get("password", "")
    name = (account.get("name") or email or "Account").strip()
    timezone_id = account.get("timezone", "Asia/Singapore")
    locale = account.get("locale", "en-US")
    safe_name = _sanitize_filename(name)

    if not email or not password:
        return RenewResult(name, exit_ip, "FAILED", "账号配置缺少 email/username 或 password", None)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            proxy={"server": proxy_url},
            args=[
                "--disable-blink-features=AutomationControlled",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--enforce-webrtc-ip-permission-check",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )

        context = browser.new_context(
            viewport=_pick_viewport(email),
            locale=locale,
            timezone_id=timezone_id,
            device_scale_factor=1,
        )
        page = context.new_page()
        page.set_default_timeout(45000)

        try:
            # 1. 打开登录页
            log(name, "正在打开登录页 /login ...")
            page.goto(f"{SITE_BASE}/login", wait_until="domcontentloaded")
            _safe_wait_networkidle(page, timeout=12000)
            human_sleep(2.5, 4.5)

            page_title = (page.title() or "").lower()
            if "just a moment" in page_title or "attention required" in page_title:
                log(name, "检测到 Cloudflare 检查，等待自动通过...")
                human_sleep(6.0, 9.0)
                page_title = (page.title() or "").lower()
                if "just a moment" in page_title or "attention required" in page_title:
                    shot = os.path.join(screenshot_dir, f"{safe_name}_cf_blocked.png")
                    page.screenshot(path=shot, full_page=False)
                    return RenewResult(name, exit_ip, "FAILED", "触发 Cloudflare 盾拦截，建议更换纯净度更高的节点", shot)

            # 2. 输入邮箱与密码
            log(name, "输入邮箱与密码...")
            email_input = page.locator('input[type="email"], input[name="email"], input[placeholder*="email" i]').first
            pwd_input = page.locator('input[type="password"], input[name="password"]').first

            email_input.wait_for(state="visible", timeout=20000)
            _human_type(page, email_input, email)
            human_sleep(0.6, 1.3)

            pwd_input.wait_for(state="visible", timeout=10000)
            _human_type(page, pwd_input, password)
            human_sleep(0.7, 1.5)

            # 3. 勾选确认复选框
            log(name, "勾选 I confirm 年龄与条款复选框...")
            checked = _check_confirm_checkbox(page)
            if not checked:
                shot = os.path.join(screenshot_dir, f"{safe_name}_checkbox_failed.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "未能勾选年龄与条款确认复选框", shot)

            human_sleep(0.6, 1.4)

            # 4. 点击 Sign In
            sign_in_btn = _find_sign_in_button(page)
            if sign_in_btn is None:
                shot = os.path.join(screenshot_dir, f"{safe_name}_signin_missing.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "未找到 Sign In 登录按钮", shot)

            for _ in range(10):
                if not sign_in_btn.is_disabled():
                    break
                time.sleep(0.5)

            if sign_in_btn.is_disabled():
                shot = os.path.join(screenshot_dir, f"{safe_name}_signin_disabled.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "勾选确认框后 Sign In 按钮仍处于禁用状态", shot)

            log(name, "点击 Sign In 登录...")
            sign_in_btn.click()

            try:
                page.wait_for_url(lambda u: "/login" not in u, timeout=25000)
            except Exception:
                pass
            _safe_wait_networkidle(page, timeout=12000)
            human_sleep(2.5, 4.5)

            if "/login" in page.url:
                shot = os.path.join(screenshot_dir, f"{safe_name}_login_failed.png")
                page.screenshot(path=shot, full_page=False)
                return RenewResult(name, exit_ip, "FAILED", "登录失败（请检查邮箱密码或查看截图是否出现验证）", shot)

            log(name, f"登录成功，当前页面: {page.url}")

            # 5. 进入 Renew Server 页面
            _goto_renewal_page(page, name, prefer_nav_click=True)

            # 6. 查找并点击可续期按钮
            renew_buttons = _find_enabled_renew_buttons(page)
            if renew_buttons:
                clicked_count = 0
                for _ in range(len(renew_buttons)):
                    current_btns = _find_enabled_renew_buttons(page)
                    if not current_btns:
                        break
                    target_btn = current_btns[0]
                    btn_label = (target_btn.inner_text() or "").strip()
                    log(name, f"检测到可续期按钮 '{btn_label}'，准备点击...")
                    target_btn.scroll_into_view_if_needed()
                    human_sleep(0.8, 1.6)
                    target_btn.click()
                    clicked_count += 1

                    # 等待续期响应（最多 25 秒）
                    deadline = time.time() + 25
                    while time.time() < deadline:
                        if "renewal" not in page.url:
                            log(name, f"点击续期后页面跳转到了: {page.url}")
                            break
                        txt = page.locator("body").inner_text()
                        if _is_active_text(txt):
                            log(name, "页面已确认续期成功或进入活跃状态")
                            break
                        time.sleep(1.0)
                    human_sleep(2.5, 4.0)

                # 若点击续期后被网站重定向回了 Dashboard，主动回到 /renewal-costs 验证状态并截图
                if "renewal" not in page.url:
                    log(name, "续期后页面不在 /renewal-costs，重新进入续期页核验状态并截图...")
                    _goto_renewal_page(page, name, prefer_nav_click=False)

                final_text = page.locator("body").inner_text()
                hint = _extract_next_renewal_hint(final_text)
                shot = os.path.join(screenshot_dir, f"{safe_name}_renewed.png")
                page.screenshot(path=shot, full_page=False)

                if _is_active_text(final_text) or "Renewals look healthy" in final_text:
                    detail = f"续期成功（已点击 {clicked_count} 台服务器，新 48 小时周期已开启）"
                    if hint:
                        detail += f"；{hint}"
                    return RenewResult(name, exit_ip, "RENEWED", detail, shot)

                return RenewResult(
                    name,
                    exit_ip,
                    "FAILED",
                    f"已点击续期按钮({clicked_count}次)，但页面未确认进入活跃状态（当前 URL: {page.url}），请查看截图",
                    shot,
                )

            # 7. 未发现可点击的续期按钮，判断活跃状态
            body_text = page.locator("body").inner_text()
            hint = _extract_next_renewal_hint(body_text)
            if _is_active_text(body_text) or "Renewals look healthy" in body_text:
                log(name, f"无需续期，服务器处于活跃期 ({hint or 'active'})")
                shot = os.path.join(screenshot_dir, f"{safe_name}_active.png")
                page.screenshot(path=shot, full_page=False)
                detail = "服务器处于 48 小时免费活跃期内，暂无需续期"
                if hint:
                    detail += f"（{hint}）"
                return RenewResult(name, exit_ip, "ACTIVE", detail, shot)

            log(name, f"未识别到明确续期状态，当前 URL: {page.url}")
            shot = os.path.join(screenshot_dir, f"{safe_name}_unknown.png")
            page.screenshot(path=shot, full_page=False)
            return RenewResult(name, exit_ip, "FAILED", f"未识别到服务器状态或续期按钮（URL: {page.url}），请查看截图", shot)

        except Exception as e:
            log(name, f"执行异常: {e}")
            shot = os.path.join(screenshot_dir, f"{safe_name}_error.png")
            try:
                page.screenshot(path=shot, full_page=False)
            except Exception:
                shot = None
            return RenewResult(name, exit_ip, "FAILED", f"执行异常: {e}", shot)
        finally:
            context.close()
            browser.close()
